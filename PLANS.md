# Implementation tracker

Update state only with evidence: NOT_STARTED / IN_PROGRESS / BLOCKED / VERIFIED. A mock or generated file alone is not verification.

| Milestone | Scope | State | Evidence |
|---|---|---|---|
| M0 | Foundation, Compose, CI, contracts | VERIFIED | Local checks and Compose smoke passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48752081273) passed all four jobs. |
| M1 | Identity, project, environment, RBAC | VERIFIED | TC-01, TC-02 and TC-33 through TC-35 passed locally. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48759588424) passed all four jobs. |
| M2 | Integrations, discovery, mappings | VERIFIED | E2E-02 passed against a disposable K3s, Prometheus and Loki stack. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48788787127) passed all five jobs. |
| M3 | Incidents, alerts, dashboard | VERIFIED | Local Alertmanager and broker-outage integration passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48794613126) passed all five jobs, including the live provider dashboard and Playwright. |
| M4 | Agent, evidence, ChatOps | VERIFIED | Isolated queue and scope tests passed locally. [Provider CI](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48799693481/job/150034096424) verified Kubernetes, Prometheus and Loki evidence, RCA citations and ChatOps isolation. |
| M5 | Approval, restart, verification, local Helm, R1 gates | VERIFIED | Isolated Helm and approved Kubernetes restart passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48819047017) passed all five jobs. |
| M6 | Cache/CDN analytics | VERIFIED | Isolated Redis and CDN fixture passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48825539239) passed all five jobs. Live Cloudflare zone verification pending. |
| M7 | Performance Lab + scaling | VERIFIED | Isolated k6, cancellation, comparisons and HPA status passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48917950820) passed all five jobs. |
| M8 | Security Center, read-only AWS/GitHub and runbooks | VERIFIED | Isolated E2E-23 and E2E-26 passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48921721425) passed all five jobs. Live provider access remains pending. |
| M9 | Local release rehearsal, benchmark, portfolio | VERIFIED | [Isolated release rehearsal](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48939091186/job/150519452034) and [portfolio](docs/PORTFOLIO.md). |

Per task record: branch, FR IDs, files changed, migrations, exact test commands and outcome, security checks, unresolved limitations, next task. Do not update status to VERIFIED without actual passing evidence.

## M0 Project Foundation

**Branch** `chore/project-initialization`, based on `origin/main` at `1aeeb61`.

M0 follows the foundation gates in `docs/12_IMPLEMENTATION.md` and the health portion of NFR07. `contracts/traceability.csv` assigns functional requirements starting at M1. The v2.0 baseline supersedes the earlier roadmap in the original repository README. The database foundation consists of the Alembic environment and reversible `0001_foundation` revision. Identity and tenancy DDL will be introduced with M1.

### Acceptance mapping

- **Repository and baseline.** `apps/backend`, `apps/web`, `deploy/compose` and `.github/workflows`. Imported `AGENTS.md`, `CONTRIBUTING.md`, `VERIFICATION.md`, and the versioned documents, contracts, prompts, examples and brand assets from the v2.0 pack.
- **Backend, DB and broker.** FastAPI process liveness, PostgreSQL `SELECT 1` and Redis `PING` in readiness, bounded checks, migration job and persistent PostgreSQL data. Health response tests in `apps/backend/tests/test_health.py` validate against the approved OpenAPI schemas.
- **Frontend foundation.** React, TypeScript, Vite, Tailwind mappings, shadcn-style UI base, Lucide, responsive shell and light/dark themes. Vitest covers healthy, partial and unknown responses. Playwright exercises layout, keyboard navigation, theme persistence and real health responses.
- **CI and local operation.** `deploy/compose`, `tests/smoke`, `Makefile`, `.env.example`, and `.github/workflows/ci.yml`. CI checks backend, web, real Compose and browser integration, and repository and image security before merge.

### Verification on 2026-12-11

