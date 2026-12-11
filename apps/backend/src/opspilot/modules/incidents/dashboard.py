import asyncio
import math
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import func, select

from opspilot.connectors.providers import SAFE_LABEL, selector
from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.modules.identity.auth import Authenticated, Db
from opspilot.modules.identity.schemas import Input
from opspilot.modules.incidents.models import Incident
from opspilot.modules.integrations.models import Integration, Mapping, Resource
from opspilot.modules.integrations.router import ConnectorPolicy
from opspilot.modules.integrations.service import active_reference, scoped, target_config

router = APIRouter(tags=["dashboard"])
MetricStatus = Literal["OK", "EMPTY", "STALE", "UNAVAILABLE", "DENIED"]
ResourceStatus = Literal["healthy", "unhealthy", "unknown", "stale"]
MAX_SERVICES = 12
METRIC_PROFILE = {
    "opspilot_service_cpu_cores": ("cpu_usage", "cores"),
    "opspilot_service_memory_bytes": ("memory_usage", "bytes"),
    "opspilot_service_http_error_ratio": ("http_error_rate", "ratio"),
    "opspilot_service_http_p95_seconds": ("http_latency_p95", "seconds"),
}
METRIC_NAMES = "|".join(("up", *METRIC_PROFILE))


class Metric(Input):
    name: str
    value: float | None
    unit: str
    status: MetricStatus
    source: str
    observed_at: datetime | None


class Dashboard(Input):
    environment_id: UUID
    generated_at: datetime
    metrics: list[Metric]
    incident_counts: dict[str, int]
    resource_counts: dict[str, int]


def parse_samples(
    payload: dict[str, Any], labels: dict[str, str], now: datetime
) -> dict[str, list[tuple[datetime, float]]]:
    invalid = ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
    data = payload.get("data")
    if (
        payload.get("status") != "success"
        or not isinstance(data, dict)
        or data.get("resultType") != "matrix"
    ):
        raise invalid
    result = data.get("result")
    if not isinstance(result, list) or len(result) >= 100 or payload.get("warnings"):
        raise invalid
    points: dict[str, list[tuple[datetime, float]]] = {}
    for item in result:
        if not isinstance(item, dict) or not isinstance(item.get("metric"), dict):
            raise invalid
        metric = item["metric"]
        if any(metric.get(key) != value for key, value in labels.items()):
            raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
        name = metric.get("__name__")
        values = item.get("values")
        if not isinstance(name, str) or (name not in METRIC_PROFILE and name != "up"):
            raise invalid
        if not isinstance(values, list) or not values:
            raise invalid
        latest = values[-1]
        if not isinstance(latest, list) or len(latest) != 2:
            raise invalid
        timestamp, value = latest
        if (
            not isinstance(timestamp, int | float)
            or not math.isfinite(timestamp)
            or not 0 <= timestamp <= now.timestamp() + 30
            or not isinstance(value, str)
        ):
            raise invalid
        try:
            number = float(value)
        except ValueError:
            if name == "up":
                raise invalid from None
            continue
        if name == "up" and number not in (0, 1):
            raise invalid
        if (
            not math.isfinite(number)
            or number < 0
            or (name == "opspilot_service_http_error_ratio" and number > 1)
        ):
            continue
        points.setdefault(name, []).append((datetime.fromtimestamp(timestamp, UTC), number))
    return points


async def sample(
    policy: Policy,
    connector: Integration,
    reference: str | None,
    labels: dict[str, str],
    now: datetime,
) -> tuple[ResourceStatus, datetime | None, list[Metric]]:
    source = f"{connector.name} · {labels.get('namespace', '')}/{labels.get('service', '')}"
    points: dict[str, list[tuple[datetime, float]]] = {}
    availability: MetricStatus = "EMPTY"
    if connector.state in {"REVOKED", "DISCONNECTED", "PENDING"}:
        availability = "UNAVAILABLE"
    elif set(labels) != {"namespace", "service"} or not all(
        SAFE_LABEL.fullmatch(value) for value in labels.values()
    ):
        availability = "DENIED"
    else:
        try:
            async with asyncio.timeout(4):
                target = policy.select(
                    connector.environment_id,
                    connector.kind,
                    connector.endpoint,
                    target_config(connector),
                    reference,
                )
                match = f'{{__name__=~"{METRIC_NAMES}",{selector(labels)[1:]}'
                async with reader(policy, target, reference) as client:
                    payload = await client.read(
                        "/api/v1/query", {"query": f"{match}[5m]", "limit": "100"}
                    )
                points = parse_samples(payload, labels, now)
        except ConnectorError as error:
            availability = "DENIED" if error.step in {"policy", "auth"} else "UNAVAILABLE"
        except TimeoutError:
            availability = "UNAVAILABLE"

    cutoff = now - timedelta(minutes=2)
    instruments = []
    for name, (key, unit) in METRIC_PROFILE.items():
        readings = points.get(name, [])
        observed_at: datetime | None = None
        value: float | None = None
        status = availability
        if len(readings) == 1:
            observed_at, reading = readings[0]
            if observed_at >= cutoff:
                status, value = "OK", reading
            else:
                status = "STALE"
        elif len(readings) > 1:
            status = "UNAVAILABLE"
        instruments.append(
            Metric(
                name=key,
                value=value,
                unit=unit,
                status=status,
                source=source,
                observed_at=observed_at,
            )
        )

    targets = points.get("up", [])
    if not targets:
        return "unknown", None, instruments
    oldest = min(time for time, _ in targets)
    if oldest < cutoff:
        return "stale", oldest, instruments
    state: ResourceStatus = "healthy" if all(value == 1 for _, value in targets) else "unhealthy"
    return state, oldest, instruments


