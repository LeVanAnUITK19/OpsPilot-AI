from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.core.errors import ApiError, forbidden, not_found
from opspilot.modules.identity.models import Environment, Membership, Project, User, Workspace
from opspilot.modules.identity.scope import visible_environments
from opspilot.modules.incidents.models import Incident, IncidentEvent
from opspilot.modules.incidents.schemas import IncidentView, Window
from opspilot.modules.integrations.service import Scope, allowed_envs


async def operator_scope(db: AsyncSession, actor: UUID, env_id: UUID) -> Scope:
    query = (
        visible_environments(actor)
        .join(User, User.id == Membership.user_id)
        .where(Environment.id == env_id, User.active)
        .with_only_columns(
            Project.workspace_id, Membership.role, Environment.archived, Project.archived
        )
    )
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise not_found()
    if row.role == "VIEWER":
        raise forbidden()
    await db.scalar(select(Workspace.id).where(Workspace.id == row.workspace_id).with_for_update())
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise not_found()
    workspace, role, environment_archived, project_archived = row
    if role not in {"ADMIN", "APPROVER", "OPERATOR"}:
        raise forbidden()
    if environment_archived or project_archived:
        raise ApiError(409, "INVALID_STATE", "This scope is archived.")
    return Scope(env_id, workspace)


async def scoped_incident(db: AsyncSession, actor: UUID, incident_id: UUID) -> Incident:
    row = await db.scalar(
        select(Incident).where(
            Incident.id == incident_id, Incident.environment_id.in_(allowed_envs(actor))
        )
    )
    if row is None:
        raise not_found()
    return row


async def lock_incident(
    db: AsyncSession, actor: UUID, incident_id: UUID, expected_version: int
) -> tuple[Incident, Scope]:
    candidate = await scoped_incident(db, actor, incident_id)
    scope = await operator_scope(db, actor, candidate.environment_id)
    row = await db.scalar(
        select(Incident)
        .where(Incident.id == incident_id, Incident.environment_id == scope.environment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise not_found()
    if row.version != expected_version:
        raise ApiError(409, "VERSION_CONFLICT", "This incident has changed. Refresh and try again.")
    if row.status == "CLOSED":
        raise ApiError(409, "INVALID_STATE", "Closed incidents are immutable.")
    return row, scope


def present(row: Incident) -> IncidentView:
    return IncidentView.model_validate(
        {
            "id": row.id,
            "created_at": row.created_at,
            "environment_id": row.environment_id,
            "resource_id": row.resource_id,
            "title": row.title,
            "severity": row.severity,
            "status": row.status,
            "version": row.version,
            "closed_at": row.closed_at,
            "close_reason": row.close_reason,
            "window": Window(start=row.window_start, end=row.window_end),
        }
    )


async def record_event(
    db: AsyncSession,
    row: Incident,
    event_type: str,
    actor: UUID | None,
    payload: dict[str, object],
) -> None:
    # Callers hold the incident row lock (or own its insertion). Preserve ordering
    # when two events share a clock tick or a runtime clock is adjusted.
    previous = await db.scalar(
        select(func.max(IncidentEvent.created_at)).where(
            IncidentEvent.incident_id == row.id, IncidentEvent.environment_id == row.environment_id
        )
    )
    observed = max(datetime.now(UTC), row.created_at)
    if previous is not None:
        observed = max(observed, previous + timedelta(microseconds=1))
    db.add(
        IncidentEvent(
            environment_id=row.environment_id,
            incident_id=row.id,
            actor_id=actor,
            event_type=event_type,
            payload=payload,
            created_at=observed,
        )
    )
