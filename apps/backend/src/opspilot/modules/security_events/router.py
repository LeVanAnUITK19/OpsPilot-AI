from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import select

from opspilot.core.errors import ApiError, not_found
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.schemas import Page
from opspilot.modules.identity.scope import Paging, paginate
from opspilot.modules.identity.security import digest
from opspilot.modules.incidents.service import operator_scope
from opspilot.modules.integrations.router import ConnectorPolicy
from opspilot.modules.integrations.service import allowed_envs, audit, scoped
from opspilot.modules.runbooks.service import sanitize
from opspilot.modules.security_events.models import SecurityEvent
from opspilot.modules.security_events.schemas import SecurityReview, SecurityView

router = APIRouter(prefix="/security", tags=["security events"])


def assert_enabled(policy: ConnectorPolicy) -> None:
    if not policy.security_enabled:
        raise ApiError(
            403, "SECURITY_CENTER_DISABLED", "Security Center is disabled for this deployment."
        )


@router.get("/events", operation_id="get_security_events")
async def events(
    environment_id: UUID, actor: Authenticated, db: Db, policy: ConnectorPolicy, page: Paging
) -> Page[SecurityView]:
    await scoped(db, actor.user.id, environment_id)
    assert_enabled(policy)
    rows, total = await paginate(
        db,
        select(SecurityEvent)
        .where(SecurityEvent.environment_id == environment_id)
        .order_by(SecurityEvent.observed_at.desc(), SecurityEvent.id),
        page,
    )
    return Page(
        items=[SecurityView.model_validate(row) for row in rows],
        total=total,
        page=page.page,
        size=page.size,
    )


@router.post("/events/{id}/review", operation_id="post_security_events_id_review")
async def review(
    id: UUID,
    payload: SecurityReview,
    actor: MutationActor,
    db: Db,
    policy: ConnectorPolicy,
    request: Request,
) -> SecurityView:
    assert_enabled(policy)
    event = await db.scalar(
        select(SecurityEvent)
        .where(
            SecurityEvent.id == id,
            SecurityEvent.environment_id.in_(allowed_envs(actor.user.id)),
        )
        .with_for_update()
    )
    if event is None:
        raise not_found()
    scope = await operator_scope(db, actor.user.id, event.environment_id)
    if event.classification == "PROVIDER_CONFIRMED":
        raise ApiError(
            409, "PROVIDER_FINDING_IMMUTABLE", "The provider signal is retained for audit."
        )
    event.details = {
        **event.details,
        "review": {
            "classification": payload.classification,
            "reason": sanitize(payload.reason),
            "reason_digest": digest(payload.reason),
        },
    }
    event.classification = payload.classification
    audit(
        db,
        scope,
        actor.user.id,
        "REVIEW_SECURITY_EVENT",
        "security_event",
        id,
        request.state.request_id,
        event.classification,
    )
    return SecurityView.model_validate(event)
