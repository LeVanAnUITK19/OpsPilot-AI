# REST API specification

Canonical machine-readable contract: `../contracts/openapi.yaml` (OpenAPI 3.1). Prefix `/api/v1`. P1 routes disabled until verified. The file describes request and response schemas, role checks are specified here and security design. JSON UTF-8, UUID, ISO 8601 UTC. Response objects unwrapped; list `{items,page,size,total}`, page 1, default 25 max 100; stable order created_at DESC, id DESC; timeline ascending. Errors `{error:{code,message,request_id,details?}}`, no stack trace, credential or provider response. `X-Request-ID` response header. `GET /auth/me` returns user and fresh CSRF token, not session cookie value. Login sets opaque Secure HttpOnly SameSite cookie (local HTTP only on localhost), mutations require X-CSRF-Token and origin check, logout revokes; webhook uses separate bearer identity. `Idempotency-Key` for creation/async jobs: namespace actor + route + scope, payload canonical hash; replay returns original status/body; mismatch 409. Use `version` for optimistic concurrency (409 on mismatch).

## Access rules
| Route family | Read | Write |
|---|---|---|
| auth | self | login/logout self |
| workspaces/projects/environments | membership+scope | Admin in workspace |
| admin users/grants/policies/audit | Admin only | Admin; audit read-only |
| integrations/service-mappings | scoped members | Admin; discover/test/revoke |
| resources/dashboard | scoped members | none |
| webhook | dedicated identity bound to integration | webhook only |
| incidents/investigations/evidence/report | scoped members | Operator+ within env; closed immutable |
| chat | session owner (or explicit admin audit access per policy) | owner Operator+ |
| actions | scoped members | Operator proposal, independent Approver decision, Operator own cancel; Approver/Admin with approver grant reconcile only with evidence; executor private |
| verification | scoped members | Operator+ manual verification |
| performance targets | scoped members | Admin register/verify/revoke |
| performance runs | scoped members | Operator submit/cancel own; independent Approver decide; runner private |
| analytics/security | scoped members | Operator review security; provider-confirmed cannot be manually asserted |
| runbooks | scoped members | Admin ingest/version; no secret |
| jobs | initiating actor or authorized scoped operator | none; domain-specific cancellation |

For every path ID load resource using authorized scoped query, not global lookup then returning metadata. For missing and out-of-scope return 404; valid scope but insufficient role 403. Derived env IDs are authoritative. Never expose secret_ref itself in response. Disabled module returns 404 with FEATURE_DISABLED for authorized users; UI hides nav or shows roadmap, not fabricated data.

## Request examples
Create incident:
```json
{"environment_id":"11111111-1111-4111-8111-111111111111","title":"Payment service error rate increased","severity":"SEV2","window":{"start":"2026-12-11T03:00:00Z","end":"2026-12-11T03:15:00Z"}}
```
`POST /incidents/{id}/investigations` body `{}` uses incident time window. 202 after commit:
```json
{"id":"22222222-2222-4222-8222-222222222222","state":"QUEUED","poll_url":"/api/v1/investigations/22222222-2222-4222-8222-222222222222"}
```
`POST /actions/{id}/decision` accepts decision, reason, version, payload_hash (as displayed from server; never calculated by frontend); performance decision uses same field name `payload_hash` containing the run's `config_hash`. Server rechecks hash and grants. Approving triggers durable queue, not immediate synchronous success. `POST /actions/{id}/reconcile` accepts version/reason and requires referenced verification/observed state recorded in incident before unblocking UNKNOWN; does not convert historic execution to success.

## Status codes and error codes
| HTTP | codes / semantics |
|---|---|
| 400 | INVALID_REQUEST / INVALID_WEBHOOK |
| 401 | AUTH_REQUIRED / INVALID_CREDENTIALS / INVALID_WEBHOOK_TOKEN |
| 403 | FORBIDDEN / CSRF_FAILED / POLICY_DENIED / TARGET_NOT_AUTHORIZED |
| 404 | NOT_FOUND / FEATURE_DISABLED |
| 409 | INVALID_STATE / VERSION_CONFLICT / IDEMPOTENCY_CONFLICT / ACTIVE_RUN_EXISTS / TARGET_CHANGED / APPROVAL_EXPIRED |
| 422 | VALIDATION_ERROR / UNSUPPORTED_CAPABILITY / INVALID_WINDOW / INVALID_MAPPING |
| 429 | RATE_LIMITED / QUOTA_EXCEEDED (Retry-After where known) |
| 503 | DEPENDENCY_UNAVAILABLE (don't expose backend stack trace) |

## Async and partial data
- Domain job create 202 returns ID/state/poll_url. Discover uses generic `/jobs/{id}`, other paths poll domain objects. A generic job record is durable; relay idempotency key links the job. Poll 2–5 sec, backoff on error, stop on terminal.
- Metrics `value:null` with EMPTY/STALE/UNAVAILABLE/DENIED rather than 0. Dashboard partial data can return 200 with statuses; total dependency failure may be 503.
- Integration test is bounded synchronous (10s default). Config/provider-specific JSON validated by typed connector schema. Stored secret refs never returned; rotate via integration update, re-test before activation.
- Webhook payload authenticated and size-limited, provider may send additional fields; accept only validated fields. Missing fingerprint derived from canonical stable labels, not annotations. Alert last_event_at derived from startsAt for firing, endsAt for resolved; stale events cannot revert newer resolved; same-time conflict resolved wins. 202 after durable transaction. Limit batches and reject invalid batch atomically.
- Health live process only; readiness verifies required DB/broker dependencies without expensive LLM call. Internal `/metrics` separate from public API prefix; ingress excludes it.
- Contract intentionally does not define external providers' APIs, advanced GitOps write or Collector; verify their current docs and add explicit contract before implementation. Use OpenAPI schema validation and generate typed client after M0.
