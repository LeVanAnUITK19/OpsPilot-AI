# UI/UX specification

Product UI English; localizable strings; dark-first technical console, light theme token override, desktop 1440px baseline, 1024px compact, 360px responsive. No decorative images in console; brand assets and actual data charts. Use semantic HTML, keyboard interaction, ARIA labels, visible focus, contrast, status icon+text, table captions. Sidebar collapses on narrow screens, topbar workspace/project/env selector always visible; environment stage text, last sync, connection status. Never hide actual environment on destructive dialog. Route-level RBAC for convenience, API authoritative. All charts include time filter, unit, source, last observed, empty/partial/stale states; accessible summary table. Date range UTC transport, local display. UI prototype `../assets/wireframes/preview.html` is mock data only; not functional product or Figma file.

## Navigation and screens
| Route | Screen / key content | Primary interactions / states | Priority |
|---|---|---|---|
| /login | Login, email/password, brand, security note | submit, error generic, rate-limit, keyboard | P0 |
| /onboarding | First project and environment | create project/env, continue wizard, skip to empty dashboard | P0 |
| /overview | Overview | scope/time selectors, service health, incident count, CPU/RAM/error/latency, recent incidents; unavailable ≠ zero | P0 |
| /projects | Projects | create/list, drill env, empty/forbidden | P0 |
| /environments | Environments | stage label, status, choose env, no cross-env leakage | P0 |
| /integrations | Integrations | connector cards, connected/degraded/disconnected, test/revoke/rotate, last sync | P0 |
| /integrations/new | Connection Wizard | 5 steps: project/env, connector/config, test, discovery/mapping, review; partial accepted | P0 |
| /resources | Resource Explorer | searchable table kind/ns/name/status/freshness; paging, click details | P0 |
| /resources/:id | Resource details | tabs Overview, Metrics, Logs, Events; source capability/limits, no arbitrary query | P0 |
| /incidents | Incident Center | filters status/severity/resource/time, sort, create manual, paging | P0 |
| /incidents/:id | Incident details | severity/status, timeline, evidence, RCA, action, verification/report tabs; create run, close with reason | P0 |
| /investigations/:id | Investigation | job progress, tool calls/evidence, hypotheses, confidence/limitations; cancel/ retry new run | P0 |
| /chat | ChatOps | conversation sidebar, current env, question, polling assistant, evidence links, no execute button | P0 |
| /approvals | Approval Center | pending/decided, action target/hash/expiry/evidence, independent approve/reject dialog | P0 |
| /reports | Reports | incident list and export report JSON/Markdown, privacy filter | P0 |
| /audit | Audit | Admin only, actor/action/result/date filter, read-only | P0 |
| /settings/team | Members & access | Admin creates user, role/env grant, revoke; confirmations | P0 |
| /settings | Settings | policy/connection config, provider readiness, theme; no raw secrets | P0 |
| /cache | Cache Analytics | layer/time controls, ratio/counts, trend, evictions, origin, limitations, ask AI | P1 |
| /performance | Performance Lab | registered targets, test profiles, runs, comparison; disable unauthorized targets | P1 |
| /performance/new | Test request | choose verified sandbox target, preset, bounded parameters/thresholds, preview, submit for approval | P1 |
| /performance/:id | Test report | state, requested/actual load, latency/throughput/error, SLO, cancellation, partial warnings, evidence | P1 |
| /scaling | Scaling Analytics | HPA timelines and test overlay, time-to-ready, SLO, recommendations | P1 |
| /security | Security Center | traffic vs baseline, provider events, blocked/allowed, classification/provenance, investigation link | P1 |
| /runbooks | Runbooks | Admin ingest/version; search scoped citations, untrusted content | P1 |

## Key flows and wireframe requirements
**Connect:** Admin chooses scope → connector form (fields vary by provider, no paste raw admin kubeconfig) → test cards for reachability/TLS/auth/capability → discover and confirm mapping → save. Revoked credential shown redacted only. If test fails, explain reason and allow retry, don't show Connected. Skip unsupported sources with clear capability limitations. No irreversible write on test.
**Investigate:** Incident list → detail → start investigation with window → progress panel showing QUEUED/RUNNING/tool statuses → terminal RCA with evidence drawer. Evidence row: source, observed time, summary, bounded data, truncation/limitation. RCA status and confidence, not false percentage. Error/empty states preserve old evidence. Cancel confirmation; result remains read-only.
**Remediation:** Operator chooses allowed resource/verification profile, reason and evidence → review target/stage/risk/hash/expiry → submit. Approver sees immutable details and independent identity; approve/reject requires reason. Button disabled for self, expired, wrong stage. Explicit confirm, no optimistic success. After approval show queued/executing, then verification and manual close. UNKNOWN shows reconcile instructions, never automatic retry.
**Performance:** Admin registered target and proof → operator selects fixed template and validated bounds → review SLO, expiry, stop rules → independent approval → run progress → cancel if needed → measured report/partial. Only sandbox; no arbitrary URLs/scripts. Report compare only compatible runs; label differences.
**Security:** events filter source/classification → event detail with provider proof, known test marker, baseline, limitations → review benign/suspected/inconclusive and reason → ask AI or escalate. No attack launch button.

## Component states
| State | UI behavior |
|---|---|
| Loading | Skeleton preserving layout; active job progress with actual state, no invented percent |
| Empty | Explain absence and next valid action (connect/create/filter reset) |
| Error | Human-readable error + request ID, retry only safe read |
| Partial | Keep available data, list missing sources and timestamps |
| Stale | Last successful observation and warning, don't show fresh healthy |
| Forbidden | Neutral message, no sensitive resource names |
| Disabled feature | Hide or Roadmap label, not fake live page |
| Destructive/privileged | Confirm scoped immutable payload; disabled pending; no accidental double submit |

## Forms and tables
React Hook Form + Zod if adopted; server validation always. Inline required/errors, accessible error summary, no secrets persisted client side. TanStack Query scoped keys include env; on env switch cancel/refetch and clear old scoped data. Tables sortable, page/size from API, stable columns; mobile horizontal scroll or card list. Use query error states. Use Lucide icons via React library. Chart accessibility fallback text. No automatic polling when tab hidden except active-job status per approved policy.
