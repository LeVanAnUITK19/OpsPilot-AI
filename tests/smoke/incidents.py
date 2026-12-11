"""Validate the M3 alert and incident contracts in an isolated Compose project."""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from identity import ADMIN, ORIGIN, Client, query

FIXTURES = Path(os.environ["OPSPILOT_M3_FIXTURES"])
PRIVATE_SENTINEL = "fixture-sensitive-value"
START = datetime.now(UTC) - timedelta(minutes=2)


def provision(env: str, name: str, value: str) -> str:
    path = FIXTURES / "secrets" / "alertmanager" / env
    path.mkdir(mode=0o755, parents=True, exist_ok=True)
    (path / name).write_text(value, encoding="ascii")
    (path / name).chmod(0o644)
    return f"local-vault://alertmanager/{env}/{name}"


def fixture_secret(env: str, name: str) -> str:
    return (FIXTURES / "secrets" / "alertmanager" / env / name).read_text(encoding="ascii")


def setup(admin: Client) -> None:
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    project = admin.request(
        "/projects", 201, method="POST", body={"workspace_id": workspace, "name": "Alert fixtures"}
    )["id"]
    a, b = [
        admin.request(
            "/environments",
            201,
            method="POST",
            body={
                "project_id": project,
                "name": name,
                "stage": "SANDBOX",
            },
        )["id"]
        for name in ("Alert A", "Alert B")
    ]
    first = token_urlsafe(36)
    first_ref = provision(a, "primary", first)
    provision(a, "next", token_urlsafe(36))
    duplicate = provision(b, "primary", first)

    def payload(env: str, ref: str, namespace: str) -> dict[str, object]:
        return {
            "environment_id": env,
            "name": "Sandbox receiver",
            "kind": "ALERTMANAGER",
            "config": {
                "namespace_allowlist": [namespace],
                "alert_names": ["DiskPressure", "BrokerGap"],
            },
            "secret_ref": ref,
        }

    active = admin.request(
        "/integrations", 201, method="POST", body=payload(a, first_ref, "demo-a")
    )
    assert active["state"] == "PENDING" and first_ref not in json.dumps(active)
    admin.request(
        "/integrations",
        422,
        method="POST",
        body=payload(b, duplicate, "demo-b"),
        code="CREDENTIAL_ALREADY_ASSIGNED",
    )
    second_ref = provision(b, "primary", token_urlsafe(36))
    secondary = admin.request(
        "/integrations", 201, method="POST", body=payload(b, second_ref, "demo-b")
    )
    check = admin.request(f"/integrations/{active['id']}/test", 200, method="POST")
    assert check["state"] == "PENDING" and not check["capabilities"]
    token_file = FIXTURES / "receiver" / "bearer"
    token_file.write_text(first, encoding="ascii")
    token_file.chmod(0o644)
    config = FIXTURES / "receiver" / "alertmanager.yml"
    config.write_text(
        f"""route:
  receiver: opspilot
  group_by: [alertname, namespace]
  group_wait: 1s
  group_interval: 5s
  repeat_interval: 1h
receivers:
  - name: opspilot
    webhook_configs:
      - url: http://web:8080/api/v1/webhooks/alertmanager/{active["id"]}
        send_resolved: true
        max_alerts: 32
        http_config:
          authorization:
            credentials_file: /receiver/bearer
""",
        encoding="utf8",
    )
    config.chmod(0o644)
    (FIXTURES / "state.json").write_text(
        json.dumps(
            {
                "a": a,
                "b": b,
                "workspace": workspace,
                "first": active["id"],
                "second": secondary["id"],
            }
        ),
        encoding="utf8",
    )
    print("TC-06: environment-bound registration, token reuse rejected, awaiting first delivery")


