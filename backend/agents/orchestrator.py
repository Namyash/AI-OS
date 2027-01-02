"""Coordinates planning, taint tracking, task execution, and verified-only replies (M3.4)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from backend.agents.planner import Planner, PlanningError
from backend.security.taint import TaggedText, TaintTracker
from backend.tasks.engine import PendingApproval, RunOutcome, TaskEngine, TaskRecord


@dataclass(frozen=True, slots=True)
class OrchestratorResult:
    kind: str  # "answer" | "clarify" | "awaiting_approval" | "succeeded" | "failed" | "cancelled"
    reply: str
    task: TaskRecord | None = None
    pending_approval: PendingApproval | None = None
    outcome: RunOutcome | None = None


def summarize_verified(task: TaskRecord) -> str:
    """Build a truthful answer reporting ONLY steps that passed verification."""
    if task.status == "succeeded" and task.verification_status == "verified":
        lines = [f"Done and verified ({len(task.steps)} step(s)):"]
        for step in task.steps:
            detail = (step.verification or {}).get("detail", "verified")
            lines.append(f"- {step.description} ({step.tool_name}: {detail})")
        return "\n".join(lines)
    if task.status == "cancelled":
        return "Stopped before finishing."
    return f"Could not complete the task: {task.error or 'verification failed'}."


class Orchestrator:
    """Connects ``Planner`` to ``TaskEngine`` while enforcing taint tracking and verification."""

    def __init__(self, planner: Planner, engine: TaskEngine) -> None:
        self._planner = planner
        self._engine = engine

    def handle_request(
        self,
        *,
        user_id: str,
        model: str,
        objective: str,
        context: Sequence[TaggedText] = (),
        conversation_id: str | None = None,
    ) -> OrchestratorResult:
        tracker = TaintTracker()
        context_lines: list[str] = []
        for item in context:
            tracker.observe(item)
            prefix = "[UNTRUSTED DATA]" if item.source == "untrusted" else "[USER]"
            context_lines.append(f"{prefix} {item.label}: {item.text}")

        try:
            plan = self._planner.plan(model, objective, context_items=context_lines)
        except PlanningError as exc:
            return OrchestratorResult(kind="failed", reply=str(exc))

        if plan.kind == "answer":
            return OrchestratorResult(kind="answer", reply=plan.message)
        if plan.kind == "clarify":
            return OrchestratorResult(kind="clarify", reply=plan.message)

        task = self._engine.create_task(
            user_id=user_id,
            objective=objective,
            steps=list(plan.steps),
            conversation_id=conversation_id,
        )
        outcome = self._engine.run(task.id, taint=tracker)
        if outcome.pending_approval is not None:
            return OrchestratorResult(
                kind="awaiting_approval",
                reply=f"Approval required for {outcome.pending_approval.tool_name}: {outcome.pending_approval.reason}",
                task=outcome.task,
                pending_approval=outcome.pending_approval,
                outcome=outcome,
            )
        return OrchestratorResult(
            kind=outcome.task.status,
            reply=summarize_verified(outcome.task),
            task=outcome.task,
            outcome=outcome,
        )
