# Repository structure and milestone plan

Target tree (not all files created by this documentation pack):
```text
opspilot-ai/
  README.md  AGENTS.md  PLANS.md  CONTRIBUTING.md
  .github/workflows/  # ci.yml, build.yml, terraform-plan.yml, release.yml
  apps/
    web/
      src/{app,features,components,lib,types,styles}/
      src/features/{auth,projects,environments,integrations,resources,incidents,investigations,chat,approvals,reports,audit,cache,performance,scaling,security,settings}/
      tests/  Dockerfile  package.json
    backend/
      src/opspilot/
        main.py
        core/{config,db,security,scope,errors,logging}.py
        api/{router,dependencies}.py
        modules/{auth,workspaces,projects,environments,integrations,resources,incidents,investigations,evidence,chat,actions,verification,reports,audit,policies,analytics,performance,security_events,runbooks}/
        agent/{graph,state,registry,schemas,guardrails}.py
        agent/{nodes,tools,prompts,providers}/
        connectors/{base,registry,kubernetes,prometheus,loki,alertmanager,redis,cloudflare,aws,github,argocd}/
        executor/{policy,claim,restart,reconcile}.py
        jobs/{outbox,relay,tasks,watchdog}.py
        workers/{investigation,discovery,verification,executor,performance}.py
      migrations/  tests/  pyproject.toml  Dockerfile
  demo/{sample-api,workloads,scenarios,fixtures}/
  deploy/{compose,k3d,helm,gitops}/
  infra/{terraform,ansible}/
  observability/{prometheus,grafana,loki,alertmanager}/
  tests/{e2e,smoke,performance,agent_eval,security}/
  scripts/{bootstrap,verify,cleanup}/
  docs/  contracts/  assets/  prompts/  examples/
  .env.example  .gitignore  Makefile
```
Each business module: router, schemas, service, repository, models, errors and tests as needed, no empty boilerplate packages for future features. Python directories snake_case. Use dependency injection and typed interfaces, no circular imports; DB models/migrations shared. Frontend feature folders contain routes/components/hooks/api/types/tests; shared UI in components, query client and error/session in lib, tokens styles. Generated API client derived from contracts; no duplicate hand-maintained conflicting types. Workers share code but distinct entrypoints/identity. Test templates in `demo` versioned and reviewed; no arbitrary user script.

## Milestones and acceptance gates
| M | Branch examples | Deliverable / gate |
|---|---|---|
| M0 | chore/project-initialization, infra/local-compose | inspect existing repo, configure lint/type/tests, Compose core, DB/Redis health, migration harness, OpenAPI lint, CI with no cloud; verify clean startup and teardown |
| M1 | feature/auth-session, feature/environment-grants | auth/RBAC/workspaces/projects/env; two sandbox environments, two approvers/operators; cross-scope tests |
| M2 | feature/connector-registry, feature/connection-wizard | real local K8s/Prometheus/Loki connection, discovery, mapping and partial failure; rotate/revoke |
| M3 | feature/alert-ingestion, feature/incident-lifecycle | alert dedup/out-of-order, durable outbox/jobs, dashboard/resource explorer, audit and state transition tests |
| M4 | feature/agent-investigation, feature/chatops | deterministic fake and optionally real LLM, actual scoped read tools, evidence and validated RCA, cancellation, prompt injection tests |
| M5 | feature/remediation-approval, infra/local-helm | sandbox restart independent approval, verification/report; local Helm E2E, CI/security gates, R1 release candidate |
| M6 | feature/cache-analytics | Redis and optional CDN read-only, null/reset/missing tests, actual cache metrics from demo; no invented provider data |
| M7 | feature/performance-lab, feature/scaling-evaluation | isolated authorized k6 runner, independent approval, caps/stop, comparison, HPA metrics; negative egress/security tests |
| M8 | feature/security-events, feature/aws-readonly | defensive event replay and WAF integration where available, no attack generation; optional GitHub/AWS/runbooks by separate tasks; ADR for GitOps write |
| M9 | infra/aws-terraform, docs/portfolio-release | optional authorized cloud plan/deploy, benchmark, actual screenshots and demo, README status updated; release tag only after review |

Each milestone split into PR-sized changes; build only required scope. UI basic functional screens alongside each feature, polish progressively; no separate UI phase delaying validation. See traceability.csv for FR allocation. P1 feature flags off until accepted; local R1 deliverable is enough for portfolio. Optional cloud/real provider credentials may block specific tests; report NOT_RUN, never mock as real. For production certification, add separate design/acceptance.
