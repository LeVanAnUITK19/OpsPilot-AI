-- Reference PostgreSQL DDL (design v2.0); convert to Alembic migrations.

-- Not executed against a database in this pack. Service-level state transitions and authorization required.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL,
  password_hash text NOT NULL,
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX users_email_normalized ON users(lower(email));

CREATE TABLE sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id),
  token_hash text NOT NULL UNIQUE,
  csrf_hash text NOT NULL,
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workspaces (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE workspace_members (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL REFERENCES workspaces(id),
  user_id uuid NOT NULL REFERENCES users(id),
  role text NOT NULL CHECK (role IN ('VIEWER','OPERATOR','APPROVER','ADMIN')),
  can_approve boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(workspace_id,user_id)
);

CREATE TABLE projects (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id uuid NOT NULL REFERENCES workspaces(id),
  name text NOT NULL,
  archived boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(workspace_id,name)
);

CREATE TABLE environments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES projects(id),
  name text NOT NULL,
  stage text NOT NULL CHECK (stage IN ('DEV','STAGING','SANDBOX','PRODUCTION')),
  archived boolean NOT NULL DEFAULT false,
  version integer NOT NULL DEFAULT 1 CHECK(version>0),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,name)
);

CREATE TABLE environment_grants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  user_id uuid NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  UNIQUE(environment_id,user_id)
);

CREATE TABLE integrations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  kind text NOT NULL CHECK (kind IN ('KUBERNETES','PROMETHEUS','LOKI','ALERTMANAGER','REDIS','CLOUDFLARE','AWS','GITHUB','ARGOCD')),
  name text NOT NULL,
  endpoint text,
  config jsonb NOT NULL DEFAULT '{}',
  capabilities jsonb NOT NULL DEFAULT '[]',
  state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING','CONNECTED','DEGRADED','DISCONNECTED','REVOKED')),
  checked_at timestamptz,
  health_error text,
  version integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  UNIQUE(environment_id,name)
);

CREATE TABLE integration_credentials (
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
);

CREATE UNIQUE INDEX one_active_credential ON integration_credentials(integration_id) WHERE active;

CREATE TABLE resources (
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
);

CREATE TABLE service_mappings (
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
  FOREIGN KEY (environment_id,source_integration_id) REFERENCES integrations(environment_id,id),
  UNIQUE(resource_id,source_integration_id)
);

CREATE TABLE incidents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  resource_id uuid,
  title text NOT NULL,
  severity text NOT NULL CHECK (severity IN ('SEV1','SEV2','SEV3','SEV4')),
  status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','INVESTIGATING','TRIAGED','WAITING_APPROVAL','REMEDIATING','VERIFYING','RESOLVED','CLOSED')),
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

CREATE TABLE investigations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  incident_id uuid NOT NULL,
  requested_by uuid REFERENCES users(id),
  state text NOT NULL DEFAULT 'QUEUED' CHECK (state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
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

CREATE UNIQUE INDEX one_active_investigation ON investigations(incident_id) WHERE state IN ('QUEUED','RUNNING');

CREATE TABLE conversations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  user_id uuid NOT NULL REFERENCES users(id),
  title text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id)
);

CREATE TABLE messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  conversation_id uuid NOT NULL,
  role text NOT NULL CHECK (role IN ('USER','ASSISTANT')),
  state text NOT NULL DEFAULT 'SUCCEEDED' CHECK (state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
  text text NOT NULL DEFAULT '',
  reply_to_id uuid,
  cancel_requested boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,conversation_id) REFERENCES conversations(environment_id,id),
  FOREIGN KEY (environment_id,reply_to_id) REFERENCES messages(environment_id,id)
);

CREATE TABLE tool_executions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  run_id uuid,
  message_id uuid,
  tool text NOT NULL,
  args_redacted jsonb NOT NULL,
  status text NOT NULL CHECK (status IN ('OK','EMPTY','ERROR','DENIED','TIMEOUT','TRUNCATED')),
  error_code text,
  started_at timestamptz NOT NULL,
  finished_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,run_id) REFERENCES investigations(environment_id,id),
  FOREIGN KEY (environment_id,message_id) REFERENCES messages(environment_id,id),
  CHECK ((run_id IS NULL) <> (message_id IS NULL))
);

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
  FOREIGN KEY (environment_id,tool_execution_id) REFERENCES tool_executions(environment_id,id)
);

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

CREATE UNIQUE INDEX one_active_policy ON policies(environment_id) WHERE active;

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
  status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPROVED','EXECUTING','SUCCEEDED','FAILED','UNKNOWN','REJECTED','EXPIRED','CANCELLED')),
  version integer NOT NULL DEFAULT 1,
  reconciled_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id),
  FOREIGN KEY (environment_id,resource_id) REFERENCES resources(environment_id,id),
  FOREIGN KEY(environment_id,policy_version) REFERENCES policies(environment_id,version)
);

