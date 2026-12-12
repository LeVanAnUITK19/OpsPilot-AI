import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from opspilot.connectors.transport import ConnectorError
from opspilot.core.config import Settings
from opspilot.core.errors import ApiError, check_unique, forbidden, not_found
from opspilot.modules.agents.service import redact
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.schemas import Page
from opspilot.modules.identity.scope import Paging, paginate
from opspilot.modules.incidents.service import operator_scope
from opspilot.modules.integrations.service import Scope, allowed_envs, audit, scoped
from opspilot.modules.performance.models import ACTIVE, EXECUTE_TEST, Review, Run, Target
from opspilot.modules.performance.policy import rate
from opspilot.modules.performance.schemas import (
    Comparison,
    RunCreate,
    RunView,
    TargetCreate,
    TargetView,
)
from opspilot.modules.performance.service import (
    active_policy,
    approved_target,
    binding,
    command,
    compare,
    connection,
    feature,
    receive,
    sandbox,
    send,
    view,
    visible_run,
)
from opspilot.modules.remediation.router import Key, existing, remember
from opspilot.modules.remediation.schemas import Decision, VersionReason
from opspilot.modules.remediation.service import can_approve, hash_object, queue

router = APIRouter(prefix="/performance", tags=["performance"])
SUBMIT = "/performance/runs"


def settings(request: Request) -> Settings:
    config: Settings = request.app.state.settings
    feature(config)
    return config


async def target_row(db: Db, actor: UUID, id: UUID) -> Target:
    row = await db.scalar(
        select(Target).where(Target.id == id, Target.environment_id.in_(allowed_envs(actor)))
    )
    if row is None:
        raise not_found()
    return row


