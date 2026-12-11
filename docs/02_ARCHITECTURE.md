# System architecture

## 1. Context
```mermaid
flowchart LR
 U[DevOps / Approver / Viewer] -->|HTTPS| O[OpsPilot]
 A[Alertmanager] -->|Authenticated webhook| O
 O -->|Read only private API| K[Kubernetes]
 O -->|Bounded queries| M[Prometheus / Loki]
 O -->|Redacted evidence| L[LLM provider]
 O -. P1 read .-> C[AWS / Cloudflare / Redis / GitHub]
 O -. Approved sandbox restart .-> K
 O -. P1 approved bounded test .-> T[Registered sandbox workload]
```
OpsPilot is not in request path. Monitoring is pull-on-demand or scheduled summaries; alert ingestion is push. Independent failure domains, no synchronous LLM call in alert handler.

## 2. Container/runtime view
```mermaid
flowchart TD
 B[Browser] -->|Same origin HTTPS| API[FastAPI]
 API --> DB[(PostgreSQL)]
 API --> S[Credential service / secret references]
 DB --> R[Outbox relay]
 R --> Q[(Redis broker)]
 Q --> I[Investigation worker]
 Q --> E[Action executor]
 Q --> P[Performance runner controller P1]
 Q --> D[Discovery / verification worker]
 I --> DB
 E --> DB
 D --> DB
 P --> DB
 I --> RO[Read-only connectors]
 D --> RO
 I --> L[LLM adapter]
 E --> RW[Restricted K8s sandbox identity]
 P --> J[Isolated k6 job]
 RO --> X[Private target APIs]
 RW --> X
 J --> T[Registered sandbox only]
```
Runtime boundaries matter more than source repository boundaries. `api` may resolve test connection using read identity only; `investigation`/`discovery` have read-only connector access; `executor` has a narrowly restricted Kubernetes identity and no LLM key; `performance` gets a separate test network allowlist and no remediation or provider credentials. Broker task messages carry IDs, not credentials or raw action payload. API, relay, workers use distinct DB users/permissions where feasible; app-level authorization mandatory independent of DB. Agent and action executor cannot publish to each other's privileged queues; use separate broker credentials/ACL or queues on separate Redis instances where necessary, DB authoritative checks regardless.

## 3. Modules and contracts
API router → service → repository (transaction) → SQLAlchemy. Cross-module calls through typed service interface; no direct foreign module route handlers. `integrations` owns credentials metadata and capability registry; `resources` owns discovery/mapping; `incidents` owns lifecycle; `agent` produces structured hypotheses not writes; `actions` owns proposal/approval/policy; `executor` revalidates and acts; `verification` reads; `analytics` reads; `performance` owns approved run profiles; `security_events` owns defensive events. Every module carries `ScopeContext(user_id, workspace_id, environment_id, permissions)` resolved server-side. Jobs reload scope and actor grant before execution; system-initiated alert runs bind to integration and system policy. Use `CorrelationContext(request_id, job_id, trace_id)`.