@router.get("/dashboard", operation_id="get_dashboard")
async def dashboard(
    environment_id: UUID, actor: Authenticated, db: Db, policy: ConnectorPolicy
) -> Dashboard:
    await scoped(db, actor.user.id, environment_id)
    now = datetime.now(UTC)
    incident_rows = await db.execute(
        select(Incident.status, func.count())
        .where(Incident.environment_id == environment_id)
        .group_by(Incident.status)
    )
    incidents = dict(incident_rows.tuples().all())
    inventory = (
        Resource.environment_id == environment_id,
        Resource.kind == "Service",
    )
    stale_rule = Resource.stale | (Resource.last_seen_at < now - timedelta(minutes=15))
    total, stale = (
        await db.execute(select(func.count(), func.count().filter(stale_rule)).where(*inventory))
    ).one()
    candidates = (
        select(
            Resource.id.label("resource_id"),
            Mapping.id.label("mapping_id"),
            func.count().over(partition_by=Resource.id).label("sources"),
            func.count()
            .over(partition_by=(Mapping.source_integration_id, Mapping.selectors))
            .label("resources"),
        )
        .join(
            Mapping,
            (Mapping.resource_id == Resource.id) & (Mapping.environment_id == environment_id),
        )
        .join(
            Integration,
            (Integration.id == Mapping.source_integration_id)
            & (Integration.environment_id == environment_id),
        )
        .where(
            *inventory,
            ~stale_rule,
            Mapping.verified_at.is_not(None),
            Integration.kind == "PROMETHEUS",
        )
        .subquery()
    )
    rows = (
        (
            await db.execute(
                select(Mapping, Integration)
                .join(candidates, candidates.c.mapping_id == Mapping.id)
                .join(
                    Integration,
                    (Integration.id == Mapping.source_integration_id)
                    & (Integration.environment_id == environment_id),
                )
                .where(candidates.c.sources == 1, candidates.c.resources == 1)
                .order_by(candidates.c.resource_id)
                .limit(MAX_SERVICES)
            )
        )
        .tuples()
        .all()
    )
    inputs = [
        (connector, await active_reference(db, connector), mapping.selectors)
        for mapping, connector in rows
    ]
    # Release the database connection before waiting for private telemetry calls.
    await db.commit()
    samples = await asyncio.gather(
        *(sample(policy, connector, ref, labels, now) for connector, ref, labels in inputs)
    )
    counts = {
        "healthy": sum(state == "healthy" for state, _, _ in samples),
        "unhealthy": sum(state == "unhealthy" for state, _, _ in samples),
        "stale": stale + sum(state == "stale" for state, _, _ in samples),
    }
    counts["unknown"] = total - sum(counts.values())
    observed = [
        time for state, time, _ in samples if state in {"healthy", "unhealthy"} and time is not None
    ]
    instruments = [metric for _, _, readings in samples for metric in readings]
    states = {metric.status for metric in instruments}
    availability: MetricStatus = "EMPTY"
    if observed:
        availability = "OK"
    elif "stale" in {state for state, _, _ in samples}:
        availability = "STALE"
    elif "DENIED" in states:
        availability = "DENIED"
    elif "UNAVAILABLE" in states:
        availability = "UNAVAILABLE"
    metric = Metric(
        name="services_with_scrape_data",
        value=len(observed) if observed else None,
        unit="services",
        status=availability,
        source="Prometheus up",
        observed_at=min(observed, default=None),
    )
    return Dashboard(
        environment_id=environment_id,
        generated_at=now,
        metrics=[metric, *instruments],
        incident_counts=incidents,
        resource_counts=counts,
    )
