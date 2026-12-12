import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.governance import MetricTemplate, cloud_metrics, github
from opspilot.connectors.providers import (
    KUBERNETES_COLLECTIONS,
    RESOURCE_NAME,
    SAFE_LABEL,
    selector,
)
from opspilot.connectors.transport import ConnectorError, Policy, Reader, reader
from opspilot.modules.agents.schemas import ToolStatus
from opspilot.modules.analytics.cache import Layer, cache_analytics, valid_window
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.integrations.models import Integration, Mapping, Resource
from opspilot.modules.integrations.service import active_reference, target_config
from opspilot.modules.performance.models import Run
from opspilot.modules.runbooks.service import citations
from opspilot.modules.security_events.models import SecurityEvent

Tool = Literal[
    "get_resource_health",
    "get_kubernetes_events",
    "get_pod_logs",
    "query_metrics",
    "query_logs",
    "query_cache_metrics",
    "get_performance_result",
    "get_security_events",
    "search_runbooks",
    "get_deployment_history",
    "get_cloud_metrics",
]

METRICS = {
    "CPU_USAGE": ("opspilot_service_cpu_cores", "cores"),
    "MEMORY_USAGE": ("opspilot_service_memory_bytes", "bytes"),
    "MEMORY_LIMIT": ("opspilot_service_memory_limit_bytes", "bytes"),
    "CPU_THROTTLING": ("opspilot_service_cpu_throttling_ratio", "ratio"),
    "HTTP_ERROR_RATE": ("opspilot_service_http_error_ratio", "ratio"),
    "HTTP_LATENCY_P95": ("opspilot_service_http_p95_seconds", "seconds"),
    "REQUEST_RATE": ("opspilot_service_request_rate", "requests/s"),
    "READY_REPLICAS": ("opspilot_service_ready_replicas", "replicas"),
}
LOG_FILTERS = {
    "RECENT": "",
    "ERRORS": ' |~ "(?i)error|exception|fatal"',
    "TIMEOUTS": ' |~ "(?i)timeout|timed out|deadline exceeded"',
    "STARTUP": ' |~ "(?i)starting|started|ready"',
}
LABEL_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
REASONS = frozenset(
    {
        "OOMKilled",
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "Unhealthy",
        "Failed",
        "BackOff",
        "FailedScheduling",
        "FailedMount",
        "Pulled",
        "Started",
        "Killing",
        "Evicted",
    }
)


@dataclass(frozen=True)
class Call:
    name: Tool
    resource_id: UUID | None
    window: Window
    template: str | None = None
    previous: bool = False

    def args(self) -> dict[str, object]:
        if self.name == "query_cache_metrics":
            return {"layer": self.template, "window": self.window.model_dump(mode="json")}
        if self.name == "get_performance_result":
            return {"run_id": str(self.resource_id)}
        if self.name == "get_security_events":
            return {"window": self.window.model_dump(mode="json")}
        if self.name == "search_runbooks":
            return {"query": self.template}
        args: dict[str, object] = {"resource_id": str(self.resource_id)}
        if self.name in {
            "get_kubernetes_events",
            "query_metrics",
            "query_logs",
            "get_deployment_history",
            "get_cloud_metrics",
        }:
            args["window"] = self.window.model_dump(mode="json")
        if self.template is not None:
            args["template"] = self.template
        if self.name == "get_pod_logs":
            args["previous"] = self.previous
        return args


@dataclass(frozen=True)
class Reading:
    source: str
    status: ToolStatus
    summary: str
    observed_at: datetime
    content: dict[str, object] = field(default_factory=dict)
    error_code: str | None = None

    @property
    def usable(self) -> bool:
        return self.status in {"OK", "TRUNCATED"} and bool(self.content)


def reading(
    source: str,
    content: dict[str, object],
    summary: str,
    *,
    truncated: bool = False,
    observed_at: datetime | None = None,
) -> Reading:
    status: ToolStatus = "TRUNCATED" if truncated else "OK" if content else "EMPTY"
    return Reading(source, status, summary, observed_at or datetime.now(UTC), content)