def alert(
    status: str,
    *,
    start: datetime = START,
    end: datetime | None = None,
    namespace: str = "demo-a",
    name: str = "DiskPressure",
    instance: str = "fixture-1",
    fingerprint: str | None = None,
) -> dict[str, Any]:
    body = {
        "status": status,
        "startsAt": start.isoformat(),
        "labels": {
            "alertname": name,
            "namespace": namespace,
            "severity": "warning",
            "instance": instance,
            "token": PRIVATE_SENTINEL,
        },
        "annotations": {"summary": PRIVATE_SENTINEL},
        "generatorURL": "https://fixture.invalid/ignored",
    }
    if end is not None:
        body["endsAt"] = end.isoformat()
    if fingerprint is not None:
        body["fingerprint"] = fingerprint
    return body


def deliver(
    id: str, bearer: str, alerts: list[dict[str, Any]] | bytes, code: int = 202
) -> dict[str, Any]:
    data = alerts if isinstance(alerts, bytes) else json.dumps({"alerts": alerts}).encode()
    request = Request(
        f"{ORIGIN}/api/v1/webhooks/alertmanager/{id}",
        data=data,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
        method="POST",
    )
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        payload = response.read()
        assert response.status == code, (response.status, code, payload[:300])
        assert bearer.encode() not in payload and PRIVATE_SENTINEL.encode() not in payload
        return json.loads(payload)


def incidents(admin: Client, env: str) -> list[dict[str, Any]]:
    return admin.request(query("/incidents", environment_id=env, size=100), 200)["items"]


