from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.core.config import Settings
from opspilot.core.errors import ApiError
from opspilot.modules.identity.models import LoginSession, User
from opspilot.modules.identity.schemas import Login, SessionView
from opspilot.modules.identity.scope import present_users
from opspilot.modules.identity.security import (
    cookie_pattern,
    digest,
    issue_csrf,
    valid_csrf,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["identity"])
COOKIE = "opspilot_session"
TTL = timedelta(hours=12)
WINDOW_SECONDS = 60


async def database_session(request: Request) -> AsyncIterator[AsyncSession]:
    database: AsyncEngine = request.app.state.database
    async with AsyncSession(database, expire_on_commit=False) as db, db.begin():
        yield db


Db = Annotated[AsyncSession, Depends(database_session, scope="function")]


@dataclass(frozen=True)
class Actor:
    user: User
    session: LoginSession
    token: str


def auth_required() -> ApiError:
    return ApiError(401, "AUTH_REQUIRED", "Sign in to continue.")


def csrf_failed() -> ApiError:
    return ApiError(403, "CSRF_FAILED", "The request could not be verified.")


def require_origin(request: Request) -> None:
    settings: Settings = request.app.state.settings
    if request.headers.getlist("origin") != [settings.public_origin]:
        raise csrf_failed()


async def authenticate(request: Request, db: Db) -> Actor:
    token = request.cookies.get(COOKIE, "")
    if not cookie_pattern.fullmatch(token):
        raise auth_required()
    found = (
        await db.execute(
            select(User, LoginSession)
            .join(LoginSession, LoginSession.user_id == User.id)
            .where(
                LoginSession.token_hash == digest(token),
                LoginSession.revoked_at.is_(None),
                LoginSession.expires_at > func.now(),
                User.active,
            )
        )
    ).one_or_none()
    if found is None:
        raise auth_required()
    user, session = found
    return Actor(user, session, token)


Authenticated = Annotated[Actor, Depends(authenticate)]


async def verify_mutation(request: Request, actor: Authenticated) -> Actor:
    require_origin(request)
    headers = request.headers.getlist("x-csrf-token")
    if len(headers) != 1 or not valid_csrf(actor.session.csrf_hash, actor.token, headers[0]):
        raise csrf_failed()
    return actor


MutationActor = Annotated[Actor, Depends(verify_mutation)]


async def limit_login(request: Request, email: str) -> None:
    broker: Redis = request.app.state.broker
    now = int(datetime.now(UTC).timestamp())
    window, elapsed = divmod(now, WINDOW_SECONDS)
    peer = request.client.host if request.client else "unknown"
    keys = (f"login:peer:{digest(peer)}:{window}", f"login:account:{digest(email)}:{window}")
    try:
        async with broker.pipeline(transaction=True) as pipeline:
            for key in keys:
                pipeline.incr(key)
                pipeline.expire(key, WINDOW_SECONDS, nx=True)
            peer_count, _, account_count, _ = await pipeline.execute()
    except RedisError as error:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "Sign-in is temporarily unavailable."
        ) from error

    if peer_count > 120 or account_count > 10:
        raise ApiError(
            429,
            "RATE_LIMITED",
            "Too many sign-in attempts. Try again shortly.",
            {"Retry-After": str(WINDOW_SECONDS - elapsed)},
        )


async def session_view(db: AsyncSession, actor: Actor) -> SessionView:
    (user,) = await present_users(db, [actor.user])
    return SessionView(
        user=user,
        csrf_token=issue_csrf(actor.session.csrf_hash, actor.token),
        expires_at=actor.session.expires_at,
    )


@router.post("/login", operation_id="post_auth_login")
async def login(payload: Login, request: Request, response: Response, db: Db) -> SessionView:
    require_origin(request)
    email = payload.email.lower()
    await limit_login(request, email)
    user = await db.scalar(select(User).where(func.lower(User.email) == email).with_for_update())
    matched = await verify_password(
        payload.password.get_secret_value(), user.password_hash if user else None
    )
    if not matched or user is None or not user.active:
        raise ApiError(401, "INVALID_CREDENTIALS", "Invalid email or password.")

    now = datetime.now(UTC)
    old_token = request.cookies.get(COOKIE, "")
    if cookie_pattern.fullmatch(old_token):
        await db.execute(
            update(LoginSession)
            .where(LoginSession.token_hash == digest(old_token), LoginSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    token = token_urlsafe(32)
    session = LoginSession(
        user_id=user.id,
        token_hash=digest(token),
        csrf_hash=digest(token_urlsafe(32)),
        expires_at=now + TTL,
    )
    db.add(session)
    await db.flush()
    settings: Settings = request.app.state.settings
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(TTL.total_seconds()),
        httponly=True,
        secure=settings.public_origin.startswith("https://"),
        samesite="lax",
    )
    return await session_view(db, Actor(user, session, token))


@router.get("/me", operation_id="get_auth_me")
async def me(actor: Authenticated, db: Db) -> SessionView:
    return await session_view(db, actor)


@router.post("/logout", operation_id="post_auth_logout", status_code=204)
async def logout(actor: MutationActor, request: Request, response: Response) -> None:
    actor.session.revoked_at = datetime.now(UTC)
    settings: Settings = request.app.state.settings
    response.delete_cookie(
        COOKIE, httponly=True, secure=settings.public_origin.startswith("https://"), samesite="lax"
    )
