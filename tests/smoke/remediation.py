"""Exercise sandbox remediation against the disposable provider stack."""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from agents import begin, create_incident, wait_run
from identity import ADMIN, Client, query

ROOT = Path(os.environ["OPSPILOT_M2_FIXTURES"])


def login(email: str, password: str) -> Client:
    client = Client()
    client.login(email, password)
    return client


def invite(
    admin: Client, workspace: str, env: str, role: str, name: str
) -> tuple[Client, str, str]:
    email, password = f"{name}@example.com", uuid4().hex
    user = admin.request(
        "/admin/users",
        201,
        method="POST",
        body={
            "workspace_id": workspace,
            "email": email,
            "password": password,
            "role": role,
            "can_approve": role == "APPROVER",
        },
    )
    admin.request(
        "/admin/environment-grants",
        200,
        method="PUT",
        body={
            "user_id": user["id"],
            "environment_id": env,
            "enabled": True,
        },
    )
    return login(email, password), email, password


def make_proposal(proposer: Client, incident: str, payload: dict[str, object]) -> dict[str, Any]:
    path = f"/incidents/{incident}/actions"
    key = uuid4().hex
    row = proposer.request(path, 201, method="POST", body=payload, idempotency_key=key)
    assert proposer.request(path, 201, method="POST", body=payload, idempotency_key=key) == row
    assert row["status"] == "PENDING"
    return row


def decision(
    client: Client,
    row: dict[str, Any],
    choice: str,
    code: int = 200,
    error: str | None = None,
) -> dict[str, Any]:
    return client.request(
        f"/actions/{row['id']}/decision",
        code,
        method="POST",
        body={
            "version": row["version"],
            "decision": choice,
            "reason": "Isolated fixture review",
            "payload_hash": row["payload_hash"],
        },
        code=error,
    )


def wait_action(admin: Client, id: str, status: str) -> dict[str, Any]:
    for _ in range(45):
        action = admin.request(f"/actions/{id}", 200)
        if action["status"] not in {"PENDING", "APPROVED", "EXECUTING"}:
            assert action["status"] == status, action
            return action
        time.sleep(1)
    raise AssertionError("Action did not reach its terminal state")


def wait_verification(admin: Client, path: str, state: str) -> dict[str, Any]:
    for _ in range(55):
        row = admin.request(path, 200)
        if row["state"] not in {"PENDING", "RUNNING"}:
            assert row["state"] == state and len(row["checks"]) == 3, row
            return row
        time.sleep(1)
    raise AssertionError("Verification did not reach a terminal state")


def prepare(admin: Client) -> None:
    env = json.loads((ROOT / "test-state.json").read_text())["environment"]
    kube = next(
        connector
        for connector in admin.request(query("/integrations", environment_id=env), 200)["items"]
        if connector["kind"] == "KUBERNETES"
    )
    directory = Path(os.environ["OPSPILOT_EXEC_FIXTURES"])
    (directory / "policy.json").write_text(
        json.dumps(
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
            ]
        ),
        encoding="utf8",
    )
    (directory / "policy.json").chmod(0o644)

    resource = next(
        item
        for item in admin.request(query("/resources", environment_id=env, size=100), 200)["items"]
        if item["name"] == "restart-fixture" and item["kind"] == "Deployment"
    )
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    proposer, email, password = invite(admin, workspace, env, "APPROVER", "fixture-proposer")
    approver, other_email, other_password = invite(
        admin, workspace, env, "APPROVER", "fixture-approver"
    )
    incident = create_incident(admin, env, "Sandbox restart fixture", resource["id"])
    run = wait_run(admin, begin(admin, incident["id"])["id"], "SUCCEEDED")
    evidence = admin.request(f"/investigations/{run['id']}/evidence", 200)["items"]
    usable = next(item for item in evidence if item["content"]["status"] == "OK")
    path = f"/incidents/{incident['id']}/actions"
    body = {
        "resource_id": resource["id"],
        "action_type": "restart_deployment",
        "reason": "Isolated restart rehearsal",
        "expected_outcome": "Deployment replicas ready",
        "evidence_ids": [usable["id"]],
        "verification_profile": "WORKLOAD_READINESS",
    }
    proposer.request(
        path,
        403,
        method="POST",
        body=body,
        idempotency_key=uuid4().hex,
        code="POLICY_DENIED",
    )
    policy = {
        "environment_id": env,
        "config": {
            "remediation": {
                "enabled": True,
                "allowed_resource_ids": [resource["id"]],
                "allowed_actions": ["restart_deployment"],
            }
        },
    }
    admin.request("/admin/policies", 201, method="POST", body=policy)
    proposer.request(
        path,
        404,
        method="POST",
        idempotency_key=uuid4().hex,
        body={**body, "evidence_ids": [str(uuid4())]},
    )

    reject = make_proposal(proposer, incident["id"], body)
    decision(proposer, reject, "APPROVE", 403, "FORBIDDEN")
    decision(approver, {**reject, "payload_hash": "0" * 64}, "APPROVE", 409, "TARGET_CHANGED")
    assert decision(approver, reject, "REJECT")["status"] == "REJECTED"
    decision(approver, reject, "APPROVE", 409, "VERSION_CONFLICT")

    changed = make_proposal(proposer, incident["id"], body)
    assert decision(approver, changed, "APPROVE")["status"] == "APPROVED"
    (ROOT / "restart-state.json").write_text(
        json.dumps(
            {
                "incident": incident["id"],
                "body": body,
                "changed": changed["id"],
                "email": email,
                "password": password,
                "approver": other_email,
                "approver_password": other_password,
            }
        ),
        encoding="utf8",
    )
    print("TC-18/19: scoped evidence, idempotency, self-approval and bad hash denied")