- `uv run --locked ruff format --check . ../../tests/smoke`, `uv run --locked ruff check . ../../tests/smoke`, and `uv run --locked mypy src migrations tests` passed. Ruff checked formatting of 11 files and mypy checked 10 source files.
- `uv run --locked pytest -p no:cacheprovider` passed 6 tests, including PostgreSQL failure, Redis failure, timeout and missing Redis acknowledgement.
- `uv run --locked openapi-spec-validator ../../contracts/openapi.yaml` passed. Offline `uv run --locked alembic upgrade head --sql` and `uv run --locked alembic downgrade 0001_foundation:base --sql` emitted the expected version table, insert and delete SQL.
- `npm run format:check`, `npm run lint`, `npm run typecheck`, `npm test` (3 tests) and `npm run build` passed on portable Node 22.22.2.
- `actionlint -color=false` and `docker compose -f deploy/compose/compose.yml config --quiet` passed.
- `uv run --locked pip-audit --disable-pip --no-deps --require-hashes -r <exported-lockfile>` reported no known vulnerabilities. `npm audit --audit-level=high` found zero vulnerabilities.
- In local Docker Compose project `opspilot-m0-verify`, `docker compose build --pull api web postgres` passed. `docker compose run --rm migrate`, `docker compose run --rm migrate alembic current --check-heads`, and `docker compose run --rm migrate alembic downgrade base` passed on a fresh PostgreSQL database. `docker compose up --no-build --wait --wait-timeout 90` reapplied `0001_foundation` and brought the stack up healthy.
- `python3 tests/smoke/health.py --base-url http://127.0.0.1:18080` returned HTTP 200 from both endpoints. For each of Redis and PostgreSQL, `docker compose stop <service>` followed by the smoke command with `--unavailable` returned live 200 and ready 503. `docker compose up -d --wait <service>` and the stack wait restored both endpoints to 200. `docker compose down --volumes --remove-orphans` removed the disposable project's containers, volumes and networks.
- GitHub Actions passed Backend checks, Web checks, Compose smoke and browser tests, and Repository and image scans on commit `2f6db6b`. `npm run test:e2e` passed 2 Playwright tests on GitHub. Desktop and mobile screenshots are in the browser results artifact. The Windows browser repeat lost access to the WSL test port between sessions, so the browser acceptance evidence comes from the runner. The local Trivy filesystem scan timed out on the mounted Windows checkout. The hosted Trivy job passed its secret scan, critical misconfiguration scan and critical vulnerability scan of all four runtime images. [Workflow run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48752081273)
- The first CI run exposed a syntax error in the smoke script and critical findings in the old Nginx image. Follow-up checks found a mobile keyboard focus issue and critical findings in the original PostgreSQL image. The smoke script now has lint coverage. The mobile drawer restores focus when dismissed and focuses the destination when navigating. The web uses upstream Nginx Unprivileged `1.30.9-alpine-slim`. PostgreSQL uses pinned Alpine `su-exec` for the stock entrypoint's user switch and removes the bundled `gosu` binary from the final filesystem.

### Security and next milestone

The web port binds to localhost. PostgreSQL and Redis stay on the private data network. The app containers use unprivileged users and the web and API filesystems are read-only. The health API omits dependency details and returns a request ID. The workflow uses read-only GitHub permissions, pinned actions and images, and dedicated disposable local credentials. M0 shares the local database role between API and Alembic. Redis uses the isolated local network without application-level authentication. GitHub Actions is configured for PRs to `main`. The `main` ruleset does not currently require the four jobs. No cloud resources are provisioned.

Next milestone is M1, covering identity, sessions, workspace/project/environment management and scoped RBAC.

## M1 Identity and tenancy

**Branch** `feature/auth-session`, stacked on verified M0 at `1942aee` because M0 has not been merged to `main`.

- FR-01 / TC-01 covers Argon2id, login throttling, opaque cookie sessions, CSRF and session revocation in `apps/backend/src/opspilot/modules/identity` and the web sign-in flow. The server issues independent session-bound CSRF tokens so a refresh in one browser tab leaves other tabs on the same session usable.
- FR-02 / TC-02, FR-33 / TC-33, FR-34 / TC-34 and FR-35 / TC-35 cover scoped queries, first-workspace bootstrap, contracted project/environment list and creation, account administration and grants. Migration `0002_identity` follows the seven tables in `contracts/schema.sql`. The OpenAPI contract defines the supported routes.
- `tests/smoke/identity.py` exercises two sandbox environments with two operators and two approvers, plus denial of access to a fixture in a different workspace. GitHub Actions runs it against the real Compose stack and runs Playwright for desktop, mobile and the administrator-to-viewer flow.

### Verification on 2026-12-11

