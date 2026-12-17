"""Autonomous continuation engine for the Cosmos runtime.

Implements the owner-approved detour spec
`docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-SPEC.md` (verbatim copy of
the authored `autonomy.txt`), reconciled in
`docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-RECONCILIATION.md`.

Core invariant (spec §4):
    Human interaction must not be required merely to advance authorized
    execution. Human interaction is reserved for decisions genuinely
    requiring human authority, judgment, or intervention.

Design constraints honored here (spec §19-§21, §31-§32):
- Behavior, not architecture: a deterministic in-process library over the
  existing durable store and event stream. No bus, daemon, scheduler, queue,
  or polling system.
- Continuation is authorized by project truth: the engine can only schedule
  tasks that were already registered (authorized). It cannot create scope
  (§14-§15, §32).
- Failure is not a stop condition (§8-§9): repairable failures re-enter the
  authorized path, bounded by the same non-progress discipline the plan-
  fidelity admission gate uses (round-3 surface, round-5 hard block,
  oscillation/regression/no-progress interpretations) - so autonomy cannot
  become unbounded repetition (§17).
- Blocked work does not block the project (§10): blocked/deferred branches are
  parked; independent authorized work continues.
- Honest terminal state (§29): when nothing authorized remains actionable the
  verdict is FINISH. Stopping is correct behavior, not failure.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

try:
    from enum import StrEnum
except ImportError:
    from enum import Enum

    class StrEnum(str, Enum):
        pass

from .model import RuntimeEvent, TaskRecord, TaskState, utc_now

# Non-progress discipline mirrored from runtime.cosmos_runtime.admission
# (CaseAttemptState): round 3 of the same stuck case surfaces to the user,
# round 5 hard-blocks. "Progress" rounds (fewer failing signals than last
# round) do NOT advance the escalation counter - partial-but-improving repair
# keeps iterating quietly without bothering the user.
SURFACE_TO_USER_AT = 3
HARD_BLOCK_AT = 5


class ContinuationDecision(StrEnum):
    """The five consequence outcomes (spec §30 loop tail)."""

    CONTINUE = "continue"
    REPAIR = "repair"
    DEFER = "defer"
    ESCALATE = "escalate"
    FINISH = "finish"


@dataclass(frozen=True, slots=True)
class ContinuationVerdict:
    """One continuation evaluation: what happened, what it means, what next."""

    decision: ContinuationDecision
    reason: str
    task_ref: str | None = None
    next_task_ref: str | None = None
    requires_human: bool = False
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "reason": self.reason,
            "task_ref": self.task_ref,
            "next_task_ref": self.next_task_ref,
            "requires_human": self.requires_human,
            "detail": dict(self.detail),
        }


def _interpret(signals: set[str], previous: set[str] | None) -> str:
    """Classify a failure round against the previous one (admission semantics).

    Mirrors admission's verdict-diff interpretations: "progress" (fewer
    failing signals), "no_progress" (same), "swap" (something fixed AND
    something newly failing - the A->B->A oscillation shape, which counts as
    stuck), "regression" (new failures, nothing fixed).
    """
    if not signals:
        return "pass"
    if previous is None:
        return "no_progress"
    fixed = previous - signals
    new = signals - previous
    if fixed and new:
        return "swap"
    if new:
        return "regression"
    if signals < previous:
        return "progress"
    return "no_progress"


class ContinuationEngine:
    """Derives the next authorized action from durable task state.

    The engine never invents work: every candidate comes from the authorized
    task pool persisted in the store, and dependent work unlocks only through
    explicit `depends_on` edges (spec §7, §14-§15, §24).
    """

    def __init__(self, services, *, surface_to_user_at: int = SURFACE_TO_USER_AT,
                 hard_block_at: int = HARD_BLOCK_AT):
        self.services = services
        self.store = services.store
        self.surface_to_user_at = surface_to_user_at
        self.hard_block_at = hard_block_at

    # ---- durable bookkeeping (task.metadata["continuation"]) -------------

    def _book(self, task: TaskRecord) -> dict[str, Any]:
        return dict(task.metadata.get("continuation", {}))

    def _save_book(self, task_ref: str, book: dict[str, Any]) -> None:
        task = self.store.get_task(task_ref)
        if task is None:
            return
        metadata = dict(task.metadata)
        metadata["continuation"] = book
        with self.store._connect() as conn:
            conn.execute(
                "UPDATE runtime_tasks SET metadata_json = ?, updated_at = ? WHERE task_ref = ?",
                (json.dumps(metadata, sort_keys=True), utc_now(), task_ref),
            )

    # ---- authorized pool queries -----------------------------------------

    def deps_satisfied(self, task: TaskRecord, by_ref: dict[str, TaskRecord]) -> bool:
        """Every dependency exists and is completed (fail-safe on unknown refs)."""
        for ref in task.depends_on:
            dep = by_ref.get(ref)
            if dep is None or dep.task_state is not TaskState.COMPLETED:
                return False
        return True

    def actionable_tasks(self) -> list[TaskRecord]:
        """Authorized tasks that can proceed right now, in stable order.

        Actionable = non-terminal, not in flight, not awaiting a human, and
        every dependency completed. Deferred tasks re-enter this pool once
        their dependencies complete (spec §10: parked, not dead).
        """
        tasks = self.store.list_tasks()
        by_ref = {t.task_ref: t for t in tasks}
        eligible = {TaskState.PENDING, TaskState.DEFERRED}
        return [
            t for t in tasks
            if t.task_state in eligible and self.deps_satisfied(t, by_ref)
        ]

    def in_flight_tasks(self) -> list[TaskRecord]:
        tasks = self.store.list_tasks()
        flying = {TaskState.ACTIVE, TaskState.REPAIRING}
        return [t for t in tasks if t.task_state in flying]

    def verification_pending_tasks(self) -> list[TaskRecord]:
        tasks = self.store.list_tasks()
        return [t for t in tasks if t.task_state is TaskState.VERIFICATION_REQUIRED]

    def human_required_tasks(self) -> list[TaskRecord]:
        tasks = self.store.list_tasks()
        return [t for t in tasks if t.task_state is TaskState.HUMAN_REQUIRED]

    # ---- event emission (fail-safe) ---------------------------------------

    def _emit(self, task_ref: str, event_type: str, payload: dict[str, Any]) -> None:
        """Record a continuation event on the task's latest episode.

        A task without any episode (created directly in the store) still gets
        its durable state change; only the event is skipped.
        """
        episode = self.store.get_latest_episode_for_task(task_ref)
        if episode is None:
            return
        self.store.append_event(RuntimeEvent(
            episode_id=episode.episode_id,
            event_type=event_type,
            occurred_at=utc_now(),
            correlation_id=episode.correlation_id,
            payload=payload,
        ))

    # ---- outcome evaluation ----------------------------------------------

    def on_outcome(
        self,
        task_ref: str,
        *,
        failure_signals: list[str] | None = None,
        note: str = "",
    ) -> ContinuationVerdict:
        """Evaluate a task's current state and decide the next authorized action.

        Single entry point after a task changes state (completion, failure,
        verification failure, blocker). Never starts an episode itself; it
        returns the verdict and updates durable state/events so any agent -
        current or future, cold or warm - sees the same truth (spec §5, §23).
        """
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")

        if task.task_state is TaskState.COMPLETED:
            return self._after_completion(task)

        if task.task_state in {TaskState.FAILED, TaskState.VERIFICATION_FAILED, TaskState.BLOCKED}:
            return self._after_failure(task, failure_signals, note)

        if task.task_state is TaskState.HUMAN_REQUIRED:
            return ContinuationVerdict(
                decision=ContinuationDecision.ESCALATE,
                reason=self._book(task).get("escalation_reason", "human decision required"),
                task_ref=task_ref,
                requires_human=True,
                detail={"book": self._book(task)},
            )

        if task.task_state is TaskState.DEFERRED:
            return self._deferred_verdict(task)

        if task.task_state in {TaskState.ACTIVE, TaskState.REPAIRING}:
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="task is in flight; awaiting its outcome",
                task_ref=task_ref,
                detail={"state": task.task_state.value},
            )

        if task.task_state is TaskState.VERIFICATION_REQUIRED:
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="task completed and awaits independent verification",
                task_ref=task_ref,
                detail={"action": "verify", "state": task.task_state.value},
            )

        return self._dependency_waiting_verdict(task)

    def _after_completion(self, task: TaskRecord) -> ContinuationVerdict:
        """Completion is not a stop condition (spec §7)."""
        unlocked = [t for t in self.actionable_tasks() if task.task_ref in t.depends_on]
        others = [t for t in self.actionable_tasks() if t.task_ref != task.task_ref]
        if unlocked:
            nxt = unlocked[0]
            self._emit(task.task_ref, "continuation.dependent_unlocked", {
                "completed_task": task.task_ref,
                "unlocked_task": nxt.task_ref,
            })
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="completion unlocked authorized dependent work",
                task_ref=task.task_ref,
                next_task_ref=nxt.task_ref,
                detail={"unlocked": [t.task_ref for t in unlocked]},
            )
        if others:
            nxt = others[0]
            self._emit(task.task_ref, "continuation.continue_independent", {
                "completed_task": task.task_ref,
                "next_task": nxt.task_ref,
            })
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="independent authorized work remains actionable",
                task_ref=task.task_ref,
                next_task_ref=nxt.task_ref,
                detail={"actionable": [t.task_ref for t in others]},
            )
        self._emit(task.task_ref, "continuation.finish", {
            "completed_task": task.task_ref,
            "reason": "no authorized actionable work remains",
        })
        return ContinuationVerdict(
            decision=ContinuationDecision.FINISH,
            reason="no authorized actionable work remains (honest terminal state)",
            task_ref=task.task_ref,
            detail={"spec": "§29 stopping is correct behavior, not failure"},
        )

    def _after_failure(
        self,
        task: TaskRecord,
        failure_signals: list[str] | None,
        note: str,
    ) -> ContinuationVerdict:
        """Failure is not automatically a stop condition (spec §8-§9, §17).

        Applies the admission gate's non-progress discipline: progress rounds
        keep repairing quietly; stuck/oscillating/regressing rounds advance
        the counter; round-3 surfaces to the user; round-5 hard-blocks into
        HUMAN_REQUIRED. Autonomy never becomes unbounded repetition.
        """
        book = self._book(task)
        signals = {s for s in (failure_signals or [])}
        previous = {s for s in book.get("last_failed_signals", [])} or None
        interpretation = _interpret(signals, previous)

        consecutive = int(book.get("consecutive_failures", 0))
        if interpretation != "progress":
            consecutive += 1
        book.update({
            "repair_attempts": int(book.get("repair_attempts", 0)),
            "consecutive_failures": consecutive,
            "last_failed_signals": sorted(signals),
            "last_interpretation": interpretation,
        })
        book["history"] = (book.get("history") or [])[-9:] + [{
            "consecutive_failures": consecutive,
            "signals": sorted(signals),
            "interpretation": interpretation,
            "note": note,
            "at": utc_now(),
        }]
        self._save_book(task.task_ref, book)

        if consecutive >= self.hard_block_at:
            updated = self.store.set_task_state(task.task_ref, TaskState.HUMAN_REQUIRED)
            book["escalation_reason"] = (
                f"non-progress hard block: {consecutive} stuck repair rounds "
                f"(interpretation={interpretation})"
            )
            self._save_book(task.task_ref, book)
            self._emit(task.task_ref, "continuation.escalation_required", {
                "reason": book["escalation_reason"],
                "failure_signals": sorted(signals),
            })
            return ContinuationVerdict(
                decision=ContinuationDecision.ESCALATE,
                reason=book["escalation_reason"],
                task_ref=task.task_ref,
                requires_human=True,
                detail={"state": updated.task_state.value, "interpretation": interpretation},
            )

        # Bounded autonomous repair within authorized intent (Class B).
        book["repair_attempts"] = int(book["repair_attempts"]) + 1
        self._save_book(task.task_ref, book)
        self.store.set_task_state(task.task_ref, TaskState.REPAIRING)
        self._emit(task.task_ref, "continuation.repair_scheduled", {
            "repair_attempt": book["repair_attempts"],
            "interpretation": interpretation,
            "consecutive_failures": consecutive,
            "surface_to_user": consecutive >= self.surface_to_user_at,
            "failure_signals": sorted(signals),
            "note": note,
        })
        return ContinuationVerdict(
            decision=ContinuationDecision.REPAIR,
            reason=(
                f"repairable failure within authorized intent "
                f"(attempt {book['repair_attempts']}, interpretation={interpretation})"
            ),
            task_ref=task.task_ref,
            requires_human=consecutive >= self.surface_to_user_at,
            detail={
                "repair_attempt": book["repair_attempts"],
                "interpretation": interpretation,
                "consecutive_failures": consecutive,
                "state": TaskState.REPAIRING.value,
            },
        )

    def _deferred_verdict(self, task: TaskRecord) -> ContinuationVerdict:
        others = [t for t in self.actionable_tasks() if t.task_ref != task.task_ref]
        if others:
            return ContinuationVerdict(
                decision=ContinuationDecision.DEFER,
                reason="task parked; independent authorized work continues (spec §10)",
                task_ref=task.task_ref,
                next_task_ref=others[0].task_ref,
                detail={"deferred": task.task_ref, "actionable": [t.task_ref for t in others]},
            )
        return ContinuationVerdict(
            decision=ContinuationDecision.DEFER,
            reason="task parked; no other authorized work is actionable",
            task_ref=task.task_ref,
            detail={"deferred": task.task_ref},
        )

    def _dependency_waiting_verdict(self, task: TaskRecord) -> ContinuationVerdict:
        unmet = []
        tasks = {t.task_ref: t for t in self.store.list_tasks()}
        for ref in task.depends_on:
            dep = tasks.get(ref)
            if dep is None or dep.task_state is not TaskState.COMPLETED:
                unmet.append(ref)
        return ContinuationVerdict(
            decision=ContinuationDecision.DEFER,
            reason="dependencies not yet completed (dependency waiting)",
            task_ref=task.task_ref,
            detail={"unmet_dependencies": unmet},
        )

    # ---- actions -----------------------------------------------------------

    def select_next(self) -> ContinuationVerdict:
        """What should execute next, from durable truth alone (spec §3, §5)."""
        actionable = self.actionable_tasks()
        if actionable:
            nxt = actionable[0]
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="authorized actionable work exists",
                next_task_ref=nxt.task_ref,
                detail={"actionable": [t.task_ref for t in actionable]},
            )
        if self.in_flight_tasks():
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="work is in flight; awaiting its outcome",
                detail={"in_flight": [t.task_ref for t in self.in_flight_tasks()]},
            )
        if self.verification_pending_tasks():
            nxt = self.verification_pending_tasks()[0]
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="completed work awaits independent verification",
                next_task_ref=nxt.task_ref,
                detail={"action": "verify"},
            )
        humans = self.human_required_tasks()
        if humans:
            return ContinuationVerdict(
                decision=ContinuationDecision.ESCALATE,
                reason="remaining work requires a human decision",
                task_ref=humans[0].task_ref,
                requires_human=True,
                detail={"human_required": [t.task_ref for t in humans]},
            )
        return ContinuationVerdict(
            decision=ContinuationDecision.FINISH,
            reason="no authorized actionable work remains (honest terminal state)",
            detail={"spec": "§29"},
        )

    def defer(self, task_ref: str, *, reason: str) -> TaskRecord:
        """Park a task without killing the project (spec §10)."""
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")
        updated = self.store.set_task_state(task_ref, TaskState.DEFERRED)
        book = self._book(updated)
        book["deferred_reason"] = reason
        self._save_book(task_ref, book)
        self._emit(task_ref, "continuation.task_deferred", {"reason": reason})
        return updated

    def require_human(self, task_ref: str, *, reason: str) -> TaskRecord:
        """Hold affected work for a genuinely consequential decision (§16, §26)."""
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")
        updated = self.store.set_task_state(task_ref, TaskState.HUMAN_REQUIRED)
        book = self._book(updated)
        book["escalation_reason"] = reason
        self._save_book(task_ref, book)
        self._emit(task_ref, "continuation.escalation_required", {"reason": reason})
        return updated

    def resolve_human_decision(
        self,
        task_ref: str,
        *,
        approved: bool,
        decided_by: str,
        note: str = "",
    ) -> ContinuationVerdict:
        """A human decision updates authoritative state and reactivates the task.

        The affected work resumes without any additional "continue" instruction
        (spec Scenario J, §4). Denial is an honest terminal outcome for that
        task: it is cancelled, never silently dropped.
        """
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")
        book = self._book(task)
        book["human_decision"] = {
            "approved": approved,
            "decided_by": decided_by,
            "note": note,
            "at": utc_now(),
        }
        if approved:
            self.store.set_task_state(task_ref, TaskState.PENDING)
            self._save_book(task_ref, book)
            self._emit(task_ref, "continuation.human_decision_resolved", {
                "approved": True, "decided_by": decided_by, "note": note,
            })
            nxt = self.select_next()
            return ContinuationVerdict(
                decision=ContinuationDecision.CONTINUE,
                reason="human decision resolved; affected work reactivated",
                task_ref=task_ref,
                next_task_ref=nxt.next_task_ref,
                detail={"decision": "approved"},
            )
        updated = self.store.set_task_state(task_ref, TaskState.CANCELLED)
        self._save_book(task_ref, book)
        self._emit(task_ref, "continuation.human_decision_resolved", {
            "approved": False, "decided_by": decided_by, "note": note,
        })
        return ContinuationVerdict(
            decision=ContinuationDecision.FINISH,
            reason="human decision denied the task; it is cancelled, not manufactured",
            task_ref=task_ref,
            detail={"decision": "denied", "state": updated.task_state.value},
        )

    def mark_verified(
        self,
        task_ref: str,
        *,
        verified: bool,
        evidence_refs: list[str] | None = None,
        note: str = "",
    ) -> TaskRecord:
        """Targeted verification result (spec §9, §24): pass completes; fail
        creates actionable repair state rather than stopping the project."""
        task = self.store.get_task(task_ref)
        if task is None:
            raise KeyError(f"unknown task: {task_ref}")
        if verified:
            return self.store.complete_task(
                task_ref,
                evidence_refs=list(evidence_refs or []),
                result_summary=note or "targeted verification passed",
            )
        updated = self.store.set_task_state(task_ref, TaskState.VERIFICATION_FAILED)
        self._emit(task_ref, "continuation.verification_failed", {"note": note})
        return updated