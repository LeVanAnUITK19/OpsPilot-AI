import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.transport import ConnectorError
from opspilot.core.config import Settings
from opspilot.core.errors import ApiError, not_found
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.incidents.dashboard import Metric
from opspilot.modules.integrations.service import allowed_envs
from opspilot.modules.performance.models import Run, Target
from opspilot.modules.performance.policy import MAX_MESSAGE, SCENARIO_VERSION, AllowedTarget, allow
from opspilot.modules.performance.schemas import Comparison, RunCreate, RunView
from opspilot.modules.remediation.models import PolicyVersion
from opspilot.modules.remediation.service import hash_object


def feature(settings: Settings) -> None:
    if not settings.performance_enabled:
        raise ApiError(
            403, "PERFORMANCE_DISABLED", "Performance Lab is disabled for this deployment."
        )


async def sandbox(db: AsyncSession, env: UUID) -> None:
    active = await db.scalar(
        select(Environment.id)
        .join(Project, Project.id == Environment.project_id)
        .where(
            Environment.id == env,
            Environment.stage == "SANDBOX",
            Environment.archived.is_(False),
            Project.archived.is_(False),
        )
    )
    if active is None:
        raise ApiError(403, "POLICY_DENIED", "An active sandbox environment is required.")


async def active_policy(db: AsyncSession, env: UUID) -> int:
    await sandbox(db, env)
    version = await db.scalar(
        select(PolicyVersion.version).where(
            PolicyVersion.environment_id == env,
            PolicyVersion.active,
        )
    )
    if version is None:
        raise ApiError(403, "POLICY_DENIED", "This sandbox requires an active environment policy.")
    return version


def approved_target(path: Path | None, target: Target, *, verified: bool = True) -> AllowedTarget:
    try:
        candidate = allow(path, target.environment_id, target.allowlist_ref)
    except ConnectorError as error:
        raise ApiError(
            403, error.code, "This target is not authorized by deployment policy."
        ) from None
    if (target.canonical_origin, target.path_template) != (candidate.origin, candidate.path):
        raise ApiError(403, "TARGET_NOT_AUTHORIZED", "The target does not match deployment policy.")
    if verified and (
        not target.active
        or target.verified_until is None
        or target.verified_until <= datetime.now(UTC)
    ):
        raise ApiError(409, "TARGET_UNVERIFIED", "Verify the sandbox before requesting a run.")
    return candidate


def binding(
    config: RunCreate,
    target: Target,
    approved: AllowedTarget,
    version: int,
) -> dict[str, object]:
    return {
        "request": config.model_dump(mode="json"),
        "environment_id": str(target.environment_id),
        "target_version": target.version,
        "target_hash": hash_object(approved.model_dump(mode="json")),
        "policy_version": version,
        "scenario_version": SCENARIO_VERSION,
        "workload_revision": approved.workload_revision,
        "dataset": approved.dataset,
        "runner_class": approved.runner_class,
        "cache_state": approved.cache_state,
    }


def view(row: Run) -> RunView:
    return RunView.model_validate(
        {
            "id": row.id,
            "created_at": row.created_at,
            "environment_id": row.environment_id,
            "target_id": row.target_id,
            "requester_id": row.requester_id,
            "config": row.config["request"],
            "config_hash": row.config_hash,
            "state": row.state,
            "version": row.version,
            "expires_at": row.expires_at,
            "result": row.result,
            "slo_result": row.slo_result,
            "cancel_requested": row.cancel_requested,
        }
    )


async def visible_run(db: AsyncSession, actor: UUID, id: UUID) -> Run:
    row = await db.scalar(
        select(Run).where(Run.id == id, Run.environment_id.in_(allowed_envs(actor)))
    )
    if row is None:
        raise not_found()
    return row


@asynccontextmanager
async def connection(
    path: Path | None,
) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
    if path is None:
        raise OSError("Runner unavailable")
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        raise OSError("Unix sockets are unavailable")
    transport = socket.socket(family, socket.SOCK_STREAM)
    transport.setblocking(False)
    try:
        async with asyncio.timeout(2):
            await asyncio.get_running_loop().sock_connect(transport, str(path))
            reader, writer = await asyncio.open_connection(sock=transport, limit=MAX_MESSAGE)
    except (OSError, TimeoutError):
        transport.close()
        raise
    try:
        yield reader, writer
    finally:
        writer.close()


async def send(writer: asyncio.StreamWriter, payload: bytes) -> None:
    writer.write(payload + b"\n")
    async with asyncio.timeout(2):
        await writer.drain()


async def receive(reader: asyncio.StreamReader) -> dict[str, Any]:
    line = await reader.readline()
    obj = json.loads(line)
    if not isinstance(obj, dict):
        raise ValueError("Invalid runner message")
    return obj


def command(allowed: AllowedTarget, config: RunCreate | None = None) -> bytes:
    return json.dumps(
        {
            "action": "RUN" if config else "VERIFY",
            "environment_id": str(allowed.environment_id),
            "reference": allowed.reference,
            "target_hash": hash_object(allowed.model_dump(mode="json")),
            "config": config.model_dump(mode="json") if config else None,
        }
    ).encode()


def compare(left: Run, right: Run) -> Comparison:
    differences = []
    if left.id == right.id:
        differences.append("Choose two different runs.")
    if left.environment_id != right.environment_id or left.target_id != right.target_id:
        differences.append("The environment or target differs.")
    for key in (
        "request",
        "target_version",
        "scenario_version",
        "policy_version",
        "workload_revision",
        "dataset",
        "runner_class",
        "cache_state",
    ):
        if left.config.get(key) != right.config.get(key):
            differences.append(f"The {key.replace('_', ' ')} differs.")
    if left.state != "SUCCEEDED" or right.state != "SUCCEEDED":
        differences.append("Both runs must complete before comparing outcomes.")
    if any(not row.result or not row.result.get("completed_requests") for row in (left, right)):
        differences.append("Both runs require measured workload results.")
    metrics = []
    for row in (left, right):
        for name, unit in (
            ("throughput_rps", "requests/s"),
            ("p50_ms", "ms"),
            ("p95_ms", "ms"),
            ("p99_ms", "ms"),
            ("error_rate", "ratio"),
            ("dropped_iterations", "iterations"),
        ):
            value = (row.result or {}).get(name)
            numeric = (
                value if isinstance(value, int | float) and not isinstance(value, bool) else None
            )
            metrics.append(
                Metric(
                    name=name,
                    value=numeric,
                    unit=unit,
                    status="OK" if numeric is not None else "EMPTY",
                    source=str(row.id),
                    observed_at=row.finished_at,
                )
            )
    return Comparison(
        run_ids=[left.id, right.id],
        comparable=not differences,
        differences=differences,
        metrics=metrics,
    )
