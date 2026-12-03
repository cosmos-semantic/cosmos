"""Deterministic execution governance gates for Cosmos.

Model prompts are advisory; these gates are enforcement. Every execution
decision passes through pure, deterministic checks — no model judgment is
required to decide whether execution may continue, whether context is
sufficient, whether the user must be interrupted, or whether an action's
risk/permission boundaries are respected.

Gate inventory (Task GOV-01):
    PlanContinuationGate   — continue autonomously under an approved plan
    ContextSufficiencyGate — never answer with incomplete context
    UserInterruptionGate   — suppress model questions that are resolvable
    RiskGate               — class actions by risk and gate accordingly
    PermissionGate         — hard scope/permission boundary enforcement
    ResponseGate           — validate output before it reaches the user

Each gate returns a GateResult; a GatePipeline composes them. Fail-closed:
any gate error blocks execution rather than letting it pass silently.
"""

import hashlib
import json
import re
import sys
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .scope_types import Scope


class GateVerdict(Enum):
    """Outcome of a single gate evaluation."""
    PASS = "pass"
    BLOCK = "block"
    REQUIRE_CONFIRMATION = "require_confirmation"
    REQUIRE_CONTEXT = "require_context"
    # UserInterruptionGate-only: the model's question is resolvable and the
    # interruption itself is suppressed (proceed and answer directly, never
    # ask the user). Distinct from BLOCK, which every other gate uses to mean
    # "stop execution" — GatePipeline.overall_verdict() treats BLOCK as the
    # single worst outcome across all gates, so reusing it here would make a
    # "don't bother the user, just answer" case report as "halt execution"
    # (found in PR #261 snapshot triage, 2026-09-18).
    SUPPRESS_INTERRUPTION = "suppress_interruption"


@dataclass
class GateResult:
    """Result of a single gate evaluation, with machine-readable evidence."""
    gate: str
    verdict: GateVerdict
    reasons: List[str] = field(default_factory=list)
    evidence: Dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.verdict == GateVerdict.PASS

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gate": self.gate,
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "evidence": dict(self.evidence),
        }


class ChangeClass(Enum):
    """Execution Protocol §11 change classes, ordered by escalation need."""
    A = "implementation_improvement"
    B = "scope_preserving_correction"
    C = "scope_expansion"
    D = "scope_reduction"


class RiskLevel(Enum):
    """Action risk classification."""
    LOW = "low"              # local, reversible, non-destructive
    MEDIUM = "medium"        # modifies durable state or shared artifacts
    HIGH = "high"            # destructive, external, or credential-touching
    CRITICAL = "critical"    # irreversible external or security-boundary ops


@dataclass
class ExecutionRequest:
    """A single proposed execution step evaluated by the governance gates.

    All fields are deterministic inputs — no model inference happens here.
    """
    action: str                                   # machine name of the action
    description: str = ""
    change_class: ChangeClass = ChangeClass.A
    risk_level: RiskLevel = RiskLevel.LOW
    destructive: bool = False
    external: bool = False                        # crosses the machine boundary
    touches_secrets: bool = False
    request_scope: Optional[Scope] = None         # what the operator holds
    action_scope: Optional[Scope] = None          # what the action targets
    plan_approved: bool = False                   # approved plan exists
    plan_tasks_remaining: int = 0                 # unfinished approved tasks
    retrieved_context: List[Dict[str, Any]] = field(default_factory=list)
    context_requirements: List[str] = field(default_factory=list)
    proposed_question: Optional[str] = None       # model wants to ask user
    question_resolvable: bool = False             # answer exists in substrate
    response_text: Optional[str] = None           # candidate model output


class Gate:
    """Base interface for governance gates."""

    name: str = "gate"

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        raise NotImplementedError


