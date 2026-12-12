from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from opspilot.modules.identity.schemas import Input, Record
from opspilot.modules.incidents.schemas import Window

State = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
Terminal = Literal["SUCCEEDED", "FAILED", "CANCELLED"]
ToolStatus = Literal["OK", "EMPTY", "ERROR", "DENIED", "TIMEOUT", "TRUNCATED"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
ContextText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
AssessmentModel = Literal["local-deterministic", "gemma-4-26b", "qwen3.8-27b"]
LOCAL_MODEL: AssessmentModel = "local-deterministic"
UIT_MODELS: tuple[AssessmentModel, ...] = ("gemma-4-26b", "qwen3.8-27b")


class ModelChoices(Input):
    models: list[AssessmentModel]


class InvestigationCreate(Input):
    window: Window | None = None
    question: ContextText = ""
    model: AssessmentModel = LOCAL_MODEL


class Hypothesis(Input):
    statement: Text
    confidence: Literal["low", "medium", "high"]
    supporting_evidence_ids: Annotated[list[UUID], Field(max_length=8)]
    contradicting_evidence_ids: Annotated[list[UUID], Field(max_length=8)]


class RCA(Input):
    status: Literal["SUPPORTED", "PARTIAL", "INCONCLUSIVE"]
    summary: Text
    impact: Text
    hypotheses: Annotated[list[Hypothesis], Field(max_length=4)]
    missing_evidence: Annotated[list[Text], Field(max_length=8)]
    recommendations: Annotated[list[Text], Field(max_length=4)]


class InvestigationView(Record):
    environment_id: UUID
    incident_id: UUID
    state: State
    error_code: str | None
    cancel_requested: bool
    rca: RCA | None = None
    assessment_model: AssessmentModel | None = None


class EvidenceView(Record):
    environment_id: UUID
    tool_execution_id: UUID
    source: str
    observed_at: datetime
    summary: str
    content: dict[str, object]
    content_hash: str
    truncated: bool


class ConversationCreate(Input):
    environment_id: UUID
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ConversationView(Record):
    environment_id: UUID
    user_id: UUID
    title: str


class MessageCreate(Input):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    model: AssessmentModel = LOCAL_MODEL


class MessageView(Record):
    environment_id: UUID
    conversation_id: UUID
    role: Literal["USER", "ASSISTANT"]
    state: State
    text: str
    reply_to_id: UUID | None
    cancel_requested: bool