def invalid() -> ConnectorError:
    return ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")


def when(value: object) -> datetime | None:
    if isinstance(value, str) and len(value) < 40:
        try:
            date = datetime.fromisoformat(value)
        except ValueError:
            return None
        if date.tzinfo is not None:
            return date.astimezone(UTC)
    return None


def structure_log(line: str) -> str:
    # Free text is untrusted even after obvious credential patterns are removed.
    # Retain only a server-defined event class and time.
    lowered = line.lower()
    for words, category in (
        (("outofmemory", "out of memory", "oomkilled"), "MEMORY_PRESSURE"),
        (("timeout", "timed out", "deadline exceeded"), "TIMEOUT"),
        (("error", "exception", "fatal"), "ERROR"),
        (("starting", "started", "ready"), "STARTUP"),
    ):
        if any(word in lowered for word in words):
            return category
    return "OTHER"


async def mapped_target(
    db: AsyncSession,
    resource: Resource,
    kind: str,
) -> tuple[Integration, dict[str, str]]:
    rows = (
        (
            await db.execute(
                select(Integration, Mapping.selectors)
                .join(
                    Mapping,
                    (Mapping.source_integration_id == Integration.id)
                    & (Mapping.environment_id == Integration.environment_id),
                )
                .where(
                    Mapping.resource_id == resource.id,
                    Mapping.environment_id == resource.environment_id,
                    Mapping.verified_at.is_not(None),
                    Integration.kind == kind,
                )
                .limit(2)
            )
        )
        .tuples()
        .all()
    )
    if len(rows) != 1:
        raise ConnectorError("policy", "MAPPING_REQUIRED" if not rows else "AMBIGUOUS_MAPPING")
    integration, labels = rows[0]
    if integration.state not in {"CONNECTED", "DEGRADED"}:
        raise ConnectorError("policy", "CONNECTOR_UNAVAILABLE")
    if (
        not 2 <= len(labels) <= 8
        or labels.get("namespace") != resource.namespace
        or any(not LABEL_KEY.fullmatch(key) or key.startswith("__") for key in labels)
        or any(not SAFE_LABEL.fullmatch(value) for value in labels.values())
    ):
        raise ConnectorError("policy", "INVALID_MAPPING")
    return integration, labels


async def resource_and_connector(
    db: AsyncSession,
    env: UUID,
    id: UUID,
) -> tuple[Resource, Integration]:
    row = (
        await db.execute(
            select(Resource, Integration)
            .join(
                Integration,
                (Integration.id == Resource.integration_id)
                & (Integration.environment_id == Resource.environment_id),
            )
            .where(
                Resource.id == id, Resource.environment_id == env, Integration.kind == "KUBERNETES"
            )
        )
    ).one_or_none()
    if row is None:
        raise ConnectorError("policy", "RESOURCE_NOT_AUTHORIZED")
    resource, integration = row
    if resource.stale or resource.last_seen_at < datetime.now(UTC) - timedelta(minutes=15):
        raise ConnectorError("policy", "RESOURCE_STALE")
    if integration.state != "CONNECTED":
        raise ConnectorError("policy", "CONNECTOR_UNAVAILABLE")
    return resource, integration


async def kube_object(client: Reader, path: str, resource: Resource) -> dict[str, Any]:
    obj = await client.read(path, {})
    meta = obj.get("metadata")
    if (
        obj.get("kind") != resource.kind
        or not isinstance(meta, dict)
        or meta.get("uid") != resource.external_uid
        or meta.get("namespace") != resource.namespace
        or meta.get("name") != resource.name
    ):
        raise ConnectorError("policy", "RESOURCE_UID_CHANGED")
    return obj