- `uv run --locked ruff format --check . ../../tests/smoke`, `uv run --locked ruff check . ../../tests/smoke`, `uv run --locked mypy src migrations tests`, `uv run --locked pytest -p no:cacheprovider` (9 tests), and `uv run --locked openapi-spec-validator ../../contracts/openapi.yaml` passed locally.
- `npm run generate:api -- --check`, `npm run format:check`, `npm run lint`, `npm run typecheck`, `npm test` (3 tests), `npm run build`, and `npm audit --audit-level=high` passed locally. The OpenAPI generator requires TypeScript 5.x, so the web toolchain uses 5.9.3. `actionlint -color=false` and `docker compose -f deploy/compose/compose.yml config --quiet` also passed.
- Local Docker Compose reached Alembic `0002_identity`. `docker compose run --rm migrate alembic downgrade 0001_foundation`, the repeat upgrade and `docker compose run --rm migrate alembic check` passed on PostgreSQL. Both health endpoints returned 200. The first workspace bootstrap succeeded and a repeat bootstrap was refused.
- `python3 tests/smoke/identity.py` passed TC-01, TC-02 and TC-33 through TC-35 on local Compose after loading `tests/fixtures/m1_foreign_scope.sql`. The API returned 404 for an actual foreign workspace/project/environment, limited four member accounts to their own sandboxes, returned 403 for unauthorized in-scope writes, and enforced grant/session revocation on the next request. Teardown removed the disposable test project's containers, networks and PostgreSQL volume.
- `uv run --locked pip-audit --disable-pip --require-hashes -r <exported-lockfile>` reported no known vulnerabilities. Hosted CI passed on implementation commit `568304a`, including `npm run test:e2e` (3 Playwright tests), the identity smoke scenarios, migration and dependency recovery, all dependency audits, and Trivy secret, misconfiguration and critical image scans. [Workflow run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48759588424)

### Security and scope

Session tokens and the CSRF seed are stored as hashes. The session cookie is HttpOnly and SameSite=Lax, with Secure on HTTPS. Redis counts sign-in attempts. PostgreSQL remains authoritative for session revocation, membership and grants. The API rechecks workspace scope and role on each protected request. M1 exposes the v2.0 project/environment list and create routes and handles production as a read-only operational stage. Account and tenancy tables would be removed by a downgrade below `0002_identity`.

## M2 Connector registry, discovery and mapping

**Branch** `feature/connector-registry`, stacked on verified M1 at `9b71b0f` because the foundation branches have yet to merge to `main`.

- FR-03 / FR-36 / FR-38 / FR-39. Read-only provider adapters, policy-bound configuration, separate connection checks, rotate-after-verification and revoke, audit metadata and periodic checks. Credential references stay server-side. The worker uses exact private origin/CIDR approval, validates all resolved addresses, pins the connection, checks TLS, and rejects redirects. HTTP requires explicit local approval and carries no bearer credential.
- FR-04 / FR-31 / FR-37. PostgreSQL-backed discovery jobs bind the environment, actor and connector version and deduplicate `Idempotency-Key`. Kubernetes inventory uses UID and namespaced pages. A completed discovery can mark missing resources stale and invalidate their mappings. Prometheus and Loki mappings use exact selectors and require observed matching series for verification.
- Migration `0003_connectors` adds the approved connector, credential, resource and mapping tables and the shared v2.0 job, idempotency and audit tables needed by M2. The OpenAPI and reference DDL remain the contract sources. Alertmanager ingest stays in M3.
- The web uses generated contract types for environment-scoped Integrations and Resources pages. `tests/smoke/provider-stack.sh` provisions the three real local providers on a disposable Docker network and exercises configuration, TLS and authorization, discovery, rotation, freshness and mappings.

### Verification on 2026-12-11

- Local Ruff formatting and lint checks, `mypy src migrations tests` (34 source files), `pytest -p no:cacheprovider` (13 tests), and `openapi-spec-validator ../../contracts/openapi.yaml` passed. Unit tests cover allowlist binding, DNS pinning, provider scope validation and selector quoting.
- `npm run generate:api -- --check`, `npm run format:check`, `npm run lint`, `npm run typecheck`, `npm test` (3 tests), `npm run build`, `actionlint -color=false` and `git diff --check` passed locally.
- `bash tests/smoke/provider-stack.sh` passed on GitHub Actions at `2b95035`. The fixture verified TLS rejection with a wrong CA and success with the pinned cluster CA, scoped authentication and telemetry, empty telemetry reported as degraded, Kubernetes discovery by UID, idempotency, cross-environment denial, confirmed mappings, scheduled health refresh, stale resources, credential rotation and revocation. The run also passed `docker compose run --rm migrate alembic check`, the migration downgrade and re-upgrade, Compose readiness recovery, M1 smoke, Playwright, dependency audits and Trivy. [Workflow run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48788787127)
- Early runs exposed two failures. Compose now builds the API image once and reuses it for migration and worker processes. Migration `0003_connectors` now creates the canonical `jobs` table, and CI compares the migrated database with the SQLAlchemy models.

### Security and scope

Operator-managed policy is required for private provider access. Kubernetes uses a namespaced service account with list-only permissions in the test fixture. Prometheus checks the fixed `up` metric and Loki checks series labels through the policy-bound tenant. Resource health is Unknown when no health signal is implemented or available. Provider verification was performed in isolated test infrastructure. A production cluster and external telemetry endpoints were outside this verification.

