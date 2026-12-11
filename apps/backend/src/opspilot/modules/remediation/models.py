from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opspilot.core.db import Base as Base
from opspilot.modules.identity.models import CreatedRecord

EXECUTE = "EXECUTE_RESTART"
VERIFY = "VERIFY_RECOVERY"
PENDING = ("PENDING", "APPROVED", "EXECUTING")


class PolicyVersion(CreatedRecord, Base):
    __tablename__ = "policies"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("environment_id", "version"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    version: Mapped[int]
    config: Mapped[dict[str, object]] = mapped_column(JSONB)
    active: Mapped[bool] = mapped_column(server_default=text("false"))


class Proposal(CreatedRecord, Base):
    __tablename__ = "action_proposals"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "incident_id"], ["incidents.environment_id", "incidents.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "resource_id"], ["resources.environment_id", "resources.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "policy_version"], ["policies.environment_id", "policies.version"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    incident_id: Mapped[UUID]
    proposer_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    resource_id: Mapped[UUID]
    action_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB)
    payload_hash: Mapped[str] = mapped_column(Text)
    target_uid: Mapped[str] = mapped_column(Text)
    expected_resource_version: Mapped[str] = mapped_column(Text)
    policy_version: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, server_default=text("'PENDING'"))
    version: Mapped[int] = mapped_column(server_default=text("1"))
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Approval(CreatedRecord, Base):
    __tablename__ = "approvals"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "proposal_id"],
            ["action_proposals.environment_id", "action_proposals.id"],
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    proposal_id: Mapped[UUID] = mapped_column(unique=True)
    approver_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(Text)


class Execution(CreatedRecord, Base):
    __tablename__ = "action_executions"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "proposal_id"],
            ["action_proposals.environment_id", "action_proposals.id"],
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    proposal_id: Mapped[UUID] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(Text)
    external_correlation_id: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB)


class Verification(CreatedRecord, Base):
    __tablename__ = "verifications"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "incident_id"], ["incidents.environment_id", "incidents.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "proposal_id"],
            ["action_proposals.environment_id", "action_proposals.id"],
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    incident_id: Mapped[UUID]
    proposal_id: Mapped[UUID | None]
    profile: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=text("'PENDING'"))
    checks: Mapped[list[dict[str, object]]] = mapped_column(JSONB, server_default=text("'[]'"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Report(CreatedRecord, Base):
    __tablename__ = "incident_reports"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("incident_id", "revision"),
        ForeignKeyConstraint(
            ["environment_id", "incident_id"], ["incidents.environment_id", "incidents.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    incident_id: Mapped[UUID]
    revision: Mapped[int]
    markdown: Mapped[str] = mapped_column(Text)
    report_json: Mapped[dict[str, object]] = mapped_column(JSONB)


Index(
    "one_active_policy",
    PolicyVersion.environment_id,
    unique=True,
    postgresql_where=PolicyVersion.active,
)
active_proposal = or_(
    Proposal.status.in_(PENDING), (Proposal.status == "UNKNOWN") & Proposal.reconciled_at.is_(None)
)
Index(
    "active_action_incident_id", Proposal.incident_id, unique=True, postgresql_where=active_proposal
)
Index(
    "active_action_resource_id", Proposal.resource_id, unique=True, postgresql_where=active_proposal
)
