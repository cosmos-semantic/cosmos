"""LC1.26 — adapter family: IDE/rules harnesses (16 members).

Contract (Launch-Convergence Master Plan, R4 amendment, LC1.26):

    DETECT -> INSTALL/REPAIR -> LIVE PROBE -> CONTINUOUS RECHECK

  * only *detected* environments activate — `unknown` never becomes supported;
  * IDE/extension/plugin hosts are **not** binary-only detection: every member
    declares app-install, extension-dir, marketplace-metadata and settings/config
    surfaces (binaries are supplementary evidence at most);
  * file existence is not consumption: ``probe()`` claims ``consumed=True`` only
    from an executed host-native echo surface, otherwise ``None`` with an
    honest per-member evidence gap;
  * activation is a safe idempotent merge (managed marker block, or key-merge
    for JSON targets) — never a destructive overwrite of foreign content;
  * ``deactivate()`` (uninstall/recovery), ``lifecycle()`` and ``health()``
    provide recovery, event handling and a permanent regression probe.

Seam consumed by the coordinator's central adapter integration. This module
only *reads* ``tools/cosmos_project_adapters.py`` and ``catalogs/adapters.json``
and never edits them; it writes no governance ledger and invokes no
certification.

Target resolution: ``catalogs/adapters.json`` (the read-only 57-member
registry) remains the family's *read-surface* target authority for
``deactivate()``/``probe()``/``bind()``/``health()``; ``health()`` still
surfaces the central/catalog divergence for ``cursor``/``windsurf`` as a note
for coordinator reconciliation. *Activation* (P0-02) is a forwarding wrapper
over the central canonical engine (``activate_adapter`` — the single
authoritative entrypoint): every doorway write executes through the central
BR-1/BR-2 primitives, and under D7b (EXPLICIT_P0_02_AUTHORIZED_DELTA) the
divergent catalog-target activation branch (``.cursorrules`` /
``.windsurfrules``) is retired — ``cursor``/``windsurf`` activate to the
central production target. JSON-style targets (``continue``) are key-merged
by this module's read-only ``_merge_json_payload`` predicate executed inside
the central BR-2 primitive.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from tools import cosmos_proc as subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FAMILY = "ide-rules"
ADAPTERS: list[str] = [
    "cursor",
    "cursor-rules",
    "windsurf",
    "windsurf-rules",
    "github-copilot",
    "zed",
    "roo-cline",
    "continue",
    "kiro",
    "kilo-code",
    "amazon-q",
    "antigravity",
    "antigravity-md",
    "cline",
    "trae",
    "void",
]

_REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = _REPO_ROOT / "catalogs" / "adapters.json"

# Fixture seam for *detection roots only*: when set, absolute system candidates
# (/Applications/..., /usr/...) are evaluated under this prefix so hermetic
# tests never read (or depend on) the real machine. It never changes what counts
# as evidence and never promotes unknown -> supported. Unset on real machines.
_DETECT_ROOT_ENV = "COSMOS_IDE_RULES_DETECT_ROOT"

_SKIP = object()  # signal not applicable on this platform (≠ unevaluable)


# ---------------------------------------------------------------------------
# Environment roots — read from the environment at call time so fixtures are
# hermetic; no implicit Path.home() fallback, so a cleared environment honestly
# yields "unknown" instead of silently probing the real profile.
# ---------------------------------------------------------------------------


def _roots() -> dict[str, str | None]:
    home = os.environ.get("HOME") or os.environ.get("USERPROFILE") or None
    local = os.environ.get("LOCALAPPDATA") or (f"{home}/AppData/Local" if home else None)
    appdata = os.environ.get("APPDATA") or (f"{home}/AppData/Roaming" if home else None)
    xdg = os.environ.get("XDG_CONFIG_HOME") or (f"{home}/.config" if home else None)
    system = os.environ.get(_DETECT_ROOT_ENV) or ""
    return {"home": home, "local": local, "appdata": appdata, "xdg": xdg,
            "system": system}


def _resolve(template: str) -> Path | None:
    """Expand a candidate template; None when a required root is unavailable."""
    roots = _roots()
    values: dict[str, str] = {}
    for key in set(re.findall(r"\{(\w+)\}", template)):
        value = roots.get(key)
        if value is None:
            return None
        values[key] = value
    return Path(template.format(**values))


def _win() -> tuple[str, ...]:
    return ("win32",)


def _posix() -> tuple[str, ...]:
    return ("darwin", "linux")


def _any() -> tuple[str, ...]:
    return ("win32", "darwin", "linux")


# ---------------------------------------------------------------------------
# Detection surfaces (declarative, per member)
#
# kind: app | settings | user_dir | binary | vscode_extension | global_storage
# strength: strong -> hit means installed; weak -> hit alone means *unknown*
#           (uninstall residue is not proof of an install).
# ---------------------------------------------------------------------------

_VSCODE_EXT_ROOTS = (
    "{home}/.vscode/extensions",
    "{home}/.vscode-insiders/extensions",
    "{home}/.vscodium/extensions",
)

_GLOBAL_STORAGE_ROOTS = (
    "{appdata}/Code/User/globalStorage",
    "{appdata}/Code - Insiders/User/globalStorage",
    "{appdata}/Cursor/User/globalStorage",
    "{home}/Library/Application Support/Code/User/globalStorage",
    "{home}/Library/Application Support/Cursor/User/globalStorage",
    "{xdg}/Code/User/globalStorage",
    "{xdg}/Cursor/User/globalStorage",
)


def _path(kind: str, label: str, template: str, platforms: tuple[str, ...],
          strength: str = "strong") -> dict[str, Any]:
    return {"kind": kind, "label": label, "template": template,
            "platforms": platforms, "strength": strength}


def _binary(name: str) -> dict[str, Any]:
    return {"kind": "binary", "label": f"binary:{name}", "name": name,
            "platforms": _any(), "strength": "strong"}


def _extension(label: str, pattern: str) -> dict[str, Any]:
    return {"kind": "vscode_extension", "label": label, "pattern": pattern,
            "roots": _VSCODE_EXT_ROOTS, "platforms": _any(), "strength": "strong"}


def _storage(label: str, pattern: str) -> dict[str, Any]:
    return {"kind": "global_storage", "label": label, "pattern": pattern,
            "roots": _GLOBAL_STORAGE_ROOTS, "platforms": _any(), "strength": "weak"}


def _cursor_surfaces() -> list[dict[str, Any]]:
    return [
        _path("app", "app:cursor-exe", "{local}/Programs/cursor/Cursor.exe", _win()),
        _path("app", "app:cursor-app", "{system}/Applications/Cursor.app", ("darwin",)),
        _path("app", "app:cursor-linux", "{system}/usr/bin/cursor", ("linux",)),
        _path("settings", "settings:cursor-win",
              "{appdata}/Cursor/User/settings.json", _win()),
        _path("settings", "settings:cursor-mac",
              "{home}/Library/Application Support/Cursor/User/settings.json", ("darwin",)),
        _path("settings", "settings:cursor-linux",
              "{xdg}/Cursor/User/settings.json", ("linux",)),
        _path("user_dir", "user-dir:.cursor", "{home}/.cursor", _any()),
        _path("settings", "residue:cursor-win-roaming", "{appdata}/Cursor", _win(),
              strength="weak"),
        _path("settings", "residue:cursor-mac-support",
              "{home}/Library/Application Support/Cursor", ("darwin",),
              strength="weak"),
        _binary("cursor"),
    ]


def _windsurf_surfaces() -> list[dict[str, Any]]:
    return [
        _path("app", "app:windsurf-exe", "{local}/Programs/Windsurf/Windsurf.exe", _win()),
        _path("app", "app:windsurf-app", "{system}/Applications/Windsurf.app", ("darwin",)),
        _path("app", "app:windsurf-linux", "{system}/usr/bin/windsurf", ("linux",)),
        _path("settings", "settings:windsurf-win",
              "{appdata}/Windsurf/User/settings.json", _win()),
        _path("settings", "settings:windsurf-mac",
              "{home}/Library/Application Support/Windsurf/User/settings.json", ("darwin",)),
        _path("settings", "settings:windsurf-linux",
              "{xdg}/Windsurf/User/settings.json", ("linux",)),
        _path("user_dir", "user-dir:.windsurf", "{home}/.windsurf", _any()),
        _path("settings", "residue:windsurf-win-roaming", "{appdata}/Windsurf", _win(),
              strength="weak"),
        _path("settings", "residue:windsurf-mac-support",
              "{home}/Library/Application Support/Windsurf", ("darwin",),
              strength="weak"),
        _binary("windsurf"),
    ]


def _zed_surfaces() -> list[dict[str, Any]]:
    return [
        _path("app", "app:zed-exe", "{local}/Programs/Zed/zed.exe", _win()),
        _path("app", "app:zed-app", "{system}/Applications/Zed.app", ("darwin",)),
        _path("app", "app:zed-linux", "{system}/usr/bin/zed", ("linux",)),
        _path("settings", "settings:zed", "{xdg}/zed/settings.json", _posix()),
        _path("user_dir", "user-dir:config-zed", "{xdg}/zed", _any()),
        _binary("zed"),
    ]


def _antigravity_surfaces() -> list[dict[str, Any]]:
    return [
        _path("app", "app:antigravity-exe",
              "{local}/Programs/antigravity/Antigravity.exe", _win()),
        _path("app", "app:antigravity-ide-exe",
              "{local}/Programs/Antigravity IDE/Antigravity IDE.exe", _win()),
        _path("app", "app:antigravity-app",
              "{system}/Applications/Antigravity.app", ("darwin",)),
        _path("app", "app:antigravity-linux", "{system}/usr/bin/antigravity", ("linux",)),
        _path("settings", "settings:antigravity-win", "{appdata}/Antigravity", _win()),
        _path("settings", "settings:antigravity-mac",
              "{home}/Library/Application Support/Antigravity", ("darwin",)),
        _path("user_dir", "user-dir:.antigravity", "{home}/.antigravity", _any()),
        _binary("antigravity"),
    ]


_SURFACE_TABLE: dict[str, list[dict[str, Any]]] = {
    "cursor": _cursor_surfaces(),
    "cursor-rules": _cursor_surfaces(),
    "windsurf": _windsurf_surfaces(),
    "windsurf-rules": _windsurf_surfaces(),
    "github-copilot": [
        _extension("vscode-ext:github.copilot", "github.copilot"),
        _path("app", "app:copilot-cli-win",
              "{local}/Programs/GitHub Copilot", _win()),
        _path("settings", "settings:copilot-mac",
              "{home}/Library/Application Support/GitHub Copilot", ("darwin",)),
        _storage("globalStorage:github.copilot-chat", "github.copilot-chat"),
    ],
    "zed": _zed_surfaces(),
    "roo-cline": [
        _extension("vscode-ext:roo-cline", "roo-cline"),
        _storage("globalStorage:roo-cline", "roo-cline"),
    ],
    "continue": [
        _extension("vscode-ext:continue", "continue.continue"),
        _path("settings", "settings:continue-config", "{home}/.continue/config.json",
              _any()),
        _storage("globalStorage:continue", "continue.continue"),
    ],
    "kiro": [
        _path("app", "app:kiro-exe", "{local}/Programs/Kiro/Kiro.exe", _win()),
        _path("app", "app:kiro-app", "{system}/Applications/Kiro.app", ("darwin",)),
        _path("app", "app:kiro-linux", "{system}/usr/bin/kiro", ("linux",)),
        _path("settings", "settings:kiro-win", "{appdata}/Kiro/User/settings.json", _win()),
        _path("settings", "settings:kiro-mac",
              "{home}/Library/Application Support/Kiro/User/settings.json", ("darwin",)),
        _path("settings", "settings:kiro-linux",
              "{xdg}/Kiro/User/settings.json", ("linux",)),
        _path("user_dir", "user-dir:.kiro", "{home}/.kiro", _any()),
    ],
    "kilo-code": [
        _extension("vscode-ext:kilo-code", "kilo-code"),
        _storage("globalStorage:kilo-code", "kilo-code"),
    ],
    "amazon-q": [
        _extension("vscode-ext:amazon-q", "amazon-q"),
        _path("settings", "settings:amazon-q-cli", "{home}/.aws/amazonq", _any()),
        _path("settings", "settings:amazon-q-legacy", "{home}/.amazonq", _any()),
        _storage("globalStorage:amazon-q", "amazon-q"),
    ],
    "antigravity": _antigravity_surfaces(),
    "antigravity-md": _antigravity_surfaces(),
    "cline": [
        _extension("vscode-ext:cline", "claude-dev"),
        _path("user_dir", "user-dir:.cline", "{home}/.cline", _any()),
        _storage("globalStorage:cline", "claude-dev"),
    ],
    "trae": [
        _path("app", "app:trae-exe", "{local}/Programs/Trae/Trae.exe", _win()),
        _path("app", "app:trae-app", "{system}/Applications/Trae.app", ("darwin",)),
        _path("app", "app:trae-linux", "{system}/usr/bin/trae", ("linux",)),
        _path("settings", "settings:trae-win", "{appdata}/Trae", _win()),
        _path("settings", "settings:trae-mac",
              "{home}/Library/Application Support/Trae", ("darwin",)),
        _path("user_dir", "user-dir:.trae", "{home}/.trae", _any()),
        _binary("trae"),
    ],
    "void": [
        _path("app", "app:void-exe", "{local}/Programs/Void/Void.exe", _win()),
        _path("app", "app:void-app", "{system}/Applications/Void.app", ("darwin",)),
        _path("app", "app:void-linux", "{system}/usr/bin/void", ("linux",)),
        _path("settings", "settings:void-win", "{appdata}/Void", _win()),
        _path("settings", "settings:void-mac",
              "{home}/Library/Application Support/Void", ("darwin",)),
        _path("user_dir", "user-dir:.void", "{home}/.void", _any()),
        _binary("void"),
    ],
}

# Best real integration surface per member (the documented host-native load
# path). probe() reports it verbatim and only claims consumption from an
# *executed* host-native echo — none of these 16 hosts exposes a verified
# headless one today, hence the honest default gap instead of a fabricated pass.
_PROBE_SURFACE: dict[str, str] = {
    "cursor": ("Cursor reads .cursorrules (legacy) on every Composer/Agent "
               "request — no headless echo/validate CLI exists"),
    "cursor-rules": ("Cursor parses .cursor/rules/*.mdc YAML frontmatter "
                     "(alwaysApply) in-process per request — no headless "
                     "validation surface exists"),
    "windsurf": ("Windsurf reads .windsurfrules (legacy) on every Cascade "
                 "invocation — no headless echo/validate CLI exists"),
    "windsurf-rules": ("Windsurf loads .windsurf/rules/*.md on every Cascade "
                       "invocation — no headless validation surface exists"),
    "github-copilot": ("GitHub Copilot ingests .github/copilot-instructions.md "
                       "in the chat host per request — no local echo surface"),
    "zed": "Zed reads .rules as project context in-process — no headless CLI surface",
    "roo-cline": ("Roo Code extension loads .roo/rules/** per task inside the VS "
                  "Code extension host — no headless echo surface"),
    "continue": ("Continue parses .continuerc.json at startup (its own JSON load "
                 "path) — no headless echo of loaded content"),
    "kiro": "Kiro auto-loads .kiro/steering/*.md (inclusion: always) per session — no CLI",
    "kilo-code": ("Kilo Code extension reads .kilocode/rules/*.md per request inside "
                  "the VS Code extension host — no headless surface"),
    "amazon-q": ("Amazon Q Developer reads .amazonq/rules/*.md per chat/inline "
                 "request — no headless echo/validate surface"),
    "antigravity": ("Antigravity agent reads .antigravity/instructions.md per "
                    "invocation — no headless echo surface"),
    "antigravity-md": ("Antigravity agent reads workspace ANTIGRAVITY.md per "
                       "invocation — no headless echo surface"),
    "cline": ("Cline loads .clinerules at task start inside the VS Code extension "
              "host — no headless echo/validate surface"),
    "trae": "Trae reads .traerules per session — no headless echo surface",
    "void": "Void reads .voidrules as project context — no headless surface",
}

# Host-native echo commands (argv templates with {target}/{env_id}). None of
# the 16 members has a *verified* headless echo surface today, so production
# values are None — an honest gap, never a fabricated probe. Tests patch one
# member here to exercise the echo machinery end to end. Echo commands should
# write raw bytes to stdout (see probe(): output is decoded UTF-8/replace) so
# proof does not depend on the child's locale.
ECHO_COMMANDS: dict[str, list[str] | None] = {name: None for name in ADAPTERS}


# ---------------------------------------------------------------------------
# Catalog / central registry (read-only)
# ---------------------------------------------------------------------------


def _catalog() -> dict[str, Any]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def catalog_entry(adapter_id: str) -> dict[str, Any]:
    entry = _catalog()["adapters"].get(adapter_id)
    if entry is None:
        raise KeyError(f"{adapter_id!r} is not a member of {CATALOG_PATH.name}")
    return entry


def catalog_target(adapter_id: str) -> str:
    return catalog_entry(adapter_id)["target"]


def _central() -> Any:
    from tools import cosmos_project_adapters as central

    return central


def _central_target(adapter_id: str) -> str:
    return _central().get_adapter(adapter_id).target


# ---------------------------------------------------------------------------
# DETECT
# ---------------------------------------------------------------------------


def _platform_matches(platforms: tuple[str, ...]) -> bool:
    return sys.platform in platforms


def _eval_signal(sig: dict[str, Any]) -> Any:
    """-> bool | None (unevaluable) | _SKIP (not applicable on this platform)."""
    if not _platform_matches(sig["platforms"]):
        return _SKIP
    kind = sig["kind"]
    if kind == "binary":
        if "PATH" not in os.environ:
            return None
        return shutil.which(sig["name"]) is not None
    if kind in {"app", "settings", "user_dir"}:
        path = _resolve(sig["template"])
        if path is None:
            return None
        try:
            return path.exists()
        except OSError:
            return None
    if kind in {"vscode_extension", "global_storage"}:
        roots: list[Path] = []
        for template in sig["roots"]:
            resolved = _resolve(template)
            if resolved is not None:
                roots.append(resolved)
        for extra in (os.environ.get("VSCODE_EXTENSIONS") or "").split(os.pathsep):
            if extra.strip():
                roots.append(Path(extra.strip()))
        if not roots:
            return None
        pattern = sig["pattern"].lower()
        for root in roots:
            try:
                if not root.is_dir():
                    continue
                for entry in root.iterdir():
                    if pattern in entry.name.lower():
                        return True
                if kind == "vscode_extension":
                    meta = root / "extensions.json"
                    if meta.is_file():
                        try:
                            if pattern in meta.read_text(
                                    encoding="utf-8", errors="replace").lower():
                                return True
                        except OSError:
                            pass
            except OSError:
                continue
        return False  # roots were resolvable; none contains the extension
    raise ValueError(f"unknown signal kind: {kind!r}")  # pragma: no cover


def detect(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Tri-state host detection. status: installed | absent | unknown.

    ``root`` is accepted for seam symmetry; host detection is machine-level.
    """
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    signals = _SURFACE_TABLE[adapter_id]
    evaluated: list[dict[str, Any]] = []
    strong_hit = binary_hit = weak_hit = False
    deciding: str | None = None
    primary_seen = primary_unevaluable = False
    for sig in signals:
        result = _eval_signal(sig)
        if result is _SKIP:
            continue
        record: dict[str, Any] = {
            "label": sig["label"],
            "kind": sig["kind"],
            "strength": sig["strength"],
            "result": ("hit" if result is True
                       else "miss" if result is False else "unevaluable"),
        }
        if "template" in sig:
            resolved = _resolve(sig["template"])
            record["path"] = str(resolved) if resolved is not None else None
        evaluated.append(record)
        if result is None:
            if sig["kind"] != "binary":
                primary_unevaluable = True
            continue
        if sig["kind"] != "binary":
            primary_seen = True
        if result is True:
            if sig["kind"] == "binary":
                binary_hit = True
                deciding = deciding or sig["label"]
            elif sig["strength"] == "strong":
                strong_hit = True
                deciding = deciding or sig["label"]
            else:
                weak_hit = True
                deciding = deciding or sig["label"]
    evidence: dict[str, Any] = {
        "platform": sys.platform,
        "signals": evaluated,
        "detect_root": os.environ.get(_DETECT_ROOT_ENV) or None,
    }
    if strong_hit or binary_hit:
        return {"status": "installed", "method": f"surface-hit:{deciding}",
                "evidence": evidence}
    if weak_hit:
        evidence["gap"] = ("only residue-grade surfaces hit (globalStorage/"
                           "uninstall leftovers); install not confirmable — "
                           "unknown never becomes supported")
        return {"status": "unknown", "method": f"residue-only:{deciding}",
                "evidence": evidence}
    if primary_seen and not primary_unevaluable:
        return {"status": "absent",
                "method": f"surface-sweep:{len(evaluated)} surfaces, no hit",
                "evidence": evidence}
    evidence["gap"] = "primary detection surfaces could not be evaluated on this host"
    return {"status": "unknown", "method": "surfaces-unevaluable",
            "evidence": evidence}


