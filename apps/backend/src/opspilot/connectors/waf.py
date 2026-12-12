from datetime import datetime, timedelta
from typing import Any

from opspilot.connectors.cache_metrics import cf_zone
from opspilot.connectors.transport import ConnectorError, Reader, Target
from opspilot.modules.security_events.schemas import Action, Observation

SETTINGS = """
query SecurityCapabilities($zone: string) {
  viewer { zones(filter: {zoneTag: $zone}) {
    zoneTag
    settings {
      firewallEventsAdaptiveGroups { enabled availableFields maxPageSize maxDuration notOlderThan }
      httpRequestsAdaptiveGroups { enabled availableFields maxPageSize maxDuration notOlderThan }
    }
  } }
}
"""
SOURCES = {"waf", "firewallmanaged", "firewallcustom", "firewallrules", "ratelimit", "l7ddos"}


async def capabilities(client: Reader, target: Target) -> dict[str, tuple[int, int]]:
    if not target.waf or target.zone_id is None:
        raise ConnectorError("policy", "WAF_NOT_AUTHORIZED")
    zone = cf_zone(
        await client.cloudflare_query(SETTINGS, {"zone": target.zone_id}), target.zone_id
    )
    settings = zone.get("settings")
    required = {
        "firewallEventsAdaptiveGroups": {
            "count",
            "dimensions_action",
            "dimensions_source",
            "dimensions_ruleId",
        },
        "httpRequestsAdaptiveGroups": {"count"},
    }
    result: dict[str, tuple[int, int]] = {}
    for key, fields in required.items():
        node = settings.get(key) if isinstance(settings, dict) else None
        if not isinstance(node, dict) or node.get("enabled") is not True:
            raise ConnectorError("capability", "WAF_PLAN_UNSUPPORTED")
        enabled = node.get("availableFields")
        duration, history, limit = (
            node.get(field) for field in ("maxDuration", "notOlderThan", "maxPageSize")
        )
        if (
            not isinstance(enabled, list)
            or not all(isinstance(field, str) for field in enabled)
            or not fields <= set(enabled)
            or type(duration) is not int
            or duration < 900
            or type(history) is not int
            or history < 900
            or type(limit) is not int
            or limit < 2
        ):
            raise ConnectorError("capability", "WAF_PLAN_UNSUPPORTED")
        result[key] = (min(limit, 100), history)
    return result


def render_action(raw: object) -> Action:
    if raw in ("block", "drop"):
        return "BLOCK"
    if raw in ("challenge", "managedchallenge", "jschallenge"):
        return "CHALLENGE"
    if raw in ("allow", "skip"):
        return "ALLOW"
    return "LOG" if raw == "log" else "OTHER"


def count(row: object) -> int:
    number = row.get("count") if isinstance(row, dict) else None
    if type(number) is not int or not 0 <= number <= 1_000_000_000:
        raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
    return number


async def aggregate(
    client: Reader,
    target: Target,
    at: datetime,
    now: datetime,
) -> tuple[Observation, list[dict[str, object]], bool]:
    scope = await capabilities(client, target)
    if any((now - at).total_seconds() > history for _, history in scope.values()):
        raise ConnectorError("capability", "WAF_WINDOW_UNAVAILABLE")
    limit, _ = scope["firewallEventsAdaptiveGroups"]
    query = f"""
    query DefensiveWindows($zone: string, $begin: Time, $end: Time) {{
      viewer {{ zones(filter: {{zoneTag: $zone}}) {{
        zoneTag
        waf: firewallEventsAdaptiveGroups(limit: {limit}, orderBy: [count_DESC],
          filter: {{datetime_geq: $begin, datetime_lt: $end}}) {{
            count dimensions {{ action source ruleId }}
        }}
        requests: httpRequestsAdaptiveGroups(limit: 1,
          filter: {{datetime_geq: $begin, datetime_lt: $end, requestSource: "eyeball"}}) {{
            count
        }}
      }} }}
    }}
    """
    assert target.zone_id is not None
    row = cf_zone(
        await client.cloudflare_query(
            query,
            {
                "zone": target.zone_id,
                "begin": at.isoformat(),
                "end": (at + timedelta(minutes=15)).isoformat(),
            },
        ),
        target.zone_id,
    )
    waf, traffic = row.get("waf"), row.get("requests")
    if (
        not isinstance(waf, list)
        or len(waf) >= limit
        or not isinstance(traffic, list)
        or len(traffic) != 1
    ):
        raise ConnectorError("capability", "WAF_WINDOW_INCOMPLETE")
    requests = count(traffic[0])
    findings: list[dict[str, object]] = []
    confirmed = False
    matches = 0
    action_counts: dict[Action, int] = {}
    for item in waf:
        dimensions: Any = item.get("dimensions") if isinstance(item, dict) else None
        if not isinstance(dimensions, dict):
            raise ConnectorError("capability", "INVALID_PROVIDER_RESPONSE")
        source = dimensions.get("source")
        source = source.lower() if isinstance(source, str) else "unknown"
        source = source if source in SOURCES else "other"
        action = render_action(dimensions.get("action"))
        rule = dimensions.get("ruleId")
        rule = (
            rule
            if isinstance(rule, str)
            and len(rule) == 32
            and all(c in "abcdef0123456789" for c in rule)
            else None
        )
        hits = count(item)
        action_counts[action] = action_counts.get(action, 0) + hits
        matches += hits
        findings.append({"source": source, "action": action, "rule": rule, "matches": hits})
        confirmed |= source == "l7ddos" and action in {"BLOCK", "CHALLENGE"} and hits > 0
    return (
        Observation(
            observed_at=at,
            requests=requests,
            matches=matches,
            action=max(action_counts, key=action_counts.__getitem__) if action_counts else "OTHER",
            category="APPLICATION" if confirmed else "UNSPECIFIED",
        ),
        findings,
        confirmed,
    )
