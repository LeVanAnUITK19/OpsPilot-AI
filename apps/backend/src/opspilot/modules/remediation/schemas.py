from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from opspilot.modules.identity.schemas import Input, Record
from opspilot.modules.integrations.schemas import Version

Profile = Literal["HTTP_SERVICE_RECOVERY", "WORKLOAD_READINESS"]
Status = Literal[
    "PENDING",
    "APPROVED",
    "EXECUTING",
    "SUCCEEDED",
    "FAILED",
    "UNKNOWN",
    "REJECTED",
    "EXPIRED",
    "CANCELLED",
]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class RemediationPolicy(Input):
    enabled: bool = False
    allowed_stage: Literal["SANDBOX"] = "SANDBOX"
    allowed_actions: list[Literal["restart_deployment"]] = Field(default_factory=list, max_length=1)
    allowed_resource_ids: list[UUID] = Field(default_factory=list, max_length=50)
    allow_gitops_managed: Literal[False] = False
    approval_ttl_seconds: int = Field(default=900, ge=10, le=900)
    cooldown_seconds: int = Field(default=600, ge=600, le=86400)
    independent_approval: Literal[True] = True


class PolicyConfig(Input):
    remediation: RemediationPolicy


class PolicyCreate(Input):
    environment_id: UUID
    config: PolicyConfig


class PolicyView(Record):
    environment_id: UUID
    version: int
    config: PolicyConfig
    active: bool


class ActionCreate(Input):
    resource_id: UUID
    action_type: Literal["restart_deployment"]
    reason: Reason
    evidence_ids: list[UUID] = Field(min_length=1, max_length=16)
    expected_outcome: Reason
    verification_profile: Profile


class ActionView(Record):
    environment_id: UUID
    incident_id: UUID
    resource_id: UUID
    proposer_id: UUID
    action_type: Literal["restart_deployment"]
    payload: dict[str, object]
    payload_hash: str
    target_uid: str
    expected_resource_version: str
    policy_version: int
    expires_at: datetime
    status: Status
    version: int
    decision: dict[str, object] | None = None
    execution: dict[str, object] | None = None


class VersionReason(Input):
    version: Version
    reason: Reason


class Decision(VersionReason):
    decision: Literal["APPROVE", "REJECT"]
    payload_hash: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class VerifyCreate(Input):
    profile: Profile


class VerificationView(Record):
    environment_id: UUID
    incident_id: UUID
    proposal_id: UUID | None
    profile: Profile
    state: Literal["PENDING", "RUNNING", "PASSED", "FAILED", "INCONCLUSIVE"]
    checks: list[dict[str, object]]


class ReportView(Input):
    incident_id: UUID
    revision: int
    markdown: str
    report_json: dict[str, object]
