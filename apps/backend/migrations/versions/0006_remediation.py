"""Add sandbox remediation, verification and immutable reports."""

from alembic import op

revision = "0006_remediation"
down_revision = "0005_agents"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE policies (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          version integer NOT NULL,
          config jsonb NOT NULL,
          active boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          UNIQUE(environment_id,version)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE action_proposals (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          incident_id uuid NOT NULL,
          proposer_id uuid NOT NULL REFERENCES users(id),
          resource_id uuid NOT NULL,
          action_type text NOT NULL CHECK(action_type='restart_deployment'),
          payload jsonb NOT NULL,
          payload_hash text NOT NULL,
          target_uid text NOT NULL,
          expected_resource_version text NOT NULL,
          policy_version integer NOT NULL,
          expires_at timestamptz NOT NULL,
          status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'APPROVED',
            'EXECUTING', 'SUCCEEDED', 'FAILED', 'UNKNOWN', 'REJECTED', 'EXPIRED', 'CANCELLED')),
          version integer NOT NULL DEFAULT 1,
          reconciled_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id),
          FOREIGN KEY (environment_id,resource_id) REFERENCES resources(environment_id,id),
          FOREIGN KEY(environment_id,policy_version) REFERENCES policies(environment_id,version)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE approvals (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          proposal_id uuid NOT NULL UNIQUE,
          approver_id uuid NOT NULL REFERENCES users(id),
          decision text NOT NULL CHECK (decision IN ('APPROVE', 'REJECT')),
          reason text NOT NULL,
          payload_hash text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,proposal_id) REFERENCES action_proposals(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE action_executions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          proposal_id uuid NOT NULL UNIQUE,
          status text NOT NULL CHECK (status IN ('EXECUTING', 'SUCCEEDED', 'FAILED', 'UNKNOWN')),
          external_correlation_id text,
          started_at timestamptz NOT NULL,
          finished_at timestamptz,
          result jsonb,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,proposal_id) REFERENCES action_proposals(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE verifications (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          incident_id uuid NOT NULL,
          proposal_id uuid,
          profile text NOT NULL,
          state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING', 'RUNNING', 'PASSED',
            'FAILED', 'INCONCLUSIVE')),
          checks jsonb NOT NULL DEFAULT '[]',
          finished_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id),
          FOREIGN KEY (environment_id,proposal_id) REFERENCES action_proposals(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE incident_reports (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          incident_id uuid NOT NULL,
          revision integer NOT NULL,
          markdown text NOT NULL,
          report_json jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id),
          UNIQUE(incident_id,revision)
        );
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX one_active_policy ON policies(environment_id) WHERE active
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX active_action_incident_id ON action_proposals(incident_id) WHERE
        status IN ('PENDING','APPROVED','EXECUTING') OR (status='UNKNOWN' AND reconciled_at IS
        NULL)
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX active_action_resource_id ON action_proposals(resource_id) WHERE
        status IN ('PENDING','APPROVED','EXECUTING') OR (status='UNKNOWN' AND reconciled_at IS
        NULL)
        """
    )


def downgrade() -> None:
    op.drop_table("incident_reports")
    op.drop_table("verifications")
    op.drop_table("action_executions")
    op.drop_table("approvals")
    op.drop_table("action_proposals")
    op.drop_table("policies")
