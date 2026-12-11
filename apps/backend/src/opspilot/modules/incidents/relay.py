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
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.incidents.models import JOB_TYPE, Alert, Incident, Outbox
from opspilot.modules.integrations.models import Integration, Job

logger = logging.getLogger(__name__)
STREAM = "opspilot:incident-events"


async def claim(engine: AsyncEngine) -> tuple[UUID, datetime] | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        row = await db.scalar(
            select(Outbox)
            .where(
                Outbox.job_type == JOB_TYPE,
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
        incident_id = UUID(row.payload["incident_id"])
        integration_id = UUID(row.payload["integration_id"])
        job = await db.scalar(
            select(Job)
            .where(Job.id == job_id, Job.environment_id == row.environment_id, Job.kind == JOB_TYPE)
            .with_for_update()
        )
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