CREATE UNIQUE INDEX active_action_incident_id ON action_proposals(incident_id) WHERE status IN ('PENDING','APPROVED','EXECUTING') OR (status='UNKNOWN' AND reconciled_at IS NULL);

CREATE UNIQUE INDEX active_action_resource_id ON action_proposals(resource_id) WHERE status IN ('PENDING','APPROVED','EXECUTING') OR (status='UNKNOWN' AND reconciled_at IS NULL);

CREATE TABLE approvals (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  proposal_id uuid NOT NULL UNIQUE,
  approver_id uuid NOT NULL REFERENCES users(id),
  decision text NOT NULL CHECK (decision IN ('APPROVE','REJECT')),
  reason text NOT NULL,
  payload_hash text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,proposal_id) REFERENCES action_proposals(environment_id,id)
);

CREATE TABLE action_executions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  proposal_id uuid NOT NULL UNIQUE,
  status text NOT NULL CHECK (status IN ('EXECUTING','SUCCEEDED','FAILED','UNKNOWN')),
  external_correlation_id text,
  started_at timestamptz NOT NULL,
  finished_at timestamptz,
  result jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,proposal_id) REFERENCES action_proposals(environment_id,id)
);

CREATE TABLE verifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  incident_id uuid NOT NULL,
  proposal_id uuid,
  profile text NOT NULL,
  state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING','RUNNING','PASSED','FAILED','INCONCLUSIVE')),
  checks jsonb NOT NULL DEFAULT '[]',
  finished_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,incident_id) REFERENCES incidents(environment_id,id),
  FOREIGN KEY (environment_id,proposal_id) REFERENCES action_proposals(environment_id,id)
);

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

CREATE TABLE audit_logs (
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
);

CREATE TABLE outbox_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid REFERENCES environments(id),
  job_type text NOT NULL,
  payload jsonb NOT NULL,
  idempotency_key text NOT NULL UNIQUE,
  state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING','SENDING','SENT','DEAD')),
  attempts integer NOT NULL DEFAULT 0,
  lease_until timestamptz,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE idempotency_records (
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
);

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

CREATE TABLE performance_runs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  target_id uuid NOT NULL,
  requester_id uuid NOT NULL REFERENCES users(id),
  config jsonb NOT NULL,
  config_hash text NOT NULL,
  policy_version integer NOT NULL,
  expires_at timestamptz NOT NULL,
  state text NOT NULL DEFAULT 'PENDING_APPROVAL' CHECK (state IN ('PENDING_APPROVAL','APPROVED','REJECTED','EXPIRED','CANCELLED','QUEUED','RUNNING','SUCCEEDED','FAILED','ABORTED')),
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

CREATE UNIQUE INDEX active_performance_env ON performance_runs(environment_id) WHERE state IN ('PENDING_APPROVAL','APPROVED','QUEUED','RUNNING');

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

CREATE TABLE security_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  integration_id uuid NOT NULL,
  provider_event_id text NOT NULL,
  observed_at timestamptz NOT NULL,
  classification text NOT NULL DEFAULT 'INCONCLUSIVE' CHECK (classification IN ('SUSPECTED','PROVIDER_CONFIRMED','BENIGN','INCONCLUSIVE')),
  synthetic boolean NOT NULL DEFAULT false,
  metadata jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (environment_id,id),
  FOREIGN KEY (environment_id,integration_id) REFERENCES integrations(environment_id,id),
  UNIQUE(integration_id,provider_event_id)
);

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

CREATE INDEX idx_incidents_query ON incidents(environment_id,status,created_at DESC);

CREATE INDEX idx_resources_query ON resources(environment_id,kind,namespace);

CREATE INDEX idx_incident_events_query ON incident_events(incident_id,created_at);

CREATE INDEX idx_investigations_query ON investigations(environment_id,state,created_at);

CREATE INDEX idx_evidence_query ON evidence(environment_id,observed_at);

CREATE INDEX idx_audit_logs_query ON audit_logs(workspace_id,created_at DESC);

CREATE INDEX idx_outbox_events_query ON outbox_events(state,next_attempt_at);

CREATE INDEX idx_analytics_snapshots_query ON analytics_snapshots(environment_id,kind,window_start);

CREATE INDEX idx_security_events_query ON security_events(environment_id,observed_at DESC);

-- Implement DB grants + application policy for audit/evidence immutability, self-approval, membership, status transitions, and retention.

CREATE TABLE jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  environment_id uuid NOT NULL REFERENCES environments(id),
  requested_by uuid REFERENCES users(id),
  kind text NOT NULL,
  state text NOT NULL DEFAULT 'QUEUED' CHECK(state IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
  result jsonb,
  error_code text,
  lease_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(environment_id,id)
);

COMMIT;
