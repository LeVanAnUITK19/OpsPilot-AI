import re
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Request
from sqlalchemy import or_, select

from opspilot.core.config import Settings
from opspilot.core.errors import ApiError, not_found
from opspilot.modules.agents.models import (
    CHAT,
    INVESTIGATION,
    Conversation,
    Evidence,
    Investigation,
    Message,
    RCAResult,
    ToolExecution,
)
from opspilot.modules.agents.schemas import (
    LOCAL_MODEL,
    RCA,
    UIT_MODELS,
    AssessmentModel,
    ConversationCreate,
    ConversationView,
    EvidenceView,
    InvestigationCreate,
    InvestigationView,
    MessageCreate,
    MessageView,
    ModelChoices,
)
from opspilot.modules.agents.service import (
    ACTIVE,
    bounded_window,
    enqueue,
    redact,
    replay,
    request_cancel,
)
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.schemas import Page
from opspilot.modules.identity.scope import Paging, paginate
from opspilot.modules.incidents.models import Incident
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.incidents.service import operator_scope, record_event, scoped_incident
from opspilot.modules.integrations.models import Resource
from opspilot.modules.integrations.schemas import JobAccepted
from opspilot.modules.integrations.service import allowed_envs, audit, scoped

router = APIRouter(tags=["investigations", "chat"])
Key = Annotated[
    str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[\x21-\x7e]+$")
]
CHAT_TARGET = re.compile(
    r"(?im)^Resource:\s*([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\s*$"
)


def investigation_url(id: UUID) -> str:
    return f"/api/v1/investigations/{id}"


def message_url(id: UUID) -> str:
    return f"/api/v1/chat/sessions/{id}/messages"


def configured_models(request: Request) -> list[AssessmentModel]:
    settings: Settings = request.app.state.settings
    return [LOCAL_MODEL, *UIT_MODELS] if settings.uit_models_enabled else [LOCAL_MODEL]


def check_model(request: Request, model: AssessmentModel) -> None:
    if model not in configured_models(request):
        raise ApiError(422, "ASSESSMENT_MODEL_DISABLED", "The selected model is disabled.")


@router.get("/agent/models", operation_id="get_agent_models")
async def assessment_models(request: Request, actor: Authenticated) -> ModelChoices:
    return ModelChoices(models=configured_models(request))


async def read_investigation(db: Db, actor: UUID, id: UUID) -> Investigation:
    row = await db.scalar(
        select(Investigation).where(
            Investigation.id == id, Investigation.environment_id.in_(allowed_envs(actor))
        )
    )
    if row is None:
        raise not_found()
    return row


async def own_conversation(db: Db, actor: UUID, id: UUID) -> Conversation:
    row = await db.scalar(
        select(Conversation).where(
            Conversation.id == id,
            Conversation.user_id == actor,
            Conversation.environment_id.in_(allowed_envs(actor)),
        )
    )
    if row is None:
        raise not_found()
    return row


