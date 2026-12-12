from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from opspilot.modules.identity.schemas import Input, Name, Record

Kind = Literal["KUBERNETES", "PROMETHEUS", "LOKI", "REDIS", "CLOUDFLARE", "AWS", "GITHUB"]
State = Literal["PENDING", "CONNECTED", "DEGRADED", "DISCONNECTED", "REVOKED"]
Endpoint = Annotated[str, StringConstraints(max_length=500)]
Reference = Annotated[str, StringConstraints(max_length=128)]
Version = Annotated[int, Field(strict=True, ge=1)]
Namespace = Annotated[str, StringConstraints(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")]
Label = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")]
LabelValue = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class Config(Input):
    namespace_allowlist: Annotated[list[Namespace], Field(min_length=1, max_length=4)]


class AlertmanagerConfig(Config):
    alert_names: Annotated[list[Label], Field(max_length=32)] = Field(default_factory=list)


class Create(Input):
    environment_id: UUID
    kind: Literal[
        "KUBERNETES",
        "PROMETHEUS",
        "LOKI",
        "ALERTMANAGER",
        "REDIS",
        "CLOUDFLARE",
        "AWS",
        "GITHUB",
        "ARGOCD",
    ]
    name: Name
    endpoint: Endpoint | None = None
    config: Config | AlertmanagerConfig
    secret_ref: Reference | None = None


class Update(Input):
    version: Version
    endpoint: Endpoint | None = None
    config: Config | AlertmanagerConfig | None = None
    secret_ref: Reference | None = None


class Revoke(Input):
    version: Version
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class IntegrationView(Record):
    environment_id: UUID
    kind: str
    name: str
    endpoint: str | None
    config: Config | AlertmanagerConfig
    capabilities: list[str]
    state: State
    checked_at: datetime | None
    health_error: str | None
    version: int


class ConnectionCheck(Input):
    state: State
    capabilities: list[str]
    checks: list[dict[str, str]]
    checked_at: datetime


class ResourceView(Record):
    environment_id: UUID
    integration_id: UUID
    external_uid: str
    namespace: str
    kind: str
    name: str
    labels: dict[str, str]
    last_seen_at: datetime
    stale: bool


class MappingRequest(Input):
    resource_id: UUID
    source_integration_id: UUID
    selectors: Annotated[dict[Label, LabelValue], Field(min_length=2, max_length=8)]


class MappingView(Record):
    environment_id: UUID
    resource_id: UUID
    source_integration_id: UUID
    selectors: dict[str, str]
    verified_at: datetime | None


class JobAccepted(Input):
    id: UUID
    state: str
    poll_url: str


class JobView(Input):
    id: UUID
    state: str
    result: dict[str, object] | None
    error_code: str | None


class ResourceHealth(Input):
    resource_id: UUID
    status: Literal["UNKNOWN"] = "UNKNOWN"
    metrics: list[dict[str, object]] = Field(default_factory=list)
    observed_at: datetime | None = None