def health_reading(obj: dict[str, Any], resource: Resource) -> Reading:
    values = obj.get("status", {})
    if not isinstance(values, dict):
        raise invalid()
    observations: dict[str, object] = {"kind": resource.kind}
    for key in ("readyReplicas", "availableReplicas", "replicas", "unavailableReplicas"):
        value = values.get(key)
        if type(value) is int and 0 <= value <= 100_000:
            observations[key] = value
    phase = values.get("phase")
    if isinstance(phase, str) and phase in {"Pending", "Running", "Succeeded", "Failed", "Unknown"}:
        observations["phase"] = phase
    containers = values.get("containerStatuses", [])
    reasons = set()
    if isinstance(containers, list):
        for container in containers[:32]:
            if not isinstance(container, dict):
                continue
            for key in ("state", "lastState"):
                state = container.get(key)
                if isinstance(state, dict):
                    for kind in ("waiting", "terminated"):
                        detail = state.get(kind)
                        reason = detail.get("reason") if isinstance(detail, dict) else None
                        if isinstance(reason, str) and reason in REASONS:
                            reasons.add(reason)
    if reasons:
        observations["reasons"] = sorted(reasons)
    return reading("Kubernetes", observations, "Read scoped Kubernetes resource status.")


async def event_reading(client: Reader, resource: Resource, window: Window) -> Reading:
    payload = await client.read(
        f"/api/v1/namespaces/{resource.namespace}/events",
        {
            "fieldSelector": f"involvedObject.uid={resource.external_uid}",
            "limit": "100",
        },
    )
    items = payload.get("items")
    meta = payload.get("metadata")
    if not isinstance(items, list) or not isinstance(meta, dict) or len(items) > 100:
        raise invalid()
    output = []
    timestamps = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("involvedObject"), dict):
            raise invalid()
        target = item["involvedObject"]
        if (
            target.get("uid") != resource.external_uid
            or target.get("namespace") != resource.namespace
        ):
            raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")
        timestamp = when(item.get("eventTime")) or when(item.get("lastTimestamp"))
        metadata = item.get("metadata")
        if timestamp is None and isinstance(metadata, dict):
            timestamp = when(metadata.get("creationTimestamp"))
        reason = item.get("reason")
        if timestamp is not None and window.start <= timestamp <= window.end:
            timestamps.append(timestamp)
            output.append(
                {
                    "observed_at": timestamp.isoformat(),
                    "reason": reason if isinstance(reason, str) and reason in REASONS else "OTHER",
                }
            )
    return reading(
        "Kubernetes events",
        {"events": output} if output else {},
        "Read scoped Kubernetes event classifications.",
        truncated=bool(meta.get("continue")),
        observed_at=max(timestamps, default=None),
    )


async def kube_read(client: Reader, resource: Resource, call: Call) -> Reading:
    if (
        not RESOURCE_NAME.fullmatch(resource.name)
        or not RESOURCE_NAME.fullmatch(resource.namespace)
        or not re.fullmatch(r"[a-fA-F0-9-]{36}", resource.external_uid)
        or resource.kind not in KUBERNETES_COLLECTIONS
    ):
        raise ConnectorError("policy", "INVALID_RESOURCE")
    group, collection = KUBERNETES_COLLECTIONS[resource.kind]
    path = f"{group}/namespaces/{resource.namespace}/{collection}/{resource.name}"
    obj = await kube_object(client, path, resource)
    if call.name == "get_resource_health":
        return health_reading(obj, resource)
    if call.name == "get_kubernetes_events":
        return await event_reading(client, resource, call.window)
    spec = obj.get("spec", {})
    containers = spec.get("containers") if isinstance(spec, dict) else None
    if resource.kind != "Pod" or not isinstance(containers, list) or len(containers) != 1:
        raise ConnectorError("policy", "SINGLE_CONTAINER_POD_REQUIRED")
    name = containers[0].get("name") if isinstance(containers[0], dict) else None
    if not isinstance(name, str) or not RESOURCE_NAME.fullmatch(name):
        raise invalid()
    raw, truncated = await client.read_text(
        path + "/log",
        {
            "container": name,
            "previous": str(call.previous).lower(),
            "sinceTime": call.window.start.isoformat(),
            "tailLines": "100",
            "limitBytes": "12288",
            "timestamps": "true",
        },
        limit=12288,
    )
    await kube_object(client, path, resource)
    rows = []
    dates = []
    for line in raw.splitlines()[:100]:
        timestamp, _, text = line.partition(" ")
        observed = when(timestamp)
        if observed is not None and call.window.start <= observed <= call.window.end:
            dates.append(observed)
            rows.append({"observed_at": observed.isoformat(), "category": structure_log(text)})
    return reading(
        "Kubernetes pod logs",
        {"logs": rows} if rows else {},
        "Read scoped pod log classifications.",
        truncated=truncated or len(raw.encode()) >= 12288 or len(rows) >= 100,
        observed_at=max(dates, default=None),
    )


