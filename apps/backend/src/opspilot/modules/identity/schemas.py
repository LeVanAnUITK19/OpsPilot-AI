from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StrictBool,
    StringConstraints,
    field_validator,
)

from opspilot.modules.identity.models import Role, Stage

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
LoginPassword = Annotated[SecretStr, Field(min_length=1, max_length=256)]
NewPassword = Annotated[SecretStr, Field(min_length=12, max_length=256)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime


class WorkspaceView(Record):
    name: str


class ProjectView(Record):
    workspace_id: UUID
    name: str
    archived: bool


class EnvironmentView(Record):
    project_id: UUID
    name: str
    stage: Stage
    archived: bool
    version: int


class MembershipView(BaseModel):
    workspace_id: UUID
    role: Role
    can_approve: bool
    environment_ids: list[UUID]


class UserView(BaseModel):
    id: UUID
    email: str
    active: bool
    memberships: list[MembershipView]


class SessionView(BaseModel):
    user: UserView
    csrf_token: str
    expires_at: datetime


class Page[T](BaseModel):
    items: list[T]
    page: int
    size: int
    total: int


class Login(Input):
    email: EmailStr
    password: LoginPassword


class ProjectCreate(Input):
    workspace_id: UUID
    name: Name


class EnvironmentCreate(Input):
    project_id: UUID
    name: Name
    stage: Stage


class UserCreate(Input):
    email: EmailStr
    password: NewPassword
    workspace_id: UUID
    role: Role
    can_approve: StrictBool


class UserUpdate(Input):
    workspace_id: UUID
    active: StrictBool | None = None
    role: Role | None = None
    can_approve: StrictBool | None = None

    @field_validator("active", "role", "can_approve", mode="before")
    @classmethod
    def omitted_is_distinct_from_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Null is not an update value")
        return value


class Grant(Input):
    user_id: UUID
    environment_id: UUID
    enabled: StrictBool
