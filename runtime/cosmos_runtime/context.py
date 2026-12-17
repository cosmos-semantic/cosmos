from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from tools import reference_context_binder as canonical_binder

from .ids import new_runtime_id
from .model import (
    ExecutionState,
    RuntimeErrorInfo,
    RuntimeEvent,
    TERMINAL_STATES,
    utc_now,
)


class BindingFailure(RuntimeError):
    def __init__(self, status: str, diagnostics: list[str]):
        super().__init__(f"context binding failed: {status}: {'; '.join(diagnostics)}")
        self.status = status
        self.diagnostics = diagnostics


@dataclass(slots=True)
class RuntimeInput:
    episode_id: str
    task_ref: str
    objective: str
    binding_id: str
    context_revision: str
    context_bundle: dict[str, Any]
    context_records: list[dict[str, Any]]
    execution_status: str
    capability_descriptions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "episode_id": self.episode_id,
            "task_ref": self.task_ref,
            "objective": self.objective,
            "binding_id": self.binding_id,
            "context_revision": self.context_revision,
            "context_bundle": self.context_bundle,
            "context_records": self.context_records,
            "execution_status": self.execution_status,
            "capability_descriptions": self.capability_descriptions,
        }


class ContextBindingService:
    _OVERRIDABLE_BINDING_OPTIONS = {
        "max_hops",
        "max_candidates",
        "max_context_units",
        "minimum_optional_score",
        "required_optional_roles",
        "require_explicit_anchors",
    }

    def __init__(self, services):
        self.services = services
        self.store = services.store

    def requires_rebind(self, episode_id: str, graph_revision: str) -> bool:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        return episode.context_revision != graph_revision

    def _task_projection(self, task) -> dict[str, Any]:
        return {
            "id": task.task_ref,
            "record_type": "node",
            "node_type": "task",
            "objective": task.objective,
            "task_state": task.task_state.value,
            "completion_evidence_refs": list(task.completion_evidence_refs),
            "requested_by_ref": task.requested_by_ref,
        }

    def _binding_options(self, package, binding_options: dict[str, Any] | None) -> dict[str, Any]:
        options = {
            "explicit_anchor_refs": list(package.scope_refs),
            "max_hops": 4,
            "max_candidates": 128,
            "max_context_units": 8,
            "minimum_optional_score": 35,
        }
        if not binding_options:
            return options

        forbidden = sorted(set(binding_options) - self._OVERRIDABLE_BINDING_OPTIONS)
        if forbidden:
            raise BindingFailure(
                "failed_integrity",
                [
                    "runtime binding options cannot override durable execution-package scope "
                    f"or unsupported binder inputs: {', '.join(forbidden)}"
                ],
            )
        options.update(binding_options)
        # Package scope is durable intake state and is never caller-overridable here.
        options["explicit_anchor_refs"] = list(package.scope_refs)
        return options

    def _governing_path_integrity(
        self,
        records: list[dict[str, Any]],
        result: dict[str, Any],
    ) -> list[str]:
        nodes = {r["id"]: r for r in records if r.get("record_type") == "node"}
        governing_candidates: list[tuple[dict[str, Any], dict[str, Any]]] = []

        for candidate in (result.get("discovery") or {}).get("candidates", []):
            path = candidate.get("path") or []
            if not any(step.get("relation") == "core.governed_by" for step in path):
                continue
            node = nodes.get(candidate.get("record_ref"))
            if node and node.get("node_type") == "knowledge":
                governing_candidates.append((candidate, node))

        if not governing_candidates:
            return []

        active_refs = {
            node["id"]
            for _, node in governing_candidates
            if node.get("lifecycle_state") == "active"
        }
        selected = {
            item["source_ref"]
            for item in (result.get("bundle_preview") or {}).get("items", [])
        }

        diagnostics: list[str] = []
        if not active_refs:
            non_current = sorted(
                f"{node['id']}({node.get('lifecycle_state', 'unknown')})"
                for _, node in governing_candidates
            )
            diagnostics.append(
                "governing path exists but no current active governor is available: "
                + ", ".join(non_current)
            )
            return diagnostics

        missing = sorted(active_refs - selected)
        if missing:
            diagnostics.append(
                "current mandatory governors missing from bundle: " + ", ".join(missing)
            )
        return diagnostics

    def _record_binding_failure(
        self,
        *,
        episode_id: str,
        binding_id: str,
        graph_revision: str,
        result: dict[str, Any],
        diagnostics: list[str],
        occurred_at: str,
    ) -> None:
        current = self.store.get_episode(episode_id)
        assert current is not None
        error = RuntimeErrorInfo(
            code="runtime.context_binding_failed",
            message=result.get("status") or "failed_integrity",
            category="context_binding",
            retryable=False,
            details={
                "diagnostics": diagnostics,
                "binding_id": binding_id,
                "attempted_graph_revision": graph_revision,
                "prior_context_revision": current.context_revision,
            },
        )
        if current.state not in TERMINAL_STATES:
            self.store.transition_episode(
                episode_id,
                ExecutionState.FAILED,
                expected_state=current.state,
                error=error,
            )
            current = self.store.get_episode(episode_id)
            assert current is not None

        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type="runtime.context.binding_failed",
            occurred_at=occurred_at,
            correlation_id=current.correlation_id,
            payload={
                "binding_id": binding_id,
                "graph_revision": graph_revision,
                "status": result.get("status"),
                "diagnostics": diagnostics,
            },
        ))

    def bind(
        self,
        *,
        episode_id: str,
        graph_records: list[dict[str, Any]],
        graph_revision: str,
        binding_options: dict[str, Any] | None = None,
        capability_descriptions: list[dict[str, Any]] | None = None,
    ) -> RuntimeInput:
        episode = self.store.get_episode(episode_id)
        if episode is None:
            raise KeyError(f"unknown episode: {episode_id}")
        if episode.task_ref is None:
            raise BindingFailure("failed_anchor", ["episode has no Task reference"])
        if episode.state in TERMINAL_STATES:
            raise BindingFailure(
                "failed_integrity",
                [f"cannot bind context for terminal episode state {episode.state.value}"],
            )

        task = self.store.get_task(episode.task_ref)
        package = self.store.get_execution_package_for_task(episode.task_ref)
        if task is None or package is None:
            raise BindingFailure("failed_integrity", ["durable Task or ExecutionPackage missing"])

        if episode.state == ExecutionState.CREATED:
            episode = self.store.transition_episode(
                episode_id,
                ExecutionState.PREPARING,
                expected_state=ExecutionState.CREATED,
            )

        records = copy.deepcopy(graph_records)
        ids = {r.get("id") for r in records}
        if task.task_ref not in ids:
            records.append(self._task_projection(task))

        options = self._binding_options(package, binding_options)
        case = {
            "case_id": f"runtime:{episode_id}",
            "task_ref": task.task_ref,
            "binding": options,
        }
        result = canonical_binder.bind_case(records, case)

        integrity = self._governing_path_integrity(records, result)
        if integrity:
            result["status"] = "failed_mandatory_unreachable"
            result.setdefault("diagnostics", []).extend(integrity)
            result["bundle_preview"] = None

        digest_input = {
            "task_ref": task.task_ref,
            "graph_revision": graph_revision,
            "policy": result.get("binding_policy"),
            "selection": result.get("selection"),
            "status": result.get("status"),
        }
        digest = hashlib.sha256(
            json.dumps(digest_input, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        # Snapshot identity is attempt-specific; content_digest retains deterministic equivalence.
        binding_id = new_runtime_id("bind")
        bound_at = utc_now()

        bundle = None
        if result.get("status") in {"success", "success_with_unresolved_context"}:
            bundle = dict(result["bundle_preview"])
            bundle.update({
                "authority_class": "derived",
                "bound_at": bound_at,
                "graph_revision": graph_revision,
                "content_digest": digest,
            })

        self.store.save_binding_snapshot(
            binding_id=binding_id,
            episode_id=episode_id,
            task_ref=task.task_ref,
            graph_revision=graph_revision,
            binding_policy=result.get("binding_policy") or "unknown",
            status=result.get("status") or "failed_integrity",
            bundle=bundle,
            binding_record=result,
            content_digest=digest,
            created_at=bound_at,
        )

        if bundle is None:
            diagnostics = list(result.get("diagnostics") or [])
            self._record_binding_failure(
                episode_id=episode_id,
                binding_id=binding_id,
                graph_revision=graph_revision,
                result=result,
                diagnostics=diagnostics,
                occurred_at=bound_at,
            )
            raise BindingFailure(
                result.get("status") or "failed_integrity",
                diagnostics,
            )

        self.store.set_episode_context_revision(episode_id, graph_revision)
        if episode.state == ExecutionState.PREPARING:
            episode = self.store.transition_episode(
                episode_id,
                ExecutionState.READY,
                expected_state=ExecutionState.PREPARING,
            )
        else:
            episode = self.store.get_episode(episode_id)
            assert episode is not None

        by_id = {r["id"]: r for r in records if r.get("record_type") == "node"}
        selected_refs = [item["source_ref"] for item in bundle["items"]]
        context_records = [copy.deepcopy(by_id[ref]) for ref in selected_refs if ref in by_id]

        self.store.append_event(RuntimeEvent(
            episode_id=episode_id,
            event_type="runtime.context.bound",
            occurred_at=bound_at,
            correlation_id=episode.correlation_id,
            payload={
                "binding_id": binding_id,
                "graph_revision": graph_revision,
                "bundle_digest": digest,
                "item_refs": selected_refs,
                "binding_status": result["status"],
            },
        ))

        return RuntimeInput(
            episode_id=episode_id,
            task_ref=task.task_ref,
            objective=task.objective,
            binding_id=binding_id,
            context_revision=graph_revision,
            context_bundle=bundle,
            context_records=context_records,
            execution_status=episode.state.value,
            capability_descriptions=list(capability_descriptions or []),
        )
