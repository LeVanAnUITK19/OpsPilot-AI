from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from opspilot.core.errors import ApiError, check_unique, forbidden, not_found
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.models import (
    Environment,
    EnvironmentGrant,
    LoginSession,
    Membership,
    Project,
    User,
)
from opspilot.modules.identity.schemas import Grant, Page, UserCreate, UserUpdate, UserView
from opspilot.modules.identity.scope import (
    Paging,
    paginate,
    present_users,
    require_workspace,
    visible_environments,
)
from opspilot.modules.identity.security import hash_password

router = APIRouter(prefix="/admin", tags=["members and access"])


@router.get("/users", operation_id="get_admin_users")
async def list_users(
    workspace_id: UUID, actor: Authenticated, db: Db, paging: Paging
) -> Page[UserView]:
    await require_workspace(db, actor.user.id, workspace_id, admin=True)
    query = (
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == workspace_id)
        .order_by(User.created_at.desc(), User.id.desc())
    )
    rows, total = await paginate(db, query, paging)
    return Page(
        items=await present_users(db, rows, workspace_id),
        page=paging.page,
        size=paging.size,
        total=total,
    )


@router.post("/users", operation_id="post_admin_users", status_code=201)
async def create_user(payload: UserCreate, actor: MutationActor, db: Db) -> UserView:
    await require_workspace(db, actor.user.id, payload.workspace_id, admin=True, lock=True)
    user = User(
        email=payload.email.lower(),
        password_hash=await hash_password(payload.password.get_secret_value()),
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "The account could not be created with this email.")
        raise

    db.add(
        Membership(
            workspace_id=payload.workspace_id,
            user_id=user.id,
            role=payload.role,
            can_approve=payload.can_approve,
        )
    )
    await db.flush()
    (view,) = await present_users(db, [user], payload.workspace_id)
    return view


@router.patch("/users/{id}", operation_id="patch_admin_users_id")
async def update_user(id: UUID, payload: UserUpdate, actor: MutationActor, db: Db) -> UserView:
    await require_workspace(db, actor.user.id, payload.workspace_id, admin=True, lock=True)
    found = (
        await db.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(User.id == id, Membership.workspace_id == payload.workspace_id)
            .with_for_update(of=User)
        )
    ).one_or_none()
    if found is None:
        raise not_found()
    user, membership = found

    if payload.active is not None and payload.active != user.active:
        other_workspace = await db.scalar(
            select(Membership.id)
            .where(Membership.user_id == id, Membership.workspace_id != payload.workspace_id)
            .limit(1)
        )
        if other_workspace is not None:
            raise forbidden()

    next_role = payload.role if payload.role is not None else membership.role
    next_active = payload.active if payload.active is not None else user.active
    if user.active and membership.role == "ADMIN" and (not next_active or next_role != "ADMIN"):
        other_admin = await db.scalar(
            select(User.id)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.workspace_id == payload.workspace_id,
                Membership.role == "ADMIN",
                User.id != id,
                User.active,
            )
            .limit(1)
        )
        if other_admin is None:
            raise ApiError(409, "INVALID_STATE", "The workspace needs at least one active admin.")

    membership.role = next_role
    if payload.can_approve is not None:
        membership.can_approve = payload.can_approve
    user.active = next_active
    if not next_active:
        await db.execute(
            update(LoginSession)
            .where(LoginSession.user_id == user.id, LoginSession.revoked_at.is_(None))
            .values(revoked_at=func.now())
        )

    await db.flush()
    (view,) = await present_users(db, [user], payload.workspace_id)
    return view


@router.put("/environment-grants", operation_id="put_admin_environment_grants")
async def set_grant(payload: Grant, actor: MutationActor, db: Db) -> Grant:
    workspace_id = await db.scalar(
        visible_environments(actor.user.id)
        .where(Environment.id == payload.environment_id)
        .with_only_columns(Project.workspace_id)
    )
    if workspace_id is None:
        raise not_found()
    await require_workspace(db, actor.user.id, workspace_id, admin=True, lock=True)

    member_active = await db.scalar(
        select(User.active)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == workspace_id, User.id == payload.user_id)
    )
    if member_active is None:
        raise not_found()
    if payload.enabled:
        if not member_active:
            raise ApiError(409, "INVALID_STATE", "Activate this account before granting access.")
        await db.execute(
            insert(EnvironmentGrant)
            .values(environment_id=payload.environment_id, user_id=payload.user_id)
            .on_conflict_do_nothing(index_elements=["environment_id", "user_id"])
        )
    else:
        await db.execute(
            delete(EnvironmentGrant).where(
                EnvironmentGrant.environment_id == payload.environment_id,
                EnvironmentGrant.user_id == payload.user_id,
            )
        )
    return payload
