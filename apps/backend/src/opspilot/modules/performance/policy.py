import asyncio
import re
import socket
import ssl
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID

import aiohttp
from pydantic import Field, IPvAnyAddress, TypeAdapter, ValidationError

from opspilot.connectors.transport import PRIVATE, ConnectorError, Pin, parsed_origin
from opspilot.modules.identity.schemas import Input
from opspilot.modules.performance.schemas import FixedPath, Identifier, RunCreate

SCENARIO_VERSION = 1
OWNERSHIP_PATH = "/.well-known/opspilot-sandbox"
MAX_MESSAGE = 32_768
MAX_RPS = 8
MAX_TOTAL = 960
SOCKET_TIMEOUT = 3
HEARTBEAT_TIMEOUT = 3


class ScalingTarget(Input):
    integration_id: UUID
    namespace: Identifier
    deployment: Identifier
    deployment_uid: UUID
    hpa: Identifier
    hpa_uid: UUID


class AllowedTarget(Input):
    environment_id: UUID
    reference: Identifier
    origin: str
    path: FixedPath
    address: IPvAnyAddress
    ownership_file: Identifier
    ca_file: Path | None = None
    max_rps: int = Field(default=4, ge=1, le=MAX_RPS)
    max_requests: int = Field(default=480, ge=1, le=MAX_TOTAL)
    workload_revision: Identifier
    dataset: Identifier
    runner_class: Identifier
    cache_state: Identifier
    scaling: ScalingTarget | None = None


def allow(path: Path | None, env: UUID, reference: str) -> AllowedTarget:
    try:
        if path is None or path.stat().st_size > 256_000:
            raise OSError
        targets = TypeAdapter(list[AllowedTarget]).validate_json(path.read_bytes())
    except (OSError, ValidationError):
        raise ConnectorError("policy", "PERFORMANCE_POLICY_UNAVAILABLE") from None
    matches = [row for row in targets if row.environment_id == env and row.reference == reference]
    if len(matches) != 1:
        raise ConnectorError("policy", "TARGET_NOT_AUTHORIZED")
    target = matches[0]
    scheme, host, _ = parsed_origin(target.origin)
    if (
        scheme != "https"
        or not any(target.address in net for net in PRIVATE)
        or not re.fullmatch(r"[a-z][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)*", host)
    ):
        raise ConnectorError("policy", "TARGET_NOT_AUTHORIZED")
    return target


def rate(config: RunCreate, target: AllowedTarget) -> int:
    profile_rate = {
        "SMOKE": 1,
        "LOAD": 2,
        "CACHE_BENCHMARK": 2,
        "BOUNDED_STRESS": 4,
        "BOUNDED_SPIKE": 4,
        "SHORT_SOAK": 1,
    }[config.template]
    if config.template == "CACHE_BENCHMARK" and target.cache_state not in {"cold", "warm"}:
        raise ConnectorError("policy", "CACHE_STATE_UNVERIFIED")
    if (
        profile_rate > target.max_rps
        or profile_rate * config.duration_seconds > target.max_requests
    ):
        raise ConnectorError("policy", "BUDGET_EXCEEDED")
    return profile_rate


async def verify_dns(target: AllowedTarget) -> Pin:
    _, host, port = parsed_origin(target.origin)
    try:
        async with asyncio.timeout(2):
            records = await asyncio.get_running_loop().getaddrinfo(
                host, port, type=socket.SOCK_STREAM
            )
        if {ip_address(record[4][0]) for record in records} != {target.address}:
            raise ConnectorError("policy", "TARGET_ADDRESS_CHANGED")
        return Pin(host, str(target.address))
    except (OSError, TimeoutError):
        raise ConnectorError("reachability", "TARGET_DNS_UNAVAILABLE") from None


@asynccontextmanager
async def target_session(target: AllowedTarget) -> AsyncIterator[aiohttp.ClientSession]:
    resolver = await verify_dns(target)
    try:
        tls = ssl.create_default_context(cafile=str(target.ca_file) if target.ca_file else None)
    except (OSError, ssl.SSLError):
        raise ConnectorError("tls", "TRUST_BUNDLE_UNAVAILABLE") from None
    connector = aiohttp.TCPConnector(resolver=resolver, ssl=tls, use_dns_cache=False, limit=20)
    async with aiohttp.ClientSession(
        connector=connector,
        trust_env=False,
        auto_decompress=False,
        timeout=aiohttp.ClientTimeout(total=2, connect=1),
        cookie_jar=aiohttp.DummyCookieJar(),
        headers={"Accept-Encoding": "identity"},
    ) as session:
        yield session
