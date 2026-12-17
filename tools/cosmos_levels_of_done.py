#!/usr/bin/env python3
"""One levels-of-done ladder (LOOP-3 / EXECUTION-PROTOCOL §16).

Cosmos expresses "how done is this?" in three separate vocabularies:

* the **Capability Assurance register** (CAS) statuses — WORKING / DEGRADED /
  NOT_CONNECTED / DISABLED / ERROR / UNKNOWN;
* **obligation** states — OPEN / IN_PROGRESS / CLAIMED_UNCERTIFIED / CERTIFIED /
  WAITING_OPERATOR / CANCELLED;
* **docs/CAPABILITIES.md** labels — VERIFIED / PARTIAL / FUTURE.

The investigation (docs/investigations/2026-09-20-PERSISTENT-INTELLIGENCE-AND-
AUTONOMOUS-EXECUTION.md §E/§G) found these are three views of the same idea with
no shared scale, so "Implemented ≠ Operational ≠ Assured" could not be stated
once. This module is that single scale: the §16 ladder, plus pure functions that
map each vocabulary onto a rung and take the highest evidenced rung across signals.

It is a *pure* library — no I/O, no side effects — so it can back the register,
the reconciler, and any report without coupling them.

**LC1.11 completion contracts** (DEC-2026-0927-01 "Live Means Live") extend this
*same* scale with the machine-readable answer to "what must be true before this
unit of work may be certified?":

* :func:`classify_work_kind` → ``"artifact"`` (document/record/test work) or
  ``"operational"`` (capability work), fail-closed to ``"operational"``
  whenever evidence is absent or ambiguous;
* :func:`completion_requirements` → the per-capability completion contract
  (live-attestation, integration, auto-trigger and support-scope obligations
  plus the minimum level), checked by :func:`validate_completion_requirements`
  against :data:`COMPLETION_REQUIREMENTS_SCHEMA`;
* :func:`assured_below_operational` → ``True`` (deny) when an ASSURED/CERTIFIED
  claim on operational work is not backed by real OPERATIONAL evidence.

There is still exactly ONE completion model: :data:`LADDER`. ``"OPERATIONAL"``
and ``OPERATIONAL`` are two spellings of one rung (:func:`level_name` /
:func:`normalize_level`); no second ladder, rung set, or status vocabulary is
introduced here. Classification is data-driven from the tables declared in this
module and never trusts a ``docs/CAPABILITIES.md`` label; the module performs
no I/O at runtime.
"""
from __future__ import annotations

import re

# The ladder, lowest → highest. Each rung is strictly stronger evidence than the
# one below it (spec §16, with PLANNED added below IMPLEMENTED for "recorded, not
# built").
PLANNED = "planned"          # recorded/proposed; not built yet
IMPLEMENTED = "implemented"  # code exists
FUNCTIONAL = "functional"    # performs the basic intended behaviour
INTEGRATED = "integrated"    # connected to the relevant system
VERIFIED = "verified"        # evidence demonstrates expected behaviour
ROBUST = "robust"            # important failure modes / edge cases addressed
OPERATIONAL = "operational"  # active and usable in the running system
ASSURED = "assured"          # independent checks support the claim

LADDER: tuple[str, ...] = (
    PLANNED, IMPLEMENTED, FUNCTIONAL, INTEGRATED, VERIFIED, ROBUST, OPERATIONAL, ASSURED,
)
_RANK = {rung: i for i, rung in enumerate(LADDER)}

# The obligation vocabulary spells one rung differently: an obligation closed on
# verified evidence is CERTIFIED and evidences ASSURED (see
# from_obligation_state). One scale, two names — not a second model.
_ALIASES: dict[str, str] = {"certified": ASSURED}


def normalize_level(level: object) -> str | None:
    """The rung of :data:`LADDER` that ``level`` spells, else ``None``.

    Case- and spelling-insensitive (``"OPERATIONAL"``/``" operational "`` →
    ``OPERATIONAL``) and alias-aware (``"CERTIFIED"`` → ``ASSURED``). Values
    that are not rungs of this ladder return ``None`` — never guessed, so
    callers can fail closed.
    """
    if not isinstance(level, str):
        return None
    key = level.strip().lower()
    key = _ALIASES.get(key, key)
    return key if key in _RANK else None


