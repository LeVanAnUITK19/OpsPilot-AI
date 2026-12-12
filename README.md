# OpsPilot AI

**Intelligent Infrastructure Operations, Performance & Reliability Platform**

An independent AIOps platform for connecting existing infrastructure and observability systems, investigating incidents with evidence, evaluating performance, and enabling controlled remediation.

**Status:** Local release candidate on design baseline v2.0. The implementation covers scoped incident triage, evidence-linked investigation, independent restart approval, verification and export. See the [portfolio demo and release report](docs/PORTFOLIO.md) and [milestone evidence](PLANS.md).

## Product capabilities

- Multi-project / multi-environment management and capability-aware integrations.
- Kubernetes, Prometheus, Loki and Alertmanager integration; incident lifecycle and ChatOps.
- Evidence-based AI investigation, restricted remediation with independent approval and recovery verification.
- Opt-in cache/CDN analytics, bounded sandbox performance tests, scaling observations and defensive security analytics.
- Local Compose and Helm deployment with reproducible release checks. AWS infrastructure and GitOps delivery remain optional.

## Stack

The local stack uses React, TypeScript, Vite and TanStack Query, with FastAPI, SQLAlchemy, Alembic, PostgreSQL, Redis and LangGraph. Compose and Helm run the app. The release fixtures use k3d/K3s, Prometheus, Loki and Alertmanager. CI uses GitHub Actions, k6, Pytest, Vitest, Playwright and Trivy.

## Start here

1. Read `AGENTS.md`, `docs/00_BASELINE.md`, `docs/01_SRS.md`, `docs/12_IMPLEMENTATION.md` and `PLANS.md`.
2. Read relevant design and contract files before each milestone.
3. Give Codex `prompts/01_BOOTSTRAP.md`, then `prompts/02_MILESTONE.md` for one milestone at a time.
4. Use `docs/13_ACCEPTANCE.md` and `contracts/traceability.csv` to validate deliverables. Do not treat mockups as implemented features.

## Git workflow

Lightweight trunk-based development: protected `main`, short-lived branches `feature/<module>-<description>`, `fix/`, `docs/`, `infra/`, `ci/`, `test/`, `security/`, `refactor/`, `chore/`, `perf/`. Example `feature/integrations-connector-registry`. Conventional commits: `feat(agent): add evidence validation`. PR requires scope, tests actually executed, screenshots when UI changed, migrations, security considerations, rollback instructions. No force push, no direct main push, no automatic merge/deploy without user approval.

## Run locally

From the repository root, copy `.env.example` to `.env` and set `POSTGRES_PASSWORD` to a disposable local password. With Docker running and the Compose plugin installed, run:

```sh
docker compose --env-file .env -f deploy/compose/compose.yml up --build --wait
python tests/smoke/health.py
```

Nginx serves the React app and proxies `/api/` on the same origin. The migration service applies Alembic revisions before the API starts. `/api/v1/health/live` checks the process. `/api/v1/health/ready` checks PostgreSQL and Redis, returning a contract-shaped HTTP 503 during dependency failure. If you change `WEB_PORT`, pass the corresponding `--base-url` to the smoke script.

### First sign-in

Create one workspace and its first administrator from a trusted terminal. The command prompts for a password of 12–256 characters.

```sh
docker compose --env-file .env -f deploy/compose/compose.yml run --rm migrate \
  python -m opspilot.modules.identity.bootstrap --workspace 'My Workspace' --email admin@example.com
```