The branch remains available for review before merge. M3 covers Alertmanager ingestion, incident lifecycle and the dashboard.

## M3 Alertmanager, incident lifecycle and dashboard

**Branch** `feature/alert-ingestion`, stacked on verified M2 at `83ca612` because M0–M2 are still outside `main`.

- FR-06 / FR-07. The webhook and connector modules validate scoped bearer credentials, permitted namespaces and bounded alert batches. A PostgreSQL transaction commits episodes, incidents, timeline events, relay jobs and outbox rows before returning HTTP 202. A separate relay retries delivery to Redis and revalidates scope. Alert resolution records timeline evidence and leaves incident closure to the operator.
- FR-08 / FR-09 / FR-23 / FR-25. The incident module and UI support scoped creation with idempotency, filtered paging, details and timeline, versioned edits and closure, and read-only Admin audit. The audit and timeline omit bearer tokens, raw webhook annotations and raw labels.
- FR-05. The Overview API and UI report scoped inventory health and incidents. The Prometheus reader requires verified, unambiguous mappings and uses bounded queries with an optional fixed recording-rule profile for CPU, memory, error rate and latency. Missing and stale values remain distinct from zero.
- Migration `0004_incidents` adds `incidents`, `alerts`, `incident_events`, `outbox_events` and their indexes from the reference schema. The upgrade can be verified against the ORM with `alembic check`. A downgrade removes M3 histories and queued events, so use it only with disposable data or an approved recovery plan.

### Verification on 2026-12-11

- `bash tests/smoke/incident-stack.sh` passed locally in WSL after aligning the timeline ORM foreign key with the migration. A real Alertmanager forwarded a synthetic alert. Duplicate/concurrent delivery, wrong credentials, stale events, resolved-first delivery, role denial, idempotency, closure and audit passed. PostgreSQL accepted a webhook with Redis stopped, and the relay published the pending event after Redis recovered.
- `ruff format --check . ../../tests/smoke`, `ruff check . ../../tests/smoke`, `mypy src migrations tests` (44 source files), `pytest -p no:cacheprovider` (13 tests) and `openapi-spec-validator ../../contracts/openapi.yaml` passed locally. The frontend passed `npm run generate:api -- --check`, `npm run format:check`, `npm run lint`, `npm run typecheck`, `npm test` (3 tests) and `npm run build`. `actionlint -color=false` and `git diff --check` passed.
- On implementation commit `d2591a7`, hosted CI passed PostgreSQL upgrade, downgrade and metadata checks, dependency recovery, incident smoke, `npm run test:e2e` (4 Playwright tests), provider regression, dependency audits and Trivy. The provider job verified real Prometheus up/down samples and an instrumented memory value while an absent latency series remained null. The incident browser flow covered opening an incident, seeing it on the dashboard, closing it and finding the audit entry. [Workflow run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48794613126)
- A local repeat exposed an intermittent timeline ordering failure. Event timestamps now advance under the incident row lock, including when the runtime clock repeats or moves backward. The isolated smoke passed again after the ordering change.

### Scope

The test receivers and data sources run on private disposable networks. Recordings and sample values depend on the scope's real instrumentation. Exhausted relay retries leave a durable `DEAD` row and a failed job in PostgreSQL. M4 supplies investigation triggers and consumers for the relay events.

## M4 Investigation, evidence, RCA and ChatOps

**Branch** `feature/agent-investigation`, stacked on verified M3 at `1e44f41` while the foundation branches remain outside `main`.

- FR-10 / FR-14 / FR-26. Investigation and ChatOps requests commit PostgreSQL jobs and outbox events before HTTP 202. The relay publishes IDs to Redis. The worker claims authorized leases from PostgreSQL, checkpoints progress, and rechecks grants and cancellation at each read and before persistence. LangGraph runs planning, collection and assessment with fixed upper budgets. A stale lease ends the job and retains committed evidence.
- FR-11 / FR-12 / FR-13. The Kubernetes adapter validates object UID and namespace before using pod status, UID-bound events or bounded pod logs. Prometheus and Loki use fixed templates and exactly one verified source per resource. Log evidence records timestamps and event categories from an allowlist.
- FR-15 / FR-16. Each tool attempt records scope, template, time and status. Evidence stores bounded structured data and its SHA-256 digest. RCA assertions require usable evidence from the same run or assistant reply. Invalid output gets one repair attempt before an inconclusive assessment.
- FR-17. ChatOps conversations belong to one owner and environment. Questions can target an explicitly selected discovered resource. Assistant replies poll a durable job and link to owner-scoped evidence.
- Migration `0005_agents` adds six tables and canonical indexes from `contracts/schema.sql`. Downgrading to `0004_incidents` drops investigation and chat history. PostgreSQL migrations and metadata checks passed in a disposable local stack.

