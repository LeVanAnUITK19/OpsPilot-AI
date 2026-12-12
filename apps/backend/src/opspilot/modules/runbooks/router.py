from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import StringConstraints
from sqlalchemy import func, select

from opspilot.core.errors import ApiError
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.schemas import Input, Name, Page, Record
from opspilot.modules.identity.scope import Paging, paginate
from opspilot.modules.identity.security import digest
from opspilot.modules.integrations.router import ConnectorPolicy
from opspilot.modules.integrations.service import audit, scoped
from opspilot.modules.runbooks.models import Runbook
from opspilot.modules.runbooks.service import sanitize

router = APIRouter(tags=["runbooks"])


class CreateRunbook(Input):
    environment_id: UUID
    title: Name
    redacted_text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200_000)
    ]


class RunbookView(Record):
    environment_id: UUID
    title: str
    revision: int
    checksum: str


def assert_enabled(policy: ConnectorPolicy) -> None:
    if not policy.runbooks_enabled:
        raise ApiError(403, "RUNBOOKS_DISABLED", "Runbooks are disabled for this deployment.")


@router.get("/runbooks", operation_id="get_runbooks")
async def list_runbooks(
    environment_id: UUID, actor: Authenticated, db: Db, policy: ConnectorPolicy, page: Paging
) -> Page[RunbookView]:
    await scoped(db, actor.user.id, environment_id)
    assert_enabled(policy)
    rows, total = await paginate(
        db,
        select(Runbook)
        .where(Runbook.environment_id == environment_id)
        .order_by(Runbook.title, Runbook.revision.desc()),
        page,
    )
    return Page(
        items=[RunbookView.model_validate(row) for row in rows],
        total=total,
        page=page.page,
        size=page.size,
    )


@router.post("/runbooks", status_code=201, operation_id="post_runbooks")
async def create_runbook(
    payload: CreateRunbook, actor: MutationActor, db: Db, policy: ConnectorPolicy, request: Request
) -> RunbookView:
    scope = await scoped(db, actor.user.id, payload.environment_id, write=True)
    assert_enabled(policy)
    title, body = sanitize(payload.title), sanitize(payload.redacted_text)
    # scoped(write=True) holds the workspace lock while allocating the next revision.
    revision = (
        await db.scalar(
            select(func.max(Runbook.revision)).where(
                Runbook.environment_id == scope.environment_id,
                Runbook.title == title,
            )
        )
    ) or 0
    row = Runbook(
        environment_id=scope.environment_id,
        title=title,
        redacted_text=body,
        revision=revision + 1,
        checksum=digest(body),
    )
    db.add(row)
    await db.flush()
    audit(
        db,
        scope,
        actor.user.id,
        "CREATE_RUNBOOK_REVISION",
        "runbook",
        row.id,
        request.state.request_id,
    )
    return RunbookView.model_validate(row)