def level_name(rung: object) -> str | None:
    """Canonical (uppercase) name of a rung — ``"OPERATIONAL"`` — else ``None``.

    This is only a *spelling* of the single ladder, as used by
    DEC-2026-0927-01 and the master plan (``min_level`` in the completion
    contract); ``level_name`` and :func:`normalize_level` round-trip for every
    rung of :data:`LADDER`.
    """
    normalized = normalize_level(rung)
    return normalized.upper() if normalized is not None else None


def rank(rung: str) -> int:
    """Ordinal of a rung (higher = stronger). Unknown rungs rank below PLANNED.

    Accepts either spelling (``rank("OPERATIONAL") == rank(OPERATIONAL)``) and
    the obligation vocabulary's ``CERTIFIED`` (aliased to ``ASSURED``);
    anything that is not a rung of this ladder ranks ``-1``.
    """
    normalized = normalize_level(rung)
    return _RANK[normalized] if normalized is not None else -1


def highest(*rungs: str | None) -> str | None:
    """The strongest rung among the given signals (None values ignored)."""
    present = [r for r in rungs if r is not None]
    return max(present, key=rank) if present else None


def from_cas_status(status: str) -> str:
    """Map a live CAS probe status to the rung it evidences.

    A live probe is an *independent* check, so WORKING evidences OPERATIONAL
    (active + exercised); pair it with a certification receipt (see
    ``for_capability``) to reach ASSURED.
    """
    return {
        "WORKING": OPERATIONAL,
        "DEGRADED": INTEGRATED,      # connected but not fully working
        "NOT_CONNECTED": IMPLEMENTED,  # built, not wired
        "DISABLED": IMPLEMENTED,     # built, intentionally off
        "ERROR": IMPLEMENTED,        # exists but not working
        "UNKNOWN": IMPLEMENTED,      # cannot confirm — do not over-claim
    }.get(status, IMPLEMENTED)


def from_obligation_state(state: str) -> str:
    """Map an obligation state to the rung it evidences."""
    return {
        "CERTIFIED": ASSURED,           # closed on verified evidence
        "CLAIMED_UNCERTIFIED": IMPLEMENTED,  # claimed done, unproven — not VERIFIED
        "IN_PROGRESS": IMPLEMENTED,
        "WAITING_OPERATOR": IMPLEMENTED,
        "OPEN": PLANNED,
        "CANCELLED": PLANNED,
    }.get(state, PLANNED)


def from_capabilities_label(label: str) -> str:
    """Map a docs/CAPABILITIES.md verification label to the rung it claims.

    NB: a CAPABILITIES label is a *claim*, not live evidence (that is the whole
    point of CAS). VERIFIED here means "the doc claims verified", which caps at
    the VERIFIED rung; only a live probe lifts a capability to OPERATIONAL and a
    receipt to ASSURED.
    """
    return {
        "VERIFIED": VERIFIED,
        "PARTIAL": INTEGRATED,
        "FUTURE": PLANNED,
    }.get((label or "").upper(), PLANNED)


def for_capability(
    *,
    cas_status: str | None = None,
    obligation_state: str | None = None,
    capabilities_label: str | None = None,
    has_certification_receipt: bool = False,
) -> str | None:
    """The highest evidenced rung for a capability across all available signals.

    Live evidence outranks claims: a WORKING probe (OPERATIONAL) plus a
    certification receipt reaches ASSURED, regardless of a weaker doc label.
    """
    signals = [
        from_cas_status(cas_status) if cas_status else None,
        from_obligation_state(obligation_state) if obligation_state else None,
        from_capabilities_label(capabilities_label) if capabilities_label else None,
    ]
    top = highest(*signals)
    # ASSURED requires BOTH a live-working probe and a durable receipt (an
    # independent check backing the claim). A receipt alone, or a WORKING probe
    # alone, does not reach ASSURED.
    if has_certification_receipt and top == OPERATIONAL:
        return ASSURED
    return top


