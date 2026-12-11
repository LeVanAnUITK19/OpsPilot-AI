"""Create the scoped, aggregate analytics snapshot table."""

from alembic import op

revision = "0007_analytics"
down_revision = "0006_remediation"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE analytics_snapshots (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          integration_id uuid NOT NULL,
          kind text NOT NULL CHECK (kind IN ('CACHE','SCALING','TRAFFIC')),
          window_start timestamptz NOT NULL,
          window_end timestamptz NOT NULL,
          observed_at timestamptz NOT NULL,
          summary jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,integration_id) REFERENCES integrations(environment_id,id),
          CHECK(window_start < window_end)
        );
        """
    )
    op.create_index(
        "idx_analytics_snapshots_query",
        "analytics_snapshots",
        ["environment_id", "kind", "window_start"],
    )


def downgrade() -> None:
    op.drop_table("analytics_snapshots")