### Verification on 2026-12-11

- Local `ruff check . ../../tests/smoke`, `mypy src migrations tests` and `pytest -p no:cacheprovider` passed (17 tests). Tests covered scope-bound Prometheus templates, evidence size and hash, corroboration requirements and rejection of a forged evidence reference after one repair attempt.
- Local `bash tests/smoke/incident-stack.sh` passed with PostgreSQL, Redis and Alertmanager in a disposable Compose project. It verified duplicate requests, queued cancellation, revoked environment grants, stale leases, command refusal and inconclusive assessments when telemetry is missing.
- Local `alembic current --check-heads`, `alembic check`, `alembic downgrade 0004_incidents`, `alembic upgrade head` and a second `alembic check` passed against PostgreSQL in the isolated migration project. Both health checks returned HTTP 200.
- `npm run generate:api -- --check`, `npm run format:check`, `npm run typecheck`, `npm run lint`, `npm test` (3 tests), `npm run build`, `openapi-spec-validator ../../contracts/openapi.yaml` and `actionlint -color=false` passed locally.
- On commit `0d79514`, hosted `bash tests/smoke/provider-stack.sh` passed with actual Kubernetes resource, event and pod log reads, Prometheus range samples, and Loki stream data. The suite uses synthetic log text to verify redaction, SHA-256 integrity, RCA evidence ownership and ChatOps isolation. [Provider CI](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48799693481/job/150034096424)

### Scope

The local deterministic assessment provider operates without an external model API or off-host tracing. Investigation is operator-triggered. Policy-driven auto-investigation needs an active policy. Changes to workloads and approvals belong to later milestones.

## M5 Sandbox remediation, recovery verification and Helm

**Branch** `feature/remediation-approval`, stacked on verified M4 at `ac80eca` because M4 is still outside `main`.

- FR-18 / FR-19. Operators submit a versioned proposal with incident-scoped evidence, expected outcome and a verification profile. The API locks the policy and target identity into the hashed payload. The independent decision validates workspace and environment grants, hash, version and expiry.
- FR-20 / FR-21. A dedicated executor claims durable jobs once and checks policy, actor grants, cooldown and target UID/resourceVersion. It can patch only the restart correlation annotation. Transport ambiguity and an expired execution lease become UNKNOWN. A separate human reconciliation records live observations without rewriting the historical outcome.
- FR-22 / FR-24. A read-only worker checks the approved rollout and symptom profile over three windows. A retry after a confirmed restart stays bound to its rollout and approved profile. The UI presents verification, and incident reports export versioned Markdown and JSON with timestamped, redacted evidence and action history. Verified incidents remain available for operator closure.
- Migration `0006_remediation` adds the six canonical M5 tables and constraints. The local Helm chart defines the web/API, migration Job, PostgreSQL PVC, Redis, separate runtimes and default-deny NetworkPolicies. The executor is opt-in and its credentials mount only in that runtime.

### Verification on 2026-12-11

- Local Ruff formatting and lint, `mypy src migrations tests` (65 source files), and `pytest -p no:cacheprovider` (20 tests) passed. Unit tests covered wrong UID, GitOps exclusion, deployment readiness and an ambiguous transport failure after one fixed patch attempt.
- Local OpenAPI validation, generated client check, Prettier, TypeScript, ESLint, `npm test` (3 tests), Vite build, `actionlint -color=false` and Helm lint passed.
- On `ceb7dd7`, GitHub Actions passed backend, web, migration/Compose/Playwright and security scans. The provider job passed approval, denial on a changed resourceVersion, a real Kubernetes restart, three readiness windows, missing HTTP telemetry, cooldown and report export. Helm then failed because the fresh k3d cluster had no kubeconfig at the supplied path. The script now explicitly exports its isolated cluster credentials before calling Helm. [First run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48804180336)
- The local retry reached the Helm release and identified two fixture setup failures. The storage helper now uses the already loaded, pinned BusyBox image, and the PostgreSQL Secret stores the generated password without a trailing newline. The synthetic HTTP symptom test passed locally against real Prometheus, kept the incident Triaged and preserved the readiness evidence.
- The next local diagnostic run bound the PVC and started PostgreSQL. Kubernetes service links populated `POSTGRES_PORT` with a URL, which failed the application's typed settings during migration. The chart now disables service link injection and uses DNS for service discovery.
- Local `bash tests/smoke/provider-stack.sh --helm-only` passed in WSL with a fresh k3d cluster. It installed the chart, served the web and database-backed API readiness, verified Alembic head `0006_remediation`, denied a direct web-to-PostgreSQL connection, uninstalled the release and deleted the test cluster and Compose volume.
- GitHub Actions passed all five jobs on `494a46c`, including the complete provider stack and its lost-executor-result reconciliation test. [CI run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48818047235)
- GitHub Actions passed all five jobs on `b71e52b`: Backend checks, Web checks, Compose smoke and browser tests, Connector provider checks, and Repository and image scans. The full provider run exercised admission denial for changes outside the restart annotation, an actual rollout, an expired execution lease without a duplicate patch, independent reconciliation, and an approved HTTP recovery profile that kept the incident triaged while errors persisted. Retrying with the approved HTTP profile kept the original rollout binding and still failed. A readiness-only retry returned HTTP 409. [CI run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48819047017) · [Provider job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48819047017/job/150102554664)

