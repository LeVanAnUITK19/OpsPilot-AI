# Baseline v2.0 — 2026-12-11

Thay thế SRS 1.0 và các đề xuất rời rạc trước đó. Đặc tả này chưa được triển khai; mọi chỉ tiêu là tiêu chí hoặc mục tiêu. Không dùng lại schema/API cũ nếu khác baseline mới. Các ID FR-01–32 giữ ý nghĩa cốt lõi, điều chỉnh scope và ưu tiên; các ID mở rộng tách theo nhóm. M0 là foundation, không phải phát hành sản phẩm.

## Quyết định kiến trúc (ADR)

| ADR | Quyết định | Lý do / phương án bỏ qua |
|---|---|---|
| ADR-001 | Monorepo, modular monolith, API/agent/executor/test runner tách runtime | Không dùng microservices chỉ để trình diễn; phân quyền runtime vẫn độc lập |
| ADR-002 | Workspace → Project → Environment; mỗi environment chứa nhiều connector | Không hardcode TrekViet; một workspace bootstrap ở MVP, nhiều project/environment ngay từ MVP; SaaS đa tổ chức thương mại không thuộc MVP |
| ADR-003 | PostgreSQL là source of truth; Redis là broker, transactional outbox | Không dựa vào Redis để lưu trạng thái nghiệp vụ duy nhất; delivery at-least-once |
| ADR-004 | Session cookie opaque + CSRF, Argon2id | Thay đề xuất JWT rời rạc trong README cũ; không lưu token trong localStorage |
| ADR-005 | Agentless private network trước, Collector outbound sau | Không expose API nội bộ hoặc cấp kubeconfig admin |
| ADR-006 | Agent read-only, executor sandbox độc lập | Không cấp quyền shell, không cho AI phê duyệt hoặc trực tiếp tạo tải |
| ADR-007 | Polling UI P0; SSE/traces P1 nếu cần | Tránh triển khai realtime phức tạp trước nghiệp vụ |
| ADR-008 | Test runner sandbox, bounded templates, authorized targets | Không cho arbitrary URL/script/headers hoặc mô phỏng DDoS thật; security dùng telemetry replay |
| ADR-009 | UI English, dark-first, light theme theo tokens, desktop responsive | Bố cục công cụ kỹ thuật, không cần ảnh stock trong dashboard |
| ADR-010 | Local k3d/K3s trước AWS | Tối ưu chi phí; AWS deploy phải được duyệt và có teardown |
| ADR-011 | Không lưu toàn bộ raw metrics/logs | Lưu bounded evidence + nguồn, kết quả tổng hợp, TTL |
| ADR-012 | P0 chỉ restart Deployment sandbox không GitOps-managed | GitOps thay đổi qua PR/approval ở P1, không drift trạng thái |

## Release scope

- **R1 (P0; M0–M5):** auth, workspace/project/environment, connector K8s/Prometheus/Loki/Alertmanager, mapping, dashboard, incident, agent, approval, sandbox restart, verification, report, local Helm + CI + tests. Hai environment sandbox độc lập là acceptance bắt buộc.
- **R1.1 (P1; M6):** cache/Redis/CDN analytics, cache degradation investigation; provider capabilities and plan limits.
- **R1.2 (P1; M7):** Performance Lab + HPA evaluation; bounded k6 templates, test run comparison, AI analysis. No production test execution in baseline.
- **R1.3 (P1; M8):** defensive Security Center (WAF/traffic anomaly/replay), AWS read-only, GitHub metadata, optional Argo CD/GitOps, runbooks. Split PRs; independent flags.
- **R2 (P2; M9+):** private-network Collector, Docker connector, multi-tenant commercial SaaS, FinOps, advanced multi-agent/MCP. Not implemented by default; requires ADR and additional specification.
- Cloud deployment and portfolio release (M9) may be done after R1 without waiting for all P1. Local release is valid; no invented results.

## Contract authority

SRS governs business rules and priorities. `schema.sql` governs reference schema; `openapi.yaml` governs paths/payloads; `agent_tools.json` governs callable tool inputs. Security document imposes stricter rules where needed. UI mockup illustrates, never overrides contract. Conflicts: stop the affected task, record exact inconsistency and propose an ADR; do not silently pick a contract. P1 schema tables may be migrated in their milestone, not necessarily created in M0. SQL is a reference blueprint, translate to Alembic and verify on actual PostgreSQL. OpenAPI covers designed public API; external provider specifics must be verified at implementation time. No placeholders masquerading as working integrations.

## Deferred decisions

Choose exact supported dependencies/model/version and cloud account/region after checking compatibility; test with fake provider first. Production support, SSO, HA, legal data residency, pricing and commercial SLAs require separate review. All numeric limits in documents are initial conservative design defaults for sandbox, not measured results or production promises.
