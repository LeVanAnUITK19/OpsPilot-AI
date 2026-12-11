from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator

from opspilot.core.errors import ApiError
from opspilot.modules.identity.schemas import Input, Record
from opspilot.modules.integrations.schemas import Version

Severity = Literal["SEV1", "SEV2", "SEV3", "SEV4"]
Status = Literal[
    "OPEN",
    "INVESTIGATING",
    "TRIAGED",
    "WAITING_APPROVAL",
    "REMEDIATING",
    "VERIFYING",
    "RESOLVED",
    "CLOSED",
]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Window(Input):
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.start >= self.end:
            raise ApiError(422, "INVALID_WINDOW", "The start must precede the end.")
        return self


class CreateIncident(Input):
    environment_id: UUID
    resource_id: UUID | None = None
    title: Title
    severity: Severity
    window: Window


class UpdateIncident(Input):
    version: Version
    title: Title | None = None
    severity: Severity | None = None


class CloseIncident(Input):
    version: Version
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    disposition: Literal["RECOVERED", "FALSE_POSITIVE", "CANCELLED"]


class IncidentView(Record):
    environment_id: UUID
    resource_id: UUID | None
    title: str
    severity: Severity
    status: Status
    version: int
    window: Window
    closed_at: AwareDatetime | None
    close_reason: str | None


class EventView(Record):
    environment_id: UUID
    incident_id: UUID
    actor_id: UUID | None
    event_type: str
    payload: dict[str, object]


class AuditView(Record):
    environment_id: UUID | None
    workspace_id: UUID | None
    actor_id: UUID | None
    operation: str
    resource_type: str
    resource_id: UUID | None
    result: str
    request_id: str
    metadata: dict[str, object] = Field(validation_alias="details")


ProviderLabel = Annotated[str, StringConstraints(min_length=1, max_length=128)]
ProviderValue = Annotated[str, StringConstraints(max_length=1024)]
ProviderFields = Annotated[dict[ProviderLabel, ProviderValue], Field(max_length=64)]


class Notification(BaseModel, extra="ignore"):
    status: Literal["firing", "resolved"]
    labels: ProviderFields
    annotations: ProviderFields = Field(default_factory=dict)
    starts_at: AwareDatetime = Field(alias="startsAt")
    ends_at: AwareDatetime | None = Field(default=None, alias="endsAt")
    fingerprint: Annotated[str, StringConstraints(max_length=128)] | None = None

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.status == "resolved" and self.ends_at is not None and self.ends_at < self.starts_at:
            raise ValueError("Resolution precedes the start")
        return self


class Webhook(BaseModel, extra="ignore"):
    status: Literal["firing", "resolved"] | None = None
    alerts: Annotated[list[Notification], Field(min_length=1, max_length=32)]


class Accepted(Input):
    accepted: int
    deduplicated: int