### Release scope

The Compose provider suite verifies remediation against a sandbox fixture in k3d. The Helm smoke deploys the default chart with the executor disabled. A complete browser-driven R1 rehearsal from Alertmanager through report export across the two sandbox environments remains a release acceptance check.

## M6 Redis and CDN analytics

**Branch** `feature/cache-analytics`, stacked on the verified M5 commit `387a269` while M5 is outside `main`.

- FR-CACHE-01 / FR-CACHE-02 / FR-CACHE-04. `connectors/cache_metrics.py` and `modules/analytics/cache.py` read fixed aggregate Redis exporter series through a scoped Prometheus integration. The calculation pairs comparable instance labels and scrapes, handles resets per series, and preserves nulls for unavailable data and zero denominators. Cache Analytics displays the ratio, trend, counts, source and timestamps.
- FR-CACHE-03. The Cloudflare adapter uses fixed analytics queries, a zone bound by server policy and an Analytics Read token. Dataset capabilities and plan windows are checked before use. BYPASS and other statuses have independent counts. Origin metrics depend on reported origin fields.
- FR-CACHE-05. The scoped `query_cache_metrics` tool supplies aggregate evidence to the existing local ChatOps assessment. The comparison uses aligned hit-ratio, origin-latency and DB-query intervals. It reports missing evidence and keeps recommendations advisory.
- Migration `0007_analytics` implements the canonical aggregate snapshot table. Compose and Helm keep the provider reads opt-in. The approved API and schema contracts define the implementation.

### Verification

- Local backend `mypy src migrations tests` passed (72 source files) and `pytest -p no:cacheprovider` passed (25 tests), including reset, zero traffic, stale/missing data, CDN BYPASS, foreign-zone response rejection and cited cache assessment.
- Local Ruff formatting and lint, OpenAPI validation, generated API client check, Prettier, ESLint, TypeScript, `npm test` (3 tests) and Vite build passed. Vitest's default worker spawn was denied by the Windows sandbox, then passed when rerun with process-launch permission.
- Local `bash tests/smoke/provider-stack.sh` passed in a disposable WSL Docker and k3d environment. The Redis telemetry ACL denied a key read. The system observed 3 hits and 1 miss from Redis through Prometheus, stored aggregate snapshots, and denied a cross-environment read. The synthetic Cloudflare TLS fixture returned 30 HIT, 10 MISS and 50 BYPASS requests, with the ratio at 75% and origin bytes unavailable. The ChatOps reply linked scoped cache evidence.
- Helm lint, template with cache enabled, and isolated install, readiness, Alembic head `0007_analytics`, metadata check, network isolation and uninstall passed. The standard chart keeps cache reads opt-in.
- GitHub Actions passed Backend checks, Web checks, Compose smoke and browser tests, Connector provider checks, and Repository and image scans on `ddae599`. The provider suite verified the Redis and CDN fixtures. Playwright exercised the Cache Analytics page and captured its disabled deployment state. [CI run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48825539239) · [Provider job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48825539239/job/150125639133)

### Provider coverage

Redis and Prometheus were verified locally. Cloudflare coverage uses a synthetic TLS fixture and zone-scope tests. Verification against a live Cloudflare zone and that zone's plan entitlements remains pending.

## M7 Performance Lab and scaling evaluation

**Branch** `feature/performance-lab`, based on verified M6 commit `a273f7f` while M6 is outside `main`.

- FR-PERF-01 through FR-PERF-03. The Performance API registers server-allowlisted sandbox targets and verifies endpoint ownership. It queues approved immutable requests through the transactional outbox. The controller checks current target, policy and actor grants before dispatch and periodically during execution.
- FR-PERF-04 / FR-PERF-05. The internal k6 runner uses a pinned runtime, a fixed scenario, enforced request budgets and a private control socket. The run tracks measurements and cancellation separately from its SLO outcome.
- FR-PERF-06 / FR-PERF-07. The comparison discloses incompatible run conditions, and ChatOps reads final scoped measurements as evidence.
- FR-SCALE-01 / FR-SCALE-02. The controller captures Kubernetes HPA and Deployment samples bound to their configured UIDs. Scaling aligns those samples with the approved run, records observable replica changes and reports coverage gaps.
- Additive migration `0008_performance` follows the canonical target, run and decision schemas.

