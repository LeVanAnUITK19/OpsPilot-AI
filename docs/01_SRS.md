# Software Requirements Specification — OpsPilot AI v2.0

## 1. Mục tiêu và phạm vi
OpsPilot là một ứng dụng độc lập, không nằm trên đường phục vụ request của target. Nếu OpsPilot mất kết nối, target tiếp tục vận hành; dữ liệu UI phải ghi stale/unknown. Hệ thống tích hợp qua API private hoặc webhook, không yêu cầu source code hay admin credentials. R1 làm tốt một vòng incident từ alert đến RCA và remediation có duyệt trên hai sandbox; các tính năng cache, performance, scaling, security thuộc P1. Không thay Prometheus/Grafana/WAF, không cam kết phát hiện mọi sự cố, không dùng thật production write. Xem baseline về R1/R2.

## 2. Actors
- Viewer: đọc dữ liệu trong env được cấp; không trigger job hoặc xem raw secret.
- Operator: Viewer + tạo incident, investigation/chat, draft/submit action hoặc performance test. Không approve chính yêu cầu của mình.
- Approver: Operator + approve/reject yêu cầu người khác trong scope.
- Admin: quản lý membership, grants, policies, integrations, target; không mặc nhiên là Approver. Membership có role chính, Admin cần explicit approver grant và không self-approve. Không được bỏ qua scope.
- Webhook identity: chỉ ingest vào integration đã bind; agent worker: read-only; action executor: sandbox write giới hạn; performance runner: isolated sandbox traffic; relay: publish outbox; external provider: untrusted input.

## 3. Chức năng (FR) và nghiệm thu theo yêu cầu
P0 = R1, P1 = incremental. Các tiêu chí dưới đây là điều kiện cần kiểm thử, không phải kết quả. Mỗi dòng có TC tương ứng trong traceability.csv.

