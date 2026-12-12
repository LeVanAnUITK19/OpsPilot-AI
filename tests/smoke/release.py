"""Release acceptance using only the disposable provider stack."""

import argparse
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from typing import Any
from urllib.request import Request, urlopen

from agents import begin, create_incident, wait_run
from identity import ADMIN, Client, query
from remediation import decision, invite, login, make_proposal, wait_action, wait_verification

ROOT = Path(os.environ["OPSPILOT_M2_FIXTURES"])
PRIVATE = Path(os.environ["OPSPILOT_RELEASE_PRIVATE"])
OUTPUT = Path(os.environ["OPSPILOT_RELEASE_OUTPUT"])
TITLE = "SandboxReleaseAlert"
MAPPING_PROBE = "SandboxMappingProbe"


def read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, value: object, mode: int = 0o600) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path.chmod(mode)


def assert_mapping_denials(
    admin: Client, env: str, alternate: str, metrics: str, connector: str, bearer: str
) -> None:
    def map_service(service: str) -> None:
        row = admin.request(
            "/service-mappings",
            200,
            method="PUT",
            body={
                "resource_id": alternate,
                "source_integration_id": metrics,
                "selectors": {"namespace": "demo-a", "service": service},
            },
        )
        assert row["verified_at"]

    def sends_unbound_alert(service: str) -> None:
        request = Request(
            f"http://127.0.0.1:18082/api/v1/webhooks/alertmanager/{connector}",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
            data=json.dumps(
                {
                    "alerts": [
                        {
                            "status": "firing",
                            "startsAt": datetime.now(UTC).isoformat(),
                            "labels": {
                                "alertname": MAPPING_PROBE,
                                "namespace": "demo-a",
                                "service": service,
                            },
                        }
                    ]
                }
            ).encode(),
        )
        with urlopen(request, timeout=5) as reply:
            assert reply.status == 202

    sends_unbound_alert("unmapped-fixture")
    map_service("restart-fixture")
    sends_unbound_alert("restart-fixture")
    map_service("sample")
    rows = admin.request(query("/incidents", environment_id=env), 200)["items"]
    probes = [row for row in rows if row["title"] == MAPPING_PROBE]
    assert len(probes) == 2 and all(row["resource_id"] is None for row in probes)


