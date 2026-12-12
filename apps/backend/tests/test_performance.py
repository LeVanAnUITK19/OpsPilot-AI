import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest

from opspilot.connectors.transport import ConnectorError
from opspilot.modules.performance.policy import AllowedTarget, allow, rate, verify_dns
from opspilot.modules.performance.runner import summary
from opspilot.modules.performance.scaling import evaluation
from opspilot.modules.performance.schemas import RunCreate


def fixture() -> dict[str, object]:
    return {
        "environment_id": str(uuid4()),
        "reference": "demo",
        "origin": "https://demo-sandbox:8443",
        "path": "/workload",
        "address": "10.13.0.5",
        "ownership_file": "demo",
        "workload_revision": "local-v1",
        "dataset": "fixture",
        "runner_class": "local",
        "cache_state": "warm",
        "max_rps": 2,
        "max_requests": 20,
    }


def test_only_fixed_private_tls_policy_is_accepted(tmp_path: Path) -> None:
    item = fixture()
    path = tmp_path / "targets.json"
    candidate = AllowedTarget.model_validate(item)
    path.write_text(json.dumps([item]), encoding="utf8")
    assert allow(path, candidate.environment_id, "demo") == candidate
    with pytest.raises(ConnectorError, match="TARGET_NOT_AUTHORIZED"):
        allow(path, uuid4(), "demo")
    for corrupt in (
        {"address": "1.1.1.1"},
        {"origin": "http://demo-sandbox:8443"},
        {"origin": "https://127.0.0.1:8443"},
        {"origin": "https://demo-sandbox:8443/workload"},
    ):
        path.write_text(json.dumps([{**item, **corrupt}]), encoding="utf8")
        with pytest.raises(ConnectorError):
            allow(path, candidate.environment_id, "demo")


def test_run_request_has_hard_bounds_and_matches_target_budget() -> None:
    config = {
        "target_id": str(uuid4()),
        "template": "LOAD",
        "virtual_users": 1,
        "duration_seconds": 10,
        "thresholds": {"p95_ms": 300, "error_rate": 0.01},
    }
    target = AllowedTarget.model_validate(fixture())
    assert rate(RunCreate.model_validate(config), target) == 2
    with pytest.raises(ConnectorError, match="BUDGET_EXCEEDED"):
        rate(RunCreate.model_validate({**config, "duration_seconds": 11}), target)
    for extras in (
        {"virtual_users": 21},
        {"duration_seconds": 121},
        {"url": "https://example.invalid"},
    ):
        with pytest.raises(ValueError):
            RunCreate.model_validate({**config, **extras})


def test_dns_requires_exact_private_address(monkeypatch: pytest.MonkeyPatch) -> None:
    target = AllowedTarget.model_validate(fixture())

    async def exercise() -> None:
        async def lookup(*_: object, **__: object) -> list[tuple[object, ...]]:
            return [(None, None, None, "", ("10.13.0.6", 8443))]

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
        with pytest.raises(ConnectorError, match="TARGET_ADDRESS_CHANGED"):
            await verify_dns(target)

    asyncio.run(exercise())


def test_sanitize_summary_and_keep_unknown_measurements() -> None:
    data = summary(b'{"p50_ms": 1, "p95_ms": 2, "p99_ms": null, "peak_vus": true, "token": "x"}')
    assert data == {"p50_ms": 1, "p95_ms": 2}
    assert summary(b'{"p50_ms": NaN}') == {}


def test_scale_out_timing_requires_an_observed_ready_increase() -> None:
    timeline: list[dict[str, object]] = [
        {"at": "2026-12-12T00:00:00+00:00", "desired": 1, "ready": 1},
        {"at": "2026-12-12T00:00:05+00:00", "desired": 2, "ready": 1},
        {"at": "2026-12-12T00:00:10+00:00", "desired": 2, "ready": 2},
        {"at": "2026-12-12T00:00:15+00:00", "desired": 2, "ready": 2},
    ]
    assert evaluation(timeline) == {
        "peak_ready_replicas": 2,
        "observed_scale_out_seconds": 5,
        "observed_stable_seconds": 5,
    }
    assert evaluation(timeline[:2])["observed_scale_out_seconds"] is None
    assert evaluation([])["peak_ready_replicas"] is None
