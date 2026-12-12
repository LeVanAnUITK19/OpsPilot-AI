from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from pydantic import ValidationError

from opspilot.modules.agents.read_tools import Reading
from opspilot.modules.agents.schemas import RCA, Hypothesis


@dataclass(frozen=True)
class Observation:
    id: UUID
    reading: Reading


class AssessmentProvider(Protocol):
    async def assess(
        self, observations: list[Observation], missing: list[str], *, repair: bool
    ) -> object: ...


def cache_assessment(observation: Observation) -> RCA:
    data = observation.reading.content
    ratio = data.get("hit_ratio")
    periods: dict[str, dict[str, float]] = {}
    points = data.get("trend")
    if isinstance(points, list):
        for point in points:
            periods.setdefault(point["time"], {})[point["name"]] = point["value"]
    required = {"hit_ratio_sample", "origin_latency_p95_sample", "db_queries_sample"}
    aligned = [row for _, row in sorted(periods.items()) if required <= row.keys()]
    hypotheses = []
    missing = []
    if len(aligned) < 2:
        missing.append(
            "Two comparable windows with cache ratio, origin latency and DB-query counts"
        )
    else:
        earlier, later = aligned[0], aligned[-1]
        if (
            later["hit_ratio_sample"] < earlier["hit_ratio_sample"]
            and later["origin_latency_p95_sample"] > earlier["origin_latency_p95_sample"]
            and later["db_queries_sample"] > earlier["db_queries_sample"]
        ):
            hypotheses.append(
                Hypothesis(
                    statement=(
                        "The lower hit ratio coincided with higher origin latency "
                        "and DB query counts. "
                        "More misses may be contributing to increased backend work."
                    ),
                    confidence="low",
                    supporting_evidence_ids=[observation.id],
                    contradicting_evidence_ids=[],
                )
            )
    summary = (
        f"The observed {data['cache_layer']} hit ratio is {ratio:.1%} in the selected window."
        if isinstance(ratio, int | float)
        else "A hit ratio could not be calculated from the available cache observations."
    )
    return RCA(
        status="PARTIAL" if hypotheses else "INCONCLUSIVE",
        summary=summary,
        impact="The telemetry does not establish user impact or causality.",
        hypotheses=hypotheses,
        missing_evidence=missing,
        recommendations=[
            "Compare comparable traffic windows and review cache eligibility, evictions and expiry "
            "before considering a configuration change."
        ],
    )


def governance_assessment(observation: Observation) -> RCA:
    content = observation.reading.content
    summary = "Read scoped infrastructure measurements for the selected window."
    missing = ["Independent corroboration for cause and impact"]
    recommendations = ["Compare provider observations with application health in the same window."]
    hypotheses: list[Hypothesis] = []
    events = content.get("security_events")
    if isinstance(events, list):
        provider = [event for event in events if event.get("synthetic") is False]
        confirmed = any(event.get("classification") == "PROVIDER_CONFIRMED" for event in provider)
        suspected = any(event.get("classification") == "SUSPECTED" for event in provider)
        if confirmed or suspected:
            statement = (
                "A recorded provider mitigation signal supports the observed security finding."
                if confirmed
                else "Recorded traffic and matching defenses warrant investigation."
            )
            hypotheses.append(
                Hypothesis(
                    statement=statement,
                    confidence="medium" if confirmed else "low",
                    supporting_evidence_ids=[observation.id],
                    contradicting_evidence_ids=[],
                )
            )
        summary = f"Reviewed {len(events)} defensive observation(s) in the selected environment."
        replayed = len(events) - len(provider)
        if replayed:
            summary += f" {replayed} came from synthetic replay."
        if any(event.get("basis") == "INSUFFICIENT_BASELINE" for event in events):
            missing.append("At least three equivalent historical windows")
        recommendations = [
            "Review WAF matches and existing rate limits with origin health.",
            "Escalate persistent impact through the approved response process.",
        ]
    elif isinstance(content.get("deployments"), list):
        summary = "The evidence lists deployment timestamps and commit references."
        recommendations = [
            "Align deployments with the incident window and confirm any causal link independently."
        ]
    elif isinstance(content.get("runbook_citations"), list):
        summary = "The evidence contains scoped runbook excerpts and their document revisions."
        missing = []
        recommendations = [
            "Review the cited revision and obtain any operational approval separately."
        ]
    return RCA(
        status="PARTIAL" if hypotheses else "INCONCLUSIVE",
        summary=summary,
        impact="User impact requires independent telemetry.",
        hypotheses=hypotheses,
        missing_evidence=missing,
        recommendations=recommendations,
    )


