# OpsPilot AI release rehearsal

OpsPilot AI helps a team investigate an alert with scoped evidence, request a controlled sandbox restart, and document what was verified. The rehearsal runs the local product against Kubernetes, Prometheus, Loki and Alertmanager in a dedicated k3d and Docker Compose project. Alert inputs and user identities are synthetic.

## Demo walkthrough

| Step | What to show |
|---|---|
| 1. Alert lands in the sandbox | Open the incident timeline for `SandboxReleaseAlert`. The receiver records Alertmanager as the source. The exact namespace and service labels match one explicitly verified Deployment mapping. |
| 2. Investigate | Open the root cause assessment and its evidence. The availability check records the selected Kubernetes workload. The assessment exposes gaps and uncertainty. |
| 3. Independently approve the restart | Inspect the proposal and audit events. The same identity cannot approve its own request. Only a sandbox Deployment selected by policy can be restarted. |
| 4. Verify the recorded rollout | Review three readiness windows and the final verification. The fixture validates workload readiness. HTTP symptom recovery has a dedicated regression in the provider suite. |
| 5. Export and check isolation | Download the closed incident report. A second viewer can see only its own sandbox and receives a denied state for the first environment's incident. |

The [release rehearsal instructions](../README.md#release-rehearsal) reproduce the journey and capture actual application screens.

![The closed incident timeline with investigation, approval, execution and verification](../assets/portfolio/01-incident-timeline.png)

The assessment abstained because the fixture supplied workload readiness and insufficient evidence of a fault. Independent approval allowed the controlled restart. Three subsequent Kubernetes observations confirmed workload readiness before the incident closed.

![Recovery verification passes in three Kubernetes readiness windows](../assets/portfolio/03-verification.png)

[Investigation and evidence](../assets/portfolio/02-investigation.png) · [Exportable incident report](../assets/portfolio/04-incident-report.png) · [Mobile viewer scoped to the other sandbox](../assets/portfolio/05-mobile-isolation.png) · [Screenshot checksums](../assets/portfolio/SHA256SUMS) · [Recording job](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48939091186/job/150519452034)

## Benchmarks and recovery measurements

| Measure | Observed | Fixture or limitation |
|---|---|---|
| API latency, local WSL | p50 **48.46 ms**, p95 **127.92 ms**, p99 **203.10 ms** | 20 independent viewer sessions and 100 incidents. The first page returned 20 rows. All 240 measured requests returned HTTP 200 at 20.11 requests/s with zero dropped iterations. |
| API latency, GitHub-hosted Linux | p95 **48.26 ms** | Same test shape and 240 HTTP 200 responses. Host and network differ from WSL. |
| RCA fixture evaluation | **20/20** expected outcomes, including **5** inconclusive | Curated synthetic scenarios for the built-in deterministic assessor, with no external model. The result measures adherence to fixture labels. |
| Evidence checks | **15/15** valid cited references in the curated evaluation | The evaluator rejected a fabricated ID and abstained on denied evidence. The end-to-end incident stored three scoped evidence records and made no causal claim. |
| Tool outcomes in the local incident | **1 OK**, **2 valid empty** | Kubernetes readiness returned data. Kubernetes events and the Prometheus query returned no matching data for that incident window. |
| Backup recovery in CI | RPO **≤ 1.490 s**, RTO **4.622 s** | One marker written after the snapshot was absent from the restored copy. The counts and constraints matched and fresh sign-in recovered the incident and report. |
| Manual triage comparison and hosted model cost | Unmeasured | No timed human baseline or hosted model was used. |

The local API test ran on Ubuntu 24.04.4 in WSL with Docker Engine 29.1.3, Compose 5.1.4, 20 logical CPUs, and approximately 7.60 GiB available to Docker. k6 warmed each session once and then made 12 fixed, paced requests per session. The measurement covers one authenticated list endpoint through the reverse proxy with the default local database configuration. It excludes sign-in and LLM activity. [k6 scenario reference](https://grafana.com/docs/k6/latest/using-k6/scenarios/) · [CI measurements](https://github.com/LeVanAnUITK19/OpsPilot-AI/actions/runs/48939091186/job/150519452034)

## Release gates and recovery

The release rehearsal checks the app behavior and records supplemental measurements. The recovery drill uses an encrypted PostgreSQL archive and restores into a fresh database on the fixture server. A separate API instance checks login, denied access across environments and the restored report. The measured recovery time covers logical restore through API verification on that server. A full disaster exercise would also need replacement infrastructure and off-host backup storage. [Milestone evidence](../PLANS.md) · [Requirements traceability](../contracts/traceability.csv)

Use a verified prior application image for an application rollback. Restore a database copy only as a separate recovery operation after preserving the current state and verifying the target. The rehearsal automates these checks only for its disposable database.