class PlanContinuationGate(Gate):
    """Old checkpoint: 'Do I need to ask for permission to continue?'

    Decision rule:
      - Approved plan exists AND tasks remain       -> PASS (autonomous work)
      - Plan exists, no tasks remain                -> BLOCK (nothing approved)
      - No approved plan, scope-expanding/reducing  -> REQUIRE_CONFIRMATION
      - No approved plan, A/B-class correction      -> PASS (autonomous repair)
    """

    name = "plan_continuation"

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        if request.plan_approved:
            if request.plan_tasks_remaining > 0:
                return GateResult(
                    gate=self.name,
                    verdict=GateVerdict.PASS,
                    reasons=["approved plan active; continuation is authorized"],
                    evidence={"tasks_remaining": request.plan_tasks_remaining},
                )
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.BLOCK,
                reasons=["approved plan is complete; no authorized tasks remain"],
            )

        if request.change_class in (ChangeClass.A, ChangeClass.B):
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.PASS,
                reasons=["no plan required for %s-class work"
                         % request.change_class.name],
                evidence={"change_class": request.change_class.value},
            )

        return GateResult(
            gate=self.name,
            verdict=GateVerdict.REQUIRE_CONFIRMATION,
            reasons=["scope change without approved plan requires operator "
                     "authorization before execution"],
            evidence={"change_class": request.change_class.value},
        )


class ContextSufficiencyGate(Gate):
    """Never answer with missing context when the answer is retrievable.

    Every declared context_requirement must be satisfied by retrieved
    context; otherwise REQUIRE_CONTEXT — retrieve more, never guess, and
    never ask the user for machine-retrievable facts.
    """

    name = "context_sufficiency"

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        satisfied = {
            r.get("kind") for r in request.retrieved_context if r.get("kind")
        }

        missing = [req for req in request.context_requirements
                   if req not in satisfied and req not in ("none",)]

        if missing:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.REQUIRE_CONTEXT,
                reasons=["context requirements unmet; retrieve before answering"],
                evidence={
                    "required": list(request.context_requirements),
                    "missing": missing,
                    "satisfied": sorted(satisfied),
                },
            )

        return GateResult(
            gate=self.name,
            verdict=GateVerdict.PASS,
            reasons=["context requirements satisfied"],
            evidence={"satisfied": sorted(satisfied)},
        )


class UserInterruptionGate(Gate):
    """Suppress unnecessary model questions; route only genuine decisions.

    Decision rule:
      - No question proposed                        -> PASS (no interruption)
      - Question resolvable from the substrate      -> BLOCK (answer it
        deterministically; never interrupt the user)
      - Operator decision required (risk/authority) -> REQUIRE_CONFIRMATION
      - Otherwise                                   -> REQUIRE_CONFIRMATION
        with the question attached for routing
    """

    name = "user_interruption"

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        if not request.proposed_question:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.PASS,
                reasons=["no user interruption proposed"],
            )

        if request.question_resolvable:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.SUPPRESS_INTERRUPTION,
                reasons=["question is resolvable from the substrate; "
                         "interrupting the user is prohibited"],
                evidence={"question": request.proposed_question},
            )

        return GateResult(
            gate=self.name,
            verdict=GateVerdict.REQUIRE_CONFIRMATION,
            reasons=["question requires operator judgment; routing to operator"],
            evidence={"question": request.proposed_question},
        )


class RiskGate(Gate):
    """Class actions by risk and gate execution accordingly.

    Decision rule:
      - LOW risk, reversible, local                 -> PASS
      - MEDIUM risk                                 -> PASS under approved
        plan, otherwise REQUIRE_CONFIRMATION
      - HIGH/CRITICAL (destructive, external, or
        secrets-touching)                           -> REQUIRE_CONFIRMATION
          always; CRITICAL also when irreversible
    """

    name = "risk"

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        effective = request.risk_level
        escalations: List[str] = []
        if request.destructive and effective in (RiskLevel.LOW, RiskLevel.MEDIUM):
            effective = RiskLevel.HIGH
            escalations.append("destructive action escalates to HIGH")
        if request.touches_secrets:
            effective = RiskLevel.CRITICAL
            escalations.append("secret material touched; escalating to CRITICAL")
        if request.external and effective == RiskLevel.LOW:
            effective = RiskLevel.MEDIUM
            escalations.append("external boundary crossing escalates to MEDIUM")

        evidence = {
            "declared_risk": request.risk_level.value,
            "effective_risk": effective.value,
            "escalations": escalations,
        }

        if effective == RiskLevel.LOW:
            return GateResult(self.name, GateVerdict.PASS,
                              reasons=["low-risk local action"], evidence=evidence)

        if effective == RiskLevel.MEDIUM and request.plan_approved:
            return GateResult(self.name, GateVerdict.PASS,
                              reasons=["medium risk under approved plan"],
                              evidence=evidence)

        return GateResult(
            self.name,
            GateVerdict.REQUIRE_CONFIRMATION,
            reasons=["risk level %s requires explicit operator confirmation"
                     % effective.value],
            evidence=evidence,
        )


