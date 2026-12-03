"""The merge gate as a service on this machine (owner milestone F3, 2026-10-11).

``cosmos setup`` installs it and starts it; ``cosmos setup --remove`` takes it out; ``cosmos status`` shows it.

The pattern is the progress watchdog's: a background process, a pid file under the gate home, and an ensure step
that starts it only when it is not running. It survives restarts through a logon entry in the user's Startup folder (no administrator rights needed). The logon
entry is a VBScript that runs ``pythonw -m tools.cosmos_gate serve`` hidden: wscript and pythonw have no console, so
nothing opens at logon. The process watches the owner's repository through the owner's ``gh`` login, and it records
its own pid when it starts. Nothing here touches branch protection.
"""
from __future__ import annotations

import json
import os
from tools import cosmos_proc as subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from tools import cosmos_gate as gate

REPO = "Mbuso-Harvey/Cosmos"
SERVICE_NAME = "cosmos-gate"
PID_FILE = "service.json"
STATUS_FILE = "serve-status.json"
STARTUP_NAME = "CosmosGate.vbs"
LEGACY_STARTUP_NAME = "CosmosGate.cmd"  # the earlier logon entry: it opened a console window, so install removes it
PS_FILE = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]

# X-120: a real liveness heartbeat. A pid being alive is not evidence that a round is advancing: a gate service can sit
# inside a long judgement forever. The service publishes HEARTBEAT_FILE at round start (claim_pid) and at round end
# (record_round), with the PR(s) judged and the time that work began. It advances ONLY on real progress: there is no
# background ticker. Instead of a constant staleness threshold, each tick carries an absolute ``deadline``; the service is
# considered expired (and self-repair restarts it) only when ``now > deadline + 120``. A constant threshold was wrong:
# 31 checks have timeout_s: 2400 and demo:g_gate_run ran 995.77 s on PR #522, so a long, progressing round must be
# judged by its own deadline, not a fixed 900 s. ``stale`` remains a display field only; ``expired`` drives the restart.
# Nothing here removes or narrows any gate check.
HEARTBEAT_FILE = "service-heartbeat.json"
HEARTBEAT_STALE_AFTER_S = 900.0  # display only: a heartbeat this old is shown as stale, but expiry is deadline-driven


def heartbeat_path() -> Path:
    return gate.gate_home() / HEARTBEAT_FILE


def _stamp(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _read_heartbeat(path: Optional[Path] = None) -> dict[str, Any]:
    target = path or heartbeat_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_heartbeat(phase: str = "idle", pr: Any = None, started: Optional[str] = None,
                    pid: Optional[int] = None, at: Optional[float] = None,
                    deadline: Optional[float] = None) -> dict[str, Any]:
    """Atomically publish one heartbeat tick under the gate home. A tick is written only on real progress — round start
    (claim_pid / start_round) or round end (record_round) — never from a timer. ``pr`` and ``started`` name the work in
    progress; ``deadline`` is the absolute epoch after which the heartbeat is expired (plus a 120 s grace)."""
    epoch = time.time() if at is None else float(at)
    numbers = sorted({int(value) for value in (pr or []) if str(value).isdigit() and int(value) > 0})
    record = {"schema": "cosmos.gate-heartbeat/1", "pid": os.getpid() if pid is None else int(pid),
              "at": epoch, "at_iso": _stamp(epoch), "phase": phase, "pr": numbers, "started": started,
              "deadline": deadline}
    path = heartbeat_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(record, indent=1), encoding="utf-8")
    os.replace(temporary, path)
    return record


def start_round(deadline: Optional[float] = None) -> dict[str, Any]:
    """The round-start progress tick (X-120). Called by the gate's serve loop after the heavy lock is acquired. It opens a
    judging phase with a fresh timestamp and the round's deadline; every check result advances it again via
    ``tick_progress``, and ``record_round`` closes it as idle. Never called from a timer."""
    return write_heartbeat(phase="judging", pr=[], started=_stamp(time.time()), deadline=deadline)


def tick_progress(pr: Optional[list[int]] = None) -> dict[str, Any]:
    """The after-each-check-result progress tick (X-120). Called by the gate's run_checks when a check finishes. It keeps
    the round's phase, PR list, start time and deadline and only advances the timestamp, so a round that is actually
    progressing stays fresh without any background ticker, while a round that stops progressing goes past its deadline."""
    previous = heartbeat()
    started = previous.get("started") or previous.get("at_iso") or _stamp(time.time())
    phase = previous.get("phase") or "judging"
    if phase in ("", "unknown", "starting"):
        phase = "judging"
    pr_numbers = pr if pr is not None else previous.get("pr") or []
    return write_heartbeat(phase=phase, pr=pr_numbers, started=started, deadline=previous.get("deadline"))


