import json
import math
from datetime import UTC, datetime
from typing import Any

from opspilot.connectors.transport import ConnectorError, Reader, Target

HITS = "redis_keyspace_hits_total"
MISSES = "redis_keyspace_misses_total"
REDIS_METRICS = {
    HITS: ("hits", "requests", "delta"),
    MISSES: ("misses", "requests", "delta"),
    "redis_evicted_keys_total": ("evictions", "keys", "delta"),
    "redis_expired_keys_total": ("expirations", "keys", "delta"),
    "redis_memory_used_bytes": ("memory", "bytes", "sum"),
    "opspilot_redis_latency_p95_seconds": ("redis_latency_p95", "seconds", "max"),
    "opspilot_origin_latency_p95_seconds": ("origin_latency_p95", "seconds", "max"),
    "opspilot_db_queries_total": ("db_queries", "queries", "delta"),
}
CLOUDFLARE_STATUSES = {
    "HIT",
    "MISS",
    "BYPASS",
    "EXPIRED",
    "DYNAMIC",
    "STALE",
    "UPDATING",
    "REVALIDATED",
    "NONE",
    "UNKNOWN",
}
CF_SETTINGS = """
query CacheCapabilities($zone: string) {
  viewer { zones(filter: {zoneTag: $zone}) {
    zoneTag
    settings {
      httpRequestsAdaptiveGroups { enabled availableFields maxPageSize maxDuration notOlderThan }
    }
  } }
}
"""

Series = dict[str, dict[str, list[tuple[float, float]]]]


def invalid() -> ConnectorError:
    return ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")


async def redis_series(client: Reader, target: Target, start: datetime, end: datetime) -> Series:
    seconds = math.ceil((end - start).total_seconds()) + 1
    label_match = ",".join(
        f"{key}={json.dumps(value)}" for key, value in sorted(target.metric_labels.items())
    )
    names = "|".join(REDIS_METRICS)
    payload = await client.read(
        "/api/v1/query",
        {
            "query": f'{{__name__=~"{names}",{label_match}}}[{seconds}s]',
            "time": str(end.timestamp()),
            "limit": "65",
        },
    )
    data = payload.get("data")
    if payload.get("status") != "success" or payload.get("warnings") or not isinstance(data, dict):
        raise invalid()
    rows = data.get("result")
    if data.get("resultType") != "matrix" or not isinstance(rows, list) or len(rows) >= 65:
        raise invalid()
    series: Series = {}
    identities: set[tuple[str, str]] = set()
    lower, upper = start.timestamp(), end.timestamp()
    for row in rows:
        labels = row.get("metric") if isinstance(row, dict) else None
        if not isinstance(labels, dict) or any(
            labels.get(key) != value for key, value in target.metric_labels.items()
        ):
            raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
        metric = labels.get("__name__")
        instance = labels.get("instance")
        if (
            not isinstance(metric, str)
            or metric not in REDIS_METRICS
            or not isinstance(instance, str)
            or not 0 < len(instance) <= 256
            or (metric, instance) in identities
            or len(labels) > 32
            or not all(isinstance(value, str) and len(value) <= 256 for value in labels.values())
        ):
            raise invalid()
        identities.add((metric, instance))
        identity = json.dumps(
            {key: value for key, value in labels.items() if key != "__name__"}, sort_keys=True
        )
        values = row.get("values")
        if not isinstance(values, list) or not 0 < len(values) <= 10_000:
            raise invalid()
        points: list[tuple[float, float]] = []
        last = -math.inf
        for sample in values:
            if (
                not isinstance(sample, list)
                or len(sample) != 2
                or type(sample[0]) not in (int, float)
                or not isinstance(sample[1], str)
            ):
                raise invalid()
            stamp, raw = sample
            try:
                number = float(raw)
            except ValueError:
                raise invalid() from None
            if not (math.isfinite(stamp) and stamp > last and stamp <= upper):
                raise invalid()
            last = stamp
            if stamp >= lower and 0 <= number <= 1e25:
                points.append((stamp, number))
        series.setdefault(metric, {})[identity] = points
    return series


