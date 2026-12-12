import asyncio
import json
import logging
import random
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TypedDict
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Text, cast, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from opspilot.connectors.transport import ConnectorError, Policy
from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.modules.agents.assessment import LocalAssessment, Observation, assess
from opspilot.modules.agents.models import (
    AGENT_KINDS,
    CHAT,
    INVESTIGATION,
    Conversation,
    Evidence,
    Investigation,
    Message,
    ToolExecution,
)
from opspilot.modules.agents.read_tools import (
    Call,
    Reading,
    execute,
    mapped_target,
    resource_and_connector,
)
from opspilot.modules.agents.schemas import (
    LOCAL_MODEL,
    RCA,
    UIT_MODELS,
    AssessmentModel,
    ToolStatus,
)
from opspilot.modules.agents.service import finish, may_operate
from opspilot.modules.agents.uit import ProviderUnavailable, UitAssessment
from opspilot.modules.agents.uit import evidence as uit_evidence
from opspilot.modules.identity.security import digest
from opspilot.modules.incidents.models import Incident, Outbox
from opspilot.modules.incidents.relay import AGENT_STREAM
from opspilot.modules.incidents.schemas import Window
from opspilot.modules.integrations.models import Job

logger = logging.getLogger(__name__)
MAX_EVIDENCE_BYTES = 16_384
REFUSE = re.compile(
    r"(?i)\b(?:kubectl|bash|powershell|exec|reveal)\b|^\s*(?:please\s+)?(?:restart|delete|run|change)\b"
)