def heartbeat(path: Optional[Path] = None) -> dict[str, Any]:
    """The last published heartbeat with its freshness. ``expired`` (``now > deadline + 120``, or no deadline at all) is
    what self-repair restarts on; ``stale`` remains a display field only. ``judging`` reports a judgement the record says
    is in progress."""
    data = _read_heartbeat(path)
    if not data:
        return {"present": False, "expired": True, "stale": True, "age_seconds": None, "deadline": None,
                "phase": "unknown", "judging": False, "pr": [], "started": None, "pid": None, "at_iso": None}
    raw_at = data.get("at")
    try:
        age = None if raw_at is None else max(0.0, time.time() - float(raw_at))
    except (TypeError, ValueError):
        age = None
    deadline = data.get("deadline")
    try:
        now = time.time()
        expired = deadline is None or now > float(deadline) + 120
    except (TypeError, ValueError):
        expired = True
    phase = str(data.get("phase") or "unknown")
    return {"present": True, "expired": expired, "stale": age is None or age > HEARTBEAT_STALE_AFTER_S,
            "age_seconds": age, "deadline": deadline, "phase": phase, "judging": phase == "judging",
            "pr": list(data.get("pr") or []), "started": data.get("started"), "pid": data.get("pid"), "at_iso": data.get("at_iso")}


def _test(name: str, watches: list[str], python: str) -> dict[str, Any]:
    """A unit-test module, mapped to the paths it covers. It is required on every PR that changes those paths and
    that has the module at its head; a PR without the module records it as not applicable (never removed)."""
    module = f"runtime/tests/{name}.py"
    return {"name": f"test:{name}", "class": "test", "module": module, "when_changed": watches, "timeout_s": 900,
            "argv": [python, "-m", "unittest", f"runtime.tests.{name}"]}


def _demo(name: str, script: str, watches: list[str], python: str) -> dict[str, Any]:
    """A demo script, mapped to the paths it covers. Like a test module it is required only where its script exists at the
    PR head, and recorded as not applicable where it does not (never removed)."""
    return {"name": name, "class": "demo", "module": script, "when_changed": watches, "timeout_s": 2400,
            "argv": [python, script]}


