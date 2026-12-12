import asyncio
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.cache_metrics import (
    HITS,
    MISSES,
    REDIS_METRICS,
    Series,
    cdn_counts,
    redis_series,
)
from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.modules.identity.schemas import Input
from opspilot.modules.incidents.dashboard import Metric, MetricStatus
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.integrations.models import Integration
from opspilot.modules.integrations.service import active_reference, target_config

Layer = Literal["REDIS", "CDN"]
MAX_WINDOW = timedelta(hours=6)
MIN_WINDOW = timedelta(minutes=2)
MAX_LOOKBACK = timedelta(days=31)

CDN_LIMITS = [
    "CDN ratio uses only explicit HIT and MISS counts. Other cache statuses are separate.",
    "Cloudflare request counts may be estimated from sampled visitor traffic.",
]
REDIS_LIMITS = [
    "Counter deltas use observed scrapes inside the window, with resets handled per instance.",
    "Redis ratios use paired hit and miss samples. Cache layers are measured separately.",
]


class CacheAnalytics(Input):
    environment_id: UUID
    window: Window
    layer: Layer
    hits: float | None = None
    misses: float | None = None
    hit_ratio: float | None = None
    metrics: list[Metric]
    limitations: list[str]


def valid_window(window: Window, now: datetime) -> bool:
    return (
        MIN_WINDOW <= window.end - window.start <= MAX_WINDOW
        and now - MAX_LOOKBACK <= window.start
        and window.end <= now
    )


def ratio(hits: float | None, misses: float | None) -> float | None:
    if hits is None or misses is None or not hits + misses:
        return None
    return hits / (hits + misses)


def delta(points: list[tuple[float, float]]) -> float:
    return sum(
        current if current < previous else current - previous
        for (_, previous), (_, current) in zip(points, points[1:], strict=False)
    )


def covered(stamps: list[float], start: float, end: float) -> bool:
    tolerance = min(120, (end - start) / 4)
    return (
        len(stamps) >= 2
        and stamps[0] - start <= tolerance
        and end - stamps[-1] <= tolerance
        and all(right - left <= 120 for left, right in zip(stamps, stamps[1:], strict=False))
    )


def paired_counts(
    series: Series, start: float, end: float
) -> tuple[float | None, float | None, float | None]:
    hits, misses = series.get(HITS, {}), series.get(MISSES, {})
    if not hits or hits.keys() != misses.keys():
        return None, None, None
    total_hits = total_misses = 0.0
    observations = []
    for name, samples in hits.items():
        hit_points = {stamp: value for stamp, value in samples if start <= stamp <= end}
        miss_points = {stamp: value for stamp, value in misses[name] if start <= stamp <= end}
        stamps = sorted(hit_points.keys() & miss_points.keys())
        if not covered(stamps, start, end):
            return None, None, None
        # Keep intermediate reset observations even when one of the scrapes lacks its partner.
        left, right = stamps[0], stamps[-1]
        total_hits += delta(
            [(stamp, value) for stamp, value in hit_points.items() if left <= stamp <= right]
        )
        total_misses += delta(
            [(stamp, value) for stamp, value in miss_points.items() if left <= stamp <= right]
        )
        observations.append(right)
    return total_hits, total_misses, min(observations)


def measure(
    name: str,
    unit: str,
    source: str,
    value: float | None,
    stamp: float | None,
    missing: MetricStatus = "EMPTY",
) -> Metric:
    return Metric(
        name=name,
        unit=unit,
        value=value,
        source=source,
        status="OK" if value is not None else missing,
        observed_at=datetime.fromtimestamp(stamp, UTC) if stamp is not None else None,
    )


def rollup(
    rows: list[list[tuple[float, float]]], mode: str, start: float, end: float
) -> float | None:
    points = [[(t, v) for t, v in row if start <= t <= end] for row in rows]
    if not points or not all(points):
        return None
    if mode == "delta":
        if not all(covered([t for t, _ in row], start, end) for row in points):
            return None
        return sum(delta(row) for row in points)
    if any(end - row[-1][0] > min(120, (end - start) / 4) for row in points):
        return None
    return (max if mode == "max" else sum)([row[-1][1] for row in points])


def redis_result(result: CacheAnalytics, series: Series, source: str) -> None:
    start, end = result.window.start.timestamp(), result.window.end.timestamp()
    result.hits, result.misses, stamp = paired_counts(series, start, end)
    result.hit_ratio = ratio(result.hits, result.misses)
    stale: MetricStatus = (
        "STALE"
        if any(series.get(HITS, {}).values()) or any(series.get(MISSES, {}).values())
        else "EMPTY"
    )
    result.metrics.extend(
        measure(name, unit, source, value, stamp, missing)
        for name, unit, value, missing in (
            ("hits", "requests", result.hits, stale),
            ("misses", "requests", result.misses, stale),
            ("hit_ratio", "ratio", result.hit_ratio, stale if result.hits is None else "EMPTY"),
        )
    )
    if result.hits is None and stale == "STALE":
        result.limitations.append(
            "Hit and miss counters did not cover compatible instances and scrapes."
        )
    if result.hits == result.misses == 0:
        result.limitations.append("The selected window had zero observed cache lookups.")
    for metric, (name, unit, mode) in REDIS_METRICS.items():
        if metric in {HITS, MISSES}:
            continue
        points = list(series.get(metric, {}).values())
        aggregate = rollup(points, mode, start, end)
        if aggregate is not None:
            result.metrics.append(
                measure(name, unit, source, aggregate, min(row[-1][0] for row in points))
            )
        else:
            stamp = max((row[-1][0] for row in points if row), default=None)
            result.metrics.append(
                measure(name, unit, source, None, stamp, "STALE" if stamp is not None else "EMPTY")
            )

    if result.hits is not None:
        width = (end - start) / 4
        for index in range(4):
            left, right = start + index * width, start + (index + 1) * width
            interval_hits, interval_misses, _ = paired_counts(series, left, right)
            value = ratio(interval_hits, interval_misses)
            if value is None:
                continue
            result.metrics.append(measure("hit_ratio_sample", "ratio", source, value, right))
            for field in ("opspilot_origin_latency_p95_seconds", "opspilot_db_queries_total"):
                name, unit, mode = REDIS_METRICS[field]
                auxiliary = rollup(list(series.get(field, {}).values()), mode, left, right)
                if auxiliary is not None:
                    result.metrics.append(measure(f"{name}_sample", unit, source, auxiliary, right))