## 4. Onboarding sequence
```mermaid
sequenceDiagram
 actor Admin
 participant API
 participant DB
 participant Connector
 participant Target
 Admin->>API: Create project/environment + connector config, secret ref
 API->>DB: Persist scoped integration (PENDING)
 Admin->>API: Test integration
 API->>Connector: validated endpoint, scoped secret reference
 Connector->>Target: TLS/auth/capability check
 Target-->>Connector: response / denied / timeout
 Connector-->>API: redacted health & capabilities
 API->>DB: status + last_checked_at
 Admin->>API: Discover resources, confirm mappings
 API->>DB: job + outbox
 Note over API,DB: Worker reloads grants and queries allowed namespaces
```
## 5. Incident & action sequence
```mermaid
sequenceDiagram
 participant AM as Alertmanager
 participant API
 participant DB
 participant W as Agent worker
 participant T as Read tools
 actor O as Operator
 actor A as Approver
 participant E as Executor
 AM->>API: firing/resolved
 API->>DB: validate, dedup, incident + outbox transaction
 API-->>AM: 202
 W->>DB: claim investigation
 W->>T: bounded read queries
 T-->>W: evidence / error / empty
 W->>DB: evidence + validated RCA + terminal state
 O->>API: submit immutable proposal
 A->>API: approve with version and reason
 API->>DB: decision + outbox atomic
 E->>DB: claim, recheck policy/expiry/identity
 E->>T: read current target state
 E->>E: execute only allowed patch with preconditions
 E->>DB: result or UNKNOWN; enqueue verification if success
 Note over DB: Verification uses read identity; report and operator closure
```
## 6. State machines (canonical uppercase states)
```mermaid
stateDiagram-v2
 [*] --> OPEN
 OPEN --> INVESTIGATING
 OPEN --> CLOSED: false positive/cancel
 INVESTIGATING --> TRIAGED: result or partial
 INVESTIGATING --> OPEN: failed/cancelled
 TRIAGED --> INVESTIGATING
 TRIAGED --> WAITING_APPROVAL
 TRIAGED --> VERIFYING: manual verification
 TRIAGED --> CLOSED: false positive/cancel
 WAITING_APPROVAL --> REMEDIATING: approved and claimed
 WAITING_APPROVAL --> TRIAGED: rejected/expired/cancel/denied
 REMEDIATING --> VERIFYING: write accepted
 REMEDIATING --> TRIAGED: failed/unknown
 VERIFYING --> RESOLVED: passed
 VERIFYING --> TRIAGED: failed/inconclusive
 RESOLVED --> OPEN: recurrence before closure
 RESOLVED --> CLOSED
```
- Investigation: QUEUED → RUNNING → SUCCEEDED/FAILED/CANCELLED. SUCCEEDED may be INCONCLUSIVE in RCA. Only one active run per incident; CAS on transitions.
- Integration: PENDING → CONNECTED/DEGRADED/DISCONNECTED → REVOKED (terminal; new integration for re-enrollment). Recover between three non-terminal health states.
- Action: PENDING → APPROVED/REJECTED/EXPIRED/CANCELLED; APPROVED → EXECUTING/EXPIRED/CANCELLED/FAILED; EXECUTING → SUCCEEDED/FAILED/UNKNOWN. Unknown must be reconciled before new action; append reconciliation event, no automatic write retry.
- Verification: PENDING → RUNNING → PASSED/FAILED/INCONCLUSIVE.
- Performance: PENDING_APPROVAL → APPROVED/REJECTED/EXPIRED/CANCELLED → QUEUED (approved only) → RUNNING → SUCCEEDED/FAILED/CANCELLED/ABORTED. SUCCEEDED means finished, SLO result separate PASS/FAIL/INCONCLUSIVE. APPROVED/QUEUED may expire/cancel before run; cancellation during RUNNING is request until stopped.
- Security classification: SUSPECTED / PROVIDER_CONFIRMED / BENIGN / INCONCLUSIVE; update by authorized reviewer with audit and evidence. Severity separate.

## 7. Reliability and data flow
In one DB transaction persist state/event/outbox. Relay uses FOR UPDATE SKIP LOCKED or leases; mark sent only after publish acknowledgement, may duplicate. Consumer checks durable job identity and state; leases/heartbeats and max attempts; watchdog detects stale RUNNING. Safe read retries bounded; write with ambiguity goes UNKNOWN. Use unique partial indexes + row locks for in-flight actions/jobs. Poll UI with backoff; no request depends on live WebSocket. Evidence redacted, hashed after redaction, limited size; persist metadata not full data lake. Audit cannot be changed via app. Retention worker deletes only eligible records with audit and active references protected; backup before destructive migrations.

## 8. Deployment boundaries
Local Compose core (API/web/DB/Redis/workers), k3d demo and monitoring reachable via explicit private bridge or run entire stack via Helm; prefer full Helm for end-to-end integration to avoid localhost/container DNS confusion. AWS P1 optional single-region VPC; no production mutation. Separate namespaces `opspilot`, `monitoring`, `demo-a`, `demo-b`; separate SA roles and network policy. See deployment doc.
