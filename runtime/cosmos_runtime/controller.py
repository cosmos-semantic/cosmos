"""Objective Loop Controller — Cosmos owns the loop (LOOP-1 / DEC-2026-0920-07).

The investigation (docs/investigations/2026-09-20-PERSISTENT-INTELLIGENCE-AND-
AUTONOMOUS-EXECUTION.md §9/§H1) found that Cosmos already has every loop
primitive — the ExecutionState machine, the ContinuationEngine, evidence/receipts
— but nothing *owns* the multi-cycle objective loop. Continuation is advised, not
driven; the model has to "remember to keep working." This controller closes that:

    OBSERVE (durable truth) -> REASON (continuation verdict) -> ACT (executor)
        -> [OBSERVE RESULT enforced by Invariant 1] -> back to OBSERVE

Cosmos decides *whether the objective is still open* (via the ContinuationEngine,
from durable state — no new decision logic); the model/executor only supplies the
next action. The controller also bounds the loop (spec §23 loop safety): a cycle
budget turns runaway or stuck execution into an honest ESCALATE rather than an
infinite loop. It reuses existing primitives only — no new engine, no new
persistence (Invariant 10).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .continuation import ContinuationDecision, ContinuationEngine, ContinuationVerdict
from .model import TaskState

# Failure states the controller routes through the continuation engine to decide
# repair vs. escalate vs. defer.
_FAILURE_STATES = {TaskState.FAILED, TaskState.VERIFICATION_FAILED, TaskState.BLOCKED}
# Task states that terminate this objective's loop successfully.
_DONE_STATES = {TaskState.COMPLETED, TaskState.CANCELLED}

DEFAULT_CYCLE_BUDGET = 50

# LC1.33 G3 / LP3 handoff row "Objective loop controller": the commissioned
# auto-trigger firing record for a real loop tick. Appended to the gitignored
# `.cosmos/triggers/objective-loop-controller.jsonl` by
# `tools.cosmos_session_start.record_trigger` (schema cosmos.trigger-record/1).
TRIGGER_CAPABILITY = "objective-loop-controller"
TRIGGER_KIND = "runtime:objective-loop-tick"
TRIGGER_SOURCE = "runtime/cosmos_runtime/controller.py ObjectiveLoopController.run"


def fire_loop_tick(root: Path | str | None, *, task_ref: str, result: str,
                   cycle: int, decision: str, outcome: str) -> None:
    """Append one loop-tick firing record. Best-effort by contract: a record
    that cannot be written must never raise into the loop it is observing."""
    if root is None:
        return
    try:
        from tools.cosmos_session_start import record_trigger
        record_trigger(
            Path(root), TRIGGER_CAPABILITY, TRIGGER_KIND, result,
            source=TRIGGER_SOURCE,
            detail={
                "task_ref": task_ref,
                "cycle": cycle,
                "decision": decision,
                "outcome": outcome,
            },
        )
    except Exception:  # noqa: BLE001 - the firing record is a side effect only
        return


@dataclass(slots=True)
class LoopOutcome:
    """The result of driving an objective loop to a terminal state."""

    decision: str          # final ContinuationDecision value (or "budget_exhausted")
    reason: str
    task_ref: str
    cycles: int            # how many ACT cycles ran
    history: list[str] = field(default_factory=list)  # verdict per cycle
    requires_human: bool = False
    # LC1.17 — objective-level convergence, filled in by the live engine path
    # (ExecutionEngine.run_objective). The controller itself never claims
    # convergence; only the path that observed the result can.
    obligation_ref: str | None = None   # spine back-reference of this task, if linked
    spine_state: str | None = None      # obligation state read from the spine, if readable
    converged: bool = False             # True only when agreement was *verified* live
    divergences: list[str] = field(default_factory=list)   # disagreements the live path refused to hide
    evidence_refs: list[str] = field(default_factory=list) # observed completion evidence

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision, "reason": self.reason, "task_ref": self.task_ref,
            "cycles": self.cycles, "history": list(self.history),
            "requires_human": self.requires_human,
            "obligation_ref": self.obligation_ref, "spine_state": self.spine_state,
            "converged": self.converged, "divergences": list(self.divergences),
            "evidence_refs": list(self.evidence_refs),
        }


# An executor performs ONE unit of work for a task and is expected to advance the
# task's durable state and, on completion, record a result observation (Invariant
# 1 — enforced by the store, so a non-observing executor cannot fake completion).
Executor = Callable[[str], None]


class ObjectiveLoopController:
    """Harness-owned loop: drives the ContinuationEngine to a terminal verdict."""

    def __init__(self, services, *, cycle_budget: int = DEFAULT_CYCLE_BUDGET,
                 engine: ContinuationEngine | None = None):
        self.services = services
        self.store = services.store
        self.engine = engine or ContinuationEngine(services)
        self.cycle_budget = cycle_budget

    def observe(self, task_ref: str) -> ContinuationVerdict:
        """REASON over a task's current outcome (continue/repair/defer/escalate/finish).

        Delegates entirely to the ContinuationEngine — the controller adds no new
        decision logic, it only *drives* the engine and enforces loop safety.
        """
        return self.engine.on_outcome(task_ref)

    def run(self, task_ref: str, executor: Executor, *,
            failure_signals: Callable[[str], list[str]] | None = None,
            cycle_budget: int | None = None) -> LoopOutcome:
        """Drive one objective to a terminal state, or escalate on budget.

        The controller — not the model — decides whether to keep going, from the
        task's durable state each cycle:

        * done (COMPLETED/CANCELLED)      -> FINISH;
        * HUMAN_REQUIRED                  -> ESCALATE (needs authority);
        * FAILED/VERIFICATION_FAILED/BLOCKED -> ask the engine: REPAIR/CONTINUE
          re-enter the loop; ESCALATE/DEFER stop;
        * otherwise (actionable)          -> ACT: call the executor for one unit.

        A stuck executor (state never advances) is bounded by the cycle budget
        and surfaced as an honest escalation — never an infinite loop (spec §23).
        Invariant 1 (enforced in the store) stops an executor from faking a
        completion without a recorded result observation.

        Every real tick appends one best-effort ``runtime:objective-loop-tick``
        firing record (LC1.33 G3) through ``record_trigger`` →
        ``.cosmos/triggers/objective-loop-controller.jsonl`` — the record of
        "the loop actually ran" for the auto-trigger census.
        """
        budget = cycle_budget if cycle_budget is not None else self.cycle_budget
        history: list[str] = []
        cycles = 0
        root = self._trigger_root()

        def stop(outcome: LoopOutcome) -> LoopOutcome:
            """Terminal tick: fire the commissioned record, then hand back."""
            fire_loop_tick(
                root, task_ref=outcome.task_ref, result=outcome.decision,
                cycle=outcome.cycles, decision=outcome.decision,
                outcome=outcome.reason)
            return outcome

        for _ in range(budget):
            task = self.store.get_task(task_ref)
            if task is None:
                raise KeyError(f"unknown task: {task_ref}")
            state = task.task_state
            # Verdict that authorizes this tick's ACT: the engine's verdict when
            # one was consulted (failure states), otherwise "act" — the state
            # machine says the task is actionable right now.
            act_decision = "act"

            if state in _DONE_STATES:
                return stop(LoopOutcome(
                    decision=ContinuationDecision.FINISH.value,
                    reason=f"objective reached terminal state {state.value}",
                    task_ref=task_ref, cycles=cycles, history=history))

            if state is TaskState.HUMAN_REQUIRED:
                verdict = self.observe(task_ref)
                history.append(verdict.decision.value)
                return stop(LoopOutcome(
                    decision=verdict.decision.value, reason=verdict.reason,
                    task_ref=task_ref, cycles=cycles, history=history, requires_human=True))

            if state in _FAILURE_STATES:
                signals = failure_signals(task_ref) if failure_signals else None
                verdict = self.observe(task_ref) if signals is None else \
                    self.engine.on_outcome(task_ref, failure_signals=signals)
                history.append(verdict.decision.value)
                if verdict.decision in (ContinuationDecision.ESCALATE, ContinuationDecision.DEFER):
                    return stop(LoopOutcome(
                        decision=verdict.decision.value, reason=verdict.reason,
                        task_ref=task_ref, cycles=cycles, history=history,
                        requires_human=verdict.requires_human))
                # REPAIR / CONTINUE: fall through to ACT another unit of work.
                act_decision = verdict.decision.value

            # ACT: one unit of work. The executor advances durable state.
            executor(task_ref)
            cycles += 1
            fire_loop_tick(
                root, task_ref=task_ref, result=act_decision, cycle=cycles,
                decision=act_decision,
                outcome=f"act cycle {cycles} of the driven objective loop")

        return stop(LoopOutcome(
            decision="budget_exhausted",
            reason=f"cycle budget ({budget}) exhausted without a terminal state; escalating (loop safety)",
            task_ref=task_ref, cycles=cycles, history=history, requires_human=True))

    def _trigger_root(self) -> Path | None:
        """Project root owning this runtime store — where firing records go.

        The commissioned record lives in the gitignored ``.cosmos/triggers/``
        of the checkout the store belongs to; a store created outside a Cosmos
        checkout has no project root, so nothing fires (best-effort by contract).
        """
        try:
            database_path = Path(self.services.config.database_path).resolve()
        except Exception:  # noqa: BLE001 - no config, no record
            return None
        return database_path.parent.parent if database_path.parent.name == ".cosmos" else None