# ==========================================================================
# LC1.11 — completion contracts (DEC-2026-0927-01 "Live Means Live")
#
# Machine-readable distinction between artifact/document work and operational
# capability work, plus the contract that forbids ASSURED/CERTIFIED for
# operational work below real OPERATIONAL evidence. Consumed by the obligation
# and certification machinery (LC1.13); every rule below is fail-closed:
# absent/ambiguous evidence resolves to the *stricter* kind, never the looser
# one. Pure: all inputs are declared here, no file is read, no label is
# trusted, nothing is mutated.
# ==========================================================================

WORK_KIND_ARTIFACT = "artifact"      # document/record/test work: cannot alter runtime behaviour
WORK_KIND_OPERATIONAL = "operational"  # capability work: must be live before it may be certified
WORK_KINDS: tuple[str, ...] = (WORK_KIND_ARTIFACT, WORK_KIND_OPERATIONAL)

# ``min_level`` spells the ladder's rungs under their canonical uppercase
# names. For operational work the floor is exactly OPERATIONAL (DEC-2026-0927-01
# §5 delivery ladder: IMPLEMENTED → INTEGRATED → ACTIVE → LIVE_PROBED …);
# document work is finished by verification, never by being operational.
MIN_LEVEL_OPERATIONAL: str = level_name(OPERATIONAL) or ""  # "OPERATIONAL"
MIN_LEVEL_ARTIFACT: str = level_name(VERIFIED) or ""        # "VERIFIED"

# Roots whose contents are records/documents: edits there can only change what
# is *said*, never what the product *does*. Segment-anchored, so an absolute
# path containing ``/docs/`` classifies the same as the relative one.
_ARTIFACT_ROOTS: tuple[str, ...] = (
    "docs",
    "spec",
    "releases",
    "governance/decisions",
    "governance/obligations",  # the obligation ledger is a record, not code
)

# Capability ids commissioned to *act automatically* (master plan R4: LC1.18
# CAS/obligation automation, LC1.19 guard/sandbox/SIEM, LC1.20 binding, LC1.23
# daemon/watcher, LC1.24 CI-invoked check runner, LC1.14 invalidate/reopen …).
# Matched as normalised substrings so probe ids ("check-runner") and prose
# names ("Isolated check runner") resolve identically. A capability that does
# not match is NOT assumed automatic — an impossible requirement is not a
# stronger gate — but an *unknown* id already fails closed on live attestation
# plus the OPERATIONAL floor via completion_requirements().
_AUTO_TRIGGER_PATTERNS: tuple[str, ...] = (
    "check-runner",
    "obligation-ledger", "obligation-automation", "obligation-sync", "obligation-advancement",
    "session-hooks", "session-lifecycle", "session-binding", "sessionstart",
    "binding-continuity", "per-turn",
    "subagent",  # subagent world-binding must arrive without parent cooperation
    "git-hooks", "git-enforcement",
    "guard", "sandbox", "siem",
    "daemon", "watcher", "heartbeat", "process-health",
    "capability-health", "capability-register", "capability-refresh",
    "loop-controller", "objective-loop", "objective-convergence",
    "invalidation", "invalidate", "reopen",
    "continuation",  # autonomous continuation fires on its own at cold start
    "auto-certify", "auto-trigger", "automatic",
)

# The commissioned adapter surface (catalogs/adapters.json; master plan
# LC1.25–LC1.31 — 57 members, "the count may not be reduced without an explicit
# operator decision"). Declared here rather than read at runtime so the library
# stays pure; runtime/tests/test_levels_of_done_k1.py asserts this declaration
# against the catalog so drift fails loudly instead of silently.
ADAPTER_SCOPE: tuple[str, ...] = (
    "claude-code", "agents-md", "cursor", "cursor-rules", "windsurf", "windsurf-rules",
    "github-copilot", "aider", "zed", "roo-cline", "gemini-cli", "gemini-styleguide",
    "continue", "kiro", "kilo-code", "amazon-q", "antigravity", "antigravity-md",
    "cline", "trae", "codex-cli", "opencode", "void", "goose", "amp",
    "avante", "codecompanion", "copilot-lua", "gp-nvim", "llm-nvim", "gen-nvim",
    "minuet", "neoai",
    "gptel", "aidermacs", "copilot-el", "chatgpt-shell", "ellama", "org-ai",
    "jetbrains-ai", "cody-jetbrains", "codeium-jetbrains", "tabnine",
    "continue-jetbrains", "eclipse-ai",
    "devin",
    "cursor-server", "github-codespaces", "gitpod", "replit-agent", "swe-bench", "openhands",
    "autogpt", "crewai", "langgraph", "metagpt", "chatdev",
)


