from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from opspilot.connectors.governance import parse_xml
from opspilot.connectors.transport import ConnectorError, GitHubScope
from opspilot.core.errors import ApiError
from opspilot.modules.agents.assessment import Observation as Evidence
from opspilot.modules.agents.assessment import governance_assessment
from opspilot.modules.agents.read_tools import reading
from opspilot.modules.runbooks.service import sanitize
from opspilot.modules.security_events.schemas import Observation
from opspilot.modules.security_events.service import assess, check_window

AT = datetime(2026, 1, 5, 12, tzinfo=UTC)


def test_classification_requires_independent_evidence() -> None:
    traffic = Observation(observed_at=AT, requests=550)
    assert assess(traffic, [100, 100], False) == ("INCONCLUSIVE", "INSUFFICIENT_BASELINE", None)
    assert assess(traffic, [90, 100, 110], False) == (
        "INCONCLUSIVE",
        "TRAFFIC_INCREASE_ONLY",
        100.0,
    )
    waf = Observation(observed_at=AT, requests=550, matches=28, action="BLOCK")
    assert assess(waf, [90, 100, 110], True, synthetic=True)[0] == "SUSPECTED"
    assert assess(waf, [], True)[0] == "PROVIDER_CONFIRMED"
    test = Observation(observed_at=AT, requests=550, context="TEST")
    assert assess(test, [], False, synthetic=True)[0] == "BENIGN"
    assert assess(test, [], False)[0] == "INCONCLUSIVE"


def test_replay_uses_completed_recent_intervals() -> None:
    now = AT + timedelta(minutes=15)
    assert check_window(AT, now) == AT
    for error in (now, AT - timedelta(days=36), AT - timedelta(minutes=1)):
        with pytest.raises(ApiError, match="completed UTC"):
            check_window(error, now)


def test_runbook_sanitizes_sensitive_content() -> None:
    body = (
        "Check origin. Contact synthetic@example.com. Host 198.51.100.12. token=canary123\n"
        "-----BEGIN PRIVATE KEY-----\nfixture-only\n-----END PRIVATE KEY-----"
    )
    result = sanitize(body)
    assert result.startswith("Check origin.")
    assert result.count("[redacted]") >= 4
    for value in ("synthetic@example.com", "198.51.100.12", "canary123", "fixture-only"):
        assert value not in result


def test_mixed_replay_cannot_support_live_security_claim() -> None:
    events = [
        {"classification": "SUSPECTED", "synthetic": True, "basis": "TRAFFIC_INCREASE_WITH_WAF"},
        {"classification": "INCONCLUSIVE", "synthetic": False, "basis": "INSUFFICIENT_BASELINE"},
    ]
    evidence = Evidence(uuid4(), reading("Cloudflare", {"security_events": events}, "Fixture"))
    result = governance_assessment(evidence)
    assert not result.hypotheses
    assert "1 came from synthetic replay" in result.summary
    assert "existing rate limits" in result.recommendations[0]


def test_provider_payload_and_repository_scope_validation() -> None:
    with pytest.raises(ConnectorError, match="INVALID_PROVIDER_RESPONSE"):
        parse_xml(b"<!DOCTYPE invalid><Response/>")
    assert (
        parse_xml(b'<Response xmlns="urn:fixture"><Value>ok</Value></Response>').findtext("Value")
        == "ok"
    )
    for repository in ("org/..", "org/%2f", "org/repo/extra"):
        with pytest.raises(ValidationError):
            GitHubScope.model_validate(
                {"repository": repository, "repository_id": 1, "deployment_environment": "sandbox"}
            )
