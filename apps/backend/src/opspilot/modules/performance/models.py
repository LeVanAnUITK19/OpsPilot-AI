from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opspilot.core.db import Base
from opspilot.modules.identity.models import CreatedRecord

EXECUTE_TEST = "EXECUTE_PERFORMANCE"
PERFORMANCE_STREAM = "opspilot:performance"
ACTIVE = ("PENDING_APPROVAL", "APPROVED", "QUEUED", "RUNNING")


class Target(CreatedRecord, Base):
    __tablename__ = "test_targets"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("environment_id", "name"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    name: Mapped[str] = mapped_column(Text)
    canonical_origin: Mapped[str] = mapped_column(Text)
    path_template: Mapped[str] = mapped_column(Text)
    allowlist_ref: Mapped[str] = mapped_column(Text)
    verified_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(server_default=text("false"))
    version: Mapped[int] = mapped_column(server_default=text("1"))


class Run(CreatedRecord, Base):
    __tablename__ = "performance_runs"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "target_id"], ["test_targets.environment_id", "test_targets.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "policy_version"], ["policies.environment_id", "policies.version"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    target_id: Mapped[UUID]
    requester_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    config: Mapped[dict[str, object]] = mapped_column(JSONB)
    config_hash: Mapped[str] = mapped_column(Text)
    policy_version: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(Text, server_default=text("'PENDING_APPROVAL'"))
    version: Mapped[int] = mapped_column(server_default=text("1"))
    runner_id: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(server_default=text("false"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    slo_result: Mapped[str | None] = mapped_column(Text)


Index(
    "active_performance_env",
    Run.environment_id,
    unique=True,
    postgresql_where=Run.state.in_(ACTIVE),
)


class Review(CreatedRecord, Base):
    __tablename__ = "performance_decisions"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "run_id"], ["performance_runs.environment_id", "performance_runs.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    run_id: Mapped[UUID] = mapped_column(unique=True)
    approver_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    decision: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    config_hash: Mapped[str] = mapped_column(Text)
