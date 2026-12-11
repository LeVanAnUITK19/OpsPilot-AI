"""Handle locally provisioned credentials for the inbound receiver."""

import re
from datetime import UTC, datetime
from secrets import compare_digest
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.transport import ConnectorError, Policy
from opspilot.modules.integrations.models import Credential
from opspilot.modules.integrations.schemas import ConnectionCheck

CAPABILITY = "alertmanager.webhook"
TOKEN = re.compile(r"[A-Za-z0-9_-]{32,128}")


def token(policy: Policy, environment: UUID, reference: str | None) -> str:
    prefix = f"local-vault://alertmanager/{environment}/"
    if reference is None or not reference.startswith(prefix):
        raise ConnectorError("policy", "CREDENTIAL_NOT_AUTHORIZED")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", reference[len(prefix) :]):
        raise ConnectorError("policy", "CREDENTIAL_NOT_AUTHORIZED")
    value = policy.secret(reference)
    if not TOKEN.fullmatch(value):
        raise ConnectorError("auth", "INVALID_WEBHOOK_CREDENTIAL")
    return value


async def validate_reference(
    db: AsyncSession,
    policy: Policy,
    environment: UUID,
    endpoint: str | None,
    reference: str | None,
    own_id: UUID | None = None,
) -> None:
    if endpoint is not None:
        raise ConnectorError("policy", "INVALID_ENDPOINT")
    candidate = token(policy, environment, reference)
    # Prevent reuse of an active receiver token, including under another file name.
    rows = await db.execute(
        select(Credential.integration_id, Credential.environment_id, Credential.secret_ref).where(
            Credential.active,
            Credential.secret_ref.startswith("local-vault://alertmanager/"),
        )
    )
    for integration, other_environment, other in rows:
        if integration == own_id and reference == other:
            continue
        if reference == other:
            raise ConnectorError("policy", "CREDENTIAL_ALREADY_ASSIGNED")
        try:
            existing = token(policy, other_environment, other)
        except ConnectorError:
            continue
        if compare_digest(candidate, existing):
            raise ConnectorError("policy", "CREDENTIAL_ALREADY_ASSIGNED")


def check_receiver(
    policy: Policy, environment: UUID, reference: str | None, received: bool
) -> tuple[ConnectionCheck, str | None]:
    now = datetime.now(UTC)
    try:
        token(policy, environment, reference)
    except ConnectorError as issue:
        return ConnectionCheck(
            state="DISCONNECTED",
            capabilities=[],
            checked_at=now,
            checks=[{"name": issue.step, "status": "FAILED", "code": issue.code}],
        ), issue.code
    return ConnectionCheck(
        state="CONNECTED" if received else "PENDING",
        capabilities=[CAPABILITY] if received else [],
        checked_at=now,
        checks=[
            {"name": "auth", "status": "CONFIGURED"},
            {"name": "delivery", "status": "OK" if received else "WAITING"},
        ],
    ), None if received else "AWAITING_WEBHOOK"