| ID | Priority | Milestone | Requirement | Acceptance |
|---|---|---|---|---|
| FR-01 | P0 | M1 | Authentication | Đăng nhập tạo opaque session; Argon2id; logout thu hồi session; mutation thiếu CSRF bị từ chối. |
| FR-02 | P0 | M1 | Authorization | RBAC theo workspace và environment grants; resource ngoài scope trả 404, thiếu quyền trong scope trả 403; test chéo hai environment. |
| FR-33 | P0 | M1 | Workspace/project management | Bootstrap một workspace; Admin tạo project, tên unique trong workspace; không tự đăng ký SaaS; list chỉ scope cho phép. |
| FR-34 | P0 | M1 | Environment management | Admin tạo dev/staging/sandbox/production; P0 production chỉ read-only; hai environment độc lập, timezone UI configurable. |
| FR-35 | P0 | M1 | Membership and grants | Admin tạo/vô hiệu user, cấp membership/grant; thu hồi quyền hiệu lực ngay, vô hiệu user hủy session. |
| FR-03 | P0 | M2 | Integration configuration | Admin tạo/sửa connector endpoint và secret reference; validation network/credential/scope; không trả secret. |
| FR-04 | P0 | M2 | Discovery | Liệt kê resource K8s được phép; lưu UID, kind, namespace, freshness; missing/stale không gán Healthy. |
| FR-31 | P0 | M2 | Multi-environment support | Connector và cache key gắn env; mỗi env có nhiều integration; không truy vấn nhầm scope. |
| FR-36 | P0 | M2 | Connection validation | Test riêng reachability, TLS, auth, capability; trạng thái CONNECTED/DEGRADED/DISCONNECTED/REVOKED; không yêu cầu đủ 4 data source. |
| FR-37 | P0 | M2 | Service mapping | Map resource UID với metrics/log labels theo env; ambiguous → cần admin xác nhận; không đoán cross-service. |
| FR-38 | P0 | M2 | Credential lifecycle | Rotate/revoke secret reference, audit metadata; verify trước activate; revoke vô hiệu job chưa chạy; không expose credential trong API. |
| FR-39 | P0 | M2 | Integration health | Job định kỳ kiểm tra capability/freshness, UI last checked, error code và degraded reason. |
| FR-05 | P0 | M3 | Overview | Dashboard hiển thị số service healthy/unknown, incident, metrics nếu khả dụng; mỗi số có source/time; missing khác zero. |
| FR-06 | P0 | M3 | Webhook ingest | Alertmanager xác thực per-integration credential, size limit, schema; trả 202 sau DB commit. |
| FR-07 | P0 | M3 | Dedup | Alert episode theo env/integration/fingerprint/startsAt, duplicate cập nhật last seen; event cũ không override trạng thái mới; resolved không tự đóng incident. |
| FR-08 | P0 | M3 | Manual incident | Operator tạo title, severity, resource optional, time window; scope server validate; idempotency. |
| FR-09 | P0 | M3 | Incident browsing | List/filter/pagination, detail/timeline; chỉ dữ liệu đúng scope. |
| FR-23 | P0 | M3 | Incident lifecycle | Transition hợp lệ + optimistic version; đóng RESOLVED hoặc false positive/cancelled có lý do; audit. |
| FR-25 | P0 | M3 | Audit | Append-only ở app, actor/action/resource/time/request id/result; redacted; admin không có endpoint sửa/xóa. |
| FR-10 | P0 | M4 | Investigation jobs | 202 sau durable commit+outbox; một active run/incident; job retry có giới hạn; có polling. |
| FR-11 | P0 | M4 | Prometheus tool | Template query allowlist, resource mapping, bounded window/points; empty khác error. |
| FR-12 | P0 | M4 | Kubernetes tool | Đọc pod/deployment/events/log bounded; không exec/secret; UID/scope kiểm tra. |
| FR-13 | P0 | M4 | Loki tool | Log template theo labels verified, redaction, limit; không arbitrary LogQL. |
| FR-14 | P0 | M4 | Agent orchestration | Planner chọn capability, thu evidence, budget/timeouts; kết thúc partial/inconclusive nếu thiếu dữ liệu. |
| FR-15 | P0 | M4 | Evidence | Lưu source, observation time, query template, redacted bounded output, tool execution ID, truncation và integrity hash. |
| FR-16 | P0 | M4 | RCA | Summary, impact, hypothesis, supporting/contradicting IDs, confidence qualitative, missing evidence; reject reference không cùng run/scope. |
| FR-17 | P0 | M4 | ChatOps | Session theo env; 202 message/job; user/assistant messages; read-only tools; polling, no mutation. |
| FR-26 | P0 | M4 | Cancellation | Cooperative cancellation investigation/chat; stale jobs fail/reconcile; mutation không coi cancellation là rollback. |
| FR-18 | P0 | M5 | Action proposal | Operator tạo proposal từ evidence, immutable canonical payload, target UID, verification profile, policy version; Agent chỉ đề xuất nháp. |
| FR-19 | P0 | M5 | Approval | Approver khác proposer; approve/reject reason; expiry 15m default; optimistic version; không self approval. |
| FR-20 | P0 | M5 | Executor | Claim atomic một lần; recheck grant/policy/hash/expiry/UID/resourceVersion và env; UNKNOWN khi external result không rõ. |
| FR-21 | P0 | M5 | Restricted restart | Chỉ restart Deployment sandbox allowlisted, non-GitOps; cooldown 10m; one in-flight/target; patch đúng annotation, không shell. |
| FR-22 | P0 | M5 | Recovery verification | Readiness + symptom metrics theo profile, 3 cửa sổ đủ dữ liệu; PASSED/FAILED/INCONCLUSIVE; không tự đóng incident. |
| FR-24 | P0 | M5 | Incident report | Markdown/JSON: timeline, evidence, RCA, decision, execution, verification; không raw secret; nguồn và timestamps. |
| FR-CACHE-01 | P1 | M6 | Cache metrics | Hits/misses per layer, source/time, delta counters; reset-safe; not available != zero. |
| FR-CACHE-02 | P1 | M6 | Hit ratio | hits/(hits+misses) trong cùng scope/window; denom zero → null; CDN status khác báo riêng. |
| FR-CACHE-03 | P1 | M6 | CDN analytics | Cloudflare connector read-only theo zone được cấp; cache status, origin request/bytes nếu API/gói hỗ trợ. |
| FR-CACHE-04 | P1 | M6 | Evictions and latency | Redis exporter/approved provider metrics: evictions, expirations, memory, latency nếu có; không đọc key values. |
| FR-CACHE-05 | P1 | M6 | AI cache recommendation | Correlate hit ratio, origin latency, DB query metrics; hypothesis evidence, no automatic TTL changes. |
| FR-PERF-01 | P1 | M7 | Test profile | Operator chọn registered target, fixed scenario template, bounded VU/duration, thresholds; không arbitrary script/URL. |
| FR-PERF-02 | P1 | M7 | Target authorization | Admin đăng ký sandbox target do mình kiểm soát, verify ownership and network allowlist; expires/revocable; no public/production target in baseline. |
| FR-PERF-03 | P1 | M7 | Controlled execution | Approver độc lập duyệt immutable test config; isolated runner revalidates target/policy, budget and single run per env; no AI initiation. |
| FR-PERF-04 | P1 | M7 | Monitoring results | Polling progress; record requested/actual load, throughput, errors, P50/P95/P99, duration, generator saturation and SLO pass/fail. |
| FR-PERF-05 | P1 | M7 | Cancellation and limits | Kill switch, timeout, bounded requests/resources, abort on health guardrail; revoked target stops future calls; partial result labeled. |
| FR-PERF-06 | P1 | M7 | Comparison | Compare runs only comparable environment/config/workload/window/cache state; differences disclosed; no false improvement claim. |
| FR-PERF-07 | P1 | M7 | AI bottleneck analysis | Read-only summary + observed infra time series and evidence; distinguish correlation and cause; no run execution tool. |
| FR-SCALE-01 | P1 | M7 | Scaling telemetry | K8s HPA desired/current replicas, conditions, CPU/memory if available; AWS ASG later read-only. |
| FR-SCALE-02 | P1 | M7 | Scaling evaluation | Correlate approved test run with scaling timeline, stabilization, error rate; no guarantee of scaling; no auto changes. |
| FR-SEC-01 | P1 | M8 | Security event ingest | Read-only WAF/edge provider event or synthetic replay; record provenance, event time, classification and blocked/allowed status; mask sensitive fields. |
| FR-SEC-02 | P1 | M8 | Traffic anomaly | Compare equivalent time windows and baseline; insufficient baseline → unknown; annotate known test/deploy/campaign events. |
| FR-SEC-03 | P1 | M8 | Suspected DDoS analysis | Evidence-based suspected/confirmed-by-provider/benign/inconclusive; traffic spike alone not confirmation; no attack generation. |
| FR-SEC-04 | P1 | M8 | WAF analytics | Aggregated matches/actions/source, limited by provider capability and permissions; no arbitrary rule mutation. |
| FR-SEC-05 | P1 | M8 | Defensive recommendation | Review WAF, existing limits, origin health and escalation; confidence and supporting evidence; no autonomous security action. |
| FR-27 | P1 | M8 | Runbook retrieval | Optional RAG with document version, scoped retrieval, citations, redaction; text never grants authority. |
| FR-28 | P1 | M8 | GitHub integration | Read-only deployment metadata and commit reference scoped repository; correlation not proof. |
| FR-29 | P1 | M8 | AWS integration | AssumeRole scoped account/region/resource, EC2/CloudWatch read-only; no mutation. |
| FR-30 | P1 | M8 | GitOps remediation | Optional PR-only desired-state change, separate policy/approval; branch protection and human merge; verification via sync/rollout. Requires ADR before enabling write. |
| FR-32 | P1 | M8 | Notifications | Optional configured destination, bounded retries, no sensitive logs, audit delivery. |

