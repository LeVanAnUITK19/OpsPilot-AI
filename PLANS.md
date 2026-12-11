# Implementation tracker

Update state only with evidence: NOT_STARTED / IN_PROGRESS / BLOCKED / VERIFIED. A mock or generated file alone is not verification.

| Milestone | Scope | State | Evidence |
|---|---|---|---|
| M0 | Foundation, Compose, CI, contracts | VERIFIED | Local checks and Compose smoke passed. [GitHub Actions](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48752081273) passed all four jobs. |
| M1 | Identity, project, environment, RBAC | NOT_STARTED | — |
| M2 | Integrations, discovery, mappings | NOT_STARTED | — |
| M3 | Incidents, alerts, dashboard | NOT_STARTED | — |
| M4 | Agent, evidence, ChatOps | NOT_STARTED | — |
| M5 | Approval, restart, verification, local Helm, R1 gates | NOT_STARTED | — |
| M6 | Cache/CDN analytics | NOT_STARTED | — |
| M7 | Performance Lab + scaling | NOT_STARTED | — |
| M8 | Defensive security, optional AWS/GitHub/runbook | NOT_STARTED | — |
| M9 | Optional cloud deployment, release, portfolio | NOT_STARTED | — |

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

Next milestone is M1, covering identity, sessions, workspace/project/environment CRUD and scoped RBAC.
