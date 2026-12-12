from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from opspilot.connectors.cache_metrics import HITS, MISSES, cf_zone
from opspilot.connectors.transport import ConnectorError, Target
from opspilot.modules.agents.assessment import LocalAssessment, Observation
from opspilot.modules.agents.read_tools import reading
from opspilot.modules.analytics.cache import CacheAnalytics, cdn_result, redis_result
from opspilot.modules.incidents.schemas import Window


def result(layer: str = "REDIS") -> CacheAnalytics:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return CacheAnalytics.model_validate(
        {
            "environment_id": uuid4(),
            "window": Window(start=start, end=start + timedelta(minutes=2)),
            "layer": layer,
            "metrics": [],
            "limitations": [],
        }
    )


def test_redis_counter_reset_sums_before_computing_ratio() -> None:
    report = result()
    time = report.window.start.timestamp()
    samples = [time, time + 60, time + 120]
    redis_result(
        report,
        {
            HITS: {
                "first": list(zip(samples, [100.0, 130.0, 5.0], strict=True)),
                "second": list(zip(samples, [4.0, 5.0, 6.0], strict=True)),
            },
            MISSES: {
                "first": list(zip(samples, [7.0, 8.0, 9.0], strict=True)),
                "second": list(zip(samples, [20.0, 30.0, 50.0], strict=True)),
            },
        },
        "Fixture",
    )
    assert (report.hits, report.misses) == (37, 32)
    assert report.hit_ratio == pytest.approx(37 / 69)


def test_redis_distinguishes_zero_missing_and_stale_counters() -> None:
    report = result()
    t = report.window.start.timestamp()
    points = [(t, 7.0), (t + 60, 7.0), (t + 120, 7.0)]
    redis_result(report, {HITS: {"same": points}, MISSES: {"same": points}}, "Fixture")
    assert report.hits == report.misses == 0 and report.hit_ratio is None
    missing = result()
    redis_result(missing, {HITS: {"same": points}, MISSES: {"other": points}}, "Fixture")
    assert missing.hits is missing.misses is missing.hit_ratio is None
    assert missing.metrics[0].status == "STALE"
    stale = result()
    redis_result(stale, {key: {"same": points[:-1]} for key in (HITS, MISSES)}, "Fixture")
    assert stale.metrics[0].status == "STALE"


def test_cdn_excludes_noncomparable_statuses_and_preserves_missing_origin() -> None:
    report = result("CDN")
    cdn_result(report, "TLS fixture", {"BYPASS": 30, "HIT": 1, "MISS": 3}, 3, None)
    assert report.hit_ratio == 0.25
    assert next(row.value for row in report.metrics if row.name == "cache_status_bypass") == 30
    assert next(row.status for row in report.metrics if row.name == "origin_bytes") == "UNAVAILABLE"
    missing = result("CDN")
    cdn_result(missing, "TLS fixture", {"EXPIRED": 20, "BYPASS": 30}, None, None)
    assert missing.hits is missing.misses is missing.hit_ratio is None


def test_cloudflare_never_accepts_another_zone_or_partial_errors() -> None:
    payload = {"data": {"viewer": {"zones": [{"zoneTag": "2" * 32}]}}}
    with pytest.raises(ConnectorError, match="INVALID_PROVIDER_SCOPE"):
        cf_zone(payload, "1" * 32)
    with pytest.raises(ConnectorError, match="CDN_QUERY_UNAVAILABLE"):
        cf_zone({**payload, "errors": [{"message": "Unavailable"}]}, "2" * 32)
    with pytest.raises(ValueError, match="fixed zone"):
        Target.model_validate(
            {
                "environment_id": uuid4(),
                "kind": "CLOUDFLARE",
                "origin": "http://example",
                "networks": ["10.0.0.0/8"],
                "namespaces": ["demo-a"],
                "secret_refs": [None],
            }
        )


@pytest.mark.anyio
async def test_cache_advisory_cites_only_aligned_telemetry() -> None:
    points = [
        {"time": at, "name": name, "value": value}
        for at, values in [("earlier", [0.9, 0.1, 4.0]), ("later", [0.5, 0.5, 12.0])]
        for name, value in zip(
            ("hit_ratio_sample", "origin_latency_p95_sample", "db_queries_sample"),
            values,
            strict=True,
        )
    ]
    source = Observation(
        uuid4(),
        reading(
            "Fixture",
            {"cache_layer": "REDIS", "hit_ratio": 0.7, "trend": points},
            "Cache telemetry",
        ),
    )
    report = await LocalAssessment().assess([source], [], repair=False)
    assert report.hypotheses[0].supporting_evidence_ids == [source.id]
    assert report.hypotheses[0].confidence == "low"
    incomplete = Observation(
        uuid4(),
        reading("Fixture", {"cache_layer": "REDIS", "trend": points[:-1]}, "Cache telemetry"),
    )
    report = await LocalAssessment().assess([incomplete], [], repair=False)
    assert report.status == "INCONCLUSIVE" and report.missing_evidence