def primary_surfaces(adapter_id: str) -> list[Path]:
    """Env-rooted, platform-applicable *strong* candidate paths — the fixture
    seam: tests create one of these to model an installed host. Never returns
    raw system paths ({system}/...) so fixtures stay hermetic."""
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    out: list[Path] = []
    for sig in _SURFACE_TABLE[adapter_id]:
        if sig.get("strength") != "strong":
            continue
        if not _platform_matches(sig["platforms"]):
            continue
        if "template" in sig:
            if "{system}" in sig["template"]:
                continue
            resolved = _resolve(sig["template"])
            if resolved is not None:
                out.append(resolved)
        elif sig["kind"] == "vscode_extension":
            for template in sig["roots"]:
                root = _resolve(template)
                if root is not None:
                    out.append(root / f"{sig['pattern']}-fixture-1.0.0")
                    break
    return out


# ---------------------------------------------------------------------------
# ACTIVATE / DEACTIVATE
# ---------------------------------------------------------------------------


def _manifest_env_id(root: Path) -> str | None:
    manifest = root / "cosmos.environment.json"
    if not manifest.is_file():
        return None
    try:
        return json.loads(manifest.read_text(encoding="utf-8")).get("environment_id")
    except (OSError, json.JSONDecodeError):
        return None


def _merge_json_payload(existing: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Key-merge our Continue payload into a foreign config: our providers are
    upserted by name, foreign providers/keys are preserved."""
    merged = dict(existing)
    for key in ("name", "version", "schema"):
        if key in payload and key not in existing:
            merged[key] = payload[key]
    foreign_providers = existing.get("contextProviders")
    providers: list[Any] = list(foreign_providers) if isinstance(foreign_providers, list) else []
    for provider in payload.get("contextProviders", []):
        name = provider.get("name") if isinstance(provider, dict) else None
        providers = [p for p in providers
                     if not (isinstance(p, dict) and p.get("name") == name)]
        providers.append(provider)
    merged["contextProviders"] = providers
    docs = list(existing.get("docs", []) if isinstance(existing.get("docs"), list) else [])
    for doc in payload.get("docs", []):
        if doc not in docs:
            docs.append(doc)
    if docs:
        merged["docs"] = docs
    return merged


def _strip_markers(text: str, start: str, end: str) -> str | None:
    """Remove every managed block; None when markers are incomplete (refuse)."""
    if text.count(start) != text.count(end):
        return None
    while start in text:
        head = text.index(start)
        try:
            tail = text.index(end, head) + len(end)
        except ValueError:
            return None  # end marker precedes start — refuse, manual repair
        prefix = text[:head].rstrip()
        suffix = text[tail:].lstrip()
        parts = [part for part in (prefix, suffix) if part]
        text = "\n\n".join(parts)
    return text


def _ours_json(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    providers = payload.get("contextProviders")
    if not isinstance(providers, list):
        return False
    return any(isinstance(p, dict) and str(p.get("name", "")).startswith("cosmos-")
               for p in providers)


def _failure_shape(adapter_id: str, root: Path, exc: BaseException,
                   before: bytes | None) -> dict[str, Any]:
    """Legacy failure projection for a refusal raised before the engine's
    planner ran (unbound world / non-Git root / unusable manifest) or for a
    failure escaping it — same ``detail`` strings and ``safe`` byte-truth as
    the legacy activation implementation."""
    target = _central().get_adapter(adapter_id).target
    target_path = root / target
    after = target_path.read_bytes() if target_path.is_file() else None
    if isinstance(exc, FileNotFoundError):
        detail = f"no Cosmos world in root, nothing written ({exc})"
    elif isinstance(exc, ValueError) and "Git repository" in str(exc):
        detail = f"root is not a git repository, nothing written ({exc})"
    elif isinstance(exc, ValueError):
        detail = f"refused unsafe merge, manual repair required: {exc}"
    else:
        detail = f"activation failed: {type(exc).__name__}: {exc}"
    return {"action": "noop",
            "native_paths": [target] if after is not None else [],
            "safe": before == after,
            "detail": detail}


def _project_canonical(canonical: dict[str, Any]) -> dict[str, Any]:
    """Project the canonical engine result to the legacy ide-rules shape
    ``{action, native_paths, safe, detail}`` — reproducing every legacy
    ``detail`` string exactly (absent / failure / success)."""
    det = canonical["detection"]
    code = canonical["reason_code"]
    if code == "host_not_detected":
        return {"action": "noop", "native_paths": [], "safe": True,
                "detail": f"host {det['status']} ({det['method']}); activation is "
                          "gated on detected environments only"}
    if code in ("refused", "activation_failed"):
        return {"action": "noop",
                "native_paths": canonical["native_paths"],
                "safe": canonical["safe"],
                "detail": canonical["reason"]}
    # success (installed / repaired / noop)
    return {"action": canonical["action"],
            "native_paths": canonical["native_paths"],
            "safe": canonical["safe"],
            "detail": f"host detected via {det['method']}; wrote "
                      f"{canonical['target_file']}"}


def activate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """P0-02 forwarding wrapper over the canonical activation engine.

    Delegates to ``tools.cosmos_project_adapters.activate_adapter`` (the single
    authoritative production activation entrypoint) and projects its canonical
    result to the legacy ``{action, native_paths, safe, detail}`` shape —
    reproducing every legacy detail string for parity.

    * absent/unknown -> legacy ``host <status> (<method>); activation is
      gated on detected environments only`` noop (no world load, no write).
    * installed BR-1/BR-2 -> doorway written through the central BR-1/BR-2
      primitives, classified installed/repaired/byte-stable-noop exactly as
      before; refused/failed activations project the legacy failure shape
      with byte-truth ``safe``.

    D7b (EXPLICIT_P0_02_AUTHORIZED_DELTA): the divergent catalog-target
    activation branch (``.cursorrules`` / ``.windsurfrules``) is retired —
    ``cursor``/``windsurf`` activate to the central production target.
    """
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    root = Path(root).resolve()
    adapter = _central().get_adapter(adapter_id)  # KeyError propagates
    target_path = root / adapter.target
    before = target_path.read_bytes() if target_path.is_file() else None
    try:
        canonical = _central().activate_adapter(adapter_id, root)
    except KeyError:
        raise  # member/registry contract errors are not activation refusals
    except Exception as exc:  # noqa: BLE001 — legacy never let a refusal escape
        return _failure_shape(adapter_id, root, exc, before)
    return _project_canonical(canonical)


def deactivate(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Uninstall/recovery: remove only Cosmos-managed content; foreign content
    survives; the file is removed only when nothing but our content remains."""
    root = Path(root).resolve()
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    target = catalog_target(adapter_id)
    path = root / target
    if not path.is_file():
        return {"action": "noop", "native_paths": [], "safe": True,
                "detail": "artifact absent, nothing to remove"}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return {"action": "noop", "native_paths": [target], "safe": False,
                "detail": f"unreadable artifact, refusing removal: {exc}"}
    if target.endswith(".json"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return {"action": "noop", "native_paths": [target], "safe": False,
                    "detail": "invalid JSON artifact, refusing removal (manual repair)"}
        if not _ours_json(payload):
            return {"action": "noop", "native_paths": [target], "safe": True,
                    "detail": "artifact is not Cosmos-owned, left untouched"}
        foreign_providers = [p for p in payload.get("contextProviders", [])
                             if not (isinstance(p, dict)
                                     and str(p.get("name", "")).startswith("cosmos-"))]
        docs = [d for d in payload.get("docs", [])
                if d not in ("@cosmos.environment.json", "@.cosmos/CURRENT.md")]
        residual = dict(payload)
        if foreign_providers:
            residual["contextProviders"] = foreign_providers
        else:
            residual.pop("contextProviders", None)
        if docs:
            residual["docs"] = docs
        else:
            residual.pop("docs", None)
        ours_values = {"name": "Cosmos", "version": "1.5",
                       "schema": "continue-config-v1"}
        foreign_only = {k: v for k, v in residual.items()
                        if not (k in ours_values and v == ours_values[k])}
        if not foreign_only:
            # Nothing remains but our own canonical metadata -> ours alone.
            path.unlink()
            return {"action": "removed", "native_paths": [target], "safe": True,
                    "detail": "removed Cosmos-owned config file"}
        path.write_text(json.dumps(residual, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
        return {"action": "removed", "native_paths": [target], "safe": True,
                "detail": "removed Cosmos keys, preserved foreign config"}
    adapter = _central().get_adapter(adapter_id)
    if adapter.start_marker not in text and adapter.end_marker not in text:
        return {"action": "noop", "native_paths": [target], "safe": True,
                "detail": "file carries no Cosmos block, left untouched"}
    stripped = _strip_markers(text, adapter.start_marker, adapter.end_marker)
    if stripped is None:
        return {"action": "noop", "native_paths": [target], "safe": False,
                "detail": "incomplete Cosmos markers, refusing removal (manual repair)"}
    if not stripped.strip():
        path.unlink()
        return {"action": "removed", "native_paths": [target], "safe": True,
                "detail": "removed Cosmos-owned file"}
    path.write_text(stripped if stripped.endswith("\n") else stripped + "\n",
                    encoding="utf-8")
    return {"action": "removed", "native_paths": [target], "safe": True,
            "detail": "stripped managed block, preserved foreign content"}


# ---------------------------------------------------------------------------
# BIND (read-only)
# ---------------------------------------------------------------------------


def _git(root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(root), *args],
                              capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def bind(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Read-only binding projection for this adapter's native surface."""
    root = Path(root).resolve()
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    target = catalog_target(adapter_id)
    manifest_path = root / "cosmos.environment.json"
    env_id = _manifest_env_id(root)
    head = _git(root, "rev-parse", "HEAD")
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    commit_msg = _git(root, "log", "-1", "--format=%B") or ""
    plan_match = re.search(r"^Plan:\s*(.+?)\s*$", commit_msg, re.MULTILINE)
    work_units = re.findall(r"^Work-Unit:\s*(.+?)\s*$", commit_msg, re.MULTILINE)

    try:
        from tools import cosmos_obligations as obl

        status = obl.status(root)
        obligations: dict[str, Any] = {
            "available": True,
            **{k: v for k, v in status.items()
               if k in ("total", "unresolved", "by_state", "ledger_in_sync")},
        }
    except Exception as exc:  # noqa: BLE001 — read-only, degrade visibly
        obligations = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    try:
        from tools import cosmos_obligations as obl

        wave = obl.derive_waves(root).get("active_wave")
    except Exception:  # noqa: BLE001
        wave = None

    decisions_dir = root / "governance" / "decisions"
    unattested: list[str] = []
    records = 0
    if decisions_dir.is_dir():
        for path in sorted(decisions_dir.glob("DEC-*.md")):
            records += 1
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not re.search(r"^\**Status:?\**:?\s*\**ATTESTED\b", text,
                             re.IGNORECASE | re.MULTILINE):
                unattested.append(path.name)

    artifact = root / target
    artifact_present = artifact.is_file()
    env_matches: bool | None = None
    if artifact_present and env_id:
        try:
            env_matches = env_id in artifact.read_text(encoding="utf-8",
                                                        errors="replace")
        except OSError:
            env_matches = None

    state_revision = None
    state_path = root / ".cosmos" / "project-state.json"
    if state_path.is_file():
        try:
            state_revision = json.loads(state_path.read_text(encoding="utf-8")).get("revision")
        except (OSError, json.JSONDecodeError):
            state_revision = None

    det = detect(adapter_id, root)
    binding = {
        "adapter": adapter_id,
        "family": FAMILY,
        "target": target,
        "detection": {"status": det["status"], "method": det["method"]},
        "world": {
            "environment_id": env_id,
            "manifest": str(manifest_path) if manifest_path.is_file() else None,
            "present": manifest_path.is_file(),
            "bound": bool(env_id and artifact_present and env_matches),
        },
        "repo": {"root": str(root), "branch": branch},
        "head": head,
        "plan": plan_match.group(1) if plan_match else None,
        "wave": wave,
        "work_unit": work_units,
        "obligations": obligations,
        "decisions": {"records": records, "unattested": unattested},
        "health": health(adapter_id, root),
        "freshness": {
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "world_stale": bool(head) and state_revision != head,
            "artifact_present": artifact_present,
            "artifact_env_matches": env_matches,
        },
    }
    bound = bool(env_id and artifact_present and env_matches)
    return {"bound": bound, "binding": binding}


# ---------------------------------------------------------------------------
# LIVE PROBE
# ---------------------------------------------------------------------------


def probe(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Consumption probe: consumed=True only from an executed host-native echo;
    structural file checks are prerequisites, explicitly not consumption."""
    root = Path(root).resolve()
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    target = catalog_target(adapter_id)
    surface = _PROBE_SURFACE[adapter_id]
    artifact = root / target
    det = detect(adapter_id, root)
    env_id = _manifest_env_id(root)
    evidence: dict[str, Any] = {
        "artifact": {"path": target, "present": artifact.is_file()},
        "host": {"status": det["status"], "method": det["method"]},
        "attempts": [],
        "gap": None,
    }
    if not artifact.is_file():
        evidence["gap"] = "artifact missing — nothing for a host to consume"
        return {"consumed": False, "surface": surface, "evidence": evidence}

    try:
        text = artifact.read_text(encoding="utf-8")
        evidence["artifact"]["readable"] = True
    except (OSError, UnicodeDecodeError) as exc:
        evidence["artifact"]["readable"] = False
        evidence["gap"] = f"artifact unreadable: {exc}"
        return {"consumed": None, "surface": surface, "evidence": evidence}
    if target.endswith(".json"):
        try:
            json.loads(text)
            evidence["artifact"]["valid_json"] = True
        except json.JSONDecodeError as exc:
            evidence["artifact"]["valid_json"] = False
            evidence["gap"] = (f"artifact fails the host's own JSON parse: {exc}")
            return {"consumed": False, "surface": surface, "evidence": evidence}
    else:
        adapter = _central().get_adapter(adapter_id)
        complete = ((adapter.start_marker in text) == (adapter.end_marker in text))
        evidence["artifact"]["markers_complete"] = complete
        if not complete:
            evidence["gap"] = "incomplete managed markers — host would see a broken block"
            return {"consumed": False, "surface": surface, "evidence": evidence}
    if env_id:
        evidence["artifact"]["env_matches"] = env_id in text

    if det["status"] == "absent":
        evidence["gap"] = "host not installed on this machine — no consumer exists"
        return {"consumed": False, "surface": surface, "evidence": evidence}
    if det["status"] == "unknown":
        evidence["gap"] = "host presence unknown (residue-only/unevaluable surfaces)"
        return {"consumed": None, "surface": surface, "evidence": evidence}

    command = ECHO_COMMANDS.get(adapter_id)
    if command:
        argv = [part.format(target=str(artifact), env_id=env_id or "")
                for part in command]
        attempt: dict[str, Any] = {"kind": "host_echo", "argv0": argv[0]}
        evidence["attempts"].append(attempt)
        try:
            # Bytes mode on purpose: host output is evidence, decoded as UTF-8
            # with replacement so a locale-limited child (POSIX C locale,
            # PYTHONIOENCODING=ascii) can never fake a failed proof.
            proc = subprocess.run(argv, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as exc:
            evidence["gap"] = f"host echo surface failed: {type(exc).__name__}: {exc}"
            return {"consumed": None, "surface": surface, "evidence": evidence}
        stdout = (proc.stdout or b"").decode("utf-8", errors="replace")
        attempt.update({"returncode": proc.returncode,
                        "stdout_head": stdout[:400]})
        token = env_id or target
        if proc.returncode == 0 and token and token in stdout:
            evidence["gap"] = None
            return {"consumed": True, "surface": surface, "evidence": evidence}
        evidence["gap"] = "host echo ran but did not echo this artifact's binding"
        return {"consumed": None, "surface": surface, "evidence": evidence}

    evidence["gap"] = (
        f"no executed host-native consumption surface: {surface}; structural "
        "validity above is a prerequisite, not proof of host loading"
    )
    return {"consumed": None, "surface": surface, "evidence": evidence}


# ---------------------------------------------------------------------------
# LIFECYCLE
# ---------------------------------------------------------------------------

_EVENTS = ("restart", "upgrade", "rebind", "host_installed", "host_removed")


def lifecycle(adapter_id: str, root: Path | str, event: str) -> dict[str, Any]:
    """Event handling: restart | upgrade | rebind | host_installed | host_removed."""
    if event not in _EVENTS:
        raise ValueError(f"unknown lifecycle event {event!r}; expected one of {_EVENTS}")
    root = Path(root).resolve()
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    det = detect(adapter_id, root)
    out: dict[str, Any] = {
        "event": event,
        "adapter": adapter_id,
        "family": FAMILY,
        "detect": {"status": det["status"], "method": det["method"]},
        "action": "noop",
        "detail": "",
        "safe": True,
    }
    if event == "host_removed":
        if det["status"] == "absent":
            result = deactivate(adapter_id, root)
            out["action"] = result["action"]
            out["detail"] = result["detail"]
            out["safe"] = result["safe"]
        else:
            out["detail"] = (f"host still {det['status']}; refusing to remove the "
                             "native artifact")
    elif event in {"restart", "upgrade"}:
        result = activate(adapter_id, root)
        probe_result = probe(adapter_id, root)
        out["action"] = result["action"]
        out["safe"] = result.get("safe", True)
        out["detail"] = (f"post-{event} recheck: activation {result['action']}; "
                         f"probe consumed={probe_result['consumed']}")
    elif event == "host_installed":
        if det["status"] == "installed":
            result = activate(adapter_id, root)
            out["action"] = result["action"]
            out["safe"] = result.get("safe", True)
            out["detail"] = result["detail"]
        else:
            out["detail"] = f"host {det['status']} after install event; not activating"
    else:  # rebind — refresh world/repo/HEAD content in an active artifact
        artifact = root / catalog_target(adapter_id)
        if artifact.is_file():
            result = activate(adapter_id, root)
            out["action"] = result["action"]
            out["safe"] = result.get("safe", True)
            out["detail"] = f"rebind refresh: {result['action']}"
        else:
            out["detail"] = "no artifact to rebind; run activate for a detected host"
    out["bound"] = bind(adapter_id, root)["bound"]
    return out


# ---------------------------------------------------------------------------
# HEALTH (permanent regression probe)
# ---------------------------------------------------------------------------


def health(adapter_id: str, root: Path | str) -> dict[str, Any]:
    """Permanent regression probe. regression=True only for breakage:
    registry drift, corrupt/stale/dormant artifacts."""
    root = Path(root).resolve()
    if adapter_id not in _SURFACE_TABLE:
        raise KeyError(f"unknown ide-rules member: {adapter_id!r}")
    issues: list[str] = []
    notes: list[str] = []
    target: str | None = None
    try:
        target = catalog_target(adapter_id)
    except KeyError:
        issues.append("member missing from catalogs/adapters.json")
    try:
        central_target = _central_target(adapter_id)
        if target is not None and central_target != target:
            notes.append(
                f"known central/catalog target divergence (coordinator "
                f"reconciliation): central writes {central_target!r}, catalog "
                f"declares {target!r}; activated on the catalog target"
            )
    except Exception as exc:  # noqa: BLE001 — registry drift must surface
        issues.append(f"central adapter registry unusable: {type(exc).__name__}: {exc}")

    det = detect(adapter_id, root)
    artifact = root / target if target else None
    if artifact is not None and artifact.is_file():
        try:
            text = artifact.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            issues.append(f"artifact unreadable: {exc}")
            text = None
        if text is not None:
            if target.endswith(".json"):
                try:
                    payload = json.loads(text)
                    if not _ours_json(payload):
                        issues.append("JSON artifact lost its Cosmos payload")
                except json.JSONDecodeError as exc:
                    issues.append(f"JSON artifact corrupt: {exc}")
            else:
                adapter = _central().get_adapter(adapter_id)
                has_start = adapter.start_marker in text
                has_end = adapter.end_marker in text
                if has_start != has_end:
                    issues.append("incomplete managed markers (broken block)")
                elif has_start:
                    env_id = _manifest_env_id(root)
                    if env_id and env_id not in text:
                        issues.append("artifact binding is stale (environment id mismatch)")
        if det["status"] == "absent":
            notes.append("artifact present while host is absent (kept for teammates)")
    else:
        if det["status"] == "installed":
            issues.append("host detected but artifact missing (dormant — run activate)")
        if det["status"] == "unknown":
            notes.append("host detection unknown; unknown never becomes supported")
    regression = bool(issues)
    state = ("artifact active" if artifact is not None and artifact.is_file()
             else "no artifact expected")
    detail = (f"host {det['status']}; {state}")
    if issues:
        detail += " | ISSUES: " + "; ".join(issues)
    if notes:
        detail += " | notes: " + "; ".join(notes)
    return {"regression": regression, "detail": detail}


__all__ = [
    "FAMILY",
    "ADAPTERS",
    "ECHO_COMMANDS",
    "activate",
    "bind",
    "catalog_entry",
    "catalog_target",
    "deactivate",
    "detect",
    "health",
    "lifecycle",
    "primary_surfaces",
    "probe",
]
