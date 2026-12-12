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

## Release gates and recovery

The release rehearsal checks the app behavior and records supplemental measurements. See [PLANS.md](../PLANS.md) and [requirements traceability](../contracts/traceability.csv) for exact coverage and remaining release gates. The local rehearsal uses a redeployable Docker image and an encrypted PostgreSQL archive. The recovery drill restores into a fresh database on the fixture PostgreSQL server and verifies the application with a separate API instance. Real disaster recovery also depends on the availability of backup storage and a replacement server.

Use a verified prior application image for an application rollback. Restore a database copy only as a separate recovery operation after preserving the current state and verifying the target. The rehearsal automates these checks only for its disposable database.
