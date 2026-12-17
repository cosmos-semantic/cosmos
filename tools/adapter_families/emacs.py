"""LC1.28 — Emacs adapter family activation.

Family: ``emacs`` (6 members): gptel, aidermacs, copilot-el, chatgpt-shell,
ellama, org-ai.

Contract (Launch-Convergence Master Plan R4, LC1.28, same per-member contract
as LC1.25): **DETECT → INSTALL/REPAIR → LIVE PROBE → CONTINUOUS RECHECK**.
Only detected environments activate; unknown is never supported; all six
members remain supported/testable targets (fixture-testable when absent).

Seam exposed to the coordinator (never edited here — the central adapter file
``tools/cosmos_project_adapters.py`` and ``catalogs/adapters.json`` are
read-only for this module)::

    FAMILY = "emacs"
    ADAPTERS = [...6 ids...]
    detect(adapter_id, root)    -> {"status": "installed|absent|unknown",
                                    "method": str, "evidence": dict}
    activate(adapter_id, root)  -> {"action": "installed|repaired|noop",
                                    "native_paths": [...], "safe": bool}
    bind(adapter_id, root)      -> {"bound": bool, "binding": {...}}
    probe(adapter_id, root)     -> {"consumed": bool|None, "surface": str,
                                    "evidence": dict}
    lifecycle(adapter_id, root, event) -> dict
        # event in restart|upgrade|rebind|host_installed|host_removed
    health(adapter_id, root)    -> {"regression": bool, "detail": str}

Detection surfaces (deterministic, read-only — never writes, never self-
certifies):

1. ``<emacs-dir>/elpa/<pkg>-<version>/``  — package.el / ``package-vc``
   install directories (ELPA/MELPA/NonGNUELPA).
2. ``<emacs-dir>/straight/repos/<pkg>[.el]`` — straight.el checkouts.
3. Elisp declarations in the user init files (``<emacs-dir>/init.el``,
   ``~/.emacs``): ``use-package`` / ``use-package!`` / ``require`` /
   ``straight/use-package`` / ``package!`` (Doom) / ``package-install`` /
   ``package-vc-install``.  Comment-only lines are ignored.
4. Corroborating ``emacs --batch -Q`` feature probe (``package-initialize``
   + ``locate-library``) — consulted only when the supported filesystem
   surfaces are negative; a *positive* batch result upgrades ``absent`` to
   ``installed``; a failed batch probe is recorded in evidence but never
   changes the deterministic filesystem verdict.

Status rules (deterministic):

* any positive surface          -> ``installed`` (method names the surface)
* no positive, a surface is unreadable / has an unexpected shape -> ``unknown``
* no positive, all surfaces readable -> ``absent``

``unknown`` never activates, never probes as consumed, and never uninstalls.

Activation (idempotent, non-destructive): appends a marker-delimited managed
block to the user's init file and (re)generates
``<emacs-dir>/cosmos/<adapter>.el`` carrying the Cosmos World/repo/HEAD/plan/
wave/work-unit binding snapshot.  Nothing outside the markers is ever
modified or deleted; marker corruption refuses to act (``safe: false``) and
is surfaced by ``health``.  The project-native memory file (``.gptel.md`` …)
is delegated to the central adapter renderer via ``attach_adapter`` — its
failure is reported in ``detail``, never hidden.

Live probe (``probe``): the real host-consumption surface is
``emacs --batch -Q --load <cosmos elisp> --eval "(cosmos-emacs-probe)"``
echoing ``COSMOS-EMACS-BINDING|adapter=…|…|work-unit=LC1.28``.  A host that
cannot be probed honestly reports ``consumed: None`` (undetected member, or
no ``emacs`` executable on PATH); "implemented" is never presented as
"live".

Continuous recheck (``health``): permanent per-member regression probe —
seam/catalog/central-registry drift, plan declaration, marker corruption,
dangling or duplicated activation, activation for an undetected member,
detected-but-dormant members, and stale World/HEAD binding snapshots.
``lifecycle(..., "rebind"|"restart"|"upgrade"|"host_installed"|"host_removed")``
is the repair path it points at.

Ownership rules honoured by this module: no ``certify()``/``auto_certify()``,
no writes to ``governance/obligations/ledger.jsonl`` (obligation state is
read through ``tools.cosmos_obligations.status``/``derive_waves``, which are
pure readers), no edits to central/catalog/docs/governance files.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "FAMILY",
    "ADAPTERS",
    "WORK_UNIT",
    "detect",
    "activate",
    "bind",
    "probe",
    "lifecycle",
    "health",
]

FAMILY = "emacs"
ADAPTERS = ["gptel", "aidermacs", "copilot-el", "chatgpt-shell", "ellama", "org-ai"]
WORK_UNIT = "LC1.28"
PLAN_REL = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
PLAN_WORK_UNIT_BULLET = f"- **{WORK_UNIT} —"
ACTIVE_DIRECTIVE = "DEC-2026-0927-01"
OBLIGATION_ID = f"OBL-LAUNCH-{WORK_UNIT}"

# Directory owning the checkout that ships this module
# (<repo>/tools/adapter_families/emacs.py -> <repo>).
MODULE_ROOT = Path(__file__).resolve().parents[2]

LIFECYCLE_EVENTS = ("restart", "upgrade", "rebind", "host_installed", "host_removed")

_BATCH_TIMEOUT_SECONDS = 30
_GIT_TIMEOUT_SECONDS = 15

# catalog id -> package.el / straight package name + elisp feature symbol.
# copilot-el is packaged as `copilot` upstream (feature `copilot`).
_PACKAGES: dict[str, dict[str, str]] = {
    "gptel": {"package": "gptel", "feature": "gptel"},
    "aidermacs": {"package": "aidermacs", "feature": "aidermacs"},
    "copilot-el": {"package": "copilot", "feature": "copilot"},
    "chatgpt-shell": {"package": "chatgpt-shell", "feature": "chatgpt-shell"},
    "ellama": {"package": "ellama", "feature": "ellama"},
    "org-ai": {"package": "org-ai", "feature": "org-ai"},
}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _check(adapter_id: str) -> dict[str, str]:
    if adapter_id not in ADAPTERS:
        raise KeyError(f"unknown {FAMILY} family adapter: {adapter_id!r}")
    return _PACKAGES[adapter_id]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _home() -> Path | None:
    """User home for Emacs surface enumeration.

    ``COSMOS_EMACS_HOME`` lets operators/tests point at an alternate home;
    otherwise the platform home (``HOME``, then ``USERPROFILE``) is used.
    Returns ``None`` when nothing resolves — detection then reports
    ``unknown`` rather than guessing.
    """
    for var in ("COSMOS_EMACS_HOME", "HOME", "USERPROFILE"):
        value = os.environ.get(var)
        if value:
            return Path(value)
    return None


def _emacs_dirs(home: Path) -> list[Path]:
    """Candidate user-emacs-directories, scanned in deterministic order."""
    return [home / ".config" / "emacs", home / ".emacs.d"]


def _init_candidates(home: Path) -> list[Path]:
    """All user init files we support, in deterministic scan order."""
    return [home / ".config" / "emacs" / "init.el",
            home / ".emacs.d" / "init.el",
            home / ".emacs"]


def _elisp_str(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _run(cmd: list[str], timeout: int) -> dict[str, Any]:
    """Run a child process with UTF-8 pinned stdio (LC1.9 lesson); never raises."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "cmd": cmd[:4] + (["…"] if len(cmd) > 4 else []),
            "returncode": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "timeout": False,
        }
    except FileNotFoundError:
        return {"cmd": cmd[:4], "returncode": None, "stdout": "", "stderr": "executable not found", "timeout": False}
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        return {"cmd": cmd[:4], "returncode": None, "stdout": out, "stderr": err, "timeout": True}
    except OSError as exc:  # pragma: no cover - exotic host failures
        return {"cmd": cmd[:4], "returncode": None, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}", "timeout": False}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except Exception:  # noqa: BLE001 - a missing/broken git degrades the binding, never raises
        return None