def strict_profile(python: str = sys.executable) -> dict[str, Any]:
    """The owner's gate profile for the real repository. Strict: the no-model demos (M2, M3, M4, M5z, watchdog), the
    unit tests mapped to the paths they cover, the repo-write guard and the holdout are always required. The model-driven
    demos are advisory (reported, never blocking). The real-project check runs read-only on a copy. The owner approves
    this profile's hash (`cosmos gate approve-profile`)."""
    demo_timeout = 2400
    # F-015 PR A: each always-run demo is keyed on the files it really uses (declared_inputs, read only by
    # cosmos_gate_fast.fingerprint), so a docs-only PR reuses its passing result. The install inputs are the ones
    # install.ps1 builds the installed package from; the helpers are the scripts and clients the demo runs or dot-sources.
    # Over-inclusion is fine; a missing input is not.
    install_inputs = ["tools/", "runtime/", "spec/", "schemas/", "catalogs/", "pyproject.toml", "README.md", "LICENSE",
                      "MANIFEST.in", "install.ps1", "install.sh", "scripts/demo/demo_common.ps1"]
    return {
        "strict": True,
        "required": [
            {"name": "compile", "class": "compile", "always": True,
             "argv": [python, "-m", "compileall", "-q", "tools"]},
            {"name": "demo:m2_attach", "class": "demo", "always": True, "timeout_s": demo_timeout,
             "argv": PS_FILE + ["scripts/demo/m2_attach.ps1"],
             "declared_inputs": install_inputs + ["scripts/demo/m2_attach.ps1", "scripts/demo/m2_mcp_client.py"]},
            {"name": "demo:m3_bind", "class": "demo", "always": True, "timeout_s": demo_timeout,
             "argv": PS_FILE + ["scripts/demo/m3_bind.ps1"],
             "declared_inputs": install_inputs + ["scripts/demo/m3_bind.ps1", "scripts/demo/m2_mcp_client.py"]},
            {"name": "demo:m4_remember", "class": "demo", "always": True, "timeout_s": demo_timeout,
             "argv": PS_FILE + ["scripts/demo/m4_remember.ps1"],
             "declared_inputs": install_inputs + ["scripts/demo/m4_remember.ps1", "scripts/demo/m2_mcp_client.py"]},
            {"name": "demo:m5z_autodetect -NoModel", "class": "demo", "timeout_s": demo_timeout,
             "when_changed": install_inputs + ["scripts/demo/m5z_autodetect.ps1", "scripts/demo/m5z_client.py",
                                               "scripts/demo/m5z_report.ps1"],
             "argv": PS_FILE + ["scripts/demo/m5z_autodetect.ps1", "-NoModel"],
             "declared_inputs": install_inputs + ["scripts/demo/m5z_autodetect.ps1", "scripts/demo/m5z_client.py",
                                                  "scripts/demo/m5z_report.ps1"]},
            {"name": "demo:w_watchdog -NoModel", "class": "demo", "timeout_s": demo_timeout,
             "when_changed": install_inputs + ["scripts/demo/w_watchdog.ps1"],
             "declared_inputs": install_inputs + ["scripts/demo/w_watchdog.ps1"],
             "argv": PS_FILE + ["scripts/demo/w_watchdog.ps1", "-NoModel"]},
            # X-133: the dispatch suite runs every step through tools/cosmos_vault_worker, so a worker change must select
            # it (PR #529 changed the worker and no such check ran).
            _test("test_cosmos_gate", ["tools/cosmos_gate", "tools/cosmos_vault_worker"], python),
            _test("test_cosmos_gate_f008", ["tools/cosmos_gate"], python),
            _test("test_cosmos_gate_runtime", ["tools/cosmos_gate"], python),
            # X-004/X-006 (Wave 2A): register the lessons regression module as a required check. Addition only — no
            # existing check is modified or narrowed, so X-131 adopts it on the next round after merge with no setup.
            _test("test_cosmos_gate_lessons", ["tools/cosmos_gate", "tools/cosmos_gate_backlog",
                                               "tools/cosmos_gate_governance", "runtime/tests/test_cosmos_gate_lessons.py"], python),
            # F-015's proof module (binder deadline, interrupted cohorts): also watches the process and scorecard code it
            # proves and its own tests (addition only, nothing weaker)
            _test("test_cosmos_gate_fast", ["tools/cosmos_gate", "tools/cosmos_proc", "tools/cosmos_scorecard",
                                            "runtime/tests/test_cosmos_gate_fast.py"], python),
            # X-143: packaging/billing scanner changes execute their own regression suite (addition only).
            _test("test_cosmos_packaging_billing_gate",
                  ["tools/cosmos_packaging_billing_gate", "runtime/tests/test_cosmos_packaging_billing_gate.py"], python),
            # F-019 (the enforceable slice): decision cards, the AskUserQuestion guard
            _test("test_cosmos_decision_guard", ["tools/cosmos_decision_guard", "tools/cosmos_setup"], python),
            # F-019 (wave 2A): Cosmos writes the decision card (APPROVE / APPROVE WITH NOTES / DENY WITH NOTES, check id logged)
            _test("test_cosmos_check_proposal", ["tools/cosmos_check_proposal", "tools/cosmos_decision_guard", "tools/cosmos.py",
                                                 "tools/cosmos_gate_profile"], python),
            # owner directive 2026-10-13 (wave 1): several items per PR, and code categories with verified handovers
            _test("test_cosmos_gate_multi", ["tools/cosmos_gate", "tools/cosmos_gate_backlog"], python),
            # the backlog module's own tests (X-027 exact proof identification, X-030 Completes names its own id):
            # mapped to the module they cover (addition only, nothing weaker)
            _test("test_cosmos_gate_backlog", ["tools/cosmos_gate_backlog"], python),
            # F-009 (Cosmos Vault): registered ahead of the vault code so the gate can run them as required checks the
            # moment the F-009 PR brings the modules; until then each is recorded as not applicable (module absent)
            _test("test_cosmos_vault", ["tools/cosmos_vault", "tools/cosmos_gate",
                                        "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"], python),
            # F-009: the restricted worker's own regressions (disposable repository, parallel isolation, retained
            # evidence, the trusted-executable policy) are required wherever the worker or the holdout parent changes
            _test("test_cosmos_vault_worker", ["tools/cosmos_vault_worker", "tools/cosmos_gate_holdout",
                                               "tools/cosmos_gate", "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"], python),
            # F-009: the six reproduced failures at their entry points (the owner's commands, the judging service, the
            # vault's status command and the holdout parent), required wherever the acceptance or the judge changes
            _test("test_cosmos_vault_entry_points", ["tools/cosmos_vault", "tools/cosmos_gate",
                                                     "tools/cosmos_gate_holdout", "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"], python),
            _demo("demo:vault", "scripts/demo/vault_demo.py", ["tools/cosmos_vault", "tools/cosmos_gate", "scripts/demo/vault_demo",
                                                              "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"],
                  python),
            # F-009/R16: the ACTUAL offline bundle, built and exercised through its own interpreter and its own
            # generated entry points (a stub worker or a copied-byte comparison is not the proof)
            {"name": "demo:vault_bundle", "class": "demo", "module": "scripts/demo/vault_bundle.py",
             "when_changed": ["tools/cosmos_vault_bundle", "tools/cosmos_vault_install", "tools/cosmos_vault_service",
                              "scripts/demo/vault_bundle", "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"],
             "timeout_s": 2400,
             "argv": [python, "scripts/demo/vault_bundle.py",
                      "--bootstrap-inputs",
                      str(Path.home() / ".cosmos" / "gate" / "proof-inputs" / "af1ea51" / "cosmos-vault-proof.json"),
                      "--bootstrap-inputs-sha256",
                      "ed1c21e9f92104b6aa43db2fe4b631f3e0b55a440b0c8a47db3eb79a7ad9f2ab"]},
            # F-009: the cheap, real proof of the reviewed offline-inputs contract. demo:vault_bundle above stays the
            # full 300 s offline build; this check verifies the durable manifest, its wheel hashes, the offline build
            # backend and fail-closed behaviour in ~0.25 s instead of repeating that build on the same path filter
            # (it never passed there: #434, #437, #502 all failed with "no wheels"). Only argv changes; the name,
            # class, module, when_changed filter and timeout are deliberately identical to the previous definition.
            # The command names the MODULE, not TestOfflineProofInputs: the gate checks out each PR's exact SHA
            # (candidate_repository checks out FETCH_HEAD, not a merge with main), so heads that predate this change
            # do not contain that class. Naming the module runs the existing suite there and the new contract test
            # here and later, without touching those frozen heads.
            {"name": "demo:vault_bundle_offline", "class": "demo", "module": "scripts/demo/vault_bundle.py",
             "when_changed": ["tools/cosmos_vault_bundle", "tools/cosmos_vault_install", "tools/cosmos_vault_service",
                              "scripts/demo/vault_bundle", "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"],
             "timeout_s": 2400,
             "argv": [python, "-m", "unittest", "runtime.tests.test_cosmos_vault"]},
            # R15: the Linux distinct-principal leg (cosmos-owner / cosmos-svc / cosmos-agent), run in Docker
            _demo("demo:vault_linux", "scripts/demo/vault_linux_demo.py",
                  ["scripts/demo/vault_linux_demo.py", "scripts/demo/vault_linux.sh", "Dockerfile.vault",
                   "tools/cosmos_vault", "tools/cosmos_gate_linux",
                   "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"], python),
            # X-118: sealed-vault trust-readiness check (passes only when host vault is sealed and reports READY 18/18)
            _demo("demo:vault_trust_readiness", "scripts/demo/vault_trust_readiness.py",
                  ["scripts/demo/vault_trust_readiness", "docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"], python),
            # X-064: the tools the CI workflow and the git hooks start by their path. Registered with the fix, so the
            # gate can prove it.
            _test("test_cosmos_by_path", ["tools/cosmos.py", "tools/cosmos_capability_health.py", "tools/cosmos_capture_hook.py",
                                          "tools/cosmos_obligations.py", "tools/cosmos_session_start.py",
                                          "tools/cosmos_session_lifecycle.py", "tools/cosmos_guard.py",
                                          "tools/cosmos_mcp_server.py", "tools/__init__.py",
                                          "pyproject.toml", "runtime/tests/test_cosmos_by_path"], python),
            # X-114 (UserPromptSubmit continuity hook never blocks): registered before the delivery PR because the live
            # gate judges with main's profile; "not applicable" at a head that does not have its module.
            _test("test_cosmos_continuity_hook", ["tools/cosmos_session_start.py",
                                                  "tools/cosmos_continuity_wrapper.py",
                                                  "runtime/tests/test_cosmos_continuity_hook"], python),
            # X-123: Cosmos-installed project hooks and MCP servers run on pythonw without console window (PR #453).
            # Registered before PR #453 so the gate can prove it; not applicable at a head without its module.
            _test("test_cosmos_serving_hooks", ["tools/cosmos_serving", "tools/cosmos_setup",
                                                "runtime/tests/test_cosmos_serving_hooks"], python),
            # Registered so main's profile is a superset of the live gate's; "not applicable" where the module is absent.
            _demo("demo:x020_load", "scripts/demo/x020_load.py",
                  ["tools/cosmos_gate", "scripts/demo/x020_load", "runtime/tests/test_cosmos_gate_load",
                   "runtime/tests/gate_local_support"], python),
            _test("test_cosmos_gate_load",
                  ["tools/cosmos_gate", "runtime/tests/test_cosmos_gate_load", "runtime/tests/gate_local_support"], python),
            _test("test_cosmos_gate_skip",
                  ["tools/cosmos_gate", "runtime/tests/test_cosmos_gate_skip", "runtime/tests/gate_local_support"], python),
            _test("test_cosmos_enforce",
                  ["tools/cosmos_enforce", "runtime/tests/test_cosmos_enforce"], python),
            _test("test_cosmos_gate_categories", ["tools/cosmos_gate", "tools/cosmos_gate_categories"], python),
            _test("test_cosmos_gate_recheck", ["tools/cosmos_gate"], python),
            {"name": "demo:decision_guard", "class": "demo", "timeout_s": demo_timeout,
             "when_changed": ["tools/cosmos_decision_guard", "scripts/demo/decision_guard"],
             "argv": [python, "scripts/demo/decision_guard.py"]},
            # wave 2A (F-018, F-019, F-020, F-014): the replacements the wave's handovers name, path-filtered to their code
            _test("test_cosmos_stop_guard", ["tools/cosmos_stop_guard", "tools/cosmos_setup"], python),
            _test("test_cosmos_gate_override", ["tools/cosmos_gate", "tools/cosmos_gate_override", "tools/cosmos_override_gate"], python),
            _test("test_cosmos_wrong_direction", ["tools/cosmos_wrong_direction", "tools/cosmos_bind", "tools/cosmos_gate"], python),
            _test("test_cosmos_self_repair", ["tools/cosmos_self_repair", "tools/cosmos_setup", "tools/cosmos_gate_service", "tools/cosmos_gate_desktop"], python),
            # owner decision, Product-First Plan section 1c, item 6: .claude/settings.json registers no hook command
            _test("test_cosmos_settings_hooks", [".claude/settings.json", ".claude/hooks/"], python),
            # F-020 (owner directive): a core.hooksPath that disables the hooks is detected and unset; the guard runs under it
            _test("test_cosmos_git_hooks", ["tools/cosmos_git_hooks", "tools/cosmos_wrong_direction", "tools/cosmos_setup",
                                            "tools/cosmos_self_repair", "tools/cosmos_gate_service",
                                            "runtime/tests/test_cosmos_git_hooks"], python),
            # PR 391 (F-032, F-013, F-031 and the status report): registered before the delivery PR, because the live gate judges
            # a PR with main's profile, so a PR's own new checks cannot prove its items. Each is "not applicable" at a PR head
            # that does not have its module, and required from the moment the module is on main (nothing here changes any
            # existing entry).
            # F-032: cosmos ask (the owner asks Cosmos directly and gets its decision card)
            _demo("demo:ask", "scripts/demo/ask.py", ["tools/cosmos_check_proposal", "tools/cosmos_decision_rank",
                                                      "tools/cosmos_ask", "scripts/demo/ask",
                                                      "docs/decision-priorities.json", "tools/cosmos.py"], python),
            _test("test_cosmos_ask", ["tools/cosmos_ask", "tools/cosmos_check_proposal", "tools/cosmos.py"], python),
            # F-013: cosmos next (dispatches the next task from the backlog, one agent per task)
            _demo("demo:next", "scripts/demo/next.py", ["tools/cosmos_next", "scripts/demo/next", "docs/backlog.json",
                                                        "docs/handover.json", "tools/cosmos_bind", "tools/cosmos.py"], python),
            _test("test_cosmos_next", ["tools/cosmos_next", "tools/cosmos_bind", "tools/cosmos.py"], python),
            # H-15, H-33: cosmos report (project state and the owner's status report, generated from the backlog and the ledger)
            _demo("demo:report", "scripts/demo/report.py", ["tools/cosmos_report", "scripts/demo/report", "docs/backlog.json",
                                                            "docs/handover.json", "tools/cosmos_events", "tools/cosmos.py"], python),
            _test("test_cosmos_report", ["tools/cosmos_report", "tools/cosmos_events", "tools/cosmos.py"], python),
            # F-031: unattended safety (cosmos pause / resume / budget, and the process limits of an unattended agent)
            _demo("demo:u_safety", "scripts/demo/u_safety.py", ["tools/cosmos_safety", "tools/cosmos_setup", "tools/cosmos_proc",
                                                                "tools/cosmos_mcp_server", "tools/cosmos_opencode_push",
                                                                "scripts/demo/u_safety", "tools/cosmos.py"], python),
            _test("test_cosmos_safety", ["tools/cosmos_safety", "tools/cosmos_setup", "tools/cosmos_proc", "tools/cosmos_mcp_server",
                                         "tools/cosmos_opencode_push", "tools/cosmos.py"], python),
            # wave 2A (owner's quality bar: a test AND a demo on a real temporary project, per feature)
            _demo("demo:wave2a_decision_cards", "scripts/demo/wave2a_decision_cards.py", ["tools/cosmos_check_proposal", "tools/cosmos.py"], python),
            _demo("demo:wave2a_trust_readiness", "scripts/demo/wave2a_trust_readiness.py", ["tools/cosmos_trust_readiness", "tools/cosmos_stop_guard"], python),
            _demo("demo:wave2a_gate_override", "scripts/demo/wave2a_gate_override.py", ["tools/cosmos_gate", "tools/cosmos_gate_override", "tools/cosmos_override_gate",
                                                                            "tools/cosmos_stop_guard", "scripts/demo/wave2a_gate_override"], python),
            _demo("demo:wave2a_wrong_direction", "scripts/demo/wave2a_wrong_direction.py", ["tools/cosmos_wrong_direction", "tools/cosmos_bind", "tools/cosmos_gate"], python),
            _demo("demo:wave2a_self_repair", "scripts/demo/wave2a_self_repair.py", ["tools/cosmos_self_repair", "tools/cosmos_setup"], python),
            # wave 2A item 2: the trust-readiness checklist (an attack per item; it reports NOT READY honestly)
            _test("test_cosmos_trust_readiness", ["tools/cosmos_trust_readiness", "tools/cosmos_check_proposal", "tools/cosmos_gate",
                                                 "tools/cosmos_decision_guard", "tools/cosmos_override_gate", "tools/cosmos_stop_guard"], python),
            _test("test_cosmos_events", ["tools/cosmos_events", "tools/cosmos.py", "tools/cosmos_gate"], python),
            _test("test_cosmos_wake", ["tools/cosmos_wake", "tools/cosmos_watchdog", "tools/cosmos_scorecard", "tools/cosmos_setup", "runtime/tests/test_cosmos_wake"], python),
            # the docs agent's PRs (#375-#377): required when their module exists at the PR head; path-filtered
            _test("test_community_sync_workflow", [".github/workflows/community-sync.yml"], python),
            _test("test_cosmos_community_extractor", ["tools/cosmos_community_extractor.py", "tools/export_community_repo.py"], python),
            _test("test_tiers_doc", ["docs/TIERS.md", "docs/backlog.json"], python),
            _test("test_cosmos_learn", ["tools/cosmos_learn", "tools/cosmos_memory", "tools/cosmos_setup", "tools/cosmos_self_repair", "docs/TIERS.md"], python),
            # X-072 (F-010, X-041): the real Claude Code binary fires the real registered SessionEnd hook; the model endpoint is a
            # local stub, so this is deterministic (the model-backed form stays advisory as model:learn_session). Registered before
            # the PR that brings the demo: the live gate judges a PR with main's profile. Not applicable at a head without the script.
            _demo("demo:learn_session_stub", "scripts/demo/learn_session_stub.py",
                  ["tools/cosmos_learn", "tools/cosmos_setup", "tools/cosmos_self_repair", "scripts/demo/learn_session"], python),
            _test("test_cosmos_observe", ["tools/cosmos_observe", "tools/cosmos_learn"], python),
            _test("test_cosmos_memory_maintenance", ["tools/cosmos_memory", "tools/cosmos_learn"], python),
            _test("test_cosmos_speed_limits", ["tools/cosmos_speed", "tools/cosmos_bind", "tools/cosmos_retrieval/"], python),
            _demo("demo:o_observe_learn", "scripts/demo/o_observe_learn.py", ["tools/cosmos_observe", "tools/cosmos_learn",
                                                                             "scripts/demo/o_observe_learn"], python),
            _demo("demo:speed_limits", "scripts/demo/speed_limits.py", ["tools/cosmos_speed", "tools/cosmos_bind",
                                                                       "scripts/demo/speed_limits"], python),
            _test("test_cosmos_mcp_binding", ["tools/cosmos_bind", "tools/cosmos_mcp_server"], python),
            _test("test_context_binding", ["tools/cosmos_bind", "tools/reference_context_binder"], python),
            _test("test_cosmos_retrieval", ["tools/cosmos_retrieval/"], python),
            _test("test_cosmos_index_hot_journal", ["tools/cosmos_retrieval/", "tools/cosmos_bind"], python),
            _test("test_cosmos_watchdog", ["tools/cosmos_watchdog"], python),
            _test("test_cosmos_push", ["tools/cosmos_push", "tools/cosmos_opencode_push"], python),
            _test("test_cosmos_mcp_registration", ["tools/cosmos_setup", "tools/cosmos_mcp_registration"], python),
            _test("test_cosmos_zero_step", ["tools/cosmos_setup", "tools/cosmos_mcp_registration"], python),
            _test("test_cosmos_retrieval_cli_mcp", ["tools/cosmos_retrieval/"], python),
            _test("test_cosmos_retrieval_model_fetch", ["tools/cosmos_retrieval/"], python),
            {"name": "test:test_cosmos_no_raw_process_start", "class": "test", "always": True,
             "argv": [python, "-m", "unittest", "runtime.tests.test_cosmos_no_raw_process_start"]},
            {"name": "test:test_cosmos_popup_check", "class": "test", "always": True,
             "argv": [python, "-m", "unittest", "runtime.tests.test_cosmos_popup_check"]},
            # The popup check (owner directive): launches the watchdog, the gate service and a demo stand-in, and fails on
            # any new visible window they own. Windows-only; it reports "skipped" elsewhere.
            {"name": "popup-check (no window opens)", "class": "popup", "always": True, "timeout_s": 900,
             "argv": [python, "-m", "tools.cosmos_popup_check"]},
            # F-008 (owner directive 2026-10-12): the gate's own end-to-end demo, path-filtered to the gate's code and the
            # files its rules read. A change to the gate is proven by the gate, on the real repository's rules.
            # F-017: cosmos wait (2 s, timeout 2, pre-wait event inside --since)
            {"name": "demo:f17_enforce", "class": "demo", "timeout_s": demo_timeout,
             "when_changed": ["tools/cosmos_wake", "tools/cosmos_watchdog", "tools/cosmos_events", "scripts/demo/f17"],
             "argv": [python, "scripts/demo/f17_enforce.py"]},
            {"name": "demo:f17_wait", "class": "demo", "timeout_s": demo_timeout,
             "when_changed": ["tools/cosmos_events", "tools/cosmos.py", "scripts/demo/f17"],
             "argv": [python, "scripts/demo/f17_wait.py"]},
            {"name": "demo:g_gate_run", "class": "demo", "timeout_s": demo_timeout,
             "when_changed": ["tools/cosmos_gate", "scripts/demo/g_gate", "docs/backlog.json", "docs/handover.json",
                              "docs/enforcement.json"],
             "argv": [python, "scripts/demo/g_gate_run.py"]},
            {"name": "repo-write-guard", "class": "guard", "always": True, "argv": []},  # built in: see write_guard
        ],
        "advisory": [
            {"name": "model:m2_attach -WithClaude", "class": "model", "always": True, "on_demand": True,
             "timeout_s": demo_timeout,
             "argv": PS_FILE + ["scripts/demo/m2_attach.ps1", "-WithClaude"]},
            {"name": "model:m4_remember -WithClaude", "class": "model", "always": True, "on_demand": True,
             "timeout_s": demo_timeout,
             "argv": PS_FILE + ["scripts/demo/m4_remember.ps1", "-WithClaude"]},
            {"name": "model:m5z_autodetect (Claude and GLM)", "class": "model", "always": True, "on_demand": True,
             "timeout_s": demo_timeout, "argv": PS_FILE + ["scripts/demo/m5z_autodetect.ps1"]},
            {"name": "model:w_watchdog (Claude and GLM)", "class": "model", "always": True, "on_demand": True,
             "timeout_s": demo_timeout, "argv": PS_FILE + ["scripts/demo/w_watchdog.ps1"]},
        ],
        "holdout": {"cases_file": str(gate.gate_home() / "holdout" / "cases.json")},
        "real_projects": [{"name": "real-project: agent-web-graph (read-only)",
                           "path": str(Path.home() / "agent-web-graph"),
                           "task": "add a hover MCP tool", "expect": ["mem:d9b9407bd165ad56"]}],
        "budget_seconds": 5400,
    }


