from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .model import ExecutionState, RuntimeEvent, TaskState, utc_now


@dataclass(frozen=True, slots=True)
class LearningSource:
    task_ref: str
    episode_ref: str
    actor_ref: str | None
    event_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    artifact_refs: tuple[str, ...]
    result_summary: str | None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("event_refs", "evidence_refs", "artifact_refs"):
            data[key] = list(data[key])
        return data


@dataclass(frozen=True, slots=True)
class CandidateProposal:
    statement: str
    knowledge_class: str
    scope_refs: tuple[str, ...]
    source_kind: str
    source_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    authority_claim: str
    provenance_entries: tuple[dict[str, Any], ...]
    proposed_by_ref: str | None
    reason: str = "durable execution learning"
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CandidateIntakeRecord:
    intake_id: str
    proposal_key: str
    proposed_statement: str
    proposed_knowledge_class: str
    proposed_scope_refs: tuple[str, ...]
    source_kind: str
    source_refs: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    authority_claim: str
    provenance_entries: tuple[dict[str, Any], ...]
    observed_at: str
    proposed_by_ref: str | None
    intake_policy: str
    result: str
    lifecycle_state: str = "candidate"
    diagnostics: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in (
            "proposed_scope_refs",
            "source_refs",
            "evidence_refs",
            "provenance_entries",
            "diagnostics",
        ):
            data[key] = list(data[key])
        return data


@dataclass(frozen=True, slots=True)
class MaintenanceHandoff:
    handoff_id: str
    episode_ref: str
    task_ref: str
    candidate_intake_refs: tuple[str, ...]
    no_learning: bool
    status: str
    queued_at: str
    provenance_refs: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["candidate_intake_refs"] = list(self.candidate_intake_refs)
        data["provenance_refs"] = list(self.provenance_refs)
        return data


@dataclass(frozen=True, slots=True)
class LearningHandoffResult:
    source: LearningSource
    candidates: tuple[CandidateIntakeRecord, ...]
    maintenance: MaintenanceHandoff
    reused_candidate_refs: tuple[str, ...] = ()


Extractor = Callable[[LearningSource], list[CandidateProposal] | tuple[CandidateProposal, ...]]


