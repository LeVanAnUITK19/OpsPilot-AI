# DevOps, cloud and deployment design

## Local-first topology
Compose: web (same-origin reverse proxy), api, postgres, redis, relay, investigator, discovery/verification worker; executor separately configured only when sandbox available; P1 runner controller optional. Bind public ports to localhost; DB/Redis internal only. Healthchecks with dependency readiness, no hardcoded credentials. Use named volumes, migration job before app starts; `.env.example` non-secret placeholders. k3d/K3s Helm: namespace opspilot for application, monitoring for Prometheus/Loki/Alertmanager/Grafana, demo-a/demo-b workloads, scoped RBAC. If Compose outside k3d, explicit private route/DNS, do not use localhost inside containers for host services. Full Helm release for reproducible E2E. Network policy implementation depends on CNI support; verify enforcement rather than just manifests. Apply deny by default except required DNS, DB/broker, private target API, approved LLM. Dedicated test runner namespace and quotas; executor separate SA. No production endpoints.

```mermaid
flowchart LR
 Internet[Browser] --> Ingress[HTTPS ingress]
 subgraph VPC[Private network / local k3d]
 Ingress --> Web[Web/API]
 Web --> DB[(Postgres private)]
 Web --> Redis[(Redis private)]
 Redis --> Agent[Agent worker]
 Redis --> Exec[Executor]
 Agent --> Mon[Prometheus / Loki]
 Agent --> K[Kubernetes API read]
 Exec --> K
 Mon --> Demo[Demo namespaces]
 AM[Alertmanager] --> Web
 end
 Agent --> LLM[Approved LLM HTTPS]
```

## AWS extension (optional; costs require explicit approval)
Single region (select based on budget), VPC across 2 AZ if justified, public ingress ALB/TLS, private EC2 K3s workloads (or private networking alternative reviewed), ECR, S3 encrypted Terraform state and backups, CloudWatch, IAM roles. NAT gateway/ALB/EC2/EBS/ECR/IPv4 costs may accrue idle; choose minimal sandbox topology and document tradeoffs. Do not claim HA with one node or a single DB. Terraform modules vpc, iam, ecr, compute, storage; state bootstrap separate, encrypt, version, lock using supported mechanism verified for pinned Terraform version. No hardcoded account IDs, region or access keys. Use OIDC GitHub Actions role with repo/ref trust and least privilege. Ansible configures K3s only if chosen; secrets external. No automatic terraform apply/destroy, require approval and plan review; teardown checklist checks EC2, EBS, IPs, NAT, ALB, snapshots, ECR and billing. No use of existing AWS credentials without permission.

## CI/CD gates
PR: lint/format check (Ruff, frontend ESLint), type check (mypy or pyright, tsc), unit tests, Postgres/Redis integration, OpenAPI/schema lint, migration fresh DB, mock agent evaluation, UI tests, secret scan, dependency/IaC scan, Docker build/image scan. Critical findings block release (document exception process, no suppress silently). On approved main merge build immutable image by commit SHA, record digest/SBOM, push to registry only when configured and authorized. Deploy via Helm values Git PR, human approval, Argo CD sync, smoke checks and rollback plan. PR preview/local CI doesn't require paid LLM or AWS. Rollback app via previous verified image; schema migration forward-compatible; DB restore only under approved recovery plan. GitOps-managed demo deployments excluded from direct restart.

## Observability of OpsPilot itself
Structured JSON logs with request/job/trace ID, env ID only in logs where authorized, no secrets. Prometheus internal metrics: HTTP request count/duration/status, queue depth and job age, investigation outcome/duration/tool error counts, executor outcome, verification, perf runner status, connector health. Avoid high-cardinality labels (user IDs, incident IDs, raw URLs); traces optional OTel with redaction. Dashboards and alerts: API error rate, DB/Redis readiness, stale outbox, worker heartbeat, source unhealthy, LLM failures, job timeouts. OpsPilot failure must not interrupt target app. Retention/backup config local 24h target RPO and 2h target RTO, test restore and record measured results. Resource requests/limits and liveness/readiness per runtime; no privileged containers, non-root, read-only root FS where possible, explicit temp volume. CI build uses lockfiles and pinned base images. No public Grafana/DB/Redis/internal metrics without authentication/private route.