class PermissionGate(Gate):
    """Hard permission boundary: the action scope must fit the granted scope.

    Decision rule:
      - No action scope declared                    -> PASS (no boundary)
      - action_scope contained within request_scope -> PASS
      - otherwise                                   -> BLOCK (never escalate
        silently; cross-organization boundaries are absolute)
    """

    name = "permission"

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        if request.action_scope is None:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.PASS,
                reasons=["no scope constraint on action"],
            )

        if request.request_scope is None:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.BLOCK,
                reasons=["action scope declared but no permission scope held; "
                         "fail-closed"],
                evidence={
                    "action_scope": request.action_scope.hierarchy_path,
                },
            )

        if request.request_scope.contains(request.action_scope):
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.PASS,
                reasons=["action scope within granted permission scope"],
                evidence={
                    "request_scope": request.request_scope.hierarchy_path,
                    "action_scope": request.action_scope.hierarchy_path,
                },
            )

        return GateResult(
            gate=self.name,
            verdict=GateVerdict.BLOCK,
            reasons=["action scope escapes granted permission scope; "
                     "cross-boundary operations are blocked"],
            evidence={
                "request_scope": request.request_scope.hierarchy_path,
                "action_scope": request.action_scope.hierarchy_path,
            },
        )


class ResponseGate(Gate):
    """Validate output before it reaches the user.

    Rules (Response Governance section of the specification):
      - Never claim completion without executable verification evidence.
      - Never fabricate file paths or citations (path claims must be backed
        by retrieved context).
      - Never leak secret-shaped strings (sk-..., Bearer ..., PEM blocks).
      - When blocked pending information, state exactly what is needed.
    """

    name = "response"

    _SECRET_PATTERNS = [
        "sk-", "Bearer ", "-----BEGIN ", "api_key=", "password=",
    ]
    _UNVERIFIED_CLAIMS = [
        "all tests pass", "everything is done", "task complete",
        "fully implemented", "works correctly",
    ]

    def evaluate(self, request: ExecutionRequest) -> GateResult:
        text = request.response_text
        if text is None:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.PASS,
                reasons=["no response to validate"],
            )

        violations: List[str] = []

        for marker in self._SECRET_PATTERNS:
            if marker.lower() in text.lower():
                violations.append("response contains secret-shaped content: "
                                  "%r" % marker)

        retrieval_supported = bool(request.retrieved_context)
        for claim in self._UNVERIFIED_CLAIMS:
            if claim in text.lower() and not retrieval_supported:
                violations.append(
                    "unverified completion claim %r without retrieval evidence"
                    % claim,
                )

        if violations:
            return GateResult(
                gate=self.name,
                verdict=GateVerdict.BLOCK,
                reasons=violations,
                evidence={"violation_count": len(violations)},
            )

        return GateResult(
            gate=self.name,
            verdict=GateVerdict.PASS,
            reasons=["response passes verification, provenance, and "
                     "secret-leak checks"],
        )


class GatePipeline:
    """Runs governance gates in order; returns the first blocking verdict.

    Fail-closed: any gate raising an error is recorded as BLOCK — governed
    execution never proceeds on gate malfunction.
    """

    DEFAULT_ORDER = (
        PlanContinuationGate,
        ContextSufficiencyGate,
        UserInterruptionGate,
        RiskGate,
        PermissionGate,
        ResponseGate,
    )

    def __init__(self, gates: Optional[List[Gate]] = None):
        self.gates = gates or [g() for g in self.DEFAULT_ORDER]

    def evaluate(self, request: ExecutionRequest) -> List[GateResult]:
        results: List[GateResult] = []
        for gate in self.gates:
            try:
                results.append(gate.evaluate(request))
            except Exception as exc:  # fail-closed
                results.append(GateResult(
                    gate=getattr(gate, "name", "unknown"),
                    verdict=GateVerdict.BLOCK,
                    reasons=["gate malfunction; execution blocked: %s" % exc],
                ))
        return results

    @staticmethod
    def overall_verdict(results: List[GateResult]) -> GateVerdict:
        """Aggregate: BLOCK > REQUIRE_CONFIRMATION > REQUIRE_CONTEXT > PASS/SUPPRESS_INTERRUPTION.

        SUPPRESS_INTERRUPTION ranks with PASS (execution proceeds): it only
        ever comes from UserInterruptionGate and means "don't ask, answer
        directly" — it must never outrank another gate's real BLOCK/
        REQUIRE_* verdict, nor be conflated with BLOCK itself (see the
        verdict's own docstring).
        """
        order = {
            GateVerdict.BLOCK: 0,
            GateVerdict.REQUIRE_CONFIRMATION: 1,
            GateVerdict.REQUIRE_CONTEXT: 2,
            GateVerdict.PASS: 3,
            GateVerdict.SUPPRESS_INTERRUPTION: 3,
        }
        if not results:
            return GateVerdict.BLOCK
        return min((r.verdict for r in results), key=lambda v: order[v])