def _normalize_capability_id(capability_id: object) -> str:
    """Trimmed string form of a capability id (``None``/blank → ``""``)."""
    if capability_id is None:
        return ""
    return str(capability_id).strip()


def _normalize_id(value: str) -> str:
    """Lowercase, non-alphanumeric → ``-``: "Check Runner" → "check-runner"."""
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _normalize_path(path: object) -> str | None:
    """Forward-slashed, ``./``-stripped, trailing-slash-trimmed path, or None."""
    if path is None:
        return None
    text = str(path).strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    text = text.rstrip("/")
    return text or None


def _coerce_paths(changed_paths: object) -> list[str]:
    """A single path, any iterable of paths, or junk → a clean path list."""
    if changed_paths is None:
        return []
    if isinstance(changed_paths, (str, bytes)) or hasattr(changed_paths, "__fspath__"):
        items: list[object] = [changed_paths]
    else:
        try:
            items = list(changed_paths)  # type: ignore[arg-type]
        except TypeError:
            items = [changed_paths]
    return [p for p in (_normalize_path(item) for item in items) if p]


def _is_artifact_path(path: str) -> bool:
    """True iff this path can only change records/documents/test evidence.

    A markdown file anywhere, anything under the record roots (docs, spec,
    releases, governance decisions/obligations), and test sources (a ``tests/``
    directory, ``test_*.py`` or ``*_test.py``) cannot alter product runtime
    behaviour, so a change confined to them makes no operational claim.
    Everything else — code, CI, hooks, policy, schemas, catalogs, fixtures — is
    operational until proven otherwise.
    """
    p = path.lower()
    if p.endswith(".md"):
        return True
    wrapped = f"/{p}/"
    if any(f"/{root}/" in wrapped for root in _ARTIFACT_ROOTS):
        return True
    segments = [seg for seg in p.split("/") if seg]
    if not segments:
        return False
    if "tests" in segments:
        return True
    base = segments[-1]
    return base.startswith("test_") or base.endswith("_test.py")


def classify_work_kind(changed_paths=None, capability_id=None) -> str:
    """``"artifact"`` (document/record/test work) or ``"operational"`` (capability work).

    Fail-closed rules — DEC-2026-0927-01 "Live Means Live":

    1. **A non-empty capability id always means operational work.** A capability
       id is a capability claim, and capability claims require live evidence.
       Unknown ids are no exception: *unknown capability id → treated as
       operational with live attestation required*.
    2. **With no capability id, paths decide** — and only if *every* path is
       artifact-classified is the work artifact. Any operational path, no
       paths, an empty list, or unusable input resolves to operational
       (absence of evidence never loosens the requirement).

    Deterministic and pure: identical inputs give identical output, inputs are
    never mutated, and no filesystem or ``docs/CAPABILITIES.md`` label is read.
    """
    if _normalize_capability_id(capability_id):
        return WORK_KIND_OPERATIONAL
    paths = _coerce_paths(changed_paths)
    if not paths:
        return WORK_KIND_OPERATIONAL
    if all(_is_artifact_path(p) for p in paths):
        return WORK_KIND_ARTIFACT
    return WORK_KIND_OPERATIONAL


# Per-capability contract entries (LC1.12 commissioning): the few fields the
# generic contract cannot derive for itself, keyed by NORMALIZED capability id.
# Declared BELOW (after ``commissioned_auto_trigger``) because one entry
# restates that convention's own verdict rather than hand-setting it.
#
# Merging is fail-closed in one direction only (see ``_merge_contract_entry``):
# an entry may add a requirement or restate a floor at equal strength; it can
# never weaken a computed value.
def _merge_contract_entry(contract: dict, entry: dict) -> dict:
    """Merge a curated per-capability entry into the computed contract.

    Fail-closed in one direction only: an entry may add a requirement (a
    declared probe, an auto-trigger commission) or restate ``min_level`` at
    equal-or-stronger strength; anything weaker is ignored so the computed
    (stronger) contract stands. Unknown keys are carried through — the schema
    validator still has the final word on shape.
    """
    merged = dict(contract)
    for key, value in entry.items():
        if key == "probe":
            merged[key] = value
        elif key in ("requires_live_attestation", "requires_auto_trigger"):
            merged[key] = bool(contract.get(key)) or bool(value)
        elif key == "min_level":
            rung = normalize_level(value)
            if rung is not None and rank(rung) >= rank(str(contract.get("min_level") or "")):
                merged["min_level"] = level_name(rung)
                merged["min_rung"] = rung
        else:
            merged[key] = value
    return merged