def verify(admin: Client, state: dict[str, str]) -> None:
    a, b, first, second = (state[key] for key in ("a", "b", "first", "second"))
    for _ in range(35):
        rows = incidents(admin, a)
        if rows:
            break
        time.sleep(1)
    else:
        raise AssertionError("The real Alertmanager did not deliver the synthetic alert")
    assert len(rows) == 1 and rows[0]["title"] == "DiskPressure" and rows[0]["severity"] == "SEV1"
    forwarded = rows[0]["id"]
    connector_path = f"/integrations/{first}"
    connected = admin.request(query("/integrations", environment_id=a), 200)["items"][0]
    assert connected["state"] == "CONNECTED" and connected["checked_at"]
    print("TC-06: real Alertmanager forwarded a synthetic alert over the private Compose network")

    primary = fixture_secret(a, "primary")
    deliver(first, fixture_secret(b, "primary"), [alert("firing")], 401)
    deliver(second, primary, [alert("firing", namespace="demo-b")], 401)
    deliver(first, primary, b"{" + b" " * (256 * 1024), 400)
    deliver(first, primary, [{"bad": True}], 400)
    deliver(first, primary, [alert("firing"), alert("firing", namespace="demo-b")], 403)
    assert len(incidents(admin, a)) == 1 and not incidents(admin, b)
    initial = alert("firing")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: deliver(first, primary, [initial]), range(2)))
    assert sorted(result["accepted"] for result in results) == [0, 1]
    assert deliver(
        first, primary, [dict(initial, annotations={"summary": "Different annotation"})]
    ) == {
        "accepted": 0,
        "deduplicated": 1,
    }
    second_alert = next(item for item in incidents(admin, a) if item["id"] != forwarded)
    assert (
        deliver(first, primary, [alert("resolved", end=START + timedelta(seconds=30))])["accepted"]
        == 1
    )
    assert deliver(first, primary, [initial])["deduplicated"] == 1
    assert (
        deliver(first, primary, [alert("resolved", start=START, end=START, instance="early")])[
            "accepted"
        ]
        == 1
    )
    assert deliver(first, primary, [alert("firing", instance="early")])["deduplicated"] == 1
    assert (
        deliver(first, primary, [alert("firing", start=START + timedelta(minutes=1))])["accepted"]
        == 1
    )
    assert len(incidents(admin, a)) == 3 and not incidents(admin, b)
    path = f"/incidents/{second_alert['id']}"
    assert admin.request(path, 200)["status"] == "OPEN"
    events = admin.request(path + "/timeline", 200)["items"]
    assert [event["event_type"] for event in events] == ["INCIDENT_OPENED", "ALERT_RESOLVED"]
    assert PRIVATE_SENTINEL not in json.dumps(events)
    print("TC-07: concurrent deduplication, new episode, resolved-first and stale delivery")

    payload = {
        "environment_id": a,
        "title": "Manual incident",
        "severity": "SEV3",
        "window": {"start": START.isoformat(), "end": datetime.now(UTC).isoformat()},
    }
    key = uuid4().hex
    admin.request(
        "/incidents",
        422,
        method="POST",
        body={
            **payload,
            "window": {
                "start": payload["window"]["end"],
                "end": payload["window"]["start"],
            },
        },
        idempotency_key=key,
        code="INVALID_WINDOW",
    )
    admin.request(
        "/incidents",
        404,
        method="POST",
        body={**payload, "resource_id": str(uuid4())},
        idempotency_key=key,
    )
    manual = admin.request("/incidents", 201, method="POST", body=payload, idempotency_key=key)
    assert (
        admin.request("/incidents", 201, method="POST", body=payload, idempotency_key=key) == manual
    )
    admin.request(
        "/incidents",
        409,
        method="POST",
        body={**payload, "title": "Different"},
        idempotency_key=key,
        code="IDEMPOTENCY_CONFLICT",
    )

    password = uuid4().hex
    workspace = state["workspace"]

    def member(role: str, env: str) -> Client:
        user = admin.request(
            "/admin/users",
            201,
            method="POST",
            body={
                "workspace_id": workspace,
                "email": f"incident-{role.lower()}@example.com",
                "role": role,
                "can_approve": False,
                "password": password,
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
        client = Client()
        client.login(user["email"], password)
        return client

    viewer = member("VIEWER", b)
    operator = member("OPERATOR", a)
    viewer.request(path, 404)
    viewer.request(path + "/timeline", 404)
    viewer.request(query("/dashboard", environment_id=a), 404)
    viewer.request(
        "/incidents",
        403,
        method="POST",
        body={**payload, "environment_id": b},
        idempotency_key=uuid4().hex,
        code="FORBIDDEN",
    )
    viewer.request(query("/admin/audit-logs", workspace_id=workspace), 403)
    from_operator = operator.request(
        "/incidents", 201, method="POST", body=payload, idempotency_key=uuid4().hex
    )
    assert operator.request(f"/incidents/{from_operator['id']}", 200) == from_operator
    selected = admin.request(
        query("/incidents", environment_id=a, severity="SEV3", status="OPEN", size=1), 200
    )
    assert selected["total"] == 2 and len(selected["items"]) == 1
    assert (
        admin.request(
            query("/incidents", environment_id=a, severity="SEV3", status="OPEN", size=1, page=2),
            200,
        )["items"]
        != selected["items"]
    )
    print("TC-08 and TC-09: scoped operator creation, true pagination, idempotency and role denial")

    manual_path = f"/incidents/{manual['id']}"
    updated = operator.request(
        manual_path,
        200,
        method="PATCH",
        body={
            "version": manual["version"],
            "title": "Manual incident revised",
            "severity": "SEV2",
        },
    )
    operator.request(
        manual_path,
        409,
        method="PATCH",
        body={"version": manual["version"], "severity": "SEV1"},
        code="VERSION_CONFLICT",
    )
    close = {"version": updated["version"], "reason": PRIVATE_SENTINEL, "disposition": "RECOVERED"}
    operator.request(manual_path + "/close", 409, method="POST", body=close, code="INVALID_STATE")
    closed = operator.request(
        manual_path + "/close", 200, method="POST", body={**close, "disposition": "FALSE_POSITIVE"}
    )
    assert closed["status"] == "CLOSED" and closed["closed_at"]
    operator.request(
        manual_path,
        409,
        method="PATCH",
        body={"version": closed["version"], "title": "New"},
        code="INVALID_STATE",
    )
    timeline = admin.request(manual_path + "/timeline", 200)["items"]
    assert [event["event_type"] for event in timeline] == [
        "INCIDENT_OPENED",
        "INCIDENT_UPDATED",
        "INCIDENT_CLOSED",
    ], [(event["event_type"], event["created_at"]) for event in timeline]
    audit = admin.request(query("/admin/audit-logs", workspace_id=workspace, size=100), 200)[
        "items"
    ]
    relevant = [entry for entry in audit if entry["resource_id"] == manual["id"]]
    assert {item["operation"] for item in relevant} == {
        "CREATE_INCIDENT",
        "UPDATE_INCIDENT",
        "CLOSE_INCIDENT",
    }
    assert all(
        item["environment_id"] == a and item["actor_id"] and item["request_id"] for item in relevant
    )
    assert PRIVATE_SENTINEL not in json.dumps(audit)
    print("TC-23 and TC-25: close transitions, immutable history and scoped audit metadata")

    summary = admin.request(query("/dashboard", environment_id=a), 200)
    assert summary["incident_counts"]["CLOSED"] == 1 and summary["incident_counts"]["OPEN"] == 4
    assert summary["metrics"][0]["value"] is None and summary["metrics"][0]["status"] == "EMPTY"
    empty = viewer.request(query("/dashboard", environment_id=b), 200)
    assert empty["incident_counts"] == {}
    print(
        "TC-05: database counts with observation time and unavailable telemetry distinct from zero"
    )

    rotated = admin.request(
        connector_path,
        200,
        method="PATCH",
        body={
            "version": connected["version"],
            "secret_ref": f"local-vault://alertmanager/{a}/next",
        },
    )
    assert rotated["state"] == "PENDING" and "secret_ref" not in rotated
    deliver(first, primary, [initial], 401)
    latest = fixture_secret(a, "next")
    assert deliver(first, latest, [initial])["deduplicated"] == 1
    admin.request(
        connector_path + "/revoke",
        200,
        method="POST",
        body={
            "version": rotated["version"],
            "reason": "Fixture cleanup",
        },
    )
    deliver(first, latest, [initial], 401)
    print("TC-06: verified credential rotation and immediate revoke denial")
    admin.request(
        "/incidents",
        201,
        method="POST",
        body={**payload, "title": "Synthetic verified recovery"},
        idempotency_key=uuid4().hex,
    )
    cancelled = admin.request(
        f"/incidents/{from_operator['id']}/close",
        200,
        method="POST",
        body={
            "version": from_operator["version"],
            "reason": "Cancelled test",
            "disposition": "CANCELLED",
        },
    )
    assert cancelled["status"] == "CLOSED"


def verify_recovered(admin: Client, state: dict[str, str]) -> None:
    recovered = next(
        row for row in incidents(admin, state["a"]) if row["title"] == "Synthetic verified recovery"
    )
    assert recovered["status"] == "RESOLVED"
    closed = admin.request(
        f"/incidents/{recovered['id']}/close",
        200,
        method="POST",
        body={
            "version": recovered["version"],
            "reason": "Synthetic verification completed",
            "disposition": "RECOVERED",
        },
    )
    assert closed["status"] == "CLOSED" and closed["closed_at"]
    print("TC-23: an incident with a synthetic verified outcome can close as recovered")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["setup", "verify", "recovered", "outage"])
    phase = parser.parse_args().phase
    state = (
        {} if phase == "setup" else json.loads((FIXTURES / "state.json").read_text(encoding="utf8"))
    )
    if phase == "outage":
        payload = alert("firing", namespace="demo-b", name="BrokerGap")
        assert (
            deliver(state["second"], fixture_secret(state["b"], "primary"), [payload])["accepted"]
            == 1
        )
        print("E2E-16: webhook accepted an incident during the Redis outage")
        return
    admin = Client()
    admin.login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    if phase == "setup":
        setup(admin)
    elif phase == "recovered":
        verify_recovered(admin, state)
    else:
        verify(admin, state)


if __name__ == "__main__":
    main()
