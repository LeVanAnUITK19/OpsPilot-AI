# PostgreSQL design

Reference DDL: `../contracts/schema.sql`. Translate to versioned Alembic migrations and integration-test actual PostgreSQL. No application schema has been deployed. UUID primary keys generated in DB or application; timestamps timestamptz UTC. State strings use CHECKs; service layer enforces transitions, transaction locks and version compare-and-swap. JSONB for provider-specific configuration/structured results only, validated against Pydantic models. No raw secrets in config JSON. All scoped objects have environment_id; child relations use composite FKs `(environment_id, id)` where applicable. Environment's workspace derived through project; query via membership and explicit env grant (Admin scope all env in own workspace). Never trust client-supplied workspace or scope. Database RLS optional defense-in-depth ADR; not a substitute for application scope or composite constraints. All writes to scope tables must also validate actor membership. No hard deletes for operational history, use disable/revoke/archive. Retention jobs operate with controlled identity and audit.

```mermaid
erDiagram
 USERS ||--o{ SESSIONS : owns
 USERS ||--o{ WORKSPACE_MEMBERS : joins
 WORKSPACES ||--o{ WORKSPACE_MEMBERS : contains
 WORKSPACES ||--o{ PROJECTS : owns
 PROJECTS ||--o{ ENVIRONMENTS : contains
 ENVIRONMENTS ||--o{ ENVIRONMENT_GRANTS : authorizes
 ENVIRONMENTS ||--o{ INTEGRATIONS : connects
 INTEGRATIONS ||--o{ INTEGRATION_CREDENTIALS : references
 ENVIRONMENTS ||--o{ RESOURCES : discovers
 RESOURCES ||--o{ SERVICE_MAPPINGS : maps
 ENVIRONMENTS ||--o{ INCIDENTS : records
 INCIDENTS ||--o{ ALERTS : aggregates
 INCIDENTS ||--o{ INCIDENT_EVENTS : records
 INCIDENTS ||--o{ INVESTIGATIONS : triggers
 INVESTIGATIONS ||--o{ TOOL_EXECUTIONS : calls
 TOOL_EXECUTIONS ||--o{ EVIDENCE : yields
 INVESTIGATIONS ||--o{ RCA_RESULTS : concludes
 ENVIRONMENTS ||--o{ CONVERSATIONS : contains
 CONVERSATIONS ||--o{ MESSAGES : contains
 INCIDENTS ||--o{ ACTION_PROPOSALS : proposes
 ACTION_PROPOSALS ||--o| APPROVALS : decided
 ACTION_PROPOSALS ||--o| ACTION_EXECUTIONS : executes
 INCIDENTS ||--o{ VERIFICATIONS : verifies
 ENVIRONMENTS ||--o{ TEST_TARGETS : permits
 TEST_TARGETS ||--o{ PERFORMANCE_RUNS : tests
 PERFORMANCE_RUNS ||--o| PERFORMANCE_DECISIONS : decided
 ENVIRONMENTS ||--o{ SECURITY_EVENTS : observes
```
## Data dictionary
| Table | Key / fields and semantics | Integrity / access |
|---|---|---|
| users | id, email normalized, password_hash, active | unique lower email; no hash in API |
| sessions | token_hash, user_id, expires_at, revoked_at | opaque random token; hash only; CSRF hash |
| workspaces, workspace_members | name, user_id, role, can_approve | unique membership; admin grant independent of user role |
| projects, environments | name, stage, version | unique names per parent, env stage SANDBOX/DEV/STAGING/PRODUCTION |
| environment_grants | env/user, workspace consistency via service | nonadmin requires explicit scope; revoke removes access |
| integrations | kind, endpoint, config, capabilities, state, checked_at | env scoped; secret refs separate; config validated, no secrets |
| integration_credentials | integration_id, secret_ref, version, active | one active reference; encrypted secret external to DB metadata |
| resources | integration_id, external_uid, namespace, kind, name, labels, last_seen | unique env+integration+UID; missing flagged stale |
| service_mappings | resource_id, source integration_id, selectors, verified_at | per resource/source unique; validated label allowlist |
| incidents | title, severity, status, resource_id optional, range, version | state CAS; closed immutable |
| alerts | fingerprint, episode start, last event time, count/status, incident_id optional | unique integration/fingerprint/episode; resolved-only episode allowed |
| incident_events | incident_id, actor, event_type, payload | append-only timeline |
| investigations | incident_id, requested_by nullable for webhook, state, budget, lease, cancel | partial unique active; durable retries |
| conversations/messages | env, user, role, status, text, request ID | only owner or explicitly authorized role; message job state |
| tool_executions | run_id XOR message_id, tool, args_redacted, status, error, time | scoped FK; sanitized |
| evidence | tool_execution_id, source, observed_at, summary, content, content_hash, flags | immutable; supporting evidence ID validation |
| rca_results | run_id, revision, output | unique revision; JSON schema, references verified server-side |
| policies | env, version, config, active | single active per env, fail closed if missing |
| action_proposals | incident, proposer, resource, action, payload/hash, expected state, policy version, expiry, status/version | partial unique active by incident/target; UNKNOWN blocks until reconciled |
| approvals | proposal, approver, decision, reason, hash | unique proposal; self-approval prevented in transaction, trigger recommended |
| action_executions | proposal, status, external correlation, started/finished, result | unique proposal; UNKNOWN requires reconciliation |
| verifications | incident, optional proposal, profile, state, checks | scoped; PASSED requires all required evidence |
| incident_reports | incident, revision, markdown/json, generated_at | immutable revisions; no secret |
| audit_logs | workspace/env nullable for auth, actor, operation, resource, result, request ID | append only, restricted retention identity |
| jobs | env, requester, kind, state, result, lease | generic discovery job status, durable polling |
| outbox_events | job_type, payload IDs, idempotency_key, attempts, lease, status | at least once; retry/reconcile |
| idempotency_records | actor, scope_key, route, key, request_hash, response | unique tuple; retain default 24h after terminal |
| test_targets (P1) | env, canonical origin/path template, allowlist ref, verified_until, active | only sandbox private targets; validate at runtime |
| performance_runs (P1) | target, requester, config/hash, policy version, expiry, state, result, SLO | immutable config after submit; one active env run; results bounded |
| performance_decisions (P1) | run, approver, decision, reason, hash | unique run; no self-approval; expiry checked |
| analytics_snapshots (P1) | env, integration, kind, window, summary, observed_at | aggregated metrics only, scope and provenance |
| security_events (P1) | integration, provider ID, observed_at, classification, metadata | unique per integration/provider event; synthetic source marked |
| runbooks (P1) | env, title, revision, redacted text, checksum | optional RAG chunk migration separate ADR |