async def lock_target(db: Db, actor: UUID, id: UUID) -> tuple[Target, Scope]:
    candidate = await target_row(db, actor, id)
    scope = await scoped(db, actor, candidate.environment_id, write=True)
    await sandbox(db, scope.environment_id)
    row = await db.scalar(
        select(Target)
        .where(
            Target.id == id,
            Target.environment_id == scope.environment_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found()
    return row, scope


@router.get("/targets", operation_id="get_performance_targets")
async def list_targets(
    environment_id: UUID, request: Request, actor: Authenticated, db: Db, page: Paging
) -> Page[TargetView]:
    settings(request)
    await scoped(db, actor.user.id, environment_id)
    items, total = await paginate(
        db,
        select(Target)
        .where(Target.environment_id == environment_id)
        .order_by(Target.created_at.desc(), Target.id),
        page,
    )
    return Page(
        items=[TargetView.model_validate(row) for row in items],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.post("/targets", status_code=201, operation_id="post_performance_targets")
async def create_target(
    payload: TargetCreate, request: Request, actor: MutationActor, db: Db
) -> TargetView:
    cfg = settings(request)
    scope = await scoped(db, actor.user.id, payload.environment_id, write=True)
    await sandbox(db, scope.environment_id)
    target = Target(**payload.model_dump())
    approved_target(cfg.performance_policy_file, target, verified=False)
    db.add(target)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "A target with this name already exists.")
    audit(
        db,
        scope,
        actor.user.id,
        "REGISTER_TEST_TARGET",
        "test_target",
        target.id,
        request.state.request_id,
    )
    return TargetView.model_validate(target)


@router.post("/targets/{id}/verify", operation_id="post_performance_targets_id_verify")
async def verify_target(id: UUID, request: Request, actor: MutationActor, db: Db) -> TargetView:
    cfg = settings(request)
    target, scope = await lock_target(db, actor.user.id, id)
    allowed = approved_target(cfg.performance_policy_file, target, verified=False)
    try:
        async with asyncio.timeout(6), connection(cfg.performance_socket) as (reader, writer):
            await send(writer, command(allowed))
            proof = await receive(reader)
    except (OSError, ValueError, TimeoutError):
        raise ApiError(503, "RUNNER_UNAVAILABLE", "The sandbox verifier is unavailable.") from None
    if proof.get("event") != "VERIFIED":
        raise ApiError(
            409, "TARGET_UNVERIFIED", "Sandbox ownership or readiness could not be verified."
        )
    target.active = True
    target.verified_until = datetime.now(UTC) + timedelta(hours=24)
    target.version += 1
    audit(
        db, scope, actor.user.id, "VERIFY_TEST_TARGET", "test_target", id, request.state.request_id
    )
    return TargetView.model_validate(target)


@router.post("/targets/{id}/revoke", operation_id="post_performance_targets_id_revoke")
async def revoke_target(
    id: UUID, payload: VersionReason, request: Request, actor: MutationActor, db: Db
) -> TargetView:
    settings(request)
    target, scope = await lock_target(db, actor.user.id, id)
    if target.version != payload.version:
        raise ApiError(409, "VERSION_CONFLICT", "Refresh the target before revoking it.")
    target.active = False
    target.verified_until = None
    target.version += 1
    audit(
        db, scope, actor.user.id, "REVOKE_TEST_TARGET", "test_target", id, request.state.request_id
    )
    return TargetView.model_validate(target)


@router.get("/runs", operation_id="get_performance_runs")
async def list_runs(
    environment_id: UUID, request: Request, actor: Authenticated, db: Db, page: Paging
) -> Page[RunView]:
    settings(request)
    await scoped(db, actor.user.id, environment_id)
    items, total = await paginate(
        db,
        select(Run)
        .where(Run.environment_id == environment_id)
        .order_by(Run.created_at.desc(), Run.id),
        page,
    )
    return Page(items=[view(row) for row in items], page=page.page, size=page.size, total=total)


@router.post("/runs", status_code=201, operation_id="post_performance_runs")
async def submit(
    payload: RunCreate, request: Request, actor: MutationActor, db: Db, key: Key
) -> RunView:
    cfg = settings(request)
    target = await target_row(db, actor.user.id, payload.target_id)
    scope = await operator_scope(db, actor.user.id, target.environment_id)
    request_hash = hash_object(payload.model_dump(mode="json"))
    replay = await existing(db, actor.user.id, target.environment_id, SUBMIT, key, request_hash)
    if replay is not None:
        return RunView.model_validate(replay)
    # The workspace lock in operator_scope serializes idempotency and environment submissions.
    allowed = approved_target(cfg.performance_policy_file, target)
    policy_version = await active_policy(db, scope.environment_id)
    try:
        rate(payload, allowed)
    except ConnectorError as error:
        raise ApiError(422, error.code, "The requested profile exceeds sandbox limits.") from None
    now = datetime.now(UTC)
    expired = (
        await db.scalars(
            select(Run)
            .where(
                Run.environment_id == scope.environment_id,
                Run.state == "PENDING_APPROVAL",
                Run.expires_at <= now,
            )
            .with_for_update()
        )
    ).all()
    for item in expired:
        item.state, item.finished_at, item.slo_result = "EXPIRED", now, "INCONCLUSIVE"
        item.version += 1
    if expired:
        await db.flush()
    body = binding(payload, target, allowed, policy_version)
    row = Run(
        environment_id=scope.environment_id,
        target_id=target.id,
        requester_id=actor.user.id,
        config=body,
        config_hash=hash_object(body),
        policy_version=policy_version,
        expires_at=now + timedelta(minutes=15),
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "There is already an active run in this environment.")
    audit(
        db,
        scope,
        actor.user.id,
        "SUBMIT_TEST_RUN",
        "performance_run",
        row.id,
        request.state.request_id,
    )
    output = view(row)
    remember(
        db,
        actor.user.id,
        target.environment_id,
        SUBMIT,
        key,
        request_hash,
        201,
        output.model_dump(mode="json"),
    )
    return output


async def lock_run(db: Db, actor: UUID, id: UUID, version: int) -> tuple[Run, Scope]:
    candidate = await visible_run(db, actor, id)
    scope = await operator_scope(db, actor, candidate.environment_id)
    row = await db.scalar(
        select(Run)
        .where(Run.id == id, Run.environment_id == scope.environment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found()
    if row.version != version:
        raise ApiError(409, "VERSION_CONFLICT", "Refresh the test run first.")
    return row, scope


@router.get("/runs/{id}", operation_id="get_performance_runs_id")
async def get_run(id: UUID, request: Request, actor: Authenticated, db: Db) -> RunView:
    settings(request)
    return view(await visible_run(db, actor.user.id, id))


@router.post("/runs/{id}/decision", operation_id="post_performance_runs_id_decision")
async def decide(
    id: UUID, payload: Decision, request: Request, actor: MutationActor, db: Db
) -> RunView:
    cfg = settings(request)
    row, scope = await lock_run(db, actor.user.id, id, payload.version)
    if actor.user.id == row.requester_id or not await can_approve(
        db, actor.user.id, scope.environment_id
    ):
        raise forbidden()
    if row.state != "PENDING_APPROVAL" or row.expires_at <= datetime.now(UTC):
        raise ApiError(409, "INVALID_STATE", "This request is no longer eligible for approval.")
    if row.config_hash != payload.payload_hash:
        raise ApiError(409, "TARGET_CHANGED", "The approved configuration hash must match.")
    if payload.decision == "APPROVE":
        target = await target_row(db, actor.user.id, row.target_id)
        approved = approved_target(cfg.performance_policy_file, target)
        version = await active_policy(db, scope.environment_id)
        if binding(view(row).config, target, approved, version) != row.config:
            raise ApiError(
                409, "TARGET_CHANGED", "Submit a new run for the updated sandbox target."
            )
        row.state = "QUEUED"
        queue(db, row.environment_id, id, EXECUTE_TEST, row.requester_id)
    else:
        row.state, row.slo_result, row.finished_at = "REJECTED", "INCONCLUSIVE", datetime.now(UTC)
    db.add(
        Review(
            environment_id=row.environment_id,
            run_id=id,
            approver_id=actor.user.id,
            decision=payload.decision,
            reason=redact(payload.reason),
            config_hash=row.config_hash,
        )
    )
    row.version += 1
    audit(
        db,
        scope,
        actor.user.id,
        "DECIDE_TEST_RUN",
        "performance_run",
        id,
        request.state.request_id,
        payload.decision,
    )
    return view(row)


@router.post("/runs/{id}/cancel", operation_id="post_performance_runs_id_cancel")
async def cancel(
    id: UUID, payload: VersionReason, request: Request, actor: MutationActor, db: Db
) -> RunView:
    settings(request)
    row, scope = await lock_run(db, actor.user.id, id, payload.version)
    if row.requester_id != actor.user.id and not await can_approve(
        db, actor.user.id, scope.environment_id
    ):
        raise forbidden()
    if row.state not in ACTIVE:
        raise ApiError(409, "INVALID_STATE", "Only an active run can be cancelled.")
    row.cancel_requested = True
    if row.state != "RUNNING":
        row.state, row.slo_result, row.finished_at = "CANCELLED", "INCONCLUSIVE", datetime.now(UTC)
    row.version += 1
    audit(
        db, scope, actor.user.id, "CANCEL_TEST_RUN", "performance_run", id, request.state.request_id
    )
    return view(row)


@router.get("/compare", operation_id="get_performance_compare")
async def compare_runs(
    left: UUID, right: UUID, actor: Authenticated, db: Db, request: Request
) -> Comparison:
    settings(request)
    return compare(
        await visible_run(db, actor.user.id, left), await visible_run(db, actor.user.id, right)
    )