class LearningMaintenanceBridge:
    """Production handoff from completed execution to governed learning.

    This bridge creates Candidate Intake-compatible lifecycle evidence only.
    It never creates or activates Knowledge. Phase 4 validation and Phase 5
    maintenance remain the owners of lifecycle promotion and semantic updates.
    """

    INTAKE_POLICY = "cosmos.candidate-intake.runtime/1"
    MAINTENANCE_POLICY = "cosmos.maintenance.runtime-handoff/1"

    def __init__(self, services):
        self.services = services
        self.store = services.store

    @staticmethod
    def _stable_digest(value: Any) -> str:
        raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()

    def _source(self, episode_id: str) -> LearningSource:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if episode.state != ExecutionState.COMPLETED:
            raise ValueError("learning handoff requires a completed execution episode")
        if not episode.task_ref:
            raise ValueError("completed episode has no Task reference")
        task = self.store.get_task(episode.task_ref)
        if task is None or task.task_state != TaskState.COMPLETED:
            raise ValueError("learning handoff requires verified durable Task completion")

        events = self.store.list_events(episode_id)
        event_refs = tuple(f"runtime-event:{event.event_id}" for event in events if event.event_id is not None)
        evidence_refs: list[str] = []
        artifact_refs: list[str] = []
        for event in events:
            if event.event_type == "runtime.evidence.recorded":
                ref = event.payload.get("evidence_ref")
                if ref:
                    evidence_refs.append(str(ref))
            elif event.event_type == "runtime.artifact.recorded":
                ref = event.payload.get("artifact_ref")
                if ref:
                    artifact_refs.append(str(ref))

        return LearningSource(
            task_ref=task.task_ref,
            episode_ref=episode_id,
            actor_ref=episode.actor_ref,
            event_refs=event_refs,
            evidence_refs=tuple(sorted(set(evidence_refs))),
            artifact_refs=tuple(sorted(set(artifact_refs))),
            result_summary=task.result_summary,
        )

    def _validate_proposal(self, proposal: CandidateProposal) -> None:
        if not proposal.statement.strip():
            raise ValueError("candidate statement is required")
        if not proposal.knowledge_class.strip():
            raise ValueError("candidate knowledge_class is required")
        if not proposal.source_refs:
            raise ValueError("candidate requires at least one source reference")
        if not proposal.provenance_entries:
            raise ValueError("candidate requires provenance")
        if proposal.source_kind not in {
            "authoritative_observation",
            "execution_observation",
            "human_assertion",
            "model_inference",
            "deterministic_result",
            "derived_analysis",
            "imported_reference",
        }:
            raise ValueError(f"unsupported candidate source kind: {proposal.source_kind}")
        if proposal.authority_claim not in {"derived", "external", "cosmos"}:
            raise ValueError("candidate authority_claim must be explicit")

    def _candidate(self, proposal: CandidateProposal) -> CandidateIntakeRecord:
        self._validate_proposal(proposal)
        semantic = {
            "statement": " ".join(proposal.statement.lower().strip().split()),
            "knowledge_class": proposal.knowledge_class,
            "scope_refs": sorted(set(proposal.scope_refs)),
            "source_refs": sorted(set(proposal.source_refs)),
        }
        proposal_key = self._stable_digest(semantic)[:24]
        diagnostics = list(proposal.diagnostics)
        if not proposal.scope_refs and "scope_unspecified" not in diagnostics:
            diagnostics.append("scope_unspecified")
        return CandidateIntakeRecord(
            intake_id=f"runtime-intake:{proposal_key}",
            proposal_key=proposal_key,
            proposed_statement=proposal.statement.strip(),
            proposed_knowledge_class=proposal.knowledge_class,
            proposed_scope_refs=tuple(sorted(set(proposal.scope_refs))),
            source_kind=proposal.source_kind,
            source_refs=tuple(sorted(set(proposal.source_refs))),
            evidence_refs=tuple(sorted(set(proposal.evidence_refs))),
            authority_claim=proposal.authority_claim,
            provenance_entries=tuple(proposal.provenance_entries),
            observed_at=utc_now(),
            proposed_by_ref=proposal.proposed_by_ref,
            intake_policy=self.INTAKE_POLICY,
            result="accepted_candidate",
            lifecycle_state="candidate",
            diagnostics=tuple(sorted(set(diagnostics))),
        )

    def _existing_candidate_refs(self, episode_id: str) -> set[str]:
        refs = set()
        for event in self.store.list_events(episode_id):
            if event.event_type == "runtime.learning.candidate":
                ref = event.payload.get("intake_id")
                if ref:
                    refs.add(str(ref))
        return refs

    def extract_and_queue(
        self,
        episode_id: str,
        extractor: Extractor,
    ) -> LearningHandoffResult:
        source = self._source(episode_id)
        proposals = list(extractor(source))
        candidates = tuple(self._candidate(p) for p in proposals)
        if any(candidate.lifecycle_state != "candidate" for candidate in candidates):
            raise AssertionError("execution learning may only enter lifecycle as candidate")

        existing = self._existing_candidate_refs(episode_id)
        episode = self.store.get_episode(episode_id)
        assert episode is not None
        new_candidates = []
        reused = []
        for candidate in candidates:
            if candidate.intake_id in existing:
                reused.append(candidate.intake_id)
                continue
            self.store.append_event(RuntimeEvent(
                episode_id=episode_id,
                event_type="runtime.learning.candidate",
                occurred_at=candidate.observed_at,
                correlation_id=episode.correlation_id,
                payload=candidate.to_dict(),
            ))
            new_candidates.append(candidate)

        candidate_refs = tuple(candidate.intake_id for candidate in candidates)
        handoff_key = self._stable_digest({
            "episode_ref": episode_id,
            "task_ref": source.task_ref,
            "candidate_refs": candidate_refs,
            "no_learning": not candidates,
            "policy": self.MAINTENANCE_POLICY,
        })[:24]
        handoff = MaintenanceHandoff(
            handoff_id=f"maintenance-handoff:{handoff_key}",
            episode_ref=episode_id,
            task_ref=source.task_ref,
            candidate_intake_refs=candidate_refs,
            no_learning=not candidates,
            status="queued",
            queued_at=utc_now(),
            provenance_refs=tuple(sorted(set(
                (source.task_ref, source.episode_ref)
                + source.event_refs
                + source.evidence_refs
                + source.artifact_refs
            ))),
        )

        already_queued = any(
            event.event_type == "runtime.maintenance.queued"
            and event.payload.get("handoff_id") == handoff.handoff_id
            for event in self.store.list_events(episode_id)
        )
        if not already_queued:
            self.store.append_event(RuntimeEvent(
                episode_id=episode_id,
                event_type="runtime.maintenance.queued",
                occurred_at=handoff.queued_at,
                correlation_id=episode.correlation_id,
                payload=handoff.to_dict(),
            ))

        return LearningHandoffResult(
            source=source,
            candidates=candidates,
            maintenance=handoff,
            reused_candidate_refs=tuple(sorted(set(reused))),
        )
