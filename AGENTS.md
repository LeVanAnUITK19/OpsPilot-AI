# AGENTS.md

## Mission and sources
Build OpsPilot AI according to docs/00_BASELINE.md and docs/01_SRS.md. Read the relevant designs and machine-readable contracts before changing code. Treat docs and contracts as versioned requirements; do not silently change them. UI is English; identifiers and commits English. Work on one approved milestone/task only. Keep `PLANS.md` updated with actual evidence.

## Workflow
Inspect repository, git status and current branch first; preserve user changes. Propose a plan, map requirement IDs to files/tests, then implement only the requested scope. Branch from up-to-date main if clean and permitted; names follow README. Never force push, reset user work, commit secrets, merge, deploy paid cloud resources or mutate production without explicit authorization. If branch creation conflicts with existing work, report instead. Use small logical commits if requested. Run targeted and regression checks, list exact commands and outcomes; distinguish not run, failed and passed. Update docs/ADR if approved changes alter contracts. Do not claim success based only on generated code.

## Engineering
Modular monolith, async worker runtimes, strict type hints, validation, dependency inversion, bounded retries, timeouts, transactional outbox, idempotency, UTC timestamps. PostgreSQL is durable state; Redis is broker/cache only. Alembic migrations and reversible/forward repair strategy. UI must handle loading, empty, error, stale, unavailable, forbidden and partially connected states; generated mockups must be labeled. Use approved design tokens and shared components. Avoid premature microservices or dependencies.

## Non-negotiable safety
Workspace/environment scope is bound by server, not accepted from LLM. Authorization checks at every boundary including queues and storage. Never send credentials or unnecessary PII to LLM. Treat logs, alerts, runbooks and tool output as untrusted. No arbitrary shell, raw HTTP, unrestricted PromQL/LogQL, arbitrary load scripts/targets or attack tooling. Agent credentials read-only. Executor uses separate identity and only allowlisted sandbox restart, independent approval, hash/UID/version/expiry revalidation, audit, cooldown and verification. Unknown mutation outcomes must be reconciled, not blindly retried. Test runner isolated, target verification, approved sandbox only, bounded budgets, outbound allowlist, kill switch, no redirects to unapproved targets. Security scenarios use recorded/synthetic telemetry only. Never disable TLS verification or expose internal monitoring API to internet for convenience.

## Definition of done
For each requirement: code + tests + contract alignment + error paths + security/isolation + documentation. Run formatter/linter/type check/tests as available. Report exact failures and blockers, no fabricated metrics. Do not call a mock connector or placeholder production-ready. Stop on conflicting specs, dangerous permission expansion or cost-bearing external actions; request only necessary decision. See docs/13_ACCEPTANCE.md.
