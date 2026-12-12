from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, StringConstraints

from opspilot.modules.identity.schemas import Input, Record

Classification = Literal["SUSPECTED", "PROVIDER_CONFIRMED", "BENIGN", "INCONCLUSIVE"]
Disposition = Literal["SUSPECTED", "BENIGN", "INCONCLUSIVE"]
Action = Literal["ALLOW", "BLOCK", "CHALLENGE", "LOG", "OTHER"]
Category = Literal["VOLUMETRIC", "PROTOCOL", "APPLICATION", "UNSPECIFIED"]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class SecurityView(Record):
    environment_id: UUID
    integration_id: UUID
    provider_event_id: str
    observed_at: datetime
    classification: Classification
    synthetic: bool
    metadata: dict[str, object] = Field(validation_alias="details")


class SecurityReview(Input):
    classification: Disposition
    reason: Reason


class Observation(Input):
    # Capture only aggregates. Raw IDs, addresses, user agents and URI fields are discarded.
    model_config = ConfigDict(extra="ignore")
    observed_at: AwareDatetime
    duration_minutes: Literal[15] = 15
    requests: int = Field(strict=True, ge=0, le=1_000_000_000)
    matches: int = Field(default=0, strict=True, ge=0, le=1_000_000_000)
    action: Action = "OTHER"
    category: Category = "UNSPECIFIED"
    context: Literal["TEST", "DEPLOYMENT", "CAMPAIGN"] | None = None
    rule: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")] | None = None