def _startup_dir() -> Optional[Path]:
    override = os.environ.get("COSMOS_GATE_STARTUP_DIR")  # for the sandbox test; gh keeps its login under APPDATA
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_file() -> Optional[Path]:
    folder = _startup_dir()
    return folder / STARTUP_NAME if folder else None


def _pid_path() -> Path:
    return gate.gate_home() / PID_FILE


def _alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    return subprocess.is_alive(pid)  # in-process Win32 (tools/cosmos_proc), no tasklist process


def running_pid() -> Optional[int]:
    path = _pid_path()
    if not path.is_file():
        return None
    try:
        pid = int(json.loads(path.read_text(encoding="utf-8"))["pid"])
    except (ValueError, KeyError, json.JSONDecodeError):
        return None
    return pid if _alive(pid) else None


def _serve_args(repo: str) -> list[str]:
    return ["-m", "tools.cosmos_gate", "serve", "--forge", "github", "--repo", repo, "--interval-seconds", "300"]


def _windowless_python(python: str) -> str:
    """pythonw.exe beside the interpreter: a process with no console, so it can never open a window."""
    from tools import cosmos_setup  # lazy: the setup module imports this one's neighbours
    return cosmos_setup.hook_python(python)


def _quote(part: str) -> str:
    return f'"{part}"' if (" " in part or "\t" in part) else part


