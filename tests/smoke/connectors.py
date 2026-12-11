"""Check OpsPilot against the disposable M2 Kubernetes, Prometheus and Loki services."""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from identity import ADMIN, Client, query

KUBE = "https://k3d-opspilot-m2-server-0:6443"
PROMETHEUS = "http://m2-prometheus:9090"
LOKI = "http://m2-loki:3100"
PRIMARY = "local-vault://kube"
ROTATED = "local-vault://kube-next"
INVALID = "local-vault://kube-invalid"


def save_policy(path: Path, policy: list[dict[str, object]]) -> None:
    candidate = path / "policy.tmp"
    candidate.write_text(json.dumps(policy), encoding="utf-8")
    candidate.chmod(0o644)
    candidate.replace(path / "policy.json")


def prepare(admin: Client, path: Path) -> tuple[str, str, str]:
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    project = admin.request(
        "/projects", 201, method="POST", body={"workspace_id": workspace, "name": "Provider smoke"}
    )["id"]
    a, b = (
        admin.request(
            "/environments",
            201,
            method="POST",
            body={"project_id": project, "name": name, "stage": "SANDBOX"},
        )["id"]
        for name in ("Provider A", "Provider B")
    )
    common = {
        "environment_id": a,
        "networks": [os.environ["OPSPILOT_M2_CIDR"]],
        "namespaces": ["demo-a"],
    }
    policy = [
        dict(
            common,
            kind="KUBERNETES",
            origin=KUBE,
            secret_refs=[PRIMARY, ROTATED, INVALID],
            ca_file="/fixtures/kube-ca.crt",
        ),
        dict(common, kind="PROMETHEUS", origin=PROMETHEUS, secret_refs=[None], local_http=True),
        dict(
            common, kind="LOKI", origin=LOKI, secret_refs=[None], local_http=True, tenant="demo-a"
        ),
        dict(
            common,
            environment_id=b,
            namespaces=["demo-b"],
            kind="PROMETHEUS",
            origin=PROMETHEUS,
            secret_refs=[None],
            local_http=True,
        ),
    ]
    save_policy(path, policy)
    return workspace, a, b


def add(
    admin: Client, scope: str, kind: str, endpoint: str, namespace: str, ref: str | None = None
) -> dict[str, Any]:
    result = admin.request(
        "/integrations",
        201,
        method="POST",
        body={
            "environment_id": scope,
            "kind": kind,
            "name": kind,
            "endpoint": endpoint,
            "config": {"namespace_allowlist": [namespace]},
            "secret_ref": ref,
        },
    )
    assert "secret_ref" not in result and (ref is None or ref not in result.values())
    return result


def poll(admin: Client, path: str) -> dict[str, Any]:
    for _ in range(45):
        job = admin.request(path.removeprefix("/api/v1"), 200)
        if job["state"] not in {"QUEUED", "RUNNING"}:
            return job
        time.sleep(1)
    raise AssertionError("Discovery did not reach a terminal state")


def discover(admin: Client, path: str) -> dict[str, Any]:
    key = uuid4().hex
    accepted = admin.request(path, 202, method="POST", idempotency_key=key)
    assert accepted == admin.request(path, 202, method="POST", idempotency_key=key)
    terminal = poll(admin, accepted["poll_url"])
    assert terminal["state"] == "SUCCEEDED", terminal
    return terminal


