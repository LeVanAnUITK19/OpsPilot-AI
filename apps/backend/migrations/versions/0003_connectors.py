"""Add v2.0 connectors, resources and shared job metadata."""

from alembic import op

revision = "0003_connectors"
down_revision = "0002_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE integrations (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          kind text NOT NULL CHECK (kind IN (
            'KUBERNETES','PROMETHEUS','LOKI','ALERTMANAGER','REDIS','CLOUDFLARE','AWS','GITHUB','ARGOCD'
          )),
          name text NOT NULL,
          endpoint text,
          config jsonb NOT NULL DEFAULT '{}',
          capabilities jsonb NOT NULL DEFAULT '[]',
          state text NOT NULL DEFAULT 'PENDING' CHECK (
            state IN ('PENDING','CONNECTED','DEGRADED','DISCONNECTED','REVOKED')
          ),
          checked_at timestamptz,
          health_error text,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          UNIQUE(environment_id,name)
        )"""
    )
    op.execute(
        """CREATE TABLE integration_credentials (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          integration_id uuid NOT NULL,
          secret_ref text NOT NULL,
          version integer NOT NULL CHECK(version>0),
          active boolean NOT NULL DEFAULT true,
          revoked_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,integration_id) REFERENCES integrations(environment_id,id),
          UNIQUE(integration_id,version)
        )"""
    )
    op.execute(
        "CREATE UNIQUE INDEX one_active_credential "
        "ON integration_credentials(integration_id) WHERE active"
    )
    op.execute(
        """CREATE TABLE resources (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          integration_id uuid NOT NULL,
          external_uid text NOT NULL,
          namespace text NOT NULL DEFAULT '',
          kind text NOT NULL,
          name text NOT NULL,
          labels jsonb NOT NULL DEFAULT '{}',
          last_seen_at timestamptz NOT NULL,
          stale boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,integration_id) REFERENCES integrations(environment_id,id),
          UNIQUE(environment_id,integration_id,external_uid)
        )"""
    )
    op.execute(
        """CREATE TABLE service_mappings (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          resource_id uuid NOT NULL,
          source_integration_id uuid NOT NULL,
          selectors jsonb NOT NULL,
          verified_at timestamptz,
          verified_by uuid REFERENCES users(id),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,resource_id) REFERENCES resources(environment_id,id),
          FOREIGN KEY (environment_id,source_integration_id)
            REFERENCES integrations(environment_id,id),
          UNIQUE(resource_id,source_integration_id)
        )"""
    )
    op.execute(
        """CREATE TABLE audit_logs (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          workspace_id uuid REFERENCES workspaces(id),
          environment_id uuid REFERENCES environments(id),
          actor_id uuid REFERENCES users(id),
          operation text NOT NULL,
          resource_type text NOT NULL,
          resource_id uuid,
          result text NOT NULL,
          request_id text NOT NULL,
          metadata jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        """CREATE TABLE idempotency_records (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          actor_id uuid NOT NULL REFERENCES users(id),
          scope_key text NOT NULL,
          route text NOT NULL,
          key text NOT NULL,
          request_hash text NOT NULL,
          response_status integer NOT NULL,
          response jsonb NOT NULL,
          expires_at timestamptz NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(actor_id,scope_key,route,key)
        )"""
    )

    op.execute(
        """CREATE TABLE jobs (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          requested_by uuid REFERENCES users(id),
          kind text NOT NULL,
          state text NOT NULL DEFAULT 'QUEUED' CHECK (
            state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')
          ),
          result jsonb,
          error_code text,
          lease_until timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(environment_id,id)
        )"""
    )


def downgrade() -> None:
    op.drop_table("jobs")
    op.drop_table("idempotency_records")
    op.drop_table("audit_logs")
    op.drop_table("service_mappings")
    op.drop_table("resources")
    op.drop_table("integration_credentials")
    op.drop_table("integrations")