def provider_results(payload: dict[str, Any], kind: str) -> list[object]:
    data = payload.get("data")
    if (
        payload.get("status") != "success"
        or not isinstance(data, dict)
        or data.get("resultType") != kind
    ):
        raise invalid()
    rows = data.get("result")
    if not isinstance(rows, list) or len(rows) > 100 or payload.get("warnings"):
        raise invalid()
    return rows


def check_labels(actual: object, labels: dict[str, str]) -> None:
    if not isinstance(actual, dict) or any(
        actual.get(key) != value for key, value in labels.items()
    ):
        raise ConnectorError("policy", "INVALID_PROVIDER_SCOPE")


async def prometheus_read(client: Reader, labels: dict[str, str], call: Call) -> Reading:
    if call.template not in METRICS:
        raise ConnectorError("policy", "TEMPLATE_NOT_AUTHORIZED")
    metric, unit = METRICS[call.template]
    window = call.window
    start, end = math.ceil(window.start.timestamp()), math.floor(window.end.timestamp())
    if start >= end:
        return reading("Prometheus", {}, "No whole-second samples fit in this window.")
    step = max(1, math.ceil((end - start) / 249))
    result = provider_results(
        await client.read(
            "/api/v1/query_range",
            {
                "query": metric + selector(labels),
                "start": str(start),
                "end": str(end),
                "step": str(step),
                "limit": "2",
            },
        ),
        "matrix",
    )
    if len(result) > 1:
        raise ConnectorError("policy", "AMBIGUOUS_SERIES")
    points = []
    last = None
    for row in result:
        if not isinstance(row, dict) or not isinstance(row.get("values"), list):
            raise invalid()
        check_labels(row.get("metric"), labels)
        if len(row["values"]) > 500:
            raise invalid()
        for point in row["values"]:
            if (
                not isinstance(point, list)
                or len(point) != 2
                or not isinstance(point[0], int | float)
                or not isinstance(point[1], str)
            ):
                raise invalid()
            timestamp, raw = point
            if not start <= timestamp <= end:
                raise invalid()
            try:
                value = float(raw)
            except ValueError:
                continue
            if not math.isfinite(value) or value < 0 or (unit == "ratio" and value > 1):
                continue
            observed = datetime.fromtimestamp(timestamp, UTC)
            last = max(last, observed) if last is not None else observed
            points.append([observed.isoformat(), value])
    # JSON byte budget is enforced again before storage.
    return reading(
        "Prometheus",
        {"points": points, "unit": unit, "template": call.template} if points else {},
        "Read a verified Prometheus metric template.",
        observed_at=last,
    )


