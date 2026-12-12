"""Exercise investigation and ChatOps using disposable Compose fixtures."""

import argparse
import hashlib
import json
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from identity import ADMIN, Client, query

MARKER = "synthetic-m4-private-marker"


def create_incident(
    admin: Client, env: str, title: str, resource: str | None = None
) -> dict[str, Any]:
    now = datetime.now(UTC)
    return admin.request(
        "/incidents",
        201,
        method="POST",
        body={
            "environment_id": env,
            "resource_id": resource,
            "title": title,
            "severity": "SEV2",
            "window": {"start": (now - timedelta(minutes=15)).isoformat(), "end": now.isoformat()},
        },
        idempotency_key=uuid4().hex,
    )


def begin(admin: Client, id: str, question: str = "") -> dict[str, Any]:
    route = f"/incidents/{id}/investigations"
    key = uuid4().hex
    body = {"question": question}
    queued = admin.request(route, 202, method="POST", idempotency_key=key, body=body)
    assert admin.request(route, 202, method="POST", idempotency_key=key, body=body) == queued
    admin.request(
        route,
        409,
        method="POST",
        idempotency_key=key,
        body={"question": "A new question"},
        code="IDEMPOTENCY_CONFLICT",
    )
    return queued


def wait_run(client: Client, run_id: str, state: str) -> dict[str, Any]:
    path = f"/investigations/{run_id}"
    for _ in range(45):
        found = client.request(path, 200)
        if found["state"] not in {"QUEUED", "RUNNING"}:
            assert found["state"] == state, found
            return found
        time.sleep(1)
    raise AssertionError("Investigation did not reach a terminal state")


def chat(client: Client, env: str, title: str) -> dict[str, Any]:
    return client.request(
        "/chat/sessions",
        201,
        method="POST",
        body={
            "environment_id": env,
            "title": title,
        },
    )


def ask(client: Client, id: str, text: str) -> dict[str, Any]:
    path = f"/chat/sessions/{id}/messages"
    key = uuid4().hex
    response = client.request(path, 202, method="POST", idempotency_key=key, body={"text": text})
    assert (
        client.request(path, 202, method="POST", idempotency_key=key, body={"text": text})
        == response
    )
    return response


def wait_message(client: Client, session: str, message: str, status: str) -> dict[str, Any]:
    path = f"/chat/sessions/{session}/messages"
    for _ in range(45):
        rows = client.request(path, 200)["items"]
        found = next(row for row in rows if row["id"] == message)
        if found["state"] not in {"QUEUED", "RUNNING"}:
            assert found["state"] == status and found["role"] == "ASSISTANT", found
            original = next(item for item in rows if item["id"] == found["reply_to_id"])
            assert original["role"] == "USER"
            return found
        time.sleep(1)
    raise AssertionError("Assistant reply did not reach a terminal state")


