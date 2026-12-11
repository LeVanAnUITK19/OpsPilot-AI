import asyncio
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from opspilot.connectors.alertmanager import CAPABILITY, check_receiver, validate_reference
from opspilot.connectors.providers import CAPABILITIES, SAFE_LABEL, collect_series
from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.core.errors import ApiError, check_unique, not_found
from opspilot.modules.agents.models import CHAT
from opspilot.modules.identity.auth import Authenticated, Db, MutationActor
from opspilot.modules.identity.models import Environment, Membership
from opspilot.modules.identity.schemas import Page
from opspilot.modules.identity.scope import Paging, paginate, visible_environments
from opspilot.modules.identity.security import digest
from opspilot.modules.integrations.models import (
    Credential,
    Idempotency,
    Integration,
    Job,
    Mapping,
    Resource,
)
from opspilot.modules.integrations.schemas import (
    AlertmanagerConfig,
    ConnectionCheck,
    Create,
    IntegrationView,
    JobAccepted,
    JobView,
    MappingRequest,
    MappingView,
    ResourceHealth,
    ResourceView,
    Revoke,
    Update,
)
from opspilot.modules.integrations.service import (
    active_reference,
    allowed_envs,
    apply_probe,
    audit,
    check_connector,
    configuration_error,
    connector_admin,
    invalidate_mappings,
    require_version,
    retire_credentials,
    scoped,
    target_config,
)

router = APIRouter(tags=["integrations"])


def get_policy(request: Request) -> Policy:
    policy: Policy = request.app.state.connector_policy
    return policy


ConnectorPolicy = Annotated[Policy, Depends(get_policy)]