async def loki_read(client: Reader, labels: dict[str, str], call: Call) -> Reading:
    if call.template not in LOG_FILTERS:
        raise ConnectorError("policy", "TEMPLATE_NOT_AUTHORIZED")
    window = call.window
    start, end = int(window.start.timestamp() * 10**9), int(window.end.timestamp() * 10**9)
    rows = provider_results(
        await client.read(
            "/loki/api/v1/query_range",
            {
                "query": selector(labels) + LOG_FILTERS[call.template],
                "start": str(start),
                "end": str(end),
                "limit": "100",
                "direction": "backward",
            },
        ),
        "streams",
    )
    output: list[dict[str, str]] = []
    last = None
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("values"), list):
            raise invalid()
        check_labels(row.get("stream"), labels)
        for point in row["values"]:
            if (
                not isinstance(point, list)
                or len(point) < 2
                or not isinstance(point[0], str)
                or not re.fullmatch(r"[0-9]{1,20}", point[0])
                or not isinstance(point[1], str)
            ):
                raise invalid()
            stamp = int(point[0])
            if not start <= stamp <= end or len(output) >= 100:
                raise invalid()
            observed = datetime.fromtimestamp(stamp / 10**9, UTC)
            last = max(last, observed) if last is not None else observed
            output.append(
                {"observed_at": observed.isoformat(), "category": structure_log(point[1])}
            )
    return reading(
        "Loki",
        {"logs": output} if output else {},
        "Read redacted Loki event classifications.",
        truncated=len(output) >= 100,
        observed_at=last,
    )


async def execute(db: AsyncSession, policy: Policy, env: UUID, call: Call) -> Reading:
    if call.name == "search_runbooks":
        if not policy.runbooks_enabled or call.template is None:
            raise ConnectorError("policy", "RUNBOOKS_DISABLED")
        matches = await citations(db, env, call.template)
        return reading(
            "Runbook catalog",
            {"runbook_citations": matches} if matches else {},
            "Retrieved versioned, untrusted runbook citations.",
        )
    if call.name == "get_security_events":
        if not policy.security_enabled:
            raise ConnectorError("policy", "SECURITY_CENTER_DISABLED")
        rows = (
            await db.scalars(
                select(SecurityEvent)
                .where(
                    SecurityEvent.environment_id == env,
                    SecurityEvent.observed_at >= call.window.start,
                    SecurityEvent.observed_at < call.window.end,
                )
                .order_by(SecurityEvent.observed_at.desc(), SecurityEvent.id)
                .limit(8)
            )
        ).all()
        events = [
            {
                "id": str(row.id),
                "at": row.observed_at.isoformat(),
                "synthetic": row.synthetic,
                "classification": row.classification,
                "basis": row.details.get("basis"),
                "requests": row.details.get("requests"),
                "matches": row.details.get("matches"),
                "baseline_samples": row.details.get("baseline_samples"),
                "action": row.details.get("action"),
            }
            for row in rows
        ]
        return reading(
            "Security Center",
            {"security_events": events} if events else {},
            "Read bounded defensive security observations.",
            observed_at=rows[0].observed_at if rows else None,
        )
    if call.name in {"get_cloud_metrics", "get_deployment_history"}:
        return await governance_evidence(db, policy, env, call)
    if call.name == "get_performance_result":
        row = await db.scalar(
            select(Run).where(
                Run.id == call.resource_id,
                Run.environment_id == env,
                Run.state.in_(("SUCCEEDED", "FAILED", "ABORTED", "CANCELLED")),
            )
        )
        if row is None:
            return reading("Performance Lab", {}, "No recorded test result exists in this scope.")
        measurements = row.result or {}
        return reading(
            "Performance Lab",
            {
                "performance_run_id": str(row.id),
                "state": row.state,
                "slo": row.slo_result,
                **{
                    key: measurements.get(key)
                    for key in (
                        "p95_ms",
                        "error_rate",
                        "completed_requests",
                        "dropped_iterations",
                        "scaling",
                        "partial",
                    )
                },
            },
            "Read recorded k6 metrics and aligned Kubernetes observations.",
            observed_at=row.finished_at,
        )
    if call.name == "query_cache_metrics":
        if call.template not in {"REDIS", "CDN"} or not valid_window(
            call.window, datetime.now(UTC)
        ):
            raise ConnectorError("policy", "INVALID_CACHE_REQUEST")
        layer: Layer = "CDN" if call.template == "CDN" else "REDIS"
        result, _ = await cache_analytics(db, policy, env, layer, call.window)
        available = [row for row in result.metrics if row.status == "OK"]
        if not available:
            return reading(layer, {}, "Cache telemetry was unavailable for the selected window.")
        return reading(
            available[0].source,
            {
                "cache_layer": layer,
                "hit_ratio": result.hit_ratio,
                "hits": result.hits,
                "misses": result.misses,
                "trend": [
                    {"name": row.name, "time": row.observed_at.isoformat(), "value": row.value}
                    for row in available
                    if row.name.endswith("_sample") and row.observed_at
                ],
            },
            "Read aggregate cache and available backing-service telemetry.",
            observed_at=max(
                (row.observed_at for row in available if row.observed_at), default=None
            ),
        )
    assert call.resource_id is not None
    resource, kube = await resource_and_connector(db, env, call.resource_id)
    integration = kube
    labels: dict[str, str] = {}
    if call.name in {"query_metrics", "query_logs"}:
        integration, labels = await mapped_target(
            db,
            resource,
            "PROMETHEUS" if call.name == "query_metrics" else "LOKI",
        )
    config = target_config(integration)
    if resource.namespace not in config.namespace_allowlist:
        raise ConnectorError("policy", "NAMESPACE_NOT_AUTHORIZED")
    reference = await active_reference(db, integration)
    target = policy.select(env, integration.kind, integration.endpoint, config, reference)
    async with reader(policy, target, reference) as client:
        if call.name == "query_metrics":
            return await prometheus_read(client, labels, call)
        if call.name == "query_logs":
            return await loki_read(client, labels, call)
        return await kube_read(client, resource, call)


