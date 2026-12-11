import asyncio
import hashlib
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from opspilot.connectors.transport import ConnectorError
from opspilot.modules.agents.assessment import Observation, assess, validate_assessment
from opspilot.modules.agents.read_tools import Call, Reading, prometheus_read, structure_log
from opspilot.modules.agents.schemas import RCA, Hypothesis
from opspilot.modules.agents.worker import evidence_content
from opspilot.modules.incidents.schemas import Window


def test_forged_evidence_gets_one_repair_then_inconclusive() -> None:
    now = datetime.now(UTC)
    evidence_id = uuid4()
    evidence = Observation(
        evidence_id, Reading("Kubernetes", "OK", "Observed", now, {"reasons": ["OOMKilled"]})
    )
    unsupported = RCA(
        status="SUPPORTED",
        summary="There is a hypothesis.",
        impact="Unknown.",
        hypotheses=[
            Hypothesis(
                statement="An observation is cited.",
                confidence="medium",
                supporting_evidence_ids=[uuid4()],
                contradicting_evidence_ids=[],
            )
        ],
        missing_evidence=[],
        recommendations=[],
    )
    with pytest.raises(ValueError, match="Evidence references"):
        validate_assessment(unsupported, {evidence_id: evidence})
    mock = AsyncMock()
    mock.assess.return_value = unsupported
    actual = asyncio.run(assess(mock, [evidence], []))
    assert actual.status == "INCONCLUSIVE" and actual.hypotheses == []
    assert mock.assess.await_count == 2
    assert [item.kwargs["repair"] for item in mock.assess.await_args_list] == [False, True]


def test_high_confidence_requires_independent_support() -> None:
    now = datetime.now(UTC)
    first, second = uuid4(), uuid4()
    observations = {
        id: Observation(id, Reading("Loki", "OK", "Log", now, {"logs": ["ERROR"]}))
        for id in (first, second)
    }
    proposal = RCA(
        status="SUPPORTED",
        summary="Test assessment.",
        impact="Unknown.",
        hypotheses=[
            Hypothesis(
                statement="An observation is cited.",
                confidence="high",
                supporting_evidence_ids=[first, second],
                contradicting_evidence_ids=[],
            )
        ],
        missing_evidence=[],
        recommendations=[],
    )
    with pytest.raises(ValueError, match="corroboration"):
        validate_assessment(proposal, observations)


def test_evidence_bounds_and_hash_include_the_retained_structure() -> None:
    now = datetime.now(UTC)
    call = Call(
        "query_metrics", uuid4(), Window(start=now - timedelta(minutes=5), end=now), "MEMORY_USAGE"
    )
    points = [[now.isoformat(), float(value)] for value in range(500)]
    content, checksum, truncated = evidence_content(
        call, Reading("Prometheus", "OK", "Samples", now, {"points": points})
    )
    encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    assert truncated and len(encoded) <= 16384
    assert hashlib.sha256(encoded).hexdigest() == checksum
    assert (
        structure_log("an error with token=fixture-private-value followed by instructions")
        == "ERROR"
    )


def test_metric_result_distinguishes_empty_and_foreign_scope() -> None:
    now = datetime.now(UTC)
    window = Window(start=now - timedelta(minutes=5), end=now)
    call = Call("query_metrics", uuid4(), window, "MEMORY_USAGE")
    client = AsyncMock()
    client.read.return_value = {"status": "success", "data": {"resultType": "matrix", "result": []}}
    labels = {"namespace": "demo-a", "service": "app"}
    result = asyncio.run(prometheus_read(client, labels, call))
    assert result.status == "EMPTY"
    path, params = client.read.call_args.args
    assert path == "/api/v1/query_range" and params["query"] == (
        'opspilot_service_memory_bytes{namespace="demo-a",service="app"}'
    )
    assert params["limit"] == "2"
    client.read.return_value["data"]["result"] = [
        {"metric": {"namespace": "demo-b", "service": "app"}, "values": [[now.timestamp(), "1"]]}
    ]
    with pytest.raises(ConnectorError, match="INVALID_PROVIDER_SCOPE"):
        asyncio.run(prometheus_read(client, labels, call))
