"""Sandbox-only k6 runtime. The controller communicates over a private Unix socket."""

import asyncio
import json
import math
import os
import secrets
import socket
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from uuid import UUID

import aiohttp
from aiohttp import web
from pydantic import ValidationError

from opspilot.connectors.transport import ConnectorError
from opspilot.modules.identity.schemas import Input
from opspilot.modules.performance.policy import (
    HEARTBEAT_TIMEOUT,
    MAX_MESSAGE,
    OWNERSHIP_PATH,
    AllowedTarget,
    allow,
    rate,
    target_session,
    verify_dns,
)
from opspilot.modules.performance.schemas import Identifier, RunCreate
from opspilot.modules.remediation.service import hash_object

SUMMARY_PATH = Path("/tmp/opspilot-k6.json")


class Command(Input):
    action: Literal["VERIFY", "RUN"]
    environment_id: UUID
    reference: Identifier
    target_hash: str
    config: RunCreate | None = None


async def write(writer: asyncio.StreamWriter, data: dict[str, object]) -> None:
    writer.write(json.dumps(data, allow_nan=False).encode() + b"\n")
    async with asyncio.timeout(2):
        await writer.drain()


async def ownership(client: aiohttp.ClientSession, target: AllowedTarget, root: Path) -> None:
    try:
        path = (root / target.ownership_file).resolve(strict=True)
        if not path.is_relative_to(root.resolve(strict=True)) or path.stat().st_size > 160:
            raise OSError
        expected = path.read_bytes().strip()
        if not 32 <= len(expected) <= 128:
            raise OSError
        async with client.get(target.origin + OWNERSHIP_PATH, allow_redirects=False) as response:
            if response.status != 200:
                raise ConnectorError("policy", "SANDBOX_OWNERSHIP_UNVERIFIED")
            result = await response.content.readexactly(len(expected))
            if not secrets.compare_digest(result, expected) or await response.content.read(1):
                raise ConnectorError("policy", "SANDBOX_OWNERSHIP_UNVERIFIED")
    except (OSError, aiohttp.ClientError, asyncio.IncompleteReadError, TimeoutError):
        raise ConnectorError("policy", "SANDBOX_OWNERSHIP_UNVERIFIED") from None


@dataclass
class Gate:
    client: aiohttp.ClientSession
    target: AllowedTarget
    token: str
    rate_cap: int
    budget: int
    end_at: float
    last_authorized: float = field(default_factory=time.monotonic)
    timestamps: deque[float] = field(default_factory=deque)
    accepted: int = 0
    completed: int = 0
    failed: int = 0
    limited: int = 0
    reason: str | None = None

    async def workload(self, request: web.Request) -> web.Response:
        if request.method != "GET" or not secrets.compare_digest(
            request.headers.get("X-OpsPilot-Run", ""), self.token
        ):
            return web.Response(status=403)
        now = time.monotonic()
        if self.reason or now >= self.end_at or now - self.last_authorized >= HEARTBEAT_TIMEOUT:
            return web.Response(status=503)
        while self.timestamps and now - self.timestamps[0] >= 1:
            self.timestamps.popleft()
        if self.accepted >= self.budget or len(self.timestamps) >= self.rate_cap:
            self.limited += 1
            return web.Response(status=429)
        self.timestamps.append(now)
        self.accepted += 1
        try:
            async with self.client.get(
                self.target.origin + self.target.path, allow_redirects=False
            ) as response:
                ok = 200 <= response.status < 300
                if ok:
                    size = 0
                    async for part in response.content.iter_chunked(8192):
                        size += len(part)
                        if size > 65_536:
                            ok = False
                            break
        except (aiohttp.ClientError, TimeoutError):
            ok = False
        self.completed += 1
        if not ok:
            self.failed += 1
            self.reason = "HEALTH_GUARDRAIL"
        return web.Response(status=200 if ok else 503)

    def counters(self) -> dict[str, object]:
        return {
            "started_requests": self.accepted,
            "completed_requests": self.completed,
            "failed_requests": self.failed,
            "limited_requests": self.limited,
        }


async def pulse(reader: asyncio.StreamReader, gate: Gate) -> str:
    while not gate.reason:
        try:
            async with asyncio.timeout(HEARTBEAT_TIMEOUT):
                line = await reader.readline()
        except TimeoutError:
            return "CONTROLLER_LOST"
        if line != b"continue\n":
            return "CANCEL_REQUESTED" if line == b"stop\n" else "CONTROLLER_LOST"
        gate.last_authorized = time.monotonic()
    return gate.reason


def summary(raw: bytes) -> dict[str, object]:
    if not raw or len(raw) > MAX_MESSAGE:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        key: value
        for key in ("p50_ms", "p95_ms", "p99_ms", "dropped_iterations", "peak_vus")
        if (value := data.get(key)) is not None
        and type(value) in (int, float)
        and math.isfinite(value)
        and 0 <= value <= 1_000_000
    }


@asynccontextmanager
async def local_http(gate: Gate) -> AsyncIterator[int]:
    app = web.Application(client_max_size=1024)
    app.router.add_get("/measure", gate.workload, allow_head=False)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        yield runner.addresses[0][1]
    finally:
        await runner.cleanup()