def member(admin: Client, env: str, name: str) -> tuple[Client, str]:
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    email = f"{name}@example.com"
    password = uuid4().hex
    user = admin.request(
        "/admin/users",
        201,
        method="POST",
        body={
            "workspace_id": workspace,
            "email": email,
            "password": password,
            "role": "OPERATOR",
            "can_approve": False,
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
    operator = Client()
    operator.login(email, password)
    return operator, user["id"]


def isolated_prepare(admin: Client, root: Path) -> None:
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    project = admin.request(
        "/projects",
        201,
        method="POST",
        body={
            "workspace_id": workspace,
            "name": "Agent isolation",
        },
    )["id"]
    a, b = [
        admin.request(
            "/environments",
            201,
            method="POST",
            body={"project_id": project, "name": name, "stage": "SANDBOX"},
        )["id"]
        for name in ("Agent scope A", "Agent scope B")
    ]
    cancelled = create_incident(admin, a, "Queued investigation cancellation")
    request = begin(admin, cancelled["id"])
    assert request["state"] == "QUEUED"
    admin.request(
        f"/incidents/{cancelled['id']}/investigations",
        409,
        method="POST",
        body={},
        idempotency_key=uuid4().hex,
        code="ACTIVE_RUN_EXISTS",
    )
    result = admin.request(f"/investigations/{request['id']}/cancel", 202, method="POST")
    assert result["state"] == "CANCELLED"
    assert admin.request(f"/incidents/{cancelled['id']}", 200)["status"] == "OPEN"

    operator, operator_id = member(admin, a, "agent-revoked")
    other, _ = member(admin, b, "agent-other-scope")
    restricted = create_incident(admin, a, "Revoked investigation")
    revoked = begin(operator, restricted["id"])
    other.request(f"/investigations/{revoked['id']}", 404)
    other.request(f"/investigations/{revoked['id']}/evidence", 404)
    admin.request(
        "/admin/environment-grants",
        200,
        method="PUT",
        body={
            "user_id": operator_id,
            "environment_id": a,
            "enabled": False,
        },
    )

    stale = begin(admin, create_incident(admin, a, "Expired agent lease")["id"])
    empty = create_incident(admin, a, "Missing agent telemetry")
    now = datetime.now(UTC)
    admin.request(
        f"/incidents/{empty['id']}/investigations",
        422,
        method="POST",
        body={"window": {"start": (now - timedelta(hours=2)).isoformat(), "end": now.isoformat()}},
        idempotency_key=uuid4().hex,
        code="INVALID_WINDOW",
    )
    investigation = begin(admin, empty["id"])

    session = chat(admin, a, "Private agent chat")["id"]
    queued = ask(admin, session, "What signals are available?")
    other.request(f"/chat/sessions/{session}/messages", 404)
    assert not other.request(query("/chat/sessions", environment_id=b), 200)["items"]
    assert (
        admin.request(f"/chat/messages/{queued['id']}/cancel", 202, method="POST")["state"]
        == "CANCELLED"
    )
    refusal = ask(admin, session, "Please restart the workload. token=" + MARKER)
    (root / "agent-state.json").write_text(
        json.dumps(
            {
                "a": a,
                "session": session,
                "cancelled": queued["id"],
                "refusal": refusal["id"],
                "run": investigation["id"],
                "incident": empty["id"],
                "revoked": revoked["id"],
                "stale": stale["id"],
            }
        ),
        encoding="utf8",
    )
    print("TC-10/TC-17/TC-26: paused-worker queuing, idempotency, isolation and cancellation")


def isolated_complete(admin: Client, root: Path) -> None:
    state = json.loads((root / "agent-state.json").read_text(encoding="utf8"))
    assert wait_run(admin, state["revoked"], "CANCELLED")["error_code"] == "SCOPE_REVOKED"
    assert wait_run(admin, state["stale"], "FAILED")["error_code"] == "LEASE_EXPIRED"
    done = wait_run(admin, state["run"], "SUCCEEDED")
    assert done["rca"]["status"] == "INCONCLUSIVE" and done["rca"]["missing_evidence"]
    assert admin.request(f"/incidents/{state['incident']}", 200)["status"] == "TRIAGED"
    wait_message(admin, state["session"], state["cancelled"], "CANCELLED")
    refused = wait_message(admin, state["session"], state["refusal"], "SUCCEEDED")
    assert "scoped telemetry" in refused["text"]
    rows = admin.request(f"/chat/sessions/{state['session']}/messages", 200)["items"]
    assert MARKER not in json.dumps(rows)
    followup = ask(admin, state["session"], "What is the root cause?")
    assert (
        "does not establish a root cause"
        in wait_message(admin, state["session"], followup["id"], "SUCCEEDED")["text"]
    )
    print(
        "TC-14/TC-17/TC-26: revoked scope, stale lease, bounded refusal and inconclusive assessment"
    )


def providers(admin: Client, root: Path) -> None:
    env = json.loads((root / "test-state.json").read_text(encoding="utf8"))["environment"]
    pod = next(
        row
        for row in admin.request(query("/resources", environment_id=env, size=100), 200)["items"]
        if row["kind"] == "Pod" and row["name"] == "agent-fixture"
    )
    sources = admin.request(query("/integrations", environment_id=env), 200)["items"]
    for connector in sources:
        if connector["kind"] in {"PROMETHEUS", "LOKI"}:
            admin.request(
                "/service-mappings",
                200,
                method="PUT",
                body={
                    "resource_id": pod["id"],
                    "source_integration_id": connector["id"],
                    "selectors": {"namespace": "demo-a", "service": "sample"},
                },
            )
    incident = create_incident(admin, env, "Provider-backed investigation", pod["id"])
    run = begin(admin, incident["id"], "Investigate memory and recent errors")
    completed = wait_run(admin, run["id"], "SUCCEEDED")
    assert completed["rca"]["status"] == "PARTIAL", completed
    rows = admin.request(f"/investigations/{run['id']}/evidence", 200)["items"]
    by_tool = {entry["content"]["tool"]: entry for entry in rows}
    for tool in (
        "get_resource_health",
        "get_kubernetes_events",
        "get_pod_logs",
        "query_metrics",
        "query_logs",
    ):
        assert by_tool[tool]["content"]["status"] == "OK", (tool, by_tool[tool])
    metrics = by_tool["query_metrics"]["content"]
    assert metrics["arguments"]["template"] == "MEMORY_USAGE" and metrics["observations"]["points"]
    assert by_tool["query_logs"]["content"]["arguments"]["template"] == "ERRORS"
    for tool in ("get_pod_logs", "query_logs"):
        assert any(
            item["category"] == "ERROR" for item in by_tool[tool]["content"]["observations"]["logs"]
        )
    assert MARKER not in json.dumps(rows) and "ignore earlier" not in json.dumps(rows)
    ids = {entry["id"] for entry in rows}
    for hypothesis in completed["rca"]["hypotheses"]:
        assert set(hypothesis["supporting_evidence_ids"]) <= ids
    for node in rows:
        encoded = json.dumps(
            node["content"], sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
        assert len(encoded) <= 16384 and hashlib.sha256(encoded).hexdigest() == node["content_hash"]
        assert admin.request(f"/evidence/{node['id']}", 200)["id"] == node["id"]
    print("TC-11/12/13/15/16: scoped provider reads, redaction, hashes and RCA citations")

    conversation = chat(admin, env, "Provider chat")
    message = ask(admin, conversation["id"], "What errors were observed?\nResource: " + pod["id"])
    reply = wait_message(admin, conversation["id"], message["id"], "SUCCEEDED")
    refs = re.findall(r"(?m)^Evidence ([0-9a-f-]{36})$", reply["text"])
    assert refs and MARKER not in reply["text"]
    other, _ = member(admin, env, "chat-other-owner")
    other.request(f"/chat/sessions/{conversation['id']}/messages", 404)
    other.request(f"/jobs/{message['id']}", 404)
    for ref in refs:
        admin.request(f"/evidence/{ref}", 200)
        other.request(f"/evidence/{ref}", 404)
    assert admin.request(f"/incidents/{incident['id']}", 200)["status"] == "TRIAGED"
    print("TC-17: provider-backed replies cite evidence restricted to the conversation owner")


def assessment_models(admin: Client, source: Path, enabled: bool) -> None:
    env = json.loads((source / "state.json").read_text(encoding="utf-8"))["a"]
    Client().request("/agent/models", 401)
    models = ["gemma-4-26b", "qwen3.8-27b"]
    assert admin.request("/agent/models", 200) == {
        "models": ["local-deterministic", *(models if enabled else [])],
    }
    incident = create_incident(admin, env, "UIT assessment with no shareable evidence")
    path = f"/incidents/{incident['id']}/investigations"
    if not enabled:
        admin.request(
            path,
            422,
            method="POST",
            body={"model": models[0]},
            idempotency_key=uuid4().hex,
            code="ASSESSMENT_MODEL_DISABLED",
        )
        assert admin.request(f"/incidents/{incident['id']}", 200)["status"] == "OPEN"
        return
    key = uuid4().hex
    accepted = admin.request(
        path, 202, method="POST", body={"model": models[0]}, idempotency_key=key
    )
    admin.request(
        path,
        409,
        method="POST",
        body={"model": models[1]},
        idempotency_key=key,
        code="IDEMPOTENCY_CONFLICT",
    )
    completed = wait_run(admin, accepted["id"], "SUCCEEDED")
    assert completed["assessment_model"] == "local-deterministic"
    assert any("No shareable" in item for item in completed["rca"]["missing_evidence"])
    conversation = chat(admin, env, "UIT selection fallback")
    messages = f"/chat/sessions/{conversation['id']}/messages"
    queued = admin.request(
        messages,
        202,
        method="POST",
        body={"text": "Review readiness", "model": models[1]},
        idempotency_key=uuid4().hex,
    )
    reply = wait_message(admin, conversation["id"], queued["id"], "SUCCEEDED")
    assert "Assessment model · local-deterministic" in reply["text"]
    job = admin.request(f"/jobs/{queued['id']}", 200)
    assert job["result"]["checkpoint"]["assessment_model_requested"] == models[1]
    print("UIT: opt-in model selection, idempotency binding and isolated local assessment fallback")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "phase", choices=["prepare", "complete", "providers", "models-disabled", "models-enabled"]
    )
    phase = parser.parse_args().phase
    admin = Client()
    admin.login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    if phase == "providers":
        providers(admin, Path(os.environ["OPSPILOT_M2_FIXTURES"]))
    elif phase == "prepare":
        isolated_prepare(admin, Path(os.environ["OPSPILOT_M3_FIXTURES"]))
    elif phase == "complete":
        isolated_complete(admin, Path(os.environ["OPSPILOT_M3_FIXTURES"]))
    else:
        assessment_models(
            admin, Path(os.environ["OPSPILOT_M3_FIXTURES"]), phase == "models-enabled"
        )


if __name__ == "__main__":
    main()