### Verification

- Local Ruff formatting and lint, `mypy src migrations tests` (83 source files), `pytest -p no:cacheprovider --basetemp <isolated-directory>` (30 tests), OpenAPI validation, generated API client check, Prettier, ESLint, TypeScript, `npm test` (3 tests) and Vite build passed.
- Local `bash tests/smoke/provider-stack.sh --performance-only` passed E2E-18 through E2E-22 in disposable WSL Docker and k3d. It verified real k6 results and independent approval, rejected production scope and mismatched DNS, confirmed the redirect trap received no traffic, stopped on health failure, cancellation and target revocation, validated comparable and incompatible runs, and checked actual Kubernetes HPA observations, missing data and ChatOps evidence.
- Initial isolated runs found a YAML mount parsing error and a race when the runner closed its socket after sending the result. The fixed runner used a bounded summary file and waited for the controller to consume its terminal frame; the isolated retry passed. The sandbox database accepted `0008_performance` and Alembic metadata matched.
- Local `bash -n tests/smoke/provider-stack.sh` and `actionlint -color=false` passed. GitHub Actions passed all five jobs on `08f3c7c`, including the full provider suite, Helm and Compose migration checks, Playwright navigation and missing-data states, and a critical-vulnerability scan of the dedicated k6 runner image. [CI run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48917950820) · [Provider job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48917950820/job/150449604244)

### Coverage

The k3d fixture supplied real HPA status and Deployment replica readings. It did not provide CPU/memory utilization or trigger a metrics-driven scale-out. Scale timing and stabilization were exercised with a deterministic timeline. Live autoscaling effectiveness is unmeasured.

## M8 Security Center and read-only governance

**Branch** `feature/security-events`, based on verified M7 commit `cf67501` while M7 is outside `main`.

- FR-SEC-01 through FR-SEC-05. The Security Center reads scoped aggregate Cloudflare telemetry, supports offline replay from sanitized aggregates and annotates test context. Equivalent observation windows set the median reference. Findings retain provenance, time and the basis for classification. Operator review is audited and provider-confirmed classifications require provider data. ChatOps recommendations cite the aggregated evidence.
- FR-27. Runbook publication stores scoped immutable revisions with redacted text and checksums. ChatOps retrieves bounded excerpts of the latest versions and treats them as untrusted reference material.
- FR-28. GitHub reads repository identity and scoped deployment metadata using fixed GET requests. FR-29. AWS uses a short read-only STS session, fixed EC2 and CloudWatch operations, and server-managed resource mappings.
- Migration `0009_security_runbooks` adds the tables from the approved schema. Compose and Helm expose four independent feature flags that default to disabled. GitOps writes and notification delivery are outside this branch.

### Verification

- Local Ruff formatting and lint, `mypy src migrations tests` (97 files), `pytest -p no:cacheprovider --basetemp <isolated-directory>` (35 tests) and OpenAPI validation passed.
- Local generated API client check, Prettier, ESLint, TypeScript, `npm test` (3 tests), and Vite build passed.
- Local `bash -n tests/smoke/provider-stack.sh` and `bash tests/smoke/provider-stack.sh --security-only` passed in disposable WSL Docker and k3d. Alembic metadata matched migration `0009_security_runbooks`. E2E-23 covered replay deduplication, comparable baseline windows, provenance and operator review. E2E-26 covered scoped read-only AWS and GitHub responses, provider-denied AWS measurements, cross-environment denial, and runbook revisions, redaction and citations. The test removed its cluster and Compose resources.
- Local `actionlint -color=false`, `helm lint deploy/helm/opspilot`, and Helm rendering with all four M8 feature flags enabled passed.
- GitHub Actions passed all five jobs on `d67dcdc`. Backend and web checks passed. Compose verified migration upgrade and downgrade, health and authorization regressions, and Playwright's disabled Security Center and Runbooks states. The provider suite passed Helm, the preceding milestones' fixtures, M8 scope isolation, and CDN analytics alongside a separate WAF connector. Repository and image scans passed. [CI run](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48921721425) · [Provider job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48921721425/job/150462292056)

### Coverage