def _tail(text: str, limit: int = 400) -> str:
    return text[-limit:]


def _write_if_changed(path: Path, content: str) -> bool:
    """Idempotent writer: returns True only when the file actually changed."""
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == content:
                return False
        except (OSError, UnicodeDecodeError):
            pass  # unreadable -> rewrite it
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def _catalog() -> dict[str, Any] | None:
    """Read-only load of catalogs/adapters.json (coordinator-owned)."""
    for candidate in (MODULE_ROOT / "catalogs" / "adapters.json",):
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def _target_of(adapter_id: str) -> str:
    catalog = _catalog()
    if catalog:
        entry = (catalog.get("adapters") or {}).get(adapter_id)
        if isinstance(entry, dict) and entry.get("target"):
            return str(entry["target"])
    return f".{adapter_id}.md"


# ---------------------------------------------------------------------------
# DETECT — package-manager surfaces (read-only, deterministic)
# ---------------------------------------------------------------------------

def _read_text_surface(path: Path) -> tuple[str | None, str | None]:
    """(text, problem) for a file-shaped surface.

    ``problem`` is None when the surface does not exist or read cleanly.
    An existing-but-not-file path (e.g. a directory named ``.emacs``) is an
    *unexpected shape* -> undeterminable -> ``unknown``.
    """
    try:
        if not path.exists():
            return None, None
        if not path.is_file():
            return None, "unexpected-shape"
        return path.read_text(encoding="utf-8"), None
    except OSError as exc:
        return None, f"unreadable:{type(exc).__name__}"
    except UnicodeDecodeError:
        return None, "unreadable:UnicodeDecodeError"


def _list_dir(path: Path) -> tuple[list[Path] | None, str | None]:
    """(entries, problem) for a directory-shaped surface."""
    try:
        if not path.exists():
            return None, None
        if not path.is_dir():
            return None, "unexpected-shape"
        return sorted(path.iterdir()), None
    except OSError as exc:
        return None, f"unreadable:{type(exc).__name__}"


def _declaration_patterns(package: str, feature: str) -> list[tuple[str, str]]:
    names = sorted({package, feature})
    patterns: list[tuple[str, str]] = []
    for name in names:
        esc = re.escape(name)
        patterns += [
            ("use-package", rf"\(\s*use-package!?[\s]+{esc}\b"),
            ("require", rf"\(\s*require[\s]+'{esc}\b"),
            ("straight/use-package", rf"\(\s*straight/use-package[\s]+{esc}\b"),
            ("package!", rf"\(\s*package![\s]+{esc}\b"),
            ("package-install", rf"\(\s*package-install[\s]+'{esc}\b"),
        ]
        patterns.append(("package-vc-install", rf"\(\s*package-vc-install\b[^\n]*[\"']{esc}[\"']"))
    return patterns


def _declarations_in(text: str, package: str, feature: str) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith(";"):
            continue  # commented-out declarations are not installed packages
        for kind, pattern in _declaration_patterns(package, feature):
            if re.search(pattern, line):
                hits.append({"line": lineno, "kind": kind, "declaration": line.strip()[:200]})
                break
    return hits


def _batch_feature_probe(home: Path, package: str, feature: str) -> dict[str, Any]:
    """Corroborating ``emacs --batch -Q`` feature check (read-only).

    Never decides ``unknown``: a failed corroboration only lands in evidence.
    """
    emacs = shutil.which("emacs")
    if not emacs:
        return {"available": False, "reason": "emacs executable not found on PATH"}
    elpa = (home / ".emacs.d" / "elpa").as_posix()
    expr = (
        "(progn (require 'package) "
        f"(setq package-user-dir \"{_elisp_str(elpa)}\") "
        "(when (file-directory-p package-user-dir) (package-initialize)) "
        f"(princ (concat \"COSMOS-EMACS-FEATURE:\" "
        f"(if (or (locate-library \"{_elisp_str(feature)}\") "
        f"(package-installed-p '{feature})) \"YES\" \"NO\"))))"
    )
    result = _run([emacs, "-Q", "--batch", "--eval", expr], _BATCH_TIMEOUT_SECONDS)
    token = "COSMOS-EMACS-FEATURE:"
    stdout = result["stdout"]
    verdict: bool | None = None
    for line in stdout.splitlines():
        if line.startswith(token) or token in line:
            verdict = line.split(token, 1)[1].strip().startswith("YES")
            break
    return {
        "available": True,
        "emacs": emacs,
        "returncode": result["returncode"],
        "timeout": result["timeout"],
        "verdict": verdict,
        "stdout_tail": _tail(stdout, 200),
        "stderr_tail": _tail(result["stderr"], 200),
    }


