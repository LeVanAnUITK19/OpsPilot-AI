from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opspilot.core.db import Base as Base
from opspilot.modules.identity.models import CreatedRecord

JOB_TYPE = "INCIDENT_OPENED"


class Incident(CreatedRecord, Base):
    __tablename__ = "incidents"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "resource_id"], ["resources.environment_id", "resources.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    resource_id: Mapped[UUID | None]
    title: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'OPEN'"))
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(server_default=text("1"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(Text)


class Alert(CreatedRecord, Base):
    __tablename__ = "alerts"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "integration_id"], ["integrations.environment_id", "integrations.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "incident_id"], ["incidents.environment_id", "incidents.id"]
        ),
        UniqueConstraint("integration_id", "fingerprint", "episode_start"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    integration_id: Mapped[UUID]
    incident_id: Mapped[UUID | None]
    fingerprint: Mapped[str] = mapped_column(Text)
    episode_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    count: Mapped[int] = mapped_column(server_default=text("1"))
    status: Mapped[str] = mapped_column(Text)
    labels: Mapped[dict[str, str]] = mapped_column(JSONB, server_default=text("'{}'"))


class IncidentEvent(CreatedRecord, Base):
    __tablename__ = "incident_events"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "incident_id"], ["incidents.environment_id", "incidents.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    incident_id: Mapped[UUID]
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    event_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, server_default=text("'{}'"))


class Outbox(CreatedRecord, Base):
    __tablename__ = "outbox_events"

    environment_id: Mapped[UUID | None] = mapped_column(ForeignKey("environments.id"))
    job_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    idempotency_key: Mapped[str] = mapped_column(Text, unique=True)
    state: Mapped[str] = mapped_column(Text, server_default=text("'PENDING'"))
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


Index("idx_incidents_query", Incident.environment_id, Incident.status, Incident.created_at.desc())
Index("idx_incident_events_query", IncidentEvent.incident_id, IncidentEvent.created_at)
Index("idx_outbox_events_query", Outbox.state, Outbox.next_attempt_at)
