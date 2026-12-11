from collections import defaultdict
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Query
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.core.errors import forbidden, not_found
from opspilot.modules.identity.models import (
    Environment,
    EnvironmentGrant,
    Membership,
    Project,
    User,
    Workspace,
)
from opspilot.modules.identity.schemas import MembershipView, UserView


class Pagination:
    def __init__(
        self,
        page: Annotated[int, Query(ge=1)] = 1,
        size: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> None:
        self.page = page
        self.size = size


Paging = Annotated[Pagination, Depends()]


async def paginate[T](
    db: AsyncSession, query: Select[T], paging: Pagination
) -> tuple[list[T], int]:
    total = await db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    offset = (paging.page - 1) * paging.size
    if offset >= total:
        return [], total
    rows = await db.scalars(query.offset(offset).limit(paging.size))
    return list(rows), total


async def require_workspace(
    db: AsyncSession, actor: UUID, workspace: UUID, *, admin: bool = False, lock: bool = False
) -> None:
    role_query = (
        select(Membership.role)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == workspace, Membership.user_id == actor, User.active)
    )
    role = await db.scalar(role_query)
    if role is None:
        raise not_found()
    if admin and role != "ADMIN":
        raise forbidden()

    if lock:
        await db.scalar(select(Workspace.id).where(Workspace.id == workspace).with_for_update())
        if await db.scalar(role_query) != "ADMIN":
            raise forbidden()


def visible_projects(actor: UUID) -> Select[Project]:
    granted = (
        select(EnvironmentGrant.id)
        .join(Environment, Environment.id == EnvironmentGrant.environment_id)
        .where(
            Environment.project_id == Project.id,
            EnvironmentGrant.user_id == actor,
            Environment.archived.is_(False),
        )
        .correlate(Project)
        .exists()
    )
    return (
        select(Project)
        .join(Membership, Membership.workspace_id == Project.workspace_id)
        .where(
            Membership.user_id == actor,
            or_(Membership.role == "ADMIN", Project.archived.is_(False) & granted),
        )
    )


def visible_environments(actor: UUID) -> Select[Environment]:
    granted = (
        select(EnvironmentGrant.id)
        .where(EnvironmentGrant.environment_id == Environment.id, EnvironmentGrant.user_id == actor)
        .exists()
    )
    return (
        select(Environment)
        .join(Project, Project.id == Environment.project_id)
        .join(Membership, Membership.workspace_id == Project.workspace_id)
        .where(
            Membership.user_id == actor,
            or_(
                Membership.role == "ADMIN",
                Project.archived.is_(False) & Environment.archived.is_(False) & granted,
            ),
        )
    )


async def present_users(
    db: AsyncSession, users: list[User], workspace: UUID | None = None
) -> list[UserView]:
    if not users:
        return []

    memberships = select(Membership).where(Membership.user_id.in_([user.id for user in users]))
    if workspace is not None:
        memberships = memberships.where(Membership.workspace_id == workspace)
    rows = await db.scalars(memberships.order_by(Membership.created_at, Membership.id))
    grants = await db.execute(
        select(EnvironmentGrant.user_id, Project.workspace_id, EnvironmentGrant.environment_id)
        .join(Environment, Environment.id == EnvironmentGrant.environment_id)
        .join(Project, Project.id == Environment.project_id)
        .join(
            Membership,
            (Membership.user_id == EnvironmentGrant.user_id)
            & (Membership.workspace_id == Project.workspace_id),
        )
        .where(Membership.id.in_(memberships.with_only_columns(Membership.id)))
        .order_by(EnvironmentGrant.created_at, EnvironmentGrant.id)
    )
    by_scope: dict[tuple[UUID, UUID], list[UUID]] = defaultdict(list)
    for user_id, workspace_id, environment_id in grants:
        by_scope[user_id, workspace_id].append(environment_id)
    by_user: dict[UUID, list[MembershipView]] = defaultdict(list)
    for membership in rows:
        by_user[membership.user_id].append(
            MembershipView(
                workspace_id=membership.workspace_id,
                role=membership.role,
                can_approve=membership.can_approve,
                environment_ids=by_scope[membership.user_id, membership.workspace_id],
            )
        )
    return [
        UserView(id=user.id, email=user.email, active=user.active, memberships=by_user[user.id])
        for user in users
    ]