def cf_zone(payload: dict[str, Any], zone_id: str) -> dict[str, Any]:
    if payload.get("errors"):
        raise ConnectorError("capability", "CDN_QUERY_UNAVAILABLE")
    data = payload.get("data")
    viewer = data.get("viewer") if isinstance(data, dict) else None
    zones = viewer.get("zones") if isinstance(viewer, dict) else None
    if zones == []:
        raise ConnectorError("auth", "ZONE_NOT_AUTHORIZED")
    if not isinstance(zones, list) or len(zones) != 1 or not isinstance(zones[0], dict):
        raise invalid()
    zone = zones[0]
    if zone.get("zoneTag") != zone_id:
        raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
    return zone


async def cf_capabilities(client: Reader, target: Target) -> tuple[set[str], int, int, int]:
    assert target.zone_id is not None
    zone = cf_zone(
        await client.cloudflare_query(CF_SETTINGS, {"zone": target.zone_id}), target.zone_id
    )
    settings = zone.get("settings")
    dataset = settings.get("httpRequestsAdaptiveGroups") if isinstance(settings, dict) else None
    if not isinstance(dataset, dict) or dataset.get("enabled") is not True:
        raise ConnectorError("capability", "CDN_PLAN_UNSUPPORTED")
    fields = dataset.get("availableFields")
    page, duration, history = (
        dataset.get(k) for k in ("maxPageSize", "maxDuration", "notOlderThan")
    )
    if (
        not isinstance(fields, list)
        or not all(isinstance(field, str) for field in fields)
        or type(page) is not int
        or type(duration) is not int
        or type(history) is not int
        or min(page, duration, history) < 1
    ):
        raise invalid()
    if not {"count", "dimensions_cacheStatus"} <= set(fields):
        raise ConnectorError("capability", "CDN_PLAN_UNSUPPORTED")
    return set(fields), min(128, page), duration, history


async def cdn_counts(
    client: Reader,
    target: Target,
    start: datetime,
    end: datetime,
) -> tuple[dict[str, float], float | None, float | None]:
    fields, limit, duration, history = await cf_capabilities(client, target)
    if (end - start).total_seconds() > duration or (
        datetime.now(UTC) - start
    ).total_seconds() > history:
        raise ConnectorError("capability", "CDN_PLAN_WINDOW_UNSUPPORTED")
    zone_id = target.zone_id
    assert zone_id is not None
    count_origins = "dimensions_originResponseStatus" in fields
    byte_field = "sum_originResponseBytes" in fields
    origin_status = "originResponseStatus" if count_origins else ""
    extra = "sum { originResponseBytes }" if byte_field else ""
    query = f"""
    query CacheStatus($zone: string, $start: Time, $end: Time) {{
      viewer {{ zones(filter: {{zoneTag: $zone}}) {{
        zoneTag
        series: httpRequestsAdaptiveGroups(limit: {limit}, orderBy: [count_DESC],
          filter: {{datetime_geq: $start, datetime_lt: $end, requestSource: "eyeball"}}) {{
          count dimensions {{ cacheStatus {origin_status} }} {extra}
        }}
      }} }}
    }}
    """
    data = cf_zone(
        await client.cloudflare_query(
            query, {"zone": zone_id, "start": start.isoformat(), "end": end.isoformat()}
        ),
        zone_id,
    )
    rows = data.get("series")
    if not isinstance(rows, list) or len(rows) >= limit:
        raise invalid()
    seen = set()
    counts: dict[str, float] = {}
    origin = 0.0 if rows and count_origins else None
    origin_bytes = 0.0 if rows and byte_field else None
    for row in rows:
        dims = row.get("dimensions") if isinstance(row, dict) else None
        if not isinstance(dims, dict) or not isinstance(dims.get("cacheStatus"), str):
            raise invalid()
        status = dims["cacheStatus"].upper()
        code = dims.get("originResponseStatus") if count_origins else 0
        if code is None:
            origin = None
        elif type(code) is not int or not (code == 0 or 100 <= code <= 599):
            raise invalid()
        if (status, code) in seen or len(status) > 40:
            raise invalid()
        seen.add((status, code))
        count = nonnegative(row.get("count"))
        key = status if status in CLOUDFLARE_STATUSES else "OTHER"
        counts[key] = counts.get(key, 0) + count
        if origin is not None and code is not None and code > 0:
            origin += count
        if origin_bytes is not None:
            sums = row.get("sum")
            if not isinstance(sums, dict) or sums.get("originResponseBytes") is None:
                origin_bytes = None
            else:
                origin_bytes += nonnegative(sums["originResponseBytes"])
    return counts, origin, origin_bytes


def nonnegative(raw: object) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not 0 <= raw <= 1e25:
        raise invalid()
    return float(raw)
