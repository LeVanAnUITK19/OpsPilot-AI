"""Smoke-test M6 against real Redis/Prometheus and a synthetic TLS CDN fixture."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agents import ask, chat, wait_message
from connectors import add, save_policy
from identity import ADMIN, Client, query
from remediation import invite

ROOT = Path(os.environ["OPSPILOT_M2_FIXTURES"])
PROM = "http://m2-prometheus:9090"
CDN = "https://m6-telemetry:8443"
REFERENCE = "local-vault://cache-cdn"


def main() -> None:
    admin = Client()
    admin.login(ADMIN, os.environ["OPSPILOT_TEST_ADMIN_PASSWORD"])
    env = json.loads((ROOT / "test-state.json").read_text())["environment"]
    policy = json.loads((ROOT / "policy.json").read_text())
    other = next(row["environment_id"] for row in policy if row["namespaces"] == ["demo-b"])
    common = {
        "environment_id": env,
        "namespaces": ["demo-a"],
        "networks": [os.environ["OPSPILOT_M2_CIDR"]],
    }
    save_policy(
        ROOT,
        [
            *policy,
            dict(
                common,
                kind="REDIS",
                origin=PROM,
                secret_refs=[None],
                local_http=True,
                metric_labels={"namespace": "demo-a", "service": "cache-fixture"},
            ),
            dict(
                common,
                kind="CLOUDFLARE",
                origin=CDN,
                secret_refs=[REFERENCE],
                zone_id="2" * 32,
                ca_file="/fixtures/cache-ca.crt",
            ),
        ],
    )
    redis = add(admin, env, "REDIS", PROM, "demo-a")
    cdn = add(admin, env, "CLOUDFLARE", CDN, "demo-a", REFERENCE)
    for connector in (redis, cdn):
        probe = admin.request(f"/integrations/{connector['id']}/test", 200, method="POST")
        assert probe["state"] == "CONNECTED" and probe["capabilities"] == ["cache.read"], probe

    end = datetime.now(UTC)
    start = end - timedelta(minutes=2, seconds=2)

    def analytics(scope: str, layer: str) -> str:
        return query(
            "/analytics/cache",
            environment_id=scope,
            layer=layer,
            start=start.isoformat(),
            end=end.isoformat(),
        )

    readings = admin.request(analytics(env, "REDIS"), 200)
    assert readings["hits"] == 3 and readings["misses"] == 1, readings
    assert readings["hit_ratio"] == 0.75, readings
    stats = {row["name"]: row for row in readings["metrics"]}
    assert stats["evictions"]["value"] == 0
    assert stats["expirations"]["value"] == 0
    assert stats["memory"]["value"] > 0 and stats["redis_latency_p95"]["value"] is None
    record = admin.request(analytics(env, "CDN"), 200)
    counts = {row["name"]: row["value"] for row in record["metrics"]}
    assert record["hit_ratio"] == 0.75 and counts["cache_status_bypass"] == 50, record
    assert counts["origin_requests"] == 60 and counts["origin_bytes"] is None, counts
    workspace = admin.request("/workspaces", 200)["items"][0]["id"]
    viewer, _, _ = invite(admin, workspace, other, "VIEWER", "m6-viewer")
    viewer.request(analytics(env, "REDIS"), 404)
    empty = viewer.request(analytics(other, "REDIS"), 200)
    assert empty["hits"] is None and empty["hit_ratio"] is None and not empty["metrics"], empty
    admin.request(
        query(
            "/analytics/cache",
            environment_id=env,
            layer="REDIS",
            start=end.isoformat(),
            end=start.isoformat(),
        ),
        422,
        code="INVALID_WINDOW",
    )

    conversation = chat(admin, env, "M6 cache fixture")
    queued = ask(admin, conversation["id"], "What does the recent CDN cache telemetry show?")
    message = wait_message(admin, conversation["id"], queued["id"], "SUCCEEDED")
    assert "75.0%" in message["text"] and "Evidence " in message["text"], message
    evidence_id = next(
        row.removeprefix("Evidence ")
        for row in message["text"].splitlines()
        if row.startswith("Evidence ")
    )
    evidence = admin.request(f"/evidence/{evidence_id}", 200)
    assert evidence["source"] == "Cloudflare zone analytics"
    print("M6: Redis counts, CDN BYPASS, missing origin bytes, scoped reads and ChatOps passed")


if __name__ == "__main__":
    main()