def commissioned_auto_trigger(capability_id: object) -> bool:
    """Whether this capability is commissioned to *act automatically*.

    True only for ids matching the declared automatic-commission patterns
    (R4 LC1.14/18/19/20/23/24 …); unknown ids are not assumed automatic —
    they already fail closed on live attestation + the OPERATIONAL floor.
    """
    nid = _normalize_id(_normalize_capability_id(capability_id))
    if not nid:
        return False
    return any(pattern in nid for pattern in _AUTO_TRIGGER_PATTERNS)


def _support_scope(capability_id: str, kind: str) -> list[str]:
    """Declared aggregate member scope for this capability (empty = whole-unit).

    The only aggregate capability surface declared here is the adapter catalog
    (57 members): an adapter capability is not complete while any single
    member is unsupported (LC1.15 "aggregate adapter capability with one
    unsupported member" must be denied). Everything else is a single unit of
    work whose scope is the capability itself.
    """
    if kind == WORK_KIND_ARTIFACT:
        return []
    if "adapter" in _normalize_id(capability_id):
        return list(ADAPTER_SCOPE)
    return []


# Per-capability contract entries (LC1.12 commissioning): the few fields the
# generic contract cannot derive for itself, keyed by NORMALIZED capability id.
#
# * ``probe`` — the capability's declared live-probe identity. K2's
#   ``_probe_reason`` treats this as registration source (1): an attestation
#   for the capability must present THIS probe, and a substitute identity
#   (another capability's probe, an aggregator id) denies with a precise
#   reason. Registration itself still requires the committed probe-attributed
#   evidence file — declaring a probe here never fabricates its evidence.
# * ``min_level`` / ``requires_live_attestation`` — stated explicitly so the
#   entry reads as the contract it is; both spell the operational floor the
#   generic contract already computes for capability-scoped work.
# * ``requires_auto_trigger`` — recorded per the contract's OWN convention
#   (:func:`commissioned_auto_trigger`, master-plan R4's automatic-commission
#   pattern table), never hand-set: the entry restates that convention's
#   verdict (the live-attestation kernel is not itself in R4's list — what
#   fires automatically is the certification pipeline that consumes it,
#   ``auto_certify`` → ``_enforce_live_proof``, which the kernel's own probe
#   exercises), and the merge can only ADD an auto-trigger commission, never
#   remove one.
_CONTRACT_ENTRIES: dict[str, dict[str, object]] = {
    "live-attestation-kernel": {
        "probe": "live-attestation-kernel",
        "min_level": MIN_LEVEL_OPERATIONAL,
        "requires_live_attestation": True,
        "requires_auto_trigger": commissioned_auto_trigger("live-attestation-kernel"),
    },
    # LC1.22: retrieval's live probe is the identity its evidence and
    # attestations must attribute (no aggregator substitution).
    "retrieval-index": {
        "probe": "retrieval-index",
    },
}


