"""Add the v2.0 identity and tenancy tables."""

from alembic import op

revision = "0002_identity"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE EXTENSION IF NOT EXISTS pgcrypto""")
    op.execute(
        """CREATE TABLE users (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          email text NOT NULL,
          password_hash text NOT NULL,
          active boolean NOT NULL DEFAULT true,
          created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute("""CREATE UNIQUE INDEX users_email_normalized ON users(lower(email))""")
    op.execute(
        """CREATE TABLE sessions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          user_id uuid NOT NULL REFERENCES users(id),
          token_hash text NOT NULL UNIQUE,
          csrf_hash text NOT NULL,
          expires_at timestamptz NOT NULL,
          revoked_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        """CREATE TABLE workspaces (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          name text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        )"""
    )
    op.execute(
        """CREATE TABLE workspace_members (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          workspace_id uuid NOT NULL REFERENCES workspaces(id),
          user_id uuid NOT NULL REFERENCES users(id),
          role text NOT NULL CHECK (role IN ('VIEWER','OPERATOR','APPROVER','ADMIN')),
          can_approve boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(workspace_id,user_id)
        )"""
    )
    op.execute(
        """CREATE TABLE projects (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          workspace_id uuid NOT NULL REFERENCES workspaces(id),
          name text NOT NULL,
          archived boolean NOT NULL DEFAULT false,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(workspace_id,name)
        )"""
    )
    op.execute(
        """CREATE TABLE environments (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          project_id uuid NOT NULL REFERENCES projects(id),
          name text NOT NULL,
          stage text NOT NULL CHECK (stage IN ('DEV','STAGING','SANDBOX','PRODUCTION')),
          archived boolean NOT NULL DEFAULT false,
          version integer NOT NULL DEFAULT 1 CHECK(version>0),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE(project_id,name)
        )"""
    )
    op.execute(
        """CREATE TABLE environment_grants (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          environment_id uuid NOT NULL REFERENCES environments(id),
          user_id uuid NOT NULL REFERENCES users(id),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (environment_id,id),
          UNIQUE(environment_id,user_id)
        )"""
    )


def downgrade() -> None:
    op.drop_table("environment_grants")
    op.drop_table("environments")
    op.drop_table("projects")
    op.drop_table("workspace_members")
    op.drop_table("workspaces")
    op.drop_table("sessions")
    op.drop_table("users")
