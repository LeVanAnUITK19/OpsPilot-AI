from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime

from opspilot.core.db import Base as Base

Role = Literal["VIEWER", "OPERATOR", "APPROVER", "ADMIN"]
Stage = Literal["DEV", "STAGING", "SANDBOX", "PRODUCTION"]


class CreatedRecord:
    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(CreatedRecord, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(Text)
    password_hash: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(server_default=text("true"))


Index("users_email_normalized", func.lower(User.email), unique=True)


class LoginSession(CreatedRecord, Base):
    __tablename__ = "sessions"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    csrf_hash: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Workspace(CreatedRecord, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(Text)


class Membership(CreatedRecord, Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        CheckConstraint("role IN ('VIEWER','OPERATOR','APPROVER','ADMIN')"),
        UniqueConstraint("workspace_id", "user_id"),
    )

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[Role] = mapped_column(Text)
    can_approve: Mapped[bool] = mapped_column(server_default=text("false"))


class Project(CreatedRecord, Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)

    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id"))
    name: Mapped[str] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(server_default=text("false"))


class Environment(CreatedRecord, Base):
    __tablename__ = "environments"
    __table_args__ = (
        CheckConstraint("stage IN ('DEV','STAGING','SANDBOX','PRODUCTION')"),
        CheckConstraint("version > 0"),
        UniqueConstraint("project_id", "name"),
    )

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    name: Mapped[str] = mapped_column(Text)
    stage: Mapped[Stage] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(server_default=text("false"))
    version: Mapped[int] = mapped_column(server_default=text("1"))


class EnvironmentGrant(CreatedRecord, Base):
    __tablename__ = "environment_grants"
    __table_args__ = (
        UniqueConstraint("environment_id", "id"),
        UniqueConstraint("environment_id", "user_id"),
    )

    environment_id: Mapped[UUID] = mapped_column(ForeignKey("environments.id"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
