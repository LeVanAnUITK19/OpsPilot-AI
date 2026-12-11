from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from opspilot.connectors.transport import ConnectorError
from opspilot.core.errors import ApiError, check_unique, forbidden, not_found
from opspilot.modules.agents.models import Evidence, Investigation, ToolExecution
from opspilot.modules.agents.service import redact
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.schemas import Page
from opspilot.modules.identity.scope import Paging, paginate, require_workspace
from opspilot.modules.incidents.service import operator_scope, scoped_incident
from opspilot.modules.integrations.models import Idempotency, Resource
from opspilot.modules.integrations.router import ConnectorPolicy
from opspilot.modules.integrations.schemas import JobAccepted
from opspilot.modules.integrations.service import active_reference, allowed_envs, audit, scoped
from opspilot.modules.remediation.kubernetes import observe
from opspilot.modules.remediation.models import (
    EXECUTE,
    Approval,
    PolicyVersion,
    Proposal,
    Verification,
)
from opspilot.modules.remediation.report import present_report
from opspilot.modules.remediation.schemas import (
    ActionCreate,
    ActionView,
    Decision,
    PolicyCreate,
    PolicyView,
    ReportView,
    Status,
    VerificationView,
    VerifyCreate,
    VersionReason,
)
from opspilot.modules.remediation.service import (
    cooldown,
    current_policy,
    hash_object,
    independent_approver,
    lock_incident,
    proposal_view,
    queue,
    reserve_target,
    sandbox,
    target,
    transition,
    verify_queue,
)

router = APIRouter(tags=["remediation"])
Key = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[\x21-\x7e]+$")
]


async def existing(
    db: Db, actor: UUID, scope: UUID, route: str, key: str, fingerprint: str
) -> dict[str, object] | None:
    row = await db.scalar(
        select(Idempotency).where(
            Idempotency.actor_id == actor,
            Idempotency.scope_key == str(scope),
            Idempotency.route == route,
            Idempotency.key == key,
        )
    )
    if row is None:
        return None
    if row.expires_at <= datetime.now(UTC):
        await db.delete(row)
        await db.flush()
        return None
    if row.request_hash != fingerprint:
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "This key belongs to a different request.")
    return row.response


def remember(
    db: Db,
    actor: UUID,
    scope: UUID,
    route: str,
    key: str,
    fingerprint: str,
    status: int,
    response: dict[str, object],
) -> None:
    db.add(
        Idempotency(
            actor_id=actor,
            scope_key=str(scope),
            route=route,
            key=key,
            request_hash=fingerprint,
            response_status=status,
            response=response,
            expires_at=datetime.now(UTC) + timedelta(hours=24),
        )
    )


async def read_action(db: Db, actor: UUID, id: UUID) -> Proposal:
    row = await db.scalar(
        select(Proposal).where(
            Proposal.id == id,
            Proposal.environment_id.in_(allowed_envs(actor)),
        )
    )
    if row is None:
        raise not_found()
    return row


