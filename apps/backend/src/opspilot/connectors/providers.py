import asyncio
import json
import re
import time
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from opspilot.connectors.cache_metrics import HITS, MISSES, cf_capabilities, redis_series
from opspilot.connectors.governance import cloud_metrics, github
from opspilot.connectors.transport import ConnectorError, Policy, Reader, Target, reader
from opspilot.connectors.waf import capabilities as waf_capabilities
from opspilot.modules.integrations.schemas import Config, ConnectionCheck, State

CAPABILITIES = {
    "KUBERNETES": "k8s.resources",
    "PROMETHEUS": "prometheus.metrics",
    "LOKI": "loki.logs",
    "REDIS": "cache.read",
    "CLOUDFLARE": "cache.read",
    "AWS": "aws.read",
    "GITHUB": "github.deployments",
}
KUBERNETES_COLLECTIONS = {
    "Deployment": ("/apis/apps/v1", "deployments"),
    "Pod": ("/api/v1", "pods"),
    "Service": ("/api/v1", "services"),
    "EndpointSlice": ("/apis/discovery.k8s.io/v1", "endpointslices"),
}
SAFE_LABEL = re.compile(r"[A-Za-z0-9_./:-]{1,128}")
RESOURCE_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")


class Observation(TypedDict):
    external_uid: str
    namespace: str
    kind: str
    name: str
    labels: dict[str, str]


def selector(labels: dict[str, str]) -> str:
    return (
        "{"
        + ",".join(f"{name}={json.dumps(value)}" for name, value in sorted(labels.items()))
        + "}"
    )


async def collect_series(
    client: Reader, target: Target, labels: dict[str, str]
) -> list[dict[str, Any]]:
    match = selector(labels)
    if target.kind == "LOKI":
        end = time.time_ns()
        payload = await client.read(
            "/loki/api/v1/series",
            {
                "match[]": match,
                "start": str(end - 900_000_000_000),
                "end": str(end),
            },
        )
        result = payload.get("data")
    else:
        payload = await client.read("/api/v1/query", {"query": f"up{match}", "limit": "100"})
        data = payload.get("data")
        if not isinstance(data, dict) or data.get("resultType") != "vector":
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        result = data.get("result")

    if payload.get("status") != "success" or not isinstance(result, list):
        raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
    matched = []
    for item in result:
        if not isinstance(item, dict):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        candidate = item if target.kind == "LOKI" else item.get("metric")
        if not isinstance(candidate, dict):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        if all(candidate.get(name) == value for name, value in labels.items()):
            matched.append(candidate)
    return matched


async def kubernetes_list(
    client: Reader, namespace: str, kind: str, limit: int, cursor: str = ""
) -> tuple[list[Observation], str]:
    root, collection = KUBERNETES_COLLECTIONS[kind]
    params = {"limit": str(limit)}
    if cursor:
        params["continue"] = cursor
    payload = await client.read(f"{root}/namespaces/{namespace}/{collection}", params)
    items = payload.get("items")
    page = payload.get("metadata")
    if not isinstance(items, list) or not isinstance(page, dict) or len(items) > limit:
        raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
    next_page = page.get("continue", "")
    if not isinstance(next_page, str) or len(next_page) > 4096:
        raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
    observations: list[Observation] = []
    for item in items:
        metadata = item.get("metadata") if isinstance(item, dict) else None
        if not isinstance(metadata, dict):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        uid, name = metadata.get("uid"), metadata.get("name")
        if (
            metadata.get("namespace") != namespace
            or not isinstance(uid, str)
            or not SAFE_LABEL.fullmatch(uid)
            or not isinstance(name, str)
            or not RESOURCE_NAME.fullmatch(name)
        ):
            raise ConnectorError("capability", "INVALID_PROVIDER_SCOPE")
        labels = metadata.get("labels")
        public = {}
        if isinstance(labels, dict):
            public = {
                key: labels[key]
                for key in ("app", "app.kubernetes.io/name", "component", "service")
                if isinstance(labels.get(key), str) and SAFE_LABEL.fullmatch(labels[key])
            }
        observations.append(
            Observation(external_uid=uid, namespace=namespace, kind=kind, name=name, labels=public)
        )
    return observations, next_page