class LocalAssessment:
    """Deterministic assessment of structured, redacted operational observations."""

    async def assess(
        self, observations: list[Observation], missing: list[str], *, repair: bool
    ) -> RCA:
        observed = [item for item in observations if item.reading.usable]
        governance = next(
            (
                item
                for item in observed
                if {"security_events", "runbook_citations", "cloud_metrics", "deployments"}
                & item.reading.content.keys()
            ),
            None,
        )
        if governance is not None:
            return governance_assessment(governance)
        cache = next((item for item in observed if "cache_layer" in item.reading.content), None)
        if cache is not None:
            return cache_assessment(cache)
        performance = next(
            (item for item in observed if "performance_run_id" in item.reading.content), None
        )
        if performance is not None:
            data = performance.reading.content
            p95, dropped = data.get("p95_ms"), data.get("dropped_iterations")
            saturated = isinstance(dropped, int | float) and dropped > 0
            hypotheses = (
                [
                    Hypothesis(
                        statement="Dropped iterations may indicate insufficient VUs or time.",
                        confidence="low",
                        supporting_evidence_ids=[performance.id],
                        contradicting_evidence_ids=[],
                    )
                ]
                if saturated
                else []
            )
            scaling = data.get("scaling")
            missing = []
            if not isinstance(scaling, dict) or scaling.get("peak_ready_replicas") is None:
                missing.append("Aligned HPA and deployment replica observations")
            return RCA(
                status="PARTIAL" if hypotheses else "INCONCLUSIVE",
                summary=f"The recorded run had p95 latency of {p95:.1f} ms."
                if isinstance(p95, int | float)
                else "The recorded run has no measured p95 latency.",
                impact="Application impact beyond this sandbox run is unknown.",
                hypotheses=hypotheses,
                missing_evidence=missing,
                recommendations=[
                    "Review replica readiness and generator saturation in the same window."
                ],
            )
        oom = []
        not_ready = []
        failed_logs = []
        for item in observed:
            content = item.reading.content
            reasons = content.get("reasons", [])
            events = content.get("events", [])
            logs = content.get("logs", [])
            if ("OOMKilled" in reasons if isinstance(reasons, list) else False) or (
                isinstance(events, list)
                and any(event.get("reason") == "OOMKilled" for event in events)
            ):
                oom.append(item.id)
            unavailable = content.get("unavailableReplicas")
            if isinstance(unavailable, int) and unavailable > 0:
                not_ready.append(item.id)
            if isinstance(logs, list) and any(
                entry.get("category") in {"ERROR", "TIMEOUT", "MEMORY_PRESSURE"} for entry in logs
            ):
                failed_logs.append(item.id)

        if oom:
            hypothesis = Hypothesis(
                statement="A recorded OOM termination points to possible memory exhaustion.",
                confidence="medium",
                supporting_evidence_ids=oom,
                contradicting_evidence_ids=[],
            )
        elif not_ready:
            hypothesis = Hypothesis(
                statement="Unavailable replicas may be contributing to the service symptom.",
                confidence="medium",
                supporting_evidence_ids=not_ready,
                contradicting_evidence_ids=[],
            )
        elif failed_logs:
            hypothesis = Hypothesis(
                statement="The sampled failures indicate a symptom that requires corroboration.",
                confidence="low",
                supporting_evidence_ids=failed_logs,
                contradicting_evidence_ids=[],
            )
        else:
            hypothesis = None

        limitations = list(dict.fromkeys(missing))[:7]
        if hypothesis is None:
            limitations.append("Corroborating evidence for a root cause")
        return RCA(
            status="PARTIAL" if hypothesis else "INCONCLUSIVE",
            summary="The collected evidence supports a preliminary hypothesis."
            if hypothesis
            else "The available telemetry does not establish a root cause.",
            impact="User impact is unknown from the available observations.",
            hypotheses=[hypothesis] if hypothesis else [],
            missing_evidence=limitations,
            recommendations=[
                "Review the cited telemetry and confirm the symptom in the selected environment."
            ],
        )


def validate_assessment(raw: object, evidence: dict[UUID, Observation]) -> RCA:
    model = RCA.model_validate(raw)
    if model.status == "SUPPORTED" and not model.hypotheses:
        raise ValueError("SUPPORTED requires a hypothesis")
    for hypothesis in model.hypotheses:
        support = set(hypothesis.supporting_evidence_ids)
        contradict = set(hypothesis.contradicting_evidence_ids)
        if not support or support & contradict or not (support | contradict) <= evidence.keys():
            raise ValueError("Evidence references must belong to this assessment")
        if any(not evidence[id].reading.usable for id in support | contradict):
            raise ValueError("Unavailable evidence cannot support a factual claim")
        if hypothesis.confidence == "high" and (
            contradict or len({evidence[id].reading.source for id in support}) < 2
        ):
            raise ValueError("High confidence requires corroboration")
    return model


async def assess(
    provider: AssessmentProvider,
    observations: list[Observation],
    missing: list[str],
) -> RCA:
    index = {item.id: item for item in observations}
    for repair in (False, True):
        try:
            return validate_assessment(
                await provider.assess(observations, missing, repair=repair), index
            )
        except (ValidationError, ValueError):
            continue
    return RCA(
        status="INCONCLUSIVE",
        summary="An assessment could not be validated against its evidence.",
        impact="Unknown.",
        hypotheses=[],
        missing_evidence=["Validated support for the proposed claims"],
        recommendations=["Review the collected observations independently."],
    )
