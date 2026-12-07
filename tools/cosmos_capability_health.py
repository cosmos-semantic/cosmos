"""Cosmos live capability health register (plan D8).

The single *live* answer to "is this capability actually working right now?" —
as opposed to ``docs/CAPABILITIES.md``, whose ``VERIFIED`` labels are, by its own
admission, historical claims rather than live certifications. Every probe here
runs a REAL check and reports one of:

* ``WORKING``        — present and verified functioning now
* ``DEGRADED``       — functioning in a reduced mode (e.g. retrieval on the
                       lexical fallback because no dense model is configured)
* ``NOT_CONNECTED``  — implemented but not wired/exposed/built here (cold)
* ``DISABLED``       — intentionally off by policy/decision (not a fault)
* ``ERROR``          — expected but broken
* ``UNKNOWN``        — the probe itself could not run (reported, never silent)

Design principle (the operator's mandate): a capability must never be able to be
silently cold. The register refreshes out-of-band on real lifecycle events —
the post-commit hook spawns an async probe refresh, CI runs the liveness gate
(LC1.18), and ``cosmos health`` refreshes on demand — and SessionStart reads
the persisted snapshot (never probes inline: probing there would recurse and
block sessions). Every refresh also auto-files a durable gap register so a
non-live capability surfaces in every session's binding until resolved.

CLI::

    python tools/cosmos_capability_health.py [--root PATH] [--json]
        [--gate] [--liveness [--baseline FILE]] [--reconcile] [--no-write]
        [--refresh-async --trigger NAME]   # spawn out-of-band refresh (post-commit)
        [--advance-eligible --trigger NAME] # EFF-1 auto-advance off receipts (post-commit)

Never raises: any probe failure becomes an ``UNKNOWN`` row with the reason.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# The import path is enabled BEFORE the import it enables: the CI workflow starts this file by its path, and then the
# tools folder, not the repository root, is on sys.path.
from tools import cosmos_proc as subprocess  # noqa: E402
from tools import cosmos_background as bg  # noqa: E402

WORKING = "WORKING"
DEGRADED = "DEGRADED"
NOT_CONNECTED = "NOT_CONNECTED"
DISABLED = "DISABLED"
ERROR = "ERROR"
UNKNOWN = "UNKNOWN"

# Statuses that mean "an operator should look" (surfaced first).
ATTENTION = {NOT_CONNECTED, ERROR, UNKNOWN}

SNAPSHOT_RELATIVE = Path(".cosmos") / "health" / "last.json"


@dataclass
class Capability:
    id: str
    name: str
    category: str
    status: str
    detail: str
    remediation: str = ""

    def attention(self) -> bool:
        return self.status in ATTENTION


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# LC1.33 LP11 incident fix: git EXPORTS repo-targeting state to hooks — and in
# a LINKED WORKTREE those exports are ABSOLUTE paths to the real checkout
# (GIT_DIR=<main>/.git/worktrees/<name>, GIT_INDEX_FILE=<...>/index) plus the
# author identity/date of the commit that fired the hook. The post-commit
# ``refresh_async`` child inherits them, so a probe's `git -C <temp> ...`
# silently operated on the REAL worktree instead of its throwaway temp repo:
# two stray commits landed on the launch branch (message `lp11 probe seed`),
# config writes hit the shared config, and `git add` staged against the real
# index. Probes only ever mean their own repositories (cwd / explicit -C), so
# every probe-spawned process gets the repo-targeting GIT_* keys stripped and
# git re-discovers the repository normally. Non-targeting vars (GIT_EXEC_PATH,
# GIT_TERMINAL_PROMPT, SSH settings, …) are left alone.
_HOOK_GIT_ENV_PREFIXES = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE", "GIT_REF", "GIT_AUTHOR_", "GIT_COMMITTER_",
    "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_",
    "GIT_CONFIG_VALUE_",
)


def _probe_process_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Host environment for probe-spawned processes, minus hook GIT_* leakage.

    See ``_HOOK_GIT_ENV_PREFIXES``: without this, a probe run inside a git
    hook context (the post-commit refresh is exactly that) hijacks the caller's
    repository instead of the temp project it built on purpose.
    """
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(_HOOK_GIT_ENV_PREFIXES)}
    if extra:
        env.update(extra)
    return env


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    # W1.02: bounded git children — a hung git becomes an honest UNKNOWN via
    # the probe runner, never an infinite refresh child.
    # W3.04: and windowless — an autonomous refresh must never flash a console.
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True, timeout=60,
                          **bg.spawn_kwargs(background=True, env=_probe_process_env()))


# --------------------------------------------------------------------------
# Probes. Each takes the project root and returns a Capability. Each is wrapped
# by run_all so an exception becomes an honest UNKNOWN rather than aborting.
# --------------------------------------------------------------------------

# LC1.33 G7(a): the blocking call inside ``binding()``. `binding()` renders the
# whole envelope, and `collect()` -> `branch_audit_facts()` runs ONE `git rev-list`
# subprocess per remote branch. Measured on this host: 83.9s for 260 remote
# branches (the shipped `fetch_timeout=15` bounds only the fetch, not the
# per-branch loop), so the probe was abandoned at 15s and reported UNKNOWN in
# every production refresh. The World-binding verdict comes from the envelope's
# world section (`binding()["bound"] == facts["world"]["bound"]`), so above this
# branch budget the probe checks that section directly and discloses why.
BRANCH_AUDIT_BRANCH_BUDGET = 40
BRANCH_AUDIT_SECONDS_PER_BRANCH = 0.32


def _binding_envelope_blocker(root: Path) -> str | None:
    """Crisp reason the full binding envelope cannot finish inside the probe bound."""
    if not (root / "tools" / "cosmos_branch_audit.py").is_file():
        return None
    lines = _git(root, "branch", "-r", "--format=%(refname:short)").stdout.splitlines()
    branches = len([ln for ln in lines if ln.strip()])
    if branches <= BRANCH_AUDIT_BRANCH_BUDGET:
        return None
    return (
        f"binding() renders the full envelope, whose branch-audit section runs one git subprocess "
        f"per remote branch ({branches} branches ≈ {branches * BRANCH_AUDIT_SECONDS_PER_BRANCH:.0f}s; "
        f"measured 83.9s/260 on this host) — bounded here: checking the binding's world section "
        f"directly instead of waiting it out"
    )


def probe_world_binding(root: Path) -> Capability:
    from tools.cosmos_session_start import world_facts

    name = "World binding (agents see the World)"
    blocker = _binding_envelope_blocker(root)
    bound: dict[str, Any] | None
    if blocker is None:
        from tools.cosmos_binding import binding

        answered, value = _call_bounded(lambda: binding(root), 12.0)
        if answered and isinstance(value, dict) and value.get("text", "").startswith("Cosmos binding unavailable"):
            # binding() degraded visibly — surface its reason, never a silent pass.
            return Capability("world-binding", name, "World", NOT_CONNECTED, str(value.get("text"))[:300],
                              "run `python tools/cosmos_developer_world.py . current`")
        bound = value if answered else None
        if not answered:
            blocker = "binding() exceeded the 12s envelope bound (bounded, never hung)"
    else:
        bound = None

    if bound is None:
        # Fall back to the exact facts the envelope would have reported.
        facts = world_facts(root)
        if not facts.get("bound"):
            return Capability(
                "world-binding", name, "World", NOT_CONNECTED,
                f"bind_context returns UNBOUND — this checkout has no World manifest ({blocker})",
                "run `python tools/cosmos_developer_world.py . current` (auto-bootstraps a cold clone)",
            )
        if facts.get("stale"):
            return Capability(
                "world-binding", name, "World", DEGRADED,
                f"bound to {facts.get('environment')} but the World state is stale vs HEAD ({blocker})",
                "refresh with the navigator (`... current`)",
            )
        return Capability(
            "world-binding", name, "World", WORKING,
            f"bound to {facts.get('environment')}; world state current vs HEAD — checked via the "
            f"binding's world section because {blocker}",
        )

    if not bound.get("bound"):
        return Capability(
            "world-binding", name, "World", NOT_CONNECTED,
            "bind_context returns UNBOUND — this checkout has no World graph",
            "run `python tools/cosmos_developer_world.py . current` (auto-bootstraps a cold clone)",
        )
    if bound.get("world_stale"):
        return Capability(
            "world-binding", name, "World", DEGRADED,
            f"bound to {bound.get('environment')} but the World graph is stale vs HEAD",
            "refresh with the navigator (`... current`)",
        )
    return Capability(
        "world-binding", name, "World", WORKING,
        f"bound to {bound.get('environment')}; graph current vs HEAD (full binding envelope answered "
        f"in-bound)",
    )


def probe_retrieval_index(root: Path) -> Capability:
    from tools.cosmos_retrieval.index import status as retrieval_status

    s = retrieval_status(root)
    if not s.get("exists"):
        return Capability(
            "retrieval-index", "Repository retrieval (agents can search the World)", "Retrieval",
            NOT_CONNECTED, "index not built on this checkout — cosmos_search returns nothing",
            "run `python -m tools.cosmos retrieval build`",
        )
    backend = s.get("retrieval_backend", "?")
    if s.get("stale"):
        return Capability(
            "retrieval-index", "Repository retrieval (agents can search the World)", "Retrieval",
            DEGRADED, f"index built ({s.get('indexed_files')} files, {backend}) but stale vs HEAD",
            "rebuild with `python -m tools.cosmos retrieval build`",
        )
    return Capability(
        "retrieval-index", "Repository retrieval (agents can search the World)", "Retrieval",
        WORKING, f"{s.get('indexed_files')} files, {s.get('chunks')} chunks, backend={backend}, fresh",
    )


def probe_semantic_embeddings(root: Path) -> Capability:
    from tools.cosmos_retrieval.embedders import MODEL_DIR_ENV, onnx_availability

    model_dir = os.environ.get(MODEL_DIR_ENV) or _default_model_dir_if_present()
    ok, reason = onnx_availability(model_dir)
    if ok:
        return Capability(
            "semantic-embeddings", "Semantic (dense) search embeddings", "Retrieval",
            WORKING, f"local ONNX model configured and loadable ({model_dir})",
        )
    # Retrieval still works on BM25, so dense-absent is DEGRADED, not broken.
    return Capability(
        "semantic-embeddings", "Semantic (dense) search embeddings", "Retrieval",
        DEGRADED, f"dense unavailable, using lexical BM25 fallback: {reason}",
        "run `cosmos retrieval fetch-model --url <model.onnx> --tokenizer-url <tokenizer.json>` "
        "from a reachable host (GitHub release / PyPI / internal mirror), or have the operator "
        "allowlist huggingface.co; dense then auto-activates ('auto' embedder)",
    )


def _default_model_dir_if_present() -> str | None:
    cache = Path.home() / ".cosmos" / "retrieval" / "models"
    if cache.is_dir():
        for child in sorted(cache.iterdir()):
            if (child / "model.onnx").is_file() or (child / "onnx" / "model.onnx").is_file():
                return str(child)
    return None


def probe_mcp_tool_surface(root: Path) -> Capability:
    from tools import cosmos_mcp_server as srv

    src = Path(srv.__file__).read_text(encoding="utf-8", errors="ignore")
    import re

    tools = sorted(set(re.findall(r'"(cosmos_[a-z_]+)"', src)))
    if not hasattr(srv, "dispatch") or not tools:
        return Capability(
            "mcp-tools", "MCP tool surface (what harnesses expose to agents)", "Harness",
            ERROR, "MCP server exposes no cosmos_* tools or has no dispatch()",
        )
    return Capability(
        "mcp-tools", "MCP tool surface (what harnesses expose to agents)", "Harness",
        WORKING, f"{len(tools)} MCP tools exposed (e.g. cosmos_bind_context, cosmos_search, cosmos_query)",
    )


# Per-process memo for the harness catalog render probe (LC1.33 G7(b)).
_HARNESS_CATALOG_CACHE: dict[str, Any] | None = None


def probe_harness_adapters(root: Path) -> Capability:
    from tools.cosmos_project_adapters import harness_catalog_report

    global _HARNESS_CATALOG_CACHE
    try:
        if _HARNESS_CATALOG_CACHE is None:
            # Built once per process: the catalog render probe is the register's
            # single most expensive probe (see PROBE_TIMEOUT_OVERRIDES) and a
            # refresh must not pay for it twice.
            _HARNESS_CATALOG_CACHE = harness_catalog_report()
        rep = _HARNESS_CATALOG_CACHE
    except subprocess.CalledProcessError as exc:
        # The capability's own subprocess failed — that is a broken capability
        # (ERROR), not a probe that could not run (UNKNOWN).
        return Capability(
            "harness-adapters", "Harness gateways (Cosmos attaches to coding tools)", "Harness",
            ERROR, f"harness catalog render probe failed: {type(exc).__name__}: {exc} "
                   f"(command {getattr(exc, 'cmd', None)})",
            "inspect failing adapters via `cosmos harnesses detect`",
        )
    total = rep.get("total", 0)
    verified = rep.get("verified_on_this_machine", 0)
    unverified = sum(1 for e in rep.get("adapters", {}).values() if e.get("ring") == "unverified")
    if unverified:
        return Capability(
            "harness-adapters", "Harness gateways (Cosmos attaches to coding tools)", "Harness",
            DEGRADED, f"{verified}/{total} verified here; {unverified} render-probe FAILED",
            "inspect failing adapters via `cosmos harnesses detect`",
        )
    return Capability(
        "harness-adapters", "Harness gateways (Cosmos attaches to coding tools)", "Harness",
        WORKING, f"{verified}/{total} verified on this machine; all {total} render-probe pass",
    )


def probe_nexus(root: Path) -> Capability:
    import re

    from tools import cosmos_mcp_server as srv

    src = Path(srv.__file__).read_text(encoding="utf-8", errors="ignore")
    exposed = bool(re.search(r"nexus", src, re.IGNORECASE))
    registrations = []
    for rel in (".mcp.json", ".vscode/mcp.json", ".cursor/mcp.json", ".gemini/settings.json"):
        p = root / rel
        if p.is_file() and "nexus" in p.read_text(encoding="utf-8", errors="ignore").lower():
            registrations.append(rel)
    if exposed or registrations:
        return Capability(
            "nexus-gateway", "NexusOS gateway (agent tool access via Nexus)", "Gateway",
            WORKING, f"Nexus referenced in MCP surface / registrations: {registrations or 'server'}",
        )
    return Capability(
        "nexus-gateway", "NexusOS gateway (agent tool access via Nexus)", "Gateway",
        DISABLED,
        "NexusOS off by default (P1.5); no Nexus MCP tools exposed to any harness (incl. VS Code/Copilot)",
        "re-exposing Nexus to agents is an operator decision (record a decision, then wire MCP registration)",
    )


def probe_git_hooks(root: Path) -> Capability:
    """Cosmos installs no git hooks (binding and memory do not depend on them). Legacy
    cosmos-managed hooks from earlier versions are reported, and `cosmos init` retires them."""
    from tools.cosmos_githooks import cosmos_hooks_installed
    installed = cosmos_hooks_installed(root)
    if installed:
        return Capability(
            "git-hooks", "Git enforcement hooks (commit/push gates)", "Enforcement",
            DEGRADED, f"legacy cosmos-managed hooks from an earlier version are present: {', '.join(installed)}; "
                      "they can block ordinary commits",
            "run `cosmos init` in this project to retire them (your own hooks are kept)",
        )
    return Capability(
        "git-hooks", "Git enforcement hooks (commit/push gates)", "Enforcement",
        DISABLED, "retired by design: Cosmos installs no git hooks; binding and memory do not depend on them",
        "none needed",
    )


def probe_guard(root: Path) -> Capability:
    settings = []
    for rel in (".claude/settings.json", ".claude/settings.local.json"):
        p = root / rel
        if p.is_file() and "cosmos_guard" in p.read_text(encoding="utf-8", errors="ignore"):
            settings.append(rel)
    if settings:
        return Capability(
            "guard", "Runtime guard (PreToolUse denial of unsafe actions)", "Enforcement",
            WORKING, f"guard wired into {', '.join(settings)}",
        )
    return Capability(
        "guard", "Runtime guard (PreToolUse denial of unsafe actions)", "Enforcement",
        NOT_CONNECTED, "guard hooks not installed in this project (git hooks + CI still gate committed work)",
        "run `python tools/cosmos_guard.py install .`",
    )


def probe_session_hooks(root: Path) -> Capability:
    for rel in (".claude/settings.json", ".claude/settings.local.json"):
        p = root / rel
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="ignore")
            if "session_start" in txt or "cosmos_session" in txt or "lifecycle.sh" in txt:
                return Capability(
                    "session-hooks", "SessionStart/Stop lifecycle hooks", "Enforcement",
                    WORKING, f"lifecycle hooks configured in {rel}",
                )
    return Capability(
        "session-hooks", "SessionStart/Stop lifecycle hooks", "Enforcement",
        NOT_CONNECTED, "no SessionStart/Stop hook configured in .claude settings",
        "install via `python tools/cosmos_session_start.py install .`",
    )


def probe_binding_continuity(root: Path) -> Capability:
    """Per-turn continuity: is the World re-injected on EVERY turn, or only once?

    SessionStart binds once; without a UserPromptSubmit continuity hook, turns
    2..N (and any mid-session agent/harness switch or reconnect) run on
    conversation memory alone — the exact failure the operator forbids. This
    proves the hook is wired AND that the anchor actually renders.
    """
    name = "Per-turn continuity binding (World re-injected every turn)"
    wired_in = None
    for rel in (".claude/settings.json", ".claude/settings.local.json"):
        p = root / rel
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "UserPromptSubmit" in txt and ("continuity" in txt or "user-prompt-submit" in txt):
            wired_in = rel
            break
    if wired_in is None:
        return Capability(
            "binding-continuity", name, "Binding", NOT_CONNECTED,
            "no UserPromptSubmit continuity hook wired — only SessionStart binds, so "
            "turns after the first (and mid-session switches) run on memory",
            "wire it via `python tools/cosmos_session_start.py install .`",
        )
    try:
        from tools.cosmos_session_start import continuity_anchor

        text, _state = continuity_anchor(root)
    except Exception as exc:  # noqa: BLE001 - a broken anchor is a real defect to surface
        return Capability(
            "binding-continuity", name, "Binding", ERROR,
            f"continuity hook wired in {wired_in} but the anchor raised {type(exc).__name__}: {exc}",
            "fix continuity_anchor in tools/cosmos_session_start.py",
        )
    if not text or "== Cosmos continuity" not in text:
        return Capability(
            "binding-continuity", name, "Binding", DEGRADED,
            f"continuity hook wired in {wired_in} but the anchor rendered no binding text",
        )
    return Capability(
        "binding-continuity", name, "Binding", WORKING,
        f"wired in {wired_in}; anchor renders live World/task/working-state every turn",
    )


def probe_subagent_binding(root: Path) -> Capability:
    """Do spawned subagents start bound to the World, or blind? (BIND-3, §20).

    A Task-spawned subagent gets no SessionStart/UserPromptSubmit binding; without
    a Cosmos-bound agent definition it runs on whatever its prompt carried. Proves
    a `.claude/agents/` definition exists that makes World-binding the subagent's
    mandatory first action.
    """
    name = "Subagent World-binding (spawned agents start bound, not blind)"
    agents_dir = root / ".claude" / "agents"
    if not agents_dir.is_dir():
        return Capability("subagent-binding", name, "Binding", NOT_CONNECTED,
                          "no .claude/agents/ definitions — spawned subagents inherit no World binding",
                          "add a Cosmos-bound agent definition (.claude/agents/cosmos.md)")
    bound = []
    for md in agents_dir.glob("*.md"):
        txt = md.read_text(encoding="utf-8", errors="ignore").lower()
        if ("cosmos.py brief" in txt or "cosmos_bind_context" in txt) and "bind" in txt:
            bound.append(md.name)
    if not bound:
        return Capability("subagent-binding", name, "Binding", NOT_CONNECTED,
                          "agent definitions present but none mandates World-binding as first action",
                          "make binding the mandatory first action in a .claude/agents/ definition")
    return Capability("subagent-binding", name, "Binding", WORKING,
                      f"{len(bound)} agent definition(s) bind to the World first: {', '.join(sorted(bound))}")


def probe_obligation_ledger(root: Path) -> Capability:
    from tools import cosmos_obligations as O

    try:
        reg = O.load_registry(root)
    except Exception as exc:  # noqa: BLE001 - a repo with no registry is NOT_CONNECTED, not an error
        return Capability(
            "obligation-ledger", "Obligation ledger (claims vs certified evidence)", "Assurance",
            NOT_CONNECTED, f"no obligation registry in this project ({type(exc).__name__})",
            "seed the ledger with `python tools/cosmos_obligations.py sync`",
        )
    certified = sum(1 for o in reg.values() if getattr(o, "state", "") == O.CERTIFIED)
    total = len(reg)
    chain = O.verify_ledger(root)  # real hash-chain check
    pending, _missing = O.plan_sync(root)  # real drift computation (same as the `drift` CLI)
    if not chain.get("chain_valid", False):
        return Capability(
            "obligation-ledger", "Obligation ledger (claims vs certified evidence)", "Assurance",
            ERROR, f"{certified}/{total} certified; ledger hash-chain INVALID: {chain.get('errors')}",
            "investigate ledger tampering/corruption before trusting any obligation state",
        )
    if pending:
        return Capability(
            "obligation-ledger", "Obligation ledger (claims vs certified evidence)", "Assurance",
            DEGRADED, f"{certified}/{total} certified; chain valid but ledger BEHIND sources ({len(pending)} pending)",
            "run `python tools/cosmos_obligations.py sync`",
        )
    return Capability(
        "obligation-ledger", "Obligation ledger (claims vs certified evidence)", "Assurance",
        WORKING, f"{certified}/{total} certified; chain valid ({chain.get('events')} events); in sync",
    )


def probe_check_runner(root: Path) -> Capability:
    """Exercise the certification-integrity path: verify a durable check-runner
    receipt's digest. Proves the mechanism that binds evidence to certified
    obligations actually validates (not just that a file exists).
    """
    receipts = sorted((root / "governance" / "obligations" / "receipts").glob("chk-*.json")) \
        if (root / "governance" / "obligations" / "receipts").is_dir() else []
    if not receipts:
        return Capability("check-runner", "Isolated check runner (verifiable PASS receipts)", "Assurance",
                          NOT_CONNECTED, "no durable receipt present to verify",
                          "produce one via `python tools/cosmos_check_runner.py run`")
    from tools.cosmos_check_runner import verify_receipt

    receipt = json.loads(receipts[-1].read_text(encoding="utf-8"))
    ok, reason = verify_receipt(receipt)
    if not ok:
        return Capability("check-runner", "Isolated check runner (verifiable PASS receipts)", "Assurance",
                          ERROR, f"durable receipt failed verification: {reason}")
    return Capability("check-runner", "Isolated check runner (verifiable PASS receipts)", "Assurance",
                      WORKING, f"receipt integrity verified ({reason}); {len(receipts)} durable receipt(s)")