## Transaction recipes
1. Alert ingest locks episode/upserts, compares event time; create incident only if firing with no active episode incident, append event and outbox atomically. Resolve never creates incident alone. Recurrence with new startsAt creates new episode; closed historical incident not reopened.
2. Investigation create validates membership/status, locks incident, unique active run, inserts outbox, sets INVESTIGATING. CAS job claim, store terminal and incident transition together. No long external calls within DB transaction.
3. Approve locks proposal + incident, revalidates actor distinct, hash/policy/expiry, one decision, enqueue. Executor claim locks proposal, sets EXECUTING then external write outside tx; reconcile if crash after write; no automatic retry. Cooldown check previous successful/unknown execution under target lock. Reconciliation event with evidence can unblock target only after human decision; no direct editing history.
4. Performance approve identical independent decision pattern; controller claims only approved config, checks target expiry/stage/network, starts isolated runner. Persist runner ID; watchdog and cancellation reconcile runner status before allowing another run.
5. DB indexes env/status/created_at, alert episode unique, resource UID, run state, outbox next attempt. Keyset pagination `(created_at,id)` or page/size baseline API (page/size used, stable ordering). Query explain on realistic demo data before extra indexes.

## Migration and retention
M0 auth/core schema foundation, M1 tenancy, M2 integration/resource, M3 incident/audit/outbox, M4 agent/chat, M5 action/report, M6 analytics, M7 performance, M8 security/runbooks. Additive migrations preferred; test downgrade only if safe, otherwise forward fix and backup. Store evidence refs in structured output and prevent deletion while referenced by retained report/active incident; retention policy supersedes nominal TTL in those cases. Never rely on cascading delete to remove audit. Full restore drill on fresh DB before release.
