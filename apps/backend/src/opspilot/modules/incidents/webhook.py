import asyncio
import json
from datetime import UTC, datetime, timedelta
from secrets import compare_digest
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from starlette.requests import ClientDisconnect

from opspilot.connectors.alertmanager import CAPABILITY, TOKEN, token
from opspilot.connectors.transport import ConnectorError, Policy
from opspilot.core.errors import ApiError
from opspilot.modules.identity.auth import Db
from opspilot.modules.identity.models import Environment, Project
from opspilot.modules.identity.security import digest
from opspilot.modules.incidents.models import JOB_TYPE, Alert, Incident, Outbox
from opspilot.modules.incidents.schemas import Accepted, Notification, Webhook
from opspilot.modules.incidents.service import record_event
from opspilot.modules.integrations.models import Integration, Job, Mapping, Resource
from opspilot.modules.integrations.router import ConnectorPolicy
from opspilot.modules.integrations.schemas import AlertmanagerConfig
from opspilot.modules.integrations.service import Scope, active_reference, audit

router = APIRouter(tags=["alertmanager"])
BODY_LIMIT = 256 * 1024
SEVERITIES = {
    "sev1": "SEV1",
    "sev2": "SEV2",
    "sev3": "SEV3",
    "sev4": "SEV4",
    "critical": "SEV1",
    "warning": "SEV2",
    "info": "SEV4",
}


def unauthorized() -> ApiError:
    return ApiError(401, "INVALID_WEBHOOK_TOKEN", "Webhook authentication failed.")


def invalid() -> ApiError:
    return ApiError(400, "INVALID_WEBHOOK", "The alert batch is invalid or exceeds its limits.")


async def authenticate_receiver(
    db: AsyncSession,
    policy: Policy,
    id: UUID,
    bearer: str,
    *,
    lock: bool = False,
) -> tuple[Integration, Scope]:
    query = (
        select(Integration, Project.workspace_id)
        .join(Environment, Environment.id == Integration.environment_id)
        .join(Project, Project.id == Environment.project_id)
        .where(
            Integration.id == id,
            Integration.kind == "ALERTMANAGER",
            Integration.state != "REVOKED",
            Environment.archived.is_(False),
            Project.archived.is_(False),
        )
    )
    if lock:
        query = query.with_for_update(of=Integration).execution_options(populate_existing=True)
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise unauthorized()
    integration, workspace = row
    reference = await active_reference(db, integration)
    try:
        expected = token(policy, integration.environment_id, reference)
    except ConnectorError:
        raise unauthorized() from None
    if not compare_digest(digest(expected), digest(bearer)):
        raise unauthorized()
    return integration, Scope(integration.environment_id, workspace)


async def read_batch(request: Request) -> Webhook:
    headers = request.headers.getlist("content-type")
    if len(headers) != 1 or headers[0].split(";", 1)[0].strip().lower() != "application/json":
        raise invalid()
    body = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                if len(body) + len(chunk) > BODY_LIMIT:
                    raise invalid()
                body.extend(chunk)
        return Webhook.model_validate_json(body, strict=True)
    except (ClientDisconnect, TimeoutError, ValidationError):
        raise invalid() from None


def event_time(notification: Notification) -> datetime:
    if notification.status == "resolved" and notification.ends_at is not None:
        return notification.ends_at.astimezone(UTC)
    return notification.starts_at.astimezone(UTC)


async def mapped_deployment(
    db: AsyncSession, env: UUID, namespace: str, service: str, now: datetime
) -> UUID | None:
    source = aliased(Integration)
    inventory = aliased(Integration)
    ids = (
        await db.scalars(
            select(Resource.id)
            .join(Mapping, Mapping.resource_id == Resource.id)
            .join(source, source.id == Mapping.source_integration_id)
            .join(inventory, inventory.id == Resource.integration_id)
            .where(
                Resource.environment_id == env,
                Mapping.environment_id == env,
                Resource.namespace == namespace,
                Resource.kind == "Deployment",
                Resource.stale.is_(False),
                Resource.last_seen_at >= now - timedelta(minutes=15),
                Mapping.verified_at.is_not(None),
                Mapping.verified_by.is_not(None),
                Mapping.selectors == {"namespace": namespace, "service": service},
                source.environment_id == env,
                source.kind == "PROMETHEUS",
                source.state == "CONNECTED",
                inventory.environment_id == env,
                inventory.kind == "KUBERNETES",
                inventory.state == "CONNECTED",
            )
            .distinct()
            .limit(2)
        )
    ).all()
    return ids[0] if len(ids) == 1 else None