def _prepare(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Internal: one read-only pass over every supported Emacs surface.

    Returns ``{"status", "method", "evidence", "home", "init_texts",
    "positive_kinds"}`` where ``init_texts`` is the readable init-file map
    reused by activation/probe/lifecycle/health resolution.
    """
    package = _check(adapter_id)
    root = Path(root)
    evidence: dict[str, Any] = {
        "family": FAMILY,
        "adapter_id": adapter_id,
        "project_root": str(root),
        "package": package["package"],
        "feature": package["feature"],
        "native_memory_target": _target_of(adapter_id),
        "native_memory_present": (root / _target_of(adapter_id)).is_file(),
        "surfaces": [],
        "declarations": [],
        "package_dirs": [],
        "emacs": shutil.which("emacs"),
    }
    home = _home()
    if home is None:
        evidence["reason"] = "HOME/USERPROFILE/COSMOS_EMACS_HOME unresolved"
        return {"status": "unknown", "method": "no-resolvable-home",
                "evidence": evidence, "home": None, "init_texts": {}, "positive_kinds": []}

    positives: list[dict[str, Any]] = []
    unreadable: list[dict[str, Any]] = []
    init_texts: dict[Path, str | None] = {}
    surfaces = evidence["surfaces"]

    # --- init files (declarations) -------------------------------------
    for init_path in _init_candidates(home):
        text, problem = _read_text_surface(init_path)
        init_texts[init_path] = text
        record = {"kind": "init-file", "path": str(init_path), "problem": problem,
                  "readable": problem is None and text is not None,
                  "exists": init_path.exists()}
        if problem:
            unreadable.append(record)
        elif text:
            hits = _declarations_in(text, package["package"], package["feature"])
            if hits:
                record["declarations"] = hits
                positives.append({"kind": "init-declaration", "path": str(init_path), "declarations": hits})
                evidence["declarations"].extend([{"file": str(init_path), **h} for h in hits])
        surfaces.append(record)

    # --- package.el / package-vc install dirs --------------------------
    for emacs_dir in _emacs_dirs(home):
        elpa = emacs_dir / "elpa"
        entries, problem = _list_dir(elpa)
        record = {"kind": "elpa-dir", "path": str(elpa), "problem": problem,
                  "exists": elpa.exists()}
        if problem:
            unreadable.append(record)
        elif entries is not None:
            versioned = re.compile(rf"^{re.escape(package['package'])}(-\d.*)?$")
            hits = [e.name for e in entries if e.is_dir() and versioned.match(e.name)]
            record["matches"] = hits
            if hits:
                positives.append({"kind": "elpa-package-dir", "path": str(elpa), "matches": hits})
                evidence["package_dirs"].extend(str(e) for e in entries if e.name in hits)
        surfaces.append(record)

    # --- straight.el checkouts ----------------------------------------
    for emacs_dir in _emacs_dirs(home):
        repos = emacs_dir / "straight" / "repos"
        entries, problem = _list_dir(repos)
        record = {"kind": "straight-repos", "path": str(repos), "problem": problem,
                  "exists": repos.exists()}
        if problem:
            unreadable.append(record)
        elif entries is not None:
            wanted = {package["package"], package["package"] + ".el"}
            hits = [e.name for e in entries if e.name in wanted]
            record["matches"] = hits
            if hits:
                positives.append({"kind": "straight-repo", "path": str(repos), "matches": hits})
                evidence["package_dirs"].extend(str(e) for e in entries if e.name in hits)
        surfaces.append(record)

    evidence["home"] = str(home)
    evidence["positive"] = positives
    positive_kinds = [p["kind"] for p in positives]

    # --- verdict -------------------------------------------------------
    batch: dict[str, Any] | None = None
    if positives:
        status, method = "installed", positives[0]["kind"]
    elif unreadable:
        status, method = "unknown", "incomplete-surface-scan"
        evidence["unreadable"] = unreadable
    else:
        # Supported surfaces are fully readable and negative.  Corroborate
        # with a live emacs feature probe when the host exists; only a
        # positive result can upgrade the verdict.
        batch = _batch_feature_probe(home, package["package"], package["feature"])
        evidence["batch_feature_probe"] = batch
        if batch.get("verdict") is True:
            status, method = "installed", "batch-feature-probe"
        else:
            status, method = "absent", (
                "surfaces-scanned+batch-confirmed" if batch.get("verdict") is False
                else "surfaces-scanned"
            )
    evidence["surfaces_scanned"] = len(surfaces)
    return {"status": status, "method": method, "evidence": evidence,
            "home": home, "init_texts": init_texts, "positive_kinds": positive_kinds}


def detect(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Authoritative, deterministic detection for one Emacs family member.

    Read-only: never writes, never installs, never launches anything except
    a ``-Q`` (no user config) corroboration batch check when supported
    surfaces are negative and an ``emacs`` executable exists.
    """
    prep = _prepare(adapter_id, root)
    return {"status": prep["status"], "method": prep["method"], "evidence": prep["evidence"]}


# ---------------------------------------------------------------------------
# activation target resolution + marker machinery
# ---------------------------------------------------------------------------

def _block(adapter_id: str, elisp_path: Path) -> str:
    return (
        f";;; COSMOS-EMACS-START {adapter_id} ({WORK_UNIT})\n"
        ";;; Managed by Cosmos tools/adapter_families/emacs.py - "
        "edits inside this block are overwritten.\n"
        f"(load \"{_elisp_str(elisp_path.as_posix())}\" nil t)\n"
        f";;; COSMOS-EMACS-END {adapter_id}\n"
    )


def _marker_state(text: str, adapter_id: str) -> dict[str, Any]:
    start_re = re.compile(rf"^;;; COSMOS-EMACS-START {re.escape(adapter_id)}\b.*$", re.M)
    end_re = re.compile(rf"^;;; COSMOS-EMACS-END {re.escape(adapter_id)}\s*$", re.M)
    starts = list(start_re.finditer(text))
    ends = list(end_re.finditer(text))
    if not starts and not ends:
        return {"present": False, "corrupt": False, "duplicates": 0}
    if len(starts) != 1 or len(ends) != 1 or starts[0].start() > ends[0].start():
        return {"present": True, "corrupt": True, "duplicates": max(len(starts), len(ends))}
    start = starts[0]
    end = ends[0]
    end_pos = end.end()
    if text[end_pos:end_pos + 1] == "\n":
        end_pos += 1
    return {"present": True, "corrupt": False, "duplicates": 0,
            "start": start.start(), "end": end_pos, "inner": text[start.start():end_pos]}


def _resolve_target(adapter_id: str, prep: dict[str, Any], home: Path) -> tuple[Path, Path]:
    """(init file, emacs dir) activation must merge into.

    Priority: a file that already carries our managed marker (keeps
    activation stable across detection shifts) > a file with the user's
    package declaration > the first existing init file > a default
    ``<emacs-dir>/init.el`` (emacs dir: evidence dir > existing > ~/.emacs.d).
    """
    init_texts: dict[Path, str | None] = prep.get("init_texts") or {}
    # 1) our own marker wins
    for path, text in init_texts.items():
        if text and _marker_state(text, adapter_id)["present"]:
            emacs_dir = _emacs_dir_for_init(path, home)
            return path, emacs_dir
    # 2) user declaration file
    for decl in prep["evidence"].get("declarations", []):
        path = Path(decl["file"])
        emacs_dir = _emacs_dir_for_init(path, home)
        return path, emacs_dir
    # 3) first existing init file
    for path, text in init_texts.items():
        if text:
            return path, _emacs_dir_for_init(path, home)
    # 4) default: an emacs dir that holds package evidence, else first
    #    existing emacs dir, else ~/.emacs.d (created on activation).
    emacs_dirs = _emacs_dirs(home)
    chosen = None
    for emacs_dir in emacs_dirs:
        for record in prep["evidence"].get("surfaces", []):
            if record.get("path", "").startswith(str(emacs_dir)) and record.get("exists"):
                chosen = emacs_dir
                break
        if chosen:
            break
    if chosen is None:
        chosen = next((d for d in emacs_dirs if d.exists()), emacs_dirs[-1])
    return chosen / "init.el", chosen


def _emacs_dir_for_init(init_path: Path, home: Path) -> Path:
    if init_path.name == "init.el":
        return init_path.parent
    return home / ".emacs.d"  # classic ~/.emacs


def _render_elisp(adapter_id: str, snap: dict[str, Any]) -> str:
    feature = f"cosmos-emacs-{adapter_id}"
    lines = [
        f";;; {feature}.el --- Cosmos binding for {adapter_id} ({WORK_UNIT})  -*- lexical-binding: t -*-",
        ";; Managed by Cosmos (tools/adapter_families/emacs.py).",
        ";; Regenerated by activate/lifecycle rebind - edits here are overwritten.",
        f"(defconst cosmos-emacs-adapter \"{_elisp_str(adapter_id)}\")",
        f"(defconst cosmos-emacs-family \"{FAMILY}\")",
        f"(defconst cosmos-emacs-world \"{_elisp_str(str(snap.get('world') or 'none'))}\")",
        f"(defconst cosmos-emacs-repo \"{_elisp_str(str(snap.get('repo') or 'none'))}\")",
        f"(defconst cosmos-emacs-head \"{_elisp_str(str(snap.get('head') or 'none'))}\")",
        f"(defconst cosmos-emacs-plan \"{_elisp_str(str(snap.get('plan') or 'none'))}\")",
        f"(defconst cosmos-emacs-wave \"{_elisp_str(str(snap.get('wave') or 'none'))}\")",
        f"(defconst cosmos-emacs-work-unit \"{WORK_UNIT}\")",
        f"(defconst cosmos-emacs-memory-file \"{_elisp_str(str(snap.get('memory_file') or 'none'))}\")",
        "",
        "(defun cosmos-emacs-probe ()",
        "  \"Echo the Cosmos binding marker consumed by the LC1.28 live probe.\"" ,
        "  (princ (format \"COSMOS-EMACS-BINDING|adapter=%s|world=%s|repo=%s|head=%s|wave=%s|work-unit=%s\\n\"",
        "                 cosmos-emacs-adapter cosmos-emacs-world cosmos-emacs-repo",
        "                 cosmos-emacs-head cosmos-emacs-wave cosmos-emacs-work-unit)))",
        "",
        f"(provide '{feature})",
        f";;; {feature}.el ends here",
        "",
    ]
    return "\n".join(lines)


def _snapshot(adapter_id: str, root: Path) -> dict[str, Any]:
    """Fresh World/repo/HEAD/plan/wave/work-unit facts for the host config."""
    head = None
    proc = _git(root, "rev-parse", "HEAD")
    if proc is not None and proc.returncode == 0:
        head = proc.stdout.strip() or None
    world = None
    manifest = root / "cosmos.environment.json"
    if manifest.is_file():
        try:
            world = json.loads(manifest.read_text(encoding="utf-8")).get("environment_id")
        except (OSError, ValueError):
            world = None
    wave = None
    try:
        from tools.cosmos_obligations import active_wave
        wave = active_wave(root)
    except Exception:  # noqa: BLE001 - no governance here (e.g. fixture) is not an error
        wave = None
    return {
        "world": world,
        "repo": root.resolve().as_posix(),
        "head": head,
        "plan": PLAN_REL,
        "wave": wave,
        "work_unit": WORK_UNIT,
        "memory_file": (root / _target_of(adapter_id)).as_posix(),
    }


def _elisp_head(elisp_path: Path) -> str | None:
    try:
        text = elisp_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    match = re.search(r"\(defconst cosmos-emacs-head \"([^\"]*)\"\)", text)
    if not match:
        return None
    return match.group(1)


def _current_head(root: Path) -> str | None:
    proc = _git(root, "rev-parse", "HEAD")
    if proc is not None and proc.returncode == 0:
        return proc.stdout.strip() or None
    return None


def _attach_native_memory(adapter_id: str, root: Path) -> tuple[bool, str | None, str | None]:
    """Delegate the project-native memory file to the central adapter.

    Read with respect to ownership: the central renderer is *called*, never
    edited.  Any failure is returned honestly (fixtures without a Cosmos
    environment pack legitimately fail here).
    """
    try:
        from tools.cosmos_project_adapters import attach_adapter
        result = attach_adapter(adapter_id, root)
        return True, str(result.get("target_file")), None
    except Exception as exc:  # noqa: BLE001 - a missing world must not hide host activation
        return False, None, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# INSTALL / REPAIR
# ---------------------------------------------------------------------------

def activate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Idempotently merge the Cosmos binding into the user's Emacs config.

    Only runs when ``detect`` reports ``installed``; ``absent``/``unknown``
    return a ``noop`` with nothing written (unknown is never supported).
    """
    _check(adapter_id)
    root = Path(root)
    prep = _prepare(adapter_id, root)

    if prep["status"] != "installed":
        return {
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "detail": {
                "detected": False,
                "status": prep["status"],
                "method": prep["method"],
                "reason": "activation only runs for detected (installed) environments",
            },
        }

    home = prep["home"]
    assert home is not None  # installed implies a resolvable home
    init_path, emacs_dir = _resolve_target(adapter_id, prep, home)
    elisp_path = emacs_dir / "cosmos" / f"{adapter_id}.el"

    # Unreadable init file -> refuse, never guess-write.
    init_texts = prep.get("init_texts") or {}
    init_text = init_texts.get(init_path)
    if init_path.exists() and init_text is None:
        return {"action": "noop", "native_paths": [], "safe": False,
                "detail": {"reason": "init file unreadable; refusing to merge", "init_file": str(init_path)}}

    init_text = init_text or ""
    state = _marker_state(init_text, adapter_id)
    if state.get("corrupt"):
        return {"action": "noop", "native_paths": [], "safe": False,
                "detail": {"reason": "managed markers corrupt; refusing destructive repair",
                           "init_file": str(init_path), "marker_state": {k: state[k] for k in ("present", "corrupt", "duplicates")}}}

    desired_block = _block(adapter_id, elisp_path)
    changed_paths: list[str] = []
    block_action: str | None = None

    if not state["present"]:
        new_init = init_text
        if new_init and not new_init.endswith("\n"):
            new_init += "\n"
        new_init += desired_block
        if _write_if_changed(init_path, new_init):
            changed_paths.append(str(init_path))
        block_action = "installed"
    else:
        if state["inner"] != desired_block:
            new_init = init_text[:state["start"]] + desired_block + init_text[state["end"]:]
            if _write_if_changed(init_path, new_init):
                changed_paths.append(str(init_path))
            block_action = "repaired"
        else:
            block_action = "noop"

    elisp_existed = elisp_path.is_file()
    elisp_content = _render_elisp(adapter_id, _snapshot(adapter_id, root))
    if _write_if_changed(elisp_path, elisp_content):
        changed_paths.append(str(elisp_path))
        elisp_action = "repaired" if elisp_existed else "installed"
    else:
        elisp_action = "noop"

    # Both host surfaces are now known -> the member-level action:
    #   installed : first merge (the managed block did not exist before)
    #   repaired  : drift fixed (block payload, elisp snapshot, or a missing
    #               elisp file regenerated)
    #   noop      : already correct and unchanged
    if block_action == "installed":
        action = "installed"
    elif block_action == "repaired" or elisp_action in ("repaired", "installed"):
        action = "repaired"
    else:
        action = "noop"

    attached, memory_path, memory_error = _attach_native_memory(adapter_id, root)
    if attached and memory_path:
        changed_paths.append(memory_path)

    return {
        "action": action,
        "native_paths": changed_paths,
        "safe": True,
        "detail": {
            "detected": True,
            "status": prep["status"],
            "method": prep["method"],
            "init_file": str(init_path),
            "elisp_file": str(elisp_path),
            "block": block_action,
            "elisp": elisp_action,
            "native_memory": {"attached": attached, "path": memory_path, "error": memory_error},
        },
    }


def _uninstall(adapter_id: str, root: Path) -> dict[str, Any]:
    """Remove exactly our managed artifacts (never user content)."""
    home = _home()
    removed: list[str] = []
    if home is not None:
        for init_path in _init_candidates(home):
            text, problem = _read_text_surface(init_path)
            if problem or not text:
                continue
            state = _marker_state(text, adapter_id)
            if not state["present"]:
                continue
            if state.get("corrupt"):
                return {"action": "noop", "safe": False, "removed": removed,
                        "detail": {"reason": "markers corrupt; refusing to edit", "init_file": str(init_path)}}
            new_text = text[:state["start"]] + text[state["end"]:]
            _write_if_changed(init_path, new_text)
            removed.append(str(init_path))
        for emacs_dir in _emacs_dirs(home):
            elisp_path = emacs_dir / "cosmos" / f"{adapter_id}.el"
            try:
                if elisp_path.is_file() and "Managed by Cosmos" in elisp_path.read_text(encoding="utf-8")[:600]:
                    elisp_path.unlink()
                    removed.append(str(elisp_path))
            except (OSError, UnicodeDecodeError):
                continue
    return {"action": "uninstalled" if removed else "noop", "safe": True, "removed": removed}


# ---------------------------------------------------------------------------
# BIND — World/repo/HEAD/plan/wave/work-unit/obligations/decisions/health/freshness
# ---------------------------------------------------------------------------

def _obligation_state(root: Path) -> dict[str, Any]:
    """Read-only obligation summary (pure readers; never writes the ledger)."""
    ledger = root / "governance" / "obligations" / "ledger.jsonl"
    info: dict[str, Any] = {"id": OBLIGATION_ID, "ledger_present": ledger.is_file()}
    if ledger.is_file():
        events = 0
        last: dict[str, Any] | None = None
        try:
            with ledger.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    events += 1
                    if event.get("obligation_id") == OBLIGATION_ID:
                        last = {"event": event.get("event"), "ts": event.get("ts")}
            info["ledger_events"] = events
            info["work_unit_events"] = last
        except OSError as exc:
            info["error"] = f"{type(exc).__name__}: {exc}"
    try:
        from tools.cosmos_obligations import status as obligation_status
        summary = obligation_status(root)
        info["available"] = True
        info["total"] = summary.get("total")
        info["unresolved"] = summary.get("unresolved")
        info["by_state"] = summary.get("by_state")
        info["ledger_in_sync"] = summary.get("ledger_in_sync")
    except Exception as exc:  # noqa: BLE001 - no/invalid registry degrades honestly
        info["available"] = False
        info["reason"] = f"{type(exc).__name__}: {exc}"
    return info


def bind(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Project the Cosmos binding one Emacs member's host config consumes.

    Pure reader: no obligation sync, no writes anywhere (the family binds
    through ``status``/``derive_waves``, never through the session-start
    auto-sync path).
    """
    _check(adapter_id)
    root = Path(root)

    # world
    world: dict[str, Any] = {"bound": False, "environment_id": None}
    manifest = root / "cosmos.environment.json"
    head_sha = _current_head(root)
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            world["environment_id"] = data.get("environment_id")
            world["bound"] = bool(world["environment_id"])
            world["kind"] = data.get("environment_kind") or data.get("kind")
        except (OSError, ValueError) as exc:
            world["error"] = f"{type(exc).__name__}: {exc}"
    else:
        world["reason"] = "no cosmos.environment.json at this root"
    state_revision = None
    state_path = root / ".cosmos" / "project-state.json"
    if state_path.is_file():
        try:
            state_revision = json.loads(state_path.read_text(encoding="utf-8")).get("revision")
        except (OSError, ValueError):
            state_revision = None
    world["state_revision"] = state_revision
    world["stale"] = bool(head_sha and state_revision) and state_revision != head_sha

    # repo + HEAD
    repo: dict[str, Any] = {"root": None, "branch": None, "remote": None, "dirty_files": None}
    head_info: dict[str, Any] = {"sha": head_sha}
    top = _git(root, "rev-parse", "--show-toplevel")
    if top is not None and top.returncode == 0:
        repo["root"] = top.stdout.strip() or None
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch is not None and branch.returncode == 0:
        repo["branch"] = branch.stdout.strip() or None
    remote = _git(root, "remote", "get-url", "origin")
    if remote is not None and remote.returncode == 0:
        repo["remote"] = remote.stdout.strip() or None
    status = _git(root, "status", "--porcelain=v1", "--untracked-files=all")
    if status is not None and status.returncode == 0:
        repo["dirty_files"] = len([ln for ln in status.stdout.splitlines() if ln.strip()])
    if head_sha:
        show = _git(root, "show", "-s", "--format=%s|%cI", "HEAD")
        if show is not None and show.returncode == 0:
            subject, _, committed = show.stdout.strip().partition("|")
            head_info["subject"] = subject
            head_info["committed_at"] = committed or None
    else:
        head_info["unavailable"] = "no git HEAD at this root"

    # plan
    plan_path = MODULE_ROOT / PLAN_REL
    plan: dict[str, Any] = {"path": PLAN_REL, "exists": plan_path.is_file()}
    if plan_path.is_file():
        try:
            plan_text = plan_path.read_text(encoding="utf-8")
            plan["declares_work_unit"] = PLAN_WORK_UNIT_BULLET in plan_text
        except (OSError, UnicodeDecodeError) as exc:
            plan["declares_work_unit"] = None
            plan["error"] = f"{type(exc).__name__}: {exc}"
        if plan["declares_work_unit"]:
            blob = _git(MODULE_ROOT, "rev-parse", f"HEAD:{PLAN_REL}")
            if blob is not None and blob.returncode == 0:
                plan["head_blob"] = blob.stdout.strip()

    # wave (LC0.6 durable derivation, pure function)
    wave: dict[str, Any] = {"active": None, "source": "tools.cosmos_obligations.derive_waves"}
    try:
        from tools.cosmos_obligations import active_wave
        wave["active"] = active_wave(root)
    except Exception as exc:  # noqa: BLE001
        wave["error"] = f"{type(exc).__name__}: {exc}"

    # work-unit
    work_unit = {
        "id": WORK_UNIT,
        "obligation_id": OBLIGATION_ID,
        "declared_in_plan": plan.get("declares_work_unit"),
        "obligation": _obligation_state(root),
    }

    # obligations + decisions
    obligations = work_unit["obligation"]
    decisions_dir = root / "governance" / "decisions"
    decisions: dict[str, Any] = {"path": str(decisions_dir), "count": None, "directive": None}
    if decisions_dir.is_dir():
        try:
            decisions["count"] = len([p for p in decisions_dir.iterdir() if p.suffix == ".md"])
        except OSError as exc:
            decisions["error"] = f"{type(exc).__name__}: {exc}"
    directive = list(decisions_dir.glob(f"{ACTIVE_DIRECTIVE}*.md")) if decisions_dir.is_dir() else []
    decisions["directive"] = {"id": ACTIVE_DIRECTIVE, "present": bool(directive),
                              "path": str(directive[0]) if directive else None}

    # health (continuous recheck) + freshness
    family_health = health(adapter_id, root)
    elisp_path = _default_elisp_path(adapter_id, root)
    snapshot_head = _elisp_head(elisp_path) if elisp_path else None
    activated = elisp_path is not None and elisp_path.is_file()
    binding_stale: bool | None = None
    if activated:
        if snapshot_head and head_sha:
            binding_stale = snapshot_head != head_sha
        elif head_sha and snapshot_head in (None, "none"):
            binding_stale = True
    freshness = {
        "checked_at": _utc_now(),
        "head": head_sha,
        "world_state_revision": state_revision,
        "world_stale": world["stale"],
        "activated": activated,
        "snapshot_head": snapshot_head,
        "binding_stale": binding_stale,
        "tree_dirty": repo["dirty_files"],
    }

    binding = {
        "family": FAMILY,
        "adapter_id": adapter_id,
        "world": world,
        "repo": repo,
        "HEAD": head_info,
        "plan": plan,
        "wave": wave,
        "work-unit": work_unit,
        "work_unit": work_unit,  # snake_case alias for integrators
        "obligations": obligations,
        "decisions": decisions,
        "health": family_health,
        "freshness": freshness,
    }
    return {"bound": bool(world["bound"] and head_sha), "binding": binding}


def _default_elisp_path(adapter_id: str, root: Path) -> Path | None:
    """Best-effort location of our generated elisp file (for bind/health)."""
    home = _home()
    if home is None:
        return None
    for emacs_dir in _emacs_dirs(home):
        candidate = emacs_dir / "cosmos" / f"{adapter_id}.el"
        if candidate.is_file():
            return candidate
    return home / ".emacs.d" / "cosmos" / f"{adapter_id}.el"


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------

def probe(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Prove the Emacs host actually consumes the Cosmos integration.

    Best real surface: ``emacs --batch -Q`` loads the exact elisp file the
    init block ``load``s and echoes the Cosmos binding marker.  Undetected
    members and hosts without an ``emacs`` executable report
    ``consumed: None`` — honestly, never as a false live pass.
    """
    _check(adapter_id)
    root = Path(root)
    prep = _prepare(adapter_id, root)
    surface = "emacs-batch"

    if prep["status"] != "installed":
        return {"consumed": None, "surface": surface,
                "evidence": {"reason": "environment not detected; nothing to consume",
                             "detect": {"status": prep["status"], "method": prep["method"]}}}

    home = prep["home"]
    assert home is not None
    init_path, emacs_dir = _resolve_target(adapter_id, prep, home)
    elisp_path = emacs_dir / "cosmos" / f"{adapter_id}.el"
    init_text = (prep.get("init_texts") or {}).get(init_path) or ""
    state = _marker_state(init_text, adapter_id)

    evidence: dict[str, Any] = {
        "detect": {"status": prep["status"], "method": prep["method"]},
        "init_file": str(init_path),
        "elisp_file": str(elisp_path),
        "init_block_present": bool(state.get("present") and not state.get("corrupt")),
        "init_block_corrupt": bool(state.get("corrupt")),
        "elisp_present": elisp_path.is_file(),
        "memory_file_present": (root / _target_of(adapter_id)).is_file(),
    }

    if not evidence["init_block_present"] or not evidence["elisp_present"]:
        evidence["reason"] = ("activation block missing" if not evidence["init_block_present"]
                              else "activation elisp file missing")
        return {"consumed": False, "surface": surface, "evidence": evidence}

    # does the block really load THIS file?
    evidence["block_loads_elisp"] = elisp_path.as_posix() in init_text

    emacs = shutil.which("emacs")
    if not emacs:
        evidence["reason"] = "emacs executable not found on PATH; live probe impossible"
        return {"consumed": None, "surface": surface, "evidence": evidence}

    result = _run([emacs, "-Q", "--batch", "--load", str(elisp_path),
                   "--eval", "(cosmos-emacs-probe)"], _BATCH_TIMEOUT_SECONDS)
    marker_prefix = f"COSMOS-EMACS-BINDING|adapter={adapter_id}|"
    stdout = result["stdout"]
    marker_found = marker_prefix in stdout
    evidence.update({
        "emacs": emacs,
        "returncode": result["returncode"],
        "timeout": result["timeout"],
        "marker_found": marker_found,
        "work_unit_echoed": f"work-unit={WORK_UNIT}" in stdout,
        "stdout_tail": _tail(stdout, 400),
        "stderr_tail": _tail(result["stderr"], 400),
    })
    consumed = bool(result["returncode"] == 0 and not result["timeout"]
                    and marker_found and evidence["work_unit_echoed"]
                    and evidence["block_loads_elisp"])
    if not consumed and result["timeout"]:
        evidence["reason"] = "emacs batch probe timed out"
    elif not consumed:
        evidence["reason"] = "binding marker not echoed by emacs batch probe"
    return {"consumed": consumed, "surface": surface, "evidence": evidence}


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------

def lifecycle(adapter_id: str, root: Path | str, event: str) -> dict[str, Any]:
    """Continuous recheck hook: restart|upgrade|rebind|host_installed|host_removed."""
    _check(adapter_id)
    if event not in LIFECYCLE_EVENTS:
        raise ValueError(f"unknown lifecycle event: {event!r}")
    root = Path(root)

    if event == "restart":
        result = probe(adapter_id, root)
        return {"event": event, "adapter_id": adapter_id, "probed": result,
                "consumed": result.get("consumed")}

    if event == "upgrade":
        prep = _prepare(adapter_id, root)
        activation = activate(adapter_id, root) if prep["status"] == "installed" else {
            "action": "noop", "native_paths": [], "safe": True,
            "detail": {"reason": "not detected after upgrade", "status": prep["status"]},
        }
        return {"event": event, "adapter_id": adapter_id,
                "detected": {"status": prep["status"], "method": prep["method"]},
                "activation": activation,
                "package_dirs": prep["evidence"].get("package_dirs", [])}

    if event == "rebind":
        prep = _prepare(adapter_id, root)
        refreshed = False
        detail: dict[str, Any] = {"status": prep["status"]}
        if prep["status"] == "installed":
            activation = activate(adapter_id, root)
            refreshed = activation["action"] in ("repaired", "noop") and activation["safe"]
            detail["activation"] = activation["action"]
            detail["activation_safe"] = activation["safe"]
        else:
            detail["reason"] = "member not detected; host config binding left untouched"
        result = bind(adapter_id, root)
        return {"event": event, "adapter_id": adapter_id, "refreshed": refreshed,
                "binding": result, "detail": detail}

    if event == "host_installed":
        prep = _prepare(adapter_id, root)
        activation = activate(adapter_id, root) if prep["status"] == "installed" else {
            "action": "noop", "native_paths": [], "safe": True,
            "detail": {"reason": "host event without detectable package", "status": prep["status"]},
        }
        return {"event": event, "adapter_id": adapter_id,
                "detected": {"status": prep["status"], "method": prep["method"]},
                "activation": activation}

    # event == "host_removed"
    prep = _prepare(adapter_id, root)
    if prep["status"] == "installed":
        return {"event": event, "adapter_id": adapter_id,
                "detected": {"status": "installed", "method": prep["method"]},
                "action": "noop", "safe": True,
                "detail": {"reason": "member still detected; refusing to remove"}}
    if prep["status"] == "unknown":
        return {"event": event, "adapter_id": adapter_id,
                "detected": {"status": "unknown", "method": prep["method"]},
                "action": "noop", "safe": True,
                "detail": {"reason": "unknown is never acted upon"}}
    removal = _uninstall(adapter_id, root)
    return {"event": event, "adapter_id": adapter_id,
            "detected": {"status": "absent", "method": prep["method"]},
            **removal}


# ---------------------------------------------------------------------------
# HEALTH — permanent per-member regression probe
# ---------------------------------------------------------------------------

def health(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Continuous recheck for one member. ``regression: True`` means the
    live guarantee is broken or stale; ``detail`` always says what to run.
    """
    _check(adapter_id)
    root = Path(root)
    findings: list[str] = []
    notes: list[str] = []

    # 1) catalog membership (coordinator-owned, read-only)
    catalog = _catalog()
    if catalog is None:
        findings.append("catalog-unreadable")
        catalog_members = 0
        catalog_total = None
    else:
        adapters = catalog.get("adapters") or {}
        catalog_total = len(adapters)
        catalog_members = sum(1 for aid in ADAPTERS if aid in adapters)
        missing = [aid for aid in ADAPTERS if aid not in adapters]
        if missing:
            findings.append(f"catalog-missing:{','.join(missing)}")
        bad_target = [aid for aid in ADAPTERS
                      if aid in adapters
                      and str(adapters[aid].get("target")) != f".{aid}.md"]
        if bad_target:
            findings.append(f"catalog-target-drift:{','.join(bad_target)}")
        if catalog_total != 57:
            findings.append(f"catalog-total={catalog_total} (expected 57)")

    # 2) central adapter registry (coordinator-owned, read-only import)
    try:
        from tools.cosmos_project_adapters import ADAPTERS as CENTRAL_ADAPTERS
        central_missing = [aid for aid in ADAPTERS if aid not in CENTRAL_ADAPTERS]
        if central_missing:
            findings.append(f"central-registry-missing:{','.join(central_missing)}")
        else:
            bad = [aid for aid in ADAPTERS
                   if str(CENTRAL_ADAPTERS[aid].target) != f".{aid}.md"]
            if bad:
                findings.append(f"central-target-drift:{','.join(bad)}")
    except Exception as exc:  # noqa: BLE001 - a broken seam is a regression
        findings.append(f"central-registry-unavailable:{type(exc).__name__}")

    # 3) plan declaration (module-owned checkout, read-only)
    plan_path = MODULE_ROOT / PLAN_REL
    try:
        if not plan_path.is_file():
            findings.append("plan-missing")
        elif PLAN_WORK_UNIT_BULLET not in plan_path.read_text(encoding="utf-8"):
            findings.append(f"plan-does-not-declare-{WORK_UNIT}")
    except (OSError, UnicodeDecodeError) as exc:
        findings.append(f"plan-unreadable:{type(exc).__name__}")

    # 4) detection + activation consistency
    prep = _prepare(adapter_id, root)
    status = prep["status"]
    home = prep["home"]
    notes.append(f"detect={status}({prep['method']})")

    blocks: list[Path] = []
    corrupt: list[Path] = []
    if home is not None:
        for init_path in _init_candidates(home):
            text, problem = _read_text_surface(init_path)
            if problem or not text:
                continue
            state = _marker_state(text, adapter_id)
            if state["present"]:
                blocks.append(init_path)
                if state.get("corrupt"):
                    corrupt.append(init_path)
        elisp_files = [d / "cosmos" / f"{adapter_id}.el" for d in _emacs_dirs(home)]
        elisp_present = [p for p in elisp_files if p.is_file()]
    else:
        elisp_present = []

    if corrupt:
        findings.append(f"marker-corruption:{','.join(str(p) for p in corrupt)}")
    if len(blocks) > 1:
        findings.append(f"duplicate-activation-blocks:{len(blocks)}")

    activated = bool(blocks) and bool(elisp_present)
    if blocks and not elisp_present:
        findings.append("dangling-activation-block-without-elisp")
    if elisp_present and not blocks:
        findings.append("dangling-elisp-without-activation-block")

    if status == "installed":
        if not activated and not (blocks or elisp_present):
            findings.append("detected-but-not-activated (run activate)")
        elif not activated:
            notes.append("activation-partial")
    elif status == "absent":
        if blocks or elisp_present:
            findings.append("activation-present-for-undetected-member (run lifecycle host_removed)")
    else:  # unknown
        if blocks:
            notes.append("activation-present-on-unknown-host")

    # 5) binding freshness (World/HEAD snapshot in the host config)
    if activated and elisp_present:
        snapshot_head = _elisp_head(elisp_present[0])
        current_head = _current_head(root)
        if current_head and snapshot_head and snapshot_head != current_head:
            findings.append(f"stale-binding-snapshot (run lifecycle rebind): "
                            f"{(snapshot_head or '')[:12]} -> {current_head[:12]}")
        elif current_head and snapshot_head in (None, "none"):
            findings.append("binding-snapshot-without-head (run lifecycle rebind)")

    regression = bool(findings)
    if regression:
        detail = ("regression: " + "; ".join(findings)
                  + f" | catalog={catalog_members}/6 total={catalog_total}"
                  + f" | " + "; ".join(notes))
    else:
        detail = (f"no regression: seam ok, catalog={catalog_members}/6 total={catalog_total}, "
                  f"plan {WORK_UNIT} declared, detect={status}, "
                  f"activation consistent, binding fresh | " + "; ".join(notes))
    return {"regression": regression, "detail": detail, "findings": findings}