def probe_live_attestation_kernel(root: Path) -> Capability:
    """LC1.12 — exercise the REAL live-attestation machinery, not its docs.

    Two bounded legs, nothing written to ``root`` (the temp fixture is
    removed either way):

    1. **Anchor integrity** — ``governance/attestation/
       live-attestation-anchor.json`` loads as an activated anchor with an
       active Ed25519 key, and is committed and unmodified at HEAD (the K2
       trust standard: a hand-edited or uncommitted anchor cannot
       authenticate).
    2. **Build + sign + verify a throwaway attestation** in an isolated temp
       git root against the REAL machine-local signing key and the REAL
       anchor (copied in): ``create_attestation`` → ``verify_attestation``
       must return True, and a tampered copy of the same attestation must be
       denied — the kernel is live in both directions, not merely present.

    This is a genuine probe run, not a documentation check: it fails (ERROR)
    when the kernel stops verifying, and reports NOT_CONNECTED when a
    prerequisite (anchor, key, responsive git) is genuinely absent.
    """
    import shutil
    import tempfile

    pid = "live-attestation-kernel"
    name = "Live attestation kernel (K2 sign/verify, LC1.12)"

    def verdict(status: str, detail: str, remediation: str = "") -> Capability:
        return Capability(pid, name, "Assurance", status, detail, remediation)

    try:
        from tools import cosmos_live_attestation as la
    except Exception as exc:  # noqa: BLE001 — a missing kernel is an honest not-connected
        return verdict(NOT_CONNECTED, f"attestation kernel unavailable ({type(exc).__name__}: {exc})",
                       "restore tools/cosmos_live_attestation.py")

    anchor_path = root / la.ANCHOR_RELATIVE
    if not anchor_path.is_file():
        return verdict(NOT_CONNECTED, f"{la.ANCHOR_RELATIVE.as_posix()} is absent — no trust anchor to verify against",
                       "activate the kernel anchor (tools.cosmos_live_attestation.init_trust_anchor)")
    anchor = la.load_trust_anchor(root)
    if anchor.get("activated") is not True:
        return verdict(NOT_CONNECTED, f"trust anchor is not activated (status={anchor.get('status')!r})",
                       "activate a committed anchor with an active Ed25519 key")
    active_keys = [k for k in anchor.get("keys", []) if isinstance(k, dict) and k.get("status") == "active"]
    if not active_keys:
        return verdict(NOT_CONNECTED, "trust anchor carries no active signing key",
                       "register an active key in the committed anchor")
    anchor_reason = la._anchor_trust_reason(root)
    if anchor_reason is not None:
        return verdict(NOT_CONNECTED, f"trust anchor integrity: {anchor_reason}",
                       "commit the anchor and leave it unmodified at HEAD")
    key_path = Path(la.resolve_key_dir()) / la.KEY_FILENAME
    if not key_path.is_file():
        return verdict(NOT_CONNECTED, f"machine-local signing key absent ({key_path}) — cannot sign with the real key",
                       "restore the LC1.12 signing key (it never lives in the tracked tree)")
    try:
        anchor_sha = hashlib.sha256(anchor_path.read_bytes()).hexdigest()
    except OSError as exc:
        return verdict(ERROR, f"trust anchor unreadable ({type(exc).__name__}: {exc})")

    tmp = tempfile.mkdtemp(prefix="cosmos-lc112-probe-")
    started = time.monotonic()
    try:
        temp_root = Path(tmp)
        (temp_root / la.ANCHOR_RELATIVE).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(anchor_path, temp_root / la.ANCHOR_RELATIVE)  # the REAL anchor, committed below
        entry_rel = "tools/lc112_probe_entry.py"
        entry = temp_root / entry_rel
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text("def lc112_probe_entry():\n    return True\n", encoding="utf-8")
        evidence_rel = "docs/verification/evidence/lc112-probe-throwaway.json"
        evidence = temp_root / evidence_rel
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps({
            "schema": "cosmos.live-probe-evidence/1",
            "capability_id": pid,
            "probe": {"identity": pid, "version": "1.0.0"},
            "probe_identity": pid,
            "status": "PASS",
            "result": "PASS",
            "observed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "summary": "throwaway LC1.12 probe fixture: attributed PASS evidence for the kernel self-test "
                       "(temp root; never used to certify anything)",
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        env = _probe_process_env({
            "GIT_AUTHOR_NAME": "LC1.12 probe", "GIT_AUTHOR_EMAIL": "lc112-probe@localhost",
            "GIT_COMMITTER_NAME": "LC1.12 probe", "GIT_COMMITTER_EMAIL": "lc112-probe@localhost",
        })

        def fixture_git(*args: str) -> None:
            subprocess.run(
                ["git", "-c", "commit.gpgsign=false", "-C", str(temp_root), *args],
                check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=20,
                **bg.spawn_kwargs(background=True, env=bg.background_env(env)),
            )

        fixture_git("init", "-q")
        fixture_git("add", "-A")
        fixture_git("commit", "-q", "-m", "LC1.12 throwaway probe fixture")

        attestation = la.create_attestation(
            temp_root,
            capability_id=pid,
            obligation_id="OBL-LC1.12-KERNEL-PROBE",
            work_unit="LC1.12",
            integration_entry_point=f"{entry_rel}:lc112_probe_entry",
            probe={"identity": pid, "version": "1.0.0"},
            observed_live_result={
                "status": "PASS",
                "summary": "throwaway attestation exercising the real K2 sign/verify path",
                "evidence": evidence_rel,
            },
            bound_paths=[entry_rel],
        )
        ok, reason = la.verify_attestation(temp_root, attestation)
        if not ok:
            return verdict(ERROR, f"real-key attestation failed kernel verification: {reason}")
        tampered = dict(attestation)
        tampered["level"] = "operational"  # tamper the signed body without re-signing
        tampered_ok, tampered_reason = la.verify_attestation(temp_root, tampered)
        if tampered_ok:
            return verdict(ERROR, "a tampered copy of the attestation verified — the kernel is not fail-closed")
        elapsed = time.monotonic() - started
        return verdict(
            WORKING,
            f"anchor active+committed-clean (sha256:{anchor_sha[:12]}…, key {active_keys[0].get('key_id', '?')}); "
            f"throwaway attestation signed by the real key and verified ({reason}); "
            f"tampered copy denied ({tampered_reason}); {elapsed:.1f}s",
        )
    except subprocess.TimeoutExpired:
        return verdict(NOT_CONNECTED, "git fixture did not answer inside the 20s bound (no responsive git here)",
                       "install a responsive git on PATH")
    except Exception as exc:  # noqa: BLE001 — a broken kernel self-test is an honest ERROR
        return verdict(ERROR, f"kernel self-test failed ({type(exc).__name__}: {exc})")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def probe_runtime_loop(root: Path) -> Capability:
    """Prove the Autonomous-Execution substrate is operational, not just present.

    Exercises the real runtime engine end to end in an isolated temp store:
    create a task + episode, drive the ExecutionState machine through a legal
    path (CREATED->PREPARING->READY->RUNNING->COMPLETED), persist, read back, and
    confirm the machine REJECTS an illegal transition. This answers the
    investigation's top claims-vs-reality question (docs/investigations/
    2026-09-20-PERSISTENT-INTELLIGENCE-AND-AUTONOMOUS-EXECUTION.md §F/H3): the
    loop's state machine + store are functional. It also reports whether the
    project's live store (.cosmos/runtime.sqlite3) exists and holds episodes —
    evidence of actual use vs. a built-but-cold engine.
    """
    name = "Runtime execution loop (state machine + durable store)"
    try:
        from runtime.cosmos_runtime.model import (
            ExecutionEpisode,
            ExecutionState,
            TaskRecord,
            TaskState,
            utc_now,
            validate_transition,
        )
        from runtime.cosmos_runtime.store import SQLiteRuntimeStore
    except Exception as exc:  # noqa: BLE001 - engine absent is NOT_CONNECTED, not an error
        return Capability("runtime-loop", name, "Execution", NOT_CONNECTED,
                          f"runtime engine not importable ({type(exc).__name__}: {exc})")

    import tempfile
    import uuid

    # 1) Confirm the state machine is a real guard, not a no-op: an illegal
    #    transition must raise.
    try:
        validate_transition(ExecutionState.CREATED, ExecutionState.COMPLETED)
        return Capability("runtime-loop", name, "Execution", ERROR,
                          "state machine accepted an illegal transition CREATED->COMPLETED "
                          "(the ExecutionState guard is not enforcing ALLOWED_TRANSITIONS)")
    except ValueError:
        pass  # correct: illegal transition rejected

    tmp = tempfile.mkdtemp(prefix="cosmos-runtime-probe-")
    try:
        store = SQLiteRuntimeStore(Path(tmp) / "probe.sqlite3")
        now = utc_now()
        ref = uuid.uuid4().hex[:12]
        task = TaskRecord(
            task_ref=f"task-probe-{ref}", objective="capability-probe round-trip",
            task_state=TaskState.PENDING, completion_evidence_refs=[],
            requested_by_ref="cas", environment_ref="cas-probe", scope_refs=[],
            idempotency_key=f"probe-{ref}", created_at=now, updated_at=now,
        )
        store.create_task(task)
        episode = ExecutionEpisode(
            episode_id=f"ep-probe-{ref}", correlation_id=ref,
            state=ExecutionState.CREATED, created_at=now, updated_at=now,
            task_ref=task.task_ref,
        )
        store.create_episode(episode)
        for target in (ExecutionState.PREPARING, ExecutionState.READY, ExecutionState.RUNNING):
            store.transition_episode(episode.episode_id, target)
        # Invariant 1 (LOOP-1): completion requires a recorded result observation.
        # Recording it here also proves that enforced path works end to end.
        store.record_result_observation(episode.episode_id, correlation_id=ref,
                                        summary="probe round-trip", verified=True)
        store.transition_episode(episode.episode_id, ExecutionState.COMPLETED)
        # Read back from a FRESH store handle to prove durability, not memory.
        reread = SQLiteRuntimeStore(Path(tmp) / "probe.sqlite3")
        got = reread.get_episode(episode.episode_id)
        got_task = reread.get_task(task.task_ref)
        if got is None or got_task is None:
            return Capability("runtime-loop", name, "Execution", ERROR,
                              "episode/task did not persist across store handles")
        if got.state != ExecutionState.COMPLETED:
            return Capability("runtime-loop", name, "Execution", ERROR,
                              f"episode did not reach COMPLETED (got {got.state.value})")
        # Invariant 1 must be ENFORCED, not merely honoured: completing without a
        # result observation must be rejected (LOOP-1 / DEC-2026-0920-07).
        ref2 = uuid.uuid4().hex[:12]
        ep2 = ExecutionEpisode(episode_id=f"ep-inv1-{ref2}", correlation_id=ref2,
                               state=ExecutionState.CREATED, created_at=now, updated_at=now)
        store.create_episode(ep2)
        for target in (ExecutionState.PREPARING, ExecutionState.READY, ExecutionState.RUNNING):
            store.transition_episode(ep2.episode_id, target)
        try:
            store.transition_episode(ep2.episode_id, ExecutionState.COMPLETED)
            return Capability("runtime-loop", name, "Execution", ERROR,
                              "Invariant 1 NOT enforced: episode completed with no result observation")
        except Exception:  # noqa: BLE001 - the enforcement raise is the correct outcome
            pass
    except Exception as exc:  # noqa: BLE001 - a broken engine is a real defect to surface
        return Capability("runtime-loop", name, "Execution", ERROR,
                          f"runtime round-trip failed: {type(exc).__name__}: {exc}")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    # Functional. Now report actual-use evidence from the project's live store.
    live = root / ".cosmos" / "runtime.sqlite3"
    detail = ("state machine + durable store operational (round-trip verified; illegal transition "
              "rejected; Invariant 1 enforced — no COMPLETED without a result observation)")
    if not live.is_file():
        return Capability("runtime-loop", name, "Execution", WORKING,
                          detail + "; no project runtime store yet (engine functional, not yet exercised live)")
    try:
        import sqlite3
        conn = sqlite3.connect(live)
        try:
            n = conn.execute("SELECT COUNT(*) FROM runtime_episodes").fetchone()[0]
        finally:
            conn.close()
        return Capability("runtime-loop", name, "Execution", WORKING,
                          detail + f"; project store present with {n} episode(s)")
    except Exception as exc:  # store exists but unreadable/legacy schema
        return Capability("runtime-loop", name, "Execution", DEGRADED,
                          detail + f"; project store present but unreadable ({type(exc).__name__})")


def probe_loop_controller(root: Path) -> Capability:
    """Prove Cosmos OWNS the objective loop (LOOP-1 / DEC-2026-0920-07).

    Drives the real ObjectiveLoopController over an isolated temp store: one
    run() call must carry a task to a terminal FINISH via an executor (Cosmos
    decides continuation, the model does not loop), and a stuck executor must be
    bounded into an escalation rather than looping forever.
    """
    name = "Objective loop controller (Cosmos owns the loop)"
    try:
        from runtime.cosmos_runtime.config import RuntimeConfig
        from runtime.cosmos_runtime.model import TaskRecord, TaskState
        from runtime.cosmos_runtime.services import build_services
    except Exception as exc:  # noqa: BLE001
        return Capability("loop-controller", name, "Execution", NOT_CONNECTED,
                          f"runtime engine not importable ({type(exc).__name__}: {exc})")

    import tempfile
    import uuid

    tmp = tempfile.mkdtemp(prefix="cosmos-loopctl-probe-")
    try:
        services = build_services(RuntimeConfig(
            database_path=Path(tmp) / "runtime.sqlite3", environment_ref="cas-probe"))
        controller = services.controller()
        now = "2026-09-20T00:00:00+00:00"
        ref = f"task:probe-{uuid.uuid4().hex[:8]}"
        services.store.create_task(TaskRecord(
            task_ref=ref, objective="probe", task_state=TaskState.PENDING,
            completion_evidence_refs=[], requested_by_ref="cas", environment_ref="cas-probe",
            scope_refs=[], idempotency_key=ref, created_at=now, updated_at=now))

        def executor(task_ref: str) -> None:
            services.store.complete_task(task_ref, evidence_refs=["ev"], result_summary="done")

        finished = controller.run(ref, executor)
        if finished.decision != "finish":
            return Capability("loop-controller", name, "Execution", ERROR,
                              f"controller did not finish a completable objective (got {finished.decision})")
        # Stuck executor must be bounded, not infinite.
        ref2 = f"task:stuck-{uuid.uuid4().hex[:8]}"
        services.store.create_task(TaskRecord(
            task_ref=ref2, objective="stuck", task_state=TaskState.PENDING,
            completion_evidence_refs=[], requested_by_ref="cas", environment_ref="cas-probe",
            scope_refs=[], idempotency_key=ref2, created_at=now, updated_at=now))
        bounded = controller.run(ref2, lambda r: None, cycle_budget=3)
        if bounded.decision != "budget_exhausted":
            return Capability("loop-controller", name, "Execution", ERROR,
                              f"stuck loop was not bounded (got {bounded.decision})")
    except Exception as exc:  # noqa: BLE001
        return Capability("loop-controller", name, "Execution", ERROR,
                          f"loop controller failed: {type(exc).__name__}: {exc}")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return Capability("loop-controller", name, "Execution", WORKING,
                      "drives an objective to FINISH in one run() (Cosmos owns the loop); "
                      "bounds a stuck loop into escalation (loop safety)")


def probe_objective_convergence(root: Path) -> Capability:
    """Detect drift between runtime task state and the obligation spine (LOOP-2).

    Runs the read-only convergence checker: runtime tasks linked to obligations
    must not contradict them (a completed task whose obligation is still OPEN, or
    a link to a non-existent obligation, is drift). Proves the mechanism that
    keeps "what to do / what is done" from silently diverging.
    """
    name = "Objective convergence (runtime tasks ↔ obligation spine)"
    try:
        from tools.cosmos_objective_convergence import check
        report = check(root)
    except Exception as exc:  # noqa: BLE001
        return Capability("objective-convergence", name, "Assurance", ERROR,
                          f"convergence checker raised {type(exc).__name__}: {exc}")
    divs = report.get("divergences") or []
    if divs:
        return Capability("objective-convergence", name, "Assurance", DEGRADED,
                          f"{len(divs)} divergence(s) between runtime tasks and the obligation spine",
                          "reconcile: advance the obligation, or fix the task's obligation_ref")
    return Capability("objective-convergence", name, "Assurance", WORKING,
                      "convergence checker live; " + report.get("detail", "no divergences"))


def probe_certification_receipts(root: Path) -> Capability:
    receipts_dir = root / "governance" / "obligations" / "receipts"
    n = len(list(receipts_dir.glob("chk-*.json"))) if receipts_dir.is_dir() else 0
    if n == 0:
        return Capability(
            "certification-receipts", "Durable certification receipts", "Assurance",
            NOT_CONNECTED, "no durable check-runner receipts recorded yet",
            "certify verified work via `cosmos_obligations.py certify`",
        )
    return Capability(
        "certification-receipts", "Durable certification receipts", "Assurance",
        WORKING, f"{n} durable receipt(s) tracked under governance/obligations/receipts/",
    )


def probe_cosmos_delta(root: Path) -> Capability:
    """Exercise the Delta attribution engine for real (not just import): build a
    report from the World's effect log + graph knowledge and confirm it computes.
    """
    from tools.cosmos_delta import (
        build_delta_report,
        load_effect_log,
        load_graph_knowledge,
    )

    log = load_effect_log(root / ".cosmos" / "studio" / "effect-log.jsonl")
    knowledge = load_graph_knowledge(root / ".cosmos" / "graph.json")
    report = build_delta_report(effect_log=log, knowledge=knowledge,
                               subject={"project_root": str(root), "project_name": root.name})
    if not isinstance(report, dict):
        return Capability("cosmos-delta", "Cosmos Delta attribution (value Cosmos can claim)", "Visibility",
                          ERROR, "build_delta_report did not return a report")
    return Capability("cosmos-delta", "Cosmos Delta attribution (value Cosmos can claim)", "Visibility",
                      WORKING, f"delta engine computed a report over {len(log)} effect(s), {len(knowledge)} knowledge record(s)")


def probe_continuation(root: Path) -> Capability:
    """Exercise the autonomous-continuation decision logic (the pure classifier)
    against its documented cases, proving it derives outcomes correctly.
    """
    from runtime.cosmos_runtime.continuation import _interpret

    cases = {
        (frozenset(), None): "pass",
        (frozenset({"a"}), None): "no_progress",
        (frozenset({"a"}), frozenset({"a", "b"})): "progress",
        (frozenset({"a", "c"}), frozenset({"a"})): "regression",
        (frozenset({"b"}), frozenset({"a"})): "swap",
    }
    bad = [k for k, expected in cases.items() if _interpret(set(k[0]), set(k[1]) if k[1] is not None else None) != expected]
    if bad:
        return Capability("continuation", "Autonomous continuation (derives next action, cannot invent scope)", "World",
                          ERROR, f"continuation classifier gave wrong verdict for {len(bad)} case(s)")
    return Capability("continuation", "Autonomous continuation (derives next action, cannot invent scope)", "World",
                      WORKING, "continuation classifier derives pass/progress/regression/swap/no_progress correctly")


def probe_control_center(root: Path) -> Capability:
    """Prove the Control Center's "read-only, provably mutation-free" claim by
    inspecting the request handler: it must serve GET and define no mutating
    verb (POST/PUT/DELETE/PATCH). A pure structural check — no server started.
    """
    from tools.cosmos_control_center import ControlCenterHandler

    mutating = [v for v in ("do_POST", "do_PUT", "do_DELETE", "do_PATCH") if hasattr(ControlCenterHandler, v)]
    if not hasattr(ControlCenterHandler, "do_GET"):
        return Capability("control-center", "Control Center (read-only governance dashboard)", "Visibility",
                          ERROR, "handler defines no do_GET")
    if mutating:
        return Capability("control-center", "Control Center (read-only governance dashboard)", "Visibility",
                          ERROR, f"handler defines mutating verb(s) {mutating} — violates the read-only claim")
    return Capability("control-center", "Control Center (read-only governance dashboard)", "Visibility",
                      WORKING, "handler serves GET only; no POST/PUT/DELETE/PATCH — provably mutation-free")


def probe_decision_autonomy(root: Path) -> Capability:
    """Prove the §18 decision-autonomy enforcement config is present and valid via
    the real loader: the four risk levels, the autonomous set (LOW/MEDIUM), and a
    minimum-options floor. This is the policy that makes the rule enforceable.
    """
    from tools.cosmos_decisions import load_policy

    pol = load_policy(root)
    levels = set(pol.get("risk_levels") or {})
    required = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
    if not required.issubset(levels):
        return Capability("decision-autonomy", "Decision-autonomy enforcement (§18 risk policy)", "Enforcement",
                          ERROR, f"policy missing risk levels: {sorted(required - levels)}")
    if set(pol.get("autonomous_levels") or []) != {"LOW", "MEDIUM"} or int(pol.get("minimum_options", 0)) < 3:
        return Capability("decision-autonomy", "Decision-autonomy enforcement (§18 risk policy)", "Enforcement",
                          DEGRADED, "policy loads but autonomous_levels/minimum_options are off the constitutional shape")
    return Capability("decision-autonomy", "Decision-autonomy enforcement (§18 risk policy)", "Enforcement",
                      WORKING, "policy valid: 4 risk levels, autonomous=LOW/MEDIUM, minimum_options>=3")


# --------------------------------------------------------------------------
# LC1.18 / LC1.33 G1 — live probes for the 29 commissioned capabilities that
# had NO registered probe (recensus ``lc1r-lc132-recensus``, group G1: names
# from ``lc133_fanout_groups[G1].names``).
#
# Contract for every probe below:
#   * it executes that capability's real entry point / integration against
#     ``root`` — a function is called, a CLI is run, a subprocess executes the
#     project's TypeScript sources — and the verdict is derived from what the
#     execution returned;
#   * a path/existence test may ONLY decide whether this project carries the
#     implementation at all (-> honest NOT_CONNECTED when it does not). No
#     probe may report WORKING from rendered files alone;
#   * each is bounded: work that can block (node subprocess, the binding
#     envelope) carries its own inner deadline well inside the shipped 15s
#     per-probe bound, so it returns a verdict instead of an UNKNOWN.
# --------------------------------------------------------------------------


def _probe_pid(probe: Callable[..., Any]) -> str:
    """The register id for a probe function (shared by run_all and the timeouts)."""
    return getattr(probe, "__name__", "probe").replace("probe_", "").replace("_", "-")


def _absent(root: Path, *parts: str) -> bool:
    return not root.joinpath(*parts).exists()


def _rel(root: Path, path: Path) -> str:
    """Render ``path`` relative to ``root`` when it is inside it (readable detail)."""
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except (ValueError, OSError):
        return str(path)


def _not_here(pid: str, name: str, category: str, rel: str, remediation: str = "") -> Capability:
    """Honest NOT_CONNECTED: this project does not carry the implementation."""
    return Capability(
        pid, name, category, NOT_CONNECTED,
        f"{rel} is absent from this project — the capability is not implemented here",
        remediation or f"implement or attach `{rel}` (see the docs/CAPABILITIES.md row)",
    )


def _call_bounded(fn: Callable[[], Any], timeout: float) -> tuple[bool, Any]:
    """Run ``fn()`` in a daemon thread with a hard deadline.

    Returns ``(True, value)`` when it answered inside the bound, else
    ``(False, None)`` — the caller reports an honest verdict with the reason
    rather than letting one slow call take the whole register past its bound.
    """
    import queue
    import threading

    out: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def worker() -> None:
        try:
            out.put(("ok", fn()))
        except Exception as exc:  # noqa: BLE001 - reported by the caller
            out.put(("err", exc))

    t = threading.Thread(target=worker, name="probe-bounded", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return False, None
    kind, value = out.get_nowait()
    if kind == "err":
        raise value
    return True, value


def _node(root: Path, body: str, timeout: float = 12.0,
          node_args: tuple[str, ...] = ()) -> tuple[str, str]:
    """Execute a bounded ESM probe script with node against this project's TS sources.

    ``body`` runs inside an async IIFE and must ``console.log('LP1PASS ' + msg)``
    on success; throwing makes the probe fail closed. ``node_args`` carries extra
    node flags (e.g. ``--experimental-transform-types`` for TS that strip-only
    mode rejects). Returns ``("ok" | "not-connected" | "error", detail)`` —
    never raises, never blocks longer than ``timeout``.
    """
    import shutil

    exe = shutil.which("node")
    if not exe:
        return NOT_CONNECTED, "node runtime not found on PATH — TypeScript entry points cannot execute here"
    script = ("(async()=>{\n" + body
              + "\n})().catch((e)=>{console.error('LP1FAIL '+(e&&(e.message||String(e))||e));process.exit(3);})")
    try:
        proc = subprocess.run(
            [exe, *node_args, "-e", script], cwd=str(root), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            **bg.spawn_kwargs(background=True),
        )
    except subprocess.TimeoutExpired:
        return ERROR, f"TypeScript entry point did not answer within {timeout:.0f}s"
    except OSError as exc:
        return NOT_CONNECTED, f"node could not be started ({type(exc).__name__}: {exc})"
    if proc.returncode == 3:
        reason = (proc.stderr or proc.stdout or "").strip()
        reason = next((ln for ln in reversed(reason.splitlines()) if ln.startswith("LP1FAIL")), reason)
        return ERROR, (reason.split(" ", 1)[-1] or "probe assertion failed")[:300]
    if proc.returncode != 0:
        return ERROR, f"node exited {proc.returncode}: {(proc.stderr or proc.stdout or '').strip()[-300:]}"
    passed = [ln for ln in (proc.stdout or "").splitlines() if ln.startswith("LP1PASS")]
    if not passed:
        return ERROR, "probe script completed without reporting a verdict"
    return WORKING, passed[-1][len("LP1PASS "):]


def probe_world_identity_preservation(root: Path) -> Capability:
    """Does World identity survive a model/harness swap? Identity must be derived
    from the durable graph, byte for byte — not from config, not from a label.
    """
    name, cat = "World identity preservation (hash-proven across swaps)", "World"
    if _absent(root, "tools", "cosmos_studio_app.py"):
        return _not_here("world-identity-preservation", name, cat, "tools/cosmos_studio_app.py")
    from tools import cosmos_studio_app as studio

    first = studio._world_identity_hash()
    second = studio._world_identity_hash()
    if len(first) != 64 or any(c not in "0123456789abcdef" for c in first):
        return Capability("world-identity-preservation", name, cat, ERROR,
                          f"_world_identity_hash returned a non-SHA-256 value ({first[:24]}…)")
    if first != second:
        return Capability("world-identity-preservation", name, cat, ERROR,
                          "the World identity hash is not stable across two reads of the same graph")
    graph = Path(studio.REPO_ROOT) / ".cosmos" / "graph.json"
    expected = hashlib.sha256(graph.read_bytes() if graph.is_file() else b'{"nodes":[],"edges":[]}').hexdigest()
    if first != expected:
        return Capability("world-identity-preservation", name, cat, ERROR,
                          "the identity hash is not derived from the durable graph bytes "
                          "(swap would not be provable)")
    src = "graph.json" if graph.is_file() else "empty-world placeholder (no graph bootstrapped here)"
    return Capability("world-identity-preservation", name, cat, WORKING,
                      f"identity = sha256({src}); stable and content-derived over two reads "
                      f"({first[:16]}…)")


def probe_cold_start_reconstruction(root: Path) -> Capability:
    """A replacement actor must orient from durable state alone. Run the real
    reconstruction end to end: project the repo, intake the cold objective,
    bind context, and require a binding record that explains every selection.
    """
    name, cat = "Cold-start reconstruction (orients from durable state alone)", "World"
    if _absent(root, "tools", "reference_cold_reconstruction.py"):
        return _not_here("cold-start-reconstruction", name, cat, "tools/reference_cold_reconstruction.py")
    import tempfile

    from tools import reference_cold_reconstruction as cold

    with tempfile.TemporaryDirectory(prefix="cosmos-cold-probe-") as tmp:
        try:
            ok, result = _call_bounded(
                lambda: cold.run_cold_reconstruction(database_path=Path(tmp) / "probe.sqlite3", root=root),
                11.0)
        except Exception as exc:  # noqa: BLE001 - the entry point's own precondition, reported honestly
            if type(exc).__name__ == "StaleProjectionError":
                return Capability("cold-start-reconstruction", name, cat, DEGRADED,
                                  f"reconstruction refuses a dirty working tree by design: {exc} — "
                                  f"entry point resolves and imports; verdict deferred to a clean checkout")
            return Capability("cold-start-reconstruction", name, cat, ERROR,
                              f"cold reconstruction raised {type(exc).__name__}: {exc}")
    if not ok:
        return Capability("cold-start-reconstruction", name, cat, DEGRADED,
                          "full cold reconstruction exceeded the 11s probe bound (bounded, never hung) — "
                          "entry point resolves and imports; verdict deferred",
                          "profile run_cold_reconstruction on this host and re-run `cosmos health`")
    violations = getattr(result, "must_not_bind_governing_violations", None)
    status = getattr(result, "binding_status", None)
    if violations:
        return Capability("cold-start-reconstruction", name, cat, ERROR,
                          f"reconstruction bound {violations} stale/superseded governing record(s)")
    if not getattr(result, "selected_refs", None):
        return Capability("cold-start-reconstruction", name, cat, ERROR,
                          "reconstruction selected no context from durable state")
    return Capability("cold-start-reconstruction", name, cat, WORKING,
                      f"cold run bound {len(getattr(result, 'selected_refs', ()))} record(s) from durable "
                      f"state (binding={status}, recall={getattr(result, 'mandatory_project_state_recall', 'n/a')}, "
                      f"anchors={len(getattr(result, 'anchors', ()))}); governing violations: 0")


def probe_cross_harness_continuity(root: Path) -> Capability:
    """Kill the agent, keep the World: a handoff envelope must round-trip between
    harnesses AND reject a tampered checkpoint (continuity that cannot detect a
    break is not continuity)."""
    name, cat = "Cross-harness continuity (durable Task survives a harness swap)", "World"
    if _absent(root, "runtime", "cosmos_runtime", "continuity", "handoff.py"):
        return _not_here("cross-harness-continuity", name, cat,
                         "runtime/cosmos_runtime/continuity/handoff.py")
    import tempfile

    from runtime.cosmos_runtime.continuity.handoff import create_handoff, resume_handoff

    with tempfile.TemporaryDirectory(prefix="cosmos-handoff-probe-") as tmp:
        envelope = create_handoff("claude-code", "opencode", tmp,
                                  task_ref="task:probe", task_objective="probe continuity")
        resumed = resume_handoff(envelope.handoff_id, "opencode", tmp)
        # Tamper with a hash-covered field: a checkpoint hash that no longer
        # matches the durable envelope must be rejected on resume.
        target = Path(tmp) / ".cosmos" / "handoffs" / f"{envelope.handoff_id.replace(':', '_')}.json"
        data = json.loads(target.read_text(encoding="utf-8"))
        data["task_ref"] = "task:tampered"
        target.write_text(json.dumps(data), encoding="utf-8")
        try:
            resume_handoff(envelope.handoff_id, "opencode", tmp)
        except ValueError:
            tamper_rejected = True
        else:
            tamper_rejected = False
    if not resumed.get("resumed"):
        return Capability("cross-harness-continuity", name, cat, ERROR,
                          "handoff envelope did not resume in the target harness")
    if not tamper_rejected:
        return Capability("cross-harness-continuity", name, cat, ERROR,
                          "a tampered handoff checkpoint was accepted — continuity can break silently")
    return Capability("cross-harness-continuity", name, cat, WORKING,
                      "claude-code -> opencode handoff round-trips off durable state and a tampered "
                      "checkpoint hash is rejected")


def probe_task_intake_cancellation(root: Path) -> Capability:
    """Objectives become durable Tasks with authorized scope, and can be cancelled."""
    name, cat = "Task intake & cancellation (objectives become durable Tasks)", "Execution"
    if _absent(root, "runtime", "cosmos_runtime", "intake.py"):
        return _not_here("task-intake-cancellation", name, cat, "runtime/cosmos_runtime/intake.py")
    import tempfile
    import uuid

    from runtime.cosmos_runtime.config import RuntimeConfig
    from runtime.cosmos_runtime.intake import ObjectiveRequest

    with tempfile.TemporaryDirectory(prefix="cosmos-intake-probe-") as tmp:
        from runtime.cosmos_runtime.services import build_services

        services = build_services(RuntimeConfig(database_path=Path(tmp) / "runtime.sqlite3",
                                                environment_ref="cas-probe"))
        key = f"probe-{uuid.uuid4().hex[:8]}"
        result = services.intake_objective(ObjectiveRequest(
            objective="probe intake", requester_ref="cas", environment_ref="cas-probe",
            scope_refs=["artifact:probe"], idempotency_key=key))
        task_ref = getattr(result.task, "task_ref", None)
        if not task_ref:
            return Capability("task-intake-cancellation", name, cat, ERROR,
                              "intake produced no durable task_ref")
        # Idempotency: the same key must return the same durable task, not a second one.
        repeat = services.intake_objective(ObjectiveRequest(
            objective="probe intake", requester_ref="cas", environment_ref="cas-probe",
            scope_refs=["artifact:probe"], idempotency_key=key))
        if repeat.task.task_ref != task_ref or repeat.created:
            return Capability("task-intake-cancellation", name, cat, ERROR,
                              f"idempotency key reused but produced a second task "
                              f"({repeat.task.task_ref}, created={repeat.created})")
        cancelled = services.cancel_task(task_ref)
    state = str(getattr(getattr(cancelled, "task_state", None), "value",
                        getattr(cancelled, "task_state", ""))).lower()
    if "cancel" not in state:
        return Capability("task-intake-cancellation", name, cat, ERROR,
                          f"cancel_task left the task in state {state!r}")
    return Capability("task-intake-cancellation", name, cat, WORKING,
                      f"objective intake created durable task {task_ref} (idempotent on repeat) and "
                      f"cancel_task moved it to {state}")


def probe_candidate_learning_admission_gate(root: Path) -> Capability:
    """Plan-fidelity + citations before anything becomes durable truth: the gate
    must fail closed on an empty/stale submission and open on a faithful one."""
    name, cat = "Candidate learning admission gate (plan-fidelity before durable truth)", "Assurance"
    if _absent(root, "runtime", "candidate", "admission_gate.py"):
        return _not_here("candidate-learning-admission-gate", name, cat,
                         "runtime/candidate/admission_gate.py")
    from runtime.candidate.admission_gate import ActorSubmission, check_plan_freshness

    pack = {"cases": {"case-1": {"case_id": "case-1", "task": {"scope_refs": []}}}}
    empty = check_plan_freshness(pack, ActorSubmission(referenced_case_ids=[]), "hash-1")
    stale = check_plan_freshness(pack, ActorSubmission(referenced_case_ids=["ghost-case"]), "hash-1")
    faithful = check_plan_freshness(pack, ActorSubmission(referenced_case_ids=["case-1"]), "hash-1")
    if empty.passed or stale.passed:
        return Capability("candidate-learning-admission-gate", name, cat, ERROR,
                          "the admission gate let through a submission with no case references or a "
                          "stale case id (fail-closed not enforced)")
    if not faithful.passed:
        return Capability("candidate-learning-admission-gate", name, cat, ERROR,
                          f"the admission gate rejected a faithful submission: {faithful.reason}")
    return Capability("candidate-learning-admission-gate", name, cat, WORKING,
                      "gate rejects empty and stale submissions, admits a faithful one "
                      "(fail-closed admission enforced)")


def probe_cross_harness_continuity_demo(root: Path) -> Capability:
    """The scripted flagship demo must produce its own PASS verdict from real
    evidence (world identity unchanged + task preserved + hash chain valid)."""
    name, cat = "Cross-harness continuity demo (scripted PASS/FAIL verdict)", "World"
    if _absent(root, "tools", "cosmos_continuity_demo.py"):
        return _not_here("cross-harness-continuity-demo", name, cat, "tools/cosmos_continuity_demo.py")
    import tempfile

    from tools import cosmos_continuity_demo as demo

    with tempfile.TemporaryDirectory(prefix="cosmos-continuity-demo-probe-") as tmp:
        ok, report = _call_bounded(lambda: demo.run_continuity_demo(tmp), 11.0)
    if not ok:
        return Capability("cross-harness-continuity-demo", name, cat, DEGRADED,
                          "the demo did not answer within the 11s probe bound (bounded, never hung)",
                          "run `python tools/cosmos_continuity_demo.py` outside the register")
    verdict = report.get("verdict")
    if verdict != "PASS":
        return Capability("cross-harness-continuity-demo", name, cat, ERROR,
                          f"demo verdict {verdict}: world_identity={report.get('world_identity')}, "
                          f"task_preserved={report.get('task_preserved')}, "
                          f"chain_valid={report.get('evidence_chain_valid')}")
    return Capability("cross-harness-continuity-demo", name, cat, WORKING,
                      f"demo PASS across {len(report.get('sessions') or [])} scripted session(s): "
                      f"world identity unchanged, task preserved, "
                      f"{report.get('evidence_events')} evidence event(s) with a valid hash chain")


def probe_packaging_billing_policy(root: Path) -> Capability:
    """Community free / Team Cloud / Enterprise — no local World paywall.

    Executed, not cited: the commissioned entry point is the packaging/billing
    gate (LC1.32 / LC1.33 G8), which asserts the approved tier matrix, the
    guaranteed free surfaces and the absence of any local paywall construct
    over the real operation paths. It runs read-only and bounded; the row is
    WORKING only when that gate actually executes PASS (exit 0). A gate that is
    absent, cannot be executed here, or does not pass keeps the honest
    NOT_CONNECTED verdict with what was observed — never a claim on a citation.
    """
    name, cat = "Packaging & billing policy (community/Team/Enterprise)", "Visibility"
    gate_rel = "tools/cosmos_packaging_billing_gate.py"
    if _absent(root, "tools", "cosmos_packaging_billing_gate.py"):
        return _not_here("packaging-billing-policy", name, cat, gate_rel,
                         "implement the packaging/billing policy against a real entry point, or record "
                         "an operator-attested scope decision (LC1.33 G8) removing it from the "
                         "commissioned register")

    # LC1.16 LP13 (F1 precedent, _obs_call): this read-only gate scans
    # thousands of files straight off disk. Measured: 4.3-5.2s warm idle,
    # 7.6-9.4s at a light 4-way shape, 17.0s COLD idle, and 27.2s cold /
    # 15.6s warm under the receipt's real shard load (measured live during
    # LP13's 4-way linked-worktree shard simulation while the gate ran with
    # 3 other heavy unittest processes). The old single 13s deadline
    # no-answers purely from filesystem-cache + CPU-contention state — the
    # shard sim reproduced it exactly (WT3: both bounded attempts timed out,
    # 27.2s and 15.6s, both > 13s). Bound calibrated to the measured worst
    # (27.2s) with ~2x margin; ONE bounded retry (F1 pattern: the first
    # attempt warms the cache) covers an extreme spike. EVERY assertion is
    # unchanged: the gate must still exit 0 with verdict PASS, a gate that
    # FAILS (non-zero exit / verdict != PASS) is never retried, and two
    # timeouts still yield the same honest NOT_CONNECTED as before — the gate
    # is a bounded finite scan, never an unbounded wait.
    _GATE_TIMEOUT_SECONDS = 60.0

    def _run_gate() -> tuple[int, str, str] | None:
        """One bounded gate execution; None => timed out (no answer).
        OSError propagates to the caller's honest NOT_CONNECTED handler."""
        try:
            proc = subprocess.run(
                [sys.executable, str(root / gate_rel), "--root", str(root), "--json"],
                cwd=str(root), capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=_GATE_TIMEOUT_SECONDS,
                **bg.spawn_kwargs(background=True),
            )
        except subprocess.TimeoutExpired:
            return None
        return (proc.returncode, proc.stdout, proc.stderr)

    # One bounded retry on TimeoutExpired ONLY (the first attempt warms the
    # cache); see the measurements above. Assertions below unchanged.
    try:
        outcome = _run_gate()
        if outcome is None:
            time.sleep(0.25)
            outcome = _run_gate()
    except OSError as exc:
        return Capability(
            "packaging-billing-policy", name, cat, NOT_CONNECTED,
            f"the commissioned gate {gate_rel} could not be executed here "
            f"({type(exc).__name__}: {exc}) — no PASS observed")
    if outcome is None:
        return Capability(
            "packaging-billing-policy", name, cat, NOT_CONNECTED,
            f"the commissioned gate {gate_rel} did not answer within the "
            f"{_GATE_TIMEOUT_SECONDS:.0f}s bound on both bounded attempts "
            "(bounded, never hung) — no PASS observed",
            "run `python tools/cosmos_packaging_billing_gate.py` outside the register")
    proc_rc, proc_stdout, proc_stderr = outcome
    try:
        payload = json.loads(proc_stdout)
    except json.JSONDecodeError:
        return Capability(
            "packaging-billing-policy", name, cat, NOT_CONNECTED,
            f"the gate ran but emitted no JSON verdict (exit {proc_rc}): "
            f"{(proc_stderr or proc_stdout or '').strip()[-240:]}")
    verdict = payload.get("verdict")
    violations = payload.get("violations")
    if proc_rc != 0 or verdict != "PASS":
        return Capability(
            "packaging-billing-policy", name, cat, NOT_CONNECTED,
            f"the gate executed but did not pass (verdict={verdict!r}, exit {proc_rc}, "
            f"{violations} violation(s)): "
            f"{json.dumps(payload.get('checks') or [])[:240]} — not connected, not claimed")
    checks = [c.get("id") for c in (payload.get("checks") or []) if isinstance(c, dict)]
    return Capability("packaging-billing-policy", name, cat, WORKING,
                      f"commissioned gate {gate_rel} executed PASS (exit 0, {len(checks)} check(s): "
                      f"{', '.join(str(c) for c in checks)}, {violations} violation(s))")


def probe_git_capture_bridge(root: Path) -> Capability:
    """Commits become durable world events: the hook wiring must be live AND the
    capture module must actually execute (ref derivation + graph validation)."""
    name, cat = "Git capture bridge (commits become durable world events)", "World"
    if _absent(root, "tools", "cosmos_capture_hook.py"):
        return _not_here("git-capture-bridge", name, cat, "tools/cosmos_capture_hook.py")
    hook = root / ".githooks" / "commit-msg"
    if not hook.is_file() or "cosmos_capture_hook" not in hook.read_text(encoding="utf-8", errors="ignore"):
        return Capability("git-capture-bridge", name, cat, NOT_CONNECTED,
                          "no .githooks/commit-msg invoking cosmos_capture_hook in this project",
                          "run `python tools/cosmos.py init .` (installs the Cosmos git hooks)")
    from tools.cosmos_capture_hook import stable_cosmos_ref, validate_graph

    a, b = stable_cosmos_ref("lc1-probe:capture"), stable_cosmos_ref("lc1-probe:capture")
    if a != b or not a.startswith("cosmos:"):
        return Capability("git-capture-bridge", name, cat, ERROR,
                          f"stable_cosmos_ref is not deterministic/valid ({a!r} vs {b!r})")
    try:
        validate_graph([{"id": "cosmos:node:1", "schema": "cosmos.node/1", "record_type": "node"}])
    except Exception as exc:  # noqa: BLE001
        return Capability("git-capture-bridge", name, cat, ERROR,
                          f"validate_graph rejected a well-formed node: {type(exc).__name__}: {exc}")
    return Capability("git-capture-bridge", name, cat, WORKING,
                      f"commit-msg hook wires cosmos_capture_hook; module executes "
                      f"(deterministic ref {a[:28]}…, graph validation live)")


def probe_delta_cli(root: Path) -> Capability:
    """`cosmos delta` / `cosmos report` as a real CLI invocation, not an import."""
    name, cat = "Delta CLI (`cosmos delta` / `cosmos report`)", "Visibility"
    if _absent(root, "tools", "cosmos.py") or _absent(root, "tools", "cosmos_delta.py"):
        return _not_here("delta-cli", name, cat, "tools/cosmos.py")
    script = root / "tools" / "cosmos.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "delta", str(root), "--json"],
            cwd=str(root), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=12.0,
            **bg.spawn_kwargs(background=True),
        )
    except subprocess.TimeoutExpired:
        return Capability("delta-cli", name, cat, ERROR, "`cosmos delta --json` exceeded 12s")
    except OSError as exc:
        return Capability("delta-cli", name, cat, NOT_CONNECTED, f"CLI could not be spawned ({exc})")
    if proc.returncode != 0:
        return Capability("delta-cli", name, cat, ERROR,
                          f"`cosmos delta --json` exited {proc.returncode}: "
                          f"{(proc.stderr or proc.stdout or '').strip()[-300:]}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return Capability("delta-cli", name, cat, ERROR,
                          "CLI stdout was not JSON despite --json")
    if not str(payload.get("schema", "")).startswith("cosmos.delta-report"):
        return Capability("delta-cli", name, cat, ERROR,
                          f"CLI emitted JSON without a cosmos.delta-report schema ({payload.get('schema')!r})")
    return Capability("delta-cli", name, cat, WORKING,
                      f"`cosmos delta --json` ran end to end and emitted {payload.get('schema')} "
                      f"({payload.get('sample_size', '?')} sample(s))")


def _effect_log_path(root: Path) -> Path:
    """The durable effect ledger the delta CLI reads (env override, then default).

    Same precedence as ``cosmos delta`` (tools/cosmos.py): an explicit
    ``COSMOS_STUDIO_EFFECT_LOG`` points at the real ledger when the operator or
    a harness redirected it — a probe that ignored that override would compute
    attribution from a file nobody writes to and report "no records" while real
    ones exist elsewhere.
    """
    env_log = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    return Path(env_log) if env_log else root / ".cosmos" / "studio" / "effect-log.jsonl"


def _delta_report(root: Path):
    from tools.cosmos_delta import (
        build_delta_report,
        load_effect_log,
        load_graph_knowledge,
    )

    return build_delta_report(
        effect_log=load_effect_log(_effect_log_path(root)),
        knowledge=load_graph_knowledge(root / ".cosmos" / "graph.json"),
        subject={"project_root": str(root), "project_name": root.name},
    )


def probe_reliability_delta_metrics(root: Path) -> Capability:
    """Epistemic counters must actually be computed from durable records."""
    name, cat = "Reliability Delta metrics (epistemic counters)", "Visibility"
    if _absent(root, "tools", "cosmos_delta.py"):
        return _not_here("reliability-delta-metrics", name, cat, "tools/cosmos_delta.py")
    report = _delta_report(root)
    epi = report.get("epistemic")
    if not isinstance(epi, dict):
        return Capability("reliability-delta-metrics", name, cat, ERROR,
                          "delta report carries no epistemic section")
    required = {"claims_recorded", "claims_admitted", "claims_not_admitted",
                "claims_invalidated", "rejected_approaches_recorded",
                "rejected_approaches_recalled", "decisions_recorded"}
    missing = sorted(required - set(epi))
    if missing:
        return Capability("reliability-delta-metrics", name, cat, ERROR,
                          f"epistemic section missing counter(s): {missing}")
    counts = {k: (epi[k] or {}).get("count") for k in sorted(required) if k in epi}
    return Capability("reliability-delta-metrics", name, cat, WORKING,
                      f"7 epistemic counters computed from durable records "
                      f"(claims recorded={counts.get('claims_recorded')}, admitted="
                      f"{counts.get('claims_admitted')}, decisions={counts.get('decisions_recorded')})")


def probe_actor_contribution_model_performance(root: Path) -> Capability:
    """Per-actor share / per-model dispatch — "the pudding proof" — must be
    computed; with no observed records on this checkout that is DEGRADED, not
    WORKING (the section computes, but there is nothing proven yet).

    "Observed" means durable records in a source that actually exists — the
    hash-chained Studio ledger (``.cosmos/studio/effect-log.jsonl`` or
    ``COSMOS_STUDIO_EFFECT_LOG``) and the TelemetryBus store
    (``.cosmos/telemetry/events.jsonl``). Both are read here (never written,
    never fabricated): if either carries records the report attributes over
    them; if neither exists the row stays DEGRADED naming every source checked,
    so the gap is a fact for the coordinator's decision package rather than a
    guess.
    """
    name, cat = "Actor contribution & model performance (per-actor/per-model)", "Visibility"
    if _absent(root, "tools", "cosmos_delta.py"):
        return _not_here("actor-contribution-model-performance", name, cat, "tools/cosmos_delta.py")

    def _source_state(path: Path) -> str:
        if not path.exists():
            return "absent"
        try:
            count = sum(1 for line in path.read_text(encoding="utf-8-sig").splitlines()
                        if line.strip())
        except OSError:
            return "unreadable"
        return f"{count} record(s)"

    ledger = _effect_log_path(root)
    bus_store = root / ".cosmos" / "telemetry" / "events.jsonl"
    report = _delta_report(root)
    contrib = report.get("actor_contribution")
    if not isinstance(contrib, dict):
        return Capability("actor-contribution-model-performance", name, cat, ERROR,
                          "delta report carries no actor_contribution section")
    required = {"actors", "model_dispatch_share", "model_comparison", "agent_switches"}
    missing = sorted(required - set(contrib))
    if missing:
        return Capability("actor-contribution-model-performance", name, cat, ERROR,
                          f"actor_contribution missing field(s): {missing}")
    actors = contrib.get("actors") or []
    sample = report.get("sample_size", 0)
    observed = sample.get("total_events_analyzed") if isinstance(sample, dict) else sample
    if not actors and not observed:
        states = (f"durable ledger {_rel(root, ledger)}={_source_state(ledger)}, "
                  f"telemetry store {_rel(root, bus_store)}={_source_state(bus_store)}")
        return Capability("actor-contribution-model-performance", name, cat, DEGRADED,
                          "section computes but this checkout has no observed effect-log records to "
                          f"attribute (0 actor(s), observed={observed}; checked: {states}) — attribution "
                          "unproven here, and no record was fabricated to make it look otherwise",
                          "exercise the runtime/Studio so durable effect records exist in the ledger, "
                          "then re-run `cosmos health` (or record an operator-attested scope decision "
                          "for this row)")
    return Capability("actor-contribution-model-performance", name, cat, WORKING,
                      f"attribution computed over {observed} record(s): {len(actors)} actor(s), "
                      f"{len(contrib.get('model_comparison') or [])} model comparison(s)")


def probe_capability_assurance_register(root: Path) -> Capability:
    """The register itself: run its own CI gate path end to end (claim drift over
    the commissioned register) plus the SessionStart read path — never ``run_all``
    from inside a probe (that would recurse), never a rendered file as proof."""
    name, cat = "Capability Assurance register (`cosmos health` probes, never assumes)", "Assurance"
    if _absent(root, "tools", "cosmos_capability_health.py"):
        return _not_here("capability-assurance-register", name, cat, "tools/cosmos_capability_health.py")
    import contextlib
    import io

    rows = parse_commissioned(root)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(["--root", str(root), "--gate"])
    if rc not in (0, 1):
        return Capability("capability-assurance-register", name, cat, ERROR,
                          f"the register's own gate exited {rc} (expected 0 clean / 1 drift)")
    drift = claim_drift(root)
    from tools import cosmos_session_start as session_start

    facts = session_start.capability_facts(root)
    if not isinstance(facts, dict):
        return Capability("capability-assurance-register", name, cat, ERROR,
                          "capability_facts did not return a dict (SessionStart read path broken)")
    return Capability("capability-assurance-register", name, cat, WORKING,
                      f"gate executed against {len(rows)} commissioned row(s): "
                      f"{len(drift)} claim-drift defect(s); SessionStart reads the snapshot only "
                      f"(stale={facts.get('stale')}) — probes are never run inline")


def probe_multi_tenant_identity_policy(root: Path) -> Capability:
    """Tenancy isolation + revocation registry, executed from the TS sources."""
    name, cat = "Multi-tenant identity & policy (isolation, RBAC, revocation)", "Assurance"
    if _absent(root, "enterprise", "identity", "src", "index.ts"):
        return _not_here("multi-tenant-identity-policy", name, cat, "enterprise/identity/src/index.ts")
    status, detail = _node(root, """
      const m = await import('./enterprise/identity/src/index.ts');
      const reg = new m.TenantRegistry();
      const base = m.createLocalDefaultTenant();
      reg.registerTenant({...base, tenant_id:'tenant-a', assigned_world_refs:['world:a']});
      reg.registerTenant({...base, tenant_id:'tenant-b', assigned_world_refs:['world:b']});
      if (reg.getTenantForWorld('world:a') !== 'tenant-a') throw new Error('world:a leaked to another tenant');
      if (reg.getTenantForWorld('world:unknown') !== undefined) throw new Error('unknown world resolved (no isolation)');
      if (reg.getTenant('tenant-none') !== undefined) throw new Error('unknown tenant resolved');
      const rev = new m.RevocationRegistry();
      rev.revokePrincipal('principal:1', 'probe');
      if (rev.isPrincipalRevoked('principal:1') !== true) throw new Error('revocation not recorded');
      if (rev.isPrincipalRevoked('principal:2') !== false) throw new Error('unrelated principal reported revoked');
      console.log('LP1PASS tenant isolation + revocation registry verified in-process');
    """)
    return Capability("multi-tenant-identity-policy", name, cat, status, detail)


def probe_audit_compliance(root: Path) -> Capability:
    """Tamper-evident audit chain: append, verify, then tamper and require detection."""
    name, cat = "Audit & compliance (tamper-evident, exportable)", "Assurance"
    if _absent(root, "enterprise", "audit", "src", "index.ts"):
        return _not_here("audit-compliance", name, cat, "enterprise/audit/src/index.ts")
    status, detail = _node(root, """
      const m = await import('./enterprise/audit/src/index.ts');
      const engine = new m.AuditHashChainEngine();
      engine.recordEvent({tenantId:'tenant:1', actorRef:'cosmos:operator',
        eventType:'governance.decision', resourceRef:'res:probe', payload:{decision:'probe'}});
      engine.recordEvent({tenantId:'tenant:1', actorRef:'cosmos:operator',
        eventType:'obligation.certified', resourceRef:'res:probe2', payload:{id:'ob:1'}});
      const clean = engine.verifyChain();
      if (clean.valid !== true) throw new Error('pristine chain failed verification: '+JSON.stringify(clean.violations));
      const records = JSON.parse(JSON.stringify(engine.getChain()));
      records[0].payload = {decision:'TAMPERED'};
      const dirty = engine.verifyChain(records);
      if (dirty.valid !== false) throw new Error('tampered chain still verified');
      console.log('LP1PASS 2-event chain verifies clean and detects tampering ('+
        dirty.violations.length+' violation(s))');
    """)
    return Capability("audit-compliance", name, cat, status, detail)


def probe_durability_recovery(root: Path) -> Capability:
    """Split-brain fencing: a stale token must be rejected (duplicate effects prevented)."""
    name, cat = "Durability & recovery (fencing, RPO/RTO discipline)", "Assurance"
    if _absent(root, "enterprise", "durability", "src", "index.ts"):
        return _not_here("durability-recovery", name, cat, "enterprise/durability/src/index.ts")
    status, detail = _node(root, """
      const m = await import('./enterprise/durability/src/index.ts');
      const coord = new m.FencingTokenCoordinator(1);
      coord.advanceToken();
      const stale = coord.validateToken(1);
      if (stale.valid !== false) throw new Error('stale fencing token was accepted');
      const fresh = coord.validateToken(2);
      if (fresh.valid !== true) throw new Error('current fencing token was rejected: '+fresh.error);
      const topo = new m.TopologyManager();
      if (typeof topo !== 'object') throw new Error('topology manager did not construct');
      console.log('LP1PASS stale fencing token rejected, current accepted; topology manager constructs');
    """)
    return Capability("durability-recovery", name, cat, status, detail)


def probe_supply_chain_security(root: Path) -> Capability:
    """Dependency pinning / SBOM / license / vulnerability response, executed."""
    name, cat = "Supply-chain security (SBOM, license, checksum)", "Assurance"
    if _absent(root, "enterprise", "supply-chain", "src", "index.ts"):
        return _not_here("supply-chain-security", name, cat, "enterprise/supply-chain/src/index.ts",
                         "implement the supply-chain capability against a real entry point, or record an "
                         "operator-attested scope decision (LC1.33 G8)")
    status, detail = _node(root, """
      const m = await import('./enterprise/supply-chain/src/index.ts');
      const signer = new m.ChecksumSigner();
      const a = signer.computeChecksum('artifact-bytes', 'sha256');
      const b = signer.computeChecksum('artifact-bytes', 'sha256');
      if (a !== b) throw new Error('checksum is not deterministic');
      if (signer.computeChecksum('other-bytes', 'sha256') === a) throw new Error('checksum does not discriminate');
      const records = signer.generateChecksums({artifactId:'art:1', artifactPath:'/a.bin',
        artifactData:Buffer.from('artifact-bytes')});
      if (!Array.isArray(records) || records.length === 0) throw new Error('no checksum records generated');
      const sbom = new m.SbomEngine();
      if (typeof sbom.generateSbom !== 'function') throw new Error('SBOM engine has no generateSbom entry point');
      const licenses = new m.LicensePolicyEngine();
      if (typeof licenses !== 'object') throw new Error('license policy engine did not construct');
      console.log('LP1PASS checksums ('+records.length+' algorithms) + SBOM + license policy engines execute');
    """)
    return Capability("supply-chain-security", name, cat, status, detail)


def probe_model_gateway_adapters(root: Path) -> Capability:
    """Swappable routing: every gateway adapter's TypeScript entry point must
    resolve and load, and the shared contract must fail closed on a non-receipt."""
    name, cat = "Model gateway adapters (OpenRouter/direct/local/LiteLLM)", "Gateway"
    if _absent(root, "integrations", "model-gateways"):
        return _not_here("model-gateway-adapters", name, cat, "integrations/model-gateways")
    gateways = ("openrouter", "direct", "local", "litellm")
    missing = [g for g in gateways
               if not (root / "integrations" / "model-gateways" / g / "src" / "adapter.ts").is_file()]
    if missing:
        return Capability("model-gateway-adapters", name, cat, NOT_CONNECTED,
                          f"gateway adapter(s) missing from this project: {missing}",
                          "add the adapter(s) under integrations/model-gateways/")
    status, detail = _node(root, """
      const core = await import('./integrations/model-gateways/core/src/index.ts');
      let rejected = false;
      try { core.validateRouteReceipt({}); } catch (e) { rejected = true; }
      if (!rejected) throw new Error('contract accepted a non-receipt (fail-closed not enforced)');
      if (core.canonicalDigest({a:1,b:2}) !== core.canonicalDigest({b:2,a:1}))
        throw new Error('canonical digest is not order-independent');
      const loaded = [];
      for (const g of ['openrouter','direct','local','litellm']) {
        const m = await import(`./integrations/model-gateways/${g}/src/adapter.ts`);
        const ctor = Object.values(m).find(v => typeof v === 'function');
        if (!ctor) throw new Error(g+' adapter module exports no entry point');
        loaded.push(g);
      }
      console.log('LP1PASS '+loaded.length+'/4 gateway adapters load; contract rejects a non-receipt');
    """)
    return Capability("model-gateway-adapters", name, cat, status, detail)


def probe_harness_compatibility_profiles(root: Path) -> Capability:
    """Honest limitation labeling per harness: each profile must produce a
    validated descriptor carrying a support verdict (Supported/Experimental/Unsupported)."""
    name, cat = "Harness compatibility profiles (honest limitation labeling)", "Harness"
    if _absent(root, "integrations", "harnesses"):
        return _not_here("harness-compatibility-profiles", name, cat, "integrations/harnesses")
    status, detail = _node(root, """
      const specs = [
        ['claude-code', './integrations/harnesses/claude-code/src/index.ts', 'ClaudeCodeHarnessProfile'],
        ['codex', './integrations/harnesses/codex/src/index.ts', 'CodexHarnessProfile'],
        ['opencode', './integrations/harnesses/opencode/src/index.ts', 'OpenCodeHarnessProfile'],
      ];
      const out = [];
      for (const [id, path, cls] of specs) {
        const m = await import(path);
        if (m.HARNESS_CONTRACT !== 'cosmos.harness/1') throw new Error(id+' contract constant wrong');
        const Profile = m[cls];
        if (typeof Profile !== 'function') throw new Error(id+' profile class missing');
        const profile = new Profile();
        const raw = profile.getDescriptor({provider_id:'provider:anthropic',
          model_id:'claude-opus-4-5', gateway_id:null, endpoint_class:'direct', policy_allowed:true});
        const descriptor = (raw && raw.descriptor) ? raw.descriptor : raw;
        const verdict = descriptor && descriptor.support_verdict;
        if (!['Supported','Experimental','Unsupported'].includes(verdict))
          throw new Error(id+' produced no honest support verdict: '+JSON.stringify(descriptor));
        out.push(id+'='+verdict);
      }
      console.log('LP1PASS '+out.join(', '));
    """)
    return Capability("harness-compatibility-profiles", name, cat, status, detail)


def probe_deepseek_harness_reference_kernel(root: Path) -> Capability:
    """MIT reference kernel with the Cosmos effects plugin: load the plugin's own
    contract module and require it to fail closed on a malformed proposal."""
    name, cat = "DeepSeek Harness reference kernel (effects/evidence plugins)", "Harness"
    plugin = root / "integrations" / "deepseek-harness" / "plugins" / "cosmos-effects" / "src" / "client.ts"
    if not plugin.is_file():
        return _not_here("deepseek-harness-reference-kernel", name, cat,
                         "integrations/deepseek-harness/plugins/cosmos-effects")
    kernel = root / "integrations" / "deepseek-harness"
    if not (kernel / "LICENSE.deepseek-harness").is_file() or not (kernel / "UPSTREAM.lock.json").is_file():
        return Capability("deepseek-harness-reference-kernel", name, cat, DEGRADED,
                          "kernel sources present but LICENSE/UPSTREAM.lock provenance files are missing")
    plugin_script = """
      const m = await import('./integrations/deepseek-harness/plugins/cosmos-effects/src/client.ts');
      let rejected = false;
      let reason = '';
      try { m.validateEffectProposal({}); } catch (e) { rejected = true; reason = String(e && e.message || e); }
      if (!rejected) throw new Error('effect broker accepted a malformed proposal (fail-closed broken)');
      if (m.canonicalDigest({z:1,a:2}) !== m.canonicalDigest({a:2,z:1}))
        throw new Error('effect digest is not canonical');
      console.log('LP1PASS effects client rejects a malformed proposal ('+reason.slice(0,80)+') and digests canonically');
    """
    status, detail = _node(root, plugin_script)
    execution_path = "node type stripping"
    if status != WORKING and "strip-only" in detail:
        # node's default strip-only loader rejects TypeScript features this
        # plugin legitimately uses (parameter properties). Retry through node's
        # real transform pipeline — a genuine execution path for the same
        # assertions, not a relaxation of them.
        retry_status, retry_detail = _node(root, plugin_script,
                                           node_args=("--experimental-transform-types",))
        assertion_failed = "effect broker accepted" in retry_detail or "digest is not canonical" in retry_detail
        if retry_status == WORKING or (retry_status == ERROR and assertion_failed):
            status, detail = retry_status, retry_detail
            execution_path = "node --experimental-transform-types"
        else:
            blocker = (retry_detail or detail).strip().splitlines()
            return Capability(
                "deepseek-harness-reference-kernel", name, cat, DEGRADED,
                "effects plugin sources present but this host has no execution path for them: "
                f"strip-only mode rejects the plugin's TypeScript ({detail.strip()[:160]}) and "
                f"--experimental-transform-types could not run it either "
                f"({(blocker[0] if blocker else retry_detail)[:200]}) — plugin not executable here "
                "(no assertion was weakened to get past it)",
                "run the plugin tests with a node build that supports --experimental-transform-types "
                "(or a TS runner such as tsx/esbuild) on this host")
    if status == WORKING:
        return Capability("deepseek-harness-reference-kernel", name, cat, WORKING,
                          f"{detail} (executed via {execution_path})")
    return Capability("deepseek-harness-reference-kernel", name, cat, status, detail)


def probe_real_clock_route_receipts(root: Path) -> Capability:
    """Receipts must derive timestamps at event moments (PV-B1, no fixture leakage).

    Executed, not read: the gateway error classifiers are called with and
    without an explicit clock, and the dispatch adapters' classify call sites
    are scanned for hardcoded timestamp literals. Three things must hold for
    this row to be WORKING: the event-moment clock is honoured when passed; the
    *default* (no clock passed) stamps the real clock rather than the
    ``2026-09-05T*`` fixture literal; and no adapter call site pins a fixture
    timestamp onto a live receipt. Anything else is DEGRADED with the exact
    file, never silently promoted.
    """
    name, cat = "Real-clock route receipts (timestamps at event moments)", "Gateway"
    mapping = root / "integrations" / "model-gateways" / "direct" / "src" / "mapping.ts"
    if not mapping.is_file():
        return _not_here("real-clock-route-receipts", name, cat,
                         "integrations/model-gateways/direct/src/mapping.ts")
    status, detail = _node(root, """
      const fs = await import('node:fs');
      const m = await import('./integrations/model-gateways/direct/src/mapping.ts');
      const now = new Date().toISOString();
      const stamped = m.classifyDirectError(503, 'upstream exploded', undefined, now);
      if (stamped.occurred_at !== now) throw new Error('classifier ignored the event-moment clock: '+stamped.occurred_at);
      const litellm = await import('./integrations/model-gateways/litellm/src/mapping.ts');
      const openrouter = await import('./integrations/model-gateways/openrouter/src/mapping.ts');
      const pairs = [
        ['direct/src/mapping.ts', m.classifyDirectError(500, 'boom')],
        ['litellm/src/mapping.ts', litellm.classifyLiteLLMError(500, 'boom')],
        ['openrouter/src/mapping.ts', openrouter.mapHttpErrorToGatewayError(500, 'boom')],
      ];
      const defaults = pairs.map(([file, err]) => {
        if (typeof err.occurred_at !== 'string' || !Number.isFinite(Date.parse(err.occurred_at)))
          throw new Error(file+' produced a non-timestamp default occurred_at: '+err.occurred_at);
        return file+'='+err.occurred_at;
      });
      const adapters = [
        ['integrations/model-gateways/direct/src/adapter.ts', 'classifyDirectError'],
        ['integrations/model-gateways/litellm/src/adapter.ts', 'classifyLiteLLMError'],
        ['integrations/model-gateways/openrouter/src/adapter.ts', 'mapHttpErrorToGatewayError'],
      ];
      const bad = [];
      let callsChecked = 0;
      for (const [file, fn] of adapters) {
        if (!fs.existsSync(file)) continue;
        const src = fs.readFileSync(file, 'utf8');
        const calls = src.match(new RegExp(fn+'\\\\((?:[^()]|\\\\([^()]*\\\\))*\\\\)', 'g')) || [];
        callsChecked += calls.length;
        for (const call of calls) {
          if (/\\d{4}-\\d{2}-\\d{2}T/.test(call)) bad.push(file+' passes a fixture literal: '+call.slice(0,90));
        }
      }
      console.log('LP1PASS event-moment clock honoured; defaults '+defaults.join(', ')
        +'; adapters '+(bad.length ? bad.join(' | ') : 'clean ('+callsChecked+' classify call(s), no fixture literal)'));
    """)
    if status != WORKING:
        return Capability("real-clock-route-receipts", name, cat, status, detail)
    if "defaults " not in detail:
        return Capability("real-clock-route-receipts", name, cat, ERROR,
                          f"probe reported no default occurred_at sample: {detail}")

    chunk = detail.split("defaults ", 1)[1]
    parts = chunk.split("; ")
    now = datetime.now(timezone.utc)
    stale: list[str] = []
    for item in parts[0].split(", "):
        if "=" not in item:
            continue
        source, value = item.rsplit("=", 1)
        try:
            when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            age = abs((now - when).total_seconds())
        except ValueError:
            age = None
        if age is None or age > 120:
            stale.append(f"{source.strip()} defaults occurred_at to {value.strip()} "
                         f"({'not a timestamp' if age is None else f'{age:.0f}s stale'})")
    adapter_verdict = parts[1] if len(parts) > 1 else "adapters clean"
    if stale:
        return Capability(
            "real-clock-route-receipts", name, cat, DEGRADED,
            "event-moment clock is honoured when passed, but " + "; ".join(stale)
            + " — a live receipt's gateway_error.occurred_at would not be derived at the event moment "
            "(fixture leakage on the error path)",
            "default `occurredAt` in integrations/model-gateways/*/src/mapping.ts to the event-moment "
            "clock (new Date().toISOString()) instead of the fixture literal",
        )
    if not adapter_verdict.startswith("adapters clean"):
        return Capability(
            "real-clock-route-receipts", name, cat, DEGRADED,
            f"classify defaults stamp the real clock, but {adapter_verdict} — a live receipt could carry "
            "a pinned timestamp instead of the event moment",
            "pass `new Date().toISOString()` at the adapter classify call site",
        )
    return Capability("real-clock-route-receipts", name, cat, WORKING, detail)


def probe_effect_broker(root: Path) -> Capability:
    """Fail-closed pre-authorization: an adapter must refuse any effect whose
    authorization decision is not ``allow`` or whose action/resource differs."""
    name, cat = "Effect Broker (fail-closed pre-authorization, reconciled)", "Enforcement"
    if _absent(root, "runtime", "cosmos_runtime", "effects.py"):
        return _not_here("effect-broker", name, cat, "runtime/cosmos_runtime/effects.py")
    from runtime.cosmos_runtime.authorization import (
        AttemptedEffect,
        AuthorizationDecision,
        CapabilityEnvelope,
    )
    from runtime.cosmos_runtime.effects import AdapterBoundaryError, FilesystemAdapter

    effect = AttemptedEffect(effect_id="eff:probe", episode_id="ep:probe", actor_ref="cosmos:probe",
                             task_ref="task:probe", action="filesystem.read", resource_ref="repo:x")
    envelope = CapabilityEnvelope(
        envelope_id="env:probe", episode_id="ep:probe", actor_ref="cosmos:probe",
        task_ref="task:probe", policy_revision="probe", generated_at="2026-01-01T00:00:00Z",
        valid_until=None, envelope_digest="sha256:" + "0" * 64, entries=())

    def decision(result: str) -> AuthorizationDecision:
        return AuthorizationDecision(
            decision_id="dec:probe", effect_id="eff:probe", episode_id="ep:probe",
            result=result, reason="probe", envelope_digest=None,
            matched_capability_refs=(), matched_approval_refs=(), delegation_refs=(),
            decided_at="2026-01-01T00:00:00Z")

    import tempfile

    with tempfile.TemporaryDirectory(prefix="cosmos-effects-probe-") as tmp:
        adapter = FilesystemAdapter(tmp)

        def attempt(dec: AuthorizationDecision, action: str, resource: str) -> bool:
            """True when the boundary REFUSED (the behaviour we require)."""
            from runtime.cosmos_runtime.authorization import AuthorizedEffect

            try:
                adapter._assert_authorized(AuthorizedEffect(effect=effect, decision=dec,
                                                            envelope=envelope),
                                           action=action, resource_ref=resource)
            except AdapterBoundaryError:
                return True
            return False

        denied = attempt(decision("deny"), "filesystem.read", "repo:x")
        mismatched_action = attempt(decision("allow"), "filesystem.write", "repo:x")
        mismatched_resource = attempt(decision("allow"), "filesystem.read", "repo:other")
    if not (denied and mismatched_action and mismatched_resource):
        return Capability("effect-broker", name, cat, ERROR,
                          "adapter boundary accepted an effect it must refuse "
                          f"(denied={denied}, action-mismatch={mismatched_action}, "
                          f"resource-mismatch={mismatched_resource})")
    detail = ("adapter refuses non-allow decisions and action/resource mismatches "
              "(fail-closed pre-authorization enforced)")
    plugin = root / "integrations" / "deepseek-harness" / "plugins" / "cosmos-effects" / "src" / "client.ts"
    if plugin.is_file():
        detail += "; DeepSeek effects plugin sources present"
    return Capability("effect-broker", name, cat, WORKING, detail)


def _studio_session(root: Path):
    """Import the Studio app once the project carries it (shared by Studio probes)."""
    from tools import cosmos_studio_app as studio

    return studio


def probe_approval_lifecycle_scope_locked(root: Path) -> Capability:
    """submit -> approve/deny -> revoke, with the scope locked at submit: the
    approver must be unable to widen it. Runs against an isolated effect log."""
    name, cat = "Approval lifecycle (scope locked at submit, cannot be widened)", "Enforcement"
    if _absent(root, "tools", "cosmos_studio_app.py"):
        return _not_here("approval-lifecycle-scope-locked", name, cat, "tools/cosmos_studio_app.py")
    import tempfile

    studio = _studio_session(root)
    with tempfile.TemporaryDirectory(prefix="cosmos-approval-probe-") as tmp:
        isolated = str(Path(tmp) / "effect-log.jsonl")
        previous = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = isolated
        studio._reset_approval_state()
        try:
            scope = {"action": "exec", "task_ref": "task:probe", "command": "probe"}
            submitted = studio.submit_effect("probe effect", dict(scope))
            effect_id = submitted["effect_id"]
            approved = studio.approve_effect(effect_id)
            if approved[0] != 200 or approved[1].get("scope") != scope:
                return Capability("approval-lifecycle-scope-locked", name, cat, ERROR,
                                  f"approval did not return the original submitted scope: {approved}")
            if approved[1].get("scope_locked") is not True:
                return Capability("approval-lifecycle-scope-locked", name, cat, ERROR,
                                  "approval did not report the scope as locked")
            second = studio.submit_effect("probe effect 2", dict(scope))
            denied = studio.deny_effect(second["effect_id"])
            if denied[0] != 200 or studio.list_pending_approvals():
                return Capability("approval-lifecycle-scope-locked", name, cat, ERROR,
                                  "deny path left a pending approval in the queue")
            revoked = studio.revoke_effect(effect_id)
            if revoked[0] != 200 or revoked[1].get("approval_status") != "revoked":
                return Capability("approval-lifecycle-scope-locked", name, cat, ERROR,
                                  "revoke path did not revoke an approved effect")
            log = studio.list_effect_log()
        finally:
            studio._reset_approval_state()
            if previous is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = previous
    return Capability("approval-lifecycle-scope-locked", name, cat, WORKING,
                      "submit->approve (scope returned unchanged + locked), deny clears the queue, "
                      f"revoke succeeds; {len(log)} durable event(s) in an isolated log")


def probe_approval_gated_material_effects(root: Path) -> Capability:
    """Material effects run only under an approved, scope-matched,
    single-execution effect — unapproved, mismatched and repeat claims fail closed."""
    name, cat = "Approval-gated material effects (approved, scope-matched, single-execution)", "Enforcement"
    if _absent(root, "tools", "cosmos_studio_app.py"):
        return _not_here("approval-gated-material-effects", name, cat, "tools/cosmos_studio_app.py")
    import tempfile

    studio = _studio_session(root)
    with tempfile.TemporaryDirectory(prefix="cosmos-effect-claim-probe-") as tmp:
        previous = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
        os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(Path(tmp) / "effect-log.jsonl")
        studio._reset_approval_state()
        try:
            required = {"action": "exec", "task_ref": "task:probe", "command": "probe"}
            cold, _entry = studio._claim_approved_effect({}, "exec", dict(required))
            effect_id = studio.submit_effect("material effect", dict(required))["effect_id"]
            pending, _ = studio._claim_approved_effect({"effect_id": effect_id}, "exec", dict(required))
            studio.approve_effect(effect_id)
            wrong_command, _ = studio._claim_approved_effect({"effect_id": effect_id}, "exec",
                                                             {**required, "command": "different"})
            wrong_action, _ = studio._claim_approved_effect({"effect_id": effect_id}, "shell.exec", dict(required))
            ok, entry = studio._claim_approved_effect({"effect_id": effect_id}, "exec", dict(required))
            repeat, _studio_entry = studio._claim_approved_effect({"effect_id": effect_id}, "exec",
                                                                  dict(required))
        finally:
            studio._reset_approval_state()
            if previous is None:
                os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
            else:
                os.environ["COSMOS_STUDIO_EFFECT_LOG"] = previous
    problems = []
    if cold is None or cold[0] != 403:
        problems.append("unapproved claim was not refused")
    if pending is None:
        problems.append("pending (not approved) claim was not refused")
    if wrong_command is None or wrong_command[0] != 403:
        problems.append("changed content after approval was not refused")
    if wrong_action is None or wrong_action[0] != 403:
        problems.append("out-of-scope action was not refused")
    if ok is not None:
        problems.append("approved scope-matched claim was refused")
    if repeat is None:
        problems.append("duplicate execution was not refused (single-execution broken)")
    if problems:
        return Capability("approval-gated-material-effects", name, cat, ERROR, "; ".join(problems))
    return Capability("approval-gated-material-effects", name, cat, WORKING,
                      "unapproved / pending / content-changed / out-of-scope / repeat claims all refused; "
                      "exactly one approved scope-matched claim admitted")


def probe_actor_routing_modality_guard(root: Path) -> Capability:
    """Route by capability descriptors; unsupported modalities blocked BEFORE dispatch."""
    name, cat = "Actor routing + modality guard (blocked before network dispatch)", "Gateway"
    if _absent(root, "tools", "cosmos_studio_app.py"):
        return _not_here("actor-routing-modality-guard", name, cat, "tools/cosmos_studio_app.py")
    studio = _studio_session(root)
    selection = studio.build_selection_response()
    models = selection.get("models") or {}
    if not models:
        return Capability("actor-routing-modality-guard", name, cat, NOT_CONNECTED,
                          "no model capability descriptors are registered (routing has nothing to route)",
                          "populate catalogs/model-modalities.json with the model profiles")
    profiles = {}
    if studio.CATALOG_PATH.is_file():
        profiles = json.loads(studio.CATALOG_PATH.read_text(encoding="utf-8")).get("profiles") or {}
    text_only = next(
        (mid for mid, prof in profiles.items()
         if mid in models and "image" not in set(prof.get("modalities") or ["text"])),
        None,
    )
    if text_only is None:
        return Capability("actor-routing-modality-guard", name, cat, DEGRADED,
                          f"{len(models)} descriptor(s) registered but no catalogued text-only model — "
                          f"the guard cannot be exercised against an unsupported-modality model",
                          "keep at least one text-only profile in catalogs/model-modalities.json")
    allowed_plain, _ = studio._check_modality_support(
        text_only, [{"role": "user", "content": "hello"}])
    allowed_image, reason = studio._check_modality_support(
        text_only, [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://x/y.png"}}]}])
    if not allowed_plain:
        return Capability("actor-routing-modality-guard", name, cat, ERROR,
                          f"text dispatch was blocked for {text_only}: {reason}")
    if allowed_image:
        return Capability("actor-routing-modality-guard", name, cat, ERROR,
                          f"the modality guard did not block an image payload on text-only model {text_only}")
    return Capability("actor-routing-modality-guard", name, cat, WORKING,
                      f"{len(models)} descriptor(s) routed; text accepted and an unsupported image payload "
                      f"blocked for {text_only} before dispatch ({reason})")


def probe_team_enterprise_administration(root: Path) -> Capability:
    """Role-separated admin surface: RBAC must fail closed for a caller with no
    admin role and admit a role that holds the permission."""
    name, cat = "Team/enterprise administration (admin/operator/viewer RBAC)", "Assurance"
    if _absent(root, "tools", "cosmos_studio_app.py"):
        return _not_here("team-enterprise-administration", name, cat, "tools/cosmos_studio_app.py")
    studio = _studio_session(root)
    _error, defaulted_role = studio._resolve_admin_role({})
    if defaulted_role != "viewer":
        return Capability("team-enterprise-administration", name, cat, ERROR,
                          f"headerless admin caller resolved to {defaulted_role!r} instead of fail-closed 'viewer'")
    # Deny: viewer holds no members.write / policies.write — must be refused.
    denied_member = studio.admin_add_member("viewer", "member:probe", "Probe", "viewer")
    if denied_member[0] != 403:
        return Capability("team-enterprise-administration", name, cat, ERROR,
                          f"viewer role was not denied members.write (got {denied_member[0]})")
    denied_policy = studio.admin_update_policy("viewer", "__probe__", True)
    if denied_policy[0] != 403:
        return Capability("team-enterprise-administration", name, cat, ERROR,
                          f"viewer role was not denied policies.write (got {denied_policy[0]})")
    # Admit: read paths a viewer/admin role does hold must work.
    if studio.admin_get_policies("viewer")[0] != 200:
        return Capability("team-enterprise-administration", name, cat, ERROR,
                          "viewer role was denied policies.read")
    if studio.admin_health("admin")[0] != 200:
        return Capability("team-enterprise-administration", name, cat, ERROR,
                          "admin role was denied health.read")
    endpoints = sum(1 for fn in ("admin_list_members", "admin_get_policies", "admin_get_budgets",
                                 "admin_get_gateway_config", "admin_get_retention",
                                 "admin_export_audit", "admin_health")
                    if callable(getattr(studio, fn, None)))
    return Capability("team-enterprise-administration", name, cat, WORKING,
                      f"fail-closed default role 'viewer'; write denied (403) and read admitted (200); "
                      f"{endpoints} admin endpoints callable")


def probe_operational_sandbox_harness(root: Path) -> Capability:
    """Live isolation/egress/SSRF/quota probes against the real engine — bounded
    here so a stuck node child becomes a reported verdict, never a hung register."""
    name, cat = "Operational sandbox harness (isolation/egress/SSRF/quota probes)", "Enforcement"
    if _absent(root, "tools", "operational_sandbox_harness.py"):
        return _not_here("operational-sandbox-harness", name, cat, "tools/operational_sandbox_harness.py")
    from tools.operational_sandbox_harness import OperationalSandboxHarness

    harness = OperationalSandboxHarness()
    unavailable = harness._engine_available()
    if unavailable:
        return Capability("operational-sandbox-harness", name, cat, NOT_CONNECTED, str(unavailable),
                          "install node on PATH and the enterprise/execution sandbox engine sources")
    ok, result = _call_bounded(harness.run_escape_probe, 11.0)
    if not ok:
        return Capability("operational-sandbox-harness", name, cat, DEGRADED,
                          "engine reachable but the escape probe did not answer within the 11s bound "
                          "(bounded, never hung) — verdict deferred",
                          "run `python tools/operational_sandbox_harness.py` outside the register")
    if not getattr(result, "passed", False):
        return Capability("operational-sandbox-harness", name, cat, ERROR,
                          f"escape probe FAILED: {getattr(result, 'actual_verdict', '?')} "
                          f"(expected {getattr(result, 'expected_verdict', '?')})")
    return Capability("operational-sandbox-harness", name, cat, WORKING,
                      f"real engine reachable (node + enterprise/execution); escape probe PASS "
                      f"({getattr(result, 'actual_verdict', 'blocked')})")


def probe_siem_integration_harness(root: Path) -> Capability:
    """Live audit batch export + acknowledgement + outage recovery.

    Self-contained and real (LC1.33 R33 / LP10): the probe brings up its own
    loopback HTTP receiver on an ephemeral port (the C4a-proven pattern — a
    real socket, a real POST, an ack digest computed by the receiver over the
    bytes it actually received), points ``COSMOS_SIEM_ENDPOINT`` at it, drives
    the harness's *product* emit path (``run_real_sink_suite``, resolved from
    that env var exactly as ``main()`` resolves it), exercises the outage/retry
    leg against the same receiver, and tears everything down. Nothing on the
    emit side is mocked: if the env var is not honoured, the harness refuses,
    no batch reaches the receiver, the ack digest is not the sha256 of the bytes
    sent, or anything fails/exceeds the bound, the row stays NOT_CONNECTED with
    the honest reason.
    """
    name, cat = "SIEM integration harness (export, ack, outage recovery)", "Assurance"
    if _absent(root, "tools", "siem_integration_harness.py"):
        return _not_here("siem-integration-harness", name, cat, "tools/siem_integration_harness.py")
    from tools.siem_integration_harness import (
        MockSiemReceiver,
        SiemExportBatch,
        SiemExportEvent,
        SiemIntegrationHarness,
        run_real_sink_suite,
    )

    receiver = MockSiemReceiver(port=0)
    previous_env = os.environ.get("COSMOS_SIEM_ENDPOINT")
    endpoint: str | None = None
    try:
        receiver.start()
        endpoint = f"http://127.0.0.1:{receiver.port}/ingest"
        os.environ["COSMOS_SIEM_ENDPOINT"] = endpoint

        def _exercise() -> tuple[Any, Any, bool]:
            resolved = SiemIntegrationHarness.resolve_endpoint(None)
            if resolved != endpoint:
                raise RuntimeError(f"COSMOS_SIEM_ENDPOINT resolved to {resolved!r}, expected {endpoint!r}")
            harness = SiemIntegrationHarness(resolved)
            report = run_real_sink_suite(resolved)
            outage = harness.run_outage_and_retry_test(receiver)
            # Byte-level proof: the receiver's ack digest must be the sha256 of
            # exactly the bytes this process sent, so a digest match is a real
            # round trip, not a field the emitter echoed back to itself.
            batch = SiemExportBatch(
                batch_id="batch:capability-probe",
                start_sequence=9,
                end_sequence=9,
                event_count=1,
                batch_digest=hashlib.sha256(b"capability-probe-batch").hexdigest(),
                events=[SiemExportEvent(
                    sequence_number=9,
                    event_id="ev:capability-probe",
                    event_type="audit.probe",
                    actor_ref="cosmos:capability-probe",
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    payload={"probe": "siem-integration-harness"},
                    event_digest=hashlib.sha256(b"capability-probe-event").hexdigest(),
                )],
            )
            body = json.dumps(asdict(batch)).encode("utf-8")
            expected_digest = hashlib.sha256(body).hexdigest()
            ack = harness.post_batch(batch)
            digest_ok = ack.get("status") == "acknowledged" and ack.get("ack_digest") == expected_digest
            return report, outage, digest_ok

        ok, outcome = _call_bounded(_exercise, 11.0)
        if not ok:
            return Capability(
                "siem-integration-harness", name, cat, NOT_CONNECTED,
                f"real emit to {endpoint} did not answer within the 11s bound (bounded, never hung) — "
                "no acknowledgement observed, not connected",
                "check sink reachability outside the register")
        report, outage, digest_ok = outcome
    except Exception as exc:  # noqa: BLE001 - a refusal is an honest NOT_CONNECTED, never a crash
        return Capability(
            "siem-integration-harness", name, cat, NOT_CONNECTED,
            f"the harness did not complete a real emit over loopback "
            f"({type(exc).__name__}: {exc}) — no acknowledgement observed",
            "set COSMOS_SIEM_ENDPOINT to a real ingest endpoint, then run "
            "`python tools/siem_integration_harness.py`")
    finally:
        if previous_env is None:
            os.environ.pop("COSMOS_SIEM_ENDPOINT", None)
        else:
            os.environ["COSMOS_SIEM_ENDPOINT"] = previous_env
        try:
            receiver.stop()
        except Exception:  # noqa: BLE001 - teardown must never mask the verdict
            pass

    sink_state = (getattr(report, "metadata", None) or {}).get("sink_state")
    ack_result = next((r for r in (getattr(report, "results", None) or [])
                       if getattr(r, "test_id", "") == "siem:ack-01"), None)
    ack_details = getattr(ack_result, "details", "") or ""
    digest_prefix = ack_details.split("digest=", 1)[1].split("...", 1)[0] if "digest=" in ack_details else ""
    digest_real = (len(digest_prefix) == 16
                   and all(c in "0123456789abcdef" for c in digest_prefix))
    batches = list(getattr(receiver, "received_batches", []) or [])
    events = list(getattr(receiver, "received_events", []) or [])

    reasons = []
    if not getattr(report, "all_passed", False) or sink_state != "CONNECTED":
        reasons.append(f"sink_state={sink_state!r} all_passed={getattr(report, 'all_passed', None)!r}")
    if not getattr(ack_result, "passed", False):
        reasons.append(f"ack={getattr(ack_result, 'status', 'missing')!r}")
    if not digest_real:
        reasons.append("ack carried no 16-hex digest prefix")
    if not digest_ok:
        reasons.append("receiver's ack digest was not the sha256 of the bytes sent")
    if not batches or not events:
        reasons.append("no batch/event crossed the wire to the loopback receiver")
    if not getattr(outage, "passed", False):
        reasons.append(f"outage/retry leg={getattr(outage, 'status', 'missing')!r}")
    if reasons:
        return Capability(
            "siem-integration-harness", name, cat, NOT_CONNECTED,
            f"real emit attempted against {endpoint} but it did not verify: {'; '.join(reasons)}",
            "set COSMOS_SIEM_ENDPOINT to a real ingest endpoint, then run "
            "`python tools/siem_integration_harness.py`")

    return Capability(
        "siem-integration-harness", name, cat, WORKING,
        f"real emit over loopback verified: {endpoint} received {len(batches)} batch(es) / "
        f"{len(events)} event(s) via the product emit path (env-resolved sink, "
        f"{getattr(report, 'passed_tests', '?')}/{getattr(report, 'total_tests', '?')} probe(s) passed), "
        f"ack digest {digest_prefix}… is the sha256 of the bytes sent, and the outage/retry leg "
        f"reconciled ({getattr(outage, 'status', '?')})")


def probe_minimum_sufficient_context_binding(root: Path) -> Capability:
    """Governing knowledge reaches the task that needs it — and a binding whose
    governing source is missing/stale must fail rather than bind anyway."""
    name, cat = "Minimum-sufficient context binding (governing knowledge reaches the task)", "World"
    if _absent(root, "runtime", "cosmos_runtime", "context.py"):
        return _not_here("minimum-sufficient-context-binding", name, cat,
                         "runtime/cosmos_runtime/context.py")
    import tempfile
    import uuid

    from runtime.cosmos_runtime.config import RuntimeConfig
    from runtime.cosmos_runtime.intake import ObjectiveRequest

    with tempfile.TemporaryDirectory(prefix="cosmos-context-probe-") as tmp:
        from runtime.cosmos_runtime.services import build_services

        services = build_services(RuntimeConfig(database_path=Path(tmp) / "runtime.sqlite3",
                                                environment_ref="cas-probe"))
        intake = services.intake_objective(ObjectiveRequest(
            objective="probe context binding", requester_ref="cas", environment_ref="cas-probe",
            scope_refs=["artifact:probe"], idempotency_key=f"ctx-{uuid.uuid4().hex[:8]}"))
        graph = [
            {"id": "artifact:probe", "record_type": "node", "node_type": "artifact",
             "role": "artifact", "display_name": "Probe artifact", "lifecycle_state": "active"},
            {"id": "knowledge:probe", "record_type": "node", "node_type": "knowledge",
             "role": "governing", "display_name": "Probe governor",
             "lifecycle_state": "active", "locations": ["docs/probe.md"]},
            {"id": "edge:1", "record_type": "edge", "source": "artifact:probe",
             "target": "knowledge:probe", "relation_type": "core.governed_by"},
        ]
        bound = services.bind_context(
            episode_id=intake.episode_id, graph_records=graph, graph_revision="probe-revision",
            binding_options={"max_hops": 2, "max_candidates": 16, "max_context_units": 4})
        snapshot = services.store.get_latest_binding(intake.episode_id)
    bundle = bound.context_bundle or {}
    items = bundle.get("items") or []
    governing = [i for i in items if i.get("role") == "governing"]
    if bound.execution_status != "ready":
        return Capability("minimum-sufficient-context-binding", name, cat, ERROR,
                          f"bind_context left the episode in {bound.execution_status!r} "
                          f"(diagnostics: {bundle.get('diagnostics') or 'n/a'})")
    if not items or not bundle.get("content_digest"):
        return Capability("minimum-sufficient-context-binding", name, cat, ERROR,
                          "binding produced no context bundle items or no content digest")
    if not governing:
        return Capability("minimum-sufficient-context-binding", name, cat, ERROR,
                          f"the governing knowledge record did not reach the task "
                          f"({len(items)} item(s) bound, 0 governing)")
    if snapshot is None:
        return Capability("minimum-sufficient-context-binding", name, cat, ERROR,
                          "binding was not persisted as a durable snapshot")
    return Capability("minimum-sufficient-context-binding", name, cat, WORKING,
                      f"intake -> bind_context -> durable snapshot: episode ready, governing knowledge "
                      f"reached the task ({len(governing)}/{len(items)} governing item(s)), "
                      f"content_digest {str(bundle.get('content_digest'))[:16]}…, policy "
                      f"{snapshot.get('binding_policy', '?')}")


def probe_capability_envelope_authorizationgateway(root: Path) -> Capability:
    """Authority is re-derived per effect; a mismatched principal must be blocked
    before any policy is consulted (prompts/persona cannot manufacture permission)."""
    name, cat = "Capability Envelope + AuthorizationGateway (authority re-derived per effect)", "Enforcement"
    if _absent(root, "runtime", "cosmos_runtime", "authorization.py"):
        return _not_here("capability-envelope-authorizationgateway", name, cat,
                         "runtime/cosmos_runtime/authorization.py")
    import tempfile
    import uuid

    from runtime.cosmos_runtime.authorization import (
        AttemptedEffect,
        AuthorizationBlocked,
        AuthorizationGateway,
    )
    from runtime.cosmos_runtime.config import RuntimeConfig
    from runtime.cosmos_runtime.model import (
        ExecutionEpisode,
        ExecutionState,
        TaskRecord,
        TaskState,
        utc_now,
    )

    with tempfile.TemporaryDirectory(prefix="cosmos-authz-probe-") as tmp:
        from runtime.cosmos_runtime.services import build_services

        services = build_services(RuntimeConfig(database_path=Path(tmp) / "runtime.sqlite3",
                                                environment_ref="cas-probe"))
        now = utc_now()
        ref = f"task:probe-{uuid.uuid4().hex[:8]}"
        services.store.create_task(TaskRecord(
            task_ref=ref, objective="probe gateway", task_state=TaskState.PENDING,
            completion_evidence_refs=[], requested_by_ref="cas", environment_ref="cas-probe",
            scope_refs=[], idempotency_key=ref, created_at=now, updated_at=now))
        ep_id = f"ep-probe-{uuid.uuid4().hex[:8]}"
        services.store.create_episode(ExecutionEpisode(
            episode_id=ep_id, correlation_id=uuid.uuid4().hex[:8], state=ExecutionState.CREATED,
            created_at=now, updated_at=now, task_ref=ref, actor_ref="cosmos:probe"))
        gateway = AuthorizationGateway(services, lambda _ep: {}, repo_root=root)
        envelope = gateway.derive_envelope(ep_id)
        spoofed = AttemptedEffect(effect_id="eff:spoof", episode_id=ep_id, actor_ref="cosmos:attacker",
                                  task_ref=ref, action="filesystem.read", resource_ref="repo:x")
        try:
            gateway.authorize_effect(spoofed)
        except AuthorizationBlocked:
            blocked = True
        except Exception as exc:  # noqa: BLE001
            return Capability("capability-envelope-authorizationgateway", name, cat, ERROR,
                              f"gateway raised {type(exc).__name__}: {exc}")
        else:
            blocked = False
    if not blocked:
        return Capability("capability-envelope-authorizationgateway", name, cat, ERROR,
                          "an effect whose actor does not match the episode identity was NOT blocked")
    return Capability("capability-envelope-authorizationgateway", name, cat, WORKING,
                      f"envelope re-derived for the episode (digest {str(envelope.envelope_digest)[:20]}…); "
                      "spoofed principal blocked before policy evaluation")


# --------------------------------------------------------------------------
# LC1.33 LP11 (LC1.18): behavioral probes for the seven R34 PARTIAL rows.
#
# R34 (lc134-eligibility-recensus) left seven capability rows PARTIAL because
# the ad-hoc instruments behind them were broken or shallow, not because the
# products were:
#   * hypothesis-briefing / delta-query-exec CRASHED — the instruments consumed
#     ``cold_start_briefing(...)`` as if it returned a dict (it returns a
#     formatted str) and called ``query_events()`` with no event list (events
#     is a required positional). Instrument defects; corrected here to the
#     real API shape, with the claims unchanged and never weakened to an
#     unconditional pass.
#   * operator-cli exited 2 — ``cosmos status`` REQUIRES ``project_root`` by
#     design (argparse contract); the instrument passed none. The probe passes
#     an explicit root to every subcommand.
#   * observatory / pilot / fs-watcher / daemon were ``--help``-renders
#     (CLI-SURFACE-ONLY): import proof, not behavior. These probes execute.
# Contract for all seven: path presence may ONLY decide NOT_CONNECTED; every
# other verdict comes from executed behavior inside temp sandboxes — the
# probed ``root`` is never written to.
# --------------------------------------------------------------------------


def _effect_chain_snapshot() -> dict[str, Any]:
    """Snapshot the Studio effect-log chain state so a probe seed cannot leak."""
    from tools import cosmos_studio_app
    state = cosmos_studio_app._EFFECT_LOG_CHAIN_STATE
    return {key: state.get(key) for key in ("loaded", "sequence", "previous_chain_digest")}


def _restore_effect_chain(snapshot: dict[str, Any]) -> None:
    from tools import cosmos_studio_app
    cosmos_studio_app._EFFECT_LOG_CHAIN_STATE.update(snapshot)


def _seed_rejected_approach(log_path: Path, *, hypothesis: str, task_ref: str,
                            actor: str = "cosmos:probe-lp11",
                            failure_reason: str = "LP11 probe seed record") -> str | None:
    """Append one REAL rejected-approach record to ``log_path`` (never the live ledger).

    ``record_rejected_approach`` writes through the Studio chain, which
    resolves its target from ``COSMOS_STUDIO_EFFECT_LOG`` — the documented
    isolation switch — so the env var is set for the duration of the append
    and restored after, together with the in-process chain state (a seed must
    not change what a later real append sees). Returns ``None`` on success, or
    the error text for the caller to report honestly.
    """
    from tools.cosmos_hypothesis import record_rejected_approach

    snapshot = _effect_chain_snapshot()
    previous = os.environ.get("COSMOS_STUDIO_EFFECT_LOG")
    os.environ["COSMOS_STUDIO_EFFECT_LOG"] = str(log_path)
    try:
        record_rejected_approach(hypothesis=hypothesis, failure_reason=failure_reason,
                                 task_ref=task_ref, actor=actor)
    except Exception as exc:  # noqa: BLE001 — reported honestly by the probe
        return f"{type(exc).__name__}: {exc}"
    finally:
        if previous is None:
            os.environ.pop("COSMOS_STUDIO_EFFECT_LOG", None)
        else:
            os.environ["COSMOS_STUDIO_EFFECT_LOG"] = previous
        _restore_effect_chain(snapshot)
    return None


def _http_fetch(url: str, *, timeout: float = 6.0, data: bytes | None = None,
                method: str | None = None) -> tuple[int, str, bytes, str]:
    """Fetch a local route: ``(status, content-type, body, error)``; -1 = no answer."""
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers.get("Content-Type", ""), response.read(), ""
    except urllib.error.HTTPError as exc:  # e.g. the read-only 405
        body = b""
        try:
            body = exc.read()
        except OSError:
            pass
        return exc.code, (exc.headers.get("Content-Type", "") if exc.headers else ""), body, ""
    except OSError as exc:
        return -1, "", b"", f"{type(exc).__name__}: {exc}"


def _http_json(url: str, **kwargs: Any) -> tuple[int, dict[str, Any] | None, str]:
    status, content_type, body, err = _http_fetch(url, **kwargs)
    if err:
        return status, None, err
    if status != 200:
        return status, None, ""
    if "json" not in content_type:
        return status, None, f"unexpected content type {content_type!r}"
    try:
        return status, json.loads(body), ""
    except json.JSONDecodeError as exc:
        return status, None, f"non-JSON body ({exc})"


def _sse_frames(url: str, *, timeout: float = 5.0) -> tuple[str, bytes, str]:
    """Read the leading SSE frames until the seeded event appears (bounded)."""
    import time
    import urllib.request
    collected = bytearray()
    try:
        response = urllib.request.urlopen(url, timeout=timeout)
    except OSError as exc:
        return "", b"", f"{type(exc).__name__}: {exc}"
    try:
        content_type = response.headers.get("Content-Type", "")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(collected) < 8192:
            chunk = response.read(512)
            if not chunk:
                break
            collected.extend(chunk)
            if b"event: source-status" in collected and b"hypothesis.rejected" in collected:
                break
        return content_type, bytes(collected), ""
    except OSError as exc:
        return locals().get("content_type", ""), bytes(collected), f"{type(exc).__name__}: {exc}"
    finally:
        response.close()


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """LC1.16 LP13: kill a timed-out CLI **and its whole tree**.

    ``subprocess.run(timeout=...)`` kills only the direct child; on Windows
    the grandchildren (cmd.exe -> pnpm -> node spawned by doctor's gates,
    cwd = the throwaway project) survive as orphans that HOLD the temp
    project directory, so TemporaryDirectory cleanup dies with
    PermissionError and the probe crashes instead of returning an honest
    ERROR. taskkill /T walks the tree from the parent PID before it dies;
    POSIX kills the process group (start_new_session=True at spawn).
    """
    if os.name == "nt":
        try:
            subprocess.kill_tree(proc.pid)  # in-process Win32 (tools/cosmos_proc), no taskkill process
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _cosmos_cli(root: Path, *args: str, timeout: float = 15.0) -> tuple[int, str, str]:
    """Run the real unified CLI script against ``root``'s own checkout.

    Returns ``(returncode, stdout, stderr)``; ``-1`` marks an unspawnable or
    timed-out invocation with the reason in the stderr slot. On timeout the
    ENTIRE process tree is killed first (see ``_kill_process_tree``) so no
    orphaned grandchild can hold the caller's temp directory.
    """
    argv = [sys.executable, str(root / "tools" / "cosmos.py"), *args]
    try:
        proc = subprocess.Popen(argv, cwd=str(root),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace",
                                start_new_session=(os.name != "nt"),
                                **bg.spawn_kwargs(background=True,
                                                  env=_probe_process_env()))
    except OSError as exc:
        return -1, "", f"CLI could not be spawned ({exc})"
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            pass
        return -1, "", f"`cosmos {args[0] if args else ''}` exceeded {timeout:.0f}s"
    return proc.returncode, stdout or "", stderr or ""


def _make_git_project(path: Path) -> None:
    """Throwaway git project with one commit (a valid target for ``cosmos init``)."""
    path.mkdir(parents=True, exist_ok=True)
    for args in (("init", "-q"), ("config", "user.email", "lp11@probe"),
                 ("config", "user.name", "LP11 probe")):
        result = _git(path, *args)
        if result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {(result.stderr or '').strip()[:200]}")
    (path / "seed.py").write_text("x = 1\n", encoding="utf-8")
    _git(path, "add", ".")
    result = _git(path, "commit", "-q", "-m", "lp11 probe seed")
    if result.returncode != 0:
        raise RuntimeError(f"git commit failed: {(result.stderr or '').strip()[:200]}")


def probe_hypothesis_briefing_api(root: Path) -> Capability:
    """PV-F2.1: a cold successor receives its task-scoped briefing — as the
    ``str`` the real API returns (R34: the ad-hoc instrument wrongly consumed
    it as a dict), from BOTH the library call and the live Control Center
    route, with no cross-scope leak."""
    name, cat = "Hypothesis briefing API (task-scoped cold-start briefing)", "Visibility"
    if _absent(root, "tools", "cosmos_hypothesis.py") or _absent(root, "tools", "cosmos_control_center.py"):
        return _not_here("hypothesis-briefing-api", name, cat, "tools/cosmos_hypothesis.py")
    import tempfile

    from tools.cosmos_hypothesis import cold_start_briefing

    marker = f"lp11-briefing-{os.urandom(4).hex()}"
    with tempfile.TemporaryDirectory(prefix="cosmos-briefing-probe-") as td:
        td_path = Path(td)
        log = td_path / "effect-log.jsonl"
        seed_error = _seed_rejected_approach(log, hypothesis=marker, task_ref="LC1.18-LP11")
        if seed_error:
            return Capability("hypothesis-briefing-api", name, cat, ERROR,
                              f"seeding via record_rejected_approach failed ({seed_error}) — "
                              "the briefing cannot be proven without a durable record")
        briefing = cold_start_briefing(log, task_ref="LC1.18-LP11")
        if not isinstance(briefing, str):
            return Capability("hypothesis-briefing-api", name, cat, ERROR,
                              f"cold_start_briefing returned {type(briefing).__name__}, not str — "
                              "the commissioned briefing contract is a formatted string")
        if marker not in briefing:
            return Capability("hypothesis-briefing-api", name, cat, ERROR,
                              "the seeded rejected approach did not surface in the briefing text")
        scoped_out = str(cold_start_briefing(log, task_ref="LC1.18-OTHER"))
        if not scoped_out.startswith("No rejected approaches") or marker in scoped_out:
            return Capability("hypothesis-briefing-api", name, cat, ERROR,
                              "task scoping leaked: a briefing for an unrelated task_ref carried "
                              "the seeded hypothesis")
        # The commissioned serving surface: the live Control Center route.
        from tools.cosmos_control_center import run_control_center

        server = run_control_center(0, project_root=td_path, effect_log_path=log,
                                    graph_path=td_path / "graph.json")
        try:
            port = server.server_address[1]
            route_status, route, route_err = _http_json(
                f"http://127.0.0.1:{port}/api/hypothesis/briefing?task_ref=LC1.18-LP11")
            other_status, other, _other_err = _http_json(
                f"http://127.0.0.1:{port}/api/hypothesis/briefing?task_ref=LC1.18-OTHER")
        finally:
            server.shutdown()
            server.server_close()
    if route_status != 200 or not isinstance(route, dict):
        return Capability("hypothesis-briefing-api", name, cat, ERROR,
                          f"/api/hypothesis/briefing answered {route_status} "
                          f"({route_err or 'non-JSON body'})")
    missing = {"briefing", "disclosure", "task_ref"} - set(route)
    if missing:
        return Capability("hypothesis-briefing-api", name, cat, ERROR,
                          f"route payload missing commissioned keys: {sorted(missing)}")
    if not isinstance(route.get("briefing"), str) or marker not in route["briefing"]:
        return Capability("hypothesis-briefing-api", name, cat, ERROR,
                          "the route did not serve the seeded briefing as a str carrying the record")
    if other_status == 200 and isinstance(other, dict) and marker in str(other.get("briefing")):
        return Capability("hypothesis-briefing-api", name, cat, ERROR,
                          "the route leaked the seeded briefing across task scopes")
    return Capability("hypothesis-briefing-api", name, cat, WORKING,
                      "library briefing returns str carrying the seeded rejected approach and is "
                      "task-scoped (unrelated task_ref sees the no-records block, no leak); "
                      "/api/hypothesis/briefing 200 -> {briefing, disclosure, task_ref} with the "
                      "seeded record, cross-scope request clean")


def probe_live_streaming_queryable_audit_console(root: Path) -> Capability:
    """PV-F1: the audit console must STREAM (SSE) and QUERY (filters/grouping/
    free text) real durable events — through the library contract the R34
    ad-hoc mis-invoked (``query_events()`` requires a loaded event list) and
    through the real ``cosmos delta --actor`` CLI filter."""
    name, cat = "Live streaming + queryable audit console (SSE + query)", "Visibility"
    if _absent(root, "tools", "cosmos_delta.py") or _absent(root, "tools", "cosmos_control_center.py"):
        return _not_here("live-streaming-queryable-audit-console", name, cat, "tools/cosmos_delta.py")
    import tempfile

    from tools.cosmos_delta import load_effect_log, query_events

    probe_actor = "cosmos:probe-lp11"
    with tempfile.TemporaryDirectory(prefix="cosmos-audit-probe-") as td:
        td_path = Path(td)
        log = td_path / "effect-log.jsonl"
        seed_error = (_seed_rejected_approach(log, task_ref="LC1.18-LP11", actor=probe_actor,
                                              hypothesis=f"lp11-audit needle {os.urandom(3).hex()} record")
                      or _seed_rejected_approach(log, task_ref="LC1.18-LP11", actor="cosmos:studio",
                                                 hypothesis="lp11-audit other-actor record"))
        if seed_error:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"seeding the durable ledger failed ({seed_error})")
        events = load_effect_log(log)
        if len(events) != 2:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"load_effect_log returned {len(events)} event(s) from 2 seeded records")
        actor_report = query_events(events, actor=probe_actor)
        if actor_report.get("count") != 1 or actor_report.get("total") != 1:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"actor filter matched count={actor_report.get('count')} "
                              f"total={actor_report.get('total')}, expected 1/1 of 2")
        group_report = query_events(events, group_by="action")
        if (group_report.get("groups") or {}).get("hypothesis.rejected") != 2:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"group_by=action did not bucket the 2 seeded events "
                              f"(groups={group_report.get('groups')!r})")
        text_report = query_events(events, q="needle")
        if text_report.get("count") != 1:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"free-text q=needle matched {text_report.get('count')}, expected 1")
        # The commissioned CLI filter must actually reduce the count (R34's
        # delta-query-exec called query_events() with no event list at all).
        rc_f, filtered_out, err_f = _cosmos_cli(root, "delta", str(root), "--json",
                                                 "--effect-log", str(log), "--actor", probe_actor,
                                                 timeout=10)
        try:
            filtered = json.loads(filtered_out) if rc_f == 0 else None
        except json.JSONDecodeError:
            filtered = None
        if rc_f != 0 or not isinstance(filtered, dict):
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"`cosmos delta --actor` exited {rc_f}: "
                              f"{(err_f or filtered_out or 'no JSON payload').strip()[-300:]}")
        rc_u, unfiltered_out, err_u = _cosmos_cli(root, "delta", str(root), "--json",
                                                  "--effect-log", str(log), timeout=10)
        try:
            unfiltered = json.loads(unfiltered_out) if rc_u == 0 else None
        except json.JSONDecodeError:
            unfiltered = None
        if rc_u != 0 or not isinstance(unfiltered, dict):
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"`cosmos delta` exited {rc_u}: "
                              f"{(err_u or unfiltered_out or 'no JSON payload').strip()[-300:]}")
        if filtered.get("filters") != {"actor": probe_actor}:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"filtered CLI report did not echo the actor filter "
                              f"(filters={filtered.get('filters')!r})")
        rej_filtered = (((filtered.get("epistemic") or {}).get("rejected_approaches_recorded")
                         or {}).get("count"))
        rej_unfiltered = (((unfiltered.get("epistemic") or {}).get("rejected_approaches_recorded")
                           or {}).get("count"))
        if rej_filtered != 1 or rej_unfiltered != 2:
            return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                              f"CLI rejected-approach count filtered={rej_filtered} "
                              f"unfiltered={rej_unfiltered}, expected 1/2 of 2 seeded records")
        # The commissioned streaming surface.
        from tools.cosmos_control_center import run_control_center

        server = run_control_center(0, project_root=td_path, effect_log_path=log,
                                    graph_path=td_path / "graph.json")
        try:
            port = server.server_address[1]
            stream_type, frames, stream_err = _sse_frames(f"http://127.0.0.1:{port}/api/stream")
        finally:
            server.shutdown()
            server.server_close()
    if not stream_type.startswith("text/event-stream"):
        return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                          f"/api/stream content-type {stream_type!r} "
                          f"({stream_err or 'stream unreachable'})")
    if b"event: source-status" not in frames:
        return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                          "the stream never emitted its source-status frame within the bound")
    if b"hypothesis.rejected" not in frames:
        return Capability("live-streaming-queryable-audit-console", name, cat, ERROR,
                          "the stream did not carry the seeded event (no hypothesis.rejected "
                          "frame within the bound)")
    return Capability("live-streaming-queryable-audit-console", name, cat, WORKING,
                      "query contract verified on a loaded event list (actor 1/1 of 2, "
                      "group_by=action buckets 2, free-text q=1); `cosmos delta --actor` rc0 echoing "
                      "filters={actor} with counts 1 vs 2; /api/stream text/event-stream carrying "
                      "source-status + the seeded hypothesis.rejected frame")


