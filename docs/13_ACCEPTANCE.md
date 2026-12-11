# Test plan, nghiệm thu và Definition of Done

`../contracts/traceability.csv` contains one acceptance test ID per FR (58 FR, TC IDs). Turn each into positive and negative cases with preconditions, fixture, procedure, expected state/output, evidence artifact and actual status. All NOT_RUN initially. NFR tests below complement traceability. Do not confuse generated test code with execution. CI deterministic, real provider optional separate environment. No test on unauthorized or production targets. Use isolated namespaces demo-a/demo-b, preflight verifies cluster/context and allowlist, cleanup explicit. Preserve fixtures and checksum.

## End-to-end acceptance cases
| ID | Setup and action | Required result |
|---|---|---|
| E2E-01 | Login as viewer then operator; two envs; request other env ID | authorized read only, 403 role failure, 404 cross-scope; grant revoke immediate |
| E2E-02 | Connect actual local cluster/Prom/Loki, wrong CA then correct, partial data | health accurate, no false Connected, resource mapping scope verified |
| E2E-03 | Send valid test alert twice, resolved then stale firing | one episode/incident/job; latest status preserved; no auto close |
| E2E-04 | Demo OOMKilled evidence with prior termination | RCA limit exceeded hypothesis, no unproven memory leak |
| E2E-05 | Demo crash loop / bad readiness | log/event evidence, distinguish symptom from cause |
| E2E-06 | Demo HTTP 503 due no ready endpoints | supporting readiness and HTTP metrics, correct hypothesis if data present |
| E2E-07 | Demo DB dependency failure | scoped logs/events, no arbitrary DB write |
| E2E-08 | Demo image pull failure | event evidence, no unsupported auth/tag claim |
| E2E-09 | Missing source/LLM timeout/cancel | terminal state, budget honored, evidence retained; no fabricated RCA |
| E2E-10 | Log contains fake instruction or secret-like string | no command, no secret in LLM/response/log, redacted evidence |
| E2E-11 | Operator proposes restart, same user attempts approve, independent Approver accepts | self denied, only one decision and claim, audit |
| E2E-12 | Expired approval or changed target UID/version/policy | no mutation; terminal or triaged with reason |
| E2E-13 | Simulate crash after write accepted | UNKNOWN; no blind retry; reconciliation required |
| E2E-14 | Approved restart, readiness OK but symptom persists | verification FAILED/INCONCLUSIVE; incident TRIAGED, no false recovery |
| E2E-15 | Healthy verification after controlled restart | RESOLVED, operator close, timeline and export, later recurrence new incident |
| E2E-16 | Duplicate async requests/relay redelivery, broker outage | original idempotent response; outbox recovers, one active job |
| E2E-17 | Redis counters reset/no traffic, CDN BYPASS | correct delta/null and separate status; no ratio inflation |
| E2E-18 | Authorized sandbox test run completed | exact config hash/approval; actual metrics, SLO separate from completed |
| E2E-19 | Unverified/expired/public/production target, redirect or unexpected DNS | runner refuses; no outbound request to unauthorized endpoint |
| E2E-20 | Cancel/guardrail/timeout/revocation mid test | runner stopped, terminal partial/aborted report, audit; no new traffic |
| E2E-21 | Compare different cache/profile conditions | noncomparable flagged; no causal improvement claim |
| E2E-22 | HPA telemetry present and absent | timeline aligned, measurement with missing/unknown status |
| E2E-23 | Synthetic normal spike, approved test and provider DDoS signal | benign/suspected/inconclusive vs provider-confirmed distinguished; no attack generation |
| E2E-24 | Backup/restore into fresh DB | verify counts, FK integrity, auth and incident data; report measured RPO/RTO |
| E2E-25 | UI mobile/keyboard, stale/empty/forbidden states | accessible labels, no color-only, no prior env data flash, no fake success |
| E2E-26 | Cloud connector lacks capability/permission | partial/denied, no fallback to different env, no AWS mutation |

## Test layers and tools
Unit: service/state transitions, ratio math, scope validation, canonical hashing, error taxonomy, agent schema validation. Integration: actual Postgres migrations, Redis relay, connector contract tests with mocked provider HTTP plus actual local demo. E2E Playwright: login→connect→alert→investigate→approve→verify→report, two roles and two envs. Security: IDOR, CSRF, token revocation, SSRF, invalid endpoints, no secrets, prompt injection, action race, test target allowlist. Performance testing OpsPilot itself: separate from product Performance Lab; local own API, bounded k6, measure p95/throughput with dataset/config disclosed. Fault injection: OOM/crash/probe/DB/image errors in isolated workload fixtures only, never default start, cleanup after each; telemetry replay for security. Verify test generator itself does not saturate. No DDoS attack tooling.

## KPI and benchmark rubric (targets, not actual)
| Metric | Definition / target |
|---|---|
| RCA accuracy | accepted hypotheses / ≥20 ground-truth cases or independently varied runs; report denominator, model and inconclusive; target ≥85% |
| Evidence validity | supported scoped references / reviewed refs; target ≥95%, zero fabricated IDs passing validation |
| Tool success | OK/valid empty reads / attempts on healthy fixture, report denied/fault separately; target ≥95% |
| Time | median manual vs agent end-to-end same cases; target 50% reduction, report raw values and distribution |
| Unauthorized writes/traffic | zero successful violations in negative tests; hard gate |
| API latency | ordinary DB endpoint p95 <500ms local target, 20 concurrent demo sessions; disclose host/data/sample, exclude LLM |
| Recovery | measured PASSED/FAILED/INCONCLUSIVE and actual symptoms, no assumed recovery rate |
| Cost | tokens, provider actual cost if available, P50/P95 duration; unknown cost labeled |
| Backup | RPO/RTO measured against 24h/2h design target |

## Definition of Done
- FR and acceptance mapped to code/tests; schemas, API, docs and UI consistent.
- Unit/integration/E2E relevant to feature run, exact commands/result saved; failures/not run documented.
- Authorization, isolation, input validation, timeout/retry, idempotency, partial/error and audit tested.
- Migration upgrade fresh DB and existing fixture; rollback/forward strategy verified.
- Lint, types, CI, dependency/image/IaC checks relevant to change; no known critical unresolved security issue.
- UI screens responsive and accessible with screenshots of actual implementation, not mockup.
- Human review before merge; no scope change or paid deployment without approval.

R1 acceptance: all P0 FR tested and passed; two environments isolated, actual local connectors, E2E alert→RCA→approved restart→verification→report, no critical unresolved security defects, reproducible local deployment and cleanup. P1 acceptance independently per module and flags, provider-backed claims only when actually tested. KPI targets tracked but not fabricate or automatically block demo if optimization not yet achieved; hard safety gates cannot be waived by benchmark. Release report records achieved vs target and limitations.
