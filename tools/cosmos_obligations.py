#!/usr/bin/env python3
"""Cosmos Obligation Registry — commitments never evaporate (W0.5.01, decision D16).

Every plan, tracker and audit declares work that must happen. Before this
registry nothing turned those declarations into durable records, so
planned-never-built items silently dropped out of later plans (audit RC-8).

Model
-----
* **Sources** are declared in ``governance/obligations/sources.json`` (a governed
  file). Each source has a namespace and a list of deterministic extractors:

  - ``checkbox``       ``- [ ]`` / ``- [~]`` / ``- [!]`` / ``- [x]`` list items
  - ``findings-table`` audit findings rows ``| A1 | finding | STATUS | ... |``
                       (``EXISTS`` rows are skipped)
  - ``work-unit-table`` rows whose first cell is a work-unit id (``| W1a.07 | ...``)
  - ``ruling-table``   rows whose first cell is an ``X<n>`` conflict ruling
  - ``work-unit-bullet`` canonical launch work-unit bullets ``- **LC4.7 — ...``

  A source may declare ``aliases`` (``{"LC4.7": "OBL-PROGRAM-P2.4"}``).
  Aliases are applied inside ``extract_all``, i.e. on the production pipeline
  ``load_sources -> extract_all -> plan_sync -> sync -> ledger``: the aliased
  citation is remapped onto the target obligation, the canonical source id
  never opens an obligation of its own, and the target gains the canonical
  citation alongside its historical ones. ``reconcile`` reports the same
  mapping; alias shapes are validated fail-closed in ``load_sources``.

* **Identity** is stable: ``OBL-<NAMESPACE>-<id>`` when the item starts with a
  work-unit id (so ticking a box or rewording it never changes identity),
  otherwise ``OBL-<NAMESPACE>-H<hash of heading path + text>``.

* **Ledger** ``governance/obligations/ledger.jsonl`` is append-only and
  hash-chained. ``sync`` appends ``OPENED`` / ``CITATION_CHANGED`` /
  ``CITATION_MISSING`` events and is idempotent. Extraction never removes an
  obligation: a vanished source line is flagged, never closed.

* **States** (derived): ``OPEN``, ``IN_PROGRESS``, ``WAITING_OPERATOR``,
  ``CLAIMED_UNCERTIFIED`` (sources say done, no evidence), ``CERTIFIED``,
  ``CANCELLED``; ``source_missing`` and ``conflicting_citations`` are flags.
  A checkbox tick by itself can never produce ``CERTIFIED``. Certification
  eligibility is ONE deterministic rule (``Obligation.certification_eligibility``)
  shared verbatim by the ``state`` projection, ``certify``, ``plan_sync``'s
  reopen pass and ``auto_certify``, so a certification can never be shown,
  granted, kept or batch-granted under different rules: the sources must
  either claim done (``done`` with no open / in-progress / waiting, missing
  or conflicting citation) or be a declared-only work unit — the receipt-gated
  closure path for canonical work units, whose declared state must never be
  rewritten as claimed-done. Closure then requires a check-runner receipt
  whose digest verifies, whose gate verdict is PASS, which covers a committed
  tree reachable from HEAD, and whose commit history carries an authorized
  ``Work-Unit:`` trailer: the obligation's own id, plus every canonical source
  id the governed ``sources.json`` alias maps onto exactly that obligation
  (so ``Work-Unit: LC4.7`` binds ``OBL-PROGRAM-P2.4``; identities are derived
  from the registry, never persisted into ledger events);
  - ``cancel`` requires a committed decision record marked ``ATTESTED`` that
    names the obligation.
  - live attestation (LC1.13, DEC-2026-0927-01 "Live Means Live"): work
    classified ``operational``/capability by
    ``tools.cosmos_levels_of_done.classify_work_kind`` may only certify with
    a kernel-verified live attestation at
    ``governance/obligations/attestations/<obligation_id>.json`` that is
    fresh, congruent with the receipt's bound commit/tree, bound to exactly
    this obligation and capability, at or above the level required by
    ``completion_requirements`` (default OPERATIONAL), carries AUTO_TRIGGER
    proof where required, and completely proves the declared support scope
    (every member proven live, no unsupported member; an adapter member may
    also be proven by a validated execution-grade terminal-proof artifact
    under DEC-2026-0929-01 §1 — never by family/renderer/config/static
    evidence, and ``OPEN_AUTH_BLOCKED`` members only by genuine consumption
    proof). Any unmet condition
    raises ``CERTIFICATION DENIED: <reason>``; ``auto_certify`` delegates to
    ``certify`` so there is no automated bypass. When the work-kind
    classifier itself is unavailable, capability/operational claims are
    denied while purely artifact/documentation claims keep the receipt-gated
    semantics above unchanged.

Honest limit: receipts and the ledger are unkeyed, so this is tamper-evident,
not tamper-resistant, until the W2 kernel holds keys.

Plan-before-code (LC0.4): an implementation change -- any staged or committed
path that is not documentation (``*.md``) or a governed non-implementation
directory (``docs/``, ``governance/``, ``.cosmos/``, ``spec/``,
``research/``) -- must bind BOTH an active committed plan (``Plan: <path
registered in sources.json>``, committed before the change) and an active
work-unit (``Work-Unit: <id>`` resolving via direct id, local id, or the plan
source's own governed alias to a non-cancelled obligation in the plan's
namespace). ONE deterministic rule (``plan_binding_violation``) is shared
verbatim by the commit-msg and push gates of ``tools/cosmos_enforce.py`` and
by the runtime ``AuthorizationGateway`` pre-effect boundary;
documentation-only and governed non-implementation changes keep the
pre-existing Work-Unit-trailer policy and are never forced through the plan
gate.

CLI::

    python tools/cosmos_obligations.py sync   [--root .]
    python tools/cosmos_obligations.py status [--root .] [--json]
    python tools/cosmos_obligations.py list   [--root .] [--state OPEN ...] [--namespace NS]
    python tools/cosmos_obligations.py show   OBL-...
    python tools/cosmos_obligations.py certify OBL-... --receipt chk-...
    python tools/cosmos_obligations.py cancel  OBL-... --decision governance/decisions/DEC-....md
    python tools/cosmos_obligations.py verify
    python tools/cosmos_obligations.py drift      (read-only; exit 1 if ledger behind sources)
    python tools/cosmos_obligations.py reconcile  (LC0.3 gate: every canonical LC bullet represented once)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

if __package__ in (None, ""):
    # The import path is enabled BEFORE the import it enables: the pre-commit hook starts this file by its path
    # (`python tools/cosmos_obligations.py --root . sync`), and then the tools folder, not the repository root, is on
    # sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import cosmos_proc as subprocess  # noqa: E402

SCHEMA = "cosmos.obligation-event/1"
SOURCES_SCHEMA = "cosmos.obligation-sources/1"
SOURCES_RELATIVE = Path("governance") / "obligations" / "sources.json"
LEDGER_RELATIVE = Path("governance") / "obligations" / "ledger.jsonl"
RECEIPTS_RELATIVE = Path(".cosmos") / "receipts" / "checks"
# Durable, tracked copy of a receipt, written only once it has actually
# certified an obligation (bounded growth: one file per certification, not
# per check run). RECEIPTS_RELATIVE itself lives under the gitignored
# .cosmos/ state dir, so a receipt cited as evidence in the ledger would
# otherwise vanish with the machine that produced it -- unrecoverable even
# though the ledger event still names its id and digest.
DURABLE_RECEIPTS_RELATIVE = Path("governance") / "obligations" / "receipts"
# LC1.12/LC1.13 — kernel live attestations: one tracked, durable file per
# obligation beside the durable receipts. The certification path reads ONLY
# this location; an operational/capability claim without it is denied
# (DEC-2026-0927-01 "Live Means Live" — there is no alternate source).
ATTESTATIONS_RELATIVE = Path("governance") / "obligations" / "attestations"

OPEN = "OPEN"
IN_PROGRESS = "IN_PROGRESS"
WAITING_OPERATOR = "WAITING_OPERATOR"
CLAIMED_UNCERTIFIED = "CLAIMED_UNCERTIFIED"
CERTIFIED = "CERTIFIED"
CANCELLED = "CANCELLED"
STATES = (OPEN, IN_PROGRESS, WAITING_OPERATOR, CLAIMED_UNCERTIFIED, CERTIFIED, CANCELLED)

# Citation states (what one source line says).
CITE_OPEN, CITE_IN_PROGRESS, CITE_WAITING, CITE_DONE, CITE_DECLARED = "open", "in_progress", "waiting_operator", "done", "declared"
CHECKBOX_STATES = {" ": CITE_OPEN, "~": CITE_IN_PROGRESS, "!": CITE_WAITING, "x": CITE_DONE, "X": CITE_DONE}
EXTRACTORS = ("checkbox", "findings-table", "work-unit-table", "ruling-table", "work-unit-bullet")

ID_PATTERN = r"[A-Z][A-Z]{0,5}-?[0-9][A-Za-z0-9]*(?:[.-][A-Za-z0-9]+)*"
# LC task IDs for LAUNCH convergence
LC_ID_SOURCE = r'LC[0-9]+(?:\.[0-9]+)?'
LEADING_IDS_RE = re.compile(rf"^(?:\*\*)?({ID_PATTERN}(?:\+{ID_PATTERN})*)(?:\*\*)?(?=[\s:,]|$)")
CHECKBOX_RE = re.compile(r"^(\s*)[-*] \[([ ~!xX])\] (.+?)\s*$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
HISTORICAL_RE = re.compile(r"^\s*<!--\s*cosmos:historical\b[^>]*-->\s*$", re.IGNORECASE | re.MULTILINE)
FINDING_ID_RE = re.compile(r"^[A-M][0-9]+$")
# Work units: program ids (W1a.07, W0.5.18) and execution-priority ids (P0.1, P1.4).
WORK_UNIT_ID_RE = re.compile(r"^(?:W[0-9][0-9A-Za-z.]*|P[0-9]+\.[0-9]+[a-z]?)$")
# LC work-unit bullets: - **LC0.1** — statement (closing ** is at end of statement)
LC_BULLET_RE = re.compile(r'^[ \t]*[-*][ \t]+\*\*(LC[0-9]+\.[0-9]+)')
ALIAS_TARGET_RE = re.compile(r"^OBL-([A-Z][A-Z0-9]{1,15})-([A-Za-z0-9][A-Za-z0-9._-]*)$")
BUCKETS = ("new_obligations", "existing_mappings", "partial_overlaps", "unmapped")
RULING_ID_RE = re.compile(r"^X[0-9]+$")
FINDING_STATUSES = ("EXISTS", "PARTIAL", "STUB/HARDCODED", "STUB", "MISSING", "BROKEN")
TRAILER_RE = re.compile(r"^Work-Unit:\s*(.+?)\s*$", re.MULTILINE)
STATEMENT_LIMIT = 300


class ObligationError(Exception):
    """Configuration, evidence or integrity failure (fail closed)."""


# --------------------------------------------------------------------------- extraction


@dataclass
class Citation:
    obligation_id: str
    namespace: str
    local_id: str | None
    kind: str
    path: str
    line: int
    state: str
    statement: str
    heading: str = ""
    severity: str | None = None
    # Non-ledger provenance: the canonical obligation id this citation was
    # remapped from by a source-declared alias (None for ordinary citations).
    # Deliberately excluded from to_dict()/fingerprint() so adding it can never
    # change an existing citation fingerprint or a ledger digest.
    alias_of: str | None = None

    @property
    def fingerprint(self) -> str:
        """What change detection compares (line numbers deliberately excluded)."""
        return _digest({"path": self.path, "state": self.state, "statement": self.statement})

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path, "line": self.line, "state": self.state, "kind": self.kind,
            "statement": self.statement, "heading": self.heading, "severity": self.severity,
            "fingerprint": self.fingerprint,
        }


def _digest(payload: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _truncate(text: str) -> str:
    text = _normalize(text)
    return text if len(text) <= STATEMENT_LIMIT else text[: STATEMENT_LIMIT - 1] + "…"


def _strip_bold(text: str) -> str:
    """Remove markdown bold markup (**text** -> text) from a string."""
    return re.sub(r"\*\*(.+?)\*\*", r"\1", text)


def _alias_target(source: dict[str, Any], citation: Citation) -> str | None:
    """The source-declared alias for one extracted citation, if any.

    Keys are the canonical id as declared by the source (``local_id``, falling
    back to the unaliased obligation id), so ``extract_all`` (production) and
    ``reconcile`` (reporting) resolve aliases identically.
    """
    aliases = source.get("aliases") or {}
    return aliases.get(citation.local_id or citation.obligation_id)


def _apply_alias(citation_obj: Citation, alias_target: str | None) -> Citation:
    """Remap a citation onto its governed alias target.

    The target defines the identity: namespace and local_id are parsed back out
    of ``OBL-<NAMESPACE>-<id>`` so ``OBL-{namespace}-{local_id}`` stays equal to
    ``obligation_id``. Raises on a malformed target (``load_sources`` validates
    aliases fail-closed before extraction ever runs). Provenance is preserved
    on ``alias_of`` (non-ledger) so ``plan_sync`` can distinguish a mapped
    citation from an ordinary one.
    """
    if not alias_target:
        return citation_obj
    match = ALIAS_TARGET_RE.match(alias_target)
    if not match:
        raise ObligationError(f"alias target must be OBL-<NAMESPACE>-<id>: {alias_target!r}")
    namespace, local_id = match.group(1), match.group(2)
    return Citation(
        obligation_id=alias_target,
        namespace=namespace,
        local_id=local_id,
        kind=citation_obj.kind,
        path=citation_obj.path,
        line=citation_obj.line,
        state=citation_obj.state,
        statement=citation_obj.statement,
        heading=citation_obj.heading,
        severity=citation_obj.severity,
        alias_of=citation_obj.obligation_id,
    )


def _obligation_id(namespace: str, local_id: str | None, heading: str, statement: str) -> str:
    if local_id:
        return f"OBL-{namespace}-{local_id}"
    token = hashlib.sha256(f"{heading}\n{_normalize(statement)}".encode("utf-8")).hexdigest()[:10]
    return f"OBL-{namespace}-H{token}"


def _split_cells(line: str) -> list[str]:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return []
    # Split on pipes outside inline code spans and not escaped (`a | b` stays one cell).
    cells, current, in_code = [], [], False
    body = stripped[1:-1]
    for position, char in enumerate(body):
        if char == "`":
            in_code = not in_code
        if char == "|" and not in_code and (position == 0 or body[position - 1] != "\\"):
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    cells.append("".join(current).strip())
    return cells


def extract_text(text: str, *, path: str, namespace: str, extractors: Iterable[str]) -> list[Citation]:
    """Deterministically extract citations from one document."""
    extractors = list(extractors)
    unknown = [e for e in extractors if e not in EXTRACTORS]
    if unknown:
        raise ObligationError(f"{path}: unknown extractor(s) {unknown}")
    if HISTORICAL_RE.search(text):
        return []
    lines = text.splitlines()
    headings: list[str] = []
    citations: list[Citation] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        heading = HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            headings = headings[: level - 1] + [heading.group(2)]
            index += 1
            continue
        heading_path = " > ".join(headings)

        box = CHECKBOX_RE.match(line) if "checkbox" in extractors else None
        if box:
            indent, mark, body = box.groups()
            follow = index + 1
            while follow < len(lines) and lines[follow].strip() and not CHECKBOX_RE.match(lines[follow]) \
                    and len(lines[follow]) - len(lines[follow].lstrip()) > len(indent) \
                    and not lines[follow].lstrip().startswith(("- ", "* ", "|", "#")):
                body += " " + lines[follow].strip()
                follow += 1
            ids_match = LEADING_IDS_RE.match(body)
            local_ids = ids_match.group(1).split("+") if ids_match else [None]
            for local_id in local_ids:
                citations.append(Citation(
                    obligation_id=_obligation_id(namespace, local_id, heading_path, body),
                    namespace=namespace, local_id=local_id, kind="checkbox", path=path, line=index + 1,
                    state=CHECKBOX_STATES[mark], statement=_truncate(body), heading=heading_path,
                ))
            index = follow
            continue

        # LC work-unit-bullet extractor (LC0.3): - **LC0.1** — statement
        bullet = LC_BULLET_RE.match(line) if "work-unit-bullet" in extractors else None
        if bullet:
            local_id = bullet.group(1)
            # Get indentation level from the line
            stripped_line = line.lstrip()
            indent = line[:len(line) - len(stripped_line)]
            # Statement = everything after the '**LCn.nn' id; bold may open
            # before the id and close anywhere later (or never).
            rest = line[bullet.end():]
            follow = index + 1
            while follow < len(lines) and lines[follow].strip() and not LC_BULLET_RE.match(lines[follow]) \
                    and len(lines[follow]) - len(lines[follow].lstrip()) > len(indent) \
                    and not lines[follow].lstrip().startswith(("- ", "* ", "|", "#")):
                rest += " " + lines[follow].strip()
                follow += 1
            # Drop every bold marker, then any leftover leading separator
            # ('- **LC4.7 — …**' -> '…'; '- **LC4.7** — x' -> 'x').
            rest = _strip_bold(rest).replace("**", "").strip()
            if rest.startswith(('—', '–', '-', ':')):
                rest = rest[1:].lstrip()
            statement = _truncate(rest)
            citations.append(Citation(
                obligation_id=_obligation_id(namespace, local_id, heading_path, statement),
                namespace=namespace, local_id=local_id, kind="work-unit", path=path, line=index + 1,
                state=CITE_DECLARED, statement=statement, heading=heading_path,
            ))
            index = follow
            continue

        cells = _split_cells(line)
        if cells:
            first = cells[0].strip("*` ")
            if "findings-table" in extractors and FINDING_ID_RE.match(first) and len(cells) >= 3:
                status = next((s for s in FINDING_STATUSES if any(c.strip("* ").upper().startswith(s) for c in cells[2:3])), None)
                severity = next((c for c in cells[2:] if re.fullmatch(r"P[0-3](?: \(.+\))?", c)), None)
                if status != "EXISTS":
                    citations.append(Citation(
                        obligation_id=_obligation_id(namespace, f"AUDIT-{first}", "", ""),
                        namespace=namespace, local_id=f"AUDIT-{first}", kind="finding", path=path, line=index + 1,
                        state=CITE_OPEN, statement=_truncate(cells[1]), heading=heading_path, severity=severity,
                    ))
            elif "work-unit-table" in extractors and WORK_UNIT_ID_RE.match(first) and len(cells) >= 2:
                citations.append(Citation(
                    obligation_id=_obligation_id(namespace, first, "", ""),
                    namespace=namespace, local_id=first, kind="work-unit", path=path, line=index + 1,
                    state=CITE_DECLARED, statement=_truncate(cells[1]), heading=heading_path,
                ))
            elif "ruling-table" in extractors and RULING_ID_RE.match(first) and len(cells) >= 2:
                citations.append(Citation(
                    obligation_id=_obligation_id(namespace, first, "", ""),
                    namespace=namespace, local_id=first, kind="ruling", path=path, line=index + 1,
                    state=CITE_OPEN, statement=_truncate(cells[1]), heading=heading_path,
                ))
        index += 1
    return citations


def load_sources(root: Path) -> list[dict[str, Any]]:
    path = root / SOURCES_RELATIVE
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ObligationError(f"obligation sources not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ObligationError(f"obligation sources are not valid JSON: {exc}") from exc
    if config.get("schema") != SOURCES_SCHEMA:
        raise ObligationError(f"obligation sources schema must be {SOURCES_SCHEMA}")
    sources = config.get("sources")
    if not isinstance(sources, list) or not sources:
        raise ObligationError("obligation sources must list at least one source")
    seen = set()
    for source in sources:
        if not re.fullmatch(r"[A-Z][A-Z0-9]{1,15}", str(source.get("namespace", ""))):
            raise ObligationError(f"invalid namespace in source {source!r}")
        rel = str(source.get("path", ""))
        # Windows: Path("/x").is_absolute() is False, so reject any anchor (drive or root) too.
        if not rel or Path(rel).is_absolute() or Path(rel).anchor or ".." in Path(rel).parts:
            raise ObligationError(f"source path must be relative to the project: {rel!r}")
        if rel in seen:
            raise ObligationError(f"duplicate source path {rel}")
        seen.add(rel)
        extract_text("", path=rel, namespace=source["namespace"], extractors=source.get("extractors") or [])
        aliases = source.get("aliases")
        if aliases is None:
            aliases = {}
        if not isinstance(aliases, dict):
            raise ObligationError(f"aliases must map canonical id -> obligation id in {rel}")
        for canonical, target in aliases.items():
            if not isinstance(canonical, str) or not canonical:
                raise ObligationError(f"alias keys must be non-empty canonical ids in {rel}: {canonical!r}")
            if not isinstance(target, str) or not ALIAS_TARGET_RE.fullmatch(target):
                raise ObligationError(
                    f"alias target must be an OBL-<NAMESPACE>-<id> obligation id in {rel}: {target!r}")
    return sources


def extract_all(root: Path) -> tuple[list[Citation], list[str]]:
    """Return (citations, missing source paths). A missing source is reported, never ignored.

    Source-declared ``aliases`` are applied here, on the production path: the
    remapped obligation id is what ``plan_sync``/``sync`` append to the ledger
    and what ``load_registry`` replays, so an aliased canonical id (LC4.7)
    never opens an obligation of its own. Provenance survives as
    ``Citation.alias_of`` (non-ledger) so ``plan_sync`` can tell a mapped
    citation from an ordinary one.
    """
    citations: list[Citation] = []
    missing: list[str] = []
    for source in load_sources(root):
        path = root / source["path"]
        if not path.is_file():
            missing.append(source["path"])
            continue
        for citation in extract_text(
            path.read_text(encoding="utf-8"), path=source["path"],
            namespace=source["namespace"], extractors=source["extractors"],
        ):
            citations.append(_apply_alias(citation, _alias_target(source, citation)))
    return citations, missing


# --------------------------------------------------------------------------- ledger


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ledger_path(root: Path) -> Path:
    return root / LEDGER_RELATIVE


def read_events(root: Path) -> list[dict[str, Any]]:
    path = ledger_path(root)
    if not path.is_file():
        return []
    events = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ObligationError(f"ledger line {number} is malformed; refusing to continue (fail-closed)") from exc
    return events


def verify_ledger(root: Path) -> dict[str, Any]:
    errors = []
    previous = "GENESIS"
    events = []
    try:
        events = read_events(root)
    except ObligationError as exc:
        errors.append(str(exc))
    for number, event in enumerate(events, start=1):
        if event.get("prev_digest") != previous:
            errors.append(f"event {number}: broken chain (prev_digest mismatch)")
        body = {k: v for k, v in event.items() if k != "event_digest"}
        if event.get("event_digest") != _digest(body):
            errors.append(f"event {number}: event_digest does not match content (tampered)")
        previous = event.get("event_digest")
    return {"events": len(events), "chain_valid": not errors, "errors": errors}


def _append_events(root: Path, events: list[dict[str, Any]]) -> None:
    if not events:
        return
    integrity = verify_ledger(root)
    if not integrity["chain_valid"]:
        raise ObligationError("obligation ledger integrity check failed; refusing to append: " + "; ".join(integrity["errors"][:3]))
    existing = read_events(root)
    previous = existing[-1]["event_digest"] if existing else "GENESIS"
    path = ledger_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for event in events:
        event = {"schema": SCHEMA, **event, "prev_digest": previous}
        event["event_digest"] = _digest(event)
        previous = event["event_digest"]
        lines.append(json.dumps(event, sort_keys=True, ensure_ascii=False))
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


# --------------------------------------------------------------------------- derived registry


@dataclass
class Obligation:
    obligation_id: str
    namespace: str
    local_id: str | None
    kind: str
    opened_at: str
    citations: dict[str, dict[str, Any]] = field(default_factory=dict)  # key: path#occurrence
    closure: dict[str, Any] | None = None
    missing_citations: list[str] = field(default_factory=list)
    # LC1.15 (F5): read-only verdict of the closure's cited evidence, computed
    # by ``replay`` when a root is available. ``None`` = not evaluated (no
    # filesystem access); ``False`` = the cited receipt is inadmissible and the
    # obligation must never project as CERTIFIED.
    evidence_admissible: bool | None = None
    evidence_reason: str = ""

    @property
    def source_state(self) -> str:
        states = [c["state"] for c in self.citations.values()]
        if CITE_IN_PROGRESS in states:
            return IN_PROGRESS
        if CITE_WAITING in states:
            return WAITING_OPERATOR
        if CITE_OPEN in states:
            return OPEN
        if CITE_DONE in states:
            return CLAIMED_UNCERTIFIED
        return OPEN

    def certification_eligibility(self) -> tuple[bool, str]:
        """The one deterministic certification-eligibility rule (LC0.3 closure contract).

        Shared verbatim by ``state`` (stale-certification projection),
        ``certify`` (entry gate), ``plan_sync`` (durable REOPENED pass) and
        ``auto_certify`` (skip decision).

        Source-side only; it answers "may these sources ever be certified?".
        The receipt requirements (digest verifies, gate PASS, committed tree
        reachable from HEAD) and the authorized Work-Unit binding live in
        ``certify``/``authorized_work_units``.

        * missing or conflicting source citations always invalidate;
        * claimed-done (``done`` with nothing open/in-progress/waiting) is the
          historical checkbox path — preserved exactly;
        * a declared-only work unit is the receipt-gated direct path: canonical
          work units stay ``declared`` (never falsely rewritten claimed-done),
          but a bound PASS receipt may certify them — and only them.
        """
        if self.missing_citations:
            return False, f"source citation missing: {self.missing_citations[0]}"
        if self.conflicting_citations:
            return False, "conflicting source citations"
        states = {c["state"] for c in self.citations.values()}
        if self.source_state == CLAIMED_UNCERTIFIED:
            return True, "sources claim done"
        if states == {CITE_DECLARED} and self.kind == "work-unit":
            return True, "declared-only work unit (receipt-gated direct path)"
        return False, (
            f"sources say {self.source_state}; only claimed-done sources or "
            "declared-only work units are certification-eligible"
        )

    @property
    def state(self) -> str:
        if self.closure and self.closure["type"] == "CANCELLED":
            return CANCELLED
        # LC1.15 (F5/R1): a CERTIFIED closure also has to carry admissible
        # evidence — eligibility (sources/citations) is necessary, never
        # sufficient; the cited receipt is re-validated read-only at
        # projection time, for declared-only closures as much as claimed-done
        # ones, so a chain-consistent forgery never projects as valid.
        if (
            self.closure
            and self.closure["type"] == "CERTIFIED"
            and self.certification_eligibility()[0]
            and self.evidence_admissible is not False
        ):
            return CERTIFIED
        return self.source_state

    @property
    def conflicting_citations(self) -> bool:
        states = {c["state"] for c in self.citations.values()} - {CITE_DECLARED}
        return CITE_DONE in states and len(states) > 1

    def to_dict(self) -> dict[str, Any]:
        first = next(iter(self.citations.values()), {})
        return {
            "obligation_id": self.obligation_id, "namespace": self.namespace, "local_id": self.local_id,
            "kind": self.kind, "state": self.state, "source_state": self.source_state,
            "statement": first.get("statement", ""), "severity": next((c.get("severity") for c in self.citations.values() if c.get("severity")), None),
            "opened_at": self.opened_at, "closure": self.closure,
            "source_missing": bool(self.missing_citations), "missing_citations": list(self.missing_citations),
            "conflicting_citations": self.conflicting_citations,
            "citations": [{"key": k, **v} for k, v in sorted(self.citations.items())],
        }


def _citation_keys(citations: list[Citation]) -> dict[tuple[str, str], Citation]:
    """Key citations by (obligation, path#occurrence) so the same id cited twice in one file stays distinct."""
    keyed: dict[tuple[str, str], Citation] = {}
    counters: dict[tuple[str, str], int] = {}
    for citation in citations:
        base = (citation.obligation_id, citation.path)
        counters[base] = counters.get(base, 0) + 1
        keyed[(citation.obligation_id, f"{citation.path}#{counters[base]}")] = citation
    return keyed


def _closure_receipt_admissible(root: Path, evidence: Any) -> tuple[bool, str]:
    """LC1.15 (F5/R1): read-only admissibility of a CERTIFIED closure's evidence.

    Re-runs the receipt truth of the cited evidence against the files on disk
    — existence in the governed receipt locations (``.cosmos/receipts/checks``
    and ``governance/obligations/receipts``, both read-only), the check
    runner's own ``verify_receipt`` digest verification, the cited receipt id,
    the PASS gate verdict and the cited ``receipt_digest``. Returns
    ``(admissible, reason)``; never writes anything. Anything less than a
    fully verifiable, PASS-gated receipt means the closure must not be
    presented as CERTIFIED.

    Fail-closed across copies: when BOTH copies exist, EVERY existing copy
    must verify — a byte-tampered durable copy is inadmissible even while the
    primary copy still verifies (metadata tampering may never hide behind a
    second, intact copy). When only one location holds the receipt (the real
    repository keeps the durable copy; older fixtures keep the primary), that
    copy alone carries the truth.
    """
    if not isinstance(evidence, dict):
        return False, "closure evidence is not an object"
    receipt_id = evidence.get("receipt_id")
    if not isinstance(receipt_id, str) or not receipt_id.strip():
        return False, "closure evidence cites no check receipt"
    receipt_id = receipt_id.strip()
    existing = [
        path
        for path in (
            root / RECEIPTS_RELATIVE / f"{receipt_id}.json",
            root / DURABLE_RECEIPTS_RELATIVE / f"{receipt_id}.json",
        )
        if path.is_file()
    ]
    if not existing:
        return False, f"cited receipt {receipt_id} does not exist"
    cited_digest = evidence.get("receipt_digest")
    for path in existing:
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return False, f"cited receipt {receipt_id} is unreadable ({type(exc).__name__})"
        if not isinstance(receipt, dict):
            return False, f"cited receipt {receipt_id} is not a receipt object"
        from tools.cosmos_check_runner import verify_receipt

        try:
            valid, why = verify_receipt(receipt)
        except Exception as exc:  # noqa: BLE001 — unverifiable evidence is inadmissible
            return False, f"cited receipt {receipt_id} could not be verified ({type(exc).__name__}: {exc})"
        if not valid:
            return False, f"cited receipt {receipt_id} failed verification: {why}"
        if receipt.get("receipt_id") != receipt_id:
            return False, (
                f"cited receipt {receipt_id} does not match the stored receipt id "
                f"{receipt.get('receipt_id')!r}"
            )
        if receipt.get("gate_verdict") != "PASS":
            return False, f"cited receipt {receipt_id} gate verdict is {receipt.get('gate_verdict')!r}, not PASS"
        if cited_digest is not None and receipt.get("receipt_digest") != cited_digest:
            return False, f"cited receipt {receipt_id} digest does not match the closure evidence"
    return True, ""


def replay(events: list[dict[str, Any]], *, root: Path | None = None) -> dict[str, Obligation]:
    registry: dict[str, Obligation] = {}
    for event in events:
        kind = event.get("event")
        oid = event.get("obligation_id")
        if kind == "OPENED":
            registry[oid] = Obligation(oid, event["namespace"], event.get("local_id"), event["kind"], event["ts"])
            continue
        obligation = registry.get(oid)
        if obligation is None:
            raise ObligationError(f"ledger event {kind} for unknown obligation {oid}")
        if kind in ("CITATION_ADDED", "CITATION_CHANGED"):
            obligation.citations[event["citation_key"]] = event["citation"]
            if event["citation_key"] in obligation.missing_citations:
                obligation.missing_citations.remove(event["citation_key"])
        elif kind == "CITATION_MISSING":
            if event["citation_key"] not in obligation.missing_citations:
                obligation.missing_citations.append(event["citation_key"])
        elif kind in ("CERTIFIED", "CANCELLED"):
            obligation.closure = {"type": kind, "ts": event["ts"], "evidence": event["evidence"]}
        elif kind == "REOPENED":
            obligation.closure = None
        else:
            raise ObligationError(f"unknown ledger event {kind!r}")
    # LC1.15 (F5/R1): replay-time read-only evidence re-validation feeding the
    # durable reopen pass. For EVERY CERTIFIED closure — claimed-done and
    # declared-only sources alike — the cited receipt is re-checked against
    # the files on disk; a missing, unverifiable, digest-inconsistent or
    # non-PASS receipt marks the closure inadmissible so it is never presented
    # as CERTIFIED (and plan_sync's reopen pass durably reclaims it). Genuine
    # certifications always carry the receipt certify() writes, so real
    # closures stay admissible while chain-consistent forgeries fail — the
    # declared-only receipt-gated path (LC0.3) is gated by the SAME receipt
    # truth at projection time, not just at certify() time (R1).
    if root is not None:
        for obligation in registry.values():
            if not (obligation.closure and obligation.closure["type"] == "CERTIFIED"):
                continue
            ok, why = _closure_receipt_admissible(Path(root), obligation.closure.get("evidence"))
            obligation.evidence_admissible = ok
            obligation.evidence_reason = why
    return registry


def plan_sync(root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Compute the events that would bring the ledger in line with the sources (no writes).

    Fail closed on aliases: a citation remapped by a source-declared alias may
    only target an obligation that already exists in the pre-sync registry.
    A missing target raises ``ObligationError`` — the target is never
    fabricated and the canonical source id never opens as a fallback — so
    ``sync`` (which plans before appending) writes zero events on violation.
    """
    registry = replay(read_events(root), root=root)
    pre_sync_ids = set(registry)
    citations, missing_sources = extract_all(root)
    keyed = _citation_keys(citations)
    now = _utc_now()
    events: list[dict[str, Any]] = []
    for (oid, key), citation in keyed.items():
        if citation.alias_of and oid not in pre_sync_ids:
            raise ObligationError(
                f"alias target {oid} (canonical {citation.alias_of}) does not exist in the "
                "pre-sync registry; an alias may only map onto a pre-existing obligation"
            )
        obligation = registry.get(oid)
        if obligation is None:
            obligation = Obligation(oid, citation.namespace, citation.local_id, citation.kind, now)
            registry[oid] = obligation
            events.append({"event": "OPENED", "ts": now, "obligation_id": oid, "namespace": citation.namespace,
                           "local_id": citation.local_id, "kind": citation.kind})
        previous = obligation.citations.get(key)
        record = citation.to_dict()
        if previous is None:
            events.append({"event": "CITATION_ADDED", "ts": now, "obligation_id": oid, "citation_key": key, "citation": record})
        elif previous["fingerprint"] != record["fingerprint"] or key in obligation.missing_citations:
            events.append({"event": "CITATION_CHANGED", "ts": now, "obligation_id": oid, "citation_key": key,
                           "citation": record, "previous_state": previous["state"]})
        obligation.citations[key] = record
    present = set(keyed)
    unreadable = set(missing_sources)
    for oid, obligation in sorted(registry.items()):
        for key in sorted(obligation.citations):
            if (oid, key) in present or key in obligation.missing_citations:
                continue
            path = key.rsplit("#", 1)[0]
            reason = "source file missing" if path in unreadable else "source line no longer present"
            events.append({"event": "CITATION_MISSING", "ts": now, "obligation_id": oid, "citation_key": key, "reason": reason})
    # One deterministic certification-eligibility rule, shared with
    # Obligation.state / certify / auto_certify: evaluate every CERTIFIED
    # closure against the exact registry state these planned events produce
    # (replay projection), and durably REOPEN any certification its sources no
    # longer support — never a stale certification, never a different rule
    # than the one that granted it. LC1.15 (F5/R1): the same pass durably
    # reopens a closure whose cited evidence fails read-only re-validation,
    # declared-only sources included, even while eligibility still holds.
    projected = replay(read_events(root) + events, root=root)
    for oid, obligation in sorted(projected.items()):
        if not (obligation.closure and obligation.closure["type"] == "CERTIFIED"):
            continue
        eligible, reason = obligation.certification_eligibility()
        if not eligible:
            events.append({"event": "REOPENED", "ts": now, "obligation_id": oid,
                           "reason": f"sources no longer certification-eligible: {reason}"})
            obligation.closure = None
        elif obligation.evidence_admissible is False:
            events.append({"event": "REOPENED", "ts": now, "obligation_id": oid,
                           "reason": f"closure evidence inadmissible: {obligation.evidence_reason}"})
            obligation.closure = None
    return events, missing_sources


def sync(root: Path) -> dict[str, Any]:
    events, missing_sources = plan_sync(root)
    _append_events(root, events)
    counts: dict[str, int] = {}
    for event in events:
        counts[event["event"]] = counts.get(event["event"], 0) + 1
    return {"appended": len(events), "by_event": counts, "missing_sources": missing_sources}


def reopen(root: Path, obligation_id: str, reason: str) -> dict[str, Any]:
    """Public durable reopen path (LC1.15 D7 — K4 ``scan_and_reopen(apply=True)``).

    Appends a chain-valid ``REOPENED`` event through the module's own
    ``_append_events`` (hash chain preserved) for a KNOWN obligation, clearing
    its closure on replay — the write counterpart to the projection's
    reopen decisions, and the production write path for K4 invalidations and
    for F5's inadmissible-closure repair.

    * unknown obligation ids are refused (``ObligationError``);
    * an empty reason is refused — every reopen names why;
    * idempotent when the obligation is already open (no closure): no event
      is appended and a structured ``reopened: False`` result is returned for
      the caller to echo.
    """
    if not isinstance(reason, str) or not reason.strip():
        raise ObligationError("reopen requires a non-empty reason")
    registry = load_registry(root)  # chain-validates before any write
    obligation = registry.get(obligation_id)
    if obligation is None:
        raise ObligationError(f"unknown obligation {obligation_id}")
    if obligation.closure is None:
        return {
            "obligation_id": obligation_id,
            "reopened": False,
            "state": obligation.state,
            "reason": reason.strip(),
            "detail": f"{obligation_id} is already open; no event appended",
        }
    _append_events(root, [{
        "event": "REOPENED", "ts": _utc_now(), "obligation_id": obligation_id,
        "reason": reason.strip(),
    }])
    state = replay(read_events(root), root=root)[obligation_id].state
    return {
        "obligation_id": obligation_id,
        "reopened": True,
        "event": "REOPENED",
        "state": state,
        "reason": reason.strip(),
        "detail": f"{obligation_id} reopened; closure cleared and ledger chain extended",
    }


def load_registry(root: Path) -> dict[str, Obligation]:
    integrity = verify_ledger(root)
    if not integrity["chain_valid"]:
        raise ObligationError("obligation ledger integrity check failed: " + "; ".join(integrity["errors"][:3]))
    return replay(read_events(root), root=root)


def status(root: Path) -> dict[str, Any]:
    registry = load_registry(root)
    pending, missing_sources = plan_sync(root)
    by_state = {s: 0 for s in STATES}
    by_namespace: dict[str, dict[str, int]] = {}
    oldest_open = None
    for obligation in registry.values():
        state = obligation.state
        by_state[state] += 1
        by_namespace.setdefault(obligation.namespace, {s: 0 for s in STATES})[state] += 1
        if state in (OPEN, IN_PROGRESS, WAITING_OPERATOR) and (oldest_open is None or obligation.opened_at < oldest_open["opened_at"]):
            oldest_open = {"obligation_id": obligation.obligation_id, "opened_at": obligation.opened_at}
    return {
        "schema": "cosmos.obligation-status/1",
        "total": len(registry),
        "by_state": by_state,
        "by_namespace": by_namespace,
        "unresolved": sum(by_state[s] for s in (OPEN, IN_PROGRESS, WAITING_OPERATOR, CLAIMED_UNCERTIFIED)),
        "source_missing": sum(1 for o in registry.values() if o.missing_citations),
        "conflicting_citations": sum(1 for o in registry.values() if o.conflicting_citations),
        "oldest_open": oldest_open,
        "ledger_in_sync": not pending,
        "pending_sync_events": len(pending),
        "missing_sources": missing_sources,
    }


def reconcile(root: Path) -> dict[str, Any]:
    """LC0.3 gate: every canonical work-unit bullet is represented exactly once.
    
    Returns counts of canonical tasks in each bucket:
    - new_obligations: plan line is the only citation
    - existing_mappings: explicit alias to pre-existing obligation
    - partial_overlaps: shared obligation or local_id collision
    - unmapped: no obligation exists (sync not run)
    
    Clean requires: zero partial_overlaps, zero unmapped, exactly 178 canonical tasks.
    """
    registry = load_registry(root)
    events = read_events(root)
    
    # Track first citation per obligation
    first_citation_path: dict[str, str] = {}
    for event in events:
        if event.get("event") == "CITATION_ADDED":
            key = str(event.get("citation_key") or "")
            first_citation_path.setdefault(event["obligation_id"], key.rsplit("#", 1)[0])
    
    # Build local_id index for collision detection
    obligations_by_local_id: dict[str, list[str]] = {}
    for obligation in registry.values():
        if obligation.local_id:
            obligations_by_local_id.setdefault(obligation.local_id, []).append(obligation.obligation_id)
    
    tasks: list[dict[str, Any]] = []
    errors: list[str] = []
    counts: dict[str, int] = {bucket: 0 for bucket in BUCKETS}
    seen_canonical: dict[str, int] = {}
    
    for source in load_sources(root):
        if "work-unit-bullet" not in (source.get("extractors") or []):
            continue
        path = root / source["path"]
        if not path.is_file():
            errors.append(f"declared source {source['path']} is missing")
            continue
        
        reviewed: dict[str, dict] = {r["canonical"]: r for r in (source.get("reviewed") or [])}
        
        declared = extract_text(
            path.read_text(encoding="utf-8"),
            path=source["path"],
            namespace=source["namespace"],
            extractors=["work-unit-bullet"]
        )
        
        for citation in declared:
            canonical = citation.local_id or citation.obligation_id
            seen_canonical[canonical] = seen_canonical.get(canonical, 0) + 1
            
            # Apply alias if configured (same helper the production pipeline uses)
            alias_target = _alias_target(source, citation)
            mapped_citation = _apply_alias(citation, alias_target)
            
            obligation = registry.get(mapped_citation.obligation_id)
            opened_by = first_citation_path.get(mapped_citation.obligation_id)
            
            # Citation path set for this obligation
            cited_paths = sorted({k.rsplit("#", 1)[0] for k in obligation.citations}) if obligation else []
            other_paths = [p for p in cited_paths if p != source["path"]]
            siblings = sorted(oid for oid in obligations_by_local_id.get(canonical, [])
                              if oid != mapped_citation.obligation_id)
            
            # Check for invalid alias target
            if alias_target and alias_target not in registry:
                errors.append(f"{canonical}: alias target {alias_target} is not a known obligation")
            
            # Bucket determination
            # 1. Unmapped: no obligation exists for the mapped ID
            if obligation is None:
                bucket = "unmapped"
            # 2. Existing mapping: explicit alias to a pre-existing obligation
            #    (siblings check is irrelevant for explicit aliases)
            elif alias_target:
                bucket = "existing_mappings"
            # 3. New obligation: this source is the only citation
            elif not other_paths and not siblings:
                bucket = "new_obligations"
            # 4. Partial overlap: shared obligation or local_id collision
            else:
                bucket = "partial_overlaps"
            
            counts[bucket] += 1
            task_info = {
                "canonical_id": canonical,
                "bucket": bucket,
                "obligation_id": mapped_citation.obligation_id,
                "alias": alias_target,
                "opened_by": opened_by,
                "plan": source["path"],
                "line": citation.line,
            }
            if canonical in reviewed:
                task_info["review"] = reviewed[canonical]
            tasks.append(task_info)
    
    # Check for duplicate canonical IDs
    duplicates = {cid: count for cid, count in seen_canonical.items() if count > 1}
    if duplicates:
        errors.append(f"canonical ids declared more than once: {sorted(duplicates)}")
    
    # All unmapped tasks are errors
    for task in tasks:
        if task["bucket"] == "unmapped":
            errors.append(f"{task['canonical_id']}: no obligation in ledger ({task['plan']}:{task['line']})")
    
    # Compute clean: no partial overlaps, no unmapped, exactly 178 canonical (R5), no errors
    canonical_count = len(tasks)
    clean = (
        counts["partial_overlaps"] == 0 and
        counts["unmapped"] == 0 and
        canonical_count == 178 and
        not duplicates and
        not errors
    )
    
    return {
        "schema": "cosmos.obligation-reconcile/1",
        "canonical_tasks": canonical_count,
        "existing_mappings": counts["existing_mappings"],
        "new_obligations": counts["new_obligations"],
        "partial_overlaps": counts["partial_overlaps"],
        "unmapped": sorted(t["canonical_id"] for t in tasks if t["bucket"] == "unmapped"),
        "clean": clean,
        "errors": errors,
    }


# --------------------------------------------------------------------------- closure


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", timeout=60)


def _work_unit_trailers(message: str) -> set[str]:
    units: set[str] = set()
    for value in TRAILER_RE.findall(message):
        units.update(part.strip() for part in re.split(r"[,\s]+", value) if part.strip())
    return units


def authorized_work_units(root: Path, obligation: Obligation) -> set[str]:
    """Work-Unit identities authorized to bind a receipt to ``obligation``.

    Derived deterministically from the governed source registry: the
    obligation's own ``local_id``, plus every canonical source id whose
    governed ``sources.json`` alias maps to exactly this obligation id (so
    ``OBL-PROGRAM-P2.4`` binds to ``Work-Unit: P2.4`` *or* ``Work-Unit:
    LC4.7`` while that authoritative alias exists). Nothing is persisted: no
    alias provenance is written into ledger events and no obligation is
    duplicated; removing or retargeting the governed alias removes the
    alternative identity on the next call.
    """
    units: set[str] = set()
    if obligation.local_id:
        units.add(obligation.local_id)
    for source in load_sources(root):
        for canonical, target in (source.get("aliases") or {}).items():
            if target == obligation.obligation_id:
                units.add(str(canonical))
    return units


# --------------------------------------------------------------------------- plan-before-code (LC0.4)

PLAN_TRAILER_RE = re.compile(r"^Plan:\s*(\S+)\s*$", re.IGNORECASE | re.MULTILINE)
# Documentation and governed registries keep the pre-existing commit policy
# (Work-Unit trailer presence); everything else is implementation and must
# satisfy plan-before-code. Paths are normalized first: git never stores
# "..", so a leading ".." can only be an effect path resolving outside the
# repository -- not a change to this repository's implementation (the adapter
# boundary owns those). An empty or unclassifiable path stays fail-closed
# implementation, and absolute paths fail closed into the binding requirement.
NON_IMPLEMENTATION_PREFIXES = ("docs/", "governance/", ".cosmos/", "spec/", "research/")


def is_implementation_path(path: str) -> bool:
    """LC0.4 classification: does this path change this repository's implementation?"""
    posix = str(path or "").replace("\\", "/")
    if not posix:
        return True  # fail-closed: unclassifiable target counts as implementation
    normalized = posixpath.normpath(posix)
    if normalized == ".." or normalized.startswith("../"):
        return False  # resolves outside the repository: adapter boundary, not plan-before-code
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return True  # absolute/unanchored: fail closed into the binding requirement
    if normalized.endswith(".md"):
        return False
    return not normalized.startswith(NON_IMPLEMENTATION_PREFIXES)


def plan_trailer(message: str) -> str | None:
    match = PLAN_TRAILER_RE.search(message or "")
    return match.group(1) if match else None


def plan_binding_violation(
    root: Path,
    *,
    message: str,
    changed_paths: Iterable[str],
    commit: str | None = None,
) -> str | None:
    """The one deterministic plan-before-code rule (LC0.4).

    Shared verbatim by the commit-msg and push gates in
    ``tools/cosmos_enforce.py`` and by the runtime
    ``AuthorizationGateway.authorize_effect`` (pre-effect boundary).

    Returns ``None`` when the change is documentation / governed
    non-implementation (the pre-existing Work-Unit-trailer policy owns those)
    or when the binding is fully satisfied; otherwise the first violation,
    fail-closed on any inability to verify.

    * ``commit=None`` validates staged/working state against ``HEAD``;
    * a commit id validates that commit's trailers and changed paths against
      its parent ``<commit>^``, so the plan must have been committed *before*
      the implementation change (plan-before-code, not plan-with-code).
    """
    paths = [str(p) for p in changed_paths]
    if not any(is_implementation_path(p) for p in paths):
        return None
    try:
        plan_id = plan_trailer(message or "")
        if not plan_id:
            return (
                "implementation change declares no active committed plan "
                "(missing 'Plan: <registered plan path>' trailer)"
            )
        sources = load_sources(root)
        source = next((s for s in sources if str(s.get("path")) == plan_id), None)
        if source is None:
            return (
                f"Plan: {plan_id} is not an active registered plan "
                f"(not in {SOURCES_RELATIVE.as_posix()}: never governed, excluded, or removed)"
            )
        ref = f"{commit}^" if commit else "HEAD"
        probe = _git(root, "cat-file", "-e", f"{ref}:{plan_id}")
        if probe.returncode != 0:
            return (
                f"Plan: {plan_id} is not committed at {ref} "
                "(plan-before-code requires an active committed plan before the change)"
            )
        units = sorted(_work_unit_trailers(message or ""))
        if not units:
            return "implementation change declares no work-unit ID (missing 'Work-Unit: <id>' trailer)"
        plan_namespace = str(source.get("namespace"))
        plan_aliases = {str(k): str(v) for k, v in (source.get("aliases") or {}).items()}
        other_aliases = {
            str(k): str(s.get("path"))
            for s in sources
            if str(s.get("path")) != plan_id
            for k in (s.get("aliases") or {})
        }
        registry = load_registry(root)
        for unit in units:
            if unit in plan_aliases:
                # The plan source's own governed alias is the cross-namespace
                # identity (same doctrine as authorized_work_units).
                target = plan_aliases[unit]
                obligation = registry.get(target)
                if obligation is None:
                    return f"Work-Unit: {unit} is stale (governed alias target {target} is absent from the ledger)"
            else:
                obligation = registry.get(unit)
                if obligation is None:
                    candidates = [o for o in registry.values() if o.local_id == unit]
                    obligation = next(
                        (o for o in candidates if o.namespace == plan_namespace),
                        candidates[0] if candidates else None,
                    )
                if obligation is None:
                    if unit in other_aliases:
                        return (
                            f"Work-Unit: {unit} is unrelated to Plan: {plan_id} "
                            f"(governed alias declared on {other_aliases[unit]}, not this plan)"
                        )
                    return (
                        f"Work-Unit: {unit} is stale or nonexistent "
                        "(no obligation in the ledger and no governed alias on this plan resolves it)"
                    )
                if obligation.namespace != plan_namespace:
                    return (
                        f"Work-Unit: {unit} is unrelated to Plan: {plan_id} "
                        f"(obligation namespace {obligation.namespace}, plan namespace {plan_namespace})"
                    )
            if obligation.state == CANCELLED:
                return f"Work-Unit: {unit} is not active (state CANCELLED)"
        return None
    except Exception as exc:  # fail-closed: inability to verify is a violation
        return f"plan binding could not be verified ({type(exc).__name__}: {exc}); fail-closed"


# --------------------------------------------------------------------------- LC0.5 convergence scope freeze

SCOPE_POLICY_SCHEMA = "cosmos.scope-freeze/1"
SCOPE_POLICY_RELATIVE = Path("governance") / "policy" / "scope-freeze.json"
SCOPE_DENIALS_RELATIVE = Path("governance") / "policy" / "scope-freeze-denials.jsonl"
SCOPE_RULE = "scope_freeze"
REPAIR_CONSTRAINTS = ("existing-paths-only",)
ATTESTED_RE = re.compile(r"^\**Status:?\**:?\s*\**ATTESTED\b", re.IGNORECASE | re.MULTILINE)
CHANGE_RECORD_TRAILER_RE = re.compile(r"^Change-Record:\s*(\S+)\s*$", re.IGNORECASE | re.MULTILINE)
REPAIR_EXCEPTION_TRAILER_RE = re.compile(r"^Repair-Exception:\s*(\S+)\s*$", re.IGNORECASE | re.MULTILINE)


def change_record_trailer(message: str) -> str | None:
    match = CHANGE_RECORD_TRAILER_RE.search(message or "")
    return match.group(1) if match else None


def repair_exception_trailer(message: str) -> str | None:
    match = REPAIR_EXCEPTION_TRAILER_RE.search(message or "")
    return match.group(1) if match else None


def scope_declared(message: str) -> dict[str, Any]:
    message = message or ""
    return {
        "plan": plan_trailer(message),
        "work_units": sorted(_work_unit_trailers(message)),
        "change_record": change_record_trailer(message),
        "repair_exception": repair_exception_trailer(message),
    }


def load_scope_policy(root: Path) -> dict[str, Any]:
    """Load and validate the governed scope-freeze policy (fail-closed).

    The policy is a governed file in the ``governance/policy/`` tradition
    (weakening it is Class D, EXECUTION-PROTOCOL §11): it declares the
    programme plan set the freeze protects and the repair exceptions already
    recognized by programme policy.
    """
    path = root / SCOPE_POLICY_RELATIVE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ObligationError(
            f"scope-freeze policy {SCOPE_POLICY_RELATIVE.as_posix()} is missing or unreadable"
        ) from exc
    if not isinstance(data, dict) or data.get("schema") != SCOPE_POLICY_SCHEMA:
        raise ObligationError(
            f"scope-freeze policy {SCOPE_POLICY_RELATIVE.as_posix()} has the wrong schema "
            f"(expected {SCOPE_POLICY_SCHEMA})"
        )
    freeze = data.get("freeze")
    if not isinstance(freeze, dict) or not isinstance(freeze.get("active"), bool):
        raise ObligationError("scope-freeze policy needs freeze.active (true|false)")
    plans = data.get("programme_plans")
    if not isinstance(plans, list) or not plans or not all(isinstance(p, str) and p for p in plans):
        raise ObligationError("scope-freeze policy programme_plans must be a non-empty list of plan paths")
    exceptions = data.get("repair_exceptions", [])
    if not isinstance(exceptions, list):
        raise ObligationError("scope-freeze policy repair_exceptions must be a list")
    for entry in exceptions:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry.get("id"):
            raise ObligationError("scope-freeze policy repair exception entries need an id")
        if entry.get("constraint") not in REPAIR_CONSTRAINTS:
            raise ObligationError(
                f"scope-freeze policy repair exception {entry.get('id')!r} has an unknown constraint "
                f"{entry.get('constraint')!r} (recognized: {', '.join(REPAIR_CONSTRAINTS)})"
            )
    return data


def change_record_violation(root: Path, rel_ref: str, *, ref: str, must_name: Iterable[str]) -> str | None:
    """LC0.5 exemption A: an attested operator change record.

    Enforces exactly the attestation doctrine the registry's ``cancel()``
    already enforces for ``governance/decisions/*.md`` records — in-project
    record path, committed (here: committed *before* the change it
    authorizes), marked ``Status: ATTESTED``, and naming the work it
    authorizes — so there is one attestation mechanism, not two.
    """
    rel = Path(rel_ref)
    if rel.is_absolute() or ".." in rel.parts or rel.parts[:2] != ("governance", "decisions") or rel.suffix != ".md":
        return "not a governance/decisions/*.md record inside the project"
    probe = _git(root, "cat-file", "-e", f"{ref}:{rel.as_posix()}")
    if probe.returncode != 0:
        return f"not committed at {ref} (an operator change record must exist before the change it authorizes)"
    if ref == "HEAD" and _git(root, "diff", "--quiet", "HEAD", "--", rel.as_posix()).returncode != 0:
        return "has uncommitted changes"
    text_proc = _git(root, "show", f"{ref}:{rel.as_posix()}")
    if text_proc.returncode != 0:
        return "could not be read; fail-closed"
    if not ATTESTED_RE.search(text_proc.stdout):
        return "not marked Status: ATTESTED"
    missing = sorted(n for n in must_name if n not in text_proc.stdout)
    if missing:
        return f"does not name {', '.join(missing)} (the record must name the work it authorizes)"
    return None


def scope_binding_violation(
    root: Path,
    *,
    message: str,
    changed_paths: Iterable[str],
    commit: str | None = None,
) -> str | None:
    """The one deterministic convergence scope-freeze rule (LC0.5).

    Shared verbatim by the commit-msg and push gates in
    ``tools/cosmos_enforce.py`` and by the runtime
    ``AuthorizationGateway.authorize_effect`` (pre-effect boundary), beside —
    never instead of — the LC0.4 plan-before-code rule.

    An implementation change is in scope only when it is Launch-Convergence
    programme work (its ``Plan:`` binds to a programme plan) or it is linked
    to either an attested operator change record (``Change-Record:``) or an
    allowed repair exception already recognized by programme policy
    (``Repair-Exception:``). Documentation/research activity is not feature
    implementation and keeps the pre-existing policy. Fail-closed on any
    inability to verify. ``commit=None`` validates staged/working state
    against ``HEAD``; a commit id validates against its parent
    ``<commit>^`` so authorization must predate the change.
    """
    paths = [str(p) for p in changed_paths]
    impl = [p for p in paths if is_implementation_path(p)]
    if not impl:
        return None
    try:
        policy = load_scope_policy(root)
        if not policy["freeze"]["active"]:
            return None
        message = message or ""
        ref = f"{commit}^" if commit else "HEAD"
        units = sorted(_work_unit_trailers(message))
        record_ref = change_record_trailer(message)
        if record_ref:
            if not units:
                return (
                    f"'Change-Record: {record_ref}' cannot authorize scope: the change declares "
                    "no 'Work-Unit:' trailer for the record to name"
                )
            reason = change_record_violation(root, record_ref, ref=ref, must_name=units)
            if reason:
                return f"'Change-Record: {record_ref}' is not an attested operator change record: {reason}"
            return None
        repair_ref = repair_exception_trailer(message)
        if repair_ref:
            entry = next((e for e in policy["repair_exceptions"] if e.get("id") == repair_ref), None)
            if entry is None:
                return (
                    f"'Repair-Exception: {repair_ref}' is not an allowed repair exception "
                    "(not recognized by the scope-freeze policy)"
                )
            if not entry.get("active", False):
                return f"'Repair-Exception: {repair_ref}' is not active in the scope-freeze policy"
            if entry.get("constraint") == "existing-paths-only":
                new_files = sorted(
                    p for p in impl if _git(root, "cat-file", "-e", f"{ref}:{p}").returncode != 0
                )
                if new_files:
                    return (
                        f"'Repair-Exception: {repair_ref}' does not cover this change "
                        f"(constraint existing-paths-only: new implementation file(s) {', '.join(new_files)})"
                    )
            return None
        plan_id = plan_trailer(message)
        if plan_id and plan_id in [str(p) for p in policy["programme_plans"]]:
            return None
        bound = f"Plan: {plan_id}" if plan_id else "no Plan: trailer"
        return (
            "implementation change is outside the convergence scope freeze "
            f"(declared {bound}; not a Launch-Convergence programme plan binding, "
            "no attested operator change record and no recognized repair exception)"
        )
    except Exception as exc:  # fail-closed: inability to verify is a violation
        return f"scope freeze could not be verified ({type(exc).__name__}: {exc}); fail-closed"


def record_scope_denial(
    root: Path,
    *,
    boundary: str,
    attempted: dict[str, Any],
    declared: dict[str, Any],
    violation: str,
    commit: str | None = None,
) -> bool:
    """LC0.5 durable evidence: a blocked attempt must be recorded with what
    was attempted, why it was outside scope, and which rule denied it.

    Appends to the tracked, append-only journal
    ``governance/policy/scope-freeze-denials.jsonl`` (``.cosmos/`` is
    doctrine-labeled local state, "not durable record"). Blocking never
    depends on the journal: a failed write is reported by the caller.
    """
    entry = {
        "schema": "cosmos.scope-freeze-denial/1",
        "ts": _utc_now(),
        "rule": SCOPE_RULE,
        "boundary": boundary,
        "commit": commit,
        "attempted": attempted,
        "declared": declared,
        "violation": violation,
    }
    try:
        path = root / SCOPE_DENIALS_RELATIVE
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        return True
    except OSError:
        return False


# --------------------------------------------------------------------------- LC0.6 one active wave

LC_WAVE_RE = re.compile(r"^LC(\d+)\.")
WAVE_RESOLVED_STATES = (CERTIFIED, CANCELLED)


def wave_index(local_id: str | None) -> int | None:
    """The wave number encoded in a Launch-Convergence work-unit id (``LC0.6`` -> 0)."""
    match = LC_WAVE_RE.match(local_id or "")
    return int(match.group(1)) if match else None


def derive_waves(root: Path) -> dict[str, Any]:
    """LC0.6: derive the single active wave from durable obligation state.

    Reads the obligation registry (the durable ledger) and the governed alias
    map (so an aliased task such as ``LC4.7 -> OBL-PROGRAM-P2.4`` is counted
    exactly once under its canonical wave, resolving to its target obligation's
    state) — never prose, a tracker file, a marker, or an agent-selected value.
    The active wave is the lowest wave that still has an unresolved obligation
    (not CERTIFIED and not CANCELLED). Nothing is persisted: there is no
    separate mutable "current wave" source; this is a pure function of the
    obligation spine.
    """
    registry = load_registry(root)
    tasks: dict[str, tuple[int, str]] = {}  # canonical task id -> (wave index, state)

    def note(task_id: str, index: int, state: str) -> None:
        tasks.setdefault(task_id, (index, state))

    # 1. Wave tasks present in the durable ledger (LAUNCH work-units with LC ids).
    for obligation in registry.values():
        if obligation.namespace != "LAUNCH" or obligation.kind != "work-unit":
            continue
        index = wave_index(obligation.local_id)
        if index is None:
            continue
        note(obligation.local_id, index, obligation.state)

    # 2. Aliased canonical wave tasks (their state lives in the alias target).
    #    Counted exactly once: an alias never creates a duplicate wave state.
    for source in load_sources(root):
        for canonical, target in (source.get("aliases") or {}).items():
            index = wave_index(str(canonical))
            if index is None or str(canonical) in tasks:
                continue
            obligation = registry.get(str(target))
            state = obligation.state if obligation is not None else "UNRESOLVED"
            note(str(canonical), index, state)

    waves: dict[int, dict[str, Any]] = {}
    for task_id, (index, state) in tasks.items():
        resolved = state in WAVE_RESOLVED_STATES
        wave = waves.setdefault(index, {"wave": f"LC{index}", "total": 0, "resolved": 0, "unresolved": []})
        wave["total"] += 1
        if resolved:
            wave["resolved"] += 1
        else:
            wave["unresolved"].append(task_id)
    for wave in waves.values():
        wave["unresolved"].sort()
    active_index = min((i for i, w in waves.items() if w["unresolved"]), default=None)
    return {
        "schema": "cosmos.wave-derivation/1",
        "active_wave": f"LC{active_index}" if active_index is not None else None,
        "active_index": active_index,
        "waves": {str(k): v for k, v in sorted(waves.items())},
    }


def active_wave(root: Path) -> str | None:
    """LC0.6: the one deterministic answer to "what wave is active?", derived
    from durable obligation state (never prose, branch names, or chat state)."""
    return derive_waves(root)["active_wave"]


def wave_binding_violation(
    root: Path,
    *,
    message: str,
    changed_paths: Iterable[str],
    commit: str | None = None,
) -> str | None:
    """The one deterministic one-active-wave rule (LC0.6).

    Shared verbatim by the commit-msg and push gates in ``tools/cosmos_enforce.py``
    and by the runtime ``AuthorizationGateway.authorize_effect`` (activation
    boundary), beside — never instead of — the LC0.4 plan-before-code and LC0.5
    scope-freeze rules. An implementation change may not activate a later wave
    while the derived active wave's launch obligations remain unresolved.

    Documentation / governed non-implementation changes and changes that declare
    no work-unit are not wave activations (the plan rule owns "no work-unit");
    a work-unit that does not name an LC wave (e.g. a cross-programme id) is not
    a wave activation either. Fail-closed on any inability to verify.
    """
    paths = [str(p) for p in changed_paths]
    if not any(is_implementation_path(p) for p in paths):
        return None
    try:
        wave_units = sorted(
            (u, wave_index(u)) for u in _work_unit_trailers(message or "")
        )
        wave_units = [(u, i) for u, i in wave_units if i is not None]
        if not wave_units:
            return None  # not a wave activation (plan rule owns "no work-unit")
        derived = derive_waves(root)
        active_index = derived["active_index"]
        if active_index is None:
            return None  # nothing unresolved anywhere: no earlier wave to protect
        for unit, index in wave_units:
            if index > active_index:
                unresolved = derived["waves"][str(active_index)]["unresolved"]
                preview = ", ".join(unresolved[:4])
                if len(unresolved) > 4:
                    preview += "…"
                return (
                    f"attempted LC{index} activation while {derived['active_wave']} is open "
                    f"(Work-Unit: {unit}); unresolved obligations prevent advancement"
                    + (f": {preview}" if preview else "")
                )
        return None
    except Exception as exc:  # fail-closed: inability to verify is a violation
        return f"active wave could not be verified ({type(exc).__name__}: {exc}); fail-closed"


# ---------------------------------------------- live attestation gate (LC1.10–LC1.13)


def _deny(reason: str) -> ObligationError:
    """The ONE denial shape of the Live Certification Kernel (LC1.13)."""
    return ObligationError(f"CERTIFICATION DENIED: {reason}")


def _import_kernel(name: str) -> Any:
    """Lazy import of a Live Certification Kernel dependency.

    Fail-closed by construction (LC1.13): any import failure yields ``None``
    and the caller MUST deny — an unavailable kernel can only ever deny,
    never grant a live PASS.
    """
    import importlib

    try:
        return importlib.import_module(name)
    except Exception:  # noqa: BLE001 — any import failure is a denial, never a bypass
        return None


def _bound_changed_paths(root: Path, bound: Iterable[str]) -> list[str] | None:
    """LC1.13 classification input: every file changed by the work-unit
    commits a receipt binds. ``None`` means unclassifiable (fail-closed).
    ``-m`` unions a merge commit's per-parent diffs, so a merge never reads
    as an empty change surface.
    """
    changed: set[str] = set()
    for sha in bound:
        proc = _git(root, "diff-tree", "-r", "--root", "-m", "--name-only", "--no-commit-id", sha)
        if proc.returncode != 0:
            return None
        for line in proc.stdout.splitlines():
            path = line.strip()
            if path:
                changed.add(path)
    return sorted(changed)


def _classify_certification(root: Path, bound: Iterable[str], capability_id: str | None) -> str:
    """LC1.10/LC1.13: the ONE work-kind decision of the certification path.

    Consumes K1's ``classify_work_kind`` defensively. When the classifier is
    unavailable, capability/operational claims are DENIED, while purely
    artifact/documentation claims keep their pre-LC1.13 semantics; anything
    not provably artifact/documentation fails closed. The classifier's
    verdict is authoritative when present — a competing local model must
    never override it.
    """
    changed = _bound_changed_paths(root, bound)
    if changed is None:
        raise _deny("work-kind unclassifiable: bound commit changes could not be read (fail-closed)")
    if not changed:
        raise _deny("work-kind unclassifiable: bound commits introduce no change surface (fail-closed)")
    levels = _import_kernel("tools.cosmos_levels_of_done")
    classify = getattr(levels, "classify_work_kind", None) if levels is not None else None
    if callable(classify):
        try:
            kind = classify(changed_paths=changed, capability_id=capability_id)
        except Exception as exc:  # noqa: BLE001 — classifier failure is a denial
            raise _deny(f"work-kind classification failed ({type(exc).__name__}: {exc}); fail-closed") from exc
        if kind == "artifact":
            return "artifact"
        if kind == "operational":
            return "operational"
        raise _deny(f"work-kind classifier returned {kind!r}; expected 'artifact' or 'operational' (fail-closed)")
    if capability_id:
        raise _deny(f"capability claim {capability_id!r} denied: work-kind classifier unavailable (fail-closed)")
    if all(not is_implementation_path(path) for path in changed):
        return "artifact"
    raise _deny(
        "operational/capability claim denied: work-kind classifier unavailable "
        "and the change surface is not purely documentation (fail-closed)"
    )


def _load_live_attestation(root: Path, obligation_id: str) -> dict[str, Any]:
    """Read the one governed attestation location (LC1.12/LC1.13)."""
    path = root / ATTESTATIONS_RELATIVE / f"{obligation_id}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise _deny(
            f"live attestation missing for {obligation_id} "
            f"(expected {path.relative_to(root).as_posix()})"
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise _deny(f"live attestation unreadable for {obligation_id} ({type(exc).__name__})") from exc
    if not isinstance(raw, dict):
        raise _deny(f"live attestation for {obligation_id} is not a JSON object")
    return raw


def _attestation_field(attestation: dict[str, Any], names: Iterable[str]) -> Any:
    """First present-and-not-None value among the accepted field aliases."""
    for name in names:
        value = attestation.get(name)
        if value is not None:
            return value
    return None


_POSITIVE_VERDICTS = frozenset({
    "PASS", "PASSED", "OK", "PROVEN", "TRUE", "YES", "LIVE", "WORKING",
    "VERIFIED", "SUPPORTED", "ACTIVATED",
})
_NEGATIVE_VERDICTS = frozenset({
    "FAIL", "FAILED", "DENIED", "ERROR", "STALE", "FALSE", "NO", "UNSUPPORTED",
    "UNKNOWN", "NOT_LIVE", "NONE", "PENDING", "MISSING", "MISSING_EVIDENCE",
})


def _proof_declared(value: Any) -> bool:
    """Is a proof artifact present and not explicitly negative? (fail-closed)"""
    if value is True:
        return True
    if value is False or value is None:
        return False
    if isinstance(value, str):
        text = value.strip().upper()
        return bool(text) and text not in _NEGATIVE_VERDICTS
    if isinstance(value, dict):
        if not value:
            return False
        for key in ("proven", "verified", "ok", "success", "live", "supported"):
            if value.get(key) is False:
                return False
        for key in ("status", "result", "verdict", "outcome"):
            if key in value and str(value[key]).strip().upper() in _NEGATIVE_VERDICTS:
                return False
        return True
    if isinstance(value, (list, tuple, set)):
        return len(value) > 0 and all(_proof_declared(item) for item in value)
    return bool(value)


def _auto_trigger_declaration(attestation: dict[str, Any]) -> tuple[bool | None, Any]:
    """LC1.15 (F2): read K2's auto-trigger dialect from a signed attestation.

    Returns ``(declared_required, proof)``:

    * ``declared_required`` — the signer's claim: from the K2 nested
      ``auto_trigger.required`` (or the legacy top-level
      ``auto_trigger_required`` alias). Any explicit value other than
      ``True`` counts as a "not required" claim (fail-closed, malformed
      included); ``None`` means the attestation makes no claim at all.
    * ``proof`` — the first non-null candidate among the legacy top-level
      aliases (``auto_trigger_proof`` / ``auto_trigger_evidence``) and the K2
      nested ``auto_trigger.proof``, with declaration envelopes
      (``{required, proof}`` / ``{required}``) unwrapped away — the envelope
      itself is never treated as proof content.

    The K1 contract (``completion_requirements``), not this self-declaration,
    decides whether proof is REQUIRED at all — see ``_enforce_live_proof``
    step 7.
    """
    claims: list[bool] = []
    nested = attestation.get("auto_trigger")
    if isinstance(nested, dict) and "required" in nested:
        claims.append(nested.get("required") is True)
    if "auto_trigger_required" in attestation:
        claims.append(attestation.get("auto_trigger_required") is True)
    declared = None
    if claims:
        declared = all(claims)
    candidates: list[Any] = []
    for key in ("auto_trigger_proof", "auto_trigger_evidence"):
        if key in attestation:
            candidates.append(attestation.get(key))
    if isinstance(nested, dict) and "proof" in nested:
        candidates.append(nested.get("proof"))
    proof = next((candidate for candidate in candidates if candidate is not None), None)
    return declared, _unwrap_declaration(proof)


def _unwrap_declaration(value: Any) -> Any:
    """Unwrap ``{required, proof}``/``{required}`` envelopes to the proof value.

    An envelope (or an empty object) is a declaration, not proof content:
    ``{required: false, proof: null}`` and ``{required: true}`` both unwrap to
    ``None``. Real proof objects (trigger/evidence/observed_at, status, ...)
    are left untouched.
    """
    depth = 0
    while isinstance(value, dict) and set(value) <= {"required", "proof"} and depth < 8:
        value = value.get("proof") if "proof" in value else None
        depth += 1
    return value


def _auto_trigger_proof_content(proof: Any) -> bool:
    """LC1.15 (F2): is this ACTUAL proof content? (non-null, non-empty, evidence-consistent)

    The value must survive ``_proof_declared`` (fail-closed negative-marker
    logic) and, when it is an object, carry at least one content field beyond
    the declaration keys — a dict that only restates ``required``/``proof``
    (or is empty) is a claim, not a proof.
    """
    if not _proof_declared(proof):
        return False
    if isinstance(proof, dict):
        return any(key not in ("required", "proof") for key in proof)
    return True


def _member_proven(value: Any) -> bool:
    """Is one support-scope member proven live? (strict, fail-closed)

    A member counts as proven only with an explicit positive verdict: ``True``,
    a non-empty verdict string outside the negative set, or an evidence object
    carrying a positive verdict and no explicit negative one. A bare member
    name without evidence is NOT proven.
    """
    if value is True:
        return True
    if value is False or value is None:
        return False
    if isinstance(value, str):
        text = value.strip().upper()
        return bool(text) and text not in _NEGATIVE_VERDICTS
    if isinstance(value, dict):
        if not value:
            return False
        positive = False
        for key in ("proven", "verified", "ok", "success", "live", "supported", "activated"):
            if key in value:
                if value[key] is False:
                    return False
                if value[key] is True:
                    positive = True
        for key in ("status", "result", "verdict", "outcome", "state"):
            if key in value:
                text = str(value[key]).strip().upper()
                if value[key] is False or text in _NEGATIVE_VERDICTS:
                    return False
                if text in _POSITIVE_VERDICTS:
                    positive = True
        return positive
    return False


def _scope_map(value: Any) -> dict[str, Any] | None:
    """Normalize attestation support-scope evidence to ``{member: evidence}``.

    ``None`` means malformed (fail-closed). ``{}`` means no scope recorded.
    """
    if value is None:
        return {}
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        out: dict[str, Any] = {}
        for item in value:
            if isinstance(item, str):
                out.setdefault(item, None)  # bare member name: not proven
            elif isinstance(item, dict):
                name = None
                for key in ("member", "host", "id", "name", "adapter", "target", "member_id"):
                    if item.get(key):
                        name = str(item[key])
                        break
                if name is None:
                    return None
                out[name] = item
            else:
                return None
        return out
    return None


def _parse_utc_timestamp(value: Any) -> datetime | None:
    """LC1.15 (F4): parse an ISO-8601 timestamp to an ordered UTC moment.

    Naive or unparseable values return ``None`` — they cannot be safely
    ordered against ledger event times (callers fail closed on ``None``).
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# LC1.13 / DEC-2026-0929-01 §1 (operator: "PROCEED WITH A") — the attested
# terminal-proof path for ADAPTER support-scope members.
#
# Rule 8's per-member verdict ("scope proven") for a member of the canonical
# 57-adapter scope is satisfied by EITHER of two paths, member by member:
#
#   1. genuine host-consumption proof in the live attestation, exactly as
#      before (``_member_proven``), OR
#   2. a valid execution-grade terminal-proof artifact under
#      ``docs/verification/evidence/2026-09-27-lc1-reopen/terminal-proofs/``
#      whose validated row names THIS EXACT adapter with a qualifying
#      execution classification (``EXECUTION_TERMINAL`` or
#      ``EXECUTION_CONSUMED``).
#
# This amends ONLY the support-scope member rule; every other condition of
# gate 8 (and gates 1-7, 9) is unchanged. It is member-specific and
# fail-closed on every axis:
#
# * **No artifact = fail.** Nothing else can stand in: an adapter family
#   verdict, a renderer result, configuration presence, static/documentary
#   evidence, or an operator decision WITHOUT the required artifact never
#   satisfies this rule.
# * **Invalid/stale artifact = fail.** The file must parse, carry the
#   ``cosmos.adapter-terminal-proof/1`` schema, quote DEC-2026-0929-01 §1's
#   proof bar verbatim, name the master plan and an adapter terminal-proof
#   work unit (LC1.25-LC1.31), be timestamped no earlier than the decision it
#   executes (2026-09-29), and be committed and unmodified at HEAD (the same
#   standard as the K2 trust anchor: hand-edited or uncommitted evidence
#   cannot authenticate).
# * **Wrong adapter identity = fail.** The row's identity must equal the
#   member being gated, and the row's ``gap_reason`` must be consistent with
#   that adapter's canonical gap in the LC1.34 eligibility recensus (verbatim
#   equality for the 16 execution rows; the three A7 rows retain the canonical
#   opening clause of their elaborated gap) — a gap copied from a different
#   adapter never passes.
# * **Missing execution/digest evidence = fail.** The row must carry executed
#   host runs, an observed outcome, and embedded digest(s); every embedded
#   file digest that resolves to an unambiguous repository path is re-hashed
#   and must match (a mismatch disqualifies the whole artifact).
# * **``OPEN_AUTH_BLOCKED`` = never scope-proven via this path.** Those members
#   stay open unless genuine host-consumption proof arrives (path 1); the
#   operator did not authorize them as scope-proven.
#
# Non-adapter members never consult this path at all.
# ---------------------------------------------------------------------------

TERMINAL_PROOFS_RELATIVE = Path("docs/verification/evidence/2026-09-27-lc1-reopen/terminal-proofs")
ADAPTER_GAP_RECENSUS_RELATIVE = Path(
    "docs/verification/evidence/2026-09-27-lc1-reopen/lc134-eligibility-recensus.json"
)
TERMINAL_PROOF_SCHEMA = "cosmos.adapter-terminal-proof/1"
TERMINAL_PROOF_PLAN = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
# The adapter terminal-proof work units (LC1.25-LC1.31, A1/A5/A6/A7 family
# assignments under DEC-2026-0929-01 §1).
TERMINAL_PROOF_WORK_UNITS: frozenset[str] = frozenset(
    {"LC1.25", "LC1.26", "LC1.27", "LC1.28", "LC1.29", "LC1.30", "LC1.31"}
)
# DEC-2026-0929-01 was recorded 2026-09-29: an artifact generated earlier
# cannot have been produced under that ruling (stale => fail).
TERMINAL_PROOF_DECISION_AT = "2026-09-29T00:00:00+00:00"
# DEC-2026-0929-01 §1's proof bar, quoted verbatim: an artifact that does not
# carry exactly this bar is not executing this ruling.
TERMINAL_PROOF_PROOF_BAR = (
    "For a row to close, the proof must be execution-derived from the real/native host or an "
    "appropriate controlled compatibility environment and must establish actual consumption/binding "
    "behavior. Renderer success, configuration presence, static inspection, or documentary inference "
    "alone are insufficient."
)
_TERMINAL_QUALIFYING_CLASSIFICATIONS = frozenset({"EXECUTION_TERMINAL", "EXECUTION_CONSUMED"})
_TERMINAL_ROW_ID_KEYS = ("adapter", "id", "adapter_id", "row")
_TERMINAL_DIGEST_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_TERMINAL_RESOLVABLE_DIGEST_RE = re.compile(r"^(?:sha256:)?[0-9a-f]{64}$")


def _terminal_normalize(value: Any) -> str:
    """Whitespace-collapsed text for verbatim comparisons (proof bar, gaps)."""
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _terminal_words(value: Any) -> list[str]:
    """Lowercased alphanumeric word sequence (gap-consistency comparison)."""
    return re.sub(r"[^a-z0-9]+", " ", str(value).lower()).split()


def _terminal_committed_clean(root: Path, rel: Path) -> bool:
    """Is this evidence file committed at HEAD and unmodified in the work tree?

    Mirrors the K2 trust-anchor standard (``_anchor_trust_reason``): a
    hand-edited, untracked or locally modified file cannot authenticate.
    Any git failure answers ``False`` (fail-closed: never established).
    """
    posix = rel.as_posix()
    try:
        tracked = _git(root, "ls-files", "--error-unmatch", "--", posix)
        if tracked.returncode != 0:
            return False
        clean = _git(root, "diff", "--quiet", "HEAD", "--", posix)
    except (OSError, subprocess.SubprocessError):
        return False
    return clean.returncode == 0


def _terminal_consistency_gaps(root: Path) -> dict[str, str] | None:
    """Canonical per-adapter ``gap_reason`` from the LC1.34 eligibility recensus.

    ``None`` means the consistency source is unavailable or uncommitted (the
    caller then grants nothing: terminal proof is fail-closed on identity
    consistency).
    """
    path = root / ADAPTER_GAP_RECENSUS_RELATIVE
    if not path.is_file() or not _terminal_committed_clean(root, ADAPTER_GAP_RECENSUS_RELATIVE):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    rows = data.get("adapter_dim6_rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    gaps: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        identifier, gap = row.get("id"), row.get("gap_reason")
        if isinstance(identifier, str) and isinstance(gap, str) and gap.strip():
            gaps[identifier.strip()] = gap
    return gaps or None


def _terminal_gap_consistent(gap: Any, canonical: str | None) -> bool:
    """Does the row's gap_reason belong to THIS adapter? (identity consistency)

    Byte-identical (modulo whitespace) is the normal case — 16 of the 19 rows
    copy the recensus gap verbatim. The three A7 rows elaborate it, so an
    expanded gap also counts when it retains the canonical gap's opening
    clause (its first four normalized words as a contiguous run): a gap copied
    from a different adapter has a different opening and fails.
    """
    if not isinstance(gap, str) or not gap.strip():
        return False
    if not isinstance(canonical, str) or not canonical.strip():
        return False
    if _terminal_normalize(gap).lower() == _terminal_normalize(canonical).lower():
        return True
    opening = _terminal_words(canonical)[:4]
    if not opening:
        return False
    words = _terminal_words(gap)
    return any(words[i:i + len(opening)] == opening for i in range(len(words) - len(opening) + 1))


def _terminal_row_id(row: Any) -> str | None:
    """The row's adapter identity (the id keys differ per producer file)."""
    if not isinstance(row, dict):
        return None
    for key in _TERMINAL_ROW_ID_KEYS:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _terminal_execution_record(value: Any) -> bool:
    """Is this dict a recorded execution (a command that actually ran)?"""
    if not isinstance(value, dict) or not value:
        return False
    if isinstance(value.get("commands_run"), int) and value["commands_run"] > 0:
        return True
    if value.get("command") or value.get("argv"):
        return True
    return bool(value.get("key_observations"))


def _terminal_row_executed(row: dict) -> bool:
    """Execution-derived evidence: recorded host runs, not prose."""
    for key in ("executions", "executed"):
        value = row.get(key)
        if isinstance(value, list) and value:
            return True
        if _terminal_execution_record(value):
            return True
    return _terminal_execution_record(row.get("execution"))


def _terminal_row_outcome(row: dict) -> bool:
    """The row records what the execution actually observed."""
    for key in ("observed_outcome", "verdict_rationale"):
        value = row.get(key)
        if isinstance(value, dict) and value:
            return True
        if isinstance(value, str) and value.strip():
            return True
    return False


def _terminal_row_digest(row: dict) -> bool:
    """At least one embedded SHA-256 digest (receipt/doorway/run fingerprint)."""
    try:
        blob = json.dumps(row, ensure_ascii=False)
    except (TypeError, ValueError):
        return False
    return _TERMINAL_DIGEST_RE.search(blob) is not None


def _terminal_resolve_repo_file(root: Path, candidate: str) -> Path | None:
    """Resolve an embedded file digest's path *inside this repository*.

    Only unambiguous repository paths qualify: an absolute path inside the
    root, or a relative path carrying a directory separator. Bare basenames
    (``CODEX.md``) are deliberately not resolved — they name temp-fixture
    doorways embedded as provenance, and resolving them against the checkout
    would compare unrelated files. Unresolved candidates are presence-checked
    only (their digest is embedded); resolved ones must re-hash exactly.
    """
    text = str(candidate).strip().replace("\\", "/")
    if not text:
        return None
    base = root.resolve()
    path = Path(candidate)
    if path.is_absolute():
        try:
            resolved = path.resolve()
        except OSError:
            return None
    elif "/" in text and not Path(text).parts[0] == "..":
        resolved = (base / text).resolve()
    else:
        return None
    try:
        resolved.relative_to(base)
    except (ValueError, OSError):
        return None
    return resolved if resolved.is_file() else None


def _terminal_digest_defect(root: Path, artifact: dict) -> str | None:
    """Re-hash every embedded file digest that resolves to this repository.

    Returns the defect reason (a recorded digest that no longer matches = the
    artifact is tampered/stale) or ``None`` when every resolvable digest
    re-hashes exactly.
    """
    found: list[tuple[str, str]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            digest = next(
                (str(node[key])[-64:] for key in ("sha256", "digest")
                 if isinstance(node.get(key), str) and _TERMINAL_RESOLVABLE_DIGEST_RE.match(str(node[key]))),
                None,
            )
            if digest is not None:
                for key in ("file", "path", "relative", "relative_path"):
                    if isinstance(node.get(key), str):
                        found.append((node[key], digest))
                        break
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(artifact)
    for candidate, recorded in found:
        target = _terminal_resolve_repo_file(root, candidate)
        if target is None:
            continue  # temp-fixture provenance: not re-hashable here
        try:
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError as exc:
            return f"embedded file digest for {candidate!r} could not be re-hashed ({type(exc).__name__})"
        if actual != recorded:
            return (
                f"embedded file digest mismatch for {candidate!r} "
                f"(recorded {recorded[:12]}…, observed {actual[:12]}…)"
            )
    return None


def _terminal_artifact_defect(artifact: Any) -> str | None:
    """Artifact-level validity under DEC-2026-0929-01 §1; ``None`` = valid."""
    if not isinstance(artifact, dict):
        return "artifact is not a JSON object"
    if artifact.get("schema") != TERMINAL_PROOF_SCHEMA:
        return f"unexpected schema {artifact.get('schema')!r} (expected {TERMINAL_PROOF_SCHEMA!r})"
    bar = artifact.get("proof_bar") or artifact.get("operator_proof_bar")
    if not isinstance(bar, str) or _terminal_normalize(bar) != _terminal_normalize(TERMINAL_PROOF_PROOF_BAR):
        return "proof bar does not match DEC-2026-0929-01 §1 verbatim"
    if artifact.get("plan") != TERMINAL_PROOF_PLAN:
        return f"does not name the master plan {TERMINAL_PROOF_PLAN!r}"
    work_unit = str(artifact.get("work_unit") or "").strip()
    if work_unit not in TERMINAL_PROOF_WORK_UNITS:
        return f"work unit {work_unit!r} is not an adapter terminal-proof unit (LC1.25–LC1.31)"
    generated = _parse_utc_timestamp(artifact.get("generated_at"))
    decision_at = _parse_utc_timestamp(TERMINAL_PROOF_DECISION_AT)
    if generated is None:
        return "generated_at is missing or not a timezone-qualified ISO-8601 timestamp (stale/invalid)"
    if decision_at is not None and generated < decision_at:
        return f"generated_at {artifact.get('generated_at')!r} predates DEC-2026-0929-01 (stale)"
    if not isinstance(artifact.get("rows"), list):
        return "artifact carries no rows list"
    return None


def _terminal_row_qualifies(row: Any, member: str, gaps: dict[str, str]) -> bool:
    """Per-member row validation: qualifying, executed, digested, consistent."""
    if not isinstance(row, dict) or _terminal_row_id(row) != member:
        return False  # wrong adapter identity in this row
    classification = str(row.get("classification") or "").strip().upper()
    if classification not in _TERMINAL_QUALIFYING_CLASSIFICATIONS:
        # OPEN_AUTH_BLOCKED and every renderer/config/static/documentary
        # classification never satisfies scope proven (DEC-2026-0929-01 §1).
        return False
    if not _terminal_row_executed(row):
        return False  # no execution record: not execution-derived
    if not _terminal_row_outcome(row):
        return False  # no observed outcome: nothing execution-derived was recorded
    if not _terminal_row_digest(row):
        return False  # no embedded digest: nothing to re-hash or bind
    gap = row.get("gap_reason")
    if gap is None:
        gap = row.get("gap_reason_retained")
    return _terminal_gap_consistent(gap, gaps.get(member))


def _terminal_proven_members(root: Path, allowed: Iterable[str]) -> set[str]:
    """Adapter members whose committed terminal-proof artifact validates.

    Returns the subset of ``allowed`` (the canonical adapter scope) proven by
    path 2 above. Everything that fails any check contributes nothing — a
    missing directory, an unparseable file, an invalid or stale artifact, an
    uncommitted/locally modified artifact, an inconsistent row, or an
    ``OPEN_AUTH_BLOCKED`` row all leave the member unproven (it then needs
    genuine host-consumption proof, or the gate denies).
    """
    allowed_set = {str(member) for member in allowed}
    if not allowed_set:
        return set()
    directory = root / TERMINAL_PROOFS_RELATIVE
    if not directory.is_dir():
        return set()
    gaps = _terminal_consistency_gaps(root)
    if gaps is None:
        return set()  # identity-consistency source unavailable: fail closed
    try:
        artifacts = sorted(
            entry for entry in directory.iterdir() if entry.is_file() and entry.suffix == ".json"
        )
    except OSError:
        return set()
    proven: set[str] = set()
    for artifact_path in artifacts:
        rel = artifact_path.relative_to(root)
        if not _terminal_committed_clean(root, rel):
            continue  # untracked/uncommitted/locally modified evidence cannot authenticate
        try:
            artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            continue  # unparseable = invalid = contributes nothing
        if _terminal_artifact_defect(artifact) is not None:
            continue
        if _terminal_digest_defect(root, artifact) is not None:
            continue  # a resolvable embedded digest that no longer re-hashes
        for row in artifact["rows"]:
            member = _terminal_row_id(row)
            if member is None or member not in allowed_set:
                continue
            if _terminal_row_qualifies(row, member, gaps):
                proven.add(member)
    return proven


def _k4_live_observations(root: Path, attestation: dict[str, Any], invalidation: Any) -> dict[str, Any]:
    """LC1.15 (F4): live observations handed to K4's staleness check.

    * ``head`` — the repository's live HEAD;
    * ``host`` — K4's own ``observe_host()`` (live host/harness identity);
    * ``probe`` — the probe identity/version the kernel-verified, fresh
      attestation bound at signing (no probe re-runner exists on the
      certification path yet, so the verified declaration is the only
      available observation; every other dependency is observed live);
    * dependencies — deliberately NOT supplied: path-bound dependencies are
      re-hashed live by K4, while a pathless dependency has no live
      observation source here and must fail closed as
      ``dependency-unverifiable`` (LC1.15 D6) instead of being papered over.
    """
    observed: dict[str, Any] = {}
    head = _git(root, "rev-parse", "--verify", "HEAD^{commit}")
    head_sha = head.stdout.strip().lower() if head.returncode == 0 else ""
    if re.fullmatch(r"[0-9a-f]{40}", head_sha):
        observed["head"] = head_sha
    observe = getattr(invalidation, "observe_host", None)
    if callable(observe):
        try:
            host = observe()
        except Exception:  # noqa: BLE001 — K4's own fail-closed path handles an unobservable host
            host = None
        if isinstance(host, dict):
            observed["host"] = host
    probe = attestation.get("probe")
    if isinstance(probe, dict) and probe.get("identity") and probe.get("version"):
        observed["probe"] = {"identity": str(probe["identity"]), "version": str(probe["version"])}
    return observed


def _prior_k4_invalidation(root: Path, obligation_id: str, attestation: dict[str, Any]) -> str | None:
    """LC1.15 (F4): block re-granting with an attestation that K4 already
    invalidated before a durable reopen.

    Scans the ledger for the latest ``REOPENED`` event whose reason is a K4
    invalidation (the ``dependency '<name>':`` reason dialect of
    ``reopen_decision``/``validate_bound_state`` — never the projection's
    ``sources no longer certification-eligible:`` reasons). If the presented
    attestation was produced at-or-before that reopen, it is the identical
    stale evidence that caused the invalidation and cannot clear it: only a
    NEW attestation, re-signed after the reopen, may re-enter certification.

    Returns the stored K4 reason (deny with it) or ``None`` to proceed.
    Fail-closed: unparseable provenance on either side blocks the re-grant.
    """
    try:
        events = read_events(root)
    except Exception as exc:  # noqa: BLE001 — an unreadable ledger blocks re-granting
        return (
            f"obligation ledger unreadable while re-checking a prior invalidation "
            f"({type(exc).__name__}: {exc}); fail-closed"
        )
    reason: str | None = None
    reopened_at_raw: Any = None
    for event in events:
        if event.get("event") == "REOPENED" and event.get("obligation_id") == obligation_id:
            candidate = event.get("reason")
            if isinstance(candidate, str) and candidate.startswith("dependency '"):
                reason, reopened_at_raw = candidate, event.get("ts")
    if reason is None:
        return None
    produced_at = _parse_utc_timestamp(_attestation_field(attestation, ("produced_at",)))
    reopened_at = _parse_utc_timestamp(reopened_at_raw)
    if produced_at is None or reopened_at is None:
        return (
            f"{reason} (re-certification refused: the attestation's provenance cannot be "
            "compared with the reopen that invalidated it; fail-closed)"
        )
    if produced_at <= reopened_at:
        return reason
    return None


def _enforce_live_proof(
    root: Path,
    obligation: Obligation,
    receipt: dict[str, Any],
    commit: str,
    bound: list[str],
    capability_id: str | None,
) -> dict[str, Any]:
    """LC1.13 — the live-proof gate of the Live Certification Kernel.

    Runs inside ``certify`` (and therefore inside ``auto_certify``, which
    delegates to it — there is no bypass). For work classified
    operational/capability ALL of these must hold, or certification is
    denied with ``CERTIFICATION DENIED: <reason>``:

    1. valid check receipt (already enforced by the caller, unchanged);
    2. valid kernel-verified live attestation (``verify_attestation`` True);
    3. fresh attestation (``freshness_ok`` True — not stale);
    4. exact artifact/tree congruence with the receipt's bound commit/tree;
    5. binding to exactly this obligation and its declared capability;
    6. required OPERATIONAL evidence per ``completion_requirements``
       (attested level >= ``min_level``, default OPERATIONAL);
    7. AUTO_TRIGGER proof where the K1 CONTRACT commissions it — the
       contract's ``requires_auto_trigger`` governs, never the
       attestation's self-declaration (LC1.15 F2), and the proof must be
       actual proof content (non-null, non-empty, evidence-consistent);
    8. complete declared support scope — every member proven, no
       unsupported member; an adapter member is proven by genuine
       host-consumption evidence or, member-by-member, by a valid
       execution-grade terminal-proof artifact under DEC-2026-0929-01 §1
       (``OPEN_AUTH_BLOCKED`` members stay open: they never satisfy this
       rule without consumption proof);
    9. K4 bound-state staleness with LIVE observations (LC1.14/LC1.15 F4):
       ``cosmos_cert_invalidation.is_stale`` must report congruent, or the
       grant is denied with the K4 reason; an unavailable K4 module fails
       closed; a durable K4 reopen blocks re-granting with the same
       pre-invalidation attestation (LC1.15 D6: a pathless dependency with
       no live observation is stale by construction).

    Returns the live-attestation evidence fragment to embed in the CERTIFIED
    event (empty for artifact/documentation work, whose semantics are
    byte-for-byte unchanged).
    """
    kind = _classify_certification(root, bound, capability_id)
    if kind == "artifact":
        return {}

    live = _import_kernel("tools.cosmos_live_attestation")
    load_anchor = getattr(live, "load_trust_anchor", None) if live is not None else None
    verify = getattr(live, "verify_attestation", None) if live is not None else None
    fresh = getattr(live, "freshness_ok", None) if live is not None else None
    if not all(callable(fn) for fn in (load_anchor, verify, fresh)):
        raise _deny("live attestation kernel unavailable (anchor/verify/freshness API missing); fail-closed")
    try:
        anchor = load_anchor(root)
    except Exception as exc:  # noqa: BLE001 — kernel trouble is a denial
        raise _deny(f"kernel trust anchor unreadable ({type(exc).__name__}: {exc}); fail-closed") from exc
    if not isinstance(anchor, dict) or anchor.get("activated") is not True:
        raise _deny("kernel trust anchor is not activated: no live PASS can be granted; fail-closed")

    attestation = _load_live_attestation(root, obligation.obligation_id)

    # (2) authentic, kernel-verified attestation.
    try:
        verdict = verify(root, attestation)
    except Exception as exc:  # noqa: BLE001 — kernel trouble is a denial
        raise _deny(f"live attestation verification failed ({type(exc).__name__}: {exc}); fail-closed") from exc
    if not (isinstance(verdict, tuple) and len(verdict) == 2 and verdict[0]):
        reason = (
            verdict[1] if isinstance(verdict, tuple) and len(verdict) == 2 and verdict[1]
            else "kernel rejected the attestation"
        )
        raise _deny(f"live attestation invalid: {reason}")

    # (3) fresh, not stale.
    try:
        is_fresh = fresh(attestation)
    except Exception as exc:  # noqa: BLE001 — kernel trouble is a denial
        raise _deny(f"live attestation freshness check failed ({type(exc).__name__}); fail-closed") from exc
    if not is_fresh:
        raise _deny("live attestation stale: freshness/TTL check failed")

    # (4) exact artifact/tree congruence with the receipt's bound commit/tree.
    att_commit = str(_attestation_field(attestation, ("commit", "commit_sha")) or "")
    att_tree = str(_attestation_field(attestation, ("tree", "tree_sha")) or "")
    if att_commit != commit:
        raise _deny(
            f"attestation commit {att_commit[:12] or '<missing>'} is not the "
            f"receipt's bound commit {commit[:12]}"
        )
    tree_proc = _git(root, "rev-parse", f"{commit}^{{tree}}")
    actual_tree = tree_proc.stdout.strip() if tree_proc.returncode == 0 else ""
    if not re.fullmatch(r"[0-9a-f]{40}", actual_tree):
        raise _deny(f"tree of receipt commit {commit[:12]} could not be determined; fail-closed")
    declared_tree = str((receipt.get("target") or {}).get("tree") or "")
    if declared_tree and declared_tree != actual_tree:
        raise _deny(
            f"receipt declares tree {declared_tree[:12]} but commit {commit[:12]} "
            f"resolves to {actual_tree[:12]}"
        )
    if att_tree != actual_tree:
        raise _deny(
            f"attestation tree {att_tree[:12] or '<missing>'} is not the "
            f"receipt's bound tree {actual_tree[:12]}"
        )

    # (5) the attestation binds THIS obligation and names its capability.
    att_obligation = str(_attestation_field(attestation, ("obligation_id", "obligation")) or "")
    if att_obligation != obligation.obligation_id:
        raise _deny(f"attestation binds obligation {att_obligation!r}, not {obligation.obligation_id}")
    cap = str(_attestation_field(attestation, ("capability_id", "capability")) or "")
    if not cap:
        raise _deny("live attestation does not declare a capability id")
    if capability_id and cap != capability_id:
        raise _deny(f"attestation capability {cap!r} does not match declared capability {capability_id!r}")

    # (6) completion requirements (K1 contract) — unavailable means denied.
    levels = _import_kernel("tools.cosmos_levels_of_done")
    requirements_fn = getattr(levels, "completion_requirements", None) if levels is not None else None
    rank_fn = getattr(levels, "rank", None) if levels is not None else None
    if not callable(requirements_fn) or not callable(rank_fn):
        raise _deny(f"completion-requirements contract unavailable for capability {cap!r}; fail-closed")
    try:
        requirements = requirements_fn(cap)
    except Exception as exc:  # noqa: BLE001 — contract trouble is a denial
        raise _deny(
            f"completion requirements failed for capability {cap!r} ({type(exc).__name__}: {exc}); fail-closed"
        ) from exc
    if not isinstance(requirements, dict):
        raise _deny(f"completion requirements for capability {cap!r} are not a contract object; fail-closed")
    if requirements.get("requires_live_attestation") is False:
        raise _deny(
            f"completion requirements for capability {cap!r} disable live attestation "
            "for operational work; contract invalid (fail-closed)"
        )

    # required evidence level reached (default OPERATIONAL).
    min_level = str(requirements.get("min_level") or "OPERATIONAL").strip().lower()
    level_value = _attestation_field(
        attestation, ("level", "evidence_level", "rung", "evidence_rung", "completion_level")
    )
    if level_value is None:
        raise _deny(f"live attestation carries no evidence level (required minimum {min_level})")
    attested_level = str(level_value).strip().lower()
    if rank_fn(min_level) < 0:
        raise _deny(f"completion requirements name unknown level {min_level!r}; fail-closed")
    if rank_fn(attested_level) < rank_fn(min_level):
        raise _deny(
            f"evidence level {attested_level!r} below required {min_level!r} "
            "(OPERATIONAL evidence required)"
        )

    # (7) AUTO_TRIGGER proof — the K1 CONTRACT governs, never the
    # attestation's self-declaration (LC1.15 F2): the requirement comes from
    # completion_requirements(capability) above. When the contract commissions
    # automatic action: an attestation that declares "not required" is
    # denied outright, and the proof must be actual proof content — non-null,
    # non-empty, evidence-consistent — never the declaration envelope itself.
    if requirements.get("requires_auto_trigger"):
        declared_required, proof = _auto_trigger_declaration(attestation)
        if declared_required is False:
            raise _deny(
                f"capability {cap!r} requires auto-trigger proof but the attestation "
                "declares it not required (fail-closed)"
            )
        if not _auto_trigger_proof_content(proof):
            raise _deny(f"auto-trigger proof missing for capability {cap!r} (commissioned to act automatically)")

    # (8) complete declared support scope: every member proven, none unsupported.
    #
    # DEC-2026-0929-01 §1 (operator: "PROCEED WITH A"): an ADAPTER member's
    # scope-proven verdict is satisfied by EITHER (1) genuine host-consumption
    # proof in the attestation — unchanged — or (2) a valid execution-grade
    # terminal-proof artifact validated member-by-member by
    # ``_terminal_proven_members``. Member-specific and fail-closed: an
    # adapter family/renderer/config/static verdict, an operator decision
    # without the artifact, a missing/invalid/stale artifact, a wrong adapter
    # identity, or an ``OPEN_AUTH_BLOCKED`` classification never satisfies it.
    # Non-adapter members, unsupported members and every other condition of
    # this gate are unchanged.
    scope_requirements = requirements.get("support_scope") or []
    if not isinstance(scope_requirements, (list, tuple)) or not all(
        isinstance(member, str) for member in scope_requirements
    ):
        raise _deny(f"completion requirements for capability {cap!r} declare a malformed support scope; fail-closed")
    required_scope = set(scope_requirements)
    attested_scope = _scope_map(_attestation_field(attestation, ("support_scope", "supported_scope", "scope")))
    if attested_scope is None:
        raise _deny(f"live attestation carries a malformed support scope for capability {cap!r}")
    terminal_scope: set[str] = set()
    if required_scope:
        adapter_scope = {
            str(member) for member in (getattr(levels, "ADAPTER_SCOPE", None) or ())
        }
        if adapter_scope:
            terminal_scope = _terminal_proven_members(root, adapter_scope)
    for member in sorted(required_scope):
        if _member_proven(attested_scope.get(member)) or member in terminal_scope:
            continue
        raise _deny(f"support scope member {member!r} not proven for capability {cap!r}")
    for member in sorted(attested_scope):
        if member not in required_scope:
            raise _deny(f"unsupported member {member!r} is not in the declared support scope of capability {cap!r}")
        if not _member_proven(attested_scope[member]) and member not in terminal_scope:
            raise _deny(f"declared member {member!r} is not proven live for capability {cap!r}")

    # (9) K4 bound-state staleness with live observations (LC1.14/LC1.15 F4):
    # a stale binding can never (re-)grant an operational certification.
    # Fail-closed in both directions: K4 unavailable => denied; K4 reports
    # ANY staleness reason (host/dependency drift, unobservable pathless
    # dependency, expired freshness, ...) => CERTIFICATION DENIED: <k4 reason>.
    invalidation = _import_kernel("tools.cosmos_cert_invalidation")
    is_stale_fn = getattr(invalidation, "is_stale", None) if invalidation is not None else None
    if not callable(is_stale_fn):
        raise _deny("certification invalidation kernel unavailable (cosmos_cert_invalidation.is_stale missing); fail-closed")
    observed = _k4_live_observations(root, attestation, invalidation)
    try:
        stale, reasons = is_stale_fn(root, obligation.obligation_id, attestation, receipt, observed=observed)
    except Exception as exc:  # noqa: BLE001 — kernel trouble is a denial
        raise _deny(f"bound-state staleness check failed ({type(exc).__name__}: {exc}); fail-closed") from exc
    if stale:
        reason = (
            reasons[0]
            if isinstance(reasons, (list, tuple)) and reasons and isinstance(reasons[0], str)
            else ""
        )
        raise _deny(reason or "bound state declared stale by the invalidation kernel")
    # (9b) a durable K4-driven reopen must not be undone by re-running
    # certification with the same attestation K4 invalidated: only evidence
    # re-attested AFTER the reopen may re-enter certification (LC1.15 F4).
    blocker = _prior_k4_invalidation(root, obligation.obligation_id, attestation)
    if blocker is not None:
        raise _deny(blocker)

    return {
        "live_attestation": {
            "schema": attestation.get("schema"),
            "kernel": "cosmos.live-attestation",
            "capability_id": cap,
            "level": attested_level,
            "commit": att_commit,
            "tree": att_tree,
            "support_scope": sorted(attested_scope),
            "auto_trigger_proven": bool(requirements.get("requires_auto_trigger")),
            "freshness": "verified",
        }
    }


def certify(root: Path, obligation_id: str, receipt_ref: str, *, capability_id: str | None = None) -> dict[str, Any]:
    from tools.cosmos_check_runner import verify_receipt

    registry = load_registry(root)
    obligation = registry.get(obligation_id)
    if obligation is None:
        raise ObligationError(f"unknown obligation {obligation_id}")
    if obligation.state in (CERTIFIED, CANCELLED):
        raise ObligationError(f"{obligation_id} is already {obligation.state}")
    eligible, reason = obligation.certification_eligibility()
    if not eligible:
        raise ObligationError(f"{obligation_id} is not certification-eligible: {reason}")
    authorized = authorized_work_units(root, obligation)
    if not authorized:
        raise ObligationError(f"{obligation_id} has no work-unit id, so no commit can be bound to it; close it by decision instead")

    receipt_id = Path(receipt_ref).stem
    if not re.fullmatch(r"chk-[0-9a-f]{20}", receipt_id):
        raise ObligationError("receipt reference must be a check-runner receipt id (chk-<20 hex>)")
    receipt_path = root / RECEIPTS_RELATIVE / f"{receipt_id}.json"
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ObligationError(f"receipt {receipt_id} is missing or unreadable") from exc
    valid, reason = verify_receipt(receipt)
    if not valid or receipt.get("receipt_id") != receipt_id:
        raise ObligationError(f"receipt {receipt_id} failed verification: {reason}")
    if receipt.get("gate_verdict") != "PASS":
        raise ObligationError(f"receipt {receipt_id} gate verdict is {receipt.get('gate_verdict')}, not PASS")
    target = receipt.get("target") or {}
    commit = str(target.get("commit") or "")
    if target.get("includes_uncommitted") or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ObligationError(f"receipt {receipt_id} does not certify a committed tree")
    if _git(root, "merge-base", "--is-ancestor", commit, "HEAD").returncode != 0:
        raise ObligationError(f"receipt commit {commit[:12]} is not reachable from HEAD")
    log = _git(root, "log", "--format=%H%x00%B%x1e", commit)
    if log.returncode != 0:
        raise ObligationError(f"cannot read history of {commit[:12]}")
    bound: list[str] = []
    for entry in log.stdout.split("\x1e"):
        if "\x00" not in entry:
            continue
        sha, body = entry.split("\x00", 1)
        if _work_unit_trailers(body) & authorized:
            bound.append(sha.strip())
    if not bound:
        wanted = " or ".join(f"'Work-Unit: {unit}'" for unit in sorted(authorized))
        raise ObligationError(f"no commit reachable from {commit[:12]} carries {wanted}")

    # LC1.13 live-proof gate (DEC-2026-0927-01): operational/capability work
    # must prove it is actually live BEFORE any certification side effect.
    live_evidence = _enforce_live_proof(root, obligation, receipt, commit, bound, capability_id)

    durable_dir = root / DURABLE_RECEIPTS_RELATIVE
    durable_dir.mkdir(parents=True, exist_ok=True)
    durable_path = durable_dir / f"{receipt_id}.json"
    durable_path.write_text(json.dumps(receipt, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")

    evidence = {
        "type": "check-receipt", "receipt_id": receipt_id, "receipt_digest": receipt.get("receipt_digest"),
        "commit": commit, "gate_verdict": "PASS", "work_unit_commits": bound[:5],
        "durable_copy": (DURABLE_RECEIPTS_RELATIVE / f"{receipt_id}.json").as_posix(),
        "assurance": "receipt-verified (unkeyed receipt; tamper-evident until W2)",
    }
    evidence.update(live_evidence)  # {} for artifact work: byte-for-byte unchanged
    _append_events(root, [{"event": "CERTIFIED", "ts": _utc_now(), "obligation_id": obligation_id, "evidence": evidence}])
    return {"obligation_id": obligation_id, "state": CERTIFIED, "evidence": evidence}


def auto_certify(root: Path, receipt_ref: str) -> dict[str, Any]:
    """EFF-1 (DEC-2026-0920-09 R3): the system certifies completion, not the agent.

    Given a verified check-runner receipt, certify EVERY obligation whose work-unit
    id is carried by a commit reachable from the receipt's tree — no per-obligation
    manual step. This is not an agent certifying its own work: closure still rests
    on the independent, isolated, PASS receipt (the existing `certify` rule); this
    only removes the manual bookkeeping so the system ticks the box the moment the
    evidence exists. Only obligations that share the one certification-eligibility
    rule (claimed-done or declared-only work unit; see
    `Obligation.certification_eligibility`) AND whose authorized Work-Unit
    identities (own id + governed source-registry aliases) appear in the
    receipt's history are eligible; everything else is skipped, never forced.
    Never raises on a per-obligation problem — it reports it.

    LC1.13 (DEC-2026-0927-01): enforcement is IDENTICAL to ``certify`` and
    there is no automated bypass — every per-obligation closure delegates to
    ``certify``, so operational/capability obligations additionally require
    the full live-proof gate (kernel-verified fresh attestation, exact
    commit/tree congruence, required OPERATIONAL evidence, auto-trigger
    proof where required, completely proven support scope) or they are
    skipped with a ``CERTIFICATION DENIED`` reason and stay unresolved.
    """
    from tools.cosmos_check_runner import verify_receipt

    receipt_id = Path(receipt_ref).stem
    if not re.fullmatch(r"chk-[0-9a-f]{20}", receipt_id):
        raise ObligationError("receipt reference must be a check-runner receipt id (chk-<20 hex>)")
    receipt_path = root / RECEIPTS_RELATIVE / f"{receipt_id}.json"
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ObligationError(f"receipt {receipt_id} is missing or unreadable") from exc
    valid, reason = verify_receipt(receipt)
    if not valid or receipt.get("receipt_id") != receipt_id:
        raise ObligationError(f"receipt {receipt_id} failed verification: {reason}")
    if receipt.get("gate_verdict") != "PASS":
        raise ObligationError(f"receipt {receipt_id} gate verdict is {receipt.get('gate_verdict')}, not PASS")
    target = receipt.get("target") or {}
    commit = str(target.get("commit") or "")
    if target.get("includes_uncommitted") or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ObligationError(f"receipt {receipt_id} does not certify a committed tree")
    if _git(root, "merge-base", "--is-ancestor", commit, "HEAD").returncode != 0:
        raise ObligationError(f"receipt commit {commit[:12]} is not reachable from HEAD")

    log = _git(root, "log", "--format=%B%x1e", commit)
    units: set[str] = set()
    if log.returncode == 0:
        for entry in log.stdout.split("\x1e"):
            units |= _work_unit_trailers(entry)

    certified: list[str] = []
    skipped: list[dict[str, str]] = []
    for obl in load_registry(root).values():
        authorized = authorized_work_units(root, obl)
        if not authorized or not (authorized & units):
            continue
        if obl.state in (CERTIFIED, CANCELLED):
            skipped.append({"obligation_id": obl.obligation_id, "reason": f"already {obl.state}"})
            continue
        eligible, reason = obl.certification_eligibility()
        if not eligible:
            skipped.append({"obligation_id": obl.obligation_id, "reason": reason})
            continue
        try:
            certify(root, obl.obligation_id, receipt_ref)
            certified.append(obl.obligation_id)
        except ObligationError as exc:
            skipped.append({"obligation_id": obl.obligation_id, "reason": str(exc)})

    return {
        "receipt_id": receipt_id, "commit": commit, "work_units_in_receipt": sorted(units),
        "certified": certified, "skipped": skipped,
        "detail": f"auto-certified {len(certified)} obligation(s) from receipt {receipt_id}; {len(skipped)} skipped",
    }


def cancel(root: Path, obligation_id: str, decision_path: str) -> dict[str, Any]:
    registry = load_registry(root)
    obligation = registry.get(obligation_id)
    if obligation is None:
        raise ObligationError(f"unknown obligation {obligation_id}")
    if obligation.state in (CERTIFIED, CANCELLED):
        raise ObligationError(f"{obligation_id} is already {obligation.state}")
    rel = Path(decision_path)
    if rel.is_absolute() or ".." in rel.parts or rel.parts[:2] != ("governance", "decisions") or rel.suffix != ".md":
        raise ObligationError("decision must be a governance/decisions/*.md record inside the project")
    if _git(root, "ls-files", "--error-unmatch", rel.as_posix()).returncode != 0:
        raise ObligationError(f"decision {rel.as_posix()} is not committed")
    if _git(root, "diff", "--quiet", "HEAD", "--", rel.as_posix()).returncode != 0:
        raise ObligationError(f"decision {rel.as_posix()} has uncommitted changes")
    text = (root / rel).read_text(encoding="utf-8")
    if not re.search(r"^\**Status:?\**:?\s*\**ATTESTED\b", text, re.IGNORECASE | re.MULTILINE):
        raise ObligationError(f"decision {rel.as_posix()} is not marked Status: ATTESTED")
    if obligation_id not in text:
        raise ObligationError(f"decision {rel.as_posix()} does not name {obligation_id}")
    commit = _git(root, "log", "-1", "--format=%H", "--", rel.as_posix()).stdout.strip()
    evidence = {
        "type": "decision", "decision": rel.as_posix(), "commit": commit, "decision_digest": _digest(text),
        "assurance": "decision-referenced (operator attestation unauthenticated until W2)",
    }
    _append_events(root, [{"event": "CANCELLED", "ts": _utc_now(), "obligation_id": obligation_id, "evidence": evidence}])
    return {"obligation_id": obligation_id, "state": CANCELLED, "evidence": evidence}


# --------------------------------------------------------------------------- CLI


def _format_status(summary: dict[str, Any]) -> str:
    lines = [
        f"Obligations: {summary['total']} total, {summary['unresolved']} unresolved "
        f"({summary['by_state'][OPEN]} open, {summary['by_state'][IN_PROGRESS]} in progress, "
        f"{summary['by_state'][WAITING_OPERATOR]} waiting on operator, "
        f"{summary['by_state'][CLAIMED_UNCERTIFIED]} claimed done but uncertified)",
        f"Certified: {summary['by_state'][CERTIFIED]}   Cancelled by decision: {summary['by_state'][CANCELLED]}",
        f"Source missing: {summary['source_missing']}   Conflicting citations: {summary['conflicting_citations']}",
    ]
    if not summary["ledger_in_sync"]:
        lines.append(f"WARNING: ledger is behind its sources ({summary['pending_sync_events']} pending events) — run sync")
    if summary["missing_sources"]:
        lines.append("WARNING: declared sources missing: " + ", ".join(summary["missing_sources"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cosmos Obligation Registry (W0.5.01)")
    parser.add_argument("--root", default=".", help="Project root (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync", help="Append ledger events for new/changed/missing citations")
    p_status = sub.add_parser("status", help="Summary counts")
    p_status.add_argument("--json", action="store_true")
    p_list = sub.add_parser("list", help="List obligations")
    p_list.add_argument("--state", action="append", choices=STATES)
    p_list.add_argument("--namespace")
    p_show = sub.add_parser("show", help="Show one obligation")
    p_show.add_argument("obligation_id")
    p_certify = sub.add_parser("certify", help="Close with a verified check-runner receipt")
    p_certify.add_argument("obligation_id")
    p_certify.add_argument("--receipt", required=True)
    p_certify.add_argument(
        "--capability", default=None,
        help="LC1.13: declare this claim capability-bound (forces live-proof enforcement)",
    )
    p_auto = sub.add_parser("auto-certify", help="EFF-1: certify every obligation a verified receipt is bound to (the system ticks the box)")
    p_auto.add_argument("--receipt", required=True)
    p_cancel = sub.add_parser("cancel", help="Close by an attested decision record")
    p_cancel.add_argument("obligation_id")
    p_cancel.add_argument("--decision", required=True)
    sub.add_parser("verify", help="Verify the ledger hash chain")
    sub.add_parser("drift", help="Detect ledger drift vs sources (exit 1 if behind); read-only, for pre-commit")
    sub.add_parser("reconcile", help="LC0.3 gate: every canonical work-unit bullet represented once")
    sub.add_parser("wave", help="LC0.6: derive the single active wave from durable obligation state")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "sync":
            result: Any = sync(root)
        elif args.command == "status":
            summary = status(root)
            print(json.dumps(summary, indent=2) if args.json else _format_status(summary))
            return 0
        elif args.command == "list":
            result = [o.to_dict() for o in sorted(load_registry(root).values(), key=lambda o: o.obligation_id)
                      if (not args.state or o.state in args.state) and (not args.namespace or o.namespace == args.namespace)]
            for item in result:
                flags = "".join([" [source missing]" if item["source_missing"] else "", " [conflict]" if item["conflicting_citations"] else ""])
                print(f"{item['state']:<20} {item['obligation_id']:<40} {item['statement'][:100]}{flags}")
            return 0
        elif args.command == "show":
            obligation = load_registry(root).get(args.obligation_id)
            if obligation is None:
                raise ObligationError(f"unknown obligation {args.obligation_id}")
            result = obligation.to_dict()
        elif args.command == "certify":
            result = certify(root, args.obligation_id, args.receipt, capability_id=args.capability)
        elif args.command == "auto-certify":
            result = auto_certify(root, args.receipt)
        elif args.command == "cancel":
            result = cancel(root, args.obligation_id, args.decision)
        elif args.command == "drift":
            # Read-only drift detection for the pre-commit hook: computes pending
            # sync events without writing. Exit 1 (block) if the ledger is behind.
            pending, missing = plan_sync(root)
            print(json.dumps({"ledger_in_sync": not pending, "pending_events": len(pending),
                              "missing_sources": missing}, indent=2))
            return 0 if not pending else 1
        elif args.command == "reconcile":
            result = reconcile(root)
            print(json.dumps(result, indent=2))
            # Exit 0 only when clean is true (exactly 178 canonical tasks, no errors)
            return 0 if result.get("clean") else 1
        elif args.command == "wave":
            print(json.dumps(derive_waves(root), indent=2, ensure_ascii=False))
            return 0
        else:
            result = verify_ledger(root)
            print(json.dumps(result, indent=2))
            return 0 if result["chain_valid"] else 1
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except ObligationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