def prepare(admin: Client) -> None:
    env = read(ROOT / "test-state.json")["environment"]
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    resources = admin.request(query("/resources", environment_id=env, size=100), 200)["items"]
    resource = next(
        row for row in resources if row["kind"] == "Deployment" and row["name"] == "restart-fixture"
    )
    sample = next(
        row for row in resources if row["kind"] == "Deployment" and row["name"] == "sample"
    )
    sources = admin.request(query("/integrations", environment_id=env), 200)["items"]
    kube = next(row for row in sources if row["kind"] == "KUBERNETES")
    prom = next(row for row in sources if row["kind"] == "PROMETHEUS")
    mapping = admin.request(
        "/service-mappings",
        200,
        method="PUT",
        body={
            "resource_id": resource["id"],
            "source_integration_id": prom["id"],
            "selectors": {"namespace": "demo-a", "service": "restart-fixture"},
        },
    )
    assert mapping["verified_at"]
    executor = Path(os.environ["OPSPILOT_EXEC_FIXTURES"])
    save(
        executor / "policy.json",
        [
            {
                "environment_id": env,
                "kind": "KUBERNETES",
                "origin": kube["endpoint"],
                "networks": [os.environ["OPSPILOT_M2_CIDR"]],
                "namespaces": ["demo-a"],
                "secret_refs": ["local-vault://executor"],
                "ca_file": "/executor/kube-ca.crt",
            }
        ],
        0o644,
    )
    admin.request(
        "/admin/policies",
        201,
        method="POST",
        body={
            "environment_id": env,
            "config": {
                "remediation": {
                    "enabled": True,
                    "allowed_resource_ids": [resource["id"]],
                    "allowed_actions": ["restart_deployment"],
                }
            },
        },
    )
    vault = ROOT / "alertmanager" / env
    vault.mkdir(mode=0o755, parents=True)
    bearer = token_urlsafe(36)
    for path in (vault / "release", PRIVATE / "receiver" / "bearer"):
        path.write_text(bearer, encoding="ascii")
        path.chmod(0o644)
    connector = admin.request(
        "/integrations",
        201,
        method="POST",
        body={
            "environment_id": env,
            "kind": "ALERTMANAGER",
            "name": "Release Alertmanager",
            "config": {"namespace_allowlist": ["demo-a"], "alert_names": [TITLE, MAPPING_PROBE]},
            "secret_ref": f"local-vault://alertmanager/{env}/release",
        },
    )
    assert_mapping_denials(admin, env, sample["id"], prom["id"], connector["id"], bearer)
    (PRIVATE / "receiver" / "alertmanager.yml").write_text(
        f"""route:
  receiver: opspilot
  group_by: [alertname, namespace, service]
  group_wait: 1s
  group_interval: 5s
receivers:
  - name: opspilot
    webhook_configs:
      - url: http://web:8080/api/v1/webhooks/alertmanager/{connector["id"]}
        http_config:
          authorization:
            credentials_file: /release/bearer
""",
        encoding="utf-8",
    )
    project = admin.request(query("/projects", workspace_id=workspace), 200)["items"][0]["id"]
    other = next(
        row["id"]
        for row in admin.request(query("/environments", project_id=project), 200)["items"]
        if row["id"] != env
    )
    _, proposer, proposer_password = invite(admin, workspace, env, "APPROVER", "release-proposer")
    _, approver, approver_password = invite(admin, workspace, env, "APPROVER", "release-approver")
    _, viewer, viewer_password = invite(admin, workspace, other, "VIEWER", "release-viewer-b")
    save(
        PRIVATE / "state.json",
        {
            "workspace": workspace,
            "env": env,
            "other": other,
            "resource": resource["id"],
            "connector": connector["id"],
            "proposer": [proposer, proposer_password],
            "approver": [approver, approver_password],
            "viewer": [viewer, viewer_password],
        },
    )


