from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime

from opspilot.core.db import Base
from opspilot.modules.identity.models import CreatedRecord


class Snapshot(CreatedRecord, Base):
    __tablename__ = "analytics_snapshots"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        ForeignKeyConstraint(
            ["environment_id", "integration_id"], ["integrations.environment_id", "integrations.id"]
        ),
        CheckConstraint("kind IN ('CACHE','SCALING','TRAFFIC')"),
        CheckConstraint("window_start < window_end"),
        Index("idx_analytics_snapshots_query", "environment_id", "kind", "window_start"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    integration_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(Text)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict[str, object]] = mapped_column(JSONB)
