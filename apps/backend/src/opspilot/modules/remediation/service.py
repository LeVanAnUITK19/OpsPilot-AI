import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.core.errors import ApiError, forbidden, not_found
from opspilot.modules.identity.models import Environment, Membership, Project, User
from opspilot.modules.identity.scope import visible_environments
from opspilot.modules.identity.security import digest
from opspilot.modules.incidents.models import Incident, Outbox
from opspilot.modules.incidents.service import record_event
from opspilot.modules.integrations.models import Integration, Job, Resource
from opspilot.modules.remediation.models import (
    VERIFY,
    Approval,
    Execution,
    PolicyVersion,
    Proposal,
    Verification,
    active_proposal,
)
from opspilot.modules.remediation.schemas import ActionView, PolicyConfig, RemediationPolicy


def hash_object(body: dict[str, object]) -> str:
    return digest(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True))


async def can_approve(db: AsyncSession, actor: UUID, env: UUID) -> bool:
    return (
        await db.scalar(
            visible_environments(actor)
            .join(User, User.id == Membership.user_id)
            .where(
                Environment.id == env,
                Environment.stage == "SANDBOX",
                Environment.archived.is_(False),
                Project.archived.is_(False),
                User.active,
                (Membership.role == "APPROVER")
                | ((Membership.role == "ADMIN") & Membership.can_approve),
            )
            .with_only_columns(Environment.id)
        )
        is not None
    )


async def independent_approver(db: AsyncSession, proposal: Proposal, actor: UUID) -> None:
    if actor == proposal.proposer_id or not await can_approve(db, actor, proposal.environment_id):
        raise forbidden()


async def sandbox(db: AsyncSession, env: UUID) -> None:
    valid = await db.scalar(
        select(Environment.id)
        .join(Project, Project.id == Environment.project_id)
        .where(
            Environment.id == env,
            Environment.stage == "SANDBOX",
            Environment.archived.is_(False),
            Project.archived.is_(False),
        )
    )
    if valid is None:
        raise ApiError(403, "POLICY_DENIED", "Restart requires an active sandbox environment.")


async def current_policy(
    db: AsyncSession,
    env: UUID,
    resource: UUID,
    version: int | None = None,
) -> tuple[int, RemediationPolicy]:
    await sandbox(db, env)
    row = await db.scalar(
        select(PolicyVersion).where(PolicyVersion.environment_id == env, PolicyVersion.active)
    )
    if row is None or (version is not None and row.version != version):
        raise ApiError(403, "POLICY_DENIED", "An active matching remediation policy is required.")
    cfg = PolicyConfig.model_validate(row.config).remediation
    if not cfg.enabled or not cfg.allowed_actions or resource not in cfg.allowed_resource_ids:
        raise ApiError(403, "POLICY_DENIED", "Restart is disabled for this resource.")
    return row.version, cfg


async def target(
    db: AsyncSession,
    env: UUID,
    resource_id: UUID,
    *,
    fresh: bool = True,
) -> tuple[Resource, Integration]:
    item = (
        await db.execute(
            select(Resource, Integration)
            .join(
                Integration,
                (Resource.integration_id == Integration.id)
                & (Resource.environment_id == Integration.environment_id),
            )
            .where(
                Resource.id == resource_id,
                Resource.environment_id == env,
                Resource.kind == "Deployment",
                Integration.kind == "KUBERNETES",
                Integration.state == "CONNECTED",
            )
        )
    ).one_or_none()
    if item is None:
        raise not_found()
    resource, integration = item
    if fresh and (
        resource.stale or resource.last_seen_at < datetime.now(UTC) - timedelta(minutes=15)
    ):
        raise ApiError(
            403, "POLICY_DENIED", "Discover a current deployment before attempting remediation."
        )
    return resource, integration


async def cooldown(db: AsyncSession, resource: Resource, seconds: int) -> None:
    last = await db.scalar(
        select(Execution.id)
        .join(
            Proposal,
            (Proposal.id == Execution.proposal_id)
            & (Proposal.environment_id == Execution.environment_id),
        )
        .where(
            Proposal.target_uid == resource.external_uid,
            Execution.status.in_(("SUCCEEDED", "UNKNOWN")),
            Execution.started_at > datetime.now(UTC) - timedelta(seconds=seconds),
        )
        .limit(1)
    )
    if last is not None:
        raise ApiError(409, "INVALID_STATE", "The target is in its restart cooldown.")


async def reserve_target(db: AsyncSession, resource: Resource) -> None:
    # One physical UID can appear under multiple connector inventory records.
    await db.execute(
        select(
            func.pg_advisory_xact_lock(func.hashtextextended("restart:" + resource.external_uid, 0))
        )
    )
    active = await db.scalar(
        select(Proposal.id)
        .where(Proposal.target_uid == resource.external_uid, active_proposal)
        .limit(1)
    )
    if active is not None:
        raise ApiError(
            409, "INVALID_STATE", "This target already has an active or unreconciled restart."
        )


async def proposal_view(db: AsyncSession, row: Proposal) -> ActionView:
    approval = await db.scalar(
        select(Approval).where(
            Approval.environment_id == row.environment_id, Approval.proposal_id == row.id
        )
    )
    execution = await db.scalar(
        select(Execution).where(
            Execution.environment_id == row.environment_id, Execution.proposal_id == row.id
        )
    )
    view = ActionView.model_validate(row)
    if approval:
        view.decision = {
            "approver_id": str(approval.approver_id),
            "decision": approval.decision,
            "reason": approval.reason,
            "created_at": approval.created_at.isoformat(),
        }
    if execution:
        view.execution = {
            "status": execution.status,
            "started_at": execution.started_at.isoformat(),
            "finished_at": execution.finished_at.isoformat() if execution.finished_at else None,
            "result": execution.result,
            "reconciled_at": row.reconciled_at.isoformat() if row.reconciled_at else None,
        }
    return view


async def lock_incident(db: AsyncSession, env: UUID, id: UUID) -> Incident:
    row = await db.scalar(
        select(Incident)
        .where(Incident.environment_id == env, Incident.id == id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found()
    return row


async def transition(
    db: AsyncSession,
    incident: Incident,
    status: str,
    event: str,
    actor: UUID | None,
    payload: dict[str, object],
) -> None:
    incident.status = status
    incident.version += 1
    await record_event(db, incident, event, actor, payload)


def queue(db: AsyncSession, env: UUID, id: UUID, kind: str, actor: UUID | None) -> None:
    db.add_all(
        [
            Job(id=id, environment_id=env, kind=kind, requested_by=actor),
            Outbox(
                environment_id=env,
                job_type=kind,
                payload={"job_id": str(id)},
                idempotency_key=f"{kind}:{id}",
            ),
        ]
    )


async def verify_queue(
    db: AsyncSession,
    incident: Incident,
    profile: str,
    proposal: UUID | None,
    actor: UUID,
) -> Verification:
    row = Verification(
        environment_id=incident.environment_id,
        incident_id=incident.id,
        proposal_id=proposal,
        profile=profile,
    )
    db.add(row)
    await db.flush()
    queue(db, row.environment_id, row.id, VERIFY, actor)
    return row
