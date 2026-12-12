import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from opspilot.core.config import Settings
from opspilot.modules.agents.models import Base
from opspilot.modules.analytics.models import Snapshot as Snapshot
from opspilot.modules.incidents.models import Incident as Incident
from opspilot.modules.integrations.models import Integration as Integration
from opspilot.modules.performance.models import Run as Run
from opspilot.modules.remediation.models import Proposal as Proposal
from opspilot.modules.runbooks.models import Runbook as Runbook
from opspilot.modules.security_events.models import SecurityEvent as SecurityEvent

settings = Settings()  # type: ignore[call-arg]  # BaseSettings loads the password from the environment.


def run_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_with_connection(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    engine = create_async_engine(
        settings.database_url, poolclass=NullPool, connect_args={"connect_timeout": 3}
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_with_connection)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_offline()
else:
    asyncio.run(run_online())
