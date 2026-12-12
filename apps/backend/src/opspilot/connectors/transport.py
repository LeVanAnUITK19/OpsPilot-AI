import asyncio
import json
import re
import socket
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from pydantic import Field, IPvAnyNetwork, TypeAdapter, ValidationError, model_validator

from opspilot.core.config import Settings
from opspilot.modules.identity.schemas import Input
from opspilot.modules.integrations.schemas import Config, Kind, Label, LabelValue, Namespace

MAX_BYTES = 2 * 1024 * 1024
PRIVATE = tuple(
    ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)
REFERENCE = re.compile(r"local-vault://([A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)")
DNS = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
CLOUDFLARE_ORIGIN = "https://api.cloudflare.com"
GITHUB_ORIGIN = "https://api.github.com"


class ConnectorError(Exception):
    def __init__(self, step: str, code: str) -> None:
        super().__init__(code)
        self.step = step
        self.code = code


class GitHubScope(Input):
    repository: str = Field(pattern=r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}$")
    repository_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    deployment_environment: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    resource_ids: list[UUID] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def repository_path(self) -> "GitHubScope":
        if self.repository.split("/")[1] in {".", ".."}:
            raise ValueError("A GitHub repository name is required")
        return self


class AwsScope(Input):
    role_arn: str = Field(pattern=r"^arn:aws:iam::[0-9]{12}:role/[A-Za-z0-9_+=,.@/-]{1,128}$")
    region: str = Field(pattern=r"^[a-z]{2}(?:-[a-z]+){1,3}-[1-9][0-9]?$")
    external_id_file: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    instances: dict[UUID, str] = Field(default_factory=dict, max_length=40)
    load_balancers: dict[UUID, str] = Field(default_factory=dict, max_length=40)

    @model_validator(mode="after")
    def resources(self) -> "AwsScope":
        if (
            not (self.instances or self.load_balancers)
            or any(
                not re.fullmatch(r"i-[a-f0-9]{8}(?:[a-f0-9]{9})?", value)
                for value in self.instances.values()
            )
            or any(
                not re.fullmatch(r"app/[A-Za-z0-9-]{1,32}/[a-f0-9]{16}", value)
                for value in self.load_balancers.values()
            )
        ):
            raise ValueError("AWS resources require a fixed EC2 instance ID or ALB dimension")
        return self


class Target(Input):
    environment_id: UUID
    kind: Kind
    origin: str
    networks: list[IPvAnyNetwork] = Field(min_length=1, max_length=16)
    namespaces: list[Namespace] = Field(min_length=1, max_length=4)
    secret_refs: list[str | None] = Field(min_length=1, max_length=16)
    ca_file: Path | None = None
    tenant: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    local_http: bool = False
    metric_labels: dict[Label, LabelValue] = Field(default_factory=dict, max_length=6)
    zone_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    waf: bool = False
    github: GitHubScope | None = None
    aws: AwsScope | None = None

    @model_validator(mode="after")
    def cache_scope(self) -> "Target":
        if self.kind == "REDIS" and (
            self.metric_labels.get("namespace") not in self.namespaces
            or not self.metric_labels.get("service")
            or any(key.startswith("__") for key in self.metric_labels)
        ):
            raise ValueError("Redis telemetry requires a fixed namespace and service label scope")
        if self.kind == "CLOUDFLARE" and (
            self.zone_id is None or not self.origin.startswith("https://")
        ):
            raise ValueError("Cloudflare analytics requires TLS and a fixed zone")
        if self.kind in {"GITHUB", "AWS"} and (
            not self.origin.startswith("https://")
            or (self.kind == "GITHUB" and self.github is None)
            or (self.kind == "AWS" and self.aws is None)
        ):
            raise ValueError("Cloud integrations require TLS and a fixed provider scope")
        return self


def parsed_origin(value: str) -> tuple[str, str, int]:
    try:
        parsed = urlsplit(value)
        host = parsed.hostname or ""
        port = parsed.port
        if not DNS.fullmatch(host):
            ip_address(host)
        if (
            parsed.scheme not in {"https", "http"}
            or parsed.username is not None
            or value != f"{parsed.scheme}://{parsed.netloc}"
            or not host
            or port == 0
        ):
            raise ValueError
    except ValueError:
        raise ConnectorError("policy", "INVALID_ENDPOINT") from None
    return parsed.scheme, host, port or (443 if parsed.scheme == "https" else 80)


