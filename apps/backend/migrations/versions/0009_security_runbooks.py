"""Add scoped security observations and runbook revisions."""

from alembic import op

revision = "0009_security_runbooks"
down_revision = "0008_performance"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE security_events (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          integration_id uuid NOT NULL,
          provider_event_id text NOT NULL,
          observed_at timestamptz NOT NULL,
          classification text NOT NULL DEFAULT 'INCONCLUSIVE'
            CHECK (classification IN ('SUSPECTED','PROVIDER_CONFIRMED','BENIGN','INCONCLUSIVE')),
          synthetic boolean NOT NULL DEFAULT false,
          metadata jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,integration_id) REFERENCES integrations(environment_id,id),
          UNIQUE(integration_id,provider_event_id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE runbooks (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          title text NOT NULL,
          revision integer NOT NULL,
          redacted_text text NOT NULL,
          checksum text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          UNIQUE(environment_id,title,revision)
        );
        """
    )
    op.execute(
        """
        CREATE INDEX idx_security_events_query ON security_events(environment_id,observed_at DESC);
        """
    )


def downgrade() -> None:
    op.drop_table("runbooks")
    op.drop_table("security_events")
