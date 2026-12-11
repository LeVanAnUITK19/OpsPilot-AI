from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.modules.agents.models import Evidence, Investigation, RCAResult, ToolExecution
from opspilot.modules.agents.service import redact
from opspilot.modules.incidents.models import Incident, IncidentEvent
from opspilot.modules.remediation.models import Proposal, Report, Verification
from opspilot.modules.remediation.schemas import ReportView
from opspilot.modules.remediation.service import lock_incident, proposal_view


def clean(value: object) -> object:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return value


def safe_markdown(value: object) -> str:
    line = str(value).replace("\n", " ").replace("\r", " ")
    return "".join(f"\\{char}" if char in r"\`*_{}[]()<>#!|&" else char for char in line)


async def present_report(db: AsyncSession, incident: Incident) -> ReportView:
    env, id = incident.environment_id, incident.id
    incident = await lock_incident(db, env, id)
    previous = await db.scalar(
        select(Report).where(
            Report.environment_id == env,
            Report.incident_id == id,
            Report.revision == incident.version,
        )
    )
    if previous is not None:
        return ReportView.model_validate(previous, from_attributes=True)

    timeline = list(
        await db.scalars(
            select(IncidentEvent)
            .where(
                IncidentEvent.environment_id == env,
                IncidentEvent.incident_id == id,
            )
            .order_by(IncidentEvent.created_at, IncidentEvent.id)
            .limit(1000)
        )
    )
    runs = select(Investigation.id).where(
        Investigation.environment_id == env, Investigation.incident_id == id
    )
    rcas = list(
        await db.scalars(
            select(RCAResult)
            .where(RCAResult.environment_id == env, RCAResult.run_id.in_(runs))
            .order_by(RCAResult.created_at, RCAResult.id)
            .limit(100)
        )
    )
    evidence = list(
        await db.scalars(
            select(Evidence)
            .join(
                ToolExecution,
                (Evidence.tool_execution_id == ToolExecution.id)
                & (Evidence.environment_id == ToolExecution.environment_id),
            )
            .where(Evidence.environment_id == env, ToolExecution.run_id.in_(runs))
            .order_by(Evidence.observed_at, Evidence.id)
            .limit(800)
        )
    )
    actions = list(
        await db.scalars(
            select(Proposal)
            .where(Proposal.environment_id == env, Proposal.incident_id == id)
            .order_by(Proposal.created_at, Proposal.id)
            .limit(100)
        )
    )
    verifications = list(
        await db.scalars(
            select(Verification)
            .where(Verification.environment_id == env, Verification.incident_id == id)
            .order_by(Verification.created_at)
            .limit(100)
        )
    )

    body: dict[str, object] = {
        "title": redact(incident.title),
        "status": incident.status,
        "severity": incident.severity,
        "created_at": incident.created_at.isoformat(),
        "environment_id": str(env),
        "closed_at": incident.closed_at.isoformat() if incident.closed_at else None,
        "close_reason": redact(incident.close_reason) if incident.close_reason else None,
        "timeline": [
            {
                "type": item.event_type,
                "created_at": item.created_at.isoformat(),
                "payload": clean(item.payload),
            }
            for item in timeline
        ],
        "evidence": [
            {
                "id": str(item.id),
                "source": item.source,
                "observed_at": item.observed_at.isoformat(),
                "summary": item.summary,
                "sha256": item.content_hash,
                "truncated": item.truncated,
            }
            for item in evidence
        ],
        "assessments": [
            {
                "run_id": str(item.run_id),
                "observed_at": item.created_at.isoformat(),
                "rca": clean(item.output),
            }
            for item in rcas
        ],
        "actions": [
            clean((await proposal_view(db, item)).model_dump(mode="json")) for item in actions
        ],
        "verifications": [
            {
                "id": str(item.id),
                "profile": item.profile,
                "state": item.state,
                "checks": clean(item.checks),
                "created_at": item.created_at.isoformat(),
            }
            for item in verifications
        ],
    }
    md = [
        f"# {safe_markdown(body['title'])}",
        "",
        f"{incident.severity} · {incident.status}",
        "",
        "## Timeline",
        *[f"- {x.created_at.isoformat()} · {x.event_type}" for x in timeline],
        "",
        "## Evidence",
        *[
            f"- {x.observed_at.isoformat()} · {x.source} · {safe_markdown(x.summary)} ({x.id})"
            for x in evidence
        ],
        "",
        "## RCA",
        *[
            f"- {x.created_at.isoformat()} · {safe_markdown(clean(x.output.get('summary')))}"
            for x in rcas
        ],
        "",
        "## Decisions and execution",
        *[f"- {x.created_at.isoformat()} · {x.id} · {x.status}" for x in actions],
        "",
        "## Verification",
        *[f"- {x.created_at.isoformat()} · {x.profile} · {x.state}" for x in verifications],
    ]
    for item in actions:
        summary = await proposal_view(db, item)
        if summary.decision:
            md.append(f"- Decision for {item.id}: {safe_markdown(summary.decision['decision'])}")
        if summary.execution:
            md.append(f"- Execution for {item.id}: {safe_markdown(summary.execution['status'])}")
    if incident.close_reason:
        md.extend(["", "## Closure", safe_markdown(redact(incident.close_reason))])
    response = ReportView(
        incident_id=id, revision=incident.version, markdown="\n".join(md) + "\n", report_json=body
    )
    await db.execute(
        insert(Report)
        .values(environment_id=env, **response.model_dump())
        .on_conflict_do_nothing(index_elements=["incident_id", "revision"])
    )
    return response