class Policy:
    def __init__(
        self,
        path: Path | None,
        secrets_dir: Path | None,
        cache_enabled: bool = False,
        *,
        security_enabled: bool = False,
        runbooks_enabled: bool = False,
        github_enabled: bool = False,
        aws_enabled: bool = False,
    ) -> None:
        self.path = path
        self.secrets_dir = secrets_dir
        self.cache_enabled = cache_enabled
        self.security_enabled = security_enabled
        self.runbooks_enabled = runbooks_enabled
        self.github_enabled = github_enabled
        self.aws_enabled = aws_enabled

    @classmethod
    def configured(cls, settings: Settings) -> "Policy":
        return cls(
            settings.connector_policy_file,
            settings.connector_secrets_dir,
            settings.cache_analytics_enabled,
            security_enabled=settings.security_center_enabled,
            runbooks_enabled=settings.runbooks_enabled,
            github_enabled=settings.github_read_enabled,
            aws_enabled=settings.aws_read_enabled,
        )

    def select(
        self, env: UUID, kind: str, endpoint: str | None, config: Config, ref: str | None
    ) -> Target:
        if (kind == "REDIS" and not self.cache_enabled) or (
            kind == "CLOUDFLARE" and not (self.cache_enabled or self.security_enabled)
        ):
            raise ConnectorError("policy", "CACHE_ANALYTICS_DISABLED")
        if (kind == "AWS" and not self.aws_enabled) or (
            kind == "GITHUB" and not self.github_enabled
        ):
            raise ConnectorError("policy", "CLOUD_CONNECTOR_DISABLED")
        try:
            targets = (
                TypeAdapter(list[Target]).validate_json(self.path.read_bytes())
                if self.path is not None
                else []
            )
        except (OSError, ValidationError):
            raise ConnectorError("policy", "TARGET_POLICY_UNAVAILABLE") from None

        matches = [
            target
            for target in targets
            if target.environment_id == env
            and target.kind == kind
            and (
                target.origin == endpoint
                or (
                    endpoint is None
                    and kind == "KUBERNETES"
                    and target.origin == "https://kubernetes.default.svc"
                )
            )
        ]
        if len(matches) != 1:
            raise ConnectorError("policy", "TARGET_NOT_AUTHORIZED")
        target = matches[0]
        scheme, _, _ = parsed_origin(target.origin)
        if not set(config.namespace_allowlist) <= set(target.namespaces):
            raise ConnectorError("policy", "NAMESPACE_NOT_AUTHORIZED")
        if (
            ref not in target.secret_refs
            or (scheme == "http" and (not target.local_http or ref is not None))
            or (kind in {"KUBERNETES", "CLOUDFLARE", "GITHUB", "AWS"} and ref is None)
        ):
            raise ConnectorError("policy", "CREDENTIAL_NOT_AUTHORIZED")
        if kind == "REDIS" and target.metric_labels["namespace"] not in config.namespace_allowlist:
            raise ConnectorError("policy", "NAMESPACE_NOT_AUTHORIZED")
        return target

    def headers(self, target: Target, ref: str | None) -> dict[str, str]:
        headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
        if target.tenant is not None and target.kind == "LOKI":
            headers["X-Scope-OrgID"] = target.tenant
        if ref is None:
            return headers
        if target.kind == "AWS":
            self.secret(ref)
            return headers
        if target.kind == "GITHUB":
            headers.update(
                {
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2026-03-10",
                    "User-Agent": "OpsPilot-AI",
                }
            )
        headers["Authorization"] = f"Bearer {self.secret(ref)}"
        return headers

    def secret(self, ref: str) -> str:
        match = REFERENCE.fullmatch(ref)
        if not match or self.secrets_dir is None:
            raise ConnectorError("auth", "CREDENTIAL_UNAVAILABLE")
        try:
            root = self.secrets_dir.resolve(strict=True)
            path = (root / match[1]).resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file() or path.stat().st_size > 8192:
                raise OSError
            token = path.read_text(encoding="ascii").strip()
            if not re.fullmatch(r"[\x21-\x7e]{1,8192}", token):
                raise OSError
        except (OSError, UnicodeError):
            raise ConnectorError("auth", "CREDENTIAL_UNAVAILABLE") from None
        return token


class Pin(AbstractResolver):
    def __init__(self, host: str, ip: str) -> None:
        self.host = host
        self.ip = ip

    async def resolve(
        self, host: str, port: int = 0, family: int = socket.AF_UNSPEC
    ) -> list[ResolveResult]:
        if host != self.host:
            raise OSError("Unapproved destination")
        address = ip_address(self.ip)
        return [
            {
                "hostname": host,
                "host": self.ip,
                "port": port,
                "family": socket.AF_INET if address.version == 4 else socket.AF_INET6,
                "proto": socket.IPPROTO_TCP,
                "flags": socket.AI_NUMERICHOST,
            }
        ]

    async def close(self) -> None:
        pass