Sign in at [the local OpsPilot console](http://127.0.0.1:8080/login). Use **Projects** to create the first project and environment, then **Members & access** to create accounts and grant access to the selected environment. The bootstrap command exits if a workspace already exists. For CI-only input, it also accepts `--password-stdin`.

Sessions expire after 12 hours. The browser stores the session in an HttpOnly cookie and keeps CSRF tokens in memory. Mutations require the configured `PUBLIC_ORIGIN`, which defaults in Compose to `http://127.0.0.1:$WEB_PORT`. Open that exact origin, or configure a different loopback origin before starting Compose. HTTPS origins use Secure cookies. HTTP is limited to loopback.

Stop the stack with `docker compose --env-file .env -f deploy/compose/compose.yml down --remove-orphans`. The named PostgreSQL volume persists across normal teardowns. Use `down --volumes` only when you intend to erase that local project's data. If a startup fails, inspect `docker compose ... logs migrate api` with the same file and environment options. Revision `0002_identity` adds the seven M1 tables. Downgrading below it removes those tables and their data. Use that downgrade only on disposable data or under an approved recovery plan.

### Configure read-only connectors

Provision the target allowlist outside the repository and mount it read-only in both `api` and `connector_worker`. Set `CONNECTOR_POLICY_FILE` to its in-container path and `CONNECTOR_SECRETS_DIR` to a read-only directory of short-lived bearer credentials. Attach both containers to the authorized private provider network. Use a least-privilege Kubernetes service account with list access to deployments, pods, services, and endpoint slices in the configured namespaces. The policy binds each provider origin, approved CIDR, credential reference, namespace, and optional Loki tenant to an environment UUID. [Policy example](examples/connector-policy.json)

Open **Integrations** to register the approved endpoint, run **Test connection**, then start Kubernetes discovery. On **Resources**, choose a discovered resource and an approved Prometheus or Loki source. Enter an observed service label to confirm the mapping. A label without matching telemetry stays unverified. For Prometheus, M2 validates the fixed `up` metric with exact namespace/service labels. Loki checks matching series in the previous 15 minutes. No provider responds until its environment and private route have been authorized in the policy.

Run `bash tests/smoke/provider-stack.sh` on a disposable Linux amd64 Docker host to provision an isolated K3s cluster, Prometheus and Loki, run the provider checks, and remove the test stack. This command needs unused local ports 16443 and 18082.

### Receive Alertmanager alerts

Generate a separate random bearer token for each receiver and provision it out of band. In the API's read-only `CONNECTOR_SECRETS_DIR`, put the token under `alertmanager/<environment-id>/<name>`. In **Add integration**, select **ALERTMANAGER**, set the allowed namespaces and enter `local-vault://alertmanager/<environment-id>/<name>`. Approved alert names can appear as incident titles. Other alert names appear as **Alertmanager alert**. Annotations and source URLs are discarded.

Use the receiver URL shown in **Integrations** with the Alertmanager webhook configuration. Set `http_config.authorization.credentials_file` to the separately provisioned token file on Alertmanager, enable `send_resolved`, and keep batches within 32 alerts and 256 KiB. Use verified HTTPS on the authorized private route. A successful webhook delivery marks the receiver Connected. To rotate, provision a new reference, update the connector and then update Alertmanager. The current receiver URL stays the same. [Alertmanager webhook configuration](https://prometheus.io/docs/alerting/latest/configuration/#webhook_config)

A firing episode opens an incident. A resolved notification updates its timeline while the operator retains control of closure. **Incidents** supports manual creation, filtering, versioned edits and disposition-based closure. **Audit** is read-only and requires an administrator.

**Overview** reads fresh Kubernetes Service inventory and verified Prometheus mappings. Scrape health uses `up`. To show application metrics, publish one recording-rule series per mapped `namespace` and `service` for each available signal: `opspilot_service_cpu_cores`, `opspilot_service_memory_bytes`, `opspilot_service_http_error_ratio` and `opspilot_service_http_p95_seconds`. The dashboard checks up to 12 unambiguous mappings, reads a five-minute window and marks samples older than two minutes stale. Missing or ambiguous readings have no numeric value.

Run `bash tests/smoke/incident-stack.sh` on an isolated Docker host with port 18084 available. It verifies real Alertmanager delivery, authentication, incident history, and recovery from a Redis outage, then removes the disposable database and containers.

### Investigate an incident or ask ChatOps

Open an incident and select **Start investigation**. Attach a discovered resource when creating the incident to collect scoped telemetry. Each run uses the incident's time window by default. **ChatOps** uses the selected environment and the resource chosen in its question form. Investigation and chat results link to structured evidence.

Mount the private connector policy and credential directory read-only in `agent_worker` as well as in the API and connector worker. Give the Kubernetes read account only the namespaced permissions its tools require: GET on the relevant resources, LIST on events, and GET on `pods/log` for single-container pods. Prometheus and Loki require verified service mappings with exact namespace and service labels. The worker caps investigations at eight tool attempts, 90 seconds and a one-hour observation window. Set `AGENT_MAX_CALLS` and `AGENT_DEADLINE_SECONDS` to lower limits if needed.

The local rule-based assessment uses structured evidence and reports when it cannot establish a root cause. The test setup uses local assessment and disables off-host tracing. Run `bash tests/smoke/incident-stack.sh` for queue, scope and cancellation tests. Run `bash tests/smoke/provider-stack.sh` for tests with the disposable Kubernetes, Prometheus and Loki services.

#### Optional UIT models

From a host authorized to reach `llm.uit.edu.vn`, provide a new UIT API key through the environment of the Compose command. Only the agent worker receives the key. The overlay adds worker egress, so run it on a host where outbound access follows your UIT network policy.

```powershell
$env:UIT_LLM_API_KEY = Read-Host 'UIT API key' -MaskInput
docker compose --env-file .env -f deploy/compose/compose.yml -f deploy/compose/uit.yml up --build -d --wait
Remove-Item Env:UIT_LLM_API_KEY
```

Choose **UIT Gemma 4 26B-A4B**, **UIT Qwen3.8-27B**, or **Local rules** in **Start investigation** or **ChatOps**. The selected UIT model summarizes approved numeric and categorical evidence from the current job. Local rules run when UIT is unreachable or the job lacks shareable evidence. Docker Desktop must resolve and reach UIT from the worker itself.

### Sandbox remediation

An administrator activates a policy for specific discovered Deployments in **Approvals → Configure sandbox policy**. Deployments need the `opspilot.io/restart-allowed=true` label. The operator triages the incident, selects supporting evidence, and submits a proposal. Another authorized approver reviews the immutable target and approves or rejects it. Verification records three observation windows. A passed verification sets the incident to Resolved and leaves closure to the operator.

Provision the executor credential with a distinct Kubernetes service account restricted to GET and PATCH on explicitly named sandbox Deployments. Enforce the annotation-only patch in admission. The isolated test's Role and admission policy are in `tests/fixtures/providers/restart.yaml`. Adapt the namespace, account and names for an authorized private sandbox. Mount the write token and private endpoint policy only in the executor. The same endpoint requires a separate read-only identity for the API and verifier.

**Workload readiness** checks the expected updated and available replicas. **HTTP service recovery** additionally requires fresh `opspilot_service_http_error_ratio` and `opspilot_service_http_p95_seconds` recordings in every observation window, with thresholds of 1% and 0.5 s. Unavailable telemetry results in an inconclusive check. To review an uncertain restart, an independent approver uses **Reconcile observed result** and records a reason. The history retains the original UNKNOWN result.

### Local Helm

Build and import the Compose runtime images into your dedicated local k3d cluster. Create a namespace named `opspilot` and provision the existing Secret `opspilot-database` with a `password` key in that namespace. Run `helm upgrade --install opspilot deploy/helm/opspilot -n opspilot --wait --wait-for-jobs`. Forward the `web` Service to loopback port 18086 and use the corresponding `publicOrigin` value. The chart assumes a functional `local-path` StorageClass and a network-policy-capable CNI. It keeps the executor disabled until its policy ConfigMap, dedicated Secret and authorized egress are configured in Helm values.

The disposable suite `bash tests/smoke/provider-stack.sh` installs and uninstalls the chart, checks database schema and network isolation, and verifies the approval and restart flow against the separately scoped test workload.

### Cache analytics

Set `CACHE_ANALYTICS_ENABLED=true` in Compose or `cacheAnalyticsEnabled=true` in Helm to enable the API and ChatOps cache reads. Register one active Redis telemetry connector and, optionally, one Cloudflare connector per environment. Configure each endpoint and read-only credential in the server-side connector policy before opening **Integrations**.

For Redis, register the private Prometheus origin as **REDIS**. Use a Redis exporter with an ACL that permits aggregate telemetry and denies access to keys. Scope the integration using `metric_labels` with a fixed `namespace` and `service`. Publish the standard exporter counters and memory gauge through this scope. Optional recording rules are `opspilot_redis_latency_p95_seconds`, `opspilot_origin_latency_p95_seconds`, and `opspilot_db_queries_total`, with an `instance` label on each series. The last two support an evidence-linked comparison in ChatOps. The analytics page shows source, timestamps and missing coverage. Its Redis ratio trend uses four intervals within the selected window.

For Cloudflare, provision a zone-specific **Analytics Read** token and bind its reference and 32-character zone ID to the environment in the server policy. Use `https://api.cloudflare.com` with explicit permitted DNS address ranges, or an approved private TLS analytics relay forwarding the fixed GraphQL queries. The provider settings determine dataset availability, permitted windows and optional origin fields. CDN ratios use only explicit HIT and MISS counts. BYPASS, EXPIRED and other statuses have separate counts. Origin response bytes are unavailable when the provider does not expose that field. [Cloudflare settings documentation](https://developers.cloudflare.com/analytics/graphql-api/features/discovery/settings/)

The cache page supports time windows from two minutes through six hours within the previous 31 days, subject to provider retention. Cache analysis in ChatOps uses its recent 15-minute window. The local assessment reports evidence gaps and offers advisory recommendations. [Connector policy example](examples/cache-connector-policy.json)

### Performance Lab and Scaling

Use `deploy/compose/performance.yml` with the base Compose file to opt in to the lab. Provision `PERFORMANCE_POLICY_DIR/targets.json`, the TLS trust bundle referenced by that policy and `PERFORMANCE_PROOF_DIR` out of band. Set `PERFORMANCE_SANDBOX_SUBNET` to an unused private subnet. Attach only an approved sandbox workload to the runner's internal network. Assign the workload the fixed address in policy and have its TLS endpoint return the ownership proof at `/.well-known/opspilot-sandbox`. Use a dedicated read-only application path for measurement. [Policy example](examples/performance-targets.json)

Register the allowlisted target in **Performance Lab** and verify it. Each environment needs an active policy. The operator previews a fixed profile and threshold values. A different authorized approver reviews the configuration hash before work is queued. Ownership verification lasts 24 hours and approval lasts 15 minutes. The runner is local, has no database or connector credentials, and receives database-backed authorization pulses over a private Unix socket. It permits TLS requests only to the approved path and checks health on each response. Profile rates are 1–4 scheduled requests per second and the deployment can set lower budgets. Revocation, cancellation, a missing pulse, and a health failure stop new workload requests.

The run report separates completion from SLO status. It includes measured latency, throughput, request/error counts, dropped iterations and partial results. Comparison checks target version, profile, duration, thresholds, deployment revision, dataset, runner class and cache state. ChatOps reads finished reports and scoped Kubernetes evidence. It gives advisory findings.

To capture HPA observations, bind the read-only Kubernetes integration, namespace, HPA and Deployment UIDs in the target policy. Give the performance controller credentials for that connector and permit GET for those named objects. The runner never receives those credentials. Scaling shows the desired/current/ready timeline, sampled CPU or memory utilization when available, and any observed time from replica demand to an increase in ready replicas. Reported timing depends on the sampling interval.

Run `bash tests/smoke/provider-stack.sh --performance-only` with Docker on a disposable Linux amd64 host to exercise the sandbox runner and HPA queries. The full provider CI uses the same fixture. [Grafana k6 options](https://grafana.com/docs/k6/latest/using-k6/k6-options/reference/)

### Security Center and runbooks

Opt in individually with `SECURITY_CENTER_ENABLED`, `RUNBOOKS_ENABLED`, `AWS_READ_ENABLED`, and `GITHUB_READ_ENABLED`. The matching Helm values are `securityCenterEnabled`, `runbooksEnabled`, `awsReadEnabled`, and `githubReadEnabled`. Add each approved connector to the server policy before registering it in **Integrations**. Keep its credential in the mounted connector vault.

For Cloudflare WAF, set `waf: true` and bind a single zone ID and a zone-specific Analytics Read token to the environment. The collector checks the zone's capabilities before reading aggregate WAF matches and request counts. Provider-confirmed classification requires a terminating Cloudflare Layer 7 DDoS signal. An increase in traffic alone is inconclusive. The baseline needs at least three matching 15-minute windows from the preceding four weeks.

Run the following with Compose shell access and an active workspace administrator authorized for the chosen integration. Replay accepts at most 100 recorded aggregate windows in a JSON array up to 256 KiB. Windows are completed UTC 15-minute slots from the past 35 days. Each sample has `observed_at` and `requests`, plus optional `matches`, `action`, and `context` fields. Use an explicitly registered sandbox integration. The replay keeps a synthetic provenance label and deduplicates by source, integration, and time window.

```sh
docker compose exec -T api python -m opspilot.modules.security_events.ingest \
  --actor "$ACTOR_ID" --integration "$INTEGRATION_ID" --replay < aggregate.json
docker compose exec -T api python -m opspilot.modules.security_events.ingest \
  --actor "$ACTOR_ID" --integration "$INTEGRATION_ID" --at "$COMPLETED_UTC_WINDOW"
```

Use the second command for an authorized read of a completed provider window. **Security Center** shows the observation time, source, counts and classification basis. Operators can review a finding. ChatOps offers defensive recommendations with citations and carries out no security action.

Publish curated guidance in **Runbooks**. An administrator creates an immutable revision by publishing with the same title. ChatOps uses the latest revision per title in the selected environment. It cites the version, checksum, and redacted excerpt. Runbook text has no authority to grant permissions.

For AWS, use the regional STS origin and bind `aws.role_arn`, `aws.region`, a vault credential reference, and OpsPilot resource IDs mapped to EC2 instances or load balancers. Store the signer JSON (`access_key_id`, `secret_access_key`, and optional `session_token`) in the vault. Set `aws.external_id_file` when your role requires an external ID. The app assumes the configured role for 15 minutes with an inline policy limiting the session to EC2 instance status and CloudWatch metric statistics. Supply approved connector egress for STS, EC2 and CloudWatch in that region.

For GitHub, use `https://api.github.com` and a repository-scoped token with **Deployments: read**. Bind the repository name and numeric ID, deployment environment and OpsPilot resource IDs in `github` policy. ChatOps links the observed commit and treats deployment timing as correlation. Select a mapped resource when asking ChatOps for AWS CPU or GitHub deployment evidence. [GitHub deployment API](https://docs.github.com/en/rest/deployments/deployments#list-deployments) · [AWS AssumeRole API](https://docs.aws.amazon.com/STS/latest/APIReference/API_AssumeRole.html)

Run `bash tests/smoke/provider-stack.sh --security-only` on a disposable Docker host. The suite uses synthetic replay rows and local HTTPS provider fixtures.

### Release rehearsal

On Linux amd64 or WSL2 with Docker Compose, Python 3, curl, OpenSSL, GnuPG and Node matching `apps/web/.node-version`, install the web dependencies and Chromium, then run the release fixture from the repo root.

```sh
(cd apps/web && npm ci --no-audit --no-fund && npx playwright install --with-deps chromium)
bash tests/smoke/provider-stack.sh --release-only
```

The script uses the fixed disposable Compose and k3d project, a loopback web port and generated fixture identities. It exercises an Alertmanager incident through investigation, approval, rollout, readiness and export. The k6 process can reach only the web service over its internal benchmark network and uses 20 disposable viewer sessions. It measures a fixed API request in a 100-incident dataset. The drill restores an encrypted logical backup into a fresh database and checks scope, incident state and export through the recovery API. Test artifacts are written to a printed directory under `apps/web/test-results`. The script removes the project and private test data.

### Development checks

Use Python 3.13 and `uv` for the backend. Use the Node version in `apps/web/.node-version` for the frontend. `make check-backend` and `make check-web` run the local gates. On Windows without Make, run the individual commands from the appropriate app directory.

```sh
# apps/backend
uv sync --locked
uv run --locked ruff format --check . ../../tests/smoke
uv run --locked ruff check . ../../tests/smoke
uv run --locked mypy src migrations tests
uv run --locked pytest
uv run --locked openapi-spec-validator ../../contracts/openapi.yaml

# apps/web
npm ci
npm run generate:api -- --check
npm run format:check
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

Playwright expects an isolated Compose stack with the synthetic `m1-admin@example.com` administrator and `OPSPILOT_TEST_ADMIN_PASSWORD`. Set `OPSPILOT_BASE_URL` for a different test port. GitHub Actions provisions the test credentials and runs `tests/smoke/identity.py`, including the foreign-scope fixture, before Playwright. To run Vite with hot reload against local Compose, set `VITE_PROXY_TARGET` to the Compose web origin and configure `PUBLIC_ORIGIN` to match the Vite browser origin.

### CI before merge

GitHub Actions runs on branch pushes and PRs targeting `main`. Require **Backend checks**, **Web checks**, **Compose smoke and browser tests**, **Connector provider checks**, **Release rehearsal**, and **Repository and image scans** in the `main` ruleset to enforce these gates. Compose CI uses disposable credentials and volumes, exercises fresh migrations and dependency recovery, and uploads Playwright and release evidence. The workflow uses read-only repository permissions and pinned actions and image digests.

## Documentation index

| File | Purpose |
|---|---|
| docs/00_BASELINE.md | Decisions, source of truth, release boundaries |
| docs/01_SRS.md | Functional and non-functional requirements, use cases |
| docs/02_ARCHITECTURE.md | C4-style architecture, sequences, state machines |
| docs/03_DATABASE.md | Data dictionary, tenancy, consistency, migrations |
| contracts/schema.sql | PostgreSQL reference DDL, not a migration already run |
| docs/04_API.md | API semantics, request/response and error handling |
| contracts/openapi.yaml | HTTP contract for the defined baseline |
| docs/05_AGENT.md | Agent graph, tools, evidence and evaluation |
| contracts/agent_tools.json | Tool schemas (server-bound scope) |
| docs/06_INTEGRATIONS.md | Onboarding, connector interfaces, mappings |
| docs/07_PERFORMANCE_SECURITY_ANALYTICS.md | Cache, k6, scaling and security analysis |
| docs/08_UI_UX.md | Screen specifications and user flows |
| docs/09_DESIGN_SYSTEM.md | Tokens, assets, accessibility |
| assets/wireframes/preview.html | Standalone navigable wireframe, mock data only |
| docs/10_SECURITY.md | Threat model, RBAC, secret handling |
| docs/11_DEVOPS_CLOUD.md | Deployment, networks, CI/CD, observability |
| docs/12_IMPLEMENTATION.md | Repository tree, milestone deliverables |
| docs/13_ACCEPTANCE.md | Test plan, release gates, evaluation |
| prompts/ | Codex task prompts |