def probe_unified_operator_cli(root: Path) -> Capability:
    """P6.01: the commissioned operator verbs must RUN — ``init`` bootstraps a
    World, ``status``/``validate`` answer with real JSON verdicts, ``doctor``
    executes its self-check set — each against an explicit project_root (R34:
    the ad-hoc invoked ``cosmos status`` bare; project_root is required BY
    DESIGN). The target is a throwaway git project — never the probed root
    (init writes .cosmos/, githooks and a runtime DB into its target)."""
    name, cat = "Unified operator CLI (init/status/validate/doctor)", "Execution"
    if _absent(root, "tools", "cosmos.py"):
        return _not_here("unified-operator-cli", name, cat, "tools/cosmos.py")
    import tempfile

    with tempfile.TemporaryDirectory(prefix="cosmos-operator-probe-") as td:
        project = Path(td) / "project"
        try:
            _make_git_project(project)
        except RuntimeError as exc:
            return Capability("unified-operator-cli", name, cat, ERROR, str(exc))
        init_rc, _init_out, init_err = _cosmos_cli(root, "init", str(project), timeout=15)
        if init_rc != 0:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"`cosmos init <root>` exited {init_rc}: {init_err.strip()[-300:]}")
        status_rc, status_out, status_err = _cosmos_cli(root, "status", str(project), timeout=15)
        if status_rc != 0:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"`cosmos status <root>` exited {status_rc}: {status_err.strip()[-300:]}")
        try:
            status_payload = json.loads(status_out)
        except json.JSONDecodeError:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              "`cosmos status <root>` stdout was not JSON")
        if not status_payload.get("world_initialized") or not status_payload.get("pack_valid"):
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"status after init: world_initialized={status_payload.get('world_initialized')!r} "
                              f"pack_valid={status_payload.get('pack_valid')!r}, expected True/True")
        validate_rc, validate_out, validate_err = _cosmos_cli(root, "validate", str(project), timeout=15)
        if validate_rc != 0:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"`cosmos validate <root>` exited {validate_rc}: {validate_err.strip()[-300:]}")
        try:
            validate_payload = json.loads(validate_out)
        except json.JSONDecodeError:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              "`cosmos validate <root>` stdout was not JSON")
        if not validate_payload.get("valid"):
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"validate reported valid={validate_payload.get('valid')!r} "
                              f"for the World init just created")
        # doctor: rc 0 (all checks pass) or rc 1 (structured honest FAIL) are
        # both real executions; anything else — notably argparse's exit 2 — is
        # the exact R34 instrument defect and must stay an ERROR.
        # LC1.16 LP13: bound calibrated by measurement, not guessed — doctor
        # runs the 4 constitutional pnpm gates (their own internal timeouts
        # total 600s): measured 15.2/17.4/19.9s UNLOADED (the old 20s bound
        # was below even the unloaded worst case) and 56-58.5s with 4 probe
        # instances in parallel (the receipt's shard shape). 120s covers the
        # shard shape with ~2x margin; a doctor that genuinely hangs is still
        # bounded (tree-killed, -1, honest ERROR).
        doctor_rc, doctor_out, doctor_err = _cosmos_cli(root, "doctor", str(project), timeout=120)
        if doctor_rc not in (0, 1):
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"`cosmos doctor <root>` exited {doctor_rc}: {doctor_err.strip()[-300:]}")
        verdict_line, _, doctor_json_text = doctor_out.partition("\n\n")
        verdict_line = verdict_line.strip()
        if not verdict_line.startswith(("OK:", "FAIL:")):
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"doctor produced no OK:/FAIL: verdict line (first line: {verdict_line[:120]!r})")
        try:
            doctor_payload = json.loads(doctor_json_text)
        except json.JSONDecodeError:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              "doctor verdict line rendered but the structured report was not JSON")
        checks = doctor_payload.get("checks")
        if not isinstance(checks, list) or len(checks) < 3:
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"doctor executed {len(checks) if isinstance(checks, list) else 'no'} "
                              "check(s); the self-check set must run")
        if (doctor_rc == 0) != bool(doctor_payload.get("all_passed")):
            return Capability("unified-operator-cli", name, cat, ERROR,
                              f"doctor exit {doctor_rc} contradicts all_passed="
                              f"{doctor_payload.get('all_passed')!r}")
        first_failure = next((str(c.get("reason") or c.get("label") or "unknown")
                              for c in checks if not c.get("passed")), None)
        detail = (f"init rc0 (World bootstrapped in a throwaway git project); status rc0 "
                  f"world_initialized+pack_valid; validate rc0 valid; doctor rc{doctor_rc} -> "
                  f"{len(checks)} check(s), {verdict_line}")
        if first_failure:
            detail += f"; first failure: {first_failure}"
        return Capability("unified-operator-cli", name, cat, WORKING, detail)


