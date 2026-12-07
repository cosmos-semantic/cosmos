"""W3.04 / LC1.23 — the Cosmos background-process lifecycle contract.

    COSMOS BACKGROUND MEANS WINDOWLESS.

Any process Cosmos starts autonomously or asynchronously on Windows must run
without a visible console: no console creation, no taskbar presence, no focus
activation, no foreground activation, no transient flash. That holds
*recursively*, for every Cosmos-owned descendant — ``python.exe``,
``pythonw.exe``, ``cmd.exe``, ``powershell.exe``, ``git.exe``, ``node.exe``,
``pnpm``, watcher and daemon children, health probes, serving refreshes and
World refreshes.

Why recursion is the whole problem: a root spawned ``DETACHED_PROCESS`` has no
console, so when it later runs ``git`` through a plain ``subprocess.run`` the
console-subsystem child inherits *nothing* and Windows allocates a **new
console for it** — a real window. Hiding only the root therefore does not fix
anything; every spawn in the chain has to carry the policy.

Ownership, not executable name, is the distinction. A terminal, Studio window,
Observatory UI/browser or an explicitly invoked actor CLI is user foreground and
stays visible. This module never decides that for the caller: it applies the
background policy only when asked (``background=True``) or when the process is
already inside a marked background context (the inherited default, which is what
contains descendants).

Canonical Win32 relationships (correcting an earlier, wrong statement in this
module's own docs, which claimed the pairing was rejected outright):

* ``CREATE_NO_WINDOW`` is **ignored** when combined with ``DETACHED_PROCESS`` or
  ``CREATE_NEW_CONSOLE``. It does not fail the call — it simply has no effect.
* ``DETACHED_PROCESS`` **cannot** be combined with ``CREATE_NEW_CONSOLE``; that
  pairing is genuinely invalid and ``CreateProcess`` fails with
  ``ERROR_INVALID_PARAMETER``.

This module therefore still picks exactly one console-suppression mode per
launch and never emits a redundant pair: relying on a flag that is documented to
be *ignored* in a given combination is not suppression, it is a comment. The
invariant depends on the chosen flag actually taking effect, not on the call
succeeding. ``CREATE_NEW_CONSOLE`` is never used.

``BACKGROUND_ENV_MARKER`` propagates the execution context to descendants. It
is a *lifecycle hint only*: it grants no authority, carries no credential and is
never consulted for any trust decision.
"""

from __future__ import annotations

import os
from tools import cosmos_proc as subprocess
from collections.abc import Mapping, MutableMapping
from typing import Any

POLICY_VERSION = "cosmos.background-windowless/1"

# Win32 process-creation flags (declared here so the contract is testable on
# any platform, including CI boxes that never execute these paths).
CREATE_NEW_CONSOLE = 0x00000010  # never used by Cosmos background launches
CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008
CREATE_NO_WINDOW = 0x08000000

# STARTUPINFO / ShowWindow state for shells and wrappers (cmd.exe, powershell).
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0
STARTF_USESTDHANDLES = 0x00000100

BACKGROUND_ENV_MARKER = "COSMOS_BACKGROUND_EXECUTION"
BACKGROUND_ENV_VALUE = "1"

#: Modes the resolver can return.
BACKGROUND = "background-windowless"
FOREGROUND = "foreground-visible"

_IS_WINDOWS = os.name == "nt"


def is_windows() -> bool:
    return _IS_WINDOWS


def is_background_context(env: Mapping[str, str] | None = None) -> bool:
    """True when this process is already executing as Cosmos background work."""
    source = os.environ if env is None else env
    return str(source.get(BACKGROUND_ENV_MARKER, "")) == BACKGROUND_ENV_VALUE


