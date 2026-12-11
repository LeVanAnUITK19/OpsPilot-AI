# Integration design and onboarding

OpsPilot is standalone. Admin registers workspace/project/env, connector config, secret reference, network and allowlist. MVP agentless private access: same cluster internal Service DNS, approved private route/VPN for separate cluster; never publish kube-apiserver/Prometheus/Loki to internet solely for OpsPilot. Partial connections supported; capability detection controls tool availability. All endpoints are examples, not deployed URLs.

## Connection wizard
1. Project/env name and stage. One workspace bootstrap, multiple projects/envs.
2. Choose connector K8s/Prometheus/Loki/Alertmanager; configure endpoint, CA, namespace/resource allowlist and secret ref. Endpoint may be omitted for in-cluster identity or webhook only.
3. Test route/TLS/auth/capabilities, display distinct statuses. Save as PENDING or DEGRADED if unavailable; require scope validation before enabling tools.
4. Discover permitted resources; confirm labels for each metric/log source. Mapping preview shows source and observed labels, never guess silently.
5. Configure Alertmanager receiver with generated webhook URL + per-integration bearer token stored in secret manager (one-time provision out of band). Verify synthetic test alert. Integration health and last check shown; revoke/rotate with audit.

## Connector contract
```python
from typing import Protocol
class Connector(Protocol):
    async def test_connection(self, context): ... # health, checks, capabilities
    async def discover_resources(self, context, cursor=None): ... # bounded page
    async def capabilities(self, context): ... # set of allowed capabilities
# Specialized ports: MetricsReader.query_template(context, resource_id, template, window)
# LogsReader.query_template(...); K8sReader.health/events/logs(...)
# Read-only connectors cannot expose executor methods.
```
Registry keyed by kind and capability, resolves integration_id and environment_id from ScopeContext. If multiple connectors support same capability, use verified resource mapping and explicit configured default; ambiguous → UNSUPPORTED_CAPABILITY/INVALID_MAPPING. Never fall back to another env. Timeouts, redaction, error taxonomy, retries and rate-limit budgets shared. Cache keys include env + integration + mapping version + template + window. Read identity never returned to model/browser.

## Provider onboarding matrix
| Connector | User supplies | Data/validation | Priority |
|---|---|---|---|
| K8s | in-cluster SA or private endpoint+CA+short-lived credential; namespace allowlist | get/list/watch pods, deployments, services, events, endpoint slices; bounded pod logs, HPA read P1 | P0 |
| Prometheus | private URL, auth ref, CA, metric profile | allowlisted templates; label mapping; check query and freshness | P0 |
| Loki | private URL, auth ref, tenant binding, CA | bounded LogQL templates and label mapping; no arbitrary tenant header | P0 |
| Alertmanager | receiver URL + secret bearer token, configured label routing | webhook ingest, episode dedup, resolved event | P0 |
| Redis | exporter or provider telemetry endpoint/auth ref | aggregate hit/miss/eviction/memory; no key reads | P1 |
| Cloudflare | scoped zone API token reference | cache/WAF analytics if plan/permissions support, limits shown | P1 |
| AWS | account/role ARN, region allowlist, external ID where needed | AssumeRole, EC2 status/CloudWatch, no mutations | P1 |
| GitHub | GitHub App install/reference and repo allowlist | metadata read, deploy links; no raw secrets | P1 |
| Argo CD | scoped auth, endpoint | read sync/health; PR-only GitOps write deferred ADR | P1 |
| Collector / Docker | enrollment/outbound device identity | not yet implemented; additional protocol design | P2 |

## Resource discovery and mapping
Kubernetes list in allowed namespaces, pages and limit, external_uid from metadata.uid, resource kind/name/namespace/labels. Mark resources stale only after successful full discovery; incomplete/denied does not delete or mark all healthy. Resource identity does not rely on name alone. Map Prometheus selectors and Loki selectors from admin verified metadata, e.g. `namespace=demo-a, service=payment-api`, ensure source scoped, escape label values, reject unsupported regex and label injection. Metric availability probe: query expected series and record missing. Never assume application instrumentation exists. Use K8s metrics exporter if present; request latency/error requires app instrumentation or ingress metrics. Health has source/time/status; no metrics → Unknown for that signal.

## Credentials and network
Secrets provisioned using local encrypted vault/file outside repo, or AWS Secrets Manager in cloud; config DB holds opaque references. For local bootstrap administrator populates approved references out-of-band, never plaintext JSON. Endpoint validation: allowlisted schemes/hosts/ports/routes, DNS resolution and revalidation, no redirect/unapproved IP, explicit internal network authorization, block metadata/link-local/loopback unless narrowly scoped local test design; private address is not automatically trusted. TLS verify; endpoint check after approval. Revoke credentials and inactivate integration; worker revalidates before each access. Rotate by testing candidate then atomic active reference switch and revoking old ref. Do not accept admin kubeconfig. Never expose provider token in UI after provisioning.

## Collector P2 boundary
Future lightweight outbound TLS/mTLS connector, enrolled via short-lived one-time token, per-device certificate, scoped RPC, heartbeat/lease/revocation, typed read commands, no shell and no direct write without new ADR. Not required for MVP; do not implement speculative remote execution.