async def lock_action(db: Db, env: UUID, id: UUID, version: int) -> Proposal:
    result = await db.scalar(
        select(Proposal)
        .where(Proposal.id == id, Proposal.environment_id == env)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if result is None:
        raise not_found()
    if result.version != version:
        raise ApiError(409, "VERSION_CONFLICT", "Refresh the proposal before deciding.")
    return result


@router.get("/admin/policies", operation_id="get_admin_policies")
async def policies(
    environment_id: UUID, actor: Authenticated, db: Db, page: Paging
) -> Page[PolicyView]:
    scope = await scoped(db, actor.user.id, environment_id)
    await require_workspace(db, actor.user.id, scope.workspace_id, admin=True)
    query = select(PolicyVersion).where(PolicyVersion.environment_id == environment_id)
    rows, total = await paginate(db, query.order_by(PolicyVersion.version.desc()), page)
    return Page(
        items=[PolicyView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.post("/admin/policies", status_code=201, operation_id="post_admin_policies")
async def set_policy(
    payload: PolicyCreate, actor: MutationActor, db: Db, request: Request
) -> PolicyView:
    scope = await scoped(db, actor.user.id, payload.environment_id, write=True)
    await sandbox(db, scope.environment_id)
    ids = set(payload.config.remediation.allowed_resource_ids)
    if ids and ids != set(
        await db.scalars(
            select(Resource.id).where(
                Resource.id.in_(ids),
                Resource.environment_id == scope.environment_id,
                Resource.kind == "Deployment",
                Resource.stale.is_(False),
            )
        )
    ):
        raise not_found()
    latest = await db.scalar(
        select(PolicyVersion.version)
        .where(PolicyVersion.environment_id == scope.environment_id)
        .order_by(PolicyVersion.version.desc())
        .limit(1)
    )
    await db.execute(
        update(PolicyVersion)
        .where(
            PolicyVersion.environment_id == scope.environment_id,
            PolicyVersion.active,
        )
        .values(active=False)
    )
    row = PolicyVersion(
        environment_id=scope.environment_id,
        version=(latest or 0) + 1,
        active=True,
        config=payload.config.model_dump(mode="json"),
    )
    db.add(row)
    await db.flush()
    audit(
        db,
        scope,
        actor.user.id,
        "ACTIVATE_REMEDIATION_POLICY",
        "policy",
        row.id,
        request.state.request_id,
    )
    return PolicyView.model_validate(row)


@router.post("/incidents/{id}/actions", status_code=201, operation_id="post_incidents_id_actions")
async def propose(
    id: UUID,
    payload: ActionCreate,
    actor: MutationActor,
    db: Db,
    request: Request,
    key: Key,
    connector: ConnectorPolicy,
) -> ActionView:
    candidate = await scoped_incident(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, candidate.environment_id)
    route = "/incidents/{id}/actions"
    fingerprint = hash_object(payload.model_dump(mode="json"))
    replay = await existing(db, actor.user.id, id, route, key, fingerprint)
    if replay is not None:
        return ActionView.model_validate(replay)
    incident = await lock_incident(db, scope.environment_id, id)
    if incident.status != "TRIAGED" or incident.resource_id != payload.resource_id:
        raise ApiError(
            409, "INVALID_STATE", "Select the deployment attached to a triaged incident."
        )
    resource, integration = await target(db, scope.environment_id, payload.resource_id)
    policy_version, policy = await current_policy(db, scope.environment_id, resource.id)
    await reserve_target(db, resource)
    await cooldown(db, resource, policy.cooldown_seconds)
    ids = set(payload.evidence_ids)
    evidence = await db.scalars(
        select(Evidence.id)
        .join(
            ToolExecution,
            (ToolExecution.id == Evidence.tool_execution_id)
            & (ToolExecution.environment_id == Evidence.environment_id),
        )
        .join(
            Investigation,
            (Investigation.id == ToolExecution.run_id)
            & (Investigation.environment_id == ToolExecution.environment_id),
        )
        .where(
            Evidence.id.in_(ids),
            Evidence.environment_id == scope.environment_id,
            Investigation.incident_id == id,
            Investigation.state == "SUCCEEDED",
            ToolExecution.status.in_(("OK", "TRUNCATED")),
        )
    )
    if ids != set(evidence):
        raise not_found()
    try:
        checked = await observe(
            connector,
            integration,
            await active_reference(db, integration),
            resource,
            for_write=True,
        )
    except (ConnectorError, TimeoutError) as error:
        raise ApiError(
            422, "TARGET_NOT_AUTHORIZED", "The sandbox target could not be confirmed."
        ) from error
    expires = datetime.now(UTC) + timedelta(seconds=policy.approval_ttl_seconds)
    action_id = uuid4()
    body = {
        **payload.model_dump(mode="json"),
        "reason": redact(payload.reason),
        "expected_outcome": redact(payload.expected_outcome),
        "id": str(action_id),
        "environment_id": str(scope.environment_id),
        "incident_id": str(id),
        "proposer_id": str(actor.user.id),
        "target_uid": resource.external_uid,
        "target_namespace": resource.namespace,
        "target_name": resource.name,
        "expected_resource_version": checked.version,
        "policy_version": policy_version,
        "expires_at": expires.isoformat(),
    }
    row = Proposal(
        id=action_id,
        environment_id=scope.environment_id,
        incident_id=id,
        proposer_id=actor.user.id,
        resource_id=resource.id,
        action_type=payload.action_type,
        payload=body,
        payload_hash=hash_object(body),
        target_uid=resource.external_uid,
        expected_resource_version=checked.version,
        policy_version=policy_version,
        expires_at=expires,
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "An active or unreconciled proposal already exists.")
        raise
    await transition(
        db,
        incident,
        "WAITING_APPROVAL",
        "ACTION_PROPOSED",
        actor.user.id,
        {"action_id": str(row.id)},
    )
    audit(db, scope, actor.user.id, "PROPOSE_RESTART", "action", row.id, request.state.request_id)
    view = ActionView.model_validate(row)
    remember(db, actor.user.id, id, route, key, fingerprint, 201, view.model_dump(mode="json"))
    return view


@router.get("/actions", operation_id="get_actions")
async def actions(
    environment_id: UUID, actor: Authenticated, db: Db, page: Paging, status: Status | None = None
) -> Page[ActionView]:
    await scoped(db, actor.user.id, environment_id)
    query = select(Proposal).where(Proposal.environment_id == environment_id)
    if status:
        query = query.where(Proposal.status == status)
    rows, total = await paginate(
        db, query.order_by(Proposal.created_at.desc(), Proposal.id.desc()), page
    )
    return Page(
        items=[await proposal_view(db, row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.get("/actions/{id}", operation_id="get_actions_id")
async def action(id: UUID, actor: Authenticated, db: Db) -> ActionView:
    return await proposal_view(db, await read_action(db, actor.user.id, id))


@router.post("/actions/{id}/decision", operation_id="post_actions_id_decision")
async def decide(
    id: UUID, payload: Decision, actor: MutationActor, db: Db, request: Request
) -> ActionView:
    candidate = await read_action(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, candidate.environment_id)
    row = await lock_action(db, scope.environment_id, id, payload.version)
    await independent_approver(db, row, actor.user.id)
    incident = await lock_incident(db, row.environment_id, row.incident_id)
    if row.status != "PENDING" or incident.status != "WAITING_APPROVAL":
        raise ApiError(409, "INVALID_STATE", "The proposal is no longer pending.")
    if row.expires_at <= datetime.now(UTC):
        raise ApiError(409, "APPROVAL_EXPIRED", "The proposal has expired.")
    if row.payload_hash != payload.payload_hash or hash_object(row.payload) != row.payload_hash:
        raise ApiError(409, "TARGET_CHANGED", "The approved payload no longer matches.")
    if payload.decision == "APPROVE":
        await current_policy(db, row.environment_id, row.resource_id, row.policy_version)
        row.status = "APPROVED"
        queue(db, row.environment_id, row.id, EXECUTE, actor.user.id)
    else:
        row.status = "REJECTED"
    row.version += 1
    db.add(
        Approval(
            environment_id=row.environment_id,
            proposal_id=id,
            approver_id=actor.user.id,
            decision=payload.decision,
            reason=redact(payload.reason),
            payload_hash=row.payload_hash,
        )
    )
    await transition(
        db,
        incident,
        "WAITING_APPROVAL" if row.status == "APPROVED" else "TRIAGED",
        f"ACTION_{row.status}",
        actor.user.id,
        {"action_id": str(id)},
    )
    audit(
        db,
        scope,
        actor.user.id,
        "DECIDE_RESTART",
        "action",
        id,
        request.state.request_id,
        row.status,
    )
    return await proposal_view(db, row)


@router.post("/actions/{id}/cancel", operation_id="post_actions_id_cancel")
async def cancel(
    id: UUID, payload: VersionReason, actor: MutationActor, db: Db, request: Request
) -> ActionView:
    candidate = await read_action(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, candidate.environment_id)
    row = await lock_action(db, scope.environment_id, id, payload.version)
    if row.proposer_id != actor.user.id:
        raise forbidden()
    if row.status != "PENDING":
        raise ApiError(
            409, "INVALID_STATE", "Only a pending proposal can be cancelled by its proposer."
        )
    incident = await lock_incident(db, row.environment_id, row.incident_id)
    row.status = "CANCELLED"
    row.version += 1
    await transition(
        db,
        incident,
        "TRIAGED",
        "ACTION_CANCELLED",
        actor.user.id,
        {"action_id": str(id), "reason": redact(payload.reason)},
    )
    audit(db, scope, actor.user.id, "CANCEL_RESTART", "action", id, request.state.request_id)
    return await proposal_view(db, row)


@router.post("/actions/{id}/reconcile", operation_id="post_actions_id_reconcile")
async def reconcile(
    id: UUID,
    payload: VersionReason,
    actor: MutationActor,
    db: Db,
    request: Request,
    connector: ConnectorPolicy,
) -> ActionView:
    candidate = await read_action(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, candidate.environment_id)
    row = await lock_action(db, scope.environment_id, id, payload.version)
    await independent_approver(db, row, actor.user.id)
    if row.status != "UNKNOWN" or row.reconciled_at is not None:
        raise ApiError(409, "INVALID_STATE", "Only an unreconciled unknown outcome is eligible.")
    incident = await lock_incident(db, row.environment_id, row.incident_id)
    if incident.status != "TRIAGED":
        raise ApiError(409, "INVALID_STATE", "Reconciliation requires a triaged incident.")
    resource, integration = await target(db, row.environment_id, row.resource_id, fresh=False)
    if resource.external_uid != row.target_uid:
        raise ApiError(409, "TARGET_CHANGED", "The original deployment must be observed.")
    try:
        checked = await observe(
            connector, integration, await active_reference(db, integration), resource
        )
    except (ConnectorError, TimeoutError) as error:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "Could not observe the original deployment."
        ) from error
    row.reconciled_at = datetime.now(UTC)
    row.version += 1
    await transition(
        db,
        incident,
        incident.status,
        "ACTION_RECONCILED",
        actor.user.id,
        {
            "action_id": str(id),
            "source": "Kubernetes",
            "observed_at": row.reconciled_at.isoformat(),
            "restart_marker_seen": checked.marker == str(id),
            "ready": checked.ready,
            "reason": redact(payload.reason),
        },
    )
    audit(db, scope, actor.user.id, "RECONCILE_RESTART", "action", id, request.state.request_id)
    return await proposal_view(db, row)


@router.post(
    "/incidents/{id}/verifications", status_code=202, operation_id="post_incidents_id_verifications"
)
async def verify(
    id: UUID, payload: VerifyCreate, actor: MutationActor, db: Db, request: Request, key: Key
) -> JobAccepted:
    candidate = await scoped_incident(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, candidate.environment_id)
    route = "/incidents/{id}/verifications"
    fingerprint = hash_object(payload.model_dump(mode="json"))
    replay = await existing(db, actor.user.id, id, route, key, fingerprint)
    if replay is not None:
        return JobAccepted.model_validate(replay)
    incident = await lock_incident(db, scope.environment_id, id)
    if incident.status != "TRIAGED" or incident.resource_id is None:
        raise ApiError(409, "INVALID_STATE", "A triaged incident with a deployment is required.")
    unresolved = await db.scalar(
        select(Proposal.id)
        .where(
            Proposal.environment_id == scope.environment_id,
            Proposal.incident_id == id,
            Proposal.status == "UNKNOWN",
            Proposal.reconciled_at.is_(None),
        )
        .limit(1)
    )
    if unresolved is not None:
        raise ApiError(409, "INVALID_STATE", "Reconcile the unknown restart outcome first.")
    await target(db, scope.environment_id, incident.resource_id)
    restart = await db.scalar(
        select(Proposal)
        .where(
            Proposal.environment_id == scope.environment_id,
            Proposal.incident_id == id,
            Proposal.resource_id == incident.resource_id,
            Proposal.status == "SUCCEEDED",
        )
        .order_by(Proposal.created_at.desc(), Proposal.id.desc())
        .limit(1)
    )
    if restart is not None and payload.profile != restart.payload.get("verification_profile"):
        raise ApiError(
            409, "INVALID_STATE", "Retry using the verification profile approved for the restart."
        )
    row = await verify_queue(
        db, incident, payload.profile, restart.id if restart else None, actor.user.id
    )
    await transition(
        db,
        incident,
        "VERIFYING",
        "VERIFICATION_QUEUED",
        actor.user.id,
        {"verification_id": str(row.id)},
    )
    audit(
        db,
        scope,
        actor.user.id,
        "QUEUE_VERIFICATION",
        "verification",
        row.id,
        request.state.request_id,
    )
    accepted = JobAccepted(id=row.id, state="PENDING", poll_url=f"/api/v1/verifications/{row.id}")
    remember(db, actor.user.id, id, route, key, fingerprint, 202, accepted.model_dump(mode="json"))
    return accepted


@router.get("/verifications/{id}", operation_id="get_verifications_id")
async def verification(id: UUID, actor: Authenticated, db: Db) -> VerificationView:
    row = await db.scalar(
        select(Verification).where(
            Verification.id == id,
            Verification.environment_id.in_(allowed_envs(actor.user.id)),
        )
    )
    if row is None:
        raise not_found()
    return VerificationView.model_validate(row)


@router.get("/incidents/{id}/report", operation_id="get_incidents_id_report")
async def report(id: UUID, actor: Authenticated, db: Db) -> ReportView:
    incident = await scoped_incident(db, actor.user.id, id)
    return await present_report(db, incident)