async def probe(
    policy: Policy, target: Target, config: Config, ref: str | None
) -> tuple[ConnectionCheck, str | None]:
    checks = []
    error = None
    state: State = "CONNECTED"
    capability = CAPABILITIES[target.kind]
    cloudflare_available: list[str] = []
    try:
        async with asyncio.timeout(10), reader(policy, target, ref) as client:
            if target.kind == "CLOUDFLARE":
                capability_checks: dict[str, Awaitable[object]] = {}
                if policy.cache_enabled:
                    capability_checks["cache.read"] = cf_capabilities(client, target)
                if policy.security_enabled and target.waf:
                    capability_checks["security.read"] = waf_capabilities(client, target)
                outcomes = await asyncio.gather(*capability_checks.values(), return_exceptions=True)
                for name, outcome in zip(capability_checks, outcomes, strict=True):
                    if isinstance(outcome, ConnectorError):
                        error, state = outcome.code, "DEGRADED"
                    elif isinstance(outcome, BaseException):
                        raise outcome
                    else:
                        cloudflare_available.append(name)
                if not capability_checks:
                    error, state = "WAF_NOT_AUTHORIZED", "DEGRADED"
            elif target.kind == "GITHUB":
                now = datetime.now(UTC)
                await github(client, target, now - timedelta(hours=1), now)
            elif target.kind == "AWS":
                if target.aws is None or ref is None:
                    raise ConnectorError("policy", "AWS_SCOPE_UNAVAILABLE")
                now = datetime.now(UTC)
                if target.aws.instances:
                    await cloud_metrics(
                        policy,
                        target,
                        ref,
                        next(iter(target.aws.instances)),
                        "EC2_STATUS",
                        now - timedelta(hours=1),
                        now,
                    )
                else:
                    await cloud_metrics(
                        policy,
                        target,
                        ref,
                        next(iter(target.aws.load_balancers)),
                        "ALB_ERROR_RATE",
                        now - timedelta(hours=1),
                        now,
                    )
            elif target.kind == "REDIS":
                end = datetime.now(UTC)
                series = await redis_series(client, target, end - timedelta(minutes=5), end)
                if not (
                    any(series.get(HITS, {}).values()) and any(series.get(MISSES, {}).values())
                ):
                    error = "NO_RECENT_SERIES"
                    state = "DEGRADED"
            else:
                for namespace in config.namespace_allowlist:
                    if target.kind == "KUBERNETES":
                        for kind in KUBERNETES_COLLECTIONS:
                            await kubernetes_list(client, namespace, kind, 1)
                    elif not await collect_series(client, target, {"namespace": namespace}):
                        error = "NO_RECENT_SERIES"
                        state = "DEGRADED"
    except TimeoutError:
        state, error = "DISCONNECTED", "PROVIDER_TIMEOUT"
        checks.append({"name": "reachability", "status": "FAILED", "code": error})
    except ConnectorError as exc:
        state = "DEGRADED" if exc.step in {"auth", "capability"} else "DISCONNECTED"
        error = exc.code
        steps = ["policy", "reachability", "tls", "auth", "capability"]
        for step in steps[: steps.index(exc.step)]:
            checks.append({"name": step, "status": "OK"})
        checks.append({"name": exc.step, "status": "FAILED", "code": error})
    else:
        checks = [
            {"name": "reachability", "status": "OK"},
            {"name": "tls", "status": "OK" if target.origin.startswith("https:") else "LOCAL_HTTP"},
            {"name": "auth", "status": "OK" if ref else "NOT_REQUIRED"},
            {"name": "capability", "status": "OK"},
        ]
        if error:
            checks.append({"name": "freshness", "status": "EMPTY", "code": error})

    available = [capability] if state == "CONNECTED" or error == "NO_RECENT_SERIES" else []
    if target.kind == "CLOUDFLARE":
        available = cloudflare_available
    return ConnectionCheck(
        state=state, capabilities=available, checks=checks, checked_at=datetime.now(UTC)
    ), error


async def discover(
    policy: Policy, target: Target, config: Config, ref: str | None
) -> list[Observation]:
    if target.kind != "KUBERNETES":
        raise ConnectorError("capability", "UNSUPPORTED_CAPABILITY")
    observations: list[Observation] = []
    async with asyncio.timeout(25), reader(policy, target, ref) as client:
        for namespace in config.namespace_allowlist:
            for kind in KUBERNETES_COLLECTIONS:
                cursor = ""
                seen = set()
                for _ in range(10):
                    rows, cursor = await kubernetes_list(client, namespace, kind, 100, cursor)
                    observations.extend(rows)
                    if len(observations) > 2000 or cursor in seen:
                        raise ConnectorError("capability", "DISCOVERY_LIMIT")
                    if not cursor:
                        break
                    seen.add(cursor)
                else:
                    raise ConnectorError("capability", "DISCOVERY_LIMIT")
    return observations