def cdn_result(
    result: CacheAnalytics,
    source: str,
    counts: dict[str, float],
    origin: float | None,
    origin_bytes: float | None,
) -> None:
    stamp = result.window.end.timestamp() if counts else None
    if "HIT" in counts or "MISS" in counts:
        result.hits, result.misses = counts.get("HIT", 0.0), counts.get("MISS", 0.0)
    result.hit_ratio = ratio(result.hits, result.misses)
    result.metrics.extend(
        measure(f"cache_status_{status.lower()}", "requests", source, value, stamp)
        for status, value in sorted(counts.items())
    )
    result.metrics.extend(
        [
            measure("hit_ratio", "ratio", source, result.hit_ratio, stamp),
            measure(
                "origin_requests",
                "requests",
                source,
                origin,
                stamp if origin is not None else None,
                "UNAVAILABLE",
            ),
            measure(
                "origin_bytes",
                "bytes",
                source,
                origin_bytes,
                stamp if origin_bytes is not None else None,
                "UNAVAILABLE",
            ),
        ]
    )
    if result.hit_ratio is None:
        result.limitations.append("No comparable HIT or MISS observations were available.")
    if origin is not None:
        result.limitations.append(
            "Origin requests count visitor records with a reported HTTP origin response."
        )
    if origin is None or origin_bytes is None:
        result.limitations.append(
            "Some origin metrics are unavailable for this dataset, plan or window."
        )


async def cache_analytics(
    db: AsyncSession,
    policy: Policy,
    env: UUID,
    layer: Layer,
    window: Window,
) -> tuple[CacheAnalytics, Integration | None]:
    result = CacheAnalytics(
        environment_id=env,
        window=window,
        layer=layer,
        metrics=[],
        limitations=(REDIS_LIMITS if layer == "REDIS" else CDN_LIMITS).copy(),
    )
    if not policy.cache_enabled:
        result.limitations.append("Cache analytics is disabled for this deployment.")
        return result, None
    kind = "REDIS" if layer == "REDIS" else "CLOUDFLARE"
    candidates = (
        await db.scalars(
            select(Integration)
            .where(
                Integration.environment_id == env,
                Integration.kind == kind,
                Integration.state != "REVOKED",
            )
            .order_by(Integration.capabilities.contains(["cache.read"]).desc())
            .limit(2)
        )
    ).all()
    if layer == "CDN" and len(candidates) > 1:
        # A separate WAF-only connector does not make the CDN source ambiguous.
        reported_cache = [row for row in candidates if "cache.read" in row.capabilities]
        if len(reported_cache) == 1:
            candidates = reported_cache
    if len(candidates) != 1:
        result.limitations.append(
            "Connect a cache telemetry source for this environment."
            if not candidates
            else "Keep one active source per layer in Integrations. Multiple sources were found."
        )
        return result, None
    connector = candidates[0]
    source = "Redis exporter via Prometheus" if layer == "REDIS" else "Cloudflare zone analytics"
    try:
        async with asyncio.timeout(7):
            reference = await active_reference(db, connector)
            target = policy.select(
                env, kind, connector.endpoint, target_config(connector), reference
            )
            if layer == "REDIS":
                source += (
                    f" ({target.metric_labels['namespace']}/{target.metric_labels['service']})"
                )
            async with reader(policy, target, reference) as client:
                if layer == "REDIS":
                    redis_result(
                        result, await redis_series(client, target, window.start, window.end), source
                    )
                else:
                    counts, origin, origin_bytes = await cdn_counts(
                        client, target, window.start, window.end
                    )
                    cdn_result(result, source, counts, origin, origin_bytes)
    except ConnectorError as error:
        status: MetricStatus = "DENIED" if error.step in {"policy", "auth"} else "UNAVAILABLE"
        result.metrics = [measure("hit_ratio", "ratio", source, None, None, status)]
        result.limitations.append(f"Provider check: {error.code}.")
    except TimeoutError:
        result.metrics = [measure("hit_ratio", "ratio", source, None, None, "UNAVAILABLE")]
        result.limitations.append("The provider timed out.")
    # A rotated or revoked connector must not return data obtained under an old credential.
    current = (
        await db.execute(
            select(Integration.version, Integration.state).where(
                Integration.id == connector.id,
                Integration.environment_id == env,
            )
        )
    ).one_or_none()
    if current is None or current.version != connector.version or current.state == "REVOKED":
        return CacheAnalytics(
            environment_id=env,
            layer=layer,
            window=window,
            metrics=[measure("hit_ratio", "ratio", source, None, None, "DENIED")],
            limitations=["The connector authorization changed during the request."],
        ), None
    return result, connector