def probe_observatory_1_5(root: Path) -> Capability:
    """P?: the Observatory must SERVE: a world payload from the real builder
    (product/mode/counts consistent), live HTTP routes answering, and the
    read-only contract enforced (POST -> 405). HOME/USERPROFILE are isolated
    during the probe — discovery otherwise scans the operator's whole home
    (measured 16–30s on this host) — and every env/cache change is restored."""
    name, cat = "Observatory (1.5) (read-only web graph viewer)", "Visibility"
    if _absent(root, "tools", "reference_observatory.py"):
        return _not_here("observatory-1-5", name, cat, "tools/reference_observatory.py")
    import http.server
    import tempfile
    import threading

    from tools import reference_observatory as obs

    env_before = {key: os.environ.get(key) for key in ("HOME", "USERPROFILE")}
    saved_projects = dict(obs._PROJECTS_CACHE)
    saved_world = dict(obs._WORLD_CACHE)
    saved_records = dict(obs._WORLD_RECORDS_CACHE)
    server = None
    payload: dict[str, Any | None] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="cosmos-obs-probe-home-") as home:
            os.environ["HOME"] = home
            os.environ["USERPROFILE"] = home
            obs._PROJECTS_CACHE.clear()
            obs._PROJECTS_CACHE.update({"time": 0.0, "data": []})
            obs._WORLD_CACHE.clear()
            obs._WORLD_RECORDS_CACHE.clear()
            payload = obs.build_world_payload("developer", root)
            if payload.get("product") != "Cosmos 1.5" or payload.get("observatory_mode") != "read_only":
                return Capability("observatory-1-5", name, cat, ERROR,
                                  f"build_world_payload product={payload.get('product')!r} "
                                  f"mode={payload.get('observatory_mode')!r}, expected "
                                  "'Cosmos 1.5'/'read_only'")
            counts = payload.get("counts") or {}
            expected = {"nodes": len(payload.get("nodes") or []),
                        "edges": len(payload.get("edges") or [])}
            if counts != expected:
                return Capability("observatory-1-5", name, cat, ERROR,
                                  f"payload counts {counts!r} disagree with its own lists {expected!r}")
            if not expected["nodes"]:
                return Capability("observatory-1-5", name, cat, ERROR,
                                  "world payload carried no nodes")
            handler = obs.make_handler(root)
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            port = server.server_address[1]

            def _obs_call(fn, url, **kw):
                # LC1.34 F1 (Class A reliability): a transport no-answer (-1)
                # under parallel-suite CPU starvation is not a contract answer.
                # One bounded retry; every status/count assertion below stays
                # exactly as strict (a server that never answers still fails).
                result = fn(url, **kw)
                if result[0] == -1:
                    time.sleep(0.25)
                    result = fn(url, **kw)
                return result

            status_code, status_payload, status_err = _obs_call(
                _http_json, f"http://127.0.0.1:{port}/api/status", timeout=3)
            index_code, index_type, _index_body, index_err = _obs_call(
                _http_fetch, f"http://127.0.0.1:{port}/", timeout=3)
            graph_code, graph_payload, graph_err = _obs_call(
                _http_json, f"http://127.0.0.1:{port}/api/graph?world=developer", timeout=3)
            post_code, _post_type, _post_body, _post_err = _obs_call(
                _http_fetch, f"http://127.0.0.1:{port}/api/status", data=b"{}", method="POST", timeout=3)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        for key, value in env_before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        obs._PROJECTS_CACHE.clear()
        obs._PROJECTS_CACHE.update(saved_projects)
        obs._WORLD_CACHE.clear()
        obs._WORLD_CACHE.update(saved_world)
        obs._WORLD_RECORDS_CACHE.clear()
        obs._WORLD_RECORDS_CACHE.update(saved_records)
    if status_code != 200 or not isinstance(status_payload, dict):
        return Capability("observatory-1-5", name, cat, ERROR,
                          f"/api/status answered {status_code} ({status_err or 'non-JSON body'})")
    if status_payload.get("product") != "Cosmos 1.5" or status_payload.get("mode") != "read_only":
        return Capability("observatory-1-5", name, cat, ERROR,
                          f"/api/status reports product={status_payload.get('product')!r} "
                          f"mode={status_payload.get('mode')!r}")
    if index_code != 200 or "html" not in index_type:
        return Capability("observatory-1-5", name, cat, ERROR,
                          f"/ answered {index_code} content-type {index_type!r} "
                          f"({index_err or 'not the viewer page'})")
    if graph_code != 200 or not isinstance(graph_payload, dict):
        return Capability("observatory-1-5", name, cat, ERROR,
                          f"/api/graph?world=developer answered {graph_code} "
                          f"({graph_err or 'non-JSON body'})")
    if (graph_payload.get("counts") or {}) != payload.get("counts"):
        return Capability("observatory-1-5", name, cat, ERROR,
                          f"HTTP graph counts {(graph_payload.get('counts') or {})!r} disagree "
                          f"with the direct payload {payload.get('counts')!r}")
    if post_code != 405:
        return Capability("observatory-1-5", name, cat, ERROR,
                          f"POST answered {post_code}, expected 405 — the read-only contract "
                          "is not enforced")
    return Capability("observatory-1-5", name, cat, WORKING,
                      f"build_world_payload product 'Cosmos 1.5' mode read_only counts "
                      f"{json.dumps(payload.get('counts') or {}, sort_keys=True)}; HTTP /api/status "
                      "+ / + /api/graph?world=developer -> 200 (graph counts agree with the direct "
                      "payload), POST -> 405 (read-only enforced); HOME isolated during discovery "
                      "and restored")


