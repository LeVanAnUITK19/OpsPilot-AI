"""Relay committed incident-opened events to the private Redis broker."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.modules.agents.models import AGENT_KINDS
from opspilot.modules.agents.service import finish, may_operate
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.incidents.models import JOB_TYPE, Alert, Incident, Outbox
from opspilot.modules.integrations.models import Integration, Job
from opspilot.modules.performance.models import EXECUTE_TEST, PERFORMANCE_STREAM
from opspilot.modules.remediation.models import EXECUTE, VERIFY

logger = logging.getLogger(__name__)
STREAM = "opspilot:incident-events"
AGENT_STREAM = "opspilot:agent-jobs"
REMEDIATION_STREAMS = {
    EXECUTE: "opspilot:executor",
    VERIFY: "opspilot:verification",
    EXECUTE_TEST: PERFORMANCE_STREAM,
}


async def claim(engine: AsyncEngine) -> tuple[UUID, datetime] | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        row = await db.scalar(
            select(Outbox)
            .where(
                Outbox.job_type.in_((JOB_TYPE, *AGENT_KINDS, *REMEDIATION_STREAMS)),
                or_(
                    (Outbox.state == "PENDING") & (Outbox.next_attempt_at <= now),
                    (Outbox.state == "SENDING") & (Outbox.lease_until <= now),
                ),
            )
            .order_by(Outbox.next_attempt_at, Outbox.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        lease = now + timedelta(seconds=15)
        row.state = "SENDING"
        row.lease_until = lease
        row.attempts += 1
        return row.id, lease


async def deliver(engine: AsyncEngine, broker: Redis, id: UUID, lease: datetime) -> None:
    async with AsyncSession(engine) as db, db.begin():
        row = await db.scalar(
            select(Outbox)
            .where(Outbox.id == id, Outbox.state == "SENDING", Outbox.lease_until == lease)
            .with_for_update()
        )
        if row is None:
            return
        row.lease_until = None
        job_id = UUID(row.payload["job_id"])
        job = await db.scalar(
            select(Job)
            .where(
                Job.id == job_id, Job.environment_id == row.environment_id, Job.kind == row.job_type
            )
            .with_for_update()
        )
        if row.job_type in AGENT_KINDS:
            await deliver_agent(db, broker, row, job)
            return
        if row.job_type in REMEDIATION_STREAMS:
            await deliver_remediation(broker, row, job)
            return

        incident_id = UUID(row.payload["incident_id"])
        integration_id = UUID(row.payload["integration_id"])
        integration = await db.scalar(
            select(Integration.id)
            .join(Environment, Environment.id == Integration.environment_id)
            .join(Project, Project.id == Environment.project_id)
            .join(
                Alert,
                (Alert.environment_id == Environment.id) & (Alert.integration_id == Integration.id),
            )
            .join(
                Incident,
                (Incident.environment_id == Alert.environment_id)
                & (Incident.id == Alert.incident_id),
            )
            .where(
                Integration.id == integration_id,
                Integration.kind == "ALERTMANAGER",
                Integration.state != "REVOKED",
                Environment.id == row.environment_id,
                Environment.archived.is_(False),
                Project.archived.is_(False),
                Incident.id == incident_id,
            )
            .with_for_update(read=True, of=Integration)
        )
        if job is None or integration is None:
            row.state = "DEAD"
            if job is not None:
                job.state = "CANCELLED"
                job.error_code = "SCOPE_REVOKED"
            return

        try:
            async with asyncio.timeout(3):
                confirmation = await broker.xadd(
                    STREAM,
                    {
                        "job_id": str(job_id),
                        "incident_id": str(incident_id),
                        "integration_id": str(integration_id),
                        "event_type": row.job_type,
                        "environment_id": str(row.environment_id),
                        "event_key": row.idempotency_key,
                    },
                    maxlen=10000,
                )
                if not confirmation:
                    raise RedisError("Missing stream acknowledgement")
        except (RedisError, TimeoutError):
            if row.attempts >= 7:
                row.state = "DEAD"
                job.state = "FAILED"
                job.error_code = "BROKER_UNAVAILABLE"
            else:
                row.state = "PENDING"
                row.next_attempt_at = datetime.now(UTC) + timedelta(
                    seconds=min(2**row.attempts, 60)
                )
            return
        row.state = "SENT"
        job.state = "SUCCEEDED"
        job.result = {"incident_id": str(incident_id)}


async def deliver_agent(db: AsyncSession, broker: Redis, row: Outbox, job: Job | None) -> None:
    if job is None or job.state != "QUEUED":
        row.state = "DEAD"
        return
    if not await may_operate(db, job.requested_by, job.environment_id):
        row.state = "DEAD"
        await finish(db, job, "CANCELLED", "SCOPE_REVOKED")
        return
    try:
        async with asyncio.timeout(3):
            confirmation = await broker.xadd(
                AGENT_STREAM,
                {
                    "job_id": str(job.id),
                    "environment_id": str(job.environment_id),
                    "kind": job.kind,
                    "event_key": row.idempotency_key,
                },
                maxlen=10000,
            )
            if not confirmation:
                raise RedisError("Missing stream acknowledgement")
    except (RedisError, TimeoutError):
        if row.attempts >= 7:
            row.state = "DEAD"
            await finish(db, job, "FAILED", "BROKER_UNAVAILABLE")
        else:
            row.state = "PENDING"
            row.next_attempt_at = datetime.now(UTC) + timedelta(seconds=min(2**row.attempts, 60))
        return
    row.state = "SENT"


async def deliver_remediation(broker: Redis, row: Outbox, job: Job | None) -> None:
    if job is None or job.state != "QUEUED":
        row.state = "DEAD"
        return
    try:
        async with asyncio.timeout(3):
            confirmation = await broker.xadd(
                REMEDIATION_STREAMS[row.job_type],
                {"job_id": str(job.id), "environment_id": str(job.environment_id)},
                maxlen=1000,
            )
            if not confirmation:
                raise RedisError("Missing stream acknowledgement")
    except (RedisError, TimeoutError):
        if row.attempts >= 7:
            row.state = "DEAD"
        else:
            row.state = "PENDING"
            row.next_attempt_at = datetime.now(UTC) + timedelta(seconds=min(2**row.attempts, 60))
        return
    row.state = "SENT"


async def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings reads environment variables.
    engine = create_database_engine(settings)
    broker = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        while True:
            try:
                item = await claim(engine)
                if item is None:
                    await asyncio.sleep(1)
                else:
                    await deliver(engine, broker, *item)
            except SQLAlchemyError:
                logger.warning("Incident relay database operation failed")
                await asyncio.sleep(5)
    finally:
        await broker.aclose()
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