def confirm(admin: Client) -> None:
    state = json.loads((ROOT / "restart-state.json").read_text())
    proposer = login(state["email"], state["password"])
    approver = login(state["approver"], state["approver_password"])
    stale = wait_action(admin, state["changed"], "FAILED")
    assert stale["execution"]["result"]["error_code"] == "TARGET_CHANGED", stale
    print("E2E-12: changed resourceVersion prevented the executor from patching the deployment")

    path = f"/incidents/{state['incident']}"
    attempt = admin.request(
        path + "/verifications",
        202,
        method="POST",
        idempotency_key=uuid4().hex,
        body={"profile": "HTTP_SERVICE_RECOVERY"},
    )
    missing = wait_verification(admin, attempt["poll_url"].removeprefix("/api/v1"), "INCONCLUSIVE")
    assert all(check["status"] == "UNKNOWN" for check in missing["checks"])
    assert admin.request(path, 200)["status"] == "TRIAGED"

    row = make_proposal(proposer, state["incident"], state["body"])
    decision(approver, row, "APPROVE")
    result = wait_action(admin, row["id"], "SUCCEEDED")
    assert result["execution"]["result"]["correlation_id"] == row["id"]
    events = admin.request(path + "/timeline", 200)["items"]
    evidence = next(e for e in events if e["event_type"] == "ACTION_SUCCEEDED")
    verify = wait_verification(
        admin, "/verifications/" + evidence["payload"]["verification_id"], "PASSED"
    )
    assert all(check["status"] == "PASSED" for check in verify["checks"])
    assert len({check["window_start"] for check in verify["checks"]}) == 3
    incident = admin.request(path, 200)
    assert incident["status"] == "RESOLVED"
    closed = admin.request(
        path + "/close",
        200,
        method="POST",
        body={
            "version": incident["version"],
            "disposition": "RECOVERED",
            "reason": "Verified fixture rollout",
        },
    )
    assert closed["status"] == "CLOSED"
    report = admin.request(path + "/report", 200)
    assert admin.request(path + "/report", 200) == report
    assert report["report_json"]["evidence"] and report["report_json"]["assessments"]
    assert report["report_json"]["verifications"] and report["report_json"]["actions"]
    assert "token=" not in report["markdown"]
    (ROOT / "restart-marker").write_text(row["id"], encoding="ascii")
    print(
        "TC-20/21/22/24: real rollout, missing metrics, three verified windows and immutable report"
    )

    second = create_incident(
        admin,
        incident["environment_id"],
        "Cooldown fixture",
        state["body"]["resource_id"],
    )
    sequence = wait_run(admin, begin(admin, second["id"])["id"], "SUCCEEDED")
    nodes = admin.request(f"/investigations/{sequence['id']}/evidence", 200)["items"]
    ids = [node["id"] for node in nodes if node["content"]["status"] == "OK"]
    proposer.request(
        f"/incidents/{second['id']}/actions",
        409,
        method="POST",
        body={**state["body"], "evidence_ids": ids},
        idempotency_key=uuid4().hex,
        code="INVALID_STATE",
    )
    print("TC-21: configured restart cooldown blocks a second attempt on the same UID")