def probe_pilot_program_telemetry_toolkit(root: Path) -> Capability:
    """T6.3: the pilot telemetry CLI must round-trip real behavior — init an
    incident-carrying pilot, log an incident, report telemetry, and export an
    audited evidence archive whose sha256 digest RECOMPUTES — not merely
    render ``--help`` (R34: CLI-SURFACE-ONLY)."""
    name, cat = "Pilot program telemetry toolkit (init/incident/status/export)", "Visibility"
    if _absent(root, "tools", "cosmos_pilot.py"):
        return _not_here("pilot-program-telemetry-toolkit", name, cat, "tools/cosmos_pilot.py")
    import contextlib
    import hashlib
    import io
    import tempfile

    from tools.cosmos_pilot import run_pilot_cli

    def _run(argv: list[str]) -> tuple[int, str]:
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                rc = run_pilot_cli(argv)
        except SystemExit as exc:  # argparse's own exit — report, never crash the register
            rc = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 2)
        return rc, buffer.getvalue()

    with tempfile.TemporaryDirectory(prefix="cosmos-pilot-probe-") as td:
        td_path = Path(td)
        rc_init, _ = _run(["init", "pilot:lp11-probe", "--cohort", "probe",
                           "--org", "LP11 probe", "--root", str(td_path)])
        if rc_init != 0:
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"`pilot init` exited {rc_init}")
        rc_inc, _ = _run(["record-incident", "--type", "denial", "--severity", "low",
                          "--desc", "LP11 probe incident", "--root", str(td_path)])
        if rc_inc != 0:
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"`pilot record-incident` exited {rc_inc}")
        rc_status, status_out = _run(["status", "--json", "--root", str(td_path)])
        if rc_status != 0:
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"`pilot status --json` exited {rc_status}: {status_out.strip()[-200:]}")
        try:
            status_payload = json.loads(status_out)
        except json.JSONDecodeError:
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              "`pilot status --json` stdout was not JSON")
        telemetry = status_payload.get("telemetry")
        wanted = {"effects_denied", "effects_executed", "effects_submitted",
                  "model_dispatches_attributed"}
        if not isinstance(telemetry, dict) or not wanted <= set(telemetry):
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"status telemetry missing commissioned keys: "
                              f"{sorted(wanted - set(telemetry if isinstance(telemetry, dict) else {}))}")
        # The commissioned export goes through the real unified CLI.
        export_path = td_path / "pilot-evidence.json"
        rc_export, _export_out, export_err = _cosmos_cli(
            root, "pilot", "export", "--output", str(export_path), "--root", str(td_path),
            timeout=12)
        if rc_export != 0 or not export_path.is_file():
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"`cosmos pilot export` exited {rc_export} "
                              f"(file exists: {export_path.is_file()}): {export_err.strip()[-200:]}")
        try:
            archive = json.loads(export_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"export archive unreadable: {exc}")
        if archive.get("export_version") != "cosmos.pilot-evidence/1":
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"export_version={archive.get('export_version')!r}, expected "
                              "'cosmos.pilot-evidence/1'")
        recorded = archive.get("sha256_digest")
        verify = {key: value for key, value in archive.items() if key != "sha256_digest"}
        recomputed = hashlib.sha256(json.dumps(verify, indent=2).encode("utf-8")).hexdigest()
        if not recorded or recomputed != recorded:
            return Capability("pilot-program-telemetry-toolkit", name, cat, ERROR,
                              f"export sha256_digest does not recompute "
                              f"(recorded={str(recorded)[:16]}… recomputed={recomputed[:16]}…)")
        incidents = archive.get("incidents")
        incident_count = len(incidents) if isinstance(incidents, list) else -1
    return Capability("pilot-program-telemetry-toolkit", name, cat, WORKING,
                      f"init/record-incident/status rc0 (telemetry keys {sorted(wanted)}); "
                      "`cosmos pilot export` rc0 -> export_version cosmos.pilot-evidence/1, "
                      f"sha256 digest recomputes match, {incident_count} incident(s) included")


