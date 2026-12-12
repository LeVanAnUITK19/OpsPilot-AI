"""Exercise M7 with real k6 in the disposable sandbox stack."""

import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from agents import ask, chat, wait_message
from identity import ADMIN, Client, query
from remediation import invite


def config(target: str, duration: int = 10) -> dict[str, object]:
    return {
        "target_id": target,
        "template": "SMOKE",
        "virtual_users": 1,
        "duration_seconds": duration,
        "thresholds": {"p95_ms": 2500, "error_rate": 0},
    }


def submit(proposer: Client, target: str, duration: int = 10) -> dict[str, Any]:
    body, key = config(target, duration), uuid4().hex
    run = proposer.request("/performance/runs", 201, method="POST", body=body, idempotency_key=key)
    assert (
        proposer.request("/performance/runs", 201, method="POST", body=body, idempotency_key=key)
        == run
    )
    return run


def approve(user: Client, run: dict[str, Any], status: int = 200) -> None:
    user.request(
        f"/performance/runs/{run['id']}/decision",
        status,
        method="POST",
        body={
            "decision": "APPROVE",
            "version": run["version"],
            "payload_hash": run["config_hash"],
            "reason": "Isolated fixture review",
        },
    )


def wait(admin: Client, id: str, state: str, *, traffic: bool = False) -> dict[str, Any]:
    for _ in range(55):
        row = admin.request(f"/performance/runs/{id}", 200)
        if row["state"] == state:
            if not traffic or (row["result"] or {}).get("started_requests", 0) > 0:
                return row
        elif row["state"] not in {"PENDING_APPROVAL", "APPROVED", "QUEUED", "RUNNING"}:
            raise AssertionError(row)
        time.sleep(0.75)
    raise AssertionError(f"Run did not reach {state}")