def completion_requirements(capability_id, *, changed_paths=None) -> dict:
    """The machine-readable completion contract for one unit of work (LC1.11).

    Returns at least ``requires_live_attestation`` (bool),
    ``requires_auto_trigger`` (bool), ``support_scope`` (list[str]) and
    ``min_level`` (str) — plus ``capability_id``, ``work_kind``,
    ``kind_basis``, ``requires_integration``, ``auto_trigger_basis`` and
    ``min_rung`` (the same ladder rung, lowercase spelling). The result always
    satisfies :func:`validate_completion_requirements`.

    Semantics, fail-closed:

    * Any non-empty ``capability_id`` is operational work
      (``kind_basis="capability-scoped-fail-closed"``): it demands a live
      attestation and ``min_level == "OPERATIONAL"``. There is no
      caller-controllable "this id is only documentation" escape — document
      work is expressed through ``changed_paths`` with *no* capability id.
    * With no capability id, ``changed_paths`` (if given) decide the kind with
      :func:`classify_work_kind`; with neither, the work is operational.
    * ``requires_auto_trigger`` is True exactly for capabilities commissioned
      to act automatically (:func:`commissioned_auto_trigger`).
    * ``support_scope`` declares aggregate members that must all be supported
      (the 57-member adapter surface for adapter capabilities, otherwise empty
      = the whole capability is the scope).
    * a curated per-capability entry (``_CONTRACT_ENTRIES``, LC1.12) may add
      the declared ``probe`` identity and restate the floors at equal
      strength; the merge is fail-closed and can never weaken a computed
      requirement.

    ``changed_paths`` is an optional classification input (keyword-only); it
    never downgrades capability-scoped work, because rule 1 of
    :func:`classify_work_kind` dominates.
    """
    cid = _normalize_capability_id(capability_id)
    kind = classify_work_kind(changed_paths=changed_paths, capability_id=cid)
    artifact = kind == WORK_KIND_ARTIFACT
    if artifact:
        kind_basis = "path-evidence-artifact"
        auto_trigger, auto_basis = False, "not-applicable-artifact"
    else:
        kind_basis = "capability-scoped-fail-closed" if cid else "no-evidence-fail-closed"
        auto_trigger = commissioned_auto_trigger(cid)
        auto_basis = "commissioned-automatic" if auto_trigger else "not-declared-automatic"
    contract = {
        "capability_id": cid or None,
        "work_kind": kind,
        "kind_basis": kind_basis,
        "requires_integration": not artifact,
        "requires_live_attestation": not artifact,
        "requires_auto_trigger": auto_trigger,
        "auto_trigger_basis": auto_basis,
        "support_scope": _support_scope(cid, kind),
        "min_level": MIN_LEVEL_ARTIFACT if artifact else MIN_LEVEL_OPERATIONAL,
        "min_rung": VERIFIED if artifact else OPERATIONAL,
    }
    entry = _CONTRACT_ENTRIES.get(_normalize_id(cid)) if cid else None
    return _merge_contract_entry(contract, entry) if entry is not None else contract


# Every field a completion contract must carry (LC1.11 gate: "schema validates
# every required field"). Kept as data so the certification path can check
# schemas and contracts against one list.
REQUIRED_COMPLETION_FIELDS: tuple[str, ...] = (
    "capability_id",
    "work_kind",
    "requires_live_attestation",
    "requires_auto_trigger",
    "support_scope",
    "min_level",
)

# Machine-readable schema of the completion contract (JSON Schema 2020-12
# shape; serialised by tests, consumable without third-party dependencies).
COMPLETION_REQUIREMENTS_SCHEMA: dict[str, object] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "cosmos.levels-of-done.completion-requirements/1",
    "title": "Cosmos capability completion contract (LC1.11, DEC-2026-0927-01)",
    "description": (
        "What must be true before a unit of work may be certified: operational "
        "work demands a kernel-verified live attestation, auto-trigger proof "
        "where the capability is commissioned to act automatically, a complete "
        "declared support scope, and at least the OPERATIONAL rung of the "
        "single levels-of-done ladder."
    ),
    "type": "object",
    "required": list(REQUIRED_COMPLETION_FIELDS),
    "additionalProperties": True,
    "properties": {
        "capability_id": {"type": ["string", "null"]},
        "work_kind": {"enum": list(WORK_KINDS)},
        "kind_basis": {"type": "string"},
        "requires_integration": {"type": "boolean"},
        "requires_live_attestation": {"type": "boolean"},
        "requires_auto_trigger": {"type": "boolean"},
        "auto_trigger_basis": {"type": "string"},
        "support_scope": {
            "type": "array",
            "items": {"type": "string", "minLength": 1},
            "uniqueItems": True,
        },
        "min_level": {"type": "string"},
        "min_rung": {"type": "string"},
    },
}