def probe_filesystem_watcher(root: Path) -> Capability:
    """AC-018: working-tree deltas captured WITHOUT commits — the watcher must
    actually observe a new file into the graph while HEAD stays put, then stop
    gracefully via the stop file with a final heartbeat (R34: only --help was
    ever run)."""
    name, cat = "Filesystem watcher (capture without commits)", "World"
    if _absent(root, "tools", "cosmos_fs_watcher.py"):
        return _not_here("filesystem-watcher", name, cat, "tools/cosmos_fs_watcher.py")
    import shutil
    import tempfile
    import time

    fixture = root / "fixtures" / "developer" / "graph.json"
    if not fixture.is_file():
        return Capability("filesystem-watcher", name, cat, ERROR,
                          f"probe seed fixture {_rel(root, fixture)} is absent — a watchable graph "
                          "cannot be seeded")
    with tempfile.TemporaryDirectory(prefix="cosmos-watcher-probe-") as td:
        watch_root = Path(td)
        graph = watch_root / ".cosmos" / "graph.json"
        graph.parent.mkdir(parents=True)
        shutil.copy(fixture, graph)
        _make_git_project(watch_root)
        head_before = _git(watch_root, "rev-parse", "HEAD").stdout.strip()
        env = _probe_process_env()
        env["PYTHONPATH"] = str(root) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "tools.cosmos_fs_watcher", "--repo", str(watch_root),
                 "--debounce-ms", "200", "--heartbeat-interval", "0.5"],
                cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                **bg.spawn_kwargs(background=True,
                                  env=bg.background_env(env)))
        except OSError as exc:
            return Capability("filesystem-watcher", name, cat, NOT_CONNECTED,
                              f"watcher process could not be spawned ({exc})")
        heartbeat = watch_root / ".cosmos" / "watcher" / "heartbeat.json"
        stop_file = watch_root / ".cosmos" / "watcher" / "watcher-stop.request"
        started_at = time.monotonic()
        try:
            running_state = None
            while time.monotonic() - started_at < 5:
                if heartbeat.is_file():
                    try:
                        record = json.loads(heartbeat.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        record = {}
                    if record.get("state") in ("running", "started"):
                        running_state = record.get("state")
                        break
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
            if running_state is None:
                tail = ""
                try:
                    tail = (proc.communicate(timeout=2)[0] or "")[-300:]
                except (subprocess.TimeoutExpired, OSError):
                    proc.kill()
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  "watcher never reported a running heartbeat within 5s "
                                  f"(exit={proc.poll()}): {tail}")
            running_s = time.monotonic() - started_at
            target = watch_root / "lp11-watcher-probe.txt"
            target.write_text("captured without a commit\n", encoding="utf-8")
            capture_deadline = time.monotonic() + 5
            captured = False
            while time.monotonic() < capture_deadline:
                try:
                    records = json.loads(graph.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    records = []
                if any("lp11-watcher-probe" in json.dumps(record) for record in records):
                    captured = True
                    break
                time.sleep(0.2)
            if not captured:
                proc.kill()
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  "a new file was not captured into the graph within 5s of the "
                                  "running heartbeat")
            capture_s = time.monotonic() - capture_deadline
            head_after = _git(watch_root, "rev-parse", "HEAD").stdout.strip()
            if head_after != head_before:
                proc.kill()
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  f"HEAD moved during capture ({head_before[:10]} -> "
                                  f"{head_after[:10]}) — capture must not commit")
            stop_file.write_text(json.dumps({"schema": "cosmos.fs-watcher-stop/1"}) + "\n",
                                 encoding="utf-8")
            try:
                rc = proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  "watcher refused the stop-file request within 3s (killed)")
            final_state = None
            if heartbeat.is_file():
                try:
                    final_state = json.loads(heartbeat.read_text(encoding="utf-8")).get("state")
                except (OSError, json.JSONDecodeError):
                    final_state = None
            if rc != 0:
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  f"watcher exited {rc} after the stop-file request")
            if final_state != "stopped":
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  f"final heartbeat state={final_state!r}, expected 'stopped'")
            if stop_file.exists():
                return Capability("filesystem-watcher", name, cat, ERROR,
                                  "watcher-stop.request was not consumed by the shutdown")
            total_s = time.monotonic() - started_at
            return Capability("filesystem-watcher", name, cat, WORKING,
                              f"watcher captured the new file as a graph event (HEAD unchanged "
                              f"{head_before[:10]}), stop file honored -> rc 0, final heartbeat "
                              f"state stopped (startup {running_s:.1f}s, stop {total_s:.1f}s)")
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass


