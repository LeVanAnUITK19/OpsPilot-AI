from uuid import UUID

from sqlalchemy import ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from opspilot.core.db import Base
from opspilot.modules.identity.models import CreatedRecord


class Runbook(CreatedRecord, Base):
    __tablename__ = "runbooks"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("environment_id", "title", "revision"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    title: Mapped[str] = mapped_column(Text)
    revision: Mapped[int]
    redacted_text: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(Text)