def validate_completion_requirements(contract: object) -> list[str]:
    """Schema errors for a completion contract; empty list == valid.

    Checks every required field's presence and type (``REQUIRED_COMPLETION_FIELDS`` /
    ``COMPLETION_REQUIREMENTS_SCHEMA``) plus the fail-closed *floors*:

    * operational work must declare ``requires_live_attestation=True`` and a
      ``min_level`` at or above OPERATIONAL — an operational contract below
      OPERATIONAL evidence is rejected (ASSURED/CERTIFIED claims live in the
      same rung space, see :func:`assured_below_operational`);
    * artifact work must demand at least VERIFIED and can never demand the
      OPERATIONAL rung (documents are not operational).

    Only *weakness* is rejected — the validator never requires a stronger
    contract to be weakened.
    """
    if not isinstance(contract, dict):
        return [f"contract must be a dict, got {type(contract).__name__}"]
    errors: list[str] = []
    for field in REQUIRED_COMPLETION_FIELDS:
        if field not in contract:
            errors.append(f"missing required field: {field}")

    kind = contract.get("work_kind")
    if "work_kind" in contract and (not isinstance(kind, str) or kind not in WORK_KINDS):
        errors.append(f"work_kind must be one of {WORK_KINDS}, got {kind!r}")

    capability_id = contract.get("capability_id")
    if "capability_id" in contract and not (
        capability_id is None or (isinstance(capability_id, str) and capability_id.strip())
    ):
        errors.append(f"capability_id must be a non-empty string or null, got {capability_id!r}")

    for field in ("requires_live_attestation", "requires_auto_trigger", "requires_integration"):
        if field in contract and type(contract[field]) is not bool:  # noqa: E721 - bools only, not 0/1
            errors.append(f"{field} must be a bool, got {contract[field]!r}")

    if "kind_basis" in contract and not isinstance(contract["kind_basis"], str):
        errors.append(f"kind_basis must be a str, got {contract['kind_basis']!r}")
    if "auto_trigger_basis" in contract and not isinstance(contract["auto_trigger_basis"], str):
        errors.append(f"auto_trigger_basis must be a str, got {contract['auto_trigger_basis']!r}")

    if "support_scope" in contract:
        scope = contract["support_scope"]
        if not isinstance(scope, list):
            errors.append(f"support_scope must be a list[str], got {type(scope).__name__}")
        else:
            if not all(isinstance(member, str) and member for member in scope):
                errors.append(f"support_scope members must be non-empty strings, got {scope!r}")
            elif len(set(scope)) != len(scope):
                errors.append(f"support_scope members must be unique, got {scope!r}")

    rung: str | None = None
    if "min_level" in contract:
        rung = normalize_level(contract["min_level"])
        if rung is None:
            errors.append(
                f"min_level must spell a rung of the single ladder {LADDER}, "
                f"got {contract['min_level']!r}"
            )
    if "min_rung" in contract:
        min_rung = normalize_level(contract["min_rung"])
        if min_rung is None:
            errors.append(f"min_rung must be a rung of the single ladder, got {contract['min_rung']!r}")
        elif rung is not None and min_rung != rung:
            errors.append(
                f"min_rung ({contract['min_rung']!r}) and min_level "
                f"({contract['min_level']!r}) disagree — one ladder, one floor"
            )

    # Fail-closed floors: reject only weakening.
    if kind == WORK_KIND_OPERATIONAL:
        if "requires_live_attestation" in contract and contract["requires_live_attestation"] is not True:
            errors.append("operational work must require a live attestation (requires_live_attestation=True)")
        if rung is not None and rank(rung) < rank(OPERATIONAL):
            errors.append(
                f"operational work must demand at least {MIN_LEVEL_OPERATIONAL} evidence, "
                f"got min_level={contract['min_level']!r}"
            )
    elif kind == WORK_KIND_ARTIFACT and rung is not None:
        if rank(rung) < rank(VERIFIED) or rung == OPERATIONAL:
            errors.append(
                f"artifact work must demand at least {MIN_LEVEL_ARTIFACT} and can never demand "
                f"the {MIN_LEVEL_OPERATIONAL} rung (documents are not operational), "
                f"got min_level={contract['min_level']!r}"
            )
    return errors


