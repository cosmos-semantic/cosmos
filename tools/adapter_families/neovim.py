"""LC1.27 — Neovim adapter family activation (family ``neovim``, 8 members).

Delivery ladder (DEC-2026-0927-01): ``DETECT -> INSTALL/REPAIR -> LIVE PROBE
-> CONTINUOUS RECHECK``.  Only a *detected* environment activates; every
member stays a supported, fixture-testable target while absent; ``unknown``
never becomes supported (no activation, no consumption claim).

Family contract (the coordinator integrates the central adapter file; this
module owns only its own seam):

* ``detect(adapter_id, root)``    -> ``{"status": "installed|absent|unknown",
  "method": str, "evidence": dict}`` — deterministic, read-only, based on
  real Neovim plugin-manager surfaces (lazy.nvim lockfiles, packer compiled
  manifests, plugin install dirs, ``lua`` config dirs).  ``unknown`` means a
  surface existed but could not be read — absence is unproven.
* ``activate(adapter_id, root)``  -> ``{"action": "installed|repaired|noop",
  "native_paths": [...], "safe": bool}`` — two idempotent, non-destructive
  native surfaces: (1) the marker-bounded binding block merged into the
  user's ``init.lua``/``init.vim`` (never clobbering plugin definitions or
  other adapters' blocks, and refusing — like the central adapter contract —
  on an incomplete marker pair), and (2) the project target file from
  ``catalogs/adapters.json`` attached through the central
  ``attach_adapter`` (called, never edited) when the root is a bound Cosmos
  project.  A foreign file at our module path aborts activation untouched.
* ``bind(adapter_id, root)``      -> ``{"bound": bool, "binding": {...world/
  repo/HEAD/plan/wave/work-unit/obligations/decisions/health/freshness...}}``
  — derived from the shared binding machinery, never re-implemented.
* ``probe(adapter_id, root)``     -> ``{"consumed": bool|None, "surface": str,
  "evidence": dict}`` — best real integration surface: ``nvim --headless``
  loads the user's config and echoes a Cosmos binding marker when Neovim
  exists on the machine; an undetected host honestly reports
  ``consumed: None`` on the ``fixture`` surface.
* ``lifecycle(adapter_id, root, event)`` — restart | upgrade | rebind |
  host_installed | host_removed; ``host_removed`` implements uninstall /
  recovery semantics (removes only Cosmos-owned artefacts).
* ``health(adapter_id, root)``    -> ``{"regression": bool, "detail": str}`` —
  permanent per-member regression probe: dormant (installed but never
  activated), partial (block without module), stale (artefacts without a
  detected host), malformed markers, an unverifiable ``unknown`` host carrying
  artefacts, a missing project target on a bound root, or a broken
  catalog/family contract are regressions.  An absent host with no artefacts
  is healthy — absence is a supported state, not a defect.

Honesty rules: this family performs no self-certification — the Live
Certification Kernel owns that path — and it never writes the obligation
ledger; ``detect`` is read-only on the real machine; fixture tests redirect
every Neovim surface (``HOME``/``USERPROFILE``/``XDG_*``/``LOCALAPPDATA``/
``PATH``) to temp dirs so tests never touch the real user config.

Ownership: ``tools/adapter_families/neovim.py`` (worker A3, LC1.27).  The
central ``tools/cosmos_project_adapters.py`` and ``catalogs/adapters.json``
are coordinator-owned: called/read here, never edited.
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

FAMILY = "neovim"
ADAPTERS: list[str] = [
    "avante",
    "codecompanion",
    "copilot-lua",
    "gp-nvim",
    "llm-nvim",
    "gen-nvim",
    "minuet",
    "neoai",
]

PLAN = "docs/plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"
LIFECYCLE_EVENTS = ("restart", "upgrade", "rebind", "host_installed", "host_removed")

# Catalog id -> (repo names as installed by plugin managers, lua require
# names, canonical "owner/repo" spec string).  NeoAI's plugin repository is
# dense-analysis/neural (installed as ``neural`` / ``neovim-neural`` in the
# wild), hence the alias list — evidence records whichever surface matched.
_PLUGIN: dict[str, dict[str, tuple]] = {
    "avante": {
        "repos": ("avante.nvim",),
        "modules": ("avante",),
        "owner_repo": "yetone/avante.nvim",
    },
    "codecompanion": {
        "repos": ("codecompanion.nvim",),
        "modules": ("codecompanion",),
        "owner_repo": "olimorris/codecompanion.nvim",
    },
    "copilot-lua": {
        "repos": ("copilot.lua",),
        "modules": ("copilot",),
        "owner_repo": "zbirenbaum/copilot.lua",
    },
    "gp-nvim": {
        "repos": ("gp.nvim",),
        "modules": ("gp",),
        "owner_repo": "Robitx/gp.nvim",
    },
    "llm-nvim": {
        "repos": ("llm.nvim",),
        "modules": ("llm",),
        "owner_repo": "huynle/llm.nvim",
    },
    "gen-nvim": {
        "repos": ("gen.nvim",),
        "modules": ("gen",),
        "owner_repo": "David-Kunz/gen.nvim",
    },
    "minuet": {
        "repos": ("minuet-ai.nvim",),
        "modules": ("minuet",),
        "owner_repo": "milanglacier/minuet-ai.nvim",
    },
    "neoai": {
        "repos": ("neural.nvim", "neovim-neural", "neural"),
        "modules": ("neural", "neoai"),
        "owner_repo": "dense-analysis/neural",
    },
}

_MODULE_MARKER = "COSMOS-NEOVIM-MODULE"
_BLOCK_PREFIX = "COSMOS-NEOVIM-DOOR"
_MODULE_REL = Path("lua") / "cosmos" / "adapter.lua"
_MANIFEST_NAME = "cosmos.environment.json"
_MODULE_LUA = (
    f"-- {_MODULE_MARKER}: v1 (managed by Cosmos LC1.27; delete this file to uninstall)\n"
    "local M = { registered = {} }\n"
    "\n"
    "function M.register(adapter, payload)\n"
    "  M.registered[adapter] = payload or { adapter = adapter }\n"
    "end\n"
    "\n"
    "function M.probe(adapter)\n"
    "  if M.registered[adapter] then\n"
    '    return "COSMOS-LIVE-PROBE:neovim:" .. adapter\n'
    "  end\n"
    "  return nil\n"
    "end\n"
    "\n"
    "function M.binding(adapter)\n"
    "  return M.registered[adapter]\n"
    "end\n"
    "\n"
    "return M\n"
)

PROBE_TIMEOUT_SECONDS = 30
_TAIL_CHARS = 2000
_CATALOG_REL = Path("catalogs") / "adapters.json"
_CATALOG_TOTAL_INVARIANT = 57


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _require(adapter_id: str) -> dict[str, Any]:
    if adapter_id not in ADAPTERS:
        raise KeyError(
            f"unknown {FAMILY} adapter {adapter_id!r}; available: {', '.join(ADAPTERS)}"
        )
    return _PLUGIN[adapter_id]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm(path: Any) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _nvim_dirs() -> tuple[list[Path], list[Path]]:
    """(config dirs, data dirs) candidates for this user, env-driven so tests
    can point every surface at a temp fixture.  Mirrors Neovim's stdpath
    resolution on both XDG and Windows layouts, honouring ``NVIM_APPNAME``.
    """
    env = os.environ
    appname = env.get("NVIM_APPNAME") or "nvim"
    home = env.get("HOME") or env.get("USERPROFILE")
    xdg_config = env.get("XDG_CONFIG_HOME")
    xdg_data = env.get("XDG_DATA_HOME")
    localappdata = env.get("LOCALAPPDATA")

    configs: list[Path] = []
    data: list[Path] = []

    def _add(bucket: list[Path], value: Any) -> None:
        if not value:
            return
        path = Path(value)
        if not any(_norm(path) == _norm(existing) for existing in bucket):
            bucket.append(path)

    if xdg_config:
        _add(configs, Path(xdg_config) / appname)
    if home:
        _add(configs, Path(home) / ".config" / appname)
    if localappdata:
        _add(configs, Path(localappdata) / appname)

    if xdg_data:
        _add(data, Path(xdg_data) / appname)
    if home:
        _add(data, Path(home) / ".local" / "share" / appname)
    if localappdata:
        # Windows stdpath('data') is %LOCALAPPDATA%\<appname>-data
        _add(data, Path(localappdata) / f"{appname}-data")

    return configs, data


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _entry_candidates(config_dirs: list[Path]) -> list[tuple[Path, str]]:
    """(entry file, language) candidates in Neovim preference order."""
    out: list[tuple[Path, str]] = []
    for config_dir in config_dirs:
        init_lua = config_dir / "init.lua"
        init_vim = config_dir / "init.vim"
        if init_lua.exists():
            out.append((init_lua, "lua"))
        if init_vim.exists():
            out.append((init_vim, "vim"))
    return out


def _primary_entry(config_dirs: list[Path]) -> tuple[Path, str]:
    existing = _entry_candidates(config_dirs)
    if existing:
        for path, lang in existing:
            if lang == "lua":  # Neovim prefers init.lua when both exist
                return path, lang
        return existing[0]
    base = config_dirs[0] if config_dirs else Path.home() / ".config" / "nvim"
    return base / "init.lua", "lua"


def _marker_lines(adapter_id: str, lang: str) -> tuple[str, str]:
    prefix = "--" if lang == "lua" else '"'
    return (
        f"{prefix} {_BLOCK_PREFIX}:START {adapter_id}",
        f"{prefix} {_BLOCK_PREFIX}:END {adapter_id}",
    )


def _lua_str(value: Any) -> str:
    """A Lua-compatible string literal (JSON escapes are a Lua-compatible
    subset for the printable payloads we bind: ids, paths, hex SHAs)."""
    return json.dumps(str(value), ensure_ascii=False)


def _render_block(adapter_id: str, payload: dict[str, str], lang: str) -> str:
    start, end = _marker_lines(adapter_id, lang)
    fields = ", ".join(
        f"{key} = {_lua_str(payload.get(key, ''))}"
        for key in ("world", "repo", "head", "plan", "wave", "work_unit")
    )
    call = f"require('cosmos.adapter').register('{adapter_id}', {{ {fields} }})"
    body = f"pcall(function() {call} end)"
    if lang == "vim":
        body = f"lua {body}"
    return f"{start}\n{body}\n{end}"


def _merge_block(text: str, adapter_id: str, lang: str, block: str) -> tuple[str, str]:
    """Merge this adapter's managed block into ``text`` without touching any
    other content (other adapters' blocks, plugin definitions, user prose).

    Returns ``(new_text, state)`` with state one of:
    ``absent`` (nothing of ours — caller appends), ``current`` (already
    byte-identical), ``stale`` (ours found and rewritten, duplicates
    collapsed), ``malformed`` (incomplete or misordered marker pair — text is
    returned **unchanged**; the caller refuses, mirroring the central
    adapter's repair-by-hand contract, and ``health`` flags it).
    """
    start, end = _marker_lines(adapter_id, lang)
    has_start = start in text
    has_end = end in text
    if not has_start and not has_end:
        return text, "absent"
    if has_start != has_end:
        return text, "malformed"

    out: list[str] = []
    cursor = 0
    found = 0
    first_equal: bool | None = None
    while True:
        s = text.find(start, cursor)
        if s < 0:
            out.append(text[cursor:])
            break
        line_start = text.rfind("\n", 0, s) + 1
        out.append(text[cursor:line_start])
        e = text.find(end, s)
        if e < 0:
            # END exists but only before START (misordered pair): refuse.
            return text, "malformed"
        seg_end = e + len(end)
        seg_raw = text[line_start:seg_end]
        if found == 0:
            first_equal = seg_raw == block
            out.append(seg_raw if first_equal else block)
        # found >= 2: duplicate of ours — drop it so activation converges.
        found += 1
        cursor = seg_end

    if found == 0:
        return text, "absent"
    if found == 1 and first_equal:
        return text, "current"
    return "".join(out), "stale"


def _append_block(text: str, block: str) -> str:
    if not text:
        return block + "\n"
    separator = "" if text.endswith("\n") else "\n"
    return text + separator + block + "\n"


def _binding_facts(root: Any) -> dict[str, Any]:
    from tools.cosmos_binding import binding as _binding

    try:
        return _binding(Path(root))
    except Exception as exc:  # binding degrades visibly, never disappears
        return {
            "bound": False,
            "project_root": str(root),
            "environment": "unbound",
            "head": "",
            "binding_error": f"{type(exc).__name__}: {exc}",
        }


def _payload(root: Any) -> dict[str, str]:
    facts = _binding_facts(root)
    return {
        "world": str(facts.get("environment") or "unbound"),
        "repo": str(facts.get("project_root") or root),
        "head": str(facts.get("head") or ""),
        "plan": PLAN,
        "wave": _active_wave(root) or "",
        "work_unit": ",".join(_active_work_units(root)),
    }


def _active_wave(root: Any) -> str | None:
    try:
        from tools.cosmos_obligations import active_wave

        return active_wave(Path(root))
    except Exception:  # projects without the registry simply have no wave
        return None


def _active_work_units(root: Any) -> list[str]:
    """Work-unit ids currently in progress per the durable obligation ledger
    (read-only; this family never writes the ledger)."""
    try:
        from tools import cosmos_obligations as obl

        registry = obl.load_registry(Path(root))
        return sorted(
            o.obligation_id
            for o in registry.values()
            if o.kind == "work-unit"
            and o.state in (obl.IN_PROGRESS, obl.WAITING_OPERATOR)
        )
    except Exception:
        return []


# ---------------------------------------------------------------------------
# DETECT
# ---------------------------------------------------------------------------


def detect(adapter_id: str, root: Any) -> dict[str, Any]:
    """Read-only, deterministic detection of this member's plugin on this
    machine.  ``installed`` requires positive surface evidence; ``unknown`` is
    reserved for surfaces that existed but could not be read; everything else
    is ``absent`` (checked-and-not-found).  ``unknown`` never becomes
    supported: activation and consumption claims stay closed for it.
    """
    _require(adapter_id)
    spec = _PLUGIN[adapter_id]
    config_dirs, data_dirs = _nvim_dirs()
    repos: tuple[str, ...] = spec["repos"]  # type: ignore[assignment]
    modules: tuple[str, ...] = spec["modules"]  # type: ignore[assignment]
    owner_repo = str(spec["owner_repo"])

    matches: list[dict[str, str]] = []
    errors: list[str] = []
    surfaces: set[str] = set()

    def _match(surface: str, path: Path, value: str) -> None:
        matches.append({"surface": surface, "path": str(path), "value": value})
        surfaces.add(surface)

    # 1) lazy.nvim lockfile + packer compiled manifest in the config dirs.
    for config_dir in config_dirs:
        lockfile = config_dir / "lazy-lock.json"
        if lockfile.exists():
            surfaces.add("lazy-lock")
            try:
                data = json.loads(_read_text(lockfile))
                if not isinstance(data, dict):
                    errors.append(f"{lockfile}: lockfile is not an object")
                else:
                    keys = {str(k).lower() for k in data}
                    for repo in repos:
                        if repo.lower() in keys:
                            _match("lazy-lock", lockfile, repo)
            except (OSError, json.JSONDecodeError) as exc:
                errors.append(f"{lockfile}: unreadable ({type(exc).__name__}: {exc})")
        compiled = config_dir / "packer_compiled.lua"
        if compiled.exists():
            surfaces.add("packer-compiled")
            try:
                text = _read_text(compiled).lower()
                for value in (*repos, owner_repo):
                    if value.lower() in text:
                        _match("packer-compiled", compiled, value)
            except OSError as exc:
                errors.append(f"{compiled}: unreadable ({type(exc).__name__}: {exc})")

    # 2) Plugin install paths: lazy.nvim data dir + pack/*/start|opt dirs.
    for data_dir in data_dirs:
        lazy_root = data_dir / "lazy"
        if lazy_root.exists():
            surfaces.add("plugin-dir")
            for repo in repos:
                candidate = lazy_root / repo
                if candidate.exists():
                    _match("plugin-dir", candidate, repo)
        pack_root = data_dir / "site" / "pack"
        if pack_root.exists():
            surfaces.add("pack-dir")
            try:
                managers = sorted(p for p in pack_root.iterdir() if p.is_dir())
            except OSError as exc:
                errors.append(f"{pack_root}: unreadable ({type(exc).__name__}: {exc})")
                managers = []
            for manager in managers:
                for stage in ("start", "opt"):
                    stage_dir = manager / stage
                    if not stage_dir.exists():
                        continue
                    for repo in repos:
                        candidate = stage_dir / repo
                        if candidate.exists():
                            _match("pack-dir", candidate, repo)

    # 3) Lua config dirs: init.lua / init.vim / lua/**/*.lua spec or require.
    require_re = {
        module: re.compile(rf"""require\s*\(\s*['"]{re.escape(module)}['"]\s*\)""")
        for module in modules
    }
    quoted_values = {value.lower() for value in (*repos, owner_repo)}
    scanned_files = 0
    for config_dir in config_dirs:
        entries = [config_dir / "init.lua", config_dir / "init.vim"]
        lua_dir = config_dir / "lua"
        if lua_dir.is_dir():
            try:
                entries.extend(sorted(lua_dir.rglob("*.lua")))
            except OSError as exc:
                errors.append(f"{lua_dir}: unreadable ({type(exc).__name__}: {exc})")
        for path in entries:
            if not path.is_file() or scanned_files >= 200:
                continue
            scanned_files += 1
            surfaces.add("lua-config")
            try:
                text = _read_text(path)
            except OSError as exc:
                errors.append(f"{path}: unreadable ({type(exc).__name__}: {exc})")
                continue
            lowered = text.lower()
            if any(pattern.search(text) for pattern in require_re.values()):
                _match("lua-config", path, f"require({modules[0]})")
                continue
            hit = next(
                (v for v in quoted_values if f'"{v}"' in lowered or f"'{v}'" in lowered),
                None,
            )
            if hit is not None:
                _match("lua-config", path, hit)

    evidence: dict[str, Any] = {
        "adapter": adapter_id,
        "family": FAMILY,
        "root": str(root),
        "nvim_binary": shutil.which("nvim"),
        "config_dirs": [str(p) for p in config_dirs],
        "data_dirs": [str(p) for p in data_dirs],
        "surfaces_checked": sorted(surfaces),
        "matches": matches,
        "errors": errors,
        "scanned_lua_files": scanned_files,
        "checked_at": _now(),
    }

    if matches:
        kinds = sorted({m["surface"] for m in matches})
        evidence["detection_detail"] = f"positive evidence via {'+'.join(kinds)}"
        return {"status": "installed", "method": "+".join(kinds), "evidence": evidence}
    if errors:
        evidence["detection_detail"] = (
            "surfaces existed but could not be read; absence unproven"
        )
        return {"status": "unknown", "method": "unreadable-surface", "evidence": evidence}
    evidence["detection_detail"] = "all plugin-manager surfaces scanned, no match"
    return {"status": "absent", "method": "no-plugin-surface", "evidence": evidence}


# ---------------------------------------------------------------------------
# INSTALL / REPAIR (idempotent, non-destructive)
# ---------------------------------------------------------------------------


def _owned_paths(config_dirs: list[Path]) -> list[str]:
    paths: list[Path] = []
    for path, _lang in _entry_candidates(config_dirs):
        if path not in paths:
            paths.append(path)
    for config_dir in config_dirs:
        module = config_dir / _MODULE_REL
        if module.exists() and module not in paths:
            paths.append(module)
    return [str(p) for p in paths]


def _attach_project_target(adapter_id: str, root: Any) -> tuple[Path | None, bool, bool]:
    """Best-effort refresh of the project target file through the central
    adapter (called, never edited).  Returns ``(target_path, ok, existed)``
    where ``target_path`` is ``None`` when the root is not a bound Cosmos
    project.  Any failure here is surfaced later by ``health`` (bound root +
    missing target = regression), never silently swallowed into a success
    claim.
    """
    manifest = Path(root) / _MANIFEST_NAME
    if not manifest.is_file():
        return None, False, False
    try:
        from tools.cosmos_project_adapters import ADAPTERS as central, attach_adapter

        central_target = central[adapter_id].target
    except Exception:  # central file unavailable/not integrated yet
        return None, False, False
    target_path = Path(root) / central_target
    existed = target_path.is_file()
    try:
        attach_adapter(adapter_id, Path(root))
    except Exception:
        return target_path, False, existed
    return target_path, target_path.is_file(), existed


def _central() -> Any:
    from tools import cosmos_project_adapters as central

    return central


def _project_canonical(canonical: dict[str, Any]) -> dict[str, Any]:
    """Project the canonical engine result to the legacy neovim shape
    ``{action, native_paths, safe}`` (the legacy result carried no reason or
    detection fields; the wrapper drops them)."""
    if canonical["reason_code"] == "host_not_detected":
        return {"action": "noop", "native_paths": [], "safe": True}
    return {
        "action": canonical["action"],
        "native_paths": canonical["native_paths"],
        "safe": canonical["safe"],
    }


def activate(adapter_id: str, root: Any) -> dict[str, Any]:
    """P0-02 forwarding wrapper over the canonical activation engine.

    Delegates to ``tools.cosmos_project_adapters.activate_adapter`` (the single
    authoritative activation entrypoint) and projects its canonical result to
    the legacy ``{action, native_paths, safe}`` shape.

    The legacy body's decision/write control flow is retired: the detection
    gate, the world-optional host-config merge (entry + owned module), the
    ownership/malformed refusals, and the project-target refresh now run
    through the engine and the central BR-1/BR-2 mutation layer.  Unexpected
    engine errors propagate exactly as the legacy body propagated them.
    """
    _require(adapter_id)  # KeyError contract for unknown members (legacy parity)
    return _project_canonical(_central().activate_adapter(adapter_id, Path(root)))


def _strip_adapter(
    config_dirs: list[Path], adapter_id: str
) -> tuple[list[str], bool, bool]:
    """Remove every complete managed block of this adapter's and (when no
    sibling adapter still needs it) the managed module.  Only Cosmos-owned
    marker regions are touched; user content outside them survives
    byte-for-byte.  An incomplete/misordered pair is refused (left in place
    for hand repair).  A file that becomes empty only via whitespace after
    holding our block alone is removed (it was created by activation).
    Returns ``(paths touched, block removed, refused incomplete markers)``.
    """
    touched: list[str] = []
    removed = False
    refused = False
    for path, lang in _entry_candidates(config_dirs):
        text = _read_text(path)
        start, end = _marker_lines(adapter_id, lang)
        has_start, has_end = start in text, end in text
        if has_start and not has_end or has_end and not has_start:
            refused = True
            continue
        if not has_start:
            continue
        new_text = text
        while True:
            s = new_text.find(start)
            if s < 0:
                break
            e = new_text.find(end, s)
            if e < 0:
                refused = True
                new_text = text  # give up entirely rather than half-strip
                break
            line_start = new_text.rfind("\n", 0, s) + 1
            seg_end = e + len(end)
            if new_text[seg_end : seg_end + 1] == "\n":
                seg_end += 1
            new_text = new_text[:line_start] + new_text[seg_end:]
        if new_text == text:
            continue
        if new_text.strip() == "":
            # The file held only our block (plus whitespace): activation
            # created it, so full recovery removes it.
            path.unlink()
        else:
            path.write_text(new_text, encoding="utf-8")
        touched.append(str(path))
        removed = True

    # Drop the managed module only when no adapter marker remains anywhere.
    remaining = 0
    for path, _lang in _entry_candidates(config_dirs):
        remaining += _read_text(path).count(f"{_BLOCK_PREFIX}:START")
    if remaining == 0:
        for config_dir in config_dirs:
            module = config_dir / _MODULE_REL
            if module.exists() and _MODULE_MARKER in _read_text(module):
                module.unlink()
                touched.append(str(module))
    return touched, removed, refused


# ---------------------------------------------------------------------------
# BIND
# ---------------------------------------------------------------------------


def bind(adapter_id: str, root: Any) -> dict[str, Any]:
    """Live World binding for this member: world/repo/HEAD/plan/wave/
    work-unit/obligations/decisions/health/freshness, derived from the shared
    binding machinery (never re-implemented, never hand-written)."""
    _require(adapter_id)
    facts = _binding_facts(root)
    try:
        health_result = health(adapter_id, root)
    except Exception as exc:  # health must not break binding
        health_result = {"regression": True, "detail": f"health error: {exc}"}
    work_unit = ",".join(_active_work_units(root))
    binding: dict[str, Any] = {
        "world": {
            "environment": facts.get("environment"),
            "bound": bool(facts.get("bound")),
            "stale": facts.get("world_stale"),
        },
        "repo": facts.get("project_root") or str(root),
        "HEAD": facts.get("head") or "",
        "plan": PLAN,
        "wave": _active_wave(root),
        "work-unit": work_unit,
        "obligations": facts.get("obligations"),
        "decisions": facts.get("decisions"),
        "health": health_result,
        "freshness": {"checked_at": _now(), "world_stale": facts.get("world_stale")},
    }
    return {"bound": bool(facts.get("bound")), "binding": binding}


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------


def probe(adapter_id: str, root: Any) -> dict[str, Any]:
    """Best real integration surface: ``nvim --headless`` loads the user's
    config (our managed block registers the binding) and echoes a Cosmos
    marker.  Undetected hosts and machines without Neovim honestly report
    ``consumed: None`` on the ``fixture`` surface — never a fabricated pass.
    """
    _require(adapter_id)
    detection = detect(adapter_id, root)
    if detection["status"] != "installed":
        return {
            "consumed": None,
            "surface": "fixture",
            "evidence": {
                "reason": f"environment {detection['status']}; host probe skipped",
                "detection_status": detection["status"],
                "detection_method": detection["method"],
            },
        }

    nvim = shutil.which("nvim")
    if not nvim:
        return {
            "consumed": None,
            "surface": "fixture",
            "evidence": {
                "reason": "nvim binary not on PATH; fixture-based consumption proof only",
                "detection_status": detection["status"],
                "detection_method": detection["method"],
            },
        }

    marker = f"COSMOS-LIVE-PROBE:{FAMILY}:{adapter_id}"
    # Single-quoted Lua strings: the whole expression survives Windows cmd.exe
    # argument round-tripping (no embedded double quotes for %* to mangle).
    lua_expr = (
        "lua local ok,m=pcall(require,'cosmos.adapter'); "
        f"print(ok and (m.probe('{adapter_id}') or 'COSMOS-NO-BIND') "
        "or 'COSMOS-NO-MODULE')"
    )
    cmd = [nvim, "--headless", "-c", lua_expr, "-c", "qa!"]
    evidence: dict[str, Any] = {
        "nvim": nvim,
        "marker": marker,
        "detection_status": detection["status"],
        "command": [nvim, "--headless", "-c", "<probe-lua>", "-c", "qa!"],
        "started_at": _now(),
    }
    cwd = str(root) if root and Path(root).is_dir() else None
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROBE_TIMEOUT_SECONDS,
            cwd=cwd,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        evidence["timeout"] = PROBE_TIMEOUT_SECONDS
        evidence["reason"] = f"nvim --headless did not finish in {PROBE_TIMEOUT_SECONDS}s"
        return {"consumed": None, "surface": "nvim-headless", "evidence": evidence}
    except OSError as exc:
        evidence["reason"] = f"spawn failed ({type(exc).__name__}: {exc})"
        return {"consumed": None, "surface": "nvim-headless", "evidence": evidence}

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    combined = stdout + "\n" + stderr
    evidence.update(
        {
            "exit_code": proc.returncode,
            "stdout_tail": stdout[-_TAIL_CHARS:],
            "stderr_tail": stderr[-_TAIL_CHARS:],
            "finished_at": _now(),
        }
    )
    if "COSMOS-NO-MODULE" in combined:
        evidence["host_state"] = "managed module not loaded by host config"
    elif "COSMOS-NO-BIND" in combined:
        evidence["host_state"] = "module loaded but binding block not executed"
    consumed = marker in combined
    evidence["host_state"] = evidence.get("host_state") or (
        "binding marker echoed by host" if consumed else "no marker echoed"
    )
    return {"consumed": consumed, "surface": "nvim-headless", "evidence": evidence}


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------


def lifecycle(adapter_id: str, root: Any, event: str) -> dict[str, Any]:
    """restart | upgrade | rebind | host_installed | host_removed.

    Every event re-derives detection first (continuous recheck); host_removed
    implements uninstall/recovery by stripping only Cosmos-owned artefacts.
    """
    _require(adapter_id)
    base: dict[str, Any] = {"event": event, "adapter": adapter_id}
    if event not in LIFECYCLE_EVENTS:
        detection = detect(adapter_id, root)
        return {
            **base,
            "detected": detection["status"],
            "action": "unsupported",
            "native_paths": [],
            "safe": True,
            "detail": "unknown lifecycle event",
        }

    detection = detect(adapter_id, root)
    base["detected"] = detection["status"]

    if event == "host_removed":
        config_dirs, _ = _nvim_dirs()
        touched, removed, refused = _strip_adapter(config_dirs, adapter_id)
        if touched:
            detail = "Cosmos-owned activation removed; user config preserved"
            action = "uninstalled"
        elif refused:
            detail = "incomplete Cosmos markers present; manual repair required"
            action = "noop"
        else:
            detail = "no Cosmos activation to remove"
            action = "noop"
        return {
            **base,
            "action": action,
            "native_paths": touched,
            "safe": True,
            "detail": detail,
        }

    if detection["status"] != "installed":
        return {
            **base,
            "action": "noop",
            "native_paths": [],
            "safe": True,
            "detail": f"environment {detection['status']}; nothing to activate",
        }

    # restart / upgrade / rebind / host_installed all converge through the
    # idempotent activation path: fresh payload on rebind, repaired markers
    # after an upgrade clobbered them, first install on host_installed.
    result = activate(adapter_id, root)
    detail = {
        "restart": "config re-verified for a fresh host session",
        "upgrade": "plugin-manager surfaces re-checked and activation repaired if clobbered",
        "rebind": "binding payload re-projected from live World state",
        "host_installed": "host detected; activation ensured",
    }[event]
    return {**base, **result, "detail": detail}


# ---------------------------------------------------------------------------
# CONTINUOUS RECHECK (permanent regression probe)
# ---------------------------------------------------------------------------


def _catalog_read(adapter_id: str) -> tuple[str | None, str | None]:
    """Read-only catalog contract: member present, 57-adapter count invariant,
    target captured for the bound-root check.  Returns
    ``(defect_description | None, target | None)``."""
    catalog_path = Path(__file__).resolve().parents[2] / _CATALOG_REL
    try:
        data = json.loads(_read_text(catalog_path))
        adapters = data.get("adapters")
        if not isinstance(adapters, dict):
            return f"catalog unreadable or malformed: {catalog_path}", None
        total = len(adapters)
        if total != _CATALOG_TOTAL_INVARIANT:
            return (
                f"catalog count invariant broken: {total} != {_CATALOG_TOTAL_INVARIANT}",
                None,
            )
        entry = adapters.get(adapter_id)
        if entry is None:
            return f"{adapter_id} missing from catalogs/adapters.json", None
        target = entry.get("target") if isinstance(entry, dict) else None
        return None, str(target) if target else None
    except (OSError, json.JSONDecodeError) as exc:
        return f"catalog check failed ({type(exc).__name__}: {exc})", None


def health(adapter_id: str, root: Any) -> dict[str, Any]:
    """Permanent per-member regression probe.

    ``regression: True`` means the Live-Means-Live contract is violated right
    now: dormant (installed but never activated), partial (block without
    module), stale (artefacts without a detected host), malformed markers, an
    unverifiable ``unknown`` host carrying artefacts, a missing project target
    on a bound Cosmos root, or a broken catalog/family contract.  An absent
    host with no artefacts is healthy — absence is a supported state.
    """
    try:
        _require(adapter_id)
    except KeyError as exc:
        return {"regression": True, "detail": str(exc)}

    catalog_defect, target = _catalog_read(adapter_id)
    if catalog_defect:
        return {"regression": True, "detail": catalog_defect}

    detection = detect(adapter_id, root)
    config_dirs, _ = _nvim_dirs()

    malformed: str | None = None
    starts = ends = 0
    for path, lang in _entry_candidates(config_dirs):
        text = _read_text(path)
        start, end = _marker_lines(adapter_id, lang)
        s_count, e_count = text.count(start), text.count(end)
        starts += s_count
        ends += e_count
        if (s_count or e_count) and text.find(end) < text.find(start):
            malformed = f"malformed markers in {path.name} (incomplete or misordered pair)"
    module_paths = [c / _MODULE_REL for c in config_dirs]
    module_present = any(
        p.exists() and _MODULE_MARKER in _read_text(p) for p in module_paths
    )
    block_present = starts > 0 or ends > 0

    status = detection["status"]
    # The managed lua module is shared family infrastructure and is inert
    # without a registration block; per-adapter evidence is the block itself.
    if status == "unknown":
        if block_present:
            return {
                "regression": True,
                "detail": "unknown host carries an activation block; liveness unverifiable",
            }
        return {"regression": False, "detail": "unknown host; nothing claimed live"}
    if status == "absent":
        if block_present:
            return {
                "regression": True,
                "detail": "activation block without a detected host (stale after host removal)",
            }
        return {
            "regression": False,
            "detail": "absent; no activation expected (supported target)",
        }

    # status == installed
    if malformed or starts != ends or starts > 1:
        return {
            "regression": True,
            "detail": malformed
            or f"managed markers malformed (START={starts}, END={ends})",
        }
    if not block_present:
        return {"regression": True, "detail": "installed but not activated (dormant)"}
    if not module_present:
        return {
            "regression": True,
            "detail": "activation block present but managed module missing (partial)",
        }
    manifest = Path(root) / _MANIFEST_NAME
    if manifest.is_file() and target:
        if not (Path(root) / target).is_file():
            return {
                "regression": True,
                "detail": f"bound root but project target {target} missing (partial)",
            }
    return {
        "regression": False,
        "detail": "installed, activated and internally consistent (host probe separate)",
    }


__all__ = [
    "FAMILY",
    "ADAPTERS",
    "PLAN",
    "LIFECYCLE_EVENTS",
    "detect",
    "activate",
    "bind",
    "probe",
    "lifecycle",
    "health",
]