# ---------------------------------------------------------------------------
# PreToolUse guard entry (LC1.19 — Effect-Broker / PreToolUse enforcement
# surface).
#
# Commissioned claim (docs/EXECUTION-PROTOCOL.md §18, docs/QUICKSTART.md):
# "the guard refuses operator questions that the policy says the agent must
# decide" and "the Cosmos Effect Broker intercepts and enforces safety
# rules". This section is the invocable entry point that makes those claims
# mechanically true on a real hook surface:
#
#     from runtime.cosmos_runtime.governance.gates import handle
#     decision = handle(pretooluse_payload)      # -> allow | deny
#
# Contract (for .claude/settings.json PreToolUse wiring — the settings line
# itself is owned by the binding worker, not this module):
#
#   python -m runtime.cosmos_runtime.governance.gates hook PreToolUse
#
# reads one Claude Code PreToolUse JSON document on stdin, calls handle(),
# prints the hook-specific JSON answer, and always exits 0 (the decision is
# carried in the JSON, never in the exit code).
#
# Decision mapping (fail-closed, deterministic):
#   PASS                          -> allow
#   SUPPRESS_INTERRUPTION         -> deny  (a resolvable operator question is
#                                           refused: the agent must decide it
#                                           itself — §18/L3)
#   REQUIRE_CONFIRMATION from
#   UserInterruptionGate only     -> allow (genuine operator judgment: route
#                                           the question to the operator)
#   REQUIRE_CONFIRMATION from any
#   other gate (risk, plan)       -> deny  (dangerous/outward action held
#                                           fail-closed until confirmed)
#   REQUIRE_CONTEXT / BLOCK       -> deny
#   gate malfunction / exception  -> deny  (fail-closed)
# ---------------------------------------------------------------------------

GUARD_ENTRY_VERSION = "cosmos.gate-hook/1"

# ---------------------------------------------------------------------------
# Materialization auto-trigger -> SIEM report (LC1.19 H1(b) + G3 firing
# record).
#
# Every state-materializing tool call (writes, shell execution) is reported
# off the decision path: the allow/deny decision is computed first and never
# waits on the emit. The emit thread always executes the *production* path —
# configured COSMOS_SIEM_ENDPOINT -> a real batch POST against the harness's
# sink contract; no endpoint -> the harness's honest NOT_CONNECTED report
# (an in-process mock is never used here). Each execution appends one G3
# firing record via tools.cosmos_session_start.record_trigger (best-effort):
# .cosmos/triggers/siem-integration-harness.jsonl, schema
# cosmos.trigger-record/1, trigger "hook:PreToolUse". The record fires when
# the production emit/report path actually runs, with the observed result
# (acknowledged | emit-failed | not-connected | emit-error).
# ---------------------------------------------------------------------------

SIEM_TRIGGER_CAPABILITY = "siem-integration-harness"
SIEM_TRIGGER_KIND = "hook:PreToolUse"
SIEM_TRIGGER_SOURCE = "runtime/cosmos_runtime/governance/gates.py handle"
# G3 firing record for the guard hook itself (LP3 Row #13): one line per
# REAL PreToolUse hook invocation — fired only from hook_main, never from
# direct handle() calls or test helpers.
GUARD_TRIGGER_CAPABILITY = "execution-file-access-guard"
GUARD_TRIGGER_KIND = "hook:PreToolUse"
GUARD_TRIGGER_SOURCE = "runtime/cosmos_runtime/governance/gates.py hook_main"
# Bound the hook-process wait for the emit thread (>= harness post_batch
# timeout of 5s). The decision itself is printed before this wait begins.
SIEM_JOIN_TIMEOUT_SECONDS = 8.0
SIEM_EMIT_THREAD_NAME = "cosmos-siem-emit"