@router.post(
    "/incidents/{id}/investigations",
    status_code=202,
    operation_id="post_incidents_id_investigations",
)
async def start_investigation(
    id: UUID,
    payload: InvestigationCreate,
    actor: MutationActor,
    db: Db,
    request: Request,
    key: Key,
) -> JobAccepted:
    candidate = await scoped_incident(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, candidate.environment_id)
    route = "/incidents/{id}/investigations"
    scope_key = str(id)
    fingerprint = payload.model_dump_json(
        exclude={"model"} if payload.model == LOCAL_MODEL else None
    )
    previous = await replay(db, actor.user.id, scope_key, route, key, fingerprint)
    if previous is not None:
        return previous
    check_model(request, payload.model)
    incident = await db.scalar(
        select(Incident)
        .where(Incident.id == id, Incident.environment_id == scope.environment_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if incident is None:
        raise not_found()
    existing = await db.scalar(
        select(Investigation.id).where(
            Investigation.incident_id == id,
            Investigation.environment_id == scope.environment_id,
            Investigation.state.in_(ACTIVE),
        )
    )
    if existing is not None:
        raise ApiError(
            409, "ACTIVE_RUN_EXISTS", "This incident already has an active investigation."
        )
    if incident.status not in {"OPEN", "TRIAGED"}:
        raise ApiError(
            409, "INVALID_STATE", "An investigation cannot start in this incident state."
        )
    window = bounded_window(
        payload.window or Window(start=incident.window_start, end=incident.window_end)
    )
    run_id = uuid4()
    db.add(
        Investigation(
            id=run_id,
            environment_id=scope.environment_id,
            incident_id=id,
            requested_by=actor.user.id,
            budget={
                "window": window.model_dump(mode="json"),
                "question": redact(payload.question),
                "model": payload.model,
            },
        )
    )
    incident.status = "INVESTIGATING"
    incident.version += 1
    await record_event(
        db, incident, "INVESTIGATION_QUEUED", actor.user.id, {"investigation_id": str(run_id)}
    )
    audit(
        db,
        scope,
        actor.user.id,
        "START_INVESTIGATION",
        "investigation",
        run_id,
        request.state.request_id,
    )
    return enqueue(
        db,
        id=run_id,
        env=scope.environment_id,
        actor=actor.user.id,
        kind=INVESTIGATION,
        poll_url=investigation_url(run_id),
        scope_key=scope_key,
        route=route,
        key=key,
        request=fingerprint,
    )


@router.get("/investigations/{id}", operation_id="get_investigations_id")
async def get_investigation(id: UUID, actor: Authenticated, db: Db) -> InvestigationView:
    row = await read_investigation(db, actor.user.id, id)
    result = await db.scalar(
        select(RCAResult.output)
        .where(RCAResult.run_id == row.id, RCAResult.environment_id == row.environment_id)
        .order_by(RCAResult.revision.desc())
        .limit(1)
    )
    view = InvestigationView.model_validate(row)
    view.rca = RCA.model_validate(result) if result is not None else None
    checkpoint = row.budget.get("checkpoint")
    if isinstance(checkpoint, dict):
        model = checkpoint.get("assessment_model_used")
        if model in (LOCAL_MODEL, *UIT_MODELS):
            view.assessment_model = model
    return view


@router.post(
    "/investigations/{id}/cancel", status_code=202, operation_id="post_investigations_id_cancel"
)
async def cancel_investigation(
    id: UUID, actor: MutationActor, db: Db, request: Request
) -> JobAccepted:
    run = await read_investigation(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, run.environment_id)
    result = await request_cancel(
        db, run.environment_id, id, actor.user.id, INVESTIGATION, run, investigation_url(id)
    )
    audit(
        db,
        scope,
        actor.user.id,
        "CANCEL_INVESTIGATION",
        "investigation",
        id,
        request.state.request_id,
    )
    return result


@router.get("/investigations/{id}/evidence", operation_id="get_investigations_id_evidence")
async def investigation_evidence(
    id: UUID, actor: Authenticated, db: Db, page: Paging
) -> Page[EvidenceView]:
    run = await read_investigation(db, actor.user.id, id)
    query = (
        select(Evidence)
        .join(
            ToolExecution,
            (ToolExecution.id == Evidence.tool_execution_id)
            & (ToolExecution.environment_id == Evidence.environment_id),
        )
        .where(ToolExecution.run_id == run.id, Evidence.environment_id == run.environment_id)
        .order_by(Evidence.created_at.desc(), Evidence.id.desc())
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[EvidenceView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.get("/evidence/{id}", operation_id="get_evidence_id")
async def get_evidence(id: UUID, actor: Authenticated, db: Db) -> EvidenceView:
    own_message = (
        select(Message.id)
        .join(
            Conversation,
            (Conversation.id == Message.conversation_id)
            & (Conversation.environment_id == Message.environment_id),
        )
        .where(Conversation.user_id == actor.user.id, Message.role == "ASSISTANT")
    )
    row = await db.scalar(
        select(Evidence)
        .join(
            ToolExecution,
            (ToolExecution.id == Evidence.tool_execution_id)
            & (ToolExecution.environment_id == Evidence.environment_id),
        )
        .where(
            Evidence.id == id,
            Evidence.environment_id.in_(allowed_envs(actor.user.id)),
            or_(ToolExecution.run_id.is_not(None), ToolExecution.message_id.in_(own_message)),
        )
    )
    if row is None:
        raise not_found()
    return EvidenceView.model_validate(row)


@router.get("/chat/sessions", operation_id="get_chat_sessions")
async def list_sessions(
    environment_id: UUID, actor: Authenticated, db: Db, page: Paging
) -> Page[ConversationView]:
    await scoped(db, actor.user.id, environment_id)
    query = (
        select(Conversation)
        .where(Conversation.environment_id == environment_id, Conversation.user_id == actor.user.id)
        .order_by(Conversation.created_at.desc(), Conversation.id.desc())
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[ConversationView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.post("/chat/sessions", status_code=201, operation_id="post_chat_sessions")
async def create_session(
    payload: ConversationCreate, actor: MutationActor, db: Db
) -> ConversationView:
    scope = await operator_scope(db, actor.user.id, payload.environment_id)
    row = Conversation(
        environment_id=scope.environment_id, user_id=actor.user.id, title=redact(payload.title)
    )
    db.add(row)
    await db.flush()
    return ConversationView.model_validate(row)


@router.get("/chat/sessions/{id}/messages", operation_id="get_chat_sessions_id_messages")
async def list_messages(id: UUID, actor: Authenticated, db: Db, page: Paging) -> Page[MessageView]:
    conversation = await own_conversation(db, actor.user.id, id)
    query = (
        select(Message)
        .where(Message.environment_id == conversation.environment_id, Message.conversation_id == id)
        .order_by(Message.created_at.desc(), Message.id.desc())
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[MessageView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.post(
    "/chat/sessions/{id}/messages", status_code=202, operation_id="post_chat_sessions_id_messages"
)
async def send_message(
    id: UUID,
    payload: MessageCreate,
    actor: MutationActor,
    db: Db,
    request: Request,
    key: Key,
) -> JobAccepted:
    conversation = await own_conversation(db, actor.user.id, id)
    scope = await operator_scope(db, actor.user.id, conversation.environment_id)
    route = "/chat/sessions/{id}/messages"
    scope_key = str(id)
    fingerprint = payload.model_dump_json(
        exclude={"model"} if payload.model == LOCAL_MODEL else None
    )
    previous = await replay(db, actor.user.id, scope_key, route, key, fingerprint)
    if previous is not None:
        return previous
    check_model(request, payload.model)
    target = CHAT_TARGET.search(payload.text)
    if (
        target
        and await db.scalar(
            select(Resource.id).where(
                Resource.id == UUID(target[1]),
                Resource.environment_id == scope.environment_id,
            )
        )
        is None
    ):
        raise not_found()
    pending = await db.scalar(
        select(Message.id)
        .where(
            Message.environment_id == scope.environment_id,
            Message.conversation_id == id,
            Message.role == "ASSISTANT",
            Message.state.in_(ACTIVE),
        )
        .limit(1)
    )
    if pending is not None:
        raise ApiError(409, "ACTIVE_RUN_EXISTS", "Wait for the previous reply or cancel it.")
    reply_id = uuid4()
    now = datetime.now(UTC)
    question = Message(
        environment_id=scope.environment_id,
        conversation_id=id,
        role="USER",
        text=redact(payload.text),
        created_at=now,
    )
    db.add(question)
    await db.flush()
    db.add(
        Message(
            id=reply_id,
            environment_id=scope.environment_id,
            conversation_id=id,
            role="ASSISTANT",
            state="QUEUED",
            text="",
            reply_to_id=question.id,
            created_at=now + timedelta(microseconds=1),
        )
    )
    audit(
        db, scope, actor.user.id, "SEND_CHAT_MESSAGE", "message", reply_id, request.state.request_id
    )
    return enqueue(
        db,
        id=reply_id,
        env=scope.environment_id,
        actor=actor.user.id,
        kind=CHAT,
        poll_url=message_url(id),
        scope_key=scope_key,
        route=route,
        key=key,
        request=fingerprint,
        result={"resource_id": target[1] if target else None, "model": payload.model},
    )


@router.post(
    "/chat/messages/{id}/cancel", status_code=202, operation_id="post_chat_messages_id_cancel"
)
async def cancel_message(id: UUID, actor: MutationActor, db: Db, request: Request) -> JobAccepted:
    row = await db.scalar(
        select(Message)
        .join(
            Conversation,
            (Conversation.id == Message.conversation_id)
            & (Conversation.environment_id == Message.environment_id),
        )
        .where(
            Message.id == id,
            Message.role == "ASSISTANT",
            Conversation.user_id == actor.user.id,
            Message.environment_id.in_(allowed_envs(actor.user.id)),
        )
    )
    if row is None:
        raise not_found()
    scope = await operator_scope(db, actor.user.id, row.environment_id)
    result = await request_cancel(
        db, row.environment_id, id, actor.user.id, CHAT, row, message_url(row.conversation_id)
    )
    audit(db, scope, actor.user.id, "CANCEL_CHAT_MESSAGE", "message", id, request.state.request_id)
    return result