Provider checks use synthetic local HTTPS fixtures. Live Cloudflare plan entitlements, actual AWS IAM and real GitHub repository permissions require an authorized read-only environment. Cloudflare's aggregated WAF dataset depends on the zone's plan and the provider may sample observations. [Cloudflare dataset availability](https://developers.cloudflare.com/analytics/graphql-api/limits/#dataset-availability-by-plan)

## M9 Release rehearsal, benchmark and portfolio

**Branch** `docs/portfolio-release`, based on verified M8 commit `4b42049` while M8 is outside `main`.

- R1 alert → RCA → approval → restart → verification → report. The release fixture exercises the flow against actual local Alertmanager and k3d with separate principals. A webhook can bind an allowlisted alert to one current Deployment with an exact, administrator-verified Prometheus namespace and service mapping. Missing and ambiguous mappings leave the incident unbound. The approved API and schema are unchanged.
- E2E-24 and NFR09. The fixture encrypts a PostgreSQL archive, restores into a separate fresh database and checks record counts, constraints, sign-in, scope and access to the closed incident report. It records a recovery-point bound and measured recovery time.
- NFR12 and E2E-25. The release job runs the browser evidence capture, a bounded API benchmark and the deterministic assessment evaluation. The [portfolio report](docs/PORTFOLIO.md) describes the workflow and scope of the measurements.

### Verification

- Local Ruff formatting and lint, `mypy src migrations tests` (97 files), `pytest -p no:cacheprovider --basetemp <isolated-directory>` (35 tests), OpenAPI validation, generated client check, Prettier, ESLint, TypeScript, `npm test` (3 tests), Vite build and `actionlint -color=false` passed.
- The local WSL Docker and k3d journey passed from Alertmanager to the closed incident and report. The workload rollout marker matched the approved action. The read-only benchmark returned HTTP 200 for 240 of 240 measured requests across 20 viewer sessions and 100 incidents, with p95 of 127.92 ms. The local WSL session was interrupted during the following restore step.
- The offline `release_eval.py` run matched 20 of 20 curated outcomes, including five inconclusive cases. All 15 emitted references were valid. Validation rejected a fabricated ID, and denied evidence led to an inconclusive result.
- The first CI rehearsal reached the restored database with matching counts and reported API p95 of 48.92 ms across 240 successful requests. Docker denied copying the API probe into the read-only container. The recovery API now mounts the probe read-only. [First CI rehearsal](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48938526173/job/150517597800)
- GitHub Actions passed `bash tests/smoke/provider-stack.sh --release-only` on `63856f5`. It verified the real sandbox restart and report, 240 of 240 HTTP 200 responses at p95 of 48.26 ms, and encrypted restore into a fresh database. E2E-24 measured an RPO bound of 1.490 s and RTO of 4.622 s. E2E-25 verified the recorded pages, report download, mobile keyboard navigation and denied access. The Playwright artifact supplied five real application screenshots. [Release job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48939091186/job/150519452034)
- The inherited provider suite passed TC-03, TC-04, TC-31 and TC-36–39 on `6edbbdb`. The traceability table now reflects those executed cases. A later provider job reached k3d before Kubernetes served its OpenAPI schema. The runner now waits for both readiness and the schema before applying validated manifests. [Passing provider job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48938526173/job/150517597820) · [k3d startup failure](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48939091186/job/150519451953)

### Release boundary

The portfolio describes a local release candidate using synthetic alerts and isolated infrastructure. The performance samples cover one API endpoint. Recovery used a fresh database on the same fixture server. Manual triage speed, live hosted-model cost, cloud deployment and production disaster recovery remain unmeasured. A release tag requires human review.

## Optional UIT assessment models

**Branch** `feature/uit-assessment-models`.

- FR-14–17 and NFR06/NFR11. Investigation and ChatOps requests can select `gemma-4-26b` or `qwen3.8-27b` in an enabled deployment. The default uses local rules. The worker reads `UIT_LLM_API_KEY` from its environment. The provider receives bounded numeric and categorical projections of scoped evidence. The server validates the RCA schema and cited evidence before saving results. The API adds an authenticated model list and optional model fields. The database schema is unchanged.
- Local Ruff format/lint, `mypy src migrations tests` (99 files), OpenAPI validation and pytest (40 tests) passed. A first Windows retry ran out of space on C: when creating a test directory. The full retry used an ignored test directory on D:.
- Local Prettier, ESLint, TypeScript, generated client check, Vitest (3 tests), and Vite build passed. `bash tests/smoke/incident-stack.sh` passed in disposable WSL Compose. It checked disabled model denial, the opt-in list, idempotency per model, fallback and cleanup. Compose configuration verified that only the worker receives the key.
- Both model HTTP contracts were exercised with synthetic responses. Live UIT connectivity and compatibility require the authorized campus network and a rotated key.