def background_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of ``base`` (default ``os.environ``) marked as background.

    Passing the result as ``env=`` to a child makes every descendant spawned
    through :func:`spawn_kwargs` windowless by default, without any call site
    having to remember to ask.
    """
    env = dict(os.environ if base is None else base)
    env[BACKGROUND_ENV_MARKER] = BACKGROUND_ENV_VALUE
    return env


def resolve_policy(
    explicit: bool | None = None, env: Mapping[str, str] | None = None
) -> str:
    """Decide the lifecycle policy for one spawn.

    ``explicit=True``/``False`` always wins (the caller knows whether it is
    launching background work or a user-visible surface). ``None`` inherits the
    current execution context, which is what contains descendants.
    """
    if explicit is not None:
        return BACKGROUND if explicit else FOREGROUND
    return BACKGROUND if is_background_context(env) else FOREGROUND


def hidden_startupinfo() -> Any:
    """A ``STARTUPINFO`` that hides the window of a shell/wrapper child.

    Needed for ``shell=True`` intermediaries (``cmd.exe`` resolving ``pnpm``,
    for instance): ``CREATE_NO_WINDOW`` already keeps them headless, and
    ``SW_HIDE`` guarantees no transient flash on any host that ignores it.
    Returns ``None`` off Windows so POSIX launches are untouched.
    """
    if not _IS_WINDOWS:  # pragma: no cover - POSIX keeps normal semantics
        return None
    info = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
    info.dwFlags |= STARTF_USESHOWWINDOW | STARTF_USESTDHANDLES
    info.wShowWindow = SW_HIDE
    return info


def windowless_flags(*, detached: bool = False) -> int:
    """Creation flags that guarantee no visible console, on Windows only.

    ``detached=True`` (long-lived daemon roots) uses
    ``DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP``; ``detached=False``
    (descendants of those daemons) uses ``CREATE_NO_WINDOW``. Both are
    console-free; the two are never combined, because CREATE_NO_WINDOW is ignored
    in the presence of DETACHED_PROCESS and relying on an ignored flag is not
    suppression.
    """
    if not _IS_WINDOWS:
        return 0
    if detached:
        return DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    return CREATE_NO_WINDOW


def spawn_kwargs(
    *,
    background: bool | None = None,
    detached: bool = False,
    env: Mapping[str, str] | None = None,
    mark_env: bool = True,
    shell: bool = False,
) -> dict[str, Any]:
    """Build the ``Popen``/``run`` kwargs implementing the contract.

    Foreground policy returns ``{}``: the child simply inherits the caller's
    console, which is exactly what a user-visible surface needs. Background
    policy adds no-window flags, a hidden ``STARTUPINFO`` for shells/wrappers,
    and the background marker in the child environment.

    ``env`` is the caller's *base* environment; it is copied and marked, never
    mutated. Pass ``mark_env=False`` when the caller supplies the environment
    itself (already marked, or intentionally absent). Do not pass ``env=`` to
    ``Popen`` alongside these kwargs — supply it here instead, so the marker
    cannot be dropped by accident.
    """
    policy = resolve_policy(background)
    if policy is FOREGROUND or not _IS_WINDOWS:
        return {}
    kwargs: dict[str, Any] = {"creationflags": windowless_flags(detached=detached)}
    if shell or not detached:
        startupinfo = hidden_startupinfo()
        if startupinfo is not None:
            kwargs["startupinfo"] = startupinfo
    if mark_env:
        kwargs["env"] = background_env(env)
    return kwargs


def merge(
    target: MutableMapping[str, Any], **kwargs: Any
) -> MutableMapping[str, Any]:
    """Apply :func:`spawn_kwargs` output into an existing kwargs mapping."""
    target.update(spawn_kwargs(**kwargs))
    return target


def describe() -> dict[str, Any]:
    """Machine-readable statement of the live policy (for evidence/tests)."""
    return {
        "policy_version": POLICY_VERSION,
        "invariant": "COSMOS BACKGROUND MEANS WINDOWLESS",
        "platform": os.name,
        "in_background_context": is_background_context(),
        "background_flags": windowless_flags(detached=False),
        "detached_flags": windowless_flags(detached=True),
        "create_no_window": CREATE_NO_WINDOW,
        "detached_process": DETACHED_PROCESS,
        "create_new_process_group": CREATE_NEW_PROCESS_GROUP,
        "uses_create_new_console": False,
        "background_env_marker": BACKGROUND_ENV_MARKER,
        "marker_is_authority": False,
        "containment_installed": _CONTAINMENT[0],
    }


_CONTAINMENT = [False]
_ORIGINAL_POPEN_INIT: Any = None


def enforce_containment() -> bool:
    """Install the process-local descendant guarantee, returning whether it applied.

    Explicit per-call-site :func:`spawn_kwargs` covers the paths Cosmos knows
    about. This covers the ones nobody remembered: any module inside a Cosmos
    background tree — a gate, a probe helper, a future script — that spawns a
    console-subsystem child through plain ``subprocess`` would otherwise get a
    freshly allocated console and flash a window.

    It is deliberately narrow. Every *autonomous entry point* calls it; a
    user-launched process never does, so its terminals, Studio, Observatory UI
    and actor CLIs keep their consoles. It never overrides an explicit
    ``creationflags`` the caller chose, and it is idempotent.
    """
    if not _IS_WINDOWS or _CONTAINMENT[0] or not is_background_context():
        return False
    global _ORIGINAL_POPEN_INIT
    _ORIGINAL_POPEN_INIT = subprocess.Popen.__init__

    def _contained(self: Any, *args: Any, **kwargs: Any) -> None:
        if not kwargs.get("creationflags"):
            kwargs["creationflags"] = windowless_flags(detached=False)
        if kwargs.get("startupinfo") is None:
            startupinfo = hidden_startupinfo()
            if startupinfo is not None:
                kwargs["startupinfo"] = startupinfo
        kwargs["env"] = background_env(kwargs.get("env"))
        _ORIGINAL_POPEN_INIT(self, *args, **kwargs)

    _contained.__cosmos_contained__ = True  # type: ignore[attr-defined]
    subprocess.Popen.__init__ = _contained  # type: ignore[method-assign]
    _CONTAINMENT[0] = True
    return True


def uninstall_containment() -> bool:
    """Remove a containment wrapper installed by this process. Idempotent."""
    global _ORIGINAL_POPEN_INIT
    if not _CONTAINMENT[0] or _ORIGINAL_POPEN_INIT is None:
        return False
    subprocess.Popen.__init__ = _ORIGINAL_POPEN_INIT  # type: ignore[method-assign]
    _CONTAINMENT[0] = False
    _ORIGINAL_POPEN_INIT = None
    return True


def containment_installed() -> bool:
    return _CONTAINMENT[0]