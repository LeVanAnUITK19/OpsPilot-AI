"""Evaluate the local RCA baseline on explicitly labeled synthetic evidence shapes."""

import asyncio
import json
import time
from statistics import median, quantiles
from uuid import uuid4

from opspilot.modules.agents.assessment import (
    LocalAssessment,
    Observation,
    assess,
    validate_assessment,
)
from opspilot.modules.agents.read_tools import Reading, reading

# Each input represents one curated evidence case. Expected values name the independently
# assigned, permitted hypothesis or an abstention when the evidence cannot support one.
CASES = [
    ("recorded OOM event", {"events": [{"reason": "OOMKilled"}]}, "memory exhaustion"),
    ("prior container OOM", {"reasons": ["OOMKilled"]}, "memory exhaustion"),
    (
        "OOM among normal events",
        {"events": [{"reason": "Started"}, {"reason": "OOMKilled"}]},
        "memory exhaustion",
    ),
    (
        "OOM with replica loss",
        {"reasons": ["OOMKilled"], "unavailableReplicas": 2},
        "memory exhaustion",
    ),
    (
        "OOM with sampled timeout",
        {"reasons": ["OOMKilled"], "logs": [{"category": "TIMEOUT"}]},
        "memory exhaustion",
    ),
    ("one unavailable replica", {"unavailableReplicas": 1}, "Unavailable replicas"),
    ("three unavailable replicas", {"unavailableReplicas": 3}, "Unavailable replicas"),
    (
        "unavailable replicas and pull error",
        {"unavailableReplicas": 2, "events": [{"reason": "Failed"}]},
        "Unavailable replicas",
    ),
    (
        "unavailable replicas and app warning",
        {"unavailableReplicas": 1, "logs": [{"category": "ERROR"}]},
        "Unavailable replicas",
    ),
    (
        "readiness event with lagging deployment",
        {"events": [{"reason": "Unhealthy"}], "unavailableReplicas": 1},
        "Unavailable replicas",
    ),
    ("application error log", {"logs": [{"category": "ERROR"}]}, "sampled failures"),
    ("dependency timeout log", {"logs": [{"category": "TIMEOUT"}]}, "sampled failures"),
    (
        "memory pressure log without OOM",
        {"logs": [{"category": "MEMORY_PRESSURE"}]},
        "sampled failures",
    ),
    (
        "healthy replica count with error",
        {"unavailableReplicas": 0, "logs": [{"category": "ERROR"}]},
        "sampled failures",
    ),
    (
        "readiness warning with a timeout",
        {"events": [{"reason": "Unhealthy"}], "logs": [{"category": "TIMEOUT"}]},
        "sampled failures",
    ),
    ("no returned observations", {}, None),
    ("image pull failure cause unknown", {"events": [{"reason": "ErrImagePull"}]}, None),
    ("only a container start", {"events": [{"reason": "Started"}]}, None),
    ("ready workload only", {"unavailableReplicas": 0}, None),
    ("termination with unspecified cause", {"reasons": ["Error"]}, None),
]


async def main() -> None:
    model = LocalAssessment()
    results = []
    rejected = False
    durations = []
    for name, content, expected in CASES:
        evidence = Observation(uuid4(), reading("synthetic fixture", content, "Evaluation input"))
        start = time.perf_counter_ns()
        result = await assess(model, [evidence], [])
        durations.append((time.perf_counter_ns() - start) / 1_000_000)
        hypotheses = result.hypotheses
        if expected is None:
            correct = result.status == "INCONCLUSIVE" and not hypotheses
        else:
            correct = len(hypotheses) == 1 and expected in hypotheses[0].statement
        refs = [id for claim in hypotheses for id in claim.supporting_evidence_ids]
        valid = sum(id == evidence.id and evidence.reading.usable for id in refs)
        results.append(
            {
                "case": name,
                "correct": correct,
                "inconclusive": result.status == "INCONCLUSIVE",
                "references": len(refs),
                "valid_references": valid,
            }
        )
        if hypotheses and not rejected:
            invalid = result.model_dump()
            invalid["hypotheses"][0]["supporting_evidence_ids"] = [uuid4()]
            try:
                validate_assessment(invalid, {evidence.id: evidence})
            except ValueError:
                rejected = True

    refused = Observation(
        uuid4(),
        Reading(
            "synthetic fixture",
            "DENIED",
            "Scope denied",
            evidence.reading.observed_at,
            {"reasons": ["OOMKilled"]},
        ),
    )
    assert (await assess(model, [refused], ["Scope denied"])).status == "INCONCLUSIVE"
    assert rejected
    print(
        json.dumps(
            {
                "model": "LocalAssessment",
                "dataset": "curated synthetic label/evidence cases",
                "cases": len(results),
                "correct": sum(row["correct"] for row in results),
                "inconclusive": sum(row["inconclusive"] for row in results),
                "references": sum(row["references"] for row in results),
                "valid_references": sum(row["valid_references"] for row in results),
                "fabricated_id_negative_check": "rejected",
                "denied_evidence_negative_check": "inconclusive",
                "evaluation_duration_ms": {
                    "p50": round(median(durations), 4),
                    "p95": round(quantiles(durations, n=100)[94], 4),
                },
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