def main() -> None:
    admin = Client()
    admin.login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    root = Path(os.environ["OPSPILOT_M2_FIXTURES"])
    provider = json.loads((root / "test-state.json").read_text())
    env = provider["environment"]
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    policy = [
        {
            "environment_id": env,
            "reference": reference,
            "origin": "https://m7-target:8443",
            "path": f"/{reference}",
            "address": ip,
            "ownership_file": "proof",
            "ca_file": "/performance-policy/ca.crt",
            "max_rps": 4,
            "max_requests": 120,
            "workload_revision": "fixture-v1",
            "dataset": "fixture-v1",
            "runner_class": "ci-container",
            "cache_state": "warm",
            **(
                {
                    "scaling": {
                        "integration_id": provider["kube"].split("/")[-1],
                        "namespace": "demo-a",
                        "deployment": "m7-scale",
                        "deployment_uid": os.environ["OPSPILOT_M7_DEPLOY_UID"],
                        "hpa": "m7-scale",
                        "hpa_uid": os.environ["OPSPILOT_M7_HPA_UID"],
                    }
                }
                if reference == "workload"
                else {}
            ),
        }
        for reference, ip in (
            ("workload", "172.30.97.10"),
            ("guardrail", "172.30.97.10"),
            ("redirect", "172.30.97.10"),
            ("wrong-address", "172.30.97.11"),
        )
    ]
    folder = Path(os.environ["PERFORMANCE_POLICY_DIR"])
    temporary = folder / "next.json"
    temporary.write_text(json.dumps(policy))
    temporary.chmod(0o644)
    temporary.replace(folder / "targets.json")
    admin.request(
        "/admin/policies",
        201,
        method="POST",
        body={
            "environment_id": env,
            "config": {"remediation": {"enabled": False}},
        },
    )
    requester, _, _ = invite(admin, workspace, env, "APPROVER", "m7-requester")
    approver, _, _ = invite(admin, workspace, env, "APPROVER", "m7-approver")
    project = admin.request(
        "/projects",
        201,
        method="POST",
        body={"workspace_id": workspace, "name": "Production denial fixture"},
    )
    prod = admin.request(
        "/environments",
        201,
        method="POST",
        body={"project_id": project["id"], "name": "Production scope", "stage": "PRODUCTION"},
    )
    admin.request(
        "/performance/targets",
        403,
        method="POST",
        code="POLICY_DENIED",
        body={
            "environment_id": prod["id"],
            "name": "Denied production fixture",
            "allowlist_ref": "workload",
            "path_template": "/workload",
            "canonical_origin": "https://m7-target:8443",
        },
    )
    other = next(
        row["environment_id"]
        for row in json.loads((root / "policy.json").read_text())
        if row["namespaces"] == ["demo-b"]
    )
    outsider, _, _ = invite(admin, workspace, other, "VIEWER", "m7-other")

    def target(reference: str, verify_status: int = 200) -> dict[str, Any]:
        payload = {
            "environment_id": env,
            "name": reference,
            "allowlist_ref": reference,
            "canonical_origin": "https://m7-target:8443",
            "path_template": f"/{reference}",
        }
        admin.request(
            "/performance/targets",
            403,
            method="POST",
            body={**payload, "canonical_origin": "https://example.invalid"},
        )
        row = admin.request("/performance/targets", 201, method="POST", body=payload)
        requester.request(
            "/performance/runs",
            409,
            method="POST",
            idempotency_key=uuid4().hex,
            body=config(row["id"]),
        )
        return admin.request(
            f"/performance/targets/{row['id']}/verify", verify_status, method="POST"
        )

    chosen = target("workload")
    target("wrong-address", 409)
    first = submit(requester, chosen["id"])
    requester.request(
        "/performance/runs",
        409,
        method="POST",
        idempotency_key=uuid4().hex,
        body=config(chosen["id"]),
    )
    approve(requester, first, 403)
    outsider.request(f"/performance/runs/{first['id']}", 404)
    approve(approver, first)
    first = wait(admin, first["id"], "SUCCEEDED")
    measured = first["result"]
    assert 0 < measured["completed_requests"] <= 10, first
    assert measured["error_rate"] == 0 and measured["p99_ms"] >= measured["p50_ms"], measured
    assert first["slo_result"] == "PASS" and not measured["partial"]
    assert any(row.get("ready") == 1 for row in measured["scaling_timeline"]), measured
    print("E2E-18: actual k6 run with independent approval, measured metrics and separate SLO")

    second = submit(requester, chosen["id"])
    approve(approver, second)
    second = wait(admin, second["id"], "SUCCEEDED")
    same = admin.request(query("/performance/compare", left=first["id"], right=second["id"]), 200)
    assert same["comparable"] and same["metrics"]
    for scenario in ("guardrail", "redirect"):
        variant = submit(requester, target(scenario)["id"])
        approve(approver, variant)
        failed = wait(admin, variant["id"], "ABORTED")
        assert failed["result"]["reason"] == "HEALTH_GUARDRAIL" and failed["result"]["partial"]
        assert failed["slo_result"] == "INCONCLUSIVE" and not failed["result"]["scaling_timeline"]
    print("E2E-19: invalid origin and unexpected DNS denied, redirect aborted")

    to_cancel = submit(requester, chosen["id"], 30)
    approve(approver, to_cancel)
    current = wait(admin, to_cancel["id"], "RUNNING", traffic=True)
    requester.request(
        f"/performance/runs/{current['id']}/cancel",
        200,
        method="POST",
        body={"version": current["version"], "reason": "Fixture cancellation"},
    )
    cancelled = wait(admin, current["id"], "CANCELLED")
    assert cancelled["result"]["partial"] and cancelled["slo_result"] == "INCONCLUSIVE"
    assert cancelled["result"]["started_requests"] < 30
    different = admin.request(
        query("/performance/compare", left=first["id"], right=current["id"]), 200
    )
    assert not different["comparable"] and different["differences"]
    to_revoke = submit(requester, chosen["id"], 30)
    approve(approver, to_revoke)
    wait(admin, to_revoke["id"], "RUNNING", traffic=True)
    admin.request(
        f"/performance/targets/{chosen['id']}/revoke",
        200,
        method="POST",
        body={"version": chosen["version"], "reason": "Fixture target revocation"},
    )
    revoked = wait(admin, to_revoke["id"], "ABORTED")
    assert revoked["result"]["reason"] == "TARGET_UNVERIFIED"
    print("E2E-20/21: running cancellation, target revocation and noncomparable results")

    end = datetime.now(UTC)
    window = {"start": (end - timedelta(minutes=4)).isoformat(), "end": end.isoformat()}
    timeline = admin.request(query("/analytics/scaling", environment_id=env, **window), 200)[
        "timeline"
    ]
    assert any(row.get("run_id") == first["id"] for row in timeline)
    no_data = admin.request(query("/analytics/scaling", environment_id=other, **window), 200)
    assert not no_data["timeline"] and no_data["limitations"]
    conversation = chat(admin, env, "M7 run analysis")
    queued = ask(admin, conversation["id"], f"Performance run: {first['id']}")
    reply = wait_message(admin, conversation["id"], queued["id"], "SUCCEEDED")
    assert "recorded run had p95" in reply["text"] and "Evidence " in reply["text"]
    print("E2E-22: actual HPA sampling, missing-scope display and read-only ChatOps evidence")


if __name__ == "__main__":
    main()
