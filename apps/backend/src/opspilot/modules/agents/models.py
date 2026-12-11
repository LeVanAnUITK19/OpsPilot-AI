from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opspilot.core.db import Base as Base
from opspilot.modules.identity.models import CreatedRecord

INVESTIGATION = "INVESTIGATION"
CHAT = "CHAT_MESSAGE"
AGENT_KINDS = (INVESTIGATION, CHAT)


class Investigation(CreatedRecord, Base):
    __tablename__ = "investigations"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "incident_id"], ["incidents.environment_id", "incidents.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    incident_id: Mapped[UUID]
    requested_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    state: Mapped[str] = mapped_column(Text, server_default=sql_text("'QUEUED'"))
    budget: Mapped[dict[str, object]] = mapped_column(JSONB, server_default=sql_text("'{}'"))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested: Mapped[bool] = mapped_column(server_default=sql_text("false"))
    error_code: Mapped[str | None] = mapped_column(Text)


class Conversation(CreatedRecord, Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("environment_id", "id"),)

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(Text)


class Message(CreatedRecord, Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "conversation_id"],
            ["conversations.environment_id", "conversations.id"],
        ),
        ForeignKeyConstraint(
            ["environment_id", "reply_to_id"], ["messages.environment_id", "messages.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    conversation_id: Mapped[UUID]
    role: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=sql_text("'SUCCEEDED'"))
    text: Mapped[str] = mapped_column(Text, server_default=sql_text("''"))
    reply_to_id: Mapped[UUID | None]
    cancel_requested: Mapped[bool] = mapped_column(server_default=sql_text("false"))


class ToolExecution(CreatedRecord, Base):
    __tablename__ = "tool_executions"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "run_id"], ["investigations.environment_id", "investigations.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "message_id"], ["messages.environment_id", "messages.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    run_id: Mapped[UUID | None]
    message_id: Mapped[UUID | None]
    tool: Mapped[str] = mapped_column(Text)
    args_redacted: Mapped[dict[str, object]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Evidence(CreatedRecord, Base):
    __tablename__ = "evidence"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "tool_execution_id"],
            ["tool_executions.environment_id", "tool_executions.id"],
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    tool_execution_id: Mapped[UUID]
    source: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summary: Mapped[str] = mapped_column(Text)
    content: Mapped[dict[str, object]] = mapped_column(JSONB)
    content_hash: Mapped[str] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(server_default=sql_text("false"))


class RCAResult(CreatedRecord, Base):
    __tablename__ = "rca_results"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("run_id", "revision"),
        ForeignKeyConstraint(
            ["environment_id", "run_id"], ["investigations.environment_id", "investigations.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    run_id: Mapped[UUID]
    revision: Mapped[int]
    output: Mapped[dict[str, object]] = mapped_column(JSONB)


Index(
    "one_active_investigation",
    Investigation.incident_id,
    unique=True,
    postgresql_where=Investigation.state.in_(("QUEUED", "RUNNING")),
)
Index(
    "idx_investigations_query",
    Investigation.environment_id,
    Investigation.state,
    Investigation.created_at,
)
Index("idx_evidence_query", Evidence.environment_id, Evidence.observed_at)
