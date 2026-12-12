"""Claim only committed sandbox jobs and authorize the isolated runner while they are live."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Text, and_, cast, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.connectors.transport import Policy
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.core.errors import ApiError
from opspilot.modules.agents.service import may_operate
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.incidents.models import Outbox
from opspilot.modules.integrations.models import Job
from opspilot.modules.integrations.service import Scope, audit
from opspilot.modules.performance.models import (
    EXECUTE_TEST,
    PERFORMANCE_STREAM,
    Review,
    Run,
    Target,
)
from opspilot.modules.performance.policy import AllowedTarget
from opspilot.modules.performance.scaling import evaluation, observe
from opspilot.modules.performance.schemas import RunCreate
from opspilot.modules.performance.service import (
    active_policy,
    approved_target,
    binding,
    command,
    connection,
    receive,
    send,
    view,
)
from opspilot.modules.remediation.service import can_approve, hash_object

logger = logging.getLogger(__name__)
LEASE = timedelta(seconds=12)


async def emit(db: AsyncSession, row: Run, operation: str, result: str) -> None:
    workspace = await db.scalar(
        select(Project.workspace_id)
        .join(Environment, Environment.project_id == Project.id)
        .where(Environment.id == row.environment_id)
    )
    if workspace is not None:
        audit(
            db,
            Scope(row.environment_id, workspace),
            None,
            operation,
            "performance_run",
            row.id,
            str(row.id),
            result,
        )


async def finish(
    db: AsyncSession,
    row: Run,
    job: Job | None,
    state: str,
    reason: str,
    result: dict[str, object] | None = None,
) -> None:
    result = {
        **(row.result or {}),
        **(result or {}),
        "reason": reason,
        "partial": state != "SUCCEEDED",
    }
    now = datetime.now(UTC)
    result["started_at"] = row.started_at.isoformat() if row.started_at else None
    result["finished_at"] = now.isoformat()
    row.state, row.finished_at, row.result = state, now, result
    row.version += 1
    config = view(row).config
    p95, errors = result.get("p95_ms"), result.get("error_rate")
    if state == "SUCCEEDED" and isinstance(p95, int | float) and isinstance(errors, int | float):
        row.slo_result = (
            "PASS"
            if p95 <= config.thresholds.p95_ms and errors <= config.thresholds.error_rate
            else "FAIL"
        )
    else:
        row.slo_result = "INCONCLUSIVE"
    if job is not None:
        job.state = (
            "SUCCEEDED"
            if state == "SUCCEEDED"
            else "CANCELLED"
            if state == "CANCELLED"
            else "FAILED"
        )
        job.error_code = None if state == "SUCCEEDED" else reason
        job.lease_until = None
    await emit(db, row, "STOP_TEST_RUN", reason)


async def gate(db: AsyncSession, row: Run, settings: Settings) -> tuple[AllowedTarget, RunCreate]:
    if not settings.performance_enabled or row.cancel_requested:
        raise ApiError(409, "RUN_CANCELLED", "Test execution is disabled or cancelled.")
    if row.expires_at <= datetime.now(UTC):
        raise ApiError(409, "APPROVAL_EXPIRED", "Approval has expired.")
    review = await db.scalar(
        select(Review).where(
            Review.run_id == row.id,
            Review.environment_id == row.environment_id,
        )
    )
    if (
        not await may_operate(db, row.requester_id, row.environment_id)
        or review is None
        or review.decision != "APPROVE"
        or review.approver_id == row.requester_id
        or review.config_hash != row.config_hash
        or hash_object(row.config) != row.config_hash
        or not await can_approve(db, review.approver_id, row.environment_id)
    ):
        raise ApiError(403, "SCOPE_REVOKED", "The approved execution grants are no longer valid.")
    target = await db.scalar(
        select(Target).where(
            Target.id == row.target_id,
            Target.environment_id == row.environment_id,
        )
    )
    if target is None:
        raise ApiError(409, "TARGET_UNVERIFIED", "The sandbox target is unavailable.")
    allowed = approved_target(settings.performance_policy_file, target)
    version = await active_policy(db, row.environment_id)
    config = view(row).config
    if binding(config, target, allowed, version) != row.config:
        raise ApiError(409, "TARGET_CHANGED", "The approved sandbox configuration changed.")
    return allowed, config


async def claim(engine: AsyncEngine, settings: Settings) -> UUID | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        if not await db.scalar(select(func.pg_try_advisory_xact_lock(841772690))):
            return None
        expired_request = await db.scalar(
            select(Run)
            .where(Run.state == "PENDING_APPROVAL", Run.expires_at <= now)
            .order_by(Run.expires_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if expired_request is not None:
            await finish(db, expired_request, None, "EXPIRED", "APPROVAL_EXPIRED")
        running = (
            await db.execute(
                select(Run, Job)
                .join(Job, and_(Run.id == Job.id, Run.environment_id == Job.environment_id))
                .where(Run.state == "RUNNING", Job.kind == EXECUTE_TEST)
                .with_for_update(of=(Run, Job))
                .limit(1)
            )
        ).one_or_none()
        if running:
            row, job = running
            if job.lease_until is None or job.lease_until <= now:
                await finish(db, row, job, "ABORTED", "CONTROLLER_LOST")
            return None
        selected = (
            await db.execute(
                select(Run, Job, Outbox.state)
                .join(Job, and_(Run.id == Job.id, Run.environment_id == Job.environment_id))
                .join(
                    Outbox,
                    and_(
                        Run.environment_id == Outbox.environment_id,
                        Outbox.payload["job_id"].astext == cast(Run.id, Text),
                        Outbox.job_type == EXECUTE_TEST,
                    ),
                )
                .where(
                    Run.state == "QUEUED",
                    Job.kind == EXECUTE_TEST,
                    Job.state == "QUEUED",
                    (Outbox.state.in_(("SENT", "DEAD"))) | (Run.expires_at <= now),
                )
                .order_by(Run.created_at)
                .limit(1)
                .with_for_update(of=(Run, Job), skip_locked=True)
            )
        ).one_or_none()
        if selected is None:
            return None
        row, job, dispatch = selected
        if dispatch != "SENT" or row.expires_at <= now:
            expired = row.expires_at <= now
            await finish(
                db,
                row,
                job,
                "EXPIRED" if expired else "FAILED",
                "APPROVAL_EXPIRED" if expired else "BROKER_UNAVAILABLE",
            )
            return None
        try:
            await gate(db, row, settings)
        except ApiError as error:
            await finish(db, row, job, "ABORTED", error.code)
            return None
        row.state, row.started_at, row.runner_id = "RUNNING", now, "private-k6"
        row.version += 1
        job.state, job.lease_until = "RUNNING", now + LEASE
        await emit(db, row, "START_TEST_RUN", "RUNNING")
        return row.id


async def authorize(
    engine: AsyncEngine,
    id: UUID,
    settings: Settings,
    progress: dict[str, object],
) -> tuple[AllowedTarget, RunCreate]:
    async with AsyncSession(engine) as db, db.begin(), asyncio.timeout(2):
        row = await db.get(Run, id, with_for_update=True)
        job = await db.get(Job, id, with_for_update=True)
        if row is None or job is None or row.state != "RUNNING" or job.state != "RUNNING":
            raise ApiError(409, "RUN_CANCELLED", "The run is no longer active.")
        allowed, config = await gate(db, row, settings)
        job.lease_until = datetime.now(UTC) + LEASE
        row.result = {
            **progress,
            "started_at": row.started_at.isoformat() if row.started_at else None,
        }
        return allowed, config


async def sample(
    engine: AsyncEngine,
    policy: Policy,
    allowed: AllowedTarget,
    timeline: list[dict[str, object]],
) -> None:
    try:
        async with AsyncSession(engine) as db, db.begin(), asyncio.timeout(5):
            observed = await observe(db, policy, allowed)
            if observed and len(timeline) < 30:
                timeline.append(observed)
    except (SQLAlchemyError, TimeoutError):
        return


async def execute(engine: AsyncEngine, policy: Policy, settings: Settings, id: UUID) -> None:
    progress: dict[str, object] = {}
    timeline: list[dict[str, object]] = []
    running_sample: asyncio.Task[None] | None = None
    reason = "RUNNER_UNAVAILABLE"
    metrics: dict[str, object] = {}
    try:
        allowed, config = await authorize(engine, id, settings, progress)
        async with (
            asyncio.timeout(config.duration_seconds + 14),
            connection(settings.performance_socket) as (reader, writer),
        ):
            await send(writer, command(allowed, config))
            timer = asyncio.get_running_loop().time
            next_sample = timer()
            stop: str | None = None
            while True:
                async with asyncio.timeout(6):
                    event = await receive(reader)
                if event.get("event") != "PROGRESS":
                    supplied = event.get("reason")
                    reason = stop or (
                        supplied if isinstance(supplied, str) else "RUNNER_UNAVAILABLE"
                    )
                    if event.get("event") == "RESULT":
                        metrics = {
                            key: value
                            for key, value in event.items()
                            if key not in {"event", "reason"}
                        }
                    break
                progress = {key: value for key, value in event.items() if key != "event"}
                if stop is None:
                    try:
                        await authorize(engine, id, settings, progress)
                    except ApiError as error:
                        stop = error.code
                    except (SQLAlchemyError, TimeoutError):
                        stop = "CONTROLLER_LOST"
                try:
                    await send(writer, b"stop" if stop else b"continue")
                except OSError:
                    # A terminal result can already be readable as the runner closes its writer.
                    pass
                if (
                    stop is None
                    and timer() >= next_sample
                    and (running_sample is None or running_sample.done())
                ):
                    running_sample = asyncio.create_task(sample(engine, policy, allowed, timeline))
                    next_sample = timer() + 5
    except ApiError as error:
        reason = error.code
    except (OSError, ValueError, TimeoutError, SQLAlchemyError):
        reason = "CONTROLLER_LOST"
    finally:
        if running_sample is not None:
            running_sample.cancel()
            await asyncio.gather(running_sample, return_exceptions=True)
    async with AsyncSession(engine) as db, db.begin():
        row = await db.get(Run, id, with_for_update=True)
        job = await db.get(Job, id, with_for_update=True)
        if row is None or row.state != "RUNNING":
            return
        if row.cancel_requested:
            reason = "RUN_CANCELLED"
        state = (
            "SUCCEEDED"
            if reason == "COMPLETED"
            else "CANCELLED"
            if reason == "RUN_CANCELLED"
            else "FAILED"
            if reason == "K6_FAILED"
            else "ABORTED"
        )
        await finish(
            db,
            row,
            job,
            state,
            reason,
            {
                **progress,
                **metrics,
                "scaling_timeline": timeline,
                "scaling": evaluation(timeline),
            },
        )


async def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # Read from the controller container environment.
    if not settings.performance_enabled:
        return
    engine = create_database_engine(settings)
    policy = Policy(settings.connector_policy_file, settings.connector_secrets_dir)
    broker = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        socket_connect_timeout=2,
        socket_timeout=3,
    )
    try:
        while True:
            try:
                id = await claim(engine, settings)
                if id is not None:
                    await execute(engine, policy, settings, id)
                else:
                    await broker.xread({PERFORMANCE_STREAM: "$"}, block=1_000, count=1)
            except (SQLAlchemyError, RedisError, OSError):
                logger.warning("Performance controller temporarily unavailable")
                await asyncio.sleep(1)
    finally:
        await broker.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