def assured_below_operational(
    level,
    kind=None,
    *,
    capability_id=None,
    evidence_level=None,
    live_attestation_valid=None,
) -> bool:
    """``True`` ⟹ an ASSURED/CERTIFIED claim on this work must be DENIED.

    DEC-2026-0927-01 §2: *"certify()/auto_certify() must deny … operational
    capability work lacking … OPERATIONAL evidence"*. This predicate is the
    levels-of-done half of that gate — the certification path calls it with the
    claimed ``level`` and the work ``kind``.

    Rules, fail-closed:

    * **Kind resolution** — a valid ``kind`` (``"artifact"``/``"operational"``,
      any case) is used as given; anything else resolves through
      :func:`classify_work_kind`, so an unknown ``capability_id`` (or none at
      all) is treated as operational work with live attestation required.
    * **Artifact work** returns ``False``: documents/records/tests make no
      operational claim and cannot enter this state.
    * **Evidence** — ``evidence_level`` (when supplied) must reach OPERATIONAL;
      without it, ``level`` itself is the only evidence offered, so any value
      below OPERATIONAL (``"VERIFIED"``, ``"IMPLEMENTED"``, ``None``, unknown
      strings → rank ``-1``) is denial. ``live_attestation_valid`` is the
      boolean spelling of the same fact for callers that hold a
      kernel-verified attestation (LC1.13) instead of a rung: ``True`` clears
      an assurance claim exactly like ``evidence_level=OPERATIONAL``, ``False``
      always denies, ``None`` contributes nothing (conflicting inputs —
      explicit ``evidence_level`` below OPERATIONAL alongside ``True`` — fail
      closed).
    * **Assurance without evidence** — ``level`` of ``ASSURED``/``CERTIFIED``
      with no separately supplied ``evidence_level`` and no
      ``live_attestation_valid=True`` asserts its own conclusion and is
      denied: level="ASSURED" alone is the claim, not the proof.

    Examples::

        assured_below_operational("VERIFIED", "operational")            -> True   # below OPERATIONAL
        assured_below_operational("ASSURED", "operational")             -> True   # no evidence supplied (fail-closed)
        assured_below_operational("ASSURED", "operational",
                                  evidence_level=OPERATIONAL)           -> False  # live evidence bound
        assured_below_operational("ASSURED", "operational",
                                  live_attestation_valid=True)          -> False  # kernel-verified attestation
        assured_below_operational("ASSURED", "artifact")                -> False  # not an operational claim
        assured_below_operational("ASSURED", None,
                                  capability_id="unknown-cap")          -> True   # unknown id → operational
    """
    if isinstance(kind, str) and kind.strip().lower() in WORK_KINDS:
        work_kind = kind.strip().lower()
    else:
        # Unknown/absent kind fails closed to the capability default: an
        # unknown capability id (including no id) is operational work.
        work_kind = classify_work_kind(capability_id=capability_id)

    if work_kind == WORK_KIND_ARTIFACT:
        return False

    if live_attestation_valid is False:
        # An explicitly invalid/failed live attestation always denies.
        return True
    attested = live_attestation_valid is True

    if evidence_level is not None:
        # Explicit evidence wins; conflicting inputs (evidence below OPERATIONAL
        # while the attestation boolean says valid) fail closed.
        if rank(evidence_level) < rank(OPERATIONAL):
            return True
    else:
        # No explicit rung: the level itself is the only evidence offered, so
        # anything below OPERATIONAL (None/unknown → rank -1) denies unless the
        # caller holds a kernel-verified live attestation.
        if rank(level) < rank(OPERATIONAL) and not attested:
            return True
        # An assurance claim (ASSURED/CERTIFIED) with no separate evidence
        # asserts its own conclusion — fail closed until evidence_level or the
        # validated attestation is supplied.
        if normalize_level(level) == ASSURED and not attested:
            return True
    return False


def level_at_least(level, minimum) -> bool:
    """``True`` iff ``level`` reaches the ``minimum`` rung of the same ladder.

    Fail-closed both ways: an unreadable ``level`` reaches nothing (``False``);
    an unreadable ``minimum`` is treated as the strongest rung, so only
    ``ASSURED`` satisfies it. Accepts either spelling (``"OPERATIONAL"`` /
    ``"operational"``, ``"CERTIFIED"`` → ``ASSURED``).
    """
    rung = normalize_level(level)
    floor = normalize_level(minimum) or ASSURED
    if rung is None:
        return False
    return rank(rung) >= rank(floor)

