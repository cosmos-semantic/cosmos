"""Redirect repository-root-coupled writers into a temporary root (W1a.05).

Several production modules compute their durable-state location from
``Path(__file__)`` (``<repo>/.cosmos/...``) either as a module constant read at
call time or as a function default bound at definition time. A test that
exercises them without redirection writes into the operator's real World.

``isolate_world(test_case, root)`` patches every known writer for the
duration of one test (all patches are undone through ``addCleanup``):

* ``COSMOS_STUDIO_EFFECT_LOG`` -> ``<root>/.cosmos/studio/effect-log.jsonl``
  (Studio effect log, also used by the blocker gate) and the in-memory chain
  state is reset before and after;
* module constants read at call time (remediation log, certification ledger,
  qualification summary, MCP server root);
* function defaults bound at definition time (qualification report writers),
  patched through ``__defaults__``;
* optionally the process working directory, for writers that resolve
  ``Path.cwd()`` (``chdir=True``).

Only modules that are already importable are patched; the helper never adds
new production behaviour. Add new writers here rather than in individual
tests so one list documents every repository-coupled write path.
"""
from __future__ import annotations

import importlib
import os
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

# (module, attribute, path relative to the temporary root)
_MODULE_CONSTANTS: tuple[tuple[str, str, str], ...] = (
    ("tools.cosmos_remediation", "DEFAULT_REMEDIATION_LOG", ".cosmos/remediations/log.jsonl"),
    ("tools.cosmos_certification", "DEFAULT_LEDGER_PATH", ".cosmos/certifications/ledger.jsonl"),
    ("tools.cosmos_qualification", "DEFAULT_QUALIFICATION_SUMMARY_PATH",
     ".cosmos/qualification/T6.x-internal-qualification-summary.json"),
    ("tools.cosmos_synthetic_pilot", "DEFAULT_PILOT_REPORT_PATH",
     ".cosmos/qualification/T6.3-synthetic-pilot-qualification.json"),
    ("tools.cosmos_staging_qualification", "DEFAULT_STAGING_REPORT_PATH",
     ".cosmos/qualification/T6.3-staging-slo-qualification.json"),
    ("tools.sign_release_archive", "DEFAULT_SIGNING_REPORT_PATH",
     ".cosmos/qualification/T6.4-release-signing-qualification.json"),
    ("tools.cosmos_security_qualification", "DEFAULT_SECURITY_REPORT_PATH",
     ".cosmos/qualification/T6.1-security-qualification.json"),
    ("tools.cosmos_security_qualification", "DEFAULT_HANDOFF_PATH",
     ".cosmos/qualification/T6.2-security-handoff-package.json"),
    ("tools.cosmos_defensibility_qualification", "DEFAULT_DEFENSIBILITY_PACKAGE_PATH",
     ".cosmos/qualification/T7.1-enterprise-defensibility-package.json"),
)

# (module, function, path relative to the temporary root) — the function's
# single path default is replaced through ``__defaults__``.
_FUNCTION_DEFAULTS: tuple[tuple[str, str, str], ...] = (
    ("tools.cosmos_qualification", "write_qualification_report",
     ".cosmos/qualification/T6.x-internal-qualification-summary.json"),
    ("tools.cosmos_synthetic_pilot", "write_pilot_report",
     ".cosmos/qualification/T6.3-synthetic-pilot-qualification.json"),
    ("tools.cosmos_staging_qualification", "write_staging_report",
     ".cosmos/qualification/T6.3-staging-slo-qualification.json"),
    ("tools.sign_release_archive", "write_signing_report",
     ".cosmos/qualification/T6.4-release-signing-qualification.json"),
    ("tools.cosmos_security_qualification", "write_security_report",
     ".cosmos/qualification/T6.1-security-qualification.json"),
    ("tools.cosmos_security_qualification", "write_security_handoff_package",
     ".cosmos/qualification/T6.2-security-handoff-package.json"),
    ("tools.cosmos_defensibility_qualification", "write_defensibility_package",
     ".cosmos/qualification/T7.1-enterprise-defensibility-package.json"),
)


def _import_optional(name: str) -> Any | None:
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


def _start(test_case: unittest.TestCase, patcher: Any) -> None:
    patcher.start()
    test_case.addCleanup(patcher.stop)


def replace_defaults(test_case: unittest.TestCase, function: Any, defaults: tuple) -> None:
    """Swap ``function.__defaults__`` for one test and restore it on cleanup.

    ``mock.patch.object`` cannot be used here: ``__defaults__`` is not in the
    function's ``__dict__``, so on stop mock ``delattr``s it (which sets it to
    ``None``) instead of restoring the original tuple.
    """
    original = function.__defaults__
    function.__defaults__ = defaults
    test_case.addCleanup(setattr, function, "__defaults__", original)


def _reset_effect_log_chain() -> None:
    studio = _import_optional("tools.cosmos_effect_log")
    if studio is not None:
        studio._EFFECT_LOG_CHAIN_STATE["loaded"] = False


def isolate_world(test_case: unittest.TestCase, root: Path | str, *, chdir: bool = False) -> Path:
    """Redirect all known repository ``.cosmos`` writers into ``root``."""
    root = Path(root)
    cosmos = root / ".cosmos"
    cosmos.mkdir(parents=True, exist_ok=True)

    _start(test_case, mock.patch.dict(
        os.environ, {"COSMOS_STUDIO_EFFECT_LOG": str(cosmos / "studio" / "effect-log.jsonl")}
    ))
    _reset_effect_log_chain()
    test_case.addCleanup(_reset_effect_log_chain)

    mcp = _import_optional("tools.cosmos_mcp_server")
    if mcp is not None:
        _start(test_case, mock.patch.object(mcp, "_ROOT", root))

    for module_name, attribute, relative in _MODULE_CONSTANTS:
        module = _import_optional(module_name)
        if module is not None and hasattr(module, attribute):
            _start(test_case, mock.patch.object(module, attribute, root / relative))

    for module_name, function_name, relative in _FUNCTION_DEFAULTS:
        module = _import_optional(module_name)
        function = getattr(module, function_name, None) if module is not None else None
        defaults = getattr(function, "__defaults__", None)
        if not defaults:
            continue
        replaced = tuple(root / relative if isinstance(d, Path) else d for d in defaults)
        replace_defaults(test_case, function, replaced)

    if chdir:
        previous = os.getcwd()
        os.chdir(root)
        test_case.addCleanup(os.chdir, previous)
    return root