## 4. Use cases

| UC | Actor / precondition | Happy path | Alternate / failure | Result |
|---|---|---|---|---|
| UC01 Sign in | Active user | Credentials → session → choose scoped project/env | Invalid credentials, rate limit, disabled account | Session cookie, no secret log |
| UC02 Connect environment | Admin, network route exists | Create project/env → select K8s/metrics/logs/webhook → secret ref → test → discover → confirm mappings | TLS/auth fail, partial connector, stale mapping, no route | Capability list and scoped resources; no invented data |
| UC03 Alert incident | Alertmanager authenticated | Validate → dedup episode → create/update incident → enqueue investigation if policy auto-investigate | Duplicate, resolved before firing, invalid signature, queue outage | durable 202, no duplicate job, resolved alert independent |
| UC04 Manual investigation | Operator, valid incident | Start run → read tools → evidence → RCA → review | Budget, unavailable connector, cancellation, prompt injection | run terminal; RCA partial or inconclusive where necessary |
| UC05 ChatOps | Operator, scoped env | Send question → assistant selects read tools → cite evidence | Missing connector, unrelated question, request to mutate | answer and evidence or refusal/limit; no write |
| UC06 Propose and approve | Operator, Approver distinct | Review draft → confirm proposal → immutable request → approve → outbox | Denied, expired, changed policy, self-approval | one decision or expiry, no bypass |
| UC07 Remediate and verify | Executor, valid approval | Claim → check fresh target and policy → restart → verify readiness + symptom → report | UID changed, conflict, unknown response, no metrics | rejected or UNKNOWN/reconcile or verification; no blind retry |
| UC08 Close/report | Operator, RESOLVED or false-positive/cancel reason | Review evidence → close with version → export | conflict, unresolved with no permitted reason | immutable closed history, new incident if recurrence |
| UC09 Cache analytics | Viewer/Operator, Redis/CDN connector | Choose layer/time → query → compute delta ratio → AI analysis if asked | missing/zero denominator/reset, provider quota | nullable values, evidence and recommendations |
| UC10 Performance Lab | Operator/Approver, verified sandbox | Configure allowed template → approve → runner preflight → run → collect results → compare/analyze | expired target, cancel, health stop, generator saturated | terminal test and partial/full report, no arbitrary traffic |
| UC11 Scaling evaluation | Operator, approved test/HPA telemetry | align timestamps → read replica changes → compare SLO and stability | no HPA, sparse telemetry | observed metrics, inconclusive when needed |
| UC12 Security event | Viewer/Operator, WAF source or replay | ingest → baseline → correlate events → triage and defensive advice | provider inaccessible, normal spike, known load test | classification provenance, no autonomous attack or WAF mutation |
| UC13 Runbook / cloud | Operator, enabled P1 integration | scoped search or resource read → evidence → citation | absent capability, revoked access | no authority elevation |