def confirm_persistent_symptom(admin: Client) -> None:
    state = json.loads((ROOT / "restart-state.json").read_text())
    proposer = login(state["email"], state["password"])
    approver = login(state["approver"], state["approver_password"])
    env = admin.request(f"/incidents/{state['incident']}", 200)["environment_id"]
    resource = state["body"]["resource_id"]
    source = next(
        item
        for item in admin.request(query("/integrations", environment_id=env), 200)["items"]
        if item["kind"] == "PROMETHEUS"
    )
    mapping = admin.request(
        "/service-mappings",
        200,
        method="PUT",
        body={
            "resource_id": resource,
            "source_integration_id": source["id"],
            "selectors": {"namespace": "demo-a", "service": "restart-fixture"},
        },
    )
    assert mapping["verified_at"]
    incident = create_incident(admin, env, "Persistent HTTP symptom fixture", resource)
    path = f"/incidents/{incident['id']}"
    run = wait_run(admin, begin(admin, incident["id"])["id"], "SUCCEEDED")
    evidence = admin.request(f"/investigations/{run['id']}/evidence", 200)["items"]
    usable = next(item for item in evidence if item["content"]["status"] == "OK")
    proposal = make_proposal(
        proposer,
        incident["id"],
        {
            **state["body"],
            "evidence_ids": [usable["id"]],
            "verification_profile": "HTTP_SERVICE_RECOVERY",
        },
    )
    decision(approver, proposal, "APPROVE")
    wait_action(admin, proposal["id"], "SUCCEEDED")
    events = admin.request(path + "/timeline", 200)["items"]
    restart = next(event for event in events if event["event_type"] == "ACTION_SUCCEEDED")
    failed = wait_verification(
        admin, "/verifications/" + restart["payload"]["verification_id"], "FAILED"
    )
    assert failed["proposal_id"] == proposal["id"]
    assert all(
        check["ready"] and check["metrics"]["opspilot_service_http_error_ratio"] > 0.01
        for check in failed["checks"]
    ), failed
    assert admin.request(path, 200)["status"] == "TRIAGED"
    admin.request(
        path + "/verifications",
        409,
        method="POST",
        idempotency_key=uuid4().hex,
        body={"profile": "WORKLOAD_READINESS"},
        code="INVALID_STATE",
    )
    retry = admin.request(
        path + "/verifications",
        202,
        method="POST",
        idempotency_key=uuid4().hex,
        body={"profile": "HTTP_SERVICE_RECOVERY"},
    )
    observed = wait_verification(admin, retry["poll_url"].removeprefix("/api/v1"), "FAILED")
    assert observed["proposal_id"] == proposal["id"]
    assert admin.request(path, 200)["status"] == "TRIAGED"
    print("E2E-14: persistent HTTP errors after restart leave incident triaged")
    print("TC-22: verification retries cannot drop the approved HTTP symptom checks")


def reconcile_crash(admin: Client) -> None:
    state = json.loads((ROOT / "restart-state.json").read_text())
    id = (ROOT / "restart-marker").read_text()
    action = wait_action(admin, id, "UNKNOWN")
    assert action["execution"]["result"]["error_code"] == "EXECUTOR_LEASE_EXPIRED"
    proposer = login(state["email"], state["password"])
    approver = login(state["approver"], state["approver_password"])
    path = f"/actions/{id}/reconcile"
    request = {
        "version": action["version"],
        "reason": "Observed fixture restart after worker loss",
    }
    proposer.request(path, 403, method="POST", body=request, code="FORBIDDEN")
    reconciled = approver.request(path, 200, method="POST", body=request)
    assert reconciled["status"] == reconciled["execution"]["status"] == "UNKNOWN"
    assert reconciled["execution"]["reconciled_at"]
    events = admin.request(f"/incidents/{state['incident']}/timeline", 200)["items"]
    observation = next(event for event in events if event["event_type"] == "ACTION_RECONCILED")
    assert observation["payload"]["restart_marker_seen"] and observation["payload"]["ready"]
    print("E2E-13: injected lost executor result reconciled against the observed rollout")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "phase", choices=("prepare", "confirm", "reconcile-crash", "confirm-symptom")
    )
    phase = parser.parse_args().phase
    admin = login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    if phase == "prepare":
        prepare(admin)
    elif phase == "confirm":
        confirm(admin)
    elif phase == "reconcile-crash":
        reconcile_crash(admin)
    else:
        confirm_persistent_symptom(admin)


if __name__ == "__main__":
    main()