async def k6(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    client: aiohttp.ClientSession,
    target: AllowedTarget,
    cfg: RunCreate,
) -> dict[str, object]:
    rps = rate(cfg, target)
    # The gate has its own hard ceilings, even if k6 or its controller stops responding.
    gate = Gate(
        client,
        target,
        secrets.token_hex(24),
        target.max_rps,
        min(target.max_requests, rps * cfg.duration_seconds),
        time.monotonic() + cfg.duration_seconds + 2,
    )
    async with local_http(gate) as port:
        started = time.monotonic()
        SUMMARY_PATH.unlink(missing_ok=True)
        process = await asyncio.create_subprocess_exec(
            "/usr/local/bin/k6",
            "run",
            "--address",
            "",
            "--quiet",
            "--no-color",
            "--no-usage-report",
            "/runner/workload.js",
            env={
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "K6_NO_USAGE_REPORT": "true",
                "HOME": "/tmp",
                "OPS_RATE": str(rps),
                "OPS_DURATION": str(cfg.duration_seconds),
                "OPS_VUS": str(cfg.virtual_users),
                "OPS_PROFILE": cfg.template,
                "OPS_LOCAL_GATE": f"http://127.0.0.1:{port}/measure",
                "OPS_GATE_TOKEN": gate.token,
            },
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

        async def progress() -> None:
            while True:
                await write(writer, {"event": "PROGRESS", **gate.counters()})
                await asyncio.sleep(1)

        process_task = asyncio.create_task(process.wait())
        pulses = asyncio.create_task(pulse(reader, gate))
        progress_task = asyncio.create_task(progress())
        details: dict[str, object] = {}
        try:
            done, _ = await asyncio.wait(
                (process_task, pulses, progress_task),
                timeout=cfg.duration_seconds + 5,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if process_task in done:
                if SUMMARY_PATH.is_file() and SUMMARY_PATH.stat().st_size <= MAX_MESSAGE:
                    details = summary(SUMMARY_PATH.read_bytes())
                reason = gate.reason or (
                    "COMPLETED" if process.returncode == 0 and details else "K6_FAILED"
                )
            elif pulses in done:
                reason = pulses.result()
            elif progress_task in done:
                reason = "CONTROLLER_LOST"
            else:
                reason = "RUN_TIMEOUT"
        finally:
            gate.reason = gate.reason or "STOPPED"
            for task in (pulses, progress_task):
                task.cancel()
            await asyncio.gather(pulses, progress_task, return_exceptions=True)
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process_task
            SUMMARY_PATH.unlink(missing_ok=True)
        elapsed = round(time.monotonic() - started, 3)
        return {
            "event": "RESULT",
            "reason": reason,
            "runner_exit_code": process.returncode,
            "duration_seconds": elapsed,
            "throughput_rps": gate.completed / elapsed if elapsed else None,
            "error_rate": gate.failed / gate.completed if gate.completed else None,
            "requested_rps": rps,
            **gate.counters(),
            **details,
        }


async def serve() -> None:
    root = Path(os.environ["PERFORMANCE_PROOF_DIR"])
    path = Path(os.environ["PERFORMANCE_POLICY_FILE"])
    endpoint = Path(os.environ["PERFORMANCE_SOCKET"])
    active = asyncio.Lock()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(3):
                command = Command.model_validate_json(await reader.readline())
            target = allow(path, command.environment_id, command.reference)
            if command.target_hash != hash_object(target.model_dump(mode="json")):
                raise ConnectorError("policy", "TARGET_POLICY_CHANGED")
            if active.locked():
                raise ConnectorError("policy", "RUNNER_BUSY")
            async with active, target_session(target) as client:
                await ownership(client, target, root)
                if command.action == "VERIFY" and command.config is None:
                    await write(writer, {"event": "VERIFIED"})
                elif command.action == "RUN" and command.config is not None:
                    await verify_dns(target)
                    result = await k6(reader, writer, client, target, command.config)
                    await write(writer, result)
                    # Keep the socket open until the controller consumes the terminal frame.
                    async with asyncio.timeout(3):
                        while await reader.readline() == b"continue\n":
                            pass
                else:
                    raise ConnectorError("policy", "INVALID_RUN_COMMAND")
        except ConnectorError as error:
            await write(writer, {"event": "ERROR", "reason": error.code})
        except (ValueError, ValidationError, OSError, TimeoutError, aiohttp.ClientError):
            try:
                await write(writer, {"event": "ERROR", "reason": "RUNNER_UNAVAILABLE"})
            except (OSError, TimeoutError):
                pass
        finally:
            writer.close()

    if endpoint.is_socket():
        endpoint.unlink()
    os.umask(0o077)
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        raise OSError("Unix sockets are unavailable")
    listener = socket.socket(family, socket.SOCK_STREAM)
    listener.bind(str(endpoint))
    listener.listen(4)
    listener.setblocking(False)
    server = await asyncio.start_server(handle, sock=listener, limit=MAX_MESSAGE)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