async def open_from_alert(
    db: AsyncSession, alert: Alert, now: datetime, resource_id: UUID | None
) -> UUID:
    name = alert.labels.get("alertname", "Alertmanager alert")
    incident = Incident(
        environment_id=alert.environment_id,
        resource_id=resource_id,
        title=name,
        severity=alert.labels["severity"],
        window_start=alert.episode_start,
        window_end=max(now, alert.episode_start + timedelta(seconds=1)),
    )
    job = Job(environment_id=alert.environment_id, kind=JOB_TYPE)
    db.add_all([incident, job])
    await db.flush()
    await record_event(
        db,
        incident,
        "INCIDENT_OPENED",
        None,
        {
            "source": "ALERTMANAGER",
            "alert_id": str(alert.id),
            "integration_id": str(alert.integration_id),
            **({"resource_id": str(resource_id)} if resource_id else {}),
        },
    )
    db.add(
        Outbox(
            environment_id=alert.environment_id,
            job_type=JOB_TYPE,
            idempotency_key=f"incident-opened:{incident.id}",
            payload={
                "job_id": str(job.id),
                "incident_id": str(incident.id),
                "integration_id": str(alert.integration_id),
            },
        )
    )
    return incident.id


async def apply_notification(
    db: AsyncSession,
    integration: Integration,
    notification: Notification,
    config: AlertmanagerConfig,
    now: datetime,
) -> bool:
    identifier = notification.fingerprint or json.dumps(
        notification.labels,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    fingerprint = digest(identifier)
    status = notification.status.upper()
    timestamp = event_time(notification)
    alert = await db.scalar(
        select(Alert).where(
            Alert.environment_id == integration.environment_id,
            Alert.integration_id == integration.id,
            Alert.fingerprint == fingerprint,
            Alert.episode_start == notification.starts_at,
        )
    )
    if alert is not None:
        alert.last_seen_at = max(alert.last_seen_at, now)
        alert.count += 1
        if timestamp < alert.last_event_at or (
            timestamp == alert.last_event_at and (alert.status == "RESOLVED" or status == "FIRING")
        ):
            return False
        alert.last_event_at = timestamp
        alert.status = status
        if alert.incident_id is not None:
            incident = await db.scalar(
                select(Incident)
                .where(
                    Incident.id == alert.incident_id,
                    Incident.environment_id == alert.environment_id,
                )
                .with_for_update()
            )
            if incident is not None and incident.status != "CLOSED":
                await record_event(
                    db,
                    incident,
                    f"ALERT_{status}",
                    None,
                    {
                        "alert_id": str(alert.id),
                        "observed_at": timestamp.isoformat(),
                    },
                )
        return True

    labels = {
        "namespace": notification.labels["namespace"],
        "severity": SEVERITIES.get(notification.labels.get("severity", "").lower(), "SEV3"),
    }
    name = notification.labels.get("alertname", "")
    if name in config.alert_names:
        labels["alertname"] = name
    alert = Alert(
        environment_id=integration.environment_id,
        integration_id=integration.id,
        fingerprint=fingerprint,
        episode_start=notification.starts_at,
        last_event_at=timestamp,
        last_seen_at=now,
        status=status,
        labels=labels,
    )
    db.add(alert)
    await db.flush()
    if status == "FIRING":
        resource_id = None
        service = notification.labels.get("service")
        if labels.get("alertname") and service:
            resource_id = await mapped_deployment(
                db, integration.environment_id, labels["namespace"], service, now
            )
        alert.incident_id = await open_from_alert(db, alert, now, resource_id)
    return True


@router.post(
    "/webhooks/alertmanager/{integration_id}",
    operation_id="post_webhooks_alertmanager_integration_id",
    status_code=202,
)
async def ingest(
    integration_id: UUID, request: Request, db: Db, policy: ConnectorPolicy
) -> Accepted:
    headers = request.headers.getlist("authorization")
    if len(headers) != 1:
        raise unauthorized()
    scheme, _, bearer = headers[0].partition(" ")
    if scheme.lower() != "bearer" or not TOKEN.fullmatch(bearer):
        raise unauthorized()
    await authenticate_receiver(db, policy, integration_id, bearer)
    batch = await read_batch(request)
    integration, scope = await authenticate_receiver(db, policy, integration_id, bearer, lock=True)
    now = datetime.now(UTC)
    config = AlertmanagerConfig.model_validate(integration.config)
    for notification in batch.alerts:
        if notification.labels.get("namespace") not in config.namespace_allowlist:
            raise ApiError(
                403, "POLICY_DENIED", "The alert namespace is outside the receiver's scope."
            )
        if event_time(notification) > now + timedelta(minutes=5):
            raise invalid()

    accepted = 0
    for notification in batch.alerts:
        accepted += await apply_notification(db, integration, notification, config, now)
    integration.state = "CONNECTED"
    integration.capabilities = [CAPABILITY]
    integration.checked_at = now
    integration.health_error = None
    audit(
        db,
        scope,
        None,
        "INGEST_ALERTMANAGER",
        "integration",
        integration.id,
        request.state.request_id,
    )
    return Accepted(accepted=accepted, deduplicated=len(batch.alerts) - accepted)
