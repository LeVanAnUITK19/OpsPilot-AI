from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from opspilot.core.errors import check_unique, not_found
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.models import Environment, Membership, Project, Workspace
from opspilot.modules.identity.schemas import (
    EnvironmentCreate,
    EnvironmentView,
    Page,
    ProjectCreate,
    ProjectView,
    WorkspaceView,
)
from opspilot.modules.identity.scope import (
    Paging,
    paginate,
    require_workspace,
    visible_environments,
    visible_projects,
)

router = APIRouter(tags=["tenancy"])


@router.get("/workspaces", operation_id="get_workspaces")
async def workspaces(actor: Authenticated, db: Db, paging: Paging) -> Page[WorkspaceView]:
    query = (
        select(Workspace)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == actor.user.id)
        .order_by(Workspace.created_at.desc(), Workspace.id.desc())
    )
    rows, total = await paginate(db, query, paging)
    return Page(
        items=[WorkspaceView.model_validate(row) for row in rows],
        page=paging.page,
        size=paging.size,
        total=total,
    )


@router.get("/projects", operation_id="get_projects")
async def projects(
    workspace_id: UUID, actor: Authenticated, db: Db, paging: Paging
) -> Page[ProjectView]:
    await require_workspace(db, actor.user.id, workspace_id)
    query = (
        visible_projects(actor.user.id)
        .where(Project.workspace_id == workspace_id)
        .order_by(Project.created_at.desc(), Project.id.desc())
    )
    rows, total = await paginate(db, query, paging)
    return Page(
        items=[ProjectView.model_validate(row) for row in rows],
        page=paging.page,
        size=paging.size,
        total=total,
    )


@router.post("/projects", operation_id="post_projects", status_code=201)
async def create_project(payload: ProjectCreate, actor: MutationActor, db: Db) -> ProjectView:
    await require_workspace(db, actor.user.id, payload.workspace_id, admin=True, lock=True)
    project = Project(workspace_id=payload.workspace_id, name=payload.name)
    db.add(project)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "A project already uses this name in the workspace.")
        raise
    return ProjectView.model_validate(project)


@router.get("/environments", operation_id="get_environments")
async def environments(
    project_id: UUID, actor: Authenticated, db: Db, paging: Paging
) -> Page[EnvironmentView]:
    if await db.scalar(visible_projects(actor.user.id).where(Project.id == project_id)) is None:
        raise not_found()
    query = (
        visible_environments(actor.user.id)
        .where(Environment.project_id == project_id)
        .order_by(Environment.created_at.desc(), Environment.id.desc())
    )
    rows, total = await paginate(db, query, paging)
    return Page(
        items=[EnvironmentView.model_validate(row) for row in rows],
        page=paging.page,
        size=paging.size,
        total=total,
    )


@router.post("/environments", operation_id="post_environments", status_code=201)
async def create_environment(
    payload: EnvironmentCreate, actor: MutationActor, db: Db
) -> EnvironmentView:
    project = await db.scalar(
        visible_projects(actor.user.id).where(Project.id == payload.project_id)
    )
    if project is None:
        raise not_found()
    await require_workspace(db, actor.user.id, project.workspace_id, admin=True, lock=True)
    if project.archived:
        raise not_found()

    environment = Environment(project_id=project.id, name=payload.name, stage=payload.stage)
    db.add(environment)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "An environment already uses this name in the project.")
        raise
    return EnvironmentView.model_validate(environment)