## 5. Business rules and state invariants
- BR01 Server resolves workspace/project/environment and integration scope before every operation, including worker jobs. Model cannot choose identity or expand scope. Cross-scope evidence/action impossible at API and DB reference level.
- BR02 Alert episode has stable fingerprint + startsAt, repeated firing updates last_seen/count; resolved event does not resolve incident. Closed incident is immutable; recurrence creates new incident.
- BR03 UTC timestamps include observed_at and ingested_at; UI shows selected timezone. Missing/stale/denied are distinct from zero and healthy.
- BR04 Evidence append-only and redacted before persistence/LLM. Source timestamp, capability, query ID, scope, truncation and limitations preserved. RCA claims require valid evidence; confidence qualitative only.
- BR05 Session + CSRF; no credentials returned, no direct executor endpoint. Separate roles. User can revoke credentials; pending execution fails revalidation.
- BR06 Approval bound to payload hash, requester, target UID, policy version, expected target state, expiration. One independent decision. Changed payload requires new proposal. Agent cannot approve.
- BR07 Only sandbox, non-GitOps, explicitly allowlisted Deployment restart in R1. One in-flight action per incident and target; cooldown 10 min. External write not exactly-once, UNKNOWN reconciled manually.
- BR08 Recovery requires expected ready replicas and symptom-specific healthy evidence across 3 configured windows; insufficient metrics → INCONCLUSIVE. Only operator closes after verified recovery or permitted false-positive/cancelled reason.
- BR09 Agent tool budget default 8 calls, 90s wall time, max 2 retries on transient read errors within budget, max window 1h, 500 points / 100 log rows per query. Config may tighten. No arbitrary code/network/write tool.
- BR10 Performance runner only sandbox registered and verified target, fixed bounded profiles, approved config, global cap, resource quotas, rate cap, timeout, stop on failed preflight/revocation/health limit; no public targets/production or untrusted scripts. Data replay not attack traffic.
- BR11 Cache ratio scope-specific, delta counters with reset handling, null on missing/zero. Do not sum cache hit ratios of different layers or claim avoided origin traffic without evidence.
- BR12 Security suspected not confirmed solely on anomaly; provider-confirmed label requires provider signal; known test windows shown. No private user identification from logs.
- BR13 HTTP idempotency for job creation, action and test submission; same key + same request returns original result; different request 409. DB outbox transactional and at-least-once; consumer dedup.
- BR14 GitOps-managed resources no direct mutation; optional P1 PR-based only after additional approved ADR. No AWS mutation in baseline.