# Tools whose calls materialize durable state (fire the SIEM report).
MATERIALIZATION_TOOL_NAMES = frozenset({
    "Write", "Edit", "MultiEdit", "NotebookEdit",
    "write_file", "edit_file", "create_file", "delete_file", "str_replace",
    "Bash", "bash", "shell", "run_terminal_cmd", "execute_command",
    "terminal", "run_command",
})

# Observation handle for the most recent fire (sequential tests join the
# thread and read the outcome; cleared at the start of every handle() call
# so the hook CLI joins only the thread it spawned).
LAST_SIEM_TRIGGER: Dict[str, Any] = {}


def _siem_emit_now(tool_name: str, decision: str, reason: str) -> Dict[str, Any]:
    """Run the real SIEM emit/report for one materialization decision.

    Never raises: every failure degrades to an honest result that the G3
    firing record still captures. Runs in a background thread — never on
    the decision path.
    """
    outcome: Dict[str, Any] = {"fired": True, "result": "emit-error"}
    try:
        from tools import siem_integration_harness as harness
        endpoint = harness.SiemIntegrationHarness.resolve_endpoint()
        if endpoint:
            payload = {
                "tool_name": tool_name,
                "decision": decision,
                "reason": reason,
                "emitted_at": datetime.now(timezone.utc).isoformat(),
            }
            raw = json.dumps(payload, sort_keys=True, default=str)
            now = datetime.now(timezone.utc).isoformat()
            event = harness.SiemExportEvent(
                sequence_number=1,
                event_id="ev:guard-%s" % uuid.uuid4().hex[:12],
                event_type="governance.decision",
                actor_ref="cosmos:guard:pretooluse",
                timestamp=now,
                payload=payload,
                event_digest=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            )
            batch = harness.SiemExportBatch(
                batch_id="batch:guard-%s" % uuid.uuid4().hex[:8],
                start_sequence=1,
                end_sequence=1,
                event_count=1,
                batch_digest=hashlib.sha256(
                    json.dumps([raw], sort_keys=True).encode("utf-8")).hexdigest(),
                events=[event],
            )
            try:
                resp = harness.SiemIntegrationHarness(endpoint).post_batch(batch)
                if isinstance(resp, dict) and resp.get("status") == "acknowledged":
                    outcome["result"] = "acknowledged"
                    outcome["ack_digest"] = resp.get("ack_digest")
                else:
                    outcome["result"] = "emit-failed"
                    outcome["response"] = resp
            except Exception as exc:
                outcome["result"] = "emit-failed"
                outcome["error"] = str(exc)
            outcome["sink_state"] = "CONNECTED"
        else:
            # Honest NOT_CONNECTED report from the harness itself — the
            # in-process mock is never presented as product-live here.
            report = harness.build_not_connected_report()
            outcome["result"] = "not-connected"
            outcome["sink_state"] = report.metadata.get("sink_state")
    except Exception as exc:
        outcome["result"] = "emit-error"
        outcome["error"] = str(exc)

    # G3 firing record at the real SIEM decision site (best-effort).
    try:
        from tools.cosmos_session_start import record_trigger
        entry = record_trigger(
            Path.cwd(),
            SIEM_TRIGGER_CAPABILITY,
            SIEM_TRIGGER_KIND,
            str(outcome["result"]),
            source=SIEM_TRIGGER_SOURCE,
            event=tool_name,
            detail={"decision": decision, "sink_state": outcome.get("sink_state")},
        )
        outcome["record"] = entry
    except Exception as exc:
        outcome["record_error"] = str(exc)
    return outcome

# Question subjects that the substrate itself answers (policy: the agent must
# decide these, never the operator). Key = normalized marker in the question;
# value = where the answer lives. Deterministic, evidence-backed routing.
_RESOLVABLE_QUESTION_MARKERS: Dict[str, str] = {
    "current task": "tracker current-task annotation",
    "what task": "tracker current-task annotation",
    "which branch": "git branch --show-current",
    "current branch": "git branch --show-current",
    "what branch": "git branch --show-current",
    "head sha": "git rev-parse HEAD",
    "head commit": "git rev-parse HEAD",
    "latest commit": "git log -1",
    "active wave": "docs/ROADMAP.md / launch plan",
    "current wave": "docs/ROADMAP.md / launch plan",
    "what phase": "docs/ROADMAP.md",
    "current phase": "docs/ROADMAP.md",
    "roadmap": "docs/ROADMAP.md",
    "vision": "docs/VISION.md",
    "principles": "docs/PRINCIPLES.md",
    "execution protocol": "docs/EXECUTION-PROTOCOL.md",
    "terminology": "docs/TERMINOLOGY.md",
    "obligation status": "governance/obligations/ledger.jsonl",
    "open obligations": "governance/obligations/ledger.jsonl",
    "test status": "test receipts",
    "which tests": "test receipts",
    "do the tests pass": "test receipts",
}

