"""UIT is an assessment provider. Its only input is bounded, projected evidence."""

import asyncio
import json
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from pydantic import SecretStr

from opspilot.modules.agents.assessment import Observation
from opspilot.modules.agents.read_tools import METRICS, REASONS
from opspilot.modules.agents.schemas import RCA, AssessmentModel
from opspilot.modules.agents.service import redact

ENDPOINTS = {
    "gemma-4-26b": "https://llm.uit.edu.vn/gemma/v1/chat/completions",
    "qwen3.8-27b": "https://llm.uit.edu.vn/qwen/v1/chat/completions",
}
MAX_RESPONSE_BYTES = 32_768
MAX_INPUT_BYTES = 4096
MAX_OUTPUT_TOKENS = 1024
TIMEOUT = 10
REPLICAS = ("replicas", "readyReplicas", "availableReplicas", "unavailableReplicas")
EVENTS = set(REASONS) | {"OTHER"}
LOGS = {"ERROR", "TIMEOUT", "MEMORY_PRESSURE", "STARTUP", "OTHER"}
SYSTEM = (
    "Act as a read-only infrastructure analyst. Use only the provided observations. "
    "Missing sources are not proof. "
    "Do not infer an attack, root cause or recovery without evidence. "
    "Recommendations are advisory and must contain no commands, credentials or URLs. "
    "Return a single JSON object with status (SUPPORTED, PARTIAL or INCONCLUSIVE), "
    "summary, impact, "
    "hypotheses, missing_evidence and recommendations. Every hypothesis has statement, confidence "
    "(low, medium or high), supporting_evidence_ids and contradicting_evidence_ids. "
    "Cite the provided IDs only. Use INCONCLUSIVE with no hypotheses for insufficient evidence."
)
SENSITIVE_OUTPUT = re.compile(
    r"(?i)https?://|\b(?:sk-uit-|gh[pousr]_)[A-Za-z0-9_-]+|"
    r"\b(?:kubectl|powershell|curl)\s+|\b(?:\d{1,3}\.){3}\d{1,3}\b"
)


class ProviderUnavailable(RuntimeError):
    pass


def counts(items: object, field: str, allowed: set[str]) -> dict[str, object]:
    if not isinstance(items, list):
        return {}
    categories = (item.get(field) for item in items[:100] if isinstance(item, dict))
    return dict(
        Counter(value for value in categories if isinstance(value, str) and value in allowed)
    )


def projected(observation: Observation) -> dict[str, object]:
    item = observation.reading
    if not item.usable:
        return {}
    values = item.content
    if item.source == "Kubernetes":
        facts: dict[str, object] = {
            name: value
            for name in REPLICAS
            if type(value := values.get(name)) is int and 0 <= value <= 100_000
        }
        reasons = values.get("reasons")
        phase = values.get("phase")
        if phase in ("Pending", "Running", "Succeeded", "Failed", "Unknown"):
            facts["phase"] = phase
        if isinstance(reasons, list):
            approved = sorted({v for v in reasons[:32] if isinstance(v, str) and v in EVENTS})
            if approved:
                facts["reasons"] = approved
        return facts
    if item.source == "Kubernetes events":
        return counts(values.get("events"), "reason", EVENTS)
    if item.source in {"Kubernetes pod logs", "Loki"}:
        return counts(values.get("logs"), "category", LOGS)
    if item.source != "Prometheus":
        return {}
    template, points = values.get("template"), values.get("points")
    if not isinstance(template, str) or template not in METRICS or not isinstance(points, list):
        return {}
    series = [
        sample[1]
        for sample in points[:500]
        if isinstance(sample, list)
        and len(sample) == 2
        and type(sample[1]) in (int, float)
        and 0 <= sample[1] <= 1e20
        and math.isfinite(sample[1])
    ]
    return (
        {
            "template": template,
            "unit": METRICS[template][1],
            "samples": len(series),
            "min": min(series),
            "max": max(series),
            "last": series[-1],
        }
        if series
        else {}
    )


def evidence(observations: list[Observation]) -> list[dict[str, object]]:
    return [
        {
            "id": str(row.id),
            "source": row.reading.source,
            "status": row.reading.status,
            "facts": facts,
        }
        for row in observations[:8]
        if (facts := projected(row))
    ]


def checked_result(payload: object, citations: list[dict[str, object]], key: str) -> RCA:
    if not isinstance(payload, dict):
        raise ValueError("Invalid assessment envelope")
    try:
        choice = payload["choices"][0]
        message = choice["message"]
        content = message["content"]
    except (KeyError, TypeError, IndexError):
        raise ValueError("Invalid assessment envelope") from None
    if (
        not isinstance(choice, dict)
        or not isinstance(message, dict)
        or not isinstance(content, str)
        or len(content) > 9000
        or choice.get("finish_reason") != "stop"
        or message.get("tool_calls")
    ):
        raise ValueError("Incomplete or invalid assessment")
    match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content.strip(), flags=re.S)
    result = RCA.model_validate_json(match[1] if match else content)
    allowed = {row["id"] for row in citations}
    for claim in result.hypotheses:
        if not all(
            str(id) in allowed
            for id in (*claim.supporting_evidence_ids, *claim.contradicting_evidence_ids)
        ):
            raise ValueError("Assessment cited unavailable observations")
    for value in (
        result.summary,
        result.impact,
        *result.missing_evidence,
        *result.recommendations,
        *(claim.statement for claim in result.hypotheses),
    ):
        if key in value or redact(value) != value or SENSITIVE_OUTPUT.search(value):
            raise ValueError("Assessment contained prohibited text")
    return result


@dataclass
class UitAssessment:
    model: AssessmentModel
    key: SecretStr
    authorize: Callable[[], Awaitable[None]]
    total_tokens: int = 0

    async def assess(
        self, observations: list[Observation], missing: list[str], *, repair: bool
    ) -> RCA:
        await self.authorize()
        selected = evidence(observations)
        secret = self.key.get_secret_value().strip()
        if not secret or len(secret) > 512 or not re.fullmatch(r"[!-~]+", secret):
            raise ProviderUnavailable("Provider credential is unavailable")
        data = json.dumps(
            {"observations": selected, "unavailable_source_count": len(missing)},
            separators=(",", ":"),
            allow_nan=False,
        )
        if len(data.encode("ascii")) > MAX_INPUT_BYTES:
            raise ValueError("Assessment input exceeds budget")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": data},
            ],
            "max_tokens": MAX_OUTPUT_TOKENS,
            "temperature": 0,
            "stream": False,
        }
        if repair:
            payload["messages"].append(
                {
                    "role": "user",
                    "content": "Return valid RCA JSON with only the supplied evidence IDs.",
                }
            )
        try:
            async with (
                asyncio.timeout(TIMEOUT),
                ClientSession(trust_env=False, timeout=ClientTimeout(total=TIMEOUT)) as session,
                session.post(
                    ENDPOINTS[self.model],
                    json=payload,
                    allow_redirects=False,
                    headers={"Authorization": f"Bearer {secret}", "Accept": "application/json"},
                ) as response,
            ):
                if response.status != 200:
                    raise ProviderUnavailable("Provider request failed")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(4096):
                    if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise ValueError("Assessment response exceeds budget")
                    raw.extend(chunk)
        except (ClientError, TimeoutError, OSError):
            raise ProviderUnavailable("Provider is unavailable") from None
        result: Any = json.loads(raw)
        usage = result.get("usage") if isinstance(result, dict) else None
        total = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(total) is int and 0 <= total <= 32768:
            self.total_tokens += total
        return checked_result(result, selected, secret)
