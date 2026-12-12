from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from opspilot.modules.identity.schemas import Input, Name, Record
from opspilot.modules.incidents.dashboard import Metric
from opspilot.modules.incidents.schemas import Window

Profile = Literal[
    "SMOKE", "LOAD", "CACHE_BENCHMARK", "BOUNDED_STRESS", "BOUNDED_SPIKE", "SHORT_SOAK"
]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
FixedPath = Annotated[
    str, StringConstraints(pattern=r"^/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*$", max_length=160)
]


class TargetCreate(Input):
    environment_id: UUID
    name: Name
    allowlist_ref: Identifier
    path_template: FixedPath
    canonical_origin: Annotated[str, StringConstraints(max_length=253)]


class TargetView(Record):
    environment_id: UUID
    name: str
    allowlist_ref: str
    path_template: str
    canonical_origin: str
    active: bool
    verified_until: datetime | None
    version: int


class Thresholds(Input):
    p95_ms: float = Field(ge=1, le=10_000, allow_inf_nan=False)
    error_rate: float = Field(ge=0, le=1, allow_inf_nan=False)


class RunCreate(Input):
    target_id: UUID
    template: Profile
    virtual_users: int = Field(strict=True, ge=1, le=20)
    duration_seconds: int = Field(strict=True, ge=10, le=120)
    thresholds: Thresholds


class RunView(Record):
    environment_id: UUID
    target_id: UUID
    requester_id: UUID
    config: RunCreate
    config_hash: str
    state: Literal[
        "PENDING_APPROVAL",
        "APPROVED",
        "REJECTED",
        "EXPIRED",
        "CANCELLED",
        "QUEUED",
        "RUNNING",
        "SUCCEEDED",
        "FAILED",
        "ABORTED",
    ]
    version: int
    expires_at: datetime
    result: dict[str, object] | None
    slo_result: Literal["PASS", "FAIL", "INCONCLUSIVE"] | None
    cancel_requested: bool


class Comparison(Input):
    run_ids: list[UUID]
    comparable: bool
    differences: list[str]
    metrics: list[Metric]


class Scaling(Input):
    environment_id: UUID
    window: Window
    metrics: list[Metric]
    timeline: list[dict[str, object]]
    limitations: list[str]
