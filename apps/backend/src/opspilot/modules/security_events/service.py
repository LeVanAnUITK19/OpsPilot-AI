from datetime import UTC, datetime, timedelta
from statistics import median
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.core.errors import ApiError
from opspilot.modules.identity.security import digest
from opspilot.modules.security_events.models import SecurityEvent
from opspilot.modules.security_events.schemas import Classification, Observation


def check_window(time: datetime, now: datetime) -> datetime:
    at = time.astimezone(UTC)
    if (
        at.minute % 15
        or at.second
        or at.microsecond
        or at + timedelta(minutes=15) > now
        or at < now - timedelta(days=35)
    ):
        raise ApiError(
            422, "INVALID_WINDOW", "Use a completed UTC 15-minute window within 35 days."
        )
    return at


def assess(
    current: Observation,
    baseline: list[int],
    provider_confirmed: bool,
    *,
    synthetic: bool = False,
) -> tuple[Classification, str, float | None]:
    reference = float(median(baseline)) if len(baseline) >= 3 else None
    if provider_confirmed and not synthetic:
        return "PROVIDER_CONFIRMED", "PROVIDER_MITIGATION_SIGNAL", reference
    if current.context is not None:
        return ("BENIGN" if synthetic else "INCONCLUSIVE"), f"KNOWN_{current.context}", reference
    if reference is None:
        return "INCONCLUSIVE", "INSUFFICIENT_BASELINE", None
    if current.requests >= max(reference * 2, reference + 20) and current.matches > 0:
        return "SUSPECTED", "TRAFFIC_INCREASE_WITH_WAF_MATCHES", reference
    if current.requests >= max(reference * 2, reference + 20):
        return "INCONCLUSIVE", "TRAFFIC_INCREASE_ONLY", reference
    return "INCONCLUSIVE", "NO_CORROBORATED_ANOMALY", reference


async def store(
    db: AsyncSession,
    environment: UUID,
    integration: UUID,
    current: Observation,
    *,
    synthetic: bool,
    provider_confirmed: bool = False,
    waf: list[dict[str, object]] | None = None,
) -> bool:
    at = check_window(current.observed_at, datetime.now(UTC))
    compatible = [at - timedelta(weeks=offset) for offset in (1, 2, 3, 4)]
    prior = (
        await db.scalars(
            select(SecurityEvent).where(
                SecurityEvent.environment_id == environment,
                SecurityEvent.integration_id == integration,
                SecurityEvent.observed_at.in_(compatible),
                SecurityEvent.synthetic == synthetic,
            )
        )
    ).all()
    baseline = []
    for row in prior:
        requests = row.details.get("requests")
        if isinstance(requests, int) and row.details.get("context") is None:
            baseline.append(requests)
    classification, basis, reference = assess(
        current,
        baseline,
        provider_confirmed,
        synthetic=synthetic,
    )
    metadata = current.model_dump(mode="json", exclude={"observed_at"})
    metadata.update(
        {
            "source": "SYNTHETIC_REPLAY" if synthetic else "CLOUDFLARE",
            "basis": basis,
            "baseline_requests": reference,
            "baseline_samples": len(baseline),
            "requests_per_second": round(current.requests / 900, 3),
            "waf": waf or [],
        }
    )
    inserted = await db.scalar(
        insert(SecurityEvent)
        .values(
            environment_id=environment,
            integration_id=integration,
            provider_event_id=digest(
                ("synthetic:" if synthetic else "cloudflare:") + at.isoformat()
            ),
            observed_at=at,
            classification=classification,
            synthetic=synthetic,
            details=metadata,
        )
        .on_conflict_do_nothing(index_elements=["integration_id", "provider_event_id"])
        .returning(SecurityEvent.id)
    )
    return inserted is not None
