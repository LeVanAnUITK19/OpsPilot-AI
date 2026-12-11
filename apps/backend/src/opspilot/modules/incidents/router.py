from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request
from sqlalchemy import select

from opspilot.core.errors import ApiError, not_found
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.schemas import Page
from opspilot.modules.identity.scope import Paging, paginate, require_workspace
from opspilot.modules.identity.security import digest
from opspilot.modules.incidents.models import Incident, IncidentEvent
from opspilot.modules.incidents.schemas import (
    AuditView,
    CloseIncident,
    CreateIncident,
    EventView,
    IncidentView,
    Severity,
    Status,
    UpdateIncident,
)
from opspilot.modules.incidents.service import (
    lock_incident,
    operator_scope,
    present,
    record_event,
    scoped_incident,
)
from opspilot.modules.integrations.models import Audit, Idempotency, Resource
from opspilot.modules.integrations.service import audit, scoped

router = APIRouter(tags=["incidents"])


@router.get("/incidents", operation_id="get_incidents")
async def list_incidents(
    environment_id: UUID,
    actor: Authenticated,
    db: Db,
    page: Paging,
    status: Status | None = None,
    severity: Severity | None = None,
) -> Page[IncidentView]:
    await scoped(db, actor.user.id, environment_id)
    query = select(Incident).where(Incident.environment_id == environment_id)
    if status is not None:
        query = query.where(Incident.status == status)
    if severity is not None:
        query = query.where(Incident.severity == severity)
    rows, total = await paginate(
        db, query.order_by(Incident.created_at.desc(), Incident.id.desc()), page
    )
    return Page(items=[present(row) for row in rows], page=page.page, size=page.size, total=total)


@router.post("/incidents", operation_id="post_incidents", status_code=201)
async def create_incident(
    payload: CreateIncident,
    actor: MutationActor,
    db: Db,
    request: Request,
    key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[\x21-\x7e]+$"),
    ],
) -> IncidentView:
    scope = await operator_scope(db, actor.user.id, payload.environment_id)
    now = datetime.now(UTC)
    payload.window.start = payload.window.start.astimezone(UTC)
    payload.window.end = payload.window.end.astimezone(UTC)
    request_hash = digest(payload.model_dump_json())
    existing = await db.scalar(
        select(Idempotency).where(
            Idempotency.actor_id == actor.user.id,
            Idempotency.scope_key == str(scope.environment_id),
            Idempotency.route == "/incidents",
            Idempotency.key == key,
        )
    )
    if existing is not None:
        if existing.expires_at > now:
            if existing.request_hash != request_hash:
                raise ApiError(
                    409, "IDEMPOTENCY_CONFLICT", "This key belongs to a different request."
                )
            return IncidentView.model_validate(existing.response)
        await db.delete(existing)
        await db.flush()
    if payload.resource_id is not None:
        resource = await db.scalar(
            select(Resource.id).where(
                Resource.id == payload.resource_id, Resource.environment_id == scope.environment_id
            )
        )
        if resource is None:
            raise not_found()
    row = Incident(
        environment_id=scope.environment_id,
        resource_id=payload.resource_id,
        title=payload.title,
        severity=payload.severity,
        window_start=payload.window.start,
        window_end=payload.window.end,
    )
    db.add(row)
    await db.flush()
    await record_event(db, row, "INCIDENT_OPENED", actor.user.id, {"source": "MANUAL"})
    audit(db, scope, actor.user.id, "CREATE_INCIDENT", "incident", row.id, request.state.request_id)
    response = present(row)
    db.add(
        Idempotency(
            actor_id=actor.user.id,
            scope_key=str(scope.environment_id),
            route="/incidents",
            key=key,
            request_hash=request_hash,
            response_status=201,
            response=response.model_dump(mode="json"),
            expires_at=now + timedelta(hours=24),
        )
    )
    return response


@router.get("/incidents/{id}", operation_id="get_incidents_id")
async def get_incident(id: UUID, actor: Authenticated, db: Db) -> IncidentView:
    return present(await scoped_incident(db, actor.user.id, id))


@router.patch("/incidents/{id}", operation_id="patch_incidents_id")
async def update_incident(
    id: UUID,
    payload: UpdateIncident,
    actor: MutationActor,
    db: Db,
    request: Request,
) -> IncidentView:
    row, scope = await lock_incident(db, actor.user.id, id, payload.version)
    changes: list[str] = []
    if payload.title is not None and payload.title != row.title:
        row.title = payload.title
        changes.append("title")
    if payload.severity is not None and payload.severity != row.severity:
        row.severity = payload.severity
        changes.append("severity")
    if changes:
        row.version += 1
        await record_event(db, row, "INCIDENT_UPDATED", actor.user.id, {"fields": changes})
        audit(db, scope, actor.user.id, "UPDATE_INCIDENT", "incident", id, request.state.request_id)
    return present(row)


@router.get("/incidents/{id}/timeline", operation_id="get_incidents_id_timeline")
async def timeline(id: UUID, actor: Authenticated, db: Db, page: Paging) -> Page[EventView]:
    row = await scoped_incident(db, actor.user.id, id)
    query = (
        select(IncidentEvent)
        .where(IncidentEvent.environment_id == row.environment_id, IncidentEvent.incident_id == id)
        .order_by(IncidentEvent.created_at, IncidentEvent.id)
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[EventView.model_validate(event) for event in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.post("/incidents/{id}/close", operation_id="post_incidents_id_close")
async def close_incident(
    id: UUID,
    payload: CloseIncident,
    actor: MutationActor,
    db: Db,
    request: Request,
) -> IncidentView:
    row, scope = await lock_incident(db, actor.user.id, id, payload.version)
    allowed = (
        row.status == "RESOLVED"
        if payload.disposition == "RECOVERED"
        else row.status in {"OPEN", "TRIAGED"}
    )
    if not allowed:
        raise ApiError(
            409, "INVALID_STATE", "The selected disposition is unavailable in this state."
        )
    row.status = "CLOSED"
    row.version += 1
    row.closed_at = datetime.now(UTC)
    row.close_reason = payload.reason
    await record_event(
        db, row, "INCIDENT_CLOSED", actor.user.id, {"disposition": payload.disposition}
    )
    audit(db, scope, actor.user.id, "CLOSE_INCIDENT", "incident", id, request.state.request_id)
    return present(row)


@router.get("/admin/audit-logs", operation_id="get_admin_audit_logs")
async def audit_logs(
    workspace_id: UUID, actor: Authenticated, db: Db, page: Paging
) -> Page[AuditView]:
    await require_workspace(db, actor.user.id, workspace_id, admin=True)
    query = (
        select(Audit)
        .where(Audit.workspace_id == workspace_id)
        .order_by(Audit.created_at.desc(), Audit.id.desc())
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[AuditView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )
