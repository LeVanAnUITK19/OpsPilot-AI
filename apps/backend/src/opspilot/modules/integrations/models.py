from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime

from opspilot.core.db import Base as Base
from opspilot.modules.identity.models import CreatedRecord


class Integration(CreatedRecord, Base):
    __tablename__ = "integrations"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("environment_id", "name"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    endpoint: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict[str, object]] = mapped_column(JSONB, server_default=text("'{}'"))
    capabilities: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'"))
    state: Mapped[str] = mapped_column(Text, server_default=text("'PENDING'"))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    health_error: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(server_default=text("1"))


class Credential(CreatedRecord, Base):
    __tablename__ = "integration_credentials"
    __table_args__ = (
        ForeignKeyConstraint(
            ["environment_id", "integration_id"], ["integrations.environment_id", "integrations.id"]
        ),
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("integration_id", "version"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    integration_id: Mapped[UUID]
    secret_ref: Mapped[str] = mapped_column(Text)
    version: Mapped[int]
    active: Mapped[bool] = mapped_column(server_default=text("true"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "one_active_credential",
    Credential.integration_id,
    unique=True,
    postgresql_where=Credential.active,
)


class Resource(CreatedRecord, Base):
    __tablename__ = "resources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["environment_id", "integration_id"], ["integrations.environment_id", "integrations.id"]
        ),
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("environment_id", "integration_id", "external_uid"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    integration_id: Mapped[UUID]
    external_uid: Mapped[str] = mapped_column(Text)
    namespace: Mapped[str] = mapped_column(Text, server_default=text("''"))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    labels: Mapped[dict[str, str]] = mapped_column(JSONB, server_default=text("'{}'"))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stale: Mapped[bool] = mapped_column(server_default=text("false"))


class Mapping(CreatedRecord, Base):
    __tablename__ = "service_mappings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["environment_id", "resource_id"], ["resources.environment_id", "resources.id"]
        ),
        ForeignKeyConstraint(
            ["environment_id", "source_integration_id"],
            ["integrations.environment_id", "integrations.id"],
        ),
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("resource_id", "source_integration_id"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    resource_id: Mapped[UUID]
    source_integration_id: Mapped[UUID]
    selectors: Mapped[dict[str, str]] = mapped_column(JSONB)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))


class Audit(CreatedRecord, Base):
    __tablename__ = "audit_logs"

    workspace_id: Mapped[UUID | None] = mapped_column(ForeignKey("workspaces.id"))
    environment_id: Mapped[UUID | None] = mapped_column(ForeignKey("environments.id"))
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    operation: Mapped[str] = mapped_column(Text)
    resource_type: Mapped[str] = mapped_column(Text)
    resource_id: Mapped[UUID | None]
    result: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, object]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'")
    )


Index("idx_audit_logs_query", Audit.workspace_id, Audit.created_at.desc())


class Idempotency(CreatedRecord, Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (UniqueConstraint("actor_id", "scope_key", "route", "key"),)

    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    scope_key: Mapped[str] = mapped_column(Text)
    route: Mapped[str] = mapped_column(Text)
    key: Mapped[str] = mapped_column(Text)
    request_hash: Mapped[str] = mapped_column(Text)
    response_status: Mapped[int]
    response: Mapped[dict[str, object]] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Job(CreatedRecord, Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("environment_id", "id"),)

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    requested_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, server_default=text("'QUEUED'"))
    result: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    error_code: Mapped[str | None] = mapped_column(Text)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