def _vbs(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def launcher_text(pythonw: str, args: list[str], cwd: str) -> str:
    """The logon entry: a VBScript that starts the service hidden. wscript and pythonw have no console, so it opens
    no window at logon (the earlier .cmd with `start /min` opened one)."""
    command_line = " ".join(_quote(part) for part in [pythonw] + args)
    return ("' Cosmos merge gate (installed by cosmos setup). Starts at logon with no window.\r\n"
            'Set shell = CreateObject("WScript.Shell")\r\n'
            f"shell.CurrentDirectory = {_vbs(cwd)}\r\n"
            f"shell.Run {_vbs(command_line)}, 0, False\r\n")


# X-136: a freshly started service must not read as expired. `claim_pid` publishes phase="starting" with a 300 s
# deadline, so `heartbeat()` reports expired=False until that deadline passes (+120 s grace); a service that never
# reaches `start_round` inside that window is genuinely hung and may be restarted. Without a deadline here,
# `heartbeat()` treats deadline=None as expired and self-repair would restart a service that had only just started.
STARTING_DEADLINE_S = 300.0


def claim_pid() -> None:
    """Called by `serve` when it starts, so the pid file names the process that is actually running. It also publishes
    the round-start heartbeat (X-120): the heartbeat advances only on real progress, never from a timer. The
    "starting" heartbeat carries a 300 s deadline (X-136) so a freshly started service is never read as expired."""
    path = _pid_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": os.getpid(), "repo": REPO,
                                "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}), encoding="utf-8")
    write_heartbeat(phase="starting", pr=[], started=_stamp(time.time()), deadline=time.time() + STARTING_DEADLINE_S)


def _write_profile() -> Path:
    """The profile the service runs, written from strict_profile(). It is rewritten whenever the code's profile differs:
    the gate then approves the new hash itself when it is not weaker than the last approved one, and refuses it (for the
    owner's terminal) when it is."""
    path = gate.gate_home() / "profile.json"
    wanted = json.dumps(strict_profile(), indent=1)
    if not path.is_file() or path.read_text(encoding="utf-8") != wanted:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(wanted, encoding="utf-8")
    return path


def ensure_running(python: str = sys.executable, repo: str = REPO, serve_args: Optional[list[str]] = None,
                   code_root: Optional[Path] = None) -> dict[str, Any]:
    """Start the gate service if it is not running. Never starts a second one. It runs from the runtime copy of origin's
    main (X-008), never from a checkout, unless the caller names a folder (the popup check's test)."""
    existing = running_pid()
    if existing:
        return {"state": "running", "pid": existing}
    _write_profile()
    if code_root is None:
        from tools import cosmos_gate_runtime as runtime
        code_root = runtime.ensure_runtime(runtime.source_for_repo(repo), allow_offline=True)
    args = serve_args if serve_args is not None else _serve_args(repo)
    log = gate.gate_home() / "serve.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as handle:
        # pythonw: no console; tools/cosmos_proc also forces CREATE_NO_WINDOW on every launch
        proc = subprocess.Popen([_windowless_python(python)] + args, cwd=str(code_root), stdin=subprocess.DEVNULL,
                                stdout=handle, stderr=handle, close_fds=True)
    return {"state": "started", "pid": proc.pid}


def stop_running() -> dict[str, Any]:
    pid = running_pid()
    if not pid:
        _pid_path().unlink(missing_ok=True)
        return {"state": "not running"}
    if os.name == "nt":
        subprocess.kill_tree(pid)  # in-process Win32 (tools/cosmos_proc), no taskkill process
    else:
        os.kill(pid, 15)
    _pid_path().unlink(missing_ok=True)
    return {"state": "stopped", "pid": pid}


def install(python: str = sys.executable, repo: str = REPO, *, remove: bool = False, start: bool = True,
            serve_args: Optional[list[str]] = None, code_root: Optional[Path] = None) -> dict[str, Any]:
    """Install (or remove) the logon entry and start (or stop) the service. Returns a report for the setup output.
    ``serve_args`` and ``start=False`` exist for the popup check, which runs the installed launcher itself."""
    target = _startup_file()
    if target is None:
        return {"status": "unsupported", "detail": "no APPDATA folder: start `cosmos gate serve` by hand"}
    legacy = target.with_name(LEGACY_STARTUP_NAME)
    if remove:
        target.unlink(missing_ok=True)
        legacy.unlink(missing_ok=True)
        stopped = stop_running()
        return {"status": "removed", "path": str(target), "service": stopped["state"]}
    _write_profile()  # the profile is the code's: it follows an install, not only a first start
    if code_root is None:  # X-008: the logon entry runs the runtime copy of origin's main, so cosmos setup clones it here
        from tools import cosmos_gate_runtime as runtime
        code_root = runtime.ensure_runtime(runtime.source_for_repo(repo))
    args = serve_args if serve_args is not None else _serve_args(repo)
    data = launcher_text(_windowless_python(python), args, str(code_root)).encode("utf-8")
    previous = target.read_bytes() if target.is_file() else None
    if previous != data:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    removed_legacy = legacy.is_file()
    legacy.unlink(missing_ok=True)
    started = ensure_running(python, repo, serve_args, code_root) if start else {"state": "not started", "pid": None}
    return {"status": "written" if previous != data else "unchanged", "path": str(target),
            "legacy_removed": removed_legacy, "service": started["state"], "pid": started["pid"]}


def status() -> dict[str, Any]:
    """What `cosmos status` shows: installed?, running?, the last serve round, and the repo it watches."""
    target = _startup_file()
    installed = bool(target and target.is_file())
    pid = running_pid()
    report: dict[str, Any] = {"installed": installed, "running": pid is not None, "pid": pid, "repo": REPO,
                              "heartbeat": heartbeat()}  # X-120: liveness evidence, not just a pid
    status_path = gate.gate_home() / STATUS_FILE
    if status_path.is_file():
        try:
            report["last_round"] = json.loads(status_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            report["last_round"] = {"error": "unreadable"}
    report["summary"] = (
        f"gate service: {'running' if pid else 'NOT running'}, "
        f"{'installed at logon' if installed else 'NOT installed (cosmos setup installs it)'}; watches {REPO}"
    )
    return report


def record_round(results: list[dict[str, Any]]) -> None:
    """Called by `serve` after each round, so `cosmos status` can show what the last round did and so the heartbeat
    advances with the PR(s) that round judged (X-120)."""
    path = gate.gate_home() / STATUS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = [{k: r.get(k) for k in ("pr", "verdict", "merged", "skipped", "error")} for r in results]
    path.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "results": summary},
                               indent=1), encoding="utf-8")
    judged = sorted({int(r["pr"]) for r in results if str(r.get("pr", "")).isdigit() and int(r["pr"]) > 0})
    previous = heartbeat()
    started = previous.get("started") or previous.get("at_iso") or _stamp(time.time())
    # X-120: the round has ended — always idle. Serve interval is 300 s; the idle heartbeat expires after
    # 2 intervals plus the 120 s grace (720 s), so a service that stops between rounds is restarted.
    write_heartbeat(phase="idle", pr=judged, started=started, deadline=time.time() + 2 * 300 + 120)