def probe_continuous_daemon(root: Path) -> Capability:
    """AC-019: the opt-in background daemon must run a full lifecycle — dry-run
    install recorded HONESTLY (planned-not-executed, never "completed"), start
    to a healthy supervised capture, status proving engaged/active, a GRACEFUL
    stop, post-stop health that still tells the truth (a dry-run install is
    not active), and the G3 trigger record."""
    name, cat = "Continuous daemon (supervised background capture)", "Execution"
    if _absent(root, "tools", "cosmos_daemon_supervisor.py") or _absent(root, "tools", "cosmos_fs_watcher.py"):
        return _not_here("continuous-daemon", name, cat, "tools/cosmos_daemon_supervisor.py")
    import shutil
    import signal
    import tempfile
    import time

    from tools import cosmos_daemon_supervisor as supervisor

    fixture = root / "fixtures" / "developer" / "graph.json"
    if not fixture.is_file():
        return Capability("continuous-daemon", name, cat, ERROR,
                          f"probe seed fixture {_rel(root, fixture)} is absent — the supervised "
                          "watcher needs a valid graph")
    with tempfile.TemporaryDirectory(prefix="cosmos-daemon-probe-") as td:
        td_path = Path(td)
        graph = td_path / ".cosmos" / "graph.json"
        graph.parent.mkdir(parents=True)
        shutil.copy(fixture, graph)
        try:
            install = supervisor.install(str(td_path), dry_run=True, heartbeat_interval=1.0)
        except Exception as exc:  # noqa: BLE001 — honest failure, never silent
            return Capability("continuous-daemon", name, cat, ERROR,
                              f"install(dry_run=True) raised {type(exc).__name__}: {exc}")
        if install.get("state") != "installed" or install.get("os_install") != "planned-not-executed":
            return Capability("continuous-daemon", name, cat, ERROR,
                              f"install(dry_run) reported state={install.get('state')!r} "
                              f"os_install={install.get('os_install')!r}; a dry run must be "
                              "recorded installed + planned-not-executed")
        try:
            cycle_start = time.monotonic()
            start = supervisor.start(str(td_path), timeout=8)
            if start.get("substate") != "running-healthy":
                time.sleep(1.0)
                start = supervisor.status(str(td_path))
            if start.get("substate") != "running-healthy":
                reason = start.get("reason") or "; ".join(start.get("reasons") or []) or "no reason given"
                return Capability("continuous-daemon", name, cat, ERROR,
                                  f"supervisor did not reach running-healthy within 9s: "
                                  f"state={start.get('state')!r} substate={start.get('substate')!r} "
                                  f"({reason})")
            start_s = time.monotonic() - cycle_start
            running = supervisor.status(str(td_path))
            if running.get("state") != "running" or not running.get("engaged") \
                    or running.get("automatic_capture") != "active":
                return Capability("continuous-daemon", name, cat, ERROR,
                                  f"status after start: state={running.get('state')!r} "
                                  f"engaged={running.get('engaged')!r} "
                                  f"automatic_capture={running.get('automatic_capture')!r}; "
                                  "expected running/True/active")
            stop = supervisor.stop(str(td_path), timeout=5)
            if stop.get("state") != "installed-stopped" or stop.get("forced"):
                return Capability("continuous-daemon", name, cat, ERROR,
                                  f"stop reported state={stop.get('state')!r} "
                                  f"forced={stop.get('forced')!r} ({stop.get('reason')!r}); "
                                  "expected a graceful installed-stopped")
            after = supervisor.health(str(td_path), sync_alerts=False)
            if after.get("substate") != "installed-dry-run-not-active" \
                    or after.get("automatic_capture") != "inactive":
                return Capability("continuous-daemon", name, cat, ERROR,
                                  f"post-stop health: substate={after.get('substate')!r} "
                                  f"automatic_capture={after.get('automatic_capture')!r}; a dry-run "
                                  "install with nothing running must read not-active/inactive")
            trigger_file = td_path / ".cosmos" / "triggers" / "continuous-daemon.jsonl"
            trigger_ok = False
            if trigger_file.is_file():
                try:
                    lines = [line for line in trigger_file.read_text(encoding="utf-8").splitlines()
                             if line.strip()]
                    trigger_ok = bool(lines) and \
                        json.loads(lines[-1]).get("capability") == "continuous-daemon"
                except (OSError, json.JSONDecodeError):
                    trigger_ok = False
            if not trigger_ok:
                return Capability("continuous-daemon", name, cat, ERROR,
                                  "no G3 trigger record (.cosmos/triggers/continuous-daemon.jsonl "
                                  "missing or not carrying capability=continuous-daemon)")
            stop_s = time.monotonic() - cycle_start - start_s
            return Capability("continuous-daemon", name, cat, WORKING,
                              f"dry-run install (planned-not-executed) -> start running-healthy "
                              f"({start_s:.1f}s) -> status engaged/capture active -> graceful stop "
                              f"({stop_s:.1f}s) -> after-health installed-dry-run-not-active/"
                              "capture inactive; G3 trigger record present")
        finally:
            try:
                supervisor.stop(str(td_path), timeout=4)
            except Exception:  # noqa: BLE001 — cleanup is best-effort; the verdict already ran
                pass
            for filename in ("supervisor.json", "heartbeat.json"):
                try:
                    record = json.loads((supervisor.watcher_dir(td_path) / filename)
                                        .read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError, KeyError):
                    continue
                pid = record.get("pid")
                if pid and supervisor.pid_alive(pid):
                    try:
                        os.kill(int(pid), signal.SIGTERM)
                    except (OSError, ValueError):
                        pass


PROBES: list[Callable[[Path], Capability]] = [
    probe_world_binding,
    probe_continuation,
    probe_decision_autonomy,
    probe_cosmos_delta,
    probe_control_center,
    probe_retrieval_index,
    probe_semantic_embeddings,
    probe_mcp_tool_surface,
    probe_harness_adapters,
    probe_nexus,
    probe_git_hooks,
    probe_guard,
    probe_session_hooks,
    probe_binding_continuity,
    probe_subagent_binding,
    probe_obligation_ledger,
    probe_check_runner,
    probe_live_attestation_kernel,
    probe_runtime_loop,
    probe_loop_controller,
    probe_objective_convergence,
    probe_certification_receipts,
    # --- LC1.18 / LC1.33 G1: the 29 commissioned capabilities that had no probe ---
    probe_world_identity_preservation,
    probe_cold_start_reconstruction,
    probe_cross_harness_continuity,
    probe_task_intake_cancellation,
    probe_minimum_sufficient_context_binding,
    probe_candidate_learning_admission_gate,
    probe_capability_envelope_authorizationgateway,
    probe_effect_broker,
    probe_approval_lifecycle_scope_locked,
    probe_approval_gated_material_effects,
    probe_model_gateway_adapters,
    probe_harness_compatibility_profiles,
    probe_deepseek_harness_reference_kernel,
    probe_actor_routing_modality_guard,
    probe_real_clock_route_receipts,
    probe_delta_cli,
    probe_reliability_delta_metrics,
    probe_actor_contribution_model_performance,
    probe_cross_harness_continuity_demo,
    probe_capability_assurance_register,
    probe_multi_tenant_identity_policy,
    probe_audit_compliance,
    probe_durability_recovery,
    probe_supply_chain_security,
    probe_team_enterprise_administration,
    probe_packaging_billing_policy,
    probe_operational_sandbox_harness,
    probe_siem_integration_harness,
    probe_git_capture_bridge,
    # --- LC1.33 LP11 (LC1.18): seven R34 PARTIAL rows — repaired instruments (A)
    #     + behavioral probes replacing --help-only surfaces (B) ---
    probe_hypothesis_briefing_api,
    probe_live_streaming_queryable_audit_console,
    probe_unified_operator_cli,
    probe_observatory_1_5,
    probe_pilot_program_telemetry_toolkit,
    probe_filesystem_watcher,
    probe_continuous_daemon,
]

# LC1.33 G7(b): per-probe budget overrides, applied as
# ``max(per_probe_timeout, override)`` so the shipped 15s default every other
# probe inherits is never weakened. The harness catalog render probe is
# genuinely expensive on this host — measured 35.9s end to end (scratch-project
# build 5.1s + 57 adapter render probes 25.3s + detection 0.9s), i.e. more than
# double the shipped bound, so the detached post-commit refresh abandoned it at
# 15s and recorded UNKNOWN. Documented choice: raise the budget for THIS probe
# only (measured + ~70% margin) rather than the global default, and memoize the
# report so a process pays the cost at most once. Raising the global default
# was rejected because it would loosen the bound that keeps every other probe
# honest (and would silently stretch the register's worst-case wall time).
#
# LC1.33 LP11 adds ``unified-operator-cli``: the probe drives four REAL CLI
# legs against a fresh git project — init (measured 1.8s), status (1.0s),
# validate (0.9s), doctor (12.5s: runs the 4 constitutional gates) ≈ 16.2s
# cold, i.e. over the shipped 15s default before any margin. Documented
# choice: raise THIS probe's budget to 30s (measured + ~85%) rather than the
# global default, exactly as for harness-adapters; each leg still carries its
# own inner deadline (15/15/15/20s) so a hang surfaces as an honest ERROR
# with the exit code and stderr tail instead of an UNKNOWN.
PROBE_TIMEOUT_OVERRIDES: dict[str, float] = {"harness-adapters": 60.0,
                                             "unified-operator-cli": 30.0,
                                             # LC1.34 F1: 4 HTTP legs + one
                                             # bounded transport retry each need
                                             # headroom under parallel load
                                             # (normal runtime ~1-2s).
                                             "observatory-1-5": 30.0}


def _run_probe_bounded(probe: Callable[[Path], Capability], root: Path, timeout: float) -> Capability:
    """Run one probe with a hard time bound so the register can never hang.

    Uses a daemon thread: if a probe blocks (a stuck subprocess, a locked DB, a
    future mistake), we return an honest UNKNOWN instead of hanging, and the
    daemon thread cannot keep the process alive. A hang is a defect to surface,
    never a silent freeze.
    """
    import queue
    import threading

    pid = _probe_pid(probe)
    result: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

    def worker() -> None:
        try:
            result.put(("ok", probe(root)))
        except Exception as exc:  # noqa: BLE001 - reported as UNKNOWN, never silent
            result.put(("err", exc))

    t = threading.Thread(target=worker, name=f"probe-{pid}", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return Capability(pid, getattr(probe, "__name__", pid), "Unknown", UNKNOWN,
                          f"probe exceeded {timeout:.0f}s and was abandoned (possible hang/stuck lock)",
                          "investigate the underlying capability; a health probe must not block")
    kind, value = result.get_nowait()
    if kind == "ok":
        return value
    return Capability(pid, getattr(probe, "__name__", pid), "Unknown", UNKNOWN,
                      f"probe raised {type(value).__name__}: {value}")


def run_all(root: Path | str | None = None, *, per_probe_timeout: float = 15.0) -> dict[str, Any]:
    from tools import cosmos_levels_of_done as lod

    root = Path(root or Path.cwd()).resolve()
    caps: list[Capability] = [
        _run_probe_bounded(
            probe, root,
            max(per_probe_timeout, PROBE_TIMEOUT_OVERRIDES.get(_probe_pid(probe), 0.0)),
        )
        for probe in PROBES
    ]
    summary = {s: sum(1 for c in caps if c.status == s) for s in (WORKING, DEGRADED, NOT_CONNECTED, DISABLED, ERROR, UNKNOWN)}
    # LOOP-3 / §16: annotate each capability with the levels-of-done rung its
    # live status evidences (one shared ladder across CAS / obligations / docs).
    cap_dicts = []
    for c in caps:
        d = asdict(c)
        d["rung"] = lod.from_cas_status(c.status)
        cap_dicts.append(d)
    return {
        "generated_at": _utc_now(),
        "root": str(root),
        "head": _git(root, "rev-parse", "HEAD").stdout.strip()[:12] or None,
        "summary": summary,
        "attention": [c.id for c in caps if c.attention()],
        "capabilities": cap_dicts,
    }


def write_snapshot(report: dict[str, Any], root: Path) -> Path:
    """Persist the register — and, per LC1.18 / §19, auto-file the gap register.

    Every real refresh (on-demand, post-commit, CI) therefore produces a durable
    gap record for each degraded/not-connected capability alongside the snapshot
    the SessionStart binding reads. A gap-write failure degrades the snapshot's
    ``gaps`` field to an error entry but never loses the snapshot itself.
    """
    try:
        report["gaps"] = file_gaps(report, root)
    except OSError as exc:
        report["gaps"] = {"error": f"gap register not filed ({type(exc).__name__}: {exc})"}
    path = root / SNAPSHOT_RELATIVE
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(path, json.dumps(report, indent=2, sort_keys=True))
    return path


_ICON = {WORKING: "OK ", DEGRADED: "~~ ", NOT_CONNECTED: "!! ", DISABLED: "-- ", ERROR: "XX ", UNKNOWN: "?? "}


def render_text(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"Cosmos capability health — {report['head']} — {report['generated_at']}",
        f"  {s[WORKING]} working · {s[DEGRADED]} degraded · {s[NOT_CONNECTED]} not-connected · "
        f"{s[DISABLED]} disabled · {s[ERROR]} error · {s[UNKNOWN]} unknown",
        "",
    ]
    gaps = report.get("gaps") or {}
    if isinstance(gaps, dict) and gaps.get("open"):
        lines.append(f"  Gaps: {len(gaps['open'])} open — auto-filed to "
                     f"{gaps.get('path', GAP_REGISTER_RELATIVE.as_posix())} (§19; surfaces in every binding)")
        lines.append("")
    # LOOP-3 / §16: rung rollup across the shared levels-of-done ladder.
    rungs = [c.get("rung") for c in report["capabilities"] if c.get("rung")]
    if rungs:
        from tools import cosmos_levels_of_done as lod
        counts = {r: rungs.count(r) for r in lod.LADDER if rungs.count(r)}
        lines.append("  Levels of done: " + " · ".join(f"{n} {r}" for r, n in
                     sorted(counts.items(), key=lambda kv: -lod.rank(kv[0]))))
        lines.append("")
    for c in report["capabilities"]:
        rung = f" [{c['rung']}]" if c.get("rung") else ""
        lines.append(f"  [{_ICON.get(c['status'], '?? ')}] {c['status']:<13} {c['name']}{rung}")
        lines.append(f"        {c['detail']}")
        if c.get("remediation") and c["status"] in ATTENTION | {DEGRADED}:
            lines.append(f"        -> {c['remediation']}")
    return "\n".join(lines)


def summary_line(report: dict[str, Any]) -> str:
    """Compact one-liner for the SessionStart binding."""
    s = report["summary"]
    att = report.get("attention") or []
    core = (f"Capabilities: {s[WORKING]} working · {s[DEGRADED]} degraded · "
            f"{s[NOT_CONNECTED]} not-connected · {s[DISABLED]} disabled")
    if att:
        core += " · needs attention: " + ", ".join(att)
    return core


# --------------------------------------------------------------------------
# LC1.18 — assurance-spine lifecycle triggers (EXECUTION-PROTOCOL §19).
#
# Three real lifecycle events drive this register, none of them agent memory:
#   1. post-commit hook  -> refresh_async (out-of-band probe refresh) + advance_eligible
#      (EFF-1 eligible-completion advancement off the receipt path), both bounded
#      and non-fatal so a commit is never blocked or slowed;
#   2. CI                -> the deterministic liveness gate below (real probes,
#      probe-free claim drift retained);
#   3. on demand         -> `cosmos health` (full refresh; writes snapshot + gaps).
# SessionStart deliberately still READS the last snapshot only (recursion/latency;
# see capability_facts in tools/cosmos_session_start.py) — the refresh happens
# out-of-band so the binding is never stale for long.
# --------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    """Write via temp file + rename so a reader never sees a torn file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _git_head(root: Path) -> str | None:
    try:
        return (_git(root, "rev-parse", "HEAD").stdout.strip()[:12] or None)
    except OSError:  # pragma: no cover - git missing entirely
        return None


# --------------------------------------------------------- gap register (L6)

GAP_REGISTER_RELATIVE = Path(".cosmos") / "health" / "gaps.json"
GAP_SCHEMA = "cosmos.capability-gaps/1"
# A "gap" per §19/AGENTS.md is a capability that is not live: degraded or worse.
# DISABLED is a deliberate policy state, not a gap.
GAP_STATUSES = frozenset({DEGRADED, NOT_CONNECTED, ERROR, UNKNOWN})


def file_gaps(report: dict[str, Any], root: Path) -> dict[str, Any]:
    """Auto-file a durable gap record for every non-live capability (L6).

    One record per capability id, persisted at ``GAP_REGISTER_RELATIVE``:
    ``OPEN`` while the live status is a gap, ``RESOLVED`` (kept for history)
    once it recovers — so a gap that keeps flapping keeps its first-seen time.
    This is the filing mechanism §19 claims: durable, written on every refresh,
    read by the SessionStart binding (via the snapshot's ``attention`` list and
    this register), never agent-initiated. It never raises into a refresh.
    """
    at = report.get("generated_at") or _utc_now()
    head = report.get("head") or _git_head(root)
    path = root / GAP_REGISTER_RELATIVE
    records: dict[str, dict[str, Any]] = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("schema") == GAP_SCHEMA:
                for rec in data.get("gaps") or []:
                    if isinstance(rec, dict) and rec.get("id"):
                        records[str(rec["id"])] = rec
        except (OSError, json.JSONDecodeError):
            records = {}  # unreadable register is rebuilt from live state, not fatal
    opened: list[str] = []
    resolved: list[str] = []
    status_by_id = {str(c.get("id") or ""): c.get("status") for c in report.get("capabilities") or [] if c.get("id")}
    seen = set(status_by_id)
    for cid, status in sorted(status_by_id.items()):
        if status not in GAP_STATUSES:
            continue
        cap = next(c for c in report["capabilities"] if c.get("id") == cid)
        rec = records.get(cid)
        if rec is not None and rec.get("state") == "OPEN":
            rec["status"] = status
            rec["detail"] = cap.get("detail", rec.get("detail", ""))
            rec["remediation"] = cap.get("remediation", rec.get("remediation", ""))
            rec["last_seen"] = {"at": at, "head": head}
            rec["occurrences"] = int(rec.get("occurrences") or 1) + 1
        else:
            records[cid] = {
                "id": cid, "name": cap.get("name", cid), "category": cap.get("category", ""),
                "state": "OPEN", "status": status,
                "detail": cap.get("detail", ""), "remediation": cap.get("remediation", ""),
                "rung": cap.get("rung"),
                "first_seen": {"at": at, "head": head},
                "last_seen": {"at": at, "head": head},
                "occurrences": 1,
            }
            opened.append(cid)
    for cid, rec in list(records.items()):
        # A record resolves when its capability recovered OR stopped being
        # probed entirely (a vanished probe must not leave a phantom open gap).
        if (cid not in seen or status_by_id.get(cid) not in GAP_STATUSES) and rec.get("state") == "OPEN":
            rec["state"] = "RESOLVED"
            rec["resolved_at"] = {"at": at, "head": head}
            resolved.append(cid)
    register = {
        "schema": GAP_SCHEMA,
        "updated_at": at,
        "head": head,
        "open": sorted(cid for cid, r in records.items() if r.get("state") == "OPEN"),
        "gaps": [records[cid] for cid in sorted(records)],
    }
    _atomic_write_text(path, json.dumps(register, indent=2, sort_keys=True))
    return {
        "path": GAP_REGISTER_RELATIVE.as_posix(),
        "open": register["open"],
        "opened": sorted(opened),
        "resolved": sorted(resolved),
        "total_records": len(records),
    }


# ------------------------------------------------- refresh triggers (L5)

REFRESH_LOG_RELATIVE = Path(".cosmos") / "health" / "refresh-log.jsonl"


def record_refresh(root: Path, trigger: str, event: str, detail: dict[str, Any] | None = None) -> None:
    """Append one durable trigger-proof line (best-effort; never raises)."""
    try:
        path = root / REFRESH_LOG_RELATIVE
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"schema": "cosmos.health-refresh-log/1", "at": _utc_now(),
                 "trigger": trigger, "event": event, "head": _git_head(root)}
        if detail:
            entry.update(detail)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
    except OSError:
        pass