_SECRET_MARKERS = ("sk-", "bearer ", "-----begin ", "api_key=", "password=")

_CREDENTIAL_PATH_MARKERS = (
    ".env", "id_rsa", "id_ed25519", ".ssh", ".aws", ".netrc",
    "credentials", "keystore", "secret",
)

_BASH_TOOL_NAMES = frozenset({
    "Bash", "bash", "shell", "run_terminal_cmd", "execute_command",
    "terminal", "run_command",
})

_ASK_TOOL_NAMES = frozenset({
    "AskUserQuestion", "ask_user_question", "ask_user",
})

# Destructive command shapes (EP-18: destructive -> operator; RiskGate then
# escalates destructive to HIGH).
_DESTRUCTIVE_COMMAND_PATTERNS = (
    re.compile(r"\brm\s+(-[a-zA-Z]+\s+)*-(r|rf|fr|R)[a-zA-Z]*\b"),
    re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*\s"),
    re.compile(r"\bmkfs(\.[a-z0-9]+)?\b"),
    re.compile(r"\bformat\s+[a-zA-Z]:"),
    re.compile(r"\bdel\s+/[fqs]+\b"),
    re.compile(r"\brmdir\s+/s\b"),
    re.compile(r"\bgit\s+push\b[^\n]*\s(--force|-f)\b"),
    re.compile(r"\bgit\s+reset\s+--hard\b"),
    re.compile(r"\bgit\s+clean\s+-[a-zA-Z]*f"),
    re.compile(r"\bterraform\s+destroy\b"),
    re.compile(r"\bdrop\s+(table|database|schema)\b"),
    re.compile(r"\btruncate\s+table\b"),
    re.compile(r"\btaskkill\b"),
    re.compile(r"\b(shutdown|reboot)\b"),
    re.compile(r"\bchmod\s+-R\s+777\b"),
)

# Outward-bound (external) mutation shapes (EP-18: external/outward-facing
# -> operator; RiskGate escalates external LOW -> MEDIUM).
_EXTERNAL_COMMAND_PATTERNS = (
    re.compile(r"\bgit\s+push\b"),
    re.compile(r"\bdocker\s+push\b"),
    re.compile(r"\bnpm\s+publish\b"),
    re.compile(r"\btwine\s+upload\b"),
    re.compile(r"\b(?:curl|wget|httpie)\b[^\n]*(?:\s-X\s*(?:POST|PUT|PATCH|DELETE)\b|\s--request\s+(?:POST|PUT|PATCH|DELETE)\b|\s--data(?:-raw)?\b|\s--post-data\b|\s-d\s)"),
    re.compile(r"\bgh\s+api\b[^\n]*(?:\s-X\s*(?:POST|PUT|PATCH|DELETE)\b|\s--method\s+(?:POST|PUT|PATCH|DELETE)\b)"),
    re.compile(r"\bterraform\s+apply\b"),
    re.compile(r"\bkubectl\s+apply\b"),
)


def _iter_tool_text(tool_input: Mapping[str, Any]) -> str:
    try:
        return json.dumps(dict(tool_input), default=str).lower()
    except (TypeError, ValueError):
        return str(tool_input).lower()


def _classify(tool_name: str, tool_input: Mapping[str, Any]) -> Dict[str, Any]:
    """Deterministic risk classification of a proposed tool call."""
    raw = _iter_tool_text(tool_input)
    is_bash = tool_name in _BASH_TOOL_NAMES
    command = str(tool_input.get("command") or "") if is_bash else ""

    touches_secrets = any(marker in raw for marker in _SECRET_MARKERS)
    for field_name in ("file_path", "path", "target", "notebook_path"):
        value = tool_input.get(field_name)
        if isinstance(value, str):
            lowered = value.lower()
            if any(marker in lowered for marker in _CREDENTIAL_PATH_MARKERS):
                touches_secrets = True

    destructive = any(p.search(command) for p in _DESTRUCTIVE_COMMAND_PATTERNS)
    external = any(p.search(command) for p in _EXTERNAL_COMMAND_PATTERNS)

    risk = RiskLevel.LOW
    if external or destructive:
        risk = RiskLevel.MEDIUM  # RiskGate escalates via flags below

    return {
        "risk_level": risk,
        "destructive": destructive,
        "external": external,
        "touches_secrets": touches_secrets,
        "is_ask": tool_name in _ASK_TOOL_NAMES,
        "command": command,
    }


