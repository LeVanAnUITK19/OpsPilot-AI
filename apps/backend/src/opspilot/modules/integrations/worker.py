"""Poll durable discovery jobs and refresh connector health in a separate process."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.connectors.providers import Observation, discover
from opspilot.connectors.transport import ConnectorError, Policy
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.core.errors import ApiError
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.integrations.models import Integration, Job, Mapping, Resource
from opspilot.modules.integrations.service import (
    active_reference,
    apply_probe,
    check_connector,
    connector_admin,
    target_config,
)

logger = logging.getLogger(__name__)


async def claim(engine: AsyncEngine) -> tuple[UUID, datetime] | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        job = await db.scalar(
            select(Job)
            .where(
                Job.kind.startswith("DISCOVERY:"),
                or_(Job.state == "QUEUED", (Job.state == "RUNNING") & (Job.lease_until < now)),
            )
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        deadline = now + timedelta(seconds=45)
        job.state = "RUNNING"
        job.lease_until = deadline
        return job.id, deadline


async def store_observations(
    db: AsyncSession, integration: Integration, rows: list[Observation]
) -> int:
    if len({row["external_uid"] for row in rows}) != len(rows):
        raise ConnectorError("capability", "DUPLICATE_RESOURCE_UID")

    now = datetime.now(UTC)
    for start in range(0, len(rows), 100):
        values = [
            dict(
                row,
                environment_id=integration.environment_id,
                integration_id=integration.id,
                last_seen_at=now,
                stale=False,
            )
            for row in rows[start : start + 100]
        ]
        query = insert(Resource).values(values)
        await db.execute(
            query.on_conflict_do_update(
                index_elements=["environment_id", "integration_id", "external_uid"],
                set_={
                    key: query.excluded[key]
                    for key in (
                        "namespace",
                        "kind",
                        "name",
                        "labels",
                        "last_seen_at",
                        "stale",
                    )
                },
            )
        )

    changed = await db.scalars(
        update(Resource)
        .where(
            Resource.environment_id == integration.environment_id,
            Resource.integration_id == integration.id,
            Resource.last_seen_at < now,
            Resource.stale.is_(False),
        )
        .values(stale=True)
        .returning(Resource.id)
    )
    stale = list(changed)
    if stale:
        await db.execute(
            update(Mapping)
            .where(
                Mapping.environment_id == integration.environment_id,
                Mapping.resource_id.in_(stale),
            )
            .values(verified_at=None, verified_by=None)
        )
    return len(stale)


async def run_job(engine: AsyncEngine, policy: Policy, job_id: UUID, lease: datetime) -> None:
    query = select(Job).where(Job.id == job_id, Job.state == "RUNNING", Job.lease_until == lease)
    async with AsyncSession(engine) as db, db.begin():
        request = await db.scalar(query)
        if request is None:
            return
        if request.requested_by is None:
            return
        integration_id = UUID(request.kind.removeprefix("DISCOVERY:"))
        try:
            integration, scope = await connector_admin(db, request.requested_by, integration_id)
        except ApiError:
            await db.execute(
                update(Job)
                .where(
                    Job.id == job_id,
                    Job.state == "RUNNING",
                    Job.lease_until == lease,
                )
                .values(
                    state="CANCELLED", error_code="SCOPE_REVOKED", lease_until=None, result=None
                )
            )
            return

        job = await db.scalar(query.with_for_update().execution_options(populate_existing=True))
        if job is None:
            return
        request_version = (job.result or {}).get("version")
        job.lease_until = None
        job.result = None
        if (
            job.environment_id != scope.environment_id
            or integration.version != request_version
            or integration.state == "REVOKED"
        ):
            job.state = "CANCELLED"
            job.error_code = "CONNECTOR_CHANGED"
            return

        config = target_config(integration)
        try:
            reference = await active_reference(db, integration)
            target = policy.select(
                job.environment_id, integration.kind, integration.endpoint, config, reference
            )
            rows = await discover(policy, target, config, reference)
            stale = await store_observations(db, integration, rows)
        except (ConnectorError, TimeoutError) as error:
            job.state = "FAILED"
            job.error_code = error.code if isinstance(error, ConnectorError) else "PROVIDER_TIMEOUT"
            return

        job.state = "SUCCEEDED"
        job.error_code = None
        job.result = {"observed": len(rows), "newly_stale": stale}


async def refresh(engine: AsyncEngine, policy: Policy, interval: int) -> bool:
    cutoff = datetime.now(UTC) - timedelta(seconds=interval)
    async with AsyncSession(engine) as db, db.begin():
        integration = await db.scalar(
            select(Integration)
            .join(Environment, Environment.id == Integration.environment_id)
            .join(Project, Project.id == Environment.project_id)
            .where(
                Integration.state != "REVOKED",
                Integration.kind != "ALERTMANAGER",
                Environment.archived.is_(False),
                Project.archived.is_(False),
                or_(Integration.checked_at.is_(None), Integration.checked_at < cutoff),
            )
            .order_by(Integration.checked_at.asc().nulls_first(), Integration.id)
            .limit(1)
            .with_for_update(of=Integration, skip_locked=True)
        )
        if integration is None:
            return False
        check, error = await check_connector(
            policy, integration, await active_reference(db, integration)
        )
        apply_probe(integration, check, error)
        return True


async def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings reads environment variables.
    engine = create_database_engine(settings)
    policy = Policy(
        settings.connector_policy_file,
        settings.connector_secrets_dir,
        settings.cache_analytics_enabled,
    )
    try:
        while True:
            try:
                item = await claim(engine)
                if item:
                    await run_job(engine, policy, *item)
                checked = await refresh(engine, policy, settings.connector_health_seconds)
            except SQLAlchemyError:
                logger.warning("Connector worker database operation failed")
                await asyncio.sleep(5)
            else:
                if not item and not checked:
                    await asyncio.sleep(2)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
