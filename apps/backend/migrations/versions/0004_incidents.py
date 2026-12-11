"""Add incident history, Alertmanager episodes and the transactional outbox."""

from alembic import op

revision = "0004_incidents"
down_revision = "0003_connectors"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE incidents (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          resource_id uuid,
          title text NOT NULL,
          severity text NOT NULL CHECK (severity IN ('SEV1','SEV2','SEV3','SEV4')),
          status text NOT NULL DEFAULT 'OPEN' CHECK (status IN (
            'OPEN','INVESTIGATING','TRIAGED','WAITING_APPROVAL',
            'REMEDIATING','VERIFYING','RESOLVED','CLOSED'
          )),
          window_start timestamptz NOT NULL,
          window_end timestamptz NOT NULL,
          version integer NOT NULL DEFAULT 1,
          closed_at timestamptz,
          close_reason text,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,resource_id) REFERENCES resources(environment_id,id),
          CHECK(window_start < window_end)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE alerts (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          integration_id uuid NOT NULL,
          incident_id uuid,
          fingerprint text NOT NULL,
          episode_start timestamptz NOT NULL,
          last_event_at timestamptz NOT NULL,
          last_seen_at timestamptz NOT NULL,
          count integer NOT NULL DEFAULT 1,
          status text NOT NULL CHECK (status IN ('FIRING','RESOLVED')),
          labels jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,integration_id) REFERENCES integrations(environment_id,id),
          FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id),
          UNIQUE(integration_id,fingerprint,episode_start)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE incident_events (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          incident_id uuid NOT NULL,
          actor_id uuid REFERENCES users(id),
          event_type text NOT NULL,
          payload jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE outbox_events (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid REFERENCES environments(id),
          job_type text NOT NULL,
          payload jsonb NOT NULL,
          idempotency_key text NOT NULL UNIQUE,
          state text NOT NULL DEFAULT 'PENDING'
            CHECK (state IN ('PENDING','SENDING','SENT','DEAD')),
          attempts integer NOT NULL DEFAULT 0,
          lease_until timestamptz,
          next_attempt_at timestamptz NOT NULL DEFAULT now(),
          created_at timestamptz NOT NULL DEFAULT now()
        );
        """
    )
    op.execute(
        "CREATE INDEX idx_incidents_query ON incidents(environment_id,status,created_at DESC)"
    )
    op.execute("CREATE INDEX idx_incident_events_query ON incident_events(incident_id,created_at)")
    op.execute("CREATE INDEX idx_outbox_events_query ON outbox_events(state,next_attempt_at)")
    op.execute("CREATE INDEX idx_audit_logs_query ON audit_logs(workspace_id,created_at DESC)")


def downgrade() -> None:
    op.drop_index("idx_audit_logs_query", table_name="audit_logs")
    op.drop_table("outbox_events")
    op.drop_table("incident_events")
    op.drop_table("alerts")
    op.drop_table("incidents")