async def governance_evidence(db: AsyncSession, policy: Policy, env: UUID, call: Call) -> Reading:
    resource = await db.scalar(
        select(Resource).where(
            Resource.id == call.resource_id,
            Resource.environment_id == env,
            ~Resource.stale,
        )
    )
    if resource is None:
        raise ConnectorError("policy", "RESOURCE_NOT_AUTHORIZED")
    is_aws = call.name == "get_cloud_metrics"
    kind = "AWS" if is_aws else "GITHUB"
    candidates = (
        await db.scalars(
            select(Integration)
            .where(
                Integration.environment_id == env,
                Integration.kind == kind,
                Integration.state.in_(("CONNECTED", "DEGRADED")),
            )
            .limit(2)
        )
    ).all()
    if len(candidates) != 1:
        raise ConnectorError("capability", "CLOUD_SOURCE_UNAVAILABLE")
    source = candidates[0]
    reference = await active_reference(db, source)
    route = policy.select(env, kind, source.endpoint, target_config(source), reference)
    if resource.namespace not in target_config(source).namespace_allowlist or reference is None:
        raise ConnectorError("policy", "RESOURCE_NOT_AUTHORIZED")
    start, end = call.window.start, call.window.end
    if is_aws:
        templates: dict[str, MetricTemplate] = {
            "EC2_STATUS": "EC2_STATUS",
            "CPU_USAGE": "CPU_USAGE",
            "NETWORK_BYTES": "NETWORK_BYTES",
            "ALB_ERROR_RATE": "ALB_ERROR_RATE",
        }
        template = templates.get(call.template or "")
        if template is None:
            raise ConnectorError("policy", "CLOUD_TEMPLATE_NOT_AUTHORIZED")
        values = await cloud_metrics(policy, route, reference, resource.id, template, start, end)
        content: dict[str, object] = (
            {"cloud_metrics": values, "template": template} if values else {}
        )
    else:
        if route.github is None or resource.id not in route.github.resource_ids:
            raise ConnectorError("policy", "REPOSITORY_NOT_AUTHORIZED")
        async with reader(policy, route, reference) as client:
            deployments = await github(client, route, start, end)
        content = {"deployments": deployments} if deployments else {}
    current = (
        await db.execute(
            select(Integration.version, Integration.state).where(
                Integration.id == source.id,
                Integration.environment_id == env,
            )
        )
    ).one_or_none()
    if current is None or current.version != source.version or current.state == "REVOKED":
        raise ConnectorError("policy", "CLOUD_SOURCE_REVOKED")
    return reading(kind, content, "Read fixed, scoped cloud metadata.")
