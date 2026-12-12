from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import AwareDatetime
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select

from opspilot.core.errors import ApiError
from opspilot.modules.analytics.cache import CacheAnalytics, Layer, cache_analytics, valid_window
from opspilot.modules.analytics.models import Snapshot
from opspilot.modules.identity.auth import Authenticated, Db
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.integrations.router import ConnectorPolicy
from opspilot.modules.integrations.service import scoped
from opspilot.modules.performance.scaling import for_window
from opspilot.modules.performance.schemas import Scaling

router = APIRouter(tags=["analytics"])


@router.get("/analytics/scaling", operation_id="get_analytics_scaling")
async def scaling(
    environment_id: UUID, start: AwareDatetime, end: AwareDatetime, actor: Authenticated, db: Db
) -> Scaling:
    await scoped(db, actor.user.id, environment_id)
    window = Window(start=start.astimezone(UTC), end=end.astimezone(UTC))
    now = datetime.now(UTC)
    if end - start > timedelta(hours=6) or end > now + timedelta(minutes=1):
        raise ApiError(422, "INVALID_WINDOW", "Use a historical window of up to six hours.")
    return await for_window(db, environment_id, window)


async def limit_reads(request: Request, env: UUID, layer: Layer, now: datetime) -> None:
    broker: Redis = request.app.state.broker
    minute, elapsed = divmod(int(now.timestamp()), 60)
    key = f"analytics:cache:{env}:{layer}:{minute}"
    try:
        async with broker.pipeline(transaction=True) as pipeline:
            pipeline.incr(key)
            pipeline.expire(key, 60, nx=True)
            count, _ = await pipeline.execute()
    except RedisError as error:
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "Cache analytics is temporarily unavailable."
        ) from error
    if count > 12:
        raise ApiError(
            429,
            "RATE_LIMITED",
            "The cache source has reached its query budget.",
            {"Retry-After": str(60 - elapsed)},
        )


@router.get("/analytics/cache", operation_id="get_analytics_cache")
async def cache(
    request: Request,
    environment_id: UUID,
    layer: Layer,
    start: AwareDatetime,
    end: AwareDatetime,
    actor: Authenticated,
    db: Db,
    policy: ConnectorPolicy,
) -> CacheAnalytics:
    await scoped(db, actor.user.id, environment_id)
    now = datetime.now(UTC)
    window = Window(start=start.astimezone(UTC), end=end.astimezone(UTC))
    if not valid_window(window, now):
        raise ApiError(
            422, "INVALID_WINDOW", "Use a window of 2 minutes to 6 hours within the last 31 days."
        )
    if policy.cache_enabled:
        await limit_reads(request, environment_id, layer, now)
    result, connector = await cache_analytics(db, policy, environment_id, layer, window)
    await scoped(db, actor.user.id, environment_id)
    if connector is not None and any(metric.status == "OK" for metric in result.metrics):
        # Keep periodic aggregates without allowing repeated page loads to write duplicates.
        locked = await db.scalar(
            select(
                func.pg_try_advisory_xact_lock(func.hashtextextended(f"cache:{connector.id}", 0))
            )
        )
        if locked and not await db.scalar(
            select(Snapshot.id)
            .where(
                Snapshot.environment_id == environment_id,
                Snapshot.integration_id == connector.id,
                Snapshot.kind == "CACHE",
                Snapshot.observed_at >= now - timedelta(minutes=1),
            )
            .limit(1)
        ):
            db.add(
                Snapshot(
                    environment_id=environment_id,
                    integration_id=connector.id,
                    kind="CACHE",
                    window_start=window.start,
                    window_end=window.end,
                    observed_at=now,
                    summary=result.model_dump(mode="json"),
                )
            )
    return result