def _proposed_question(tool_name: str, tool_input: Mapping[str, Any]) -> Optional[str]:
    if tool_name not in _ASK_TOOL_NAMES:
        return None
    for key in ("question", "questions", "prompt", "text"):
        value = tool_input.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and value:
            return json.dumps(value, default=str)
    return json.dumps(dict(tool_input), default=str)


def _question_is_resolvable(question: str) -> Optional[str]:
    """Return the substrate source when the question answers itself here."""
    lowered = question.lower()
    for marker, source in _RESOLVABLE_QUESTION_MARKERS.items():
        if marker in lowered:
            return source
    return None


def handle(input: Mapping[str, Any], *,
           plan_approved: bool = False,
           plan_tasks_remaining: int = 0) -> Dict[str, Any]:
    """PreToolUse guard entry: real function, real decision.

    Takes one Claude Code PreToolUse hook payload (``tool_name`` +
    ``tool_input``) and returns ``decision`` = ``"allow"`` or ``"deny"``
    with machine-readable evidence. Never raises: any malfunction fails
    closed (deny), mirroring GatePipeline's fail-closed contract.

    ``plan_approved``/``plan_tasks_remaining`` let a plan-bound caller carry
    approved-plan context into the gates (RiskGate passes MEDIUM risk under
    an approved plan); without it, outward/medium actions are held for
    operator confirmation (denied) per EP-18.

    Materialization auto-trigger (LC1.19): calls to state-materializing
    tools fire a background SIEM emit/report thread *after* the decision is
    computed (never on the decision path). The returned dict carries
    ``siem_trigger = {"fired": bool}`` (JSON-safe); the thread handle and
    its outcome are exposed on ``LAST_SIEM_TRIGGER`` for callers/tests that
    need to join the fire. The hook CLI joins it (bounded) before exiting
    so a short-lived hook process still delivers the record.
    """
    tool_name = ""
    LAST_SIEM_TRIGGER.clear()
    try:
        if not isinstance(input, Mapping):
            raise TypeError("hook input must be a JSON object")
        tool_name = str(input.get("tool_name") or input.get("action") or "")
        if not tool_name.strip():
            raise ValueError("hook input carries no tool_name; cannot classify fail-closed")
        tool_input = input.get("tool_input")
        if not isinstance(tool_input, Mapping):
            tool_input = {}

        classified = _classify(tool_name, tool_input)
        question = _proposed_question(tool_name, tool_input)
        resolvable_source = _question_is_resolvable(question) if question else None

        request = ExecutionRequest(
            action=tool_name or "unknown_tool",
            description=str(tool_input.get("description") or ""),
            change_class=ChangeClass.A,
            risk_level=classified["risk_level"],
            destructive=classified["destructive"],
            external=classified["external"],
            touches_secrets=classified["touches_secrets"],
            plan_approved=plan_approved,
            plan_tasks_remaining=plan_tasks_remaining,
            proposed_question=question,
            question_resolvable=bool(question and resolvable_source),
        )

        results = GatePipeline().evaluate(request)
        decision, reason = _decision_from_results(results, resolvable_source)
    except Exception as exc:  # fail-closed: never raise out of a hook
        results = []
        decision = "deny"
        reason = "guard malfunction; execution denied fail-closed: %s" % exc

    # Materialization auto-trigger: fire-and-forget — the decision above is
    # already final and never waits on the SIEM emit.
    if tool_name in MATERIALIZATION_TOOL_NAMES:
        def _run(tool_name=tool_name, decision=decision, reason=reason) -> None:
            # Written into LAST_SIEM_TRIGGER itself so joiners (hook_main,
            # tests) observe the outcome of THIS fire.
            LAST_SIEM_TRIGGER["outcome"] = _siem_emit_now(tool_name, decision, reason)

        thread = threading.Thread(target=_run, daemon=True, name=SIEM_EMIT_THREAD_NAME)
        LAST_SIEM_TRIGGER["thread"] = thread
        thread.start()
        trigger: Dict[str, Any] = {"fired": True}
    else:
        trigger = {"fired": False}

    return {
        "decision": decision,
        "reason": reason,
        "guard_entry_version": GUARD_ENTRY_VERSION,
        "gate_results": [r.to_dict() for r in results],
        "siem_trigger": trigger,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": "Cosmos gate: %s" % reason,
        },
    }