def exercise(admin: Client) -> None:
    state = read(PRIVATE / "state.json")
    env, other, resource = (state[key] for key in ("env", "other", "resource"))
    proposer, approver, viewer = (
        login(*state[role]) for role in ("proposer", "approver", "viewer")
    )
    for _ in range(35):
        active = admin.request(query("/incidents", environment_id=env), 200)["items"]
        if incident := next((row for row in active if row["title"] == TITLE), None):
            break
        time.sleep(1)
    else:
        raise AssertionError("Alertmanager delivery did not reach the release sandbox")
    assert incident["resource_id"] == resource, incident
    path = f"/incidents/{incident['id']}"
    opened = admin.request(path + "/timeline", 200)["items"][0]["payload"]
    assert opened["source"] == "ALERTMANAGER" and opened["integration_id"] == state["connector"]
    assert viewer.request(query("/incidents", environment_id=other), 200)["total"] == 0
    viewer.request(path, 404)
    viewer.request(query("/incidents", environment_id=env), 404)
    started = time.monotonic()
    run = wait_run(
        proposer,
        begin(proposer, incident["id"], "Investigate workload readiness")["id"],
        "SUCCEEDED",
    )
    elapsed = time.monotonic() - started
    evidence = proposer.request(f"/investigations/{run['id']}/evidence", 200)["items"]
    by_id = {row["id"]: row for row in evidence}
    refs = [
        ref
        for hypothesis in run["rca"]["hypotheses"]
        for ref in hypothesis["supporting_evidence_ids"]
    ]
    if not refs:
        assert run["rca"]["status"] == "INCONCLUSIVE"
    for row in evidence:
        encoded = json.dumps(
            row["content"], sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
        assert hashlib.sha256(encoded).hexdigest() == row["content_hash"]
        assert row["environment_id"] == env
        viewer.request(f"/evidence/{row['id']}", 404)
    assert all(
        ref in by_id and by_id[ref]["content"]["status"] in {"OK", "TRUNCATED"} for ref in refs
    )
    usable = next(
        row
        for row in evidence
        if row["content"]["tool"] == "get_resource_health" and row["content"]["status"] == "OK"
    )
    proposal = make_proposal(
        proposer,
        incident["id"],
        {
            "resource_id": resource,
            "action_type": "restart_deployment",
            "reason": "Release rehearsal with scoped readiness evidence",
            "expected_outcome": "Available replicas across the verification windows",
            "evidence_ids": [usable["id"]],
            "verification_profile": "WORKLOAD_READINESS",
        },
    )
    decision(proposer, proposal, "APPROVE", 403, "FORBIDDEN")
    viewer.request(f"/actions/{proposal['id']}", 404)
    assert decision(approver, proposal, "APPROVE")["status"] == "APPROVED"
    action = wait_action(proposer, proposal["id"], "SUCCEEDED")
    assert action["execution"]["result"]["correlation_id"] == proposal["id"]
    timeline = proposer.request(path + "/timeline", 200)["items"]
    applied = next(row for row in timeline if row["event_type"] == "ACTION_SUCCEEDED")
    verify_id = applied["payload"]["verification_id"]
    verify = wait_verification(proposer, f"/verifications/{verify_id}", "PASSED")
    assert all(item["status"] == "PASSED" for item in verify["checks"])
    assert len({item["window_start"] for item in verify["checks"]}) == 3
    resolved = proposer.request(path, 200)
    assert resolved["status"] == "RESOLVED"
    closed = proposer.request(
        path + "/close",
        200,
        method="POST",
        body={
            "version": resolved["version"],
            "disposition": "RECOVERED",
            "reason": "Verified sandbox rollout",
        },
    )
    assert closed["status"] == "CLOSED"
    report = proposer.request(path + "/report", 200)
    assert report == proposer.request(path + "/report", 200)
    structured = report["report_json"]
    assert all(structured[key] for key in ("evidence", "assessments", "verifications", "actions"))
    viewer.request(path + "/report", 404)
    save(
        PRIVATE / "state.json",
        {
            **state,
            "incident": incident["id"],
            "run": run["id"],
            "verification": verify_id,
            "action": proposal["id"],
        },
    )
    save(
        OUTPUT / "journey.json",
        {
            "alert_source": "Alertmanager",
            "final_incident_status": closed["status"],
            "verification": verify["state"],
            "verification_windows": len(verify["checks"]),
            "foreign_environment_denied": True,
            "self_approval_denied": True,
            "rca_status": run["rca"]["status"],
            "rca_seconds": round(elapsed, 3),
            "evidence_count": len(evidence),
            "validated_rca_citations": len(refs),
            "tool_statuses": {row["content"]["tool"]: row["content"]["status"] for row in evidence},
        },
    )
    print("R1: real Alertmanager delivery through investigation, independent approval and export")


def benchmark(admin: Client) -> None:
    state = read(PRIVATE / "state.json")
    workspace, env = state["workspace"], state["env"]
    existing = admin.request(query("/incidents", environment_id=env), 200)["total"]
    for index in range(100 - existing):
        create_incident(admin, env, f"Benchmark history {index + 1:03}")
    sessions = [
        invite(admin, workspace, env, "VIEWER", f"release-benchmark-{index + 1:02}")[0].cookie()
        for index in range(20)
    ]
    incidents = admin.request(query("/incidents", environment_id=env, size=20), 200)["total"]
    assert len(set(sessions)) == 20 and incidents == 100
    save(
        PRIVATE / "sessions" / "input.json",
        {
            "environment": env,
            "sessions": sessions,
            "incidents": incidents,
        },
        0o644,
    )


def marker(admin: Client) -> None:
    state = read(PRIVATE / "state.json")
    record = create_incident(admin, state["env"], "Post-backup recovery drill marker")
    save(PRIVATE / "state.json", {**state, "after_backup": record["id"]})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("prepare", "exercise", "benchmark", "marker"))
    args = parser.parse_args()
    main_user = login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    step = {"prepare": prepare, "exercise": exercise, "benchmark": benchmark, "marker": marker}
    step[args.step](main_user)


if __name__ == "__main__":
    main()
