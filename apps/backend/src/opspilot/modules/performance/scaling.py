import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.modules.incidents.dashboard import Metric
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.integrations.models import Integration
from opspilot.modules.integrations.service import active_reference, target_config
from opspilot.modules.performance.models import Run
from opspilot.modules.performance.policy import AllowedTarget
from opspilot.modules.performance.schemas import Scaling


def count(raw: object) -> int | None:
    return raw if type(raw) is int and 0 <= raw <= 10_000 else None


def metrics(status: dict[str, Any]) -> dict[str, int]:
    result: dict[str, int] = {}
    rows = status.get("currentMetrics")
    if not isinstance(rows, list):
        return result
    for row in rows[:12]:
        resource = row.get("resource") if isinstance(row, dict) else None
        if not isinstance(resource, dict) or resource.get("name") not in ("cpu", "memory"):
            continue
        current = resource.get("current")
        value = count(current.get("averageUtilization")) if isinstance(current, dict) else None
        if value is not None:
            result[f"{resource['name']}_utilization_percent"] = value
    return result


def conditions(status: dict[str, Any]) -> list[dict[str, str]]:
    rows = status.get("conditions")
    if not isinstance(rows, list):
        return []
    return [
        {"type": row["type"], "status": row["status"]}
        for row in rows[:10]
        if isinstance(row, dict)
        and row.get("type") in ("AbleToScale", "ScalingActive", "ScalingLimited")
        and row.get("status") in ("True", "False", "Unknown")
    ]


async def observe(
    db: AsyncSession,
    policy: Policy,
    target: AllowedTarget,
) -> dict[str, object] | None:
    config = target.scaling
    if config is None:
        return None
    integration = await db.scalar(
        select(Integration).where(
            Integration.id == config.integration_id,
            Integration.environment_id == target.environment_id,
            Integration.kind == "KUBERNETES",
            Integration.state.in_(("CONNECTED", "DEGRADED")),
        )
    )
    if integration is None:
        return None
    ns = config.namespace
    ref = await active_reference(db, integration)
    if ns not in target_config(integration).namespace_allowlist:
        return None
    try:
        route = policy.select(
            integration.environment_id,
            integration.kind,
            integration.endpoint,
            target_config(integration),
            ref,
        )
        async with asyncio.timeout(4), reader(policy, route, ref) as client:
            hpa, deployment = await asyncio.gather(
                client.read(
                    f"/apis/autoscaling/v2/namespaces/{ns}/horizontalpodautoscalers/{config.hpa}",
                    {},
                ),
                client.read(f"/apis/apps/v1/namespaces/{ns}/deployments/{config.deployment}", {}),
            )
        for document, uid, name in (
            (hpa, config.hpa_uid, config.hpa),
            (deployment, config.deployment_uid, config.deployment),
        ):
            metadata = document.get("metadata")
            if not isinstance(metadata, dict) or (
                metadata.get("namespace"),
                metadata.get("uid"),
                metadata.get("name"),
            ) != (ns, str(uid), name):
                return None
        parent = hpa.get("spec", {}).get("scaleTargetRef", {})
        if parent != {"apiVersion": "apps/v1", "kind": "Deployment", "name": config.deployment}:
            return None
        hpa_status, deploy_status = hpa.get("status", {}), deployment.get("status", {})
        if not isinstance(hpa_status, dict) or not isinstance(deploy_status, dict):
            return None
        return {
            "at": datetime.now(UTC).isoformat(),
            "namespace": ns,
            "hpa": config.hpa,
            "desired": count(hpa_status.get("desiredReplicas")),
            "current": count(hpa_status.get("currentReplicas")),
            "ready": count(deploy_status.get("readyReplicas")),
            "conditions": conditions(hpa_status),
            **metrics(hpa_status),
        }
    except (ConnectorError, TimeoutError, AttributeError):
        return None


def evaluation(timeline: list[dict[str, object]]) -> dict[str, float | int | None]:
    peak: int | None = None
    scale_out: float | None = None
    triggered: datetime | None = None
    baseline: int | None = None
    settled_from: datetime | None = None
    previous_desired: int | None = None
    last: datetime | None = None
    for row in timeline:
        at = row.get("at")
        if not isinstance(at, str):
            continue
        time = datetime.fromisoformat(at)
        desired, ready = count(row.get("desired")), count(row.get("ready"))
        if ready is None or desired is None:
            settled_from = None
            continue
        peak = max(peak or 0, ready)
        if triggered is None and desired > ready:
            triggered, baseline = time, ready
        elif (
            triggered is not None
            and baseline is not None
            and scale_out is None
            and ready > baseline
        ):
            scale_out = (time - triggered).total_seconds()
        if desired != ready:
            settled_from = None
        elif (
            settled_from is None
            or desired != previous_desired
            or (last is not None and (time - last).total_seconds() > 10)
        ):
            settled_from = time
        previous_desired, last = desired, time
    stable = (last - settled_from).total_seconds() if last and settled_from else None
    return {
        "peak_ready_replicas": peak,
        "observed_scale_out_seconds": scale_out,
        "observed_stable_seconds": stable if stable and stable > 0 else None,
    }


async def for_window(db: AsyncSession, env: UUID, window: Window) -> Scaling:
    runs = (
        await db.scalars(
            select(Run)
            .where(
                Run.environment_id == env,
                Run.started_at <= window.end,
                Run.finished_at >= window.start,
            )
            .order_by(Run.started_at.desc())
            .limit(12)
        )
    ).all()
    timeline = []
    metrics: list[Metric] = []
    for run in reversed(runs):
        result = run.result or {}
        for row in timeline_entries(result):
            stamp = row.get("at")
            if (
                isinstance(stamp, str)
                and window.start <= datetime.fromisoformat(stamp) <= window.end
            ):
                timeline.append({**row, "run_id": str(run.id)})
        for name, unit in (
            ("error_rate", "ratio"),
            ("p95_ms", "ms"),
            ("throughput_rps", "requests/s"),
        ):
            value = result.get(name)
            valid = (
                value if isinstance(value, int | float) and not isinstance(value, bool) else None
            )
            metrics.append(
                Metric(
                    name=name,
                    value=valid,
                    unit=unit,
                    status="OK" if valid is not None else "EMPTY",
                    source=str(run.id),
                    observed_at=run.finished_at,
                )
            )
    limits = [
        "Samples are collected during approved runs. Timing is limited by the observation interval."
    ]
    if not timeline:
        limits.append("No aligned HPA observations are available for this window.")
    return Scaling(
        environment_id=env,
        window=window,
        metrics=metrics,
        timeline=sorted(timeline, key=lambda row: str(row["at"])),
        limitations=limits,
    )


def timeline_entries(result: dict[str, object]) -> list[dict[str, object]]:
    rows = result.get("scaling_timeline")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
