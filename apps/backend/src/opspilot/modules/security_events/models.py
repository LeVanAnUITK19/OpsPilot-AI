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


class SecurityEvent(CreatedRecord, Base):
    __tablename__ = "security_events"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("integration_id", "provider_event_id"),
        ForeignKeyConstraint(
            ["environment_id", "integration_id"], ["integrations.environment_id", "integrations.id"]
        ),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    integration_id: Mapped[UUID]
    provider_event_id: Mapped[str] = mapped_column(Text)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    classification: Mapped[str] = mapped_column(Text, server_default=text("'INCONCLUSIVE'"))
    synthetic: Mapped[bool] = mapped_column(server_default=text("false"))
    details: Mapped[dict[str, object]] = mapped_column("metadata", JSONB)


Index("idx_security_events_query", SecurityEvent.environment_id, SecurityEvent.observed_at.desc())
