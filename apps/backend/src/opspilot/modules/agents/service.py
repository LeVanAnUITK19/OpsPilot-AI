import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.core.errors import ApiError, forbidden
from opspilot.modules.agents.models import CHAT, Investigation, Message, RCAResult
from opspilot.modules.agents.schemas import RCA, UIT_MODELS, Terminal
from opspilot.modules.identity.models import Environment, Membership, Project, User
from opspilot.modules.identity.scope import visible_environments
from opspilot.modules.identity.security import digest
from opspilot.modules.incidents.models import Incident, Outbox
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.incidents.service import record_event
from opspilot.modules.integrations.models import Idempotency, Job
from opspilot.modules.integrations.schemas import JobAccepted

ACTIVE = ("QUEUED", "RUNNING")
MAX_WINDOW = timedelta(hours=1)
SECRET_TEXT = re.compile(
    r"(?i)(?:bearer\s+[^\s,;]+|(?:token|password|api[_ -]?key|secret)\s*[:=]\s*[^\s,;]+"
    r"|\bsk-uit-[A-Za-z0-9_-]+"
    r"|[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,})"
)


def redact(text: str) -> str:
    return SECRET_TEXT.sub("[redacted]", text)


async def may_operate(db: AsyncSession, actor: UUID | None, env: UUID) -> bool:
    if actor is None:
        return False
    return (
        await db.scalar(
            visible_environments(actor)
            .join(User, User.id == Membership.user_id)
            .where(
                Environment.id == env,
                User.active,
                Environment.archived.is_(False),
                Project.archived.is_(False),
                Membership.role.in_(("ADMIN", "OPERATOR", "APPROVER")),
            )
            .with_only_columns(Environment.id)
        )
        is not None
    )


def bounded_window(value: Window) -> Window:
    now = datetime.now(UTC)
    if value.end - value.start > MAX_WINDOW or value.end > now + timedelta(minutes=1):
        raise ApiError(
            422,
            "INVALID_WINDOW",
            "Use a time window of at most one hour ending near the present or earlier.",
        )
    return Window(start=value.start.astimezone(UTC), end=value.end.astimezone(UTC))


async def replay(
    db: AsyncSession,
    actor: UUID,
    scope_key: str,
    route: str,
    key: str,
    request: str,
) -> JobAccepted | None:
    existing = await db.scalar(
        select(Idempotency).where(
            Idempotency.actor_id == actor,
            Idempotency.scope_key == scope_key,
            Idempotency.route == route,
            Idempotency.key == key,
        )
    )
    if existing is None:
        return None
    if existing.expires_at <= datetime.now(UTC):
        await db.delete(existing)
        await db.flush()
        return None
    if existing.request_hash != digest(request):
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "This key belongs to a different request.")
    return JobAccepted.model_validate(existing.response)


def enqueue(
    db: AsyncSession,
    *,
    id: UUID,
    env: UUID,
    actor: UUID,
    kind: str,
    poll_url: str,
    scope_key: str,
    route: str,
    key: str,
    request: str,
    result: dict[str, object] | None = None,
) -> JobAccepted:
    accepted = JobAccepted(id=id, state="QUEUED", poll_url=poll_url)
    db.add_all(
        [
            Job(id=id, environment_id=env, requested_by=actor, kind=kind, result=result),
            Outbox(
                environment_id=env,
                job_type=kind,
                payload={"job_id": str(id)},
                idempotency_key=f"agent:{id}",
            ),
            Idempotency(
                actor_id=actor,
                scope_key=scope_key,
                route=route,
                key=key,
                request_hash=digest(request),
                response_status=202,
                response=accepted.model_dump(mode="json"),
                expires_at=datetime.now(UTC) + timedelta(hours=24),
            ),
        ]
    )
    return accepted


async def finish(
    db: AsyncSession,
    job: Job,
    state: Terminal,
    error: str | None = None,
    rca: RCA | None = None,
    *,
    reply: str = "",
) -> None:
    job.state = state
    job.lease_until = None
    job.error_code = error
    checkpoint = (job.result or {}).get("checkpoint")
    job.result = (
        {"checkpoint": checkpoint}
        if job.kind == CHAT
        and state == "SUCCEEDED"
        and isinstance(checkpoint, dict)
        and checkpoint.get("assessment_model_requested") in UIT_MODELS
        else None
    )
    if job.kind == CHAT:
        message = await db.scalar(
            select(Message).where(
                Message.id == job.id, Message.environment_id == job.environment_id
            )
        )
        if message is not None:
            message.state = state
            message.text = (
                reply
                if state == "SUCCEEDED"
                else {
                    "FAILED": "The request could not be completed. Try sending a new question.",
                    "CANCELLED": "This reply was cancelled.",
                }[state]
            )
        return
    run = await db.scalar(
        select(Investigation).where(
            Investigation.id == job.id, Investigation.environment_id == job.environment_id
        )
    )
    if run is None:
        return
    run.state = state
    run.finished_at = datetime.now(UTC)
    run.lease_until = None
    run.error_code = error
    if rca is not None:
        db.add(
            RCAResult(
                environment_id=run.environment_id,
                run_id=run.id,
                revision=1,
                output=rca.model_dump(mode="json"),
            )
        )
    incident = await db.scalar(
        select(Incident)
        .where(Incident.id == run.incident_id, Incident.environment_id == run.environment_id)
        .with_for_update()
    )
    if incident is not None and incident.status == "INVESTIGATING":
        incident.status = "TRIAGED" if state == "SUCCEEDED" else "OPEN"
        incident.version += 1
        await record_event(
            db,
            incident,
            f"INVESTIGATION_{state}",
            None,
            {
                "investigation_id": str(run.id),
                "error_code": error,
            },
        )


async def request_cancel(
    db: AsyncSession,
    env: UUID,
    id: UUID,
    actor: UUID,
    kind: str,
    row: Investigation | Message,
    poll_url: str,
) -> JobAccepted:
    job = await db.scalar(
        select(Job)
        .where(Job.id == id, Job.environment_id == env, Job.kind == kind)
        .with_for_update()
    )
    if job is None or job.requested_by != actor:
        raise forbidden()
    if job.state in ACTIVE:
        row.cancel_requested = True
        if job.state == "QUEUED":
            await finish(db, job, "CANCELLED", "CANCELLED_BY_USER")
    return JobAccepted(id=id, state=job.state, poll_url=poll_url)