@router.get("/integrations", operation_id="get_integrations")
async def list_integrations(
    environment_id: UUID, actor: Authenticated, db: Db, page: Paging
) -> Page[IntegrationView]:
    await scoped(db, actor.user.id, environment_id)
    query = (
        select(Integration)
        .where(Integration.environment_id == environment_id)
        .order_by(
            Integration.created_at.desc(),
            Integration.id.desc(),
        )
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[IntegrationView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.post("/integrations", operation_id="post_integrations", status_code=201)
async def create(
    payload: Create, actor: MutationActor, db: Db, policy: ConnectorPolicy, request: Request
) -> IntegrationView:
    scope = await scoped(db, actor.user.id, payload.environment_id, write=True)
    if payload.kind not in CAPABILITIES and payload.kind != "ALERTMANAGER":
        raise ApiError(
            422, "UNSUPPORTED_CAPABILITY", "This connector is outside the current scope."
        )
    endpoint = payload.endpoint
    config = payload.config
    try:
        if payload.kind == "ALERTMANAGER":
            config = AlertmanagerConfig.model_validate(config.model_dump())
            await validate_reference(db, policy, scope.environment_id, endpoint, payload.secret_ref)
        else:
            if isinstance(config, AlertmanagerConfig):
                raise ConnectorError("policy", "INVALID_CONNECTOR_CONFIG")
            target = policy.select(
                scope.environment_id, payload.kind, endpoint, config, payload.secret_ref
            )
            policy.headers(target, payload.secret_ref)
            endpoint = target.origin
    except ConnectorError as error:
        raise configuration_error(error) from error

    integration = Integration(
        environment_id=scope.environment_id,
        kind=payload.kind,
        name=payload.name,
        endpoint=endpoint,
        config=config.model_dump(),
    )
    db.add(integration)
    try:
        await db.flush()
    except IntegrityError as error:
        check_unique(error, "A connector already uses this name in the environment.")
        raise
    if payload.secret_ref is not None:
        db.add(
            Credential(
                environment_id=scope.environment_id,
                integration_id=integration.id,
                secret_ref=payload.secret_ref,
                version=1,
            )
        )
    audit(
        db,
        scope,
        actor.user.id,
        "CREATE_CONNECTOR",
        "integration",
        integration.id,
        request.state.request_id,
    )
    return IntegrationView.model_validate(integration)


@router.patch("/integrations/{id}", operation_id="patch_integrations_id")
async def configure(
    id: UUID,
    payload: Update,
    actor: MutationActor,
    db: Db,
    policy: ConnectorPolicy,
    request: Request,
) -> IntegrationView:
    integration, scope = await connector_admin(db, actor.user.id, id)
    require_version(integration, payload.version)
    previous_ref = await active_reference(db, integration)
    reference = payload.secret_ref if "secret_ref" in payload.model_fields_set else previous_ref
    endpoint = payload.endpoint if "endpoint" in payload.model_fields_set else integration.endpoint
    if integration.kind == "ALERTMANAGER":
        config = AlertmanagerConfig.model_validate(
            payload.config.model_dump() if payload.config is not None else integration.config
        )
        try:
            await validate_reference(db, policy, scope.environment_id, endpoint, reference, id)
        except ConnectorError as error:
            raise configuration_error(error) from error
        integration.config = config.model_dump()
        integration.state = "PENDING"
        integration.capabilities = []
        integration.checked_at = None
        integration.health_error = "AWAITING_WEBHOOK"
        integration.version += 1
        if previous_ref != reference:
            await retire_credentials(db, integration)
            db.add(
                Credential(
                    environment_id=scope.environment_id,
                    integration_id=id,
                    secret_ref=reference,
                    version=integration.version,
                )
            )
        audit(
            db,
            scope,
            actor.user.id,
            "UPDATE_CONNECTOR",
            "integration",
            id,
            request.state.request_id,
        )
        return IntegrationView.model_validate(integration)

    outbound_config = payload.config or target_config(integration)
    if isinstance(outbound_config, AlertmanagerConfig):
        raise ApiError(422, "INVALID_CONNECTOR_CONFIG", "Use the connector's supported fields.")
    try:
        target = policy.select(
            scope.environment_id, integration.kind, endpoint, outbound_config, reference
        )
    except ConnectorError as error:
        raise configuration_error(error) from error
    integration.endpoint, integration.config = target.origin, outbound_config.model_dump()
    check, problem = await check_connector(policy, integration, reference)
    if not check.capabilities:
        raise ApiError(
            422,
            problem or "UNSUPPORTED_CAPABILITY",
            "Verify the new connector configuration before activation.",
        )
    apply_probe(integration, check, problem)
    integration.version += 1
    if previous_ref != reference:
        await retire_credentials(db, integration)
        if reference is not None:
            db.add(
                Credential(
                    environment_id=scope.environment_id,
                    integration_id=id,
                    secret_ref=reference,
                    version=integration.version,
                )
            )
    await invalidate_mappings(db, integration)
    audit(db, scope, actor.user.id, "UPDATE_CONNECTOR", "integration", id, request.state.request_id)
    return IntegrationView.model_validate(integration)


@router.post("/integrations/{id}/test", operation_id="post_integrations_id_test")
async def test_connection(
    id: UUID, actor: MutationActor, db: Db, policy: ConnectorPolicy, request: Request
) -> ConnectionCheck:
    integration, scope = await connector_admin(db, actor.user.id, id)
    require_version(integration, integration.version)
    reference = await active_reference(db, integration)
    if integration.kind == "ALERTMANAGER":
        check, problem = check_receiver(
            policy, scope.environment_id, reference, CAPABILITY in integration.capabilities
        )
        if check.state != "CONNECTED":
            apply_probe(integration, check, problem)
    else:
        check, problem = await check_connector(policy, integration, reference)
        apply_probe(integration, check, problem)
    audit(
        db,
        scope,
        actor.user.id,
        "TEST_CONNECTOR",
        "integration",
        id,
        request.state.request_id,
        check.state,
    )
    return check


def discovery_kind(integration_id: UUID) -> str:
    return f"DISCOVERY:{integration_id}"


@router.post("/integrations/{id}/revoke", operation_id="post_integrations_id_revoke")
async def revoke(
    id: UUID, payload: Revoke, actor: MutationActor, db: Db, request: Request
) -> IntegrationView:
    integration, scope = await connector_admin(db, actor.user.id, id)
    require_version(integration, payload.version)
    integration.state = "REVOKED"
    integration.capabilities = []
    integration.version += 1
    integration.health_error = None
    await retire_credentials(db, integration)
    await invalidate_mappings(db, integration)
    await db.execute(
        update(Job)
        .where(
            Job.environment_id == scope.environment_id,
            Job.kind == discovery_kind(id),
            Job.state.in_(["QUEUED", "RUNNING"]),
        )
        .values(state="CANCELLED", error_code="CONNECTOR_REVOKED", lease_until=None)
    )
    audit(db, scope, actor.user.id, "REVOKE_CONNECTOR", "integration", id, request.state.request_id)
    return IntegrationView.model_validate(integration)


@router.post(
    "/integrations/{id}/discover", operation_id="post_integrations_id_discover", status_code=202
)
async def enqueue(
    id: UUID,
    actor: MutationActor,
    db: Db,
    request: Request,
    key: Annotated[
        str,
        Header(
            alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$"
        ),
    ],
) -> JobAccepted:
    integration, scope = await connector_admin(db, actor.user.id, id)
    route = "/integrations/{id}/discover"
    now = datetime.now(UTC)
    request_hash = digest(str(id))
    existing = await db.scalar(
        select(Idempotency).where(
            Idempotency.actor_id == actor.user.id,
            Idempotency.scope_key == str(scope.environment_id),
            Idempotency.route == route,
            Idempotency.key == key,
        )
    )
    if existing is not None:
        if existing.expires_at > now:
            if existing.request_hash != request_hash:
                raise ApiError(
                    409, "IDEMPOTENCY_CONFLICT", "This key belongs to a different request."
                )
            return JobAccepted.model_validate(existing.response)
        await db.delete(existing)
        await db.flush()
    if (
        integration.kind != "KUBERNETES"
        or CAPABILITIES["KUBERNETES"] not in integration.capabilities
    ):
        raise ApiError(
            422, "UNSUPPORTED_CAPABILITY", "Verify Kubernetes discovery capability first."
        )
    kind = discovery_kind(id)
    if (
        await db.scalar(
            select(Job.id).where(
                Job.environment_id == scope.environment_id,
                Job.kind == kind,
                Job.state.in_(["QUEUED", "RUNNING"]),
            )
        )
        is not None
    ):
        raise ApiError(409, "ACTIVE_RUN_EXISTS", "A discovery run is already active.")

    job = Job(
        environment_id=scope.environment_id,
        requested_by=actor.user.id,
        kind=kind,
        result={"version": integration.version},
    )
    db.add(job)
    await db.flush()
    accepted = JobAccepted(id=job.id, state=job.state, poll_url=f"/api/v1/jobs/{job.id}")
    db.add(
        Idempotency(
            actor_id=actor.user.id,
            scope_key=str(scope.environment_id),
            route=route,
            key=key,
            request_hash=request_hash,
            response_status=202,
            response=accepted.model_dump(mode="json"),
            expires_at=now + timedelta(hours=24),
        )
    )
    audit(
        db, scope, actor.user.id, "DISCOVER_RESOURCES", "integration", id, request.state.request_id
    )
    return accepted


@router.get("/jobs/{id}", operation_id="get_jobs_id")
async def get_job(id: UUID, actor: Authenticated, db: Db) -> JobView:
    operator_scopes = (
        visible_environments(actor.user.id)
        .where(Membership.role.in_(["OPERATOR", "APPROVER", "ADMIN"]))
        .with_only_columns(Environment.id)
    )
    job = await db.scalar(
        select(Job).where(
            Job.id == id,
            Job.environment_id.in_(allowed_envs(actor.user.id)),
            or_(
                Job.requested_by == actor.user.id,
                (Job.kind != CHAT) & Job.environment_id.in_(operator_scopes),
            ),
        )
    )
    if job is None:
        raise not_found()
    return JobView(
        id=job.id,
        state=job.state,
        result=job.result if job.state == "SUCCEEDED" else None,
        error_code=job.error_code,
    )


@router.get("/resources", operation_id="get_resources")
async def resources(
    environment_id: UUID,
    actor: Authenticated,
    db: Db,
    page: Paging,
    kind: str | None = None,
    namespace: str | None = None,
) -> Page[ResourceView]:
    await scoped(db, actor.user.id, environment_id)
    query = (
        select(Resource)
        .where(Resource.environment_id == environment_id)
        .order_by(
            Resource.created_at.desc(),
            Resource.id.desc(),
        )
    )
    if kind:
        query = query.where(Resource.kind == kind)
    if namespace:
        query = query.where(Resource.namespace == namespace)
    rows, total = await paginate(db, query, page)
    items = [
        ResourceView.model_validate(row).model_copy(
            update={
                "stale": row.stale or row.last_seen_at < datetime.now(UTC) - timedelta(minutes=15),
            }
        )
        for row in rows
    ]
    return Page(items=items, page=page.page, size=page.size, total=total)


@router.get("/resources/{id}/health", operation_id="get_resources_id_health")
async def health(id: UUID, actor: Authenticated, db: Db) -> ResourceHealth:
    if (
        await db.scalar(
            select(Resource.id).where(
                Resource.id == id,
                Resource.environment_id.in_(allowed_envs(actor.user.id)),
            )
        )
        is None
    ):
        raise not_found()
    return ResourceHealth(resource_id=id)


@router.get("/service-mappings", operation_id="get_service_mappings")
async def list_mappings(
    environment_id: UUID, actor: Authenticated, db: Db, page: Paging
) -> Page[MappingView]:
    await scoped(db, actor.user.id, environment_id)
    query = (
        select(Mapping)
        .where(Mapping.environment_id == environment_id)
        .order_by(Mapping.created_at.desc(), Mapping.id.desc())
    )
    rows, total = await paginate(db, query, page)
    return Page(
        items=[MappingView.model_validate(row) for row in rows],
        page=page.page,
        size=page.size,
        total=total,
    )


@router.put("/service-mappings", operation_id="put_service_mappings")
async def map_service(
    payload: MappingRequest, actor: MutationActor, db: Db, policy: ConnectorPolicy, request: Request
) -> MappingView:
    resource = await db.scalar(
        select(Resource).where(
            Resource.id == payload.resource_id,
            Resource.environment_id.in_(allowed_envs(actor.user.id)),
        )
    )
    if resource is None:
        raise not_found()
    scope = await scoped(db, actor.user.id, resource.environment_id, write=True)
    source = await db.scalar(
        select(Integration)
        .where(
            Integration.id == payload.source_integration_id,
            Integration.environment_id == scope.environment_id,
        )
        .with_for_update()
    )
    if source is None:
        raise not_found()
    config = target_config(source)
    if (
        source.kind not in {"PROMETHEUS", "LOKI"}
        or source.state not in {"CONNECTED", "DEGRADED"}
        or not source.capabilities
        or resource.stale
        or resource.last_seen_at < datetime.now(UTC) - timedelta(minutes=15)
        or payload.selectors.get("namespace") != resource.namespace
        or resource.namespace not in config.namespace_allowlist
        or any(not SAFE_LABEL.fullmatch(value) for value in payload.selectors.values())
    ):
        raise ApiError(
            422,
            "INVALID_MAPPING",
            "Choose a current resource and a verified source in the same namespace.",
        )
    ref = await active_reference(db, source)
    try:
        target = policy.select(scope.environment_id, source.kind, source.endpoint, config, ref)
        async with asyncio.timeout(10), reader(policy, target, ref) as client:
            has_match = bool(await collect_series(client, target, payload.selectors))
    except (ConnectorError, TimeoutError):
        raise ApiError(
            503, "DEPENDENCY_UNAVAILABLE", "Mapping verification is temporarily unavailable."
        ) from None

    query = insert(Mapping).values(
        environment_id=scope.environment_id,
        resource_id=resource.id,
        source_integration_id=source.id,
        selectors=payload.selectors,
        verified_at=func.now() if has_match else None,
        verified_by=actor.user.id if has_match else None,
    )
    upsert = query.on_conflict_do_update(
        index_elements=["resource_id", "source_integration_id"],
        set_={
            "selectors": query.excluded.selectors,
            "verified_at": query.excluded.verified_at,
            "verified_by": query.excluded.verified_by,
        },
    ).returning(Mapping)
    row = (await db.scalars(upsert)).one()
    audit(
        db,
        scope,
        actor.user.id,
        "CONFIRM_MAPPING",
        "service_mapping",
        row.id,
        request.state.request_id,
        "VERIFIED" if has_match else "NO_RECENT_SERIES",
    )
    return MappingView.model_validate(row)
