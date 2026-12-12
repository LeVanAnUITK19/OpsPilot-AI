"""Add the canonical sandbox targets, test runs and independent decisions."""

from alembic import op

revision = "0008_performance"
down_revision = "0007_analytics"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE test_targets (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          name text NOT NULL,
          canonical_origin text NOT NULL,
          path_template text NOT NULL,
          allowlist_ref text NOT NULL,
          verified_until timestamptz,
          active boolean NOT NULL DEFAULT false,
          version integer NOT NULL DEFAULT 1,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          UNIQUE(environment_id,name)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE performance_runs (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          target_id uuid NOT NULL,
          requester_id uuid NOT NULL REFERENCES users(id),
          config jsonb NOT NULL,
          config_hash text NOT NULL,
          policy_version integer NOT NULL,
          expires_at timestamptz NOT NULL,
          state text NOT NULL DEFAULT 'PENDING_APPROVAL' CHECK (state IN (
            'PENDING_APPROVAL','APPROVED','REJECTED','EXPIRED','CANCELLED','QUEUED',
            'RUNNING','SUCCEEDED','FAILED','ABORTED'
          )),
          version integer NOT NULL DEFAULT 1,
          runner_id text,
          cancel_requested boolean NOT NULL DEFAULT false,
          started_at timestamptz,
          finished_at timestamptz,
          result jsonb,
          slo_result text CHECK(slo_result IN ('PASS','FAIL','INCONCLUSIVE')),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,target_id) REFERENCES test_targets(environment_id,id),
          FOREIGN KEY(environment_id,policy_version) REFERENCES policies(environment_id,version)
        );
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX active_performance_env ON performance_runs(environment_id)
        WHERE state IN ('PENDING_APPROVAL','APPROVED','QUEUED','RUNNING');
        """
    )
    op.execute(
        """
        CREATE TABLE performance_decisions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          run_id uuid NOT NULL UNIQUE,
          approver_id uuid NOT NULL REFERENCES users(id),
          decision text NOT NULL CHECK (decision IN ('APPROVE','REJECT')),
          reason text NOT NULL,
          config_hash text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,run_id) REFERENCES performance_runs(environment_id,id)
        );
        """
    )


def downgrade() -> None:
    op.drop_table("performance_decisions")
    op.drop_table("performance_runs")
    op.drop_table("test_targets")
