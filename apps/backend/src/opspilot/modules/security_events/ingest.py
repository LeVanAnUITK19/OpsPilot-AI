"""Import a recorded aggregate or read one completed Cloudflare window."""

import argparse
import asyncio
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.connectors.transport import ConnectorError, Policy, reader
from opspilot.connectors.waf import aggregate
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.core.errors import ApiError, not_found
from opspilot.modules.identity.models import Environment, User
from opspilot.modules.integrations.models import Integration
from opspilot.modules.integrations.service import active_reference, audit, scoped, target_config
from opspilot.modules.performance.models import Run
from opspilot.modules.security_events.schemas import Observation
from opspilot.modules.security_events.service import check_window, store

MAX_REPLAY = 262_144


def replay_input() -> list[Observation]:
    raw = sys.stdin.buffer.read(MAX_REPLAY + 1)
    if len(raw) > MAX_REPLAY:
        raise ValueError("Replay exceeds 256 KiB.")
    records = TypeAdapter(list[Observation]).validate_json(raw)
    if not 1 <= len(records) <= 100:
        raise ValueError("Replay requires 1–100 observations.")
    return sorted(records, key=lambda item: item.observed_at)


async def ingest(args: argparse.Namespace) -> int:
    settings = Settings()  # type: ignore[call-arg]  # Read the deployment environment.
    policy = Policy.configured(settings)
    if not policy.security_enabled:
        raise ApiError(403, "SECURITY_CENTER_DISABLED", "Security Center is disabled.")
    engine = create_database_engine(settings)
    try:
        async with AsyncSession(engine) as db, db.begin():
            actor = await db.scalar(select(User).where(User.id == args.actor, User.active))
            integration = await db.scalar(
                select(Integration).where(
                    Integration.id == args.integration,
                    Integration.kind == "CLOUDFLARE",
                    Integration.state != "REVOKED",
                )
            )
            if actor is None or integration is None:
                raise not_found()
            scope = await scoped(db, actor.id, integration.environment_id, write=True)
            await db.refresh(integration, with_for_update=True)
            if integration.state == "REVOKED":
                raise ApiError(409, "CONNECTOR_REVOKED", "This connector is revoked.")
            count = 0
            if args.replay:
                environment = await db.get(Environment, scope.environment_id)
                if environment is None or environment.stage != "SANDBOX":
                    raise ApiError(403, "POLICY_DENIED", "Replay requires an active sandbox.")
                for incoming in replay_input():
                    count += await store(
                        db, scope.environment_id, integration.id, incoming, synthetic=True
                    )
            else:
                now = datetime.now(UTC)
                at = check_window(args.at, now)
                ref = await active_reference(db, integration)
                route = policy.select(
                    scope.environment_id,
                    integration.kind,
                    integration.endpoint,
                    target_config(integration),
                    ref,
                )
                async with asyncio.timeout(8), reader(policy, route, ref) as client:
                    sample, waf, confirmed = await aggregate(client, route, at, now)
                test = await db.scalar(
                    select(Run.id)
                    .where(
                        Run.environment_id == scope.environment_id,
                        Run.started_at < at + timedelta(minutes=15),
                        Run.finished_at > at,
                        Run.state.in_(("SUCCEEDED", "ABORTED", "CANCELLED")),
                    )
                    .limit(1)
                )
                if test:
                    sample.context = "TEST"
                count += await store(
                    db,
                    scope.environment_id,
                    integration.id,
                    sample,
                    synthetic=False,
                    provider_confirmed=confirmed,
                    waf=waf,
                )
            audit(
                db,
                scope,
                actor.id,
                "SECURITY_REPLAY" if args.replay else "PULL_WAF_WINDOW",
                "integration",
                integration.id,
                str(uuid4()),
            )
            return count
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--actor", type=UUID, required=True)
    parser.add_argument("--integration", type=UUID, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay", action="store_true", help="Read sanitized JSON from stdin")
    mode.add_argument("--at", type=datetime.fromisoformat, help="Start of a completed UTC window")
    args = parser.parse_args()
    if args.at is not None and args.at.tzinfo is None:
        parser.error("--at requires an explicit UTC offset")
    try:
        count = asyncio.run(ingest(args))
    except (ApiError, ConnectorError) as error:
        parser.exit(1, f"Security import declined ({error.code}).\n")
    except (ValidationError, ValueError, TimeoutError):
        parser.exit(1, "Security import failed validation or exceeded its time budget.\n")
    print(f"Stored {count} security observation(s).")


if __name__ == "__main__":
    main()
