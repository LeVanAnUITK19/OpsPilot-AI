"""Read-only readiness and symptom verification in three distinct windows."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Text, cast, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.connectors.providers import selector
from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.core.errors import ApiError
from opspilot.modules.agents.read_tools import mapped_target
from opspilot.modules.agents.service import may_operate
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.incidents.models import Outbox
from opspilot.modules.incidents.relay import REMEDIATION_STREAMS
from opspilot.modules.integrations.models import Job, Resource
from opspilot.modules.integrations.service import Scope, active_reference, audit, target_config
from opspilot.modules.remediation.kubernetes import observe
from opspilot.modules.remediation.models import VERIFY, Proposal, Verification
from opspilot.modules.remediation.service import lock_incident, target, transition

logger = logging.getLogger(__name__)
METRICS = {
    "opspilot_service_http_error_ratio": 0.01,
    "opspilot_service_http_p95_seconds": 0.5,
}


async def finish(db: AsyncSession, row: Verification, job: Job, status: str) -> None:
    row.state = status
    row.finished_at = datetime.now(UTC)
    job.state = "SUCCEEDED" if status == "PASSED" else "FAILED"
    job.lease_until = None
    job.error_code = None if status == "PASSED" else status
    incident = await lock_incident(db, row.environment_id, row.incident_id)
    if incident.status == "VERIFYING":
        await transition(
            db,
            incident,
            "RESOLVED" if status == "PASSED" else "TRIAGED",
            f"VERIFICATION_{status}",
            None,
            {"verification_id": str(row.id)},
        )
    workspace = await db.scalar(
        select(Project.workspace_id)
        .join(Environment, Project.id == Environment.project_id)
        .where(Environment.id == row.environment_id)
    )
    if workspace:
        audit(
            db,
            Scope(row.environment_id, workspace),
            None,
            "VERIFY_RECOVERY",
            "verification",
            row.id,
            str(row.id),
            status,
        )


async def claim(engine: AsyncEngine, interval: int) -> UUID | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        found = (
            await db.execute(
                select(Job, Verification, Outbox.state)
                .join(
                    Verification,
                    (Verification.id == Job.id)
                    & (Verification.environment_id == Job.environment_id),
                )
                .join(
                    Outbox,
                    (Outbox.idempotency_key == VERIFY + ":" + cast(Job.id, Text))
                    & (Outbox.environment_id == Job.environment_id),
                )
                .where(
                    Job.kind == VERIFY,
                    (
                        ((Job.state == "QUEUED") & Outbox.state.in_(("SENT", "DEAD")))
                        | ((Job.state == "RUNNING") & (Job.lease_until <= now))
                    ),
                )
                .order_by(Job.created_at)
                .limit(1)
                .with_for_update(of=(Job, Verification), skip_locked=True)
            )
        ).one_or_none()
        if found is None:
            return None
        job, row, outbox_state = found
        if (
            job.state == "RUNNING"
            or outbox_state == "DEAD"
            or not await may_operate(db, job.requested_by, row.environment_id)
        ):
            row.checks = [
                *row.checks,
                {
                    "status": "UNKNOWN",
                    "code": "LEASE_OR_DELIVERY_UNAVAILABLE",
                    "observed_at": now.isoformat(),
                },
            ]
            await finish(db, row, job, "INCONCLUSIVE")
            return None
        row.state = job.state = "RUNNING"
        job.lease_until = now + timedelta(seconds=4 * interval + 80)
        return row.id


async def metrics(
    db: AsyncSession, policy: Policy, resource: Resource, start: datetime, end: datetime
) -> dict[str, float]:
    integration, labels = await mapped_target(db, resource, "PROMETHEUS")
    ref = await active_reference(db, integration)
    connection = policy.select(
        resource.environment_id,
        integration.kind,
        integration.endpoint,
        target_config(integration),
        ref,
    )
    match = f'{{__name__=~"{"|".join(METRICS)}",{selector(labels)[1:]}'
    async with reader(policy, connection, ref) as client:
        payload = await client.read(
            "/api/v1/query", {"query": f"{match}[2m]", "limit": "8", "time": str(end.timestamp())}
        )
    data = payload.get("data")
    if (
        payload.get("status") != "success"
        or not isinstance(data, dict)
        or data.get("resultType") != "matrix"
    ):
        return {}
    rows = data.get("result")
    if not isinstance(rows, list) or len(rows) != len(METRICS) or payload.get("warnings"):
        return {}
    result = {}
    for row in rows:
        labels_from_source = row.get("metric") if isinstance(row, dict) else None
        if not isinstance(labels_from_source, dict) or any(
            labels_from_source.get(key) != value for key, value in labels.items()
        ):
            return {}
        metric = labels_from_source.get("__name__")
        if not isinstance(metric, str) or metric not in METRICS or metric in result:
            return {}
        points = row.get("values")
        if not isinstance(points, list) or not points:
            return {}
        sample = points[-1]
        if (
            not isinstance(sample, list)
            or len(sample) != 2
            or not isinstance(sample[0], int | float)
            or not start.timestamp() < sample[0] <= end.timestamp()
            or not isinstance(sample[1], str)
        ):
            return {}
        try:
            value = float(sample[1])
        except ValueError:
            return {}
        if not (0 <= value < float("inf")) or (metric.endswith("_ratio") and value > 1):
            return {}
        result[metric] = value
    return result


async def observe_window(
    engine: AsyncEngine, policy: Policy, id: UUID, start: datetime
) -> dict[str, object]:
    end = datetime.now(UTC)
    check: dict[str, object] = {
        "source": "Kubernetes",
        "window_start": start.isoformat(),
        "observed_at": end.isoformat(),
        "status": "UNKNOWN",
    }
    try:
        async with (
            AsyncSession(engine, expire_on_commit=False) as db,
            db.begin(),
            asyncio.timeout(10),
        ):
            row = await db.get(Verification, id)
            job = await db.get(Job, id)
            if (
                row is None
                or job is None
                or row.state != "RUNNING"
                or job.state != "RUNNING"
                or job.environment_id != row.environment_id
                or not await may_operate(db, job.requested_by, row.environment_id)
            ):
                return {**check, "code": "SCOPE_REVOKED"}
            incident = await lock_incident(db, row.environment_id, row.incident_id)
            if incident.resource_id is None or incident.status != "VERIFYING":
                return {**check, "code": "INCIDENT_CHANGED"}
            resource, integration = await target(
                db, row.environment_id, incident.resource_id, fresh=False
            )
            ref = await active_reference(db, integration)
            expected_marker = None
            if row.proposal_id is not None:
                action = await db.scalar(
                    select(Proposal).where(
                        Proposal.id == row.proposal_id,
                        Proposal.environment_id == row.environment_id,
                        Proposal.status == "SUCCEEDED",
                    )
                )
                if (
                    action is None
                    or resource.external_uid != action.target_uid
                    or resource.id != action.resource_id
                ):
                    return {**check, "code": "TARGET_CHANGED"}
                expected_marker = str(action.id)
            profile = row.profile
            await db.commit()
            reading = await observe(policy, integration, ref, resource)
            check["ready"] = reading.ready
            if expected_marker is not None and expected_marker != reading.marker:
                return {**check, "code": "RESTART_MARKER_MISSING"}
            if not reading.ready:
                return {**check, "status": "FAILED", "code": "REPLICAS_UNAVAILABLE"}
            if profile == "WORKLOAD_READINESS":
                return {**check, "status": "PASSED"}
            async with AsyncSession(engine) as telemetry_db:
                values = await metrics(telemetry_db, policy, resource, start, end)
            check["source"] = "Kubernetes and Prometheus"
            if values.keys() != METRICS.keys():
                return {**check, "code": "SYMPTOM_METRICS_MISSING"}
            check["metrics"] = values
            return {
                **check,
                "status": "PASSED" if all(v <= METRICS[k] for k, v in values.items()) else "FAILED",
            }
    except (ApiError, ConnectorError, TimeoutError) as error:
        code = error.code if isinstance(error, (ApiError, ConnectorError)) else "PROVIDER_TIMEOUT"
        return {**check, "code": code}


async def verify(engine: AsyncEngine, policy: Policy, id: UUID, interval: int) -> None:
    start = datetime.now(UTC)
    # Allow the accepted rollout to begin before the first observation window.
    await asyncio.sleep(interval)
    for index in range(3):
        await asyncio.sleep(interval)
        check = await observe_window(engine, policy, id, start)
        start = datetime.fromisoformat(str(check["observed_at"]))
        async with AsyncSession(engine) as db, db.begin():
            job = await db.scalar(
                select(Job)
                .where(Job.id == id, Job.kind == VERIFY, Job.state == "RUNNING")
                .with_for_update()
            )
            if job is None:
                return
            row = await db.scalar(
                select(Verification)
                .where(
                    Verification.id == id,
                    Verification.environment_id == job.environment_id,
                    Verification.state == "RUNNING",
                )
                .with_for_update()
            )
            if row is None:
                return
            if not await may_operate(db, job.requested_by, job.environment_id):
                row.checks = [*row.checks, {**check, "status": "UNKNOWN", "code": "SCOPE_REVOKED"}]
                await finish(db, row, job, "INCONCLUSIVE")
                return
            row.checks = [*row.checks, check]
            if index == 2:
                statuses = {str(item["status"]) for item in row.checks}
                await finish(
                    db,
                    row,
                    job,
                    "PASSED"
                    if statuses == {"PASSED"}
                    else "FAILED"
                    if "FAILED" in statuses
                    else "INCONCLUSIVE",
                )


async def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # Settings are loaded from the environment.
    engine = create_database_engine(settings)
    policy = Policy(settings.connector_policy_file, settings.connector_secrets_dir)
    broker = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        while True:
            try:
                id = await claim(engine, settings.verification_interval_seconds)
                if id is not None:
                    await verify(engine, policy, id, settings.verification_interval_seconds)
                else:
                    try:
                        await broker.xread({REMEDIATION_STREAMS[VERIFY]: "$"}, count=1, block=1000)
                    except RedisError:
                        await asyncio.sleep(1)
            except SQLAlchemyError:
                logger.warning("Verification database operation failed")
                await asyncio.sleep(3)
    finally:
        await broker.aclose()
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
