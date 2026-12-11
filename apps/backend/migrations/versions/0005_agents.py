"""Add scoped investigation, ChatOps and evidence history."""

from alembic import op

revision = "0005_agents"
down_revision = "0004_incidents"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE investigations (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          incident_id uuid NOT NULL,
          requested_by uuid REFERENCES users(id),
          state text NOT NULL DEFAULT 'QUEUED'
            CHECK (state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
          budget jsonb NOT NULL DEFAULT '{}',
          lease_until timestamptz,
          started_at timestamptz,
          finished_at timestamptz,
          cancel_requested boolean NOT NULL DEFAULT false,
          error_code text,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE conversations (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          user_id uuid NOT NULL REFERENCES users(id),
          title text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE messages (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          conversation_id uuid NOT NULL,
          role text NOT NULL CHECK (role IN ('USER','ASSISTANT')),
          state text NOT NULL DEFAULT 'SUCCEEDED'
            CHECK (state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
          text text NOT NULL DEFAULT '',
          reply_to_id uuid,
          cancel_requested boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,conversation_id) REFERENCES conversations(environment_id,id),
          FOREIGN KEY (environment_id,reply_to_id) REFERENCES messages(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE tool_executions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          run_id uuid,
          message_id uuid,
          tool text NOT NULL,
          args_redacted jsonb NOT NULL,
          status text NOT NULL
            CHECK (status IN ('OK','EMPTY','ERROR','DENIED','TIMEOUT','TRUNCATED')),
          error_code text,
          started_at timestamptz NOT NULL,
          finished_at timestamptz NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,run_id) REFERENCES investigations(environment_id,id),
          FOREIGN KEY (environment_id,message_id) REFERENCES messages(environment_id,id),
          CHECK ((run_id IS NULL) <> (message_id IS NULL))
        );
        """
    )
    op.execute(
        """
        CREATE TABLE evidence (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          tool_execution_id uuid NOT NULL,
          source text NOT NULL,
          observed_at timestamptz NOT NULL,
          summary text NOT NULL,
          content jsonb NOT NULL,
          content_hash text NOT NULL,
          truncated boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,tool_execution_id)
            REFERENCES tool_executions(environment_id,id)
        );
        """
    )
    op.execute(
        """
        CREATE TABLE rca_results (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          run_id uuid NOT NULL,
          revision integer NOT NULL CHECK(revision>0),
          output jsonb NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          FOREIGN KEY (environment_id,run_id) REFERENCES investigations(environment_id,id),
          UNIQUE(run_id,revision)
        );
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX one_active_investigation ON investigations(incident_id)"
        " WHERE state IN ('QUEUED','RUNNING')"
    )
    op.execute(
        "CREATE INDEX idx_investigations_query ON investigations(environment_id,state,created_at)"
    )
    op.execute("CREATE INDEX idx_evidence_query ON evidence(environment_id,observed_at)")


def downgrade() -> None:
    op.drop_table("rca_results")
    op.drop_table("evidence")
    op.drop_table("tool_executions")
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_table("investigations")
