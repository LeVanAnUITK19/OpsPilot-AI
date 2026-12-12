"""Dedicated runtime for a single allowlisted Kubernetes mutation."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Text, cast, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.core.errors import ApiError
from opspilot.modules.agents.service import may_operate
from opspilot.modules.identity.models import Environment, Project, Workspace
from opspilot.modules.incidents.models import Outbox
from opspilot.modules.incidents.relay import REMEDIATION_STREAMS
from opspilot.modules.integrations.models import Integration, Job, Resource
from opspilot.modules.integrations.schemas import Config
from opspilot.modules.integrations.service import Scope, active_reference, audit
from opspilot.modules.remediation.kubernetes import deployment_path, inspect_deployment, restart
from opspilot.modules.remediation.models import EXECUTE, Approval, Execution, Proposal
from opspilot.modules.remediation.service import (
    can_approve,
    cooldown,
    current_policy,
    hash_object,
    lock_incident,
    target,
    transition,
    verify_queue,
)

logger = logging.getLogger(__name__)
LEASE = timedelta(seconds=35)
PATCH_BUDGET = timedelta(seconds=5)


async def execution_gate(db: AsyncSession, row: Proposal, job: Job) -> tuple[Resource, Integration]:
    if job.environment_id != row.environment_id or row.expires_at <= datetime.now(UTC):
        raise ApiError(409, "APPROVAL_EXPIRED", "The action has expired.")
    if not await may_operate(db, row.proposer_id, row.environment_id):
        raise ApiError(403, "POLICY_DENIED", "The proposer lost access.")
    approval = await db.scalar(
        select(Approval).where(
            Approval.proposal_id == row.id, Approval.environment_id == row.environment_id
        )
    )
    if (
        approval is None
        or approval.decision != "APPROVE"
        or approval.approver_id == row.proposer_id
        or job.requested_by != approval.approver_id
        or approval.payload_hash != row.payload_hash
        or not await can_approve(db, approval.approver_id, row.environment_id)
    ):
        raise ApiError(403, "POLICY_DENIED", "Independent approval is no longer valid.")
    if hash_object(row.payload) != row.payload_hash:
        raise ApiError(409, "TARGET_CHANGED", "The approved payload no longer matches.")
    _, policy = await current_policy(db, row.environment_id, row.resource_id, row.policy_version)
    resource, integration = await target(db, row.environment_id, row.resource_id)
    if (
        resource.external_uid != row.target_uid
        or row.payload.get("resource_id") != str(resource.id)
        or row.payload.get("target_uid") != row.target_uid
        or row.payload.get("target_name") != resource.name
        or row.payload.get("target_namespace") != resource.namespace
        or row.payload.get("expected_resource_version") != row.expected_resource_version
        or row.payload.get("environment_id") != str(row.environment_id)
        or row.payload.get("incident_id") != str(row.incident_id)
        or row.payload.get("policy_version") != row.policy_version
        or row.payload.get("id") != str(row.id)
        or row.payload.get("action_type") != "restart_deployment"
    ):
        raise ApiError(409, "TARGET_CHANGED", "The deployment no longer matches the proposal.")
    await cooldown(db, resource, policy.cooldown_seconds)
    return resource, integration


async def log_result(db: AsyncSession, row: Proposal, operation: str, result: str) -> None:
    workspace = await db.scalar(
        select(Project.workspace_id)
        .join(Environment, Project.id == Environment.project_id)
        .where(Environment.id == row.environment_id)
    )
    if workspace is not None:
        audit(
            db,
            Scope(row.environment_id, workspace),
            None,
            operation,
            "action",
            row.id,
            str(row.id),
            result,
        )


async def complete(
    db: AsyncSession,
    row: Proposal,
    job: Job | None,
    status: str,
    error: str | None,
    execution: Execution | None = None,
) -> None:
    incident = await lock_incident(db, row.environment_id, row.incident_id)
    row.status = status
    row.version += 1
    if execution is not None:
        execution.status = status
        execution.finished_at = datetime.now(UTC)
        execution.result = {"error_code": error, "correlation_id": str(row.id)}
    if job is not None:
        job.state = "SUCCEEDED" if status == "SUCCEEDED" else "FAILED"
        job.error_code = error
        job.lease_until = None
    details: dict[str, object] = {"action_id": str(row.id), "error_code": error}
    if status == "SUCCEEDED" and incident.status == "REMEDIATING" and job and job.requested_by:
        profile = str(row.payload["verification_profile"])
        verify = await verify_queue(db, incident, profile, row.id, job.requested_by)
        details["verification_id"] = str(verify.id)
        await transition(db, incident, "VERIFYING", "ACTION_SUCCEEDED", None, details)
    elif incident.status in {"WAITING_APPROVAL", "REMEDIATING"}:
        await transition(db, incident, "TRIAGED", f"ACTION_{status}", None, details)
    await log_result(db, row, "RESTART_RESULT", status)


async def sweep(db: AsyncSession) -> None:
    now = datetime.now(UTC)
    pending = await db.scalar(
        select(Proposal)
        .where(Proposal.status == "PENDING", Proposal.expires_at <= now)
        .order_by(Proposal.expires_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if pending:
        await complete(db, pending, None, "EXPIRED", "APPROVAL_EXPIRED")


async def claim(engine: AsyncEngine) -> UUID | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        await sweep(db)
        result = (
            await db.execute(
                select(Job, Proposal, Outbox.state)
                .join(
                    Proposal,
                    (Proposal.id == Job.id) & (Proposal.environment_id == Job.environment_id),
                )
                .join(
                    Outbox,
                    (Outbox.idempotency_key == EXECUTE + ":" + cast(Job.id, Text))
                    & (Outbox.environment_id == Job.environment_id),
                )
                .where(
                    Job.kind == EXECUTE,
                    (
                        (Job.state == "QUEUED")
                        & (Outbox.state.in_(("SENT", "DEAD")) | (Proposal.expires_at <= now))
                    )
                    | ((Job.state == "RUNNING") & (Job.lease_until <= now)),
                )
                .order_by(Job.created_at, Job.id)
                .limit(1)
                .with_for_update(of=(Job, Proposal), skip_locked=True)
            )
        ).one_or_none()
        if result is None:
            return None
        job, row, dispatch = result
        if job.state == "RUNNING":
            execution = await db.scalar(
                select(Execution).where(
                    Execution.proposal_id == row.id, Execution.environment_id == row.environment_id
                )
            )
            if row.status == "EXECUTING" and execution is not None:
                await complete(db, row, job, "UNKNOWN", "EXECUTOR_LEASE_EXPIRED", execution)
            else:
                job.state = "FAILED"
                job.error_code = "INVALID_STATE"
                job.lease_until = None
            return None
        if row.status != "APPROVED":
            job.state = "CANCELLED"
            return None
        if dispatch == "DEAD" or row.expires_at <= now:
            await complete(
                db,
                row,
                job,
                "EXPIRED" if row.expires_at <= now else "FAILED",
                "APPROVAL_EXPIRED" if row.expires_at <= now else "BROKER_UNAVAILABLE",
            )
            return None
        incident = await lock_incident(db, row.environment_id, row.incident_id)
        try:
            if incident.status != "WAITING_APPROVAL":
                raise ApiError(409, "INVALID_STATE", "Incident state changed.")
            await execution_gate(db, row, job)
        except ApiError as issue:
            await complete(
                db,
                row,
                job,
                "EXPIRED" if issue.code == "APPROVAL_EXPIRED" else "FAILED",
                issue.code,
            )
            return None
        row.status = "EXECUTING"
        row.version += 1
        job.state = "RUNNING"
        job.lease_until = now + LEASE
        db.add(
            Execution(
                environment_id=row.environment_id,
                proposal_id=row.id,
                status="EXECUTING",
                external_correlation_id=str(row.id),
                started_at=now,
            )
        )
        await transition(
            db, incident, "REMEDIATING", "ACTION_EXECUTING", None, {"action_id": str(row.id)}
        )
        await log_result(db, row, "CLAIM_RESTART", "EXECUTING")
        return job.id


async def dispatch(
    engine: AsyncEngine, policy: Policy, reference: str | None, id: UUID
) -> tuple[str, str | None]:
    async with AsyncSession(engine, expire_on_commit=False) as db, db.begin():
        job = await db.get(Job, id)
        row = await db.get(Proposal, id)
        if (
            job is None
            or row is None
            or job.kind != EXECUTE
            or job.state != "RUNNING"
            or row.status != "EXECUTING"
        ):
            return "FAILED", "INVALID_STATE"
        # Serialize against permission and policy changes while authorizing this dispatch.
        workspace = await db.scalar(
            select(Project.workspace_id)
            .join(Environment, Project.id == Environment.project_id)
            .where(Environment.id == row.environment_id)
        )
        await db.scalar(select(Workspace.id).where(Workspace.id == workspace).with_for_update())
        resource, integration = await execution_gate(db, row, job)
        resource_version = row.expected_resource_version
        lease = job.lease_until
        if reference is None or reference == await active_reference(db, integration):
            return "FAILED", "EXECUTOR_IDENTITY_REQUIRED"
        target_config = Config(namespace_allowlist=[resource.namespace])
        endpoint = policy.select(
            row.environment_id, "KUBERNETES", integration.endpoint, target_config, reference
        )
    # The claim is already durable. No external request is retried here.
    async with reader(policy, endpoint, reference) as client:
        try:
            inspected = inspect_deployment(
                await client.read(deployment_path(resource), {}), resource, for_write=True
            )
        except ConnectorError as error:
            return "FAILED", error.code
        if inspected.version != resource_version:
            return "FAILED", "TARGET_CHANGED"
        async with AsyncSession(engine) as check_db, check_db.begin():
            await check_db.scalar(
                select(Workspace.id).where(Workspace.id == workspace).with_for_update()
            )
            current_job = await check_db.get(Job, id)
            current_action = await check_db.get(Proposal, id)
            if (
                current_job is None
                or current_action is None
                or current_job.state != "RUNNING"
                or current_action.status != "EXECUTING"
                or current_job.lease_until != lease
                or lease is None
                or lease <= datetime.now(UTC) + PATCH_BUDGET
            ):
                return "FAILED", "EXECUTOR_LEASE_EXPIRED"
            latest_resource, latest_integration = await execution_gate(
                check_db, current_action, current_job
            )
            if (
                latest_resource.id != resource.id
                or latest_integration.id != integration.id
                or latest_integration.endpoint != integration.endpoint
                or current_action.expected_resource_version != inspected.version
            ):
                return "FAILED", "TARGET_CHANGED"
            approval_deadline = current_action.expires_at
        if approval_deadline <= datetime.now(UTC):
            return "FAILED", "APPROVAL_EXPIRED"
        if lease <= datetime.now(UTC) + PATCH_BUDGET:
            return "FAILED", "EXECUTOR_LEASE_EXPIRED"
        return await restart(client, resource, inspected, id)


async def execute(engine: AsyncEngine, policy: Policy, reference: str | None, id: UUID) -> None:
    try:
        status, error = await dispatch(engine, policy, reference, id)
    except (ApiError, ConnectorError) as issue:
        status, error = "FAILED", issue.code
    async with AsyncSession(engine) as db, db.begin():
        row = await db.scalar(
            select(Proposal)
            .where(Proposal.id == id, Proposal.status == "EXECUTING")
            .with_for_update()
        )
        if row is None:
            return
        job = await db.scalar(
            select(Job)
            .where(
                Job.id == id,
                Job.environment_id == row.environment_id,
                Job.kind == EXECUTE,
                Job.state == "RUNNING",
            )
            .with_for_update()
        )
        execution = await db.scalar(
            select(Execution).where(
                Execution.proposal_id == id, Execution.environment_id == row.environment_id
            )
        )
        if execution is None or job is None:
            return
        await complete(db, row, job, status, error, execution)


async def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # Settings are loaded from the environment.
    engine = create_database_engine(settings)
    policy = Policy(settings.executor_policy_file, settings.executor_secrets_dir)
    broker = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        while True:
            try:
                id = await claim(engine)
                if id is not None:
                    await execute(engine, policy, settings.executor_secret_ref, id)
                else:
                    try:
                        await broker.xread({REMEDIATION_STREAMS[EXECUTE]: "$"}, count=1, block=1000)
                    except RedisError:
                        await asyncio.sleep(1)
            except SQLAlchemyError:
                # If a write was in flight, the lease watchdog records UNKNOWN.
                logger.warning("Executor database operation failed")
                await asyncio.sleep(3)
    finally:
        await broker.aclose()
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