def real_checks(admin: Client, path: Path) -> None:
    workspace, a, b = prepare(admin, path)
    config = {
        "environment_id": a,
        "kind": "KUBERNETES",
        "name": "Rejected connector",
        "endpoint": KUBE,
        "config": {"namespace_allowlist": ["demo-a"]},
        "secret_ref": PRIMARY,
    }
    for overrides, code in (
        ({"environment_id": b}, "TARGET_NOT_AUTHORIZED"),
        ({"config": {"namespace_allowlist": ["demo-b"]}}, "NAMESPACE_NOT_AUTHORIZED"),
        ({"secret_ref": "local-vault://unapproved"}, "CREDENTIAL_NOT_AUTHORIZED"),
    ):
        admin.request("/integrations", 422, method="POST", body=config | overrides, code=code)
    kube = add(admin, a, "KUBERNETES", KUBE, "demo-a", PRIMARY)
    prom = add(admin, a, "PROMETHEUS", PROMETHEUS, "demo-a")
    loki = add(admin, a, "LOKI", LOKI, "demo-a")
    other = add(admin, b, "PROMETHEUS", PROMETHEUS, "demo-b")
    kube_path = f"/integrations/{kube['id']}"
    policy = json.loads((path / "policy.json").read_text(encoding="utf-8"))
    bad = [dict(policy[0], ca_file="/etc/ssl/certs/ca-certificates.crt"), *policy[1:]]
    save_policy(path, bad)
    check = admin.request(kube_path + "/test", 200, method="POST")
    assert check["state"] == "DISCONNECTED"
    assert check["checks"][-1]["code"] == "TLS_VERIFICATION_FAILED"
    save_policy(path, policy)
    for connector in (kube, prom, loki):
        probe = admin.request(f"/integrations/{connector['id']}/test", 200, method="POST")
        assert probe["state"] == "CONNECTED" and probe["capabilities"], probe
    negative = admin.request(f"/integrations/{other['id']}/test", 200, method="POST")
    assert negative["state"] == "DEGRADED", negative
    print(
        "TC-36: real TLS, authentication, Prometheus query, Loki tenant, and degraded empty scope"
    )

    admin.request(
        kube_path,
        422,
        method="PATCH",
        body={"version": kube["version"], "secret_ref": INVALID},
        code="PROVIDER_DENIED",
    )
    rotated = admin.request(
        kube_path, 200, method="PATCH", body={"version": kube["version"], "secret_ref": ROTATED}
    )
    assert rotated["version"] == kube["version"] + 1 and "secret_ref" not in rotated
    admin.request(
        kube_path, 409, method="PATCH", body={"version": kube["version"]}, code="VERSION_CONFLICT"
    )

    job = discover(admin, kube_path + "/discover")
    assert job["result"]["observed"] >= 2, job
    resources = admin.request(query("/resources", environment_id=a), 200)["items"]
    resource = next(
        item for item in resources if item["name"] == "sample" and item["kind"] == "Deployment"
    )
    assert resource["namespace"] == "demo-a" and resource["external_uid"] and not resource["stale"]
    assert admin.request(f"/resources/{resource['id']}/health", 200)["status"] == "UNKNOWN"
    print("TC-04: real Kubernetes UID-based discovery and durable idempotency")

    for source in (prom, loki):
        mapping = {
            "resource_id": resource["id"],
            "source_integration_id": source["id"],
            "selectors": {"namespace": "demo-a", "service": "sample"},
        }
        confirmed = admin.request("/service-mappings", 200, method="PUT", body=mapping)
        assert confirmed["verified_at"]
        invalid = {**mapping, "selectors": {"namespace": "demo-b", "service": "sample"}}
        admin.request("/service-mappings", 422, method="PUT", body=invalid, code="INVALID_MAPPING")
    admin.request(
        "/service-mappings",
        404,
        method="PUT",
        body={**mapping, "source_integration_id": other["id"]},
    )
    print("TC-37: explicit Prometheus and Loki mappings verified and cross-scope mapping denied")

    for name in ("sample", "offline"):
        service = next(
            item for item in resources if item["name"] == name and item["kind"] == "Service"
        )
        verified = admin.request(
            "/service-mappings",
            200,
            method="PUT",
            body={
                "resource_id": service["id"],
                "source_integration_id": prom["id"],
                "selectors": {"namespace": "demo-a", "service": name},
            },
        )
        assert verified["verified_at"]
    dashboard = admin.request(query("/dashboard", environment_id=a), 200)
    assert dashboard["resource_counts"]["healthy"] == 1, dashboard
    assert dashboard["resource_counts"]["unhealthy"] == 1, dashboard
    assert dashboard["metrics"][0]["value"] == 2 and dashboard["metrics"][0]["observed_at"]
    memory = next(
        metric
        for metric in dashboard["metrics"]
        if metric["name"] == "memory_usage" and metric["source"].endswith("/sample")
    )
    assert memory["value"] > 0 and memory["unit"] == "bytes" and memory["observed_at"], memory
    assert all(
        metric["value"] is None
        for metric in dashboard["metrics"]
        if metric["name"] == "http_latency_p95"
    )
    print("TC-05: real Prometheus observations distinguish up and down service targets")

    password = uuid4().hex
    member = admin.request(
        "/admin/users",
        201,
        method="POST",
        body={
            "workspace_id": workspace,
            "email": "provider-viewer@example.com",
            "password": password,
            "role": "VIEWER",
            "can_approve": False,
        },
    )
    viewer = Client()
    viewer.login(member["email"], password)
    admin.request(
        "/admin/environment-grants",
        200,
        method="PUT",
        body={"user_id": member["id"], "environment_id": b, "enabled": True},
    )
    viewer.request(query("/resources", environment_id=a), 404, code="NOT_FOUND")
    viewer.request(f"/resources/{resource['id']}/health", 404, code="NOT_FOUND")
    viewer.request(query("/integrations", environment_id=b), 200)
    viewer.request(f"/integrations/{other['id']}/test", 403, method="POST", code="FORBIDDEN")
    print("TC-03 and TC-31: scoped configuration and environment/role isolation")

    initial = negative["checked_at"]
    for _ in range(30):
        updated = admin.request(query("/integrations", environment_id=b), 200)["items"][0]
        if updated["checked_at"] != initial:
            break
        time.sleep(1)
    else:
        raise AssertionError("Periodic health refresh did not update the connector")
    assert updated["health_error"] == "NO_RECENT_SERIES"
    print("TC-39: periodic health and missing telemetry status")

    (path / "test-state.json").write_text(
        json.dumps(
            {
                "environment": a,
                "kube": kube_path,
                "version": rotated["version"],
                "resource": resource["id"],
            }
        ),
        encoding="utf-8",
    )


