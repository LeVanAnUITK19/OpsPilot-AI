# OpsPilot AI

**Intelligent Infrastructure Operations, Performance & Reliability Platform**

An independent AIOps platform for connecting existing infrastructure and observability systems, investigating incidents with evidence, evaluating performance, and enabling controlled remediation.

**Status:** Design baseline v2.0 with the M0 foundation implemented. See [PLANS.md](PLANS.md) for verification status. Product UI, API identifiers, commit messages and source code are in English. Engineering explanations are in Vietnamese.

## Product capabilities (planned)

- Multi-project / multi-environment management and capability-aware integrations.
- Kubernetes, Prometheus, Loki and Alertmanager integration; incident lifecycle and ChatOps.
- Evidence-based AI investigation, restricted remediation with independent approval and recovery verification.
- Cache/CDN analytics, authorized performance tests, autoscaling evaluation and defensive security analytics in subsequent milestones.
- Local-first deployment, reproducible testing, AWS infrastructure and GitOps as optional extensions.

## Stack (target, not implementation status)

React + TypeScript + Vite + Tailwind + shadcn/ui + Lucide + Recharts + TanStack Query; Python + FastAPI + Pydantic + SQLAlchemy + Alembic; PostgreSQL + Redis + Celery; LangGraph + provider adapter; Docker Compose, k3d/K3s, Helm, GitHub Actions; Terraform, AWS, ECR, Ansible, Argo CD; Prometheus, Loki, Alertmanager, Grafana; k6, Pytest, Vitest, Playwright, Trivy. Optional: pgvector, OpenTelemetry, Tempo, MCP. Pin supported versions in lockfiles during M0; do not invent version compatibility.

## Start here

1. Read `AGENTS.md`, `docs/00_BASELINE.md`, `docs/01_SRS.md`, `docs/12_IMPLEMENTATION.md` and `PLANS.md`.
2. Read relevant design and contract files before each milestone.
3. Give Codex `prompts/01_BOOTSTRAP.md`, then `prompts/02_MILESTONE.md` for one milestone at a time.
4. Use `docs/13_ACCEPTANCE.md` and `contracts/traceability.csv` to validate deliverables. Do not treat mockups as implemented features.

## Git workflow

Lightweight trunk-based development: protected `main`, short-lived branches `feature/<module>-<description>`, `fix/`, `docs/`, `infra/`, `ci/`, `test/`, `security/`, `refactor/`, `chore/`, `perf/`. Example `feature/integrations-connector-registry`. Conventional commits: `feat(agent): add evidence validation`. PR requires scope, tests actually executed, screenshots when UI changed, migrations, security considerations, rollback instructions. No force push, no direct main push, no automatic merge/deploy without user approval.

## Run M0 locally

From the repository root, copy `.env.example` to `.env` and set `POSTGRES_PASSWORD` to a disposable local password. With Docker running and the Compose plugin installed, run:

```sh
docker compose --env-file .env -f deploy/compose/compose.yml up --build --wait
python tests/smoke/health.py
```

Open [the local OpsPilot console](http://127.0.0.1:8080/overview). Nginx serves the React app and proxies `/api/` on the same origin. The migration service applies Alembic revisions before the API starts. `/api/v1/health/live` checks the process. `/api/v1/health/ready` checks PostgreSQL and Redis, returning a contract-shaped HTTP 503 during dependency failure. If you change `WEB_PORT`, pass the corresponding `--base-url` to the smoke script.

Stop the stack with `docker compose --env-file .env -f deploy/compose/compose.yml down --remove-orphans`. The named PostgreSQL volume persists across normal teardowns. Use `down --volumes` only when you intend to erase that local project's data. If a startup fails, inspect `docker compose ... logs migrate api` with the same file and environment options. Revision `0001_foundation` records Alembic's baseline. Its downgrade is tested on a disposable database and is unnecessary when rolling back the M0 application image.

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
npm run format:check
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
npm run test:e2e
```

Playwright expects the Compose stack listening on port 8080 by default. Set `OPSPILOT_BASE_URL` for a different local port. To run Vite with hot reload while using the Compose API, point `VITE_PROXY_TARGET` at the running Compose web origin and run `npm run dev` from `apps/web`.

### CI before merge

GitHub Actions runs on branch pushes and PRs targeting `main`. Require **Backend checks**, **Web checks**, **Compose smoke and browser tests**, and **Repository and image scans** in the `main` ruleset to enforce these gates. Compose CI uses disposable credentials and volumes, exercises fresh migrations and dependency recovery, and uploads Playwright results. The workflow uses read-only repository permissions, pinned actions and image digests, and performs no deployment.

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
