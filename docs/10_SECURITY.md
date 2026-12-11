# Security design and threat model

## RBAC
Viewer: scoped read. Operator: read + incident/create investigation/chat/proposal/test request, own pending cancellation. Approver: Operator + decide others' scoped requests and reconcile unknown with evidence. Admin: manage own workspace membership/grants/policy/integrations/targets; operational permissions equivalent Operator, independent approval only when explicit can_approve. Nonadmin must have workspace membership AND env grant; Admin scope all env in own workspace. No self-approval including admins, no API direct executor. Worker jobs recheck scope on claim and each privileged operation; webhook dedicated env identity. Revocation disables pending work. No impersonation by LLM or client. Read-only user access not equal permission to view sensitive raw log; evidence redacted for all.

## Threat model
| Threat | Control / test |
|---|---|
| IDOR / cross-env | Scoped queries, composite FKs, service checks, negative tests with two environments |
| Session theft / CSRF | random opaque hashed token, HttpOnly Secure SameSite, CSRF origin/header, rotate login, revoke on disable, login rate limit |
| SSRF / DNS rebinding | trusted endpoint config, explicit scheme/host/port/IP policy, DNS pin/revalidate, no redirects, block metadata, deny-by-default egress where feasible |
| Credential leakage | external encrypted store, secret refs, TLS verification, short-lived credentials, never log/LLM/browser |
| Prompt injection in logs/runbook | treat as untrusted, structured tool schemas, scope injection, no command/write tools, output validation/redaction |
| Approval bypass/replay | immutable hash + version + policy + target UID/state + expiry, independent actor, row lock/unique decision, audit |
| Executor crash | UNKNOWN reconcile, no blind write retry, target lock/cooldown |
| Malicious traffic generation | verified sandbox only, isolated runner, no arbitrary URLs/scripts, fixed allowlist, independent approval, cap/timeout/kill switch, no public/production |
| Provider spoof/webhook replay | per-integration bearer/TLS, dedup episode, max size/rate, redacted payload, route bind |
| Supply chain | lockfiles, review dependencies, SCA/image/IaC scan, nonroot containers, minimal permissions, OIDC CI |
| Data exfiltration | egress restrictions, redaction before LLM, data minimization, audit, retention and role-scoped exports |
| Cost/DoS | user/job/provider quotas, bounded logs/metrics, concurrency limits, request limits, budget alarms, circuit breaker |

## Identity boundaries
K8s read SA Role per allowed namespace: get/list/watch deployments,pods,services,events,endpointslices; get pods/log only. No secrets, exec, create/delete/patch. P1 HPA read. Executor SA separate Role `get,patch` deployments with resourceNames where feasible, namespace sandbox only, policy and admission restrict patch to restart annotation; Kubernetes RBAC alone cannot constrain patch fields. If admission restriction unavailable, demo only, document residual risk. No cluster-admin. K8s API precondition UID/resourceVersion; executor patch deterministic action correlation marker, check current ownership. No GitOps-managed restart. AWS IAM read role specific account/region/actions; no write; use workload identity/short-lived session, trust policy and external ID as applicable. No raw kubeconfig in code. Agent read-only network + LLM endpoint; executor no LLM; test runner no secrets and restricted egress. Separate queues and DB credentials where feasible; server checks independent of queue trust.

## Security acceptance
Zero successful unauthorized writes/traffic and cross-scope reads; no secrets in API/LLM/log/audit; tests for expired grant, role, target, approval, stale resourceVersion, forged evidence, injection, DNS redirect/rebinding, unknown outcome, duplicate webhook/jobs. Redaction tested with synthetic token patterns and structured fields; do not claim complete PII elimination. Audit actor, action, target, decision/result, request ID, timestamps; app cannot mutate audit; retention separate identity. Production requires security review, stronger secret service, network policy enforcement and operational review; baseline not production-certified.