## 6. NFR and quality attributes
| ID | Requirement / acceptance target |
|---|---|
| NFR01 | UI accessible keyboard, focus visible, AA contrast target, status not color only; responsive 360–1440px. |
| NFR02 | API baseline local p95 < 500ms for ordinary DB list/read at 20 concurrent demo sessions, exclude external provider/LLM jobs; measure with dataset/host documented. |
| NFR03 | Job creation responds 202 after durable commit; UI polls every 2–5s when active, backs off on errors; no busy loop. |
| NFR04 | Timeouts, bounded retries, exponential backoff+jitter for reads; no blind retries for external mutation. |
| NFR05 | Isolation: zero cross-scope read/write in tests; zero unauthorized mutations/traffic. |
| NFR06 | TLS production-like network, encrypted credential store, no token in browser/log/LLM; rotate/revoke tested. |
| NFR07 | Audit immutable via app, structured correlation IDs; health checks and metrics, no high-cardinality sensitive labels. |
| NFR08 | Data minimization: evidence 30d, job/result 90d, audit 180d default; admin-controlled retention, safe purge excludes active/legal hold; no raw entire telemetry storage. |
| NFR09 | Backup encrypted local DB; target RPO 24h/RTO 2h for demo; restore drill, report measured values. |
| NFR10 | Local reproducible Docker + k3d/Helm; no required paid cloud or LLM for deterministic CI. |
| NFR11 | Test/agent workload capped; provider token budget and timeout; cost recorded if pricing known else unknown. |
| NFR12 | Code typed, migrations versioned, lint/type/unit/integration/E2E gates; no critical known security defects at release. |
| NFR13 | Integration connector supports partial data, rate limits, schema version; failure visible, target app not dependent on OpsPilot. |

## 7. Traceability and release
See `contracts/traceability.csv`, `13_ACCEPTANCE.md`, `12_IMPLEMENTATION.md`. FR numbers preserve original 1–32 meanings as applicable; FR33–39 added. Feature flags default off for P1 not yet verified. No claim of commercial SLA, production safety, or results. Functional scope beyond baseline needs ADR.