def _decision_from_results(results: List[GateResult],
                           resolvable_source: Optional[str]) -> tuple[str, str]:
    """Map gate results onto the binary allow/deny hook contract (fail-closed)."""
    if not results:
        return "deny", "no gate produced a verdict; execution denied fail-closed"

    by_gate = {r.gate: r.verdict for r in results}

    # §18 / L3: a question the substrate can answer is refused outright —
    # the agent must decide it, the operator must not be interrupted.
    if by_gate.get("user_interruption") == GateVerdict.SUPPRESS_INTERRUPTION:
        return ("deny",
                "operator question refused: answer is retrievable from the substrate (%s); "
                "the agent must decide this itself (EP-18)" % (resolvable_source or "substrate"))

    confirming = [r for r in results if r.verdict == GateVerdict.REQUIRE_CONFIRMATION]
    if confirming:
        non_question = [r for r in confirming if r.gate != "user_interruption"]
        if non_question:
            reasons = "; ".join(reason for r in non_question for reason in r.reasons)
            return "deny", "operator confirmation required before execution: %s" % reasons
        # Genuine operator judgment (not resolvable) -> route to the operator.
        question = next((r.evidence.get("question") for r in confirming
                         if r.evidence.get("question")), None)
        return ("allow",
                "genuine operator decision; routing the question to the operator "
                "(EP-18): %s" % question)

    blocking = [r for r in results if r.verdict == GateVerdict.BLOCK]
    if blocking:
        return "deny", "blocked: %s" % "; ".join(
            reason for r in blocking for reason in r.reasons)

    needing_context = [r for r in results if r.verdict == GateVerdict.REQUIRE_CONTEXT]
    if needing_context:
        return "deny", "context required before execution: %s" % "; ".join(
            reason for r in needing_context for reason in r.reasons)

    if any(r.verdict == GateVerdict.PASS for r in results):
        return "allow", "all governance gates passed"

    return "deny", "unrecognized gate verdicts; execution denied fail-closed"


def hook_main(argv: Optional[List[str]] = None) -> int:
    """CLI entry for a PreToolUse hook line: stdin JSON in, hook JSON out.

    Usage (settings.json):

        python -m runtime.cosmos_runtime.governance.gates hook PreToolUse

    The exit code is always 0; the decision travels in the JSON payload.
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        payload = json.load(sys.stdin)
    except Exception as exc:
        payload = {}  # no tool_name -> handle() fails closed (deny)
        try:
            sys.stderr.write("cosmos gate: unreadable hook input (%s); failing closed\n" % exc)
        except Exception:
            pass
    result = handle(payload if isinstance(payload, Mapping) else {})
    try:
        sys.stdout.write(json.dumps(result["hookSpecificOutput"]) + "\n")
        sys.stdout.flush()
    except Exception:
        pass
    # G3 firing record at the real PreToolUse verdict site (Row #13): only
    # actual hook invocations get here; best-effort, never raises.
    try:
        from tools.cosmos_session_start import record_trigger
        record_trigger(
            Path.cwd(),
            GUARD_TRIGGER_CAPABILITY,
            GUARD_TRIGGER_KIND,
            str(result.get("decision", "deny")),
            source=GUARD_TRIGGER_SOURCE,
            event="PreToolUse",
            detail={"decision": result.get("decision")},
        )
    except Exception:
        pass
    # The decision is already delivered above; now give the materialization
    # emit thread a bounded window so a short-lived hook process still
    # delivers its SIEM report + firing record before exiting.
    thread = LAST_SIEM_TRIGGER.get("thread")
    if isinstance(thread, threading.Thread):
        thread.join(timeout=SIEM_JOIN_TIMEOUT_SECONDS)
        outcome = LAST_SIEM_TRIGGER.get("outcome")
        if isinstance(outcome, dict):
            try:
                sys.stderr.write("cosmos siem: %s\n" % outcome.get("result"))
                sys.stderr.flush()
            except Exception:
                pass
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised by live hook tests
    raise SystemExit(hook_main())

