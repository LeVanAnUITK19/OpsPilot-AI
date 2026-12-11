from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.transport import ConnectorError, Policy
from opspilot.core.errors import ApiError, not_found
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.identity.scope import require_workspace, visible_environments
from opspilot.modules.integrations.models import Audit, Credential, Integration, Mapping
from opspilot.modules.integrations.schemas import Config, ConnectionCheck


@dataclass(frozen=True)
class Scope:
    environment_id: UUID
    workspace_id: UUID


def allowed_envs(actor: UUID) -> Select[UUID]:
    return visible_environments(actor).with_only_columns(Environment.id)


async def scoped(db: AsyncSession, actor: UUID, env_id: UUID, *, write: bool = False) -> Scope:
    row = (
        await db.execute(
            visible_environments(actor)
            .where(Environment.id == env_id)
            .with_only_columns(Project.workspace_id, Environment.archived, Project.archived)
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    workspace_id, environment_archived, project_archived = row
    if write:
        await require_workspace(db, actor, workspace_id, admin=True, lock=True)
        if environment_archived or project_archived:
            raise ApiError(409, "INVALID_STATE", "This scope is archived.")
    return Scope(env_id, workspace_id)


async def connector_admin(
    db: AsyncSession, actor: UUID, integration_id: UUID
) -> tuple[Integration, Scope]:
    env = await db.scalar(
        select(Integration.environment_id).where(
            Integration.id == integration_id,
            Integration.environment_id.in_(allowed_envs(actor)),
        )
    )
    if env is None:
        raise not_found()
    scope = await scoped(db, actor, env, write=True)
    integration = await db.scalar(
        select(Integration)
        .where(
            Integration.id == integration_id,
            Integration.environment_id == scope.environment_id,
        )
        .with_for_update()
    )
    if integration is None:
        raise not_found()
    return integration, scope


async def active_reference(db: AsyncSession, integration: Integration) -> str | None:
    return await db.scalar(
        select(Credential.secret_ref).where(
            Credential.integration_id == integration.id,
            Credential.environment_id == integration.environment_id,
            Credential.active,
        )
    )


def target_config(integration: Integration) -> Config:
    return Config.model_validate(integration.config)


def apply_probe(integration: Integration, check: ConnectionCheck, error: str | None) -> None:
    integration.state = check.state
    integration.capabilities = check.capabilities
    integration.health_error = error
    integration.checked_at = check.checked_at


def require_version(integration: Integration, version: int) -> None:
    if integration.version != version:
        raise ApiError(
            409, "VERSION_CONFLICT", "This connector has changed. Refresh and try again."
        )
    if integration.state == "REVOKED":
        raise ApiError(409, "INVALID_STATE", "This connector is revoked.")


def configuration_error(error: ConnectorError) -> ApiError:
    return ApiError(422, error.code, "The connector does not meet the authorized configuration.")


async def retire_credentials(db: AsyncSession, integration: Integration) -> None:
    await db.execute(
        update(Credential)
        .where(
            Credential.integration_id == integration.id,
            Credential.environment_id == integration.environment_id,
            Credential.active,
        )
        .values(active=False, revoked_at=datetime.now(UTC))
    )


async def invalidate_mappings(db: AsyncSession, integration: Integration) -> None:
    from opspilot.modules.integrations.models import Resource

    owned_resources = select(Resource.id).where(
        Resource.environment_id == integration.environment_id,
        Resource.integration_id == integration.id,
    )
    await db.execute(
        update(Mapping)
        .where(
            Mapping.environment_id == integration.environment_id,
            (Mapping.source_integration_id == integration.id)
            | Mapping.resource_id.in_(owned_resources),
        )
        .values(verified_at=None, verified_by=None)
    )


def audit(
    db: AsyncSession,
    scope: Scope,
    actor: UUID | None,
    operation: str,
    resource_type: str,
    resource_id: UUID,
    request_id: str,
    result: str = "OK",
) -> None:
    db.add(
        Audit(
            workspace_id=scope.workspace_id,
            environment_id=scope.environment_id,
            actor_id=actor,
            operation=operation,
            resource_type=resource_type,
            resource_id=resource_id,
            request_id=request_id,
            result=result,
        )
    )


async def check_connector(
    policy: Policy, integration: Integration, ref: str | None
) -> tuple[ConnectionCheck, str | None]:
    from opspilot.connectors.providers import probe

    config = target_config(integration)
    try:
        target = policy.select(
            integration.environment_id, integration.kind, integration.endpoint, config, ref
        )
    except ConnectorError as error:
        return ConnectionCheck(
            state="DISCONNECTED",
            capabilities=[],
            checks=[{"name": error.step, "status": "FAILED", "code": error.code}],
            checked_at=datetime.now(UTC),
        ), error.code
    return await probe(policy, target, config, ref)