def check_stale(admin: Client, state: dict[str, Any]) -> None:
    job = discover(admin, state["kube"] + "/discover")
    assert job["result"]["newly_stale"] >= 1
    resources = admin.request(query("/resources", environment_id=state["environment"]), 200)[
        "items"
    ]
    assert next(item for item in resources if item["id"] == state["resource"])["stale"]
    mappings = admin.request(query("/service-mappings", environment_id=state["environment"]), 200)[
        "items"
    ]
    affected = [item for item in mappings if item["resource_id"] == state["resource"]]
    assert len(affected) == 2 and all(item["verified_at"] is None for item in affected)
    assert admin.request(f"/resources/{state['resource']}/health", 200)["status"] == "UNKNOWN"
    print("TC-04 and TC-37: a full scan marks missing resources stale and invalidates mappings")


def check_revocation(admin: Client, state: dict[str, Any]) -> None:
    discover_path = state["kube"] + "/discover"
    queued = admin.request(discover_path, 202, method="POST", idempotency_key=uuid4().hex)
    poll_url = queued["poll_url"].removeprefix("/api/v1")
    assert admin.request(poll_url, 200)["state"] == "QUEUED"
    revoked = admin.request(
        state["kube"] + "/revoke",
        200,
        method="POST",
        body={"version": state["version"], "reason": "Disposable verification"},
    )
    assert revoked["state"] == "REVOKED"
    cancelled = admin.request(poll_url, 200)
    assert cancelled["state"] == "CANCELLED" and cancelled["error_code"] == "CONNECTOR_REVOKED"
    admin.request(discover_path, 422, method="POST", idempotency_key=uuid4().hex)
    print("TC-38: revocation cancels queued discovery and prevents new discovery")


def main() -> None:
    parser = argparse.ArgumentParser()
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--after-delete", action="store_true")
    phase.add_argument("--revoke", action="store_true")
    options = parser.parse_args()
    client = Client()
    client.login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    path = Path(os.environ["OPSPILOT_M2_FIXTURES"])
    if not (options.after_delete or options.revoke):
        real_checks(client, path)
        return
    state = json.loads((path / "test-state.json").read_text(encoding="utf-8"))
    if options.after_delete:
        check_stale(client, state)
    else:
        check_revocation(client, state)


if __name__ == "__main__":
    main()