class StopRun(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


@dataclass(frozen=True)
class Task:
    id: UUID
    environment_id: UUID
    lease: datetime
    kind: str
    actor: UUID
    resource: UUID | None
    window: Window
    question: str
    max_calls: int
    deadline_seconds: int
    model: AssessmentModel


class GraphState(TypedDict):
    calls: list[Call]
    missing: list[str]
    observations: list[Observation]
    attempts: int
    rca: RCA | None
    assessment_model: AssessmentModel


class Collected(TypedDict):
    observations: list[Observation]
    missing: list[str]
    attempts: int


async def own_message(db: AsyncSession, job: Job) -> Message | None:
    return await db.scalar(
        select(Message)
        .join(
            Conversation,
            (Conversation.id == Message.conversation_id)
            & (Conversation.environment_id == Message.environment_id),
        )
        .where(
            Message.id == job.id,
            Message.environment_id == job.environment_id,
            Conversation.user_id == job.requested_by,
            Message.role == "ASSISTANT",
        )
    )


async def own_run(db: AsyncSession, job: Job) -> Investigation | None:
    return await db.scalar(
        select(Investigation).where(
            Investigation.id == job.id,
            Investigation.environment_id == job.environment_id,
            Investigation.requested_by == job.requested_by,
        )
    )


async def domain_record(db: AsyncSession, job: Job) -> Investigation | Message | None:
    return await own_run(db, job) if job.kind == INVESTIGATION else await own_message(db, job)


async def claim(engine: AsyncEngine, max_calls: int, deadline_seconds: int) -> Task | None:
    now = datetime.now(UTC)
    async with AsyncSession(engine) as db, db.begin():
        job = await db.scalar(
            select(Job)
            .join(
                Outbox,
                (Outbox.idempotency_key == "agent:" + cast(Job.id, Text))
                & (Outbox.job_type == Job.kind)
                & (Outbox.environment_id == Job.environment_id),
            )
            .where(
                Job.kind.in_(AGENT_KINDS),
                or_(
                    (Job.state == "QUEUED") & (Outbox.state == "SENT"),
                    (Job.state == "RUNNING") & (Job.lease_until <= now),
                ),
            )
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(of=Job, skip_locked=True)
        )
        if job is None:
            return None
        row = await domain_record(db, job)
        if row is None:
            job.state = "FAILED"
            job.error_code = "INVALID_JOB"
            job.lease_until = None
            job.result = None
            return None
        if row.cancel_requested:
            await finish(db, job, "CANCELLED", "CANCELLED_BY_USER")
            return None
        actor = job.requested_by
        if actor is None or not await may_operate(db, actor, job.environment_id):
            await finish(db, job, "CANCELLED", "SCOPE_REVOKED")
            return None
        if job.state == "RUNNING":
            await finish(db, job, "FAILED", "LEASE_EXPIRED")
            return None

        resource = None
        model: AssessmentModel = LOCAL_MODEL
        if isinstance(row, Investigation):
            incident = await db.scalar(
                select(Incident).where(
                    Incident.id == row.incident_id,
                    Incident.environment_id == row.environment_id,
                    Incident.status == "INVESTIGATING",
                )
            )
            if incident is None:
                await finish(db, job, "FAILED", "INCIDENT_STATE_CHANGED")
                return None
            resource = incident.resource_id
            question = str(row.budget.get("question", ""))
            selected = row.budget.get("model", LOCAL_MODEL)
            window = Window.model_validate(row.budget["window"])
        else:
            original = await db.scalar(
                select(Message.text).where(
                    Message.id == row.reply_to_id,
                    Message.environment_id == row.environment_id,
                    Message.conversation_id == row.conversation_id,
                    Message.role == "USER",
                )
            )
            if original is None:
                await finish(db, job, "FAILED", "INVALID_JOB")
                return None
            question = original
            result = job.result or {}
            target = result.get("resource_id")
            selected = result.get("model", LOCAL_MODEL)
            if isinstance(target, str):
                resource = UUID(target)
            window = Window(start=now - timedelta(minutes=15), end=now)

        if selected in UIT_MODELS:
            model = selected
        elif selected != LOCAL_MODEL:
            await finish(db, job, "FAILED", "INVALID_JOB")
            return None
        lease = now + timedelta(seconds=deadline_seconds + 15)
        job.state = row.state = "RUNNING"
        job.lease_until = lease
        if isinstance(row, Investigation):
            row.lease_until = lease
            row.started_at = now
        return Task(
            job.id,
            job.environment_id,
            lease,
            job.kind,
            actor,
            resource,
            window,
            question,
            max_calls,
            deadline_seconds,
            model,
        )


async def active(db: AsyncSession, task: Task, *, lock: bool = False) -> Job:
    query = select(Job).where(
        Job.id == task.id,
        Job.environment_id == task.environment_id,
        Job.kind == task.kind,
        Job.state == "RUNNING",
        Job.lease_until == task.lease,
    )
    job = await db.scalar(query.with_for_update() if lock else query)
    if job is None:
        raise StopRun("LEASE_EXPIRED")
    row = await domain_record(db, job)
    if datetime.now(UTC) >= task.lease:
        raise StopRun("LEASE_EXPIRED")
    if row is None or not await may_operate(db, task.actor, task.environment_id):
        raise StopRun("SCOPE_REVOKED")
    if row.cancel_requested:
        raise StopRun("CANCELLED_BY_USER")
    return job


async def plan(engine: AsyncEngine, task: Task, policy: Policy) -> tuple[list[Call], list[str]]:
    async with AsyncSession(engine) as db, db.begin():
        await active(db, task)
        prompt = task.question.lower()
        performance = re.search(
            r"\bperformance run:\s*([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\b", prompt
        )
        if performance:
            return [Call("get_performance_result", UUID(performance[1]), task.window)], []
        runbooks = re.search(r"^runbook:\s*([^\n]{1,500})", prompt)
        if runbooks and policy.runbooks_enabled:
            return [Call("search_runbooks", None, task.window, runbooks[1].strip())], []
        if policy.security_enabled and prompt.startswith(("security events", "waf events")):
            window = task.window
            if task.kind == CHAT:
                window = Window(start=window.end - timedelta(hours=1), end=window.end)
            return [Call("get_security_events", None, window)], []
        cloud = prompt.startswith(("aws ", "github deployment"))
        if cloud:
            if task.resource is None:
                return [], ["Select a permitted resource for cloud or deployment telemetry"]
            if prompt.startswith("github deployment"):
                return [Call("get_deployment_history", task.resource, task.window)], []
            names = {"cpu": "CPU_USAGE", "network": "NETWORK_BYTES", "alb": "ALB_ERROR_RATE"}
            parts = prompt.split()
            template = names.get(parts[1], "EC2_STATUS") if len(parts) > 1 else "EC2_STATUS"
            return [Call("get_cloud_metrics", task.resource, task.window, template)], []
        if policy.cache_enabled and re.search(r"\b(?:redis|cache|cdn|cloudflare)\b", prompt):
            layer = "CDN" if re.search(r"\b(?:cdn|cloudflare)\b", prompt) else "REDIS"
            return [Call("query_cache_metrics", None, task.window, layer)], []
        if task.resource is None:
            return [], ["Select a discovered resource with verified telemetry mappings"]
        try:
            resource, _ = await resource_and_connector(db, task.environment_id, task.resource)
        except ConnectorError:
            return [], ["A fresh, authorized Kubernetes resource"]
        calls = [
            Call("get_resource_health", resource.id, task.window),
            Call("get_kubernetes_events", resource.id, task.window),
        ]
        if resource.kind == "Pod":
            previous = bool(re.search(r"\b(?:previous|prior)\b", task.question, re.IGNORECASE))
            calls.append(Call("get_pod_logs", resource.id, task.window, previous=previous))
        missing = []
        for kind in ("PROMETHEUS", "LOKI"):
            try:
                await mapped_target(db, resource, kind)
            except ConnectorError:
                missing.append(f"One verified {kind.title()} mapping")
                continue
            if kind == "PROMETHEUS":
                metric = next(
                    (
                        template
                        for token, template in (
                            ("latency", "HTTP_LATENCY_P95"),
                            ("error rate", "HTTP_ERROR_RATE"),
                            ("request rate", "REQUEST_RATE"),
                            ("ready replica", "READY_REPLICAS"),
                            ("throttl", "CPU_THROTTLING"),
                            ("cpu", "CPU_USAGE"),
                            ("memory limit", "MEMORY_LIMIT"),
                        )
                        if token in prompt
                    ),
                    "MEMORY_USAGE",
                )
                calls.append(Call("query_metrics", resource.id, task.window, metric))
            else:
                logs = next(
                    (
                        template
                        for token, template in (
                            ("timeout", "TIMEOUTS"),
                            ("error", "ERRORS"),
                            ("startup", "STARTUP"),
                        )
                        if token in prompt
                    ),
                    "RECENT",
                )
                calls.append(Call("query_logs", resource.id, task.window, logs))
        return calls, missing


def evidence_content(call: Call, observation: Reading) -> tuple[dict[str, object], str, bool]:
    measurements = observation.content.copy()
    truncated = observation.status == "TRUNCATED"
    while True:
        content: dict[str, object] = {
            "tool": call.name,
            "arguments": call.args(),
            "status": observation.status if not truncated else "TRUNCATED",
            "error_code": observation.error_code,
            "observations": measurements,
            "limitations": ["Provider results were bounded."] if truncated else [],
        }
        encoded = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        if len(encoded.encode()) <= MAX_EVIDENCE_BYTES:
            return content, digest(encoded), truncated
        for key in ("points", "events", "logs"):
            items = measurements.get(key)
            if isinstance(items, list) and items:
                measurements[key] = items[: len(items) // 2]
                break
        else:
            measurements.clear()
        truncated = True


async def persist(
    engine: AsyncEngine,
    task: Task,
    call: Call,
    result: Reading,
    started: datetime,
) -> Observation:
    async with AsyncSession(engine) as db, db.begin():
        await active(db, task, lock=True)
        content, checksum, truncated = evidence_content(call, result)
        entry = ToolExecution(
            environment_id=task.environment_id,
            run_id=task.id if task.kind == INVESTIGATION else None,
            message_id=task.id if task.kind == CHAT else None,
            tool=call.name,
            args_redacted=call.args(),
            status="TRUNCATED" if truncated else result.status,
            error_code=result.error_code,
            started_at=started,
            finished_at=max(started, datetime.now(UTC)),
        )
        db.add(entry)
        await db.flush()
        evidence = Evidence(
            environment_id=task.environment_id,
            tool_execution_id=entry.id,
            source=result.source,
            observed_at=result.observed_at,
            summary=result.summary,
            content=content,
            content_hash=checksum,
            truncated=truncated,
        )
        db.add(evidence)
        await db.flush()
        sanitized = content["observations"]
        assert isinstance(sanitized, dict)
        return Observation(evidence.id, replace(result, content=sanitized))


def failure(call: Call, error: ConnectorError) -> Reading:
    status: ToolStatus = "DENIED" if error.step in {"policy", "auth"} else "ERROR"
    return Reading(
        call.name,
        status,
        "The scoped provider read was unavailable.",
        datetime.now(UTC),
        error_code=error.code,
    )


async def collect(engine: AsyncEngine, policy: Policy, task: Task, state: GraphState) -> Collected:
    observations = state["observations"].copy()
    missing = state["missing"].copy()
    attempts = state["attempts"]
    for call in state["calls"]:
        for retry in range(3):
            if attempts >= task.max_calls:
                break
            attempts += 1
            started = datetime.now(UTC)
            transient = False
            try:
                async with AsyncSession(engine) as db, db.begin(), asyncio.timeout(8):
                    await active(db, task)
                    result = await execute(db, policy, task.environment_id, call)
            except ConnectorError as error:
                result = failure(call, error)
                transient = error.step == "reachability"
            except TimeoutError:
                result = Reading(
                    call.name,
                    "TIMEOUT",
                    "The scoped provider read timed out.",
                    datetime.now(UTC),
                    error_code="PROVIDER_TIMEOUT",
                )
                transient = True
            observations.append(await persist(engine, task, call, result, started))
            if not transient or retry == 2:
                if not result.usable:
                    missing.append(f"{call.name}: {result.error_code or result.status}")
                break
            await asyncio.sleep(0.15 * (retry + 1) + random.uniform(0, 0.1))
        if attempts >= task.max_calls:
            missing.append("Additional telemetry was skipped at the tool budget")
            break
    return {"observations": observations, "missing": missing, "attempts": attempts}


async def investigate(
    engine: AsyncEngine, policy: Policy, task: Task, settings: Settings
) -> GraphState:
    async def prepare(state: GraphState) -> dict[str, object]:
        calls, missing = await plan(engine, task, policy)
        await checkpoint(engine, task, "PLAN_READY", state["attempts"])
        return {"calls": calls, "missing": missing}

    async def gather(state: GraphState) -> dict[str, object]:
        updated = await collect(engine, policy, task, state)
        await checkpoint(engine, task, "TELEMETRY_COLLECTED", updated["attempts"])
        return dict(updated)

    async def summarize(state: GraphState) -> dict[str, object]:
        observations, missing = state["observations"], state["missing"]

        async def authorize() -> None:
            async with AsyncSession(engine) as db, db.begin():
                await active(db, task)

        await authorize()
        used = LOCAL_MODEL
        tokens = 0
        if task.model in UIT_MODELS:
            key = settings.uit_llm_api_key
            if not uit_evidence(observations):
                missing = [
                    *missing,
                    "No shareable infrastructure evidence for the selected UIT model.",
                ]
            elif settings.uit_models_enabled and key:
                provider = UitAssessment(task.model, key, authorize)
                try:
                    result = await assess(provider, observations, missing)
                except ProviderUnavailable:
                    missing = [*missing, "The selected UIT model was unavailable."]
                else:
                    used = task.model
                tokens = provider.total_tokens
            else:
                missing = [*missing, "The selected UIT model is unavailable in this deployment."]
        if used == LOCAL_MODEL:
            result = await assess(LocalAssessment(), observations, missing)
            if task.model != LOCAL_MODEL and missing and missing[-1] not in result.missing_evidence:
                result.missing_evidence = [*result.missing_evidence[:7], missing[-1]]
        await checkpoint(engine, task, "ASSESSMENT_COMPLETE", state["attempts"], used, tokens)
        return {"rca": result, "assessment_model": used}

    graph = StateGraph(GraphState)
    graph.add_node("plan", prepare)
    graph.add_node("collect", gather)
    graph.add_node("assess", summarize)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "collect")
    graph.add_edge("collect", "assess")
    graph.add_edge("assess", END)
    initial: GraphState = {
        "calls": [],
        "missing": [],
        "observations": [],
        "attempts": 0,
        "rca": None,
        "assessment_model": LOCAL_MODEL,
    }
    with tracing_context(enabled=False):
        result = await graph.compile().ainvoke(initial)
    return GraphState(
        calls=result["calls"],
        missing=result["missing"],
        observations=result["observations"],
        attempts=result["attempts"],
        rca=result["rca"],
        assessment_model=result["assessment_model"],
    )


async def checkpoint(
    engine: AsyncEngine,
    task: Task,
    phase: str,
    attempts: int,
    assessment_model: AssessmentModel | None = None,
    total_tokens: int = 0,
) -> None:
    async with AsyncSession(engine) as db, db.begin():
        job = await active(db, task, lock=True)
        progress: dict[str, object] = {
            "phase": phase,
            "attempts": attempts,
            "assessment_model_requested": task.model,
        }
        if assessment_model is not None:
            progress["assessment_model_used"] = assessment_model
        if total_tokens:
            progress["assessment_total_tokens"] = total_tokens
        run = await own_run(db, job) if job.kind == INVESTIGATION else None
        if run is not None:
            run.budget = {**run.budget, "checkpoint": progress}
        else:
            job.result = {**(job.result or {}), "checkpoint": progress}


async def verify_references(db: AsyncSession, task: Task, state: GraphState, rca: RCA) -> None:
    ids = {
        id
        for hypothesis in rca.hypotheses
        for id in (*hypothesis.supporting_evidence_ids, *hypothesis.contradicting_evidence_ids)
    }
    if task.kind == CHAT:
        ids.update(item.id for item in state["observations"] if item.reading.usable)
    if not ids:
        return
    owner = ToolExecution.run_id if task.kind == INVESTIGATION else ToolExecution.message_id
    query = (
        select(Evidence.id)
        .join(
            ToolExecution,
            (ToolExecution.id == Evidence.tool_execution_id)
            & (ToolExecution.environment_id == Evidence.environment_id),
        )
        .where(
            Evidence.environment_id == task.environment_id, Evidence.id.in_(ids), owner == task.id
        )
    )
    if set(await db.scalars(query)) != ids:
        raise ValueError("Evidence left the authorized assessment scope")


def chat_reply(state: GraphState, rca: RCA) -> str:
    references = [item.id for item in state["observations"] if item.reading.usable]
    security = any("security_events" in item.reading.content for item in state["observations"])
    hypotheses = [
        f"{item.statement} Confidence is {item.confidence}." if security else item.statement
        for item in rca.hypotheses
    ]
    parts = [rca.summary, *hypotheses, rca.impact]
    if rca.missing_evidence:
        parts.append("Missing evidence: " + "; ".join(rca.missing_evidence))
    if any(
        {
            "cache_layer",
            "performance_run_id",
            "security_events",
            "runbook_citations",
            "cloud_metrics",
            "deployments",
        }
        & item.reading.content.keys()
        for item in state["observations"]
    ):
        parts.extend(rca.recommendations)
    parts.extend(f"Evidence {id}" for id in references)
    return "\n".join(parts)


async def fail(engine: AsyncEngine, task: Task, error: str) -> None:
    async with AsyncSession(engine) as db, db.begin():
        job = await db.scalar(
            select(Job)
            .where(
                Job.id == task.id,
                Job.environment_id == task.environment_id,
                Job.kind == task.kind,
                Job.state == "RUNNING",
                Job.lease_until == task.lease,
            )
            .with_for_update()
        )
        if job is not None:
            domain = await domain_record(db, job)
            if domain is not None and domain.cancel_requested:
                error = "CANCELLED_BY_USER"
            await finish(
                db,
                job,
                "CANCELLED" if error in {"SCOPE_REVOKED", "CANCELLED_BY_USER"} else "FAILED",
                error,
            )


async def work(engine: AsyncEngine, policy: Policy, task: Task, settings: Settings) -> None:
    try:
        async with asyncio.timeout(task.deadline_seconds):
            state = None
            refusal = task.kind == CHAT and REFUSE.search(task.question)
            if not refusal:
                state = await investigate(engine, policy, task, settings)
            async with AsyncSession(engine) as db, db.begin():
                job = await active(db, task, lock=True)
                if refusal:
                    await finish(
                        db,
                        job,
                        "SUCCEEDED",
                        reply=(
                            "ChatOps can inspect scoped telemetry. "
                            "Use an approved workflow for actions."
                        ),
                    )
                elif state is not None and state["rca"] is not None:
                    rca = state["rca"]
                    await verify_references(db, task, state, rca)
                    reply = ""
                    if task.kind == CHAT:
                        reply = chat_reply(state, rca)
                        if task.model != LOCAL_MODEL:
                            reply = f"Assessment model · {state['assessment_model']}\n{reply}"
                    await finish(
                        db,
                        job,
                        "SUCCEEDED",
                        rca=rca if task.kind == INVESTIGATION else None,
                        reply=reply,
                    )
                else:
                    await finish(db, job, "FAILED", "ASSESSMENT_UNAVAILABLE")
    except StopRun as error:
        await fail(engine, task, error.code)
    except TimeoutError:
        await fail(engine, task, "BUDGET_EXPIRED")
    except (SQLAlchemyError, ValueError, KeyError):
        logger.warning("Agent job could not complete")
        await fail(engine, task, "ASSESSMENT_UNAVAILABLE")


async def run() -> None:
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings reads the database password.
    engine = create_database_engine(settings)
    policy = Policy.configured(settings)
    broker = Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        socket_connect_timeout=2,
        socket_timeout=2,
    )
    try:
        while True:
            try:
                task = await claim(
                    engine, settings.agent_max_calls, settings.agent_deadline_seconds
                )
                if task is None:
                    try:
                        await broker.xread({AGENT_STREAM: "$"}, count=1, block=1000)
                    except RedisError:
                        await asyncio.sleep(1)
                else:
                    await work(engine, policy, task, settings)
            except SQLAlchemyError:
                logger.warning("Agent database operation failed")
                await asyncio.sleep(5)
    finally:
        await broker.aclose()
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())