async def pin_target(target: Target) -> Pin:
    _, host, port = parsed_origin(target.origin)
    try:
        answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise ConnectorError("reachability", "DNS_UNAVAILABLE") from None

    addresses = {ip_address(answer[4][0]) for answer in answers}
    public_provider = (
        (target.kind == "CLOUDFLARE" and target.origin == CLOUDFLARE_ORIGIN)
        or (target.kind == "GITHUB" and target.origin == GITHUB_ORIGIN)
        or (
            target.kind == "AWS"
            and target.aws is not None
            and target.origin
            in {
                f"https://{service}.{target.aws.region}.amazonaws.com"
                for service in ("sts", "ec2", "monitoring")
            }
        )
    )
    if not addresses or any(
        (
            (not address.is_global or address.is_multicast)
            and not (target.kind == "AWS" and any(address in network for network in PRIVATE))
            if public_provider
            else not any(address in network for network in PRIVATE)
        )
        or not any(address in network for network in target.networks)
        for address in addresses
    ):
        raise ConnectorError("policy", "ADDRESS_NOT_AUTHORIZED")
    return Pin(host, str(min(addresses, key=lambda address: (address.version, int(address)))))


class Reader:
    def __init__(self, origin: str, session: aiohttp.ClientSession) -> None:
        self.origin = origin
        self.session = session

    async def read(self, path: str, params: Mapping[str, str]) -> dict[str, Any]:
        body, _ = await self._read_bytes(path, params, MAX_BYTES, truncate=False)
        return self._json(body)

    async def github_deployments(self, repository: str, environment: str) -> list[object]:
        body, _ = await self._read_bytes(
            f"/repos/{repository}/deployments",
            {"environment": environment, "per_page": "30"},
            MAX_BYTES,
            truncate=False,
        )
        try:
            result: object = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE") from None
        if not isinstance(result, list) or len(result) > 30:
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        return result

    async def signed_aws_query(self, body: str, headers: Mapping[str, str]) -> bytes:
        raw, _ = await self._read_bytes("/", {}, MAX_BYTES, truncate=False, signed=(body, headers))
        return bytes(raw)

    async def cloudflare_query(self, query: str, variables: dict[str, object]) -> dict[str, Any]:
        body, _ = await self._read_bytes(
            "/client/v4/graphql",
            {},
            MAX_BYTES,
            truncate=False,
            graphql={"query": query, "variables": variables},
        )
        return self._json(body)

    @staticmethod
    def _json(body: bytearray) -> dict[str, Any]:
        try:
            result: object = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE") from None
        if not isinstance(result, dict):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        return result

    async def read_text(self, path: str, params: Mapping[str, str], limit: int) -> tuple[str, bool]:
        body, truncated = await self._read_bytes(path, params, limit, truncate=True)
        return body.decode("utf-8", errors="replace"), truncated

    async def _read_bytes(
        self,
        path: str,
        params: Mapping[str, str],
        limit: int,
        *,
        truncate: bool,
        graphql: dict[str, object] | None = None,
        signed: tuple[str, Mapping[str, str]] | None = None,
    ) -> tuple[bytearray, bool]:
        try:
            if graphql is not None:
                request = self.session.post(self.origin + path, json=graphql, allow_redirects=False)
            elif signed is not None:
                form, headers = signed
                request = self.session.post(
                    self.origin + path, data=form, headers=headers, allow_redirects=False
                )
            else:
                request = self.session.get(self.origin + path, params=params, allow_redirects=False)
            async with request as response:
                if response.status in (401, 403):
                    raise ConnectorError("auth", "PROVIDER_DENIED")
                if 300 <= response.status < 400:
                    raise ConnectorError("policy", "REDIRECT_REJECTED")
                if response.status == 429:
                    raise ConnectorError("capability", "PROVIDER_RATE_LIMITED")
                if response.status != 200:
                    raise ConnectorError("capability", "PROVIDER_UNAVAILABLE")
                body = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    if len(body) + len(chunk) > limit:
                        if truncate:
                            body.extend(chunk[: limit - len(body)])
                            return body, True
                        raise ConnectorError("capability", "RESPONSE_LIMIT")
                    body.extend(chunk)
                return body, False
        except (aiohttp.ClientSSLError, ssl.SSLError):
            raise ConnectorError("tls", "TLS_VERIFICATION_FAILED") from None
        except (aiohttp.ClientError, TimeoutError):
            raise ConnectorError("reachability", "PROVIDER_UNREACHABLE") from None
        except (ValueError, UnicodeError, RecursionError):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE") from None


@asynccontextmanager
async def reader(policy: Policy, target: Target, ref: str | None) -> AsyncIterator[Reader]:
    pin = await pin_target(target)
    try:
        tls = ssl.create_default_context(cafile=str(target.ca_file) if target.ca_file else None)
    except (OSError, ssl.SSLError):
        raise ConnectorError("tls", "TRUST_BUNDLE_UNAVAILABLE") from None
    headers = policy.headers(target, ref)
    connector = aiohttp.TCPConnector(resolver=pin, ssl=tls, use_dns_cache=False, limit=2)
    async with aiohttp.ClientSession(
        connector=connector,
        headers=headers,
        trust_env=False,
        auto_decompress=False,
        timeout=aiohttp.ClientTimeout(total=4, connect=3),
    ) as session:
        yield Reader(target.origin, session)