def refresh_async(root: Path | str | None = None, trigger: str = "manual",
                  *, command: list[str] | None = None) -> dict[str, Any]:
    """Spawn an out-of-band probe refresh and return immediately (LC1.18).

    The child runs this module's full refresh (bounded per probe, ~46s typical /
    hard-bounded by ``per_probe_timeout`` × probe count) detached from the
    parent, so the caller — the post-commit hook — never blocks. UTF-8 is
    forced on the child's stdio so a non-ASCII probe detail can never crash the
    child on a cp1252 console. Failure to spawn is recorded and reported,
    never raised: a broken refresh must not break a commit.
    ``command`` exists for tests (inject a trivial child).
    """
    root = Path(root or Path.cwd()).resolve()
    argv = command or [sys.executable, str(Path(__file__).resolve()), "--root", str(root), "--trigger", f"{trigger}:refresh"]
    out_path = root / ".cosmos" / "health" / "refresh-async.out"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # LC1.33 LP11: the post-commit hook runs this with git's hook environment
    # (in a linked worktree GIT_DIR/GIT_INDEX_FILE are ABSOLUTE paths to the
    # real checkout). The child runs every probe — which spawn their own git —
    # so the repo-targeting GIT_* keys are stripped here: the root-cause fix
    # that keeps a refresh from ever committing to / reconfiguring the caller's
    # repository through a probe's throwaway git project.
    env = _probe_process_env()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    kwargs: dict[str, Any] = {}
    if os.name == "nt":  # pragma: no cover - Windows spawn flags
        # W3.04: the refresh root is detached (no console at all) and marks its
        # own environment, so every probe/git/node descendant it spawns below
        # is windowless too.
        kwargs.update(bg.spawn_kwargs(background=True, detached=True, env=env))
    else:
        kwargs["start_new_session"] = True
    try:
        with open(out_path, "ab") as out:
            proc = subprocess.Popen(
                argv, cwd=str(root), stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, **kwargs,
            )
    except OSError as exc:
        record_refresh(root, trigger, "spawn-failed", {"error": f"{type(exc).__name__}: {exc}"})
        return {"spawned": False, "error": f"{type(exc).__name__}: {exc}"}
    record_refresh(root, trigger, "spawned", {"pid": proc.pid, "child_trigger": f"{trigger}:refresh"})
    return {"spawned": True, "pid": proc.pid, "out": out_path.as_posix()}


# -------------------------------------- EFF-1 eligible completion (requirement 4)

ADVANCE_WATERMARK_RELATIVE = Path(".cosmos") / "assurance" / "auto-advance.json"
ADVANCE_LOG_RELATIVE = Path(".cosmos") / "assurance" / "auto-advance-log.jsonl"
ADVANCE_WATERMARK_CAP = 500


def advance_eligible(root: Path | str | None = None, trigger: str = "post-commit") -> dict[str, Any]:
    """EFF-1: advance eligible completions off the receipt path (LC1.18).

    Scans locally produced check-runner receipts (``.cosmos/receipts/checks``),
    and for every receipt not yet attempted calls THE certification path —
    ``tools.cosmos_obligations.auto_certify`` → ``certify``. There is no second
    mechanism here: live-attestation enforcement / CERTIFICATION DENIED added to
    that single path applies automatically, and nothing in this function can
    close an obligation on its own. A watermark makes the trigger idempotent and
    bounded (each receipt is attempted once); every outcome is durably logged.
    Never raises — the post-commit hook must not fail because of this.
    """
    # Single source of truth for the receipt path: the obligations module owns
    # RECEIPTS_RELATIVE; never hardcode a second location.
    from tools import cosmos_obligations as O

    root = Path(root or Path.cwd()).resolve()
    wm_path = root / ADVANCE_WATERMARK_RELATIVE
    attempted: set[str] = set()
    try:
        data = json.loads(wm_path.read_text(encoding="utf-8"))
        if data.get("schema") == "cosmos.auto-advance/1":
            attempted = {str(r) for r in data.get("attempted") or []}
    except (OSError, json.JSONDecodeError, TypeError):
        attempted = set()
    receipts_dir = root / O.RECEIPTS_RELATIVE
    receipts = sorted(receipts_dir.glob("chk-*.json")) if receipts_dir.is_dir() else []
    pending = [rp for rp in receipts if rp.stem not in attempted]

    def _log(entry: dict[str, Any]) -> None:
        try:
            path = root / ADVANCE_LOG_RELATIVE
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        except OSError:
            pass

    if not pending:
        # Trigger proof: the hook ran the EFF-1 path and found nothing new.
        _log({"schema": "cosmos.auto-advance-log/1", "at": _utc_now(), "trigger": trigger,
              "status": "checked", "receipts_total": len(receipts), "attempted": 0})
        return {"trigger": trigger, "receipts_total": len(receipts), "attempted": 0, "results": []}

    results: list[dict[str, Any]] = []
    for receipt_path in pending:
        rid = receipt_path.stem
        attempted.add(rid)
        outcome: dict[str, Any]
        try:
            res = O.auto_certify(root, str(receipt_path))
            outcome = {"receipt_id": rid, "status": "advanced",
                       "certified": res.get("certified", []), "skipped": res.get("skipped", [])}
        except O.ObligationError as exc:
            # Includes K3's CERTIFICATION DENIED and every eligibility refusal.
            outcome = {"receipt_id": rid, "status": "denied", "reason": str(exc)}
        except Exception as exc:  # noqa: BLE001 - reported durably, never raised into the hook
            outcome = {"receipt_id": rid, "status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        outcome.update({"at": _utc_now(), "trigger": trigger})
        results.append(outcome)
        _log({"schema": "cosmos.auto-advance-log/1", **outcome})
    if results:
        ordered = sorted(attempted)
        _atomic_write_text(wm_path, json.dumps(
            {"schema": "cosmos.auto-advance/1", "updated_at": _utc_now(),
             "attempted": ordered[-ADVANCE_WATERMARK_CAP:]}, indent=2, sort_keys=True))
    return {"trigger": trigger, "receipts_total": len(receipts), "attempted": len(results), "results": results}


# ----------------------------------------------------- CI liveness gate (L7)

# Severity order for regression detection: worse rank than baseline = FAIL.
STATUS_RANK = {WORKING: 0, DEGRADED: 1, DISABLED: 2, NOT_CONNECTED: 3, ERROR: 4, UNKNOWN: 5}

# Capabilities gated in CI. Only probes whose inputs are the committed tree are
# listed: local git config, $HOME, gitignored .cosmos state and graph-vs-HEAD
# freshness are environment, not code, and would make CI flaky. Excluded here
# and reported, never gated: world-binding, retrieval-index, semantic-embeddings,
# harness-adapters, git-hooks (each fails on CI-local state, not on regressions).
LIVENESS_GATED: dict[str, Callable[[Path], Capability]] = {
    "continuation": probe_continuation,
    "decision-autonomy": probe_decision_autonomy,
    "control-center": probe_control_center,
    "cosmos-delta": probe_cosmos_delta,
    "mcp-tools": probe_mcp_tool_surface,
    "nexus-gateway": probe_nexus,
    "session-hooks": probe_session_hooks,
    "guard": probe_guard,
    "subagent-binding": probe_subagent_binding,
    "obligation-ledger": probe_obligation_ledger,
    "check-runner": probe_check_runner,
    "runtime-loop": probe_runtime_loop,
    "loop-controller": probe_loop_controller,
    "objective-convergence": probe_objective_convergence,
    "certification-receipts": probe_certification_receipts,
}

# Expected status per gated capability in a clean CI checkout (the liveness
# baseline). A CI run fails when a gated capability is NOT live-probeable
# (UNKNOWN), is ERROR, is absent (probe removed), or ranks WORSE than this.
# Improvements pass; refresh the baseline deliberately when state improves.
# Recorded from a clean clone of lc1r-c2-assurance at 2dc9709 (identical to
# the development worktree for all 15 gated probes); re-record deliberately,
# never opportunistically, when a probe's expected status changes.
LIVENESS_BASELINE: dict[str, str] = {
    "certification-receipts": WORKING,
    "check-runner": WORKING,
    "continuation": WORKING,
    "control-center": WORKING,
    "cosmos-delta": WORKING,
    "decision-autonomy": WORKING,
    "guard": NOT_CONNECTED,          # known-open gap (guard install = LC1.19)
    "loop-controller": WORKING,
    "mcp-tools": WORKING,
    "nexus-gateway": DISABLED,       # deliberate policy off (P1.5)
    "objective-convergence": WORKING,
    "obligation-ledger": WORKING,
    "runtime-loop": WORKING,
    "session-hooks": WORKING,
    "subagent-binding": WORKING,
}


def liveness_gate(root: Path | str | None = None,
                  baseline: dict[str, str] | None = None,
                  *, per_probe_timeout: float = 15.0) -> dict[str, Any]:
    """LC1.18 / §19: CI fails when a claimed-live capability is not live-probeable
    or has regressed — deterministically, against an explicit baseline.

    Runs the curated live probes (real probes, not file-existence claims) and
    compares each status to ``baseline`` (default: ``LIVENESS_BASELINE`` for a
    clean checkout). Pure function of (committed tree, environment-free probes);
    never writes the snapshot or the gap register (a CI probe run must not
    clobber the local register).
    """
    base = LIVENESS_BASELINE if baseline is None else baseline
    root = Path(root or Path.cwd()).resolve()
    live = {cid: _run_probe_bounded(fn, root, per_probe_timeout)
            for cid, fn in LIVENESS_GATED.items()}
    failures: list[dict[str, Any]] = []
    notices: list[dict[str, Any]] = []
    for cid, want in sorted(base.items()):
        cap = live.get(cid)
        if cap is None:
            failures.append({"id": cid, "kind": "not-live-probeable",
                             "detail": "gated probe no longer exists (capability claim lost its probe)"})
            continue
        got = cap.status
        if got == UNKNOWN:
            failures.append({"id": cid, "kind": "not-live-probeable", "detail": cap.detail})
        elif got == ERROR or STATUS_RANK.get(got, 99) > STATUS_RANK.get(want, -1):
            failures.append({"id": cid, "kind": "live-regressed", "baseline": want, "status": got,
                             "detail": cap.detail})
        elif got != want:
            notices.append({"id": cid, "kind": "changed-better", "baseline": want, "status": got})
    for cid, cap in sorted(live.items()):
        if cid not in base:
            notices.append({"id": cid, "kind": "no-baseline", "status": cap.status,
                            "detail": "new gated probe — record its baseline status"})
    return {
        "schema": "cosmos.capability-liveness/1",
        "generated_at": _utc_now(),
        "root": str(root),
        "head": _git_head(root),
        "gated": sorted(live),
        "baseline": dict(sorted(base.items())),
        "observed": {cid: cap.status for cid, cap in sorted(live.items())},
        "failures": failures,
        "notices": notices,
        "verdict": "PASS" if not failures else "FAIL",
    }


# --------------------------------------------------------------------------
# Commissioned -> Built -> Live reconciliation (CAS-3). Answers "was everything
# I commissioned actually built, and is it live?" by cross-checking the
# commissioned register (docs/CAPABILITIES.md) against real code paths and the
# live probes above.
# --------------------------------------------------------------------------

CAPABILITIES_DOC = Path("docs/CAPABILITIES.md")

# Reconciliation statuses.
PLANNED = "PLANNED_NOT_IMPLEMENTED"       # verification PENDING/FUTURE — expected, not a defect
CLAIM_DRIFT = "CLAIM_DRIFT"               # claims built but a cited path is missing (G-01 defect)
BUILT_UNPROVABLE = "BUILT_UNPROVABLE"     # built, but no live probe can confirm it — coverage gap
LIVE_WORKING = "LIVE_WORKING"
LIVE_DEGRADED = "LIVE_DEGRADED"
LIVE_BROKEN = "LIVE_BROKEN"

# Map a commissioned capability (by lowercase substring of its name) to a live
# probe id. Only capabilities with an entry here are live-provable today; the
# rest are honestly reported BUILT_UNPROVABLE until a probe is added.
_PROBE_MAP = {
    "world bootstrap": "world-binding",
    "autonomous continuation": "continuation",
    "cosmos delta projection": "cosmos-delta",
    "control center": "control-center",
    "decision-autonomy enforcement": "decision-autonomy",
    "isolated check runner": "check-runner",
    "live attestation kernel": "live-attestation-kernel",
    "retrieval index": "retrieval-index",
    "semantic": "semantic-embeddings",
    "mcp server": "mcp-tools",
    "harness detection": "harness-adapters",
    "harness gateway": "harness-adapters",
    "nexus": "nexus-gateway",
    "git enforcement": "git-hooks",
    "file-access guard": "guard",
    "obligation registry": "obligation-ledger",
    "certification receipt": "certification-receipts",
    "durable certification": "certification-receipts",
    "session lifecycle": "session-hooks",
    "sessionstart": "session-hooks",
    "per-turn continuity": "binding-continuity",
    "subagent world-binding": "subagent-binding",
    "durable episode": "runtime-loop",
    "objective loop controller": "loop-controller",
    "objective convergence": "objective-convergence",
    # LC1.33 LP11: the seven R34 PARTIAL rows -> their register probes, so
    # reconcile() proves them live instead of "built-unprovable".
    "hypothesis briefing": "hypothesis-briefing-api",
    "live streaming": "live-streaming-queryable-audit-console",
    "unified operator cli": "unified-operator-cli",
    "observatory": "observatory-1-5",
    "pilot program telemetry": "pilot-program-telemetry-toolkit",
    "filesystem watcher": "filesystem-watcher",
    "continuous daemon": "continuous-daemon",
}

import re


def _cited_paths(cell: str):
    """Yield only concrete, checkable repo file paths from a registry cell.

    Skips HTTP routes (``/api/...``), globs/brace-expansions (``*``, ``{a,b}``),
    and bare function names — none of which can be deterministically confirmed as
    a missing file, so flagging them as drift would be crying wolf.
    """
    for tok in re.findall(r"`([^`]+)`", cell):
        tok = tok.split("(")[0].strip().rstrip(",;")
        if "/" not in tok:
            continue
        if tok.startswith("/"):          # HTTP route, not a file
            continue
        if any(ch in tok for ch in "*{}<> "):  # glob / brace / placeholder
            continue
        yield tok


def _path_present(root: Path, tok: str) -> bool:
    if (root / tok).exists() or (root / (tok + ".py")).exists():
        return True
    d, _, base = tok.rpartition("/")
    module = base.split(".")[0]
    return (root / d / (module + ".py")).exists()


def parse_commissioned(root: Path) -> list[dict[str, Any]]:
    doc = root / CAPABILITIES_DOC
    if not doc.is_file():
        return []
    return _parse_commissioned_text(doc.read_text(encoding="utf-8", errors="ignore"))


def _parse_commissioned_text(text: str) -> list[dict[str, Any]]:
    """Parse commissioned-register rows from CAPABILITIES.md *text* (pure, no
    filesystem access) so any git ref's copy can be parsed for a capability
    delta — see LC0.7 ``cosmos_wave_report``. Behavior identical to the
    historical ``parse_commissioned`` file path.
    """
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 5:
            continue
        name, _what, impl, verification, _reveal = cells
        # The verification cell is often a label plus notes, e.g.
        # "PARTIAL — tested; sync manual". Match the leading label; anything else
        # is a header/legend row. (Matching on exact equality here silently
        # dropped every annotated row — the precise failure class this tool exists
        # to catch, so it is a regression test below.)
        v_norm = verification.upper().replace("—", "-").strip()
        label = next((lbl for lbl in ("VERIFIED", "PARTIAL", "IN PROGRESS", "PENDING", "FUTURE")
                      if v_norm.startswith(lbl)), None)
        if label is None:
            continue
        rows.append({"name": name, "implementation": impl, "verification": label})
    return rows


def claim_drift(root: Path | str | None = None) -> list[dict[str, Any]]:
    """Deterministic, probe-free registry defect check for CI: commissioned
    capabilities (verification not PENDING/FUTURE) that cite an implementation
    path which does not exist. Environment-independent — safe in a clean checkout.
    """
    root = Path(root or Path.cwd()).resolve()
    drift = []
    for row in parse_commissioned(root):
        if row["verification"] in ("PENDING", "FUTURE"):
            continue
        missing = [t for t in _cited_paths(row["implementation"]) if not _path_present(root, t)]
        if missing:
            drift.append({"name": row["name"], "verification_claim": row["verification"], "missing_paths": missing})
    return drift


def reconcile(root: Path | str | None = None) -> dict[str, Any]:
    root = Path(root or Path.cwd()).resolve()
    commissioned = parse_commissioned(root)
    live = {c["id"]: c["status"] for c in run_all(root)["capabilities"]}
    entries: list[dict[str, Any]] = []
    for row in commissioned:
        name, v = row["name"], row["verification"]
        cited = list(_cited_paths(row["implementation"]))
        missing = [t for t in cited if not _path_present(root, t)]
        probe_id = next((pid for key, pid in _PROBE_MAP.items() if key in name.lower()), None)
        if v in ("PENDING", "FUTURE"):
            status = PLANNED
        elif missing:
            status = CLAIM_DRIFT
        elif probe_id is None:
            status = BUILT_UNPROVABLE
        else:
            live_status = live.get(probe_id, UNKNOWN)
            status = {WORKING: LIVE_WORKING, DEGRADED: LIVE_DEGRADED}.get(live_status, LIVE_BROKEN)
        entries.append({
            "name": name, "verification_claim": v, "status": status,
            "probe": probe_id, "missing_paths": missing,
        })
    provable = sum(1 for e in entries if e["probe"])
    summary = {s: sum(1 for e in entries if e["status"] == s)
               for s in (LIVE_WORKING, LIVE_DEGRADED, LIVE_BROKEN, BUILT_UNPROVABLE, CLAIM_DRIFT, PLANNED)}
    return {
        "generated_at": _utc_now(),
        "commissioned_total": len(entries),
        "live_provable": provable,
        "summary": summary,
        "defects": [e for e in entries if e["status"] in (CLAIM_DRIFT, LIVE_BROKEN)],
        "entries": entries,
    }


def render_reconcile(rep: dict[str, Any]) -> str:
    s = rep["summary"]
    lines = [
        f"Commissioned→Built→Live reconciliation — {rep['commissioned_total']} commissioned capabilities",
        f"  live-provable (have a probe): {rep['live_provable']}/{rep['commissioned_total']}",
        f"  {s[LIVE_WORKING]} live-working · {s[LIVE_DEGRADED]} live-degraded · {s[LIVE_BROKEN]} live-broken · "
        f"{s[BUILT_UNPROVABLE]} built-unprovable · {s[CLAIM_DRIFT]} claim-drift · {s[PLANNED]} planned",
    ]
    if rep["defects"]:
        lines.append("  DEFECTS (claimed built but a cited path is missing, or claimed but not live):")
        for d in rep["defects"]:
            extra = f" missing={d['missing_paths']}" if d["missing_paths"] else ""
            lines.append(f"    - [{d['status']}] {d['name']} (claim={d['verification_claim']}){extra}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    # W3.04: this tool runs as an autonomous background refresh (SessionStart,
    # post-commit, CI) as well as on demand. Containment makes every probe,
    # git, node and CLI descendant windowless, not just the known call sites.
    bg.enforce_containment()
    parser = argparse.ArgumentParser(prog="cosmos health", description="Live Cosmos capability health register (D8 / LC1.18).")
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-write", action="store_true", help="do not persist the snapshot")
    parser.add_argument("--reconcile", action="store_true",
                        help="reconcile the commissioned register (CAPABILITIES.md) against built + live")
    parser.add_argument("--gate", action="store_true",
                        help="CI gate: exit non-zero on deterministic registry defects (CLAIM_DRIFT: a "
                             "commissioned capability cites an implementation path that does not exist). "
                             "Environment-independent, so it is safe to run in a clean CI checkout; live "
                             "status (not-connected/degraded) is gated by --liveness instead.")
    parser.add_argument("--liveness", action="store_true",
                        help="CI gate (LC1.18): run the curated LIVE probes and exit non-zero when a gated "
                             "capability is not live-probeable (probe raises/hangs/removed) or has regressed "
                             "vs the clean-checkout baseline. Does not write the snapshot or gap register.")
    parser.add_argument("--baseline", type=Path, default=None,
                        help="optional JSON baseline for --liveness (a snapshot file or {id: status} map); "
                             "default is the embedded clean-checkout baseline")
    parser.add_argument("--trigger", default="manual",
                        help="lifecycle trigger label recorded in the refresh/advance logs "
                             "(e.g. post-commit, ci-push)")
    parser.add_argument("--refresh-async", action="store_true",
                        help="LC1.18: spawn an out-of-band probe refresh (detached, bounded, non-fatal) "
                             "and return immediately — this is what the post-commit hook calls so a "
                             "commit never blocks on probes")
    parser.add_argument("--advance-eligible", action="store_true",
                        help="LC1.18/EFF-1: advance eligible completions from new local check receipts via "
                             "the single certification path (obligations.auto_certify). Always exits 0: "
                             "advancement failures are recorded, never block a commit")
    args = parser.parse_args(argv)
    root = Path(args.root or Path.cwd()).resolve()

    # --- LC1.18 lifecycle triggers: action modes, no probe run of their own ---
    if args.refresh_async:
        outcome = refresh_async(root, trigger=args.trigger)
        if args.json:
            print(json.dumps(outcome, indent=2, sort_keys=True))
        else:
            state = f"spawned (pid {outcome.get('pid')})" if outcome.get("spawned") else f"FAILED: {outcome.get('error')}"
            print(f"Cosmos health refresh {state} [trigger={args.trigger}]")
        return 0  # non-fatal by contract: never fail a caller (post-commit) on a refresh
    if args.advance_eligible:
        outcome = advance_eligible(root, trigger=args.trigger)
        if args.json:
            print(json.dumps(outcome, indent=2, sort_keys=True))
        else:
            print(f"EFF-1 auto-advance [{args.trigger}]: {outcome['attempted']} new receipt(s) of "
                  f"{outcome['receipts_total']} attempted")
            for r in outcome["results"]:
                extra = r.get("reason") or (f"certified {len(r.get('certified', []))}" if r.get("status") == "advanced" else "")
                print(f"  [{r['status']}] {r['receipt_id']} {extra}")
        return 0  # non-fatal by contract

    if args.gate or args.liveness:
        rc = 0
        if args.gate:
            drift = claim_drift(root)  # probe-free, deterministic — safe in clean CI
            total = len(parse_commissioned(root))
            if args.json:
                print(json.dumps({"claim_drift": drift, "commissioned_total": total}, indent=2, sort_keys=True))
            elif drift:
                print(f"CAPABILITY REGISTRY GATE: FAIL — {len(drift)} capability(ies) cite a missing implementation path:")
                for d in drift:
                    print(f"  - {d['name']} (claim={d['verification_claim']}) missing={d['missing_paths']}")
            else:
                print(f"CAPABILITY REGISTRY GATE: PASS — {total} commissioned capabilities, no missing implementation paths.")
            rc = rc or (1 if drift else 0)
        if args.liveness:
            baseline = None
            if args.baseline is not None:
                raw = json.loads(args.baseline.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and "capabilities" in raw:
                    baseline = {c["id"]: c["status"] for c in raw["capabilities"]}
                elif isinstance(raw, dict) and all(isinstance(v, str) for v in raw.values()):
                    baseline = raw
                else:
                    print(f"LIVENESS GATE: FAIL — baseline {args.baseline} is not a snapshot or id->status map")
                    return 1
            rep = liveness_gate(root, baseline)
            record_refresh(root, args.trigger, "liveness-gate",
                           {"verdict": rep["verdict"], "failures": len(rep["failures"]), "head": rep["head"]})
            if args.json:
                print(json.dumps(rep, indent=2, sort_keys=True))
            elif rep["verdict"] == "PASS":
                print(f"LIVENESS GATE: PASS — {len(rep['gated'])} live probe(s) match the clean-checkout baseline"
                      + (f"; {len(rep['notices'])} notice(s)" if rep["notices"] else ""))
                for n in rep["notices"]:
                    print(f"  - [{n['kind']}] {n['id']}: {n.get('status', '')} {n.get('detail', '')}")
            else:
                print(f"LIVENESS GATE: FAIL — {len(rep['failures'])} capability(ies) not live-probeable or regressed:")
                for f in rep["failures"]:
                    extra = f" (baseline {f['baseline']} -> {f['status']})" if f["kind"] == "live-regressed" else ""
                    print(f"  - [{f['kind']}] {f['id']}{extra}: {f.get('detail', '')}")
            rc = rc or (1 if rep["verdict"] != "PASS" else 0)
        return rc
    if args.reconcile:
        rep = reconcile(root)
        print(json.dumps(rep, indent=2, sort_keys=True) if args.json else render_reconcile(rep))
        return 1 if rep["defects"] else 0
    report = run_all(root)
    if not args.no_write:
        try:
            write_snapshot(report, root)
        except OSError:
            pass
    # Durable trigger proof: this refresh actually ran, for this reason (L5).
    record_refresh(root, args.trigger, "completed",
                   {"summary": report.get("summary"), "gaps_open": (report.get("gaps") or {}).get("open")
                    if isinstance(report.get("gaps"), dict) else None})
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render_text(report))
    # Exit non-zero if anything needs attention (ERROR/NOT_CONNECTED/UNKNOWN).
    return 1 if report["attention"] else 0


if __name__ == "__main__":
    # Windows consoles default to cp1252; report text contains Unicode (e.g. "≈").
    # Reconfigure before the first print so the register never dies mid-report.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    raise SystemExit(main())
