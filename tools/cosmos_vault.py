"""Cosmos Vault (F-009): the gate's approvals, holdout and override ledger sit where an AI session cannot write them, and a
weakening of the gate's rules is refused with a safer alternative. Trust-path code: changing it needs the owner's approval.

The boundary is an operating-system one, built from established mechanisms, not from custom plumbing:

* Windows: the UAC split token. An AI session runs non-elevated. Its token carries the Administrators SID as deny-only, so a
  file whose DACL allows write only to Administrators and SYSTEM, and whose owner is Administrators (with an OWNER RIGHTS
  entry that removes implicit owner rights), cannot be written, renamed, deleted, re-owned or re-ACLed by it. The trusted
  service is a *different* identity (``NT SERVICE\\CosmosGateVault``) that the installer names in each DACL; the agent
  identity and the service identity are never the same token, and neither is judged with the other's. The owner changes
  the files from an elevated prompt. The sealed roots sit under an OS-managed anchor — ``%ProgramData%\\Cosmos`` for the
  data, ``%ProgramFiles%\\Cosmos`` for the protected runtime — so no folder above them can be renamed by the user either.
* Linux: ordinary ownership. The vault is owned by root (folders 0755, files 0644); the gate service and the agents run as an
  unprivileged user, and the owner uses sudo.

``status`` asks the operating system itself (an access check for the agent identity — the filtered token of an agent
session, or the identity the trusted service declares — and on every folder above the vault) and reports ``absent``
(no vault installed: the rules stay tamper-evident only),
``sealed`` or ``broken`` (a vault exists but an agent session could change it: the gate refuses to merge anything until it is
repaired). Nothing here changes machine security settings; the install steps are the owner's, from an elevated prompt
(docs/operations/F-009-VAULT-INSTALL.md).

``detect_weakening`` is the tamper-proof weakening detector (H-06): it compares a live gate profile with the profile the owner
approved, which lives in the sealed approvals file, and names every weakening with a safer alternative. The gate calls it on
every profile it is asked to run (tools/cosmos_gate.profile_stage).

Known limits, recorded as failure items in docs/backlog.json: the gate's installed code and its logon launcher are still
writable by the same user (X-110), and the holdout cannot be hidden from an agent that runs as the same user as the gate
service (X-111). The vault makes the rules, the approvals and the holdout tamper-proof; it does not make them secret.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Optional

from tools import cosmos_gate_profile as profile_rules
from tools.cosmos_vault_service import SERVICE_NAME

APPROVALS = "approvals.json"
APPROVALS_LOCK = "approvals.lock"
PROFILE_KEY_PREFIX = "profile:"  # the key the gate's approve_profile writes for a repository's profile approval
HOLDOUT = Path("holdout") / "cases.json"
OVERRIDES = "overrides"
BASELINE = Path("baseline") / "accepted.json"
BASELINE_VERSION = "cosmos.vault.baseline/1"
STATES = ("absent", "sealed", "broken", "legacy")
TRUSTED_OWNERS_WINDOWS = ("S-1-5-32-544", "S-1-5-18", "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464")
# Administrators, SYSTEM and TrustedInstaller own the OS's own directories. The gate services own the records they
# write, so their real identities (derived from the service names, never a made-up SID) are trusted owners too.
INSTALL_DOC = "docs/operations/F-009-VAULT-INSTALL.md"


def trusted_owner_sids() -> tuple[str, ...]:
    """Owners whose objects the boundary accepts: Administrators, SYSTEM, TrustedInstaller, and both gate services
    (the protected service advances the accepted baseline, so it owns the records it writes)."""
    sids = list(TRUSTED_OWNERS_WINDOWS)
    if os.name == "nt":
        for name in (SERVICE_NAME, "cosmos-gate"):
            sid = _acl().service_sid(name)
            if sid and sid not in sids:
                sids.append(sid)
    return tuple(sids)


def _acl():
    from tools import cosmos_vault_acl as acl
    return acl


# --- where the vault is ---------------------------------------------------------------------------------------------

def default_home() -> Optional[Path]:
    """The vault folder, or None when this run has an explicit gate home (a test or a demo) and no explicit vault: those never
    see the machine's real vault. COSMOS_VAULT_HOME names a vault by hand (tests, demos, the owner's check)."""
    raw = os.environ.get("COSMOS_VAULT_HOME")
    if raw:
        return Path(raw)
    if os.environ.get("COSMOS_GATE_HOME"):
        return None
    if os.name == "nt":
        return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "Cosmos" / "vault"
    return Path("/var/lib/cosmos/vault")


def rules_home(gate_home: Path) -> Path:
    """Where the approvals, the holdout and the override ledger live: the vault when one is installed, else the gate home
    (the tamper-evident setup of today)."""
    home = default_home()
    return home if home is not None and home.exists() else gate_home


def holdout_cases_path(gate_home: Path, configured: Optional[str]) -> Path:
    """The holdout cases the gate reads. With a vault, always the vault's copy (the profile's cases_file keeps naming the old
    place, so the profile hash does not change); without one, the profile's cases_file."""
    root = rules_home(gate_home)
    if root != gate_home:
        return root / HOLDOUT
    return Path(configured) if configured else gate_home / HOLDOUT


# --- the boundary: ask the operating system what an agent session can do ----------------------------------------------

def _objects(root: Path, shallow: bool = False) -> list[Path]:
    """Every object below the root, or (shallow) the root and its first level: a protected root such as an interpreter or a
    runtime checkout holds thousands of files, and the first level is what an agent would replace first."""
    if shallow:
        return [root] + sorted(root.iterdir(), key=str)
    found = [root]
    if root.is_dir():
        def failed(error):
            raise error
        for directory, subdirectories, files in os.walk(root, followlinks=False, onerror=failed):
            found.extend(Path(directory) / name for name in [*subdirectories, *files])
    return sorted(found, key=lambda p: (len(p.parts), str(p)))


def _ancestors(root: Path, anchor: Optional[Path]) -> list[Path]:
    """Every folder above the vault up to the drive root, stopping at the anchor (which is not judged) when one is named."""
    found: list[Path] = []
    parent = root.parent
    while True:
        if anchor is not None and parent == anchor:
            break
        found.append(parent)
        if parent == parent.parent:
            break
        parent = parent.parent
    return found


def _is_vanished_child(exc: OSError, path: Path, root: Path, transient_children: bool) -> bool:
    return bool(
        transient_children and path != root and (
            isinstance(exc, FileNotFoundError) or getattr(exc, "winerror", None) in (2, 3)
        )
    )


def _windows_boundary(root: Path, trusted_owners: tuple[str, ...], anchor: Optional[Path],
                      shallow: bool = False, agent_sid: Optional[str] = None,
                      transient_children: bool = False) -> dict[str, Any]:
    acl = _acl()
    findings: list[str] = []
    agent_sid = agent_sid or agent_identity()
    service_sid = service_identity()
    unjudged: list[str] = []
    change = sum(acl.MODIFY_RIGHTS.values())
    objects = _objects(root, shallow)
    checked = 0
    live_objects: list[Path] = []
    for path in objects:
        try:
            is_dir = path.is_dir()
            # the agent identity and the service identity are never the same token: the service's own access is never
            # reported as an agent's, and an agent's denial is never read off a service token
            mask, why = agent_mask(path, agent_sid)
            owner = acl.owner_sid(path)
            service_readable = acl.service_can_read(path, service_sid, owner) if service_sid else bool(mask & acl.FILE_READ_DATA)
        except OSError as exc:
            if _is_vanished_child(exc, path, root, transient_children):
                continue  # a live service scratch dir finished and removed this transient job folder mid-scan
            raise
        live_objects.append(path)
        checked += 1
        if why and not unjudged:
            unjudged.append(why)
        rights = dict(acl.MODIFY_RIGHTS)
        if is_dir:
            rights.update(acl.DIR_RIGHTS)
        can = [name for name, bit in rights.items() if mask & bit]
        if can:
            findings.append(f"{path}: an agent session (the filtered, non-elevated token) may {', '.join(can)}")
        if not service_readable:
            if service_sid:
                findings.append(f"{path}: the trusted service ({service_sid}) cannot read it")
            else:
                findings.append(f"{path}: this session cannot read it")
        if owner not in trusted_owners:
            findings.append(f"{path}: owned by {owner}, not Administrators, SYSTEM or the trusted service (an owner can "
                            "always re-ACL a file unless the DACL says otherwise; the vault must be created by an "
                            "elevated administrator)")
    # nothing above the vault may let the agent rename or delete the vault, or take over the folder that holds it
    for parent in _ancestors(root, anchor):
        mask, why = agent_mask(parent, agent_sid)
        if why and why not in unjudged:
            unjudged.append(why)
        lost = [name for name, bit in (("delete it", acl.DELETE), ("change its DACL", acl.WRITE_DAC),
                                       ("take ownership", acl.WRITE_OWNER), ("delete a child", acl.FILE_DELETE_CHILD))
                if mask & bit]
        if lost:
            findings.append(f"{parent}: above the vault, an agent session may {', '.join(lost)} (it could replace the "
                            "vault with its own folder)")
    owner_view = None
    full = acl.full_token()
    if full is not None:
        try:
            view = True
            for p in live_objects:
                try:
                    if acl.granted(p, full) & change != change:
                        view = False
                        break
                except OSError as exc:
                    if _is_vanished_child(exc, p, root, transient_children):
                        continue
                    raise
            owner_view = view
        finally:
            acl.close(full)
    return {"ok": not findings and not unjudged, "findings": findings, "checked": checked,
            "agent_token": f"agent identity {agent_sid}" if agent_sid else "UAC filtered token",
            "unjudged": unjudged, "owner_can_change_with_elevated_token": owner_view}


def _posix_principal(declaration: Optional[str]) -> tuple[int, set[int]]:
    import pwd
    account = pwd.getpwuid(int(declaration)) if declaration and str(declaration).isdigit() else (
        pwd.getpwnam(declaration) if declaration else pwd.getpwuid(os.geteuid()))
    return account.pw_uid, set(os.getgrouplist(account.pw_name, account.pw_gid))


def _posix_permissions(info: os.stat_result, principal: tuple[int, set[int]]) -> int:
    uid, groups = principal
    if uid == 0:
        return 7
    return (info.st_mode >> (6 if info.st_uid == uid else 3 if info.st_gid in groups else 0)) & 7


def _posix_boundary(root: Path, anchor: Optional[Path], shallow: bool = False,
                    transient_children: bool = False) -> dict[str, Any]:
    findings: list[str] = []
    if os.geteuid() == 0:
        return {"ok": False, "checked": 0, "agent_token": "root",
                "findings": ["running as root: root can always write, so the boundary cannot be judged from here; "
                             "run as the gate's unprivileged user"],
                "owner_can_change_with_elevated_token": None}
    checked = 0
    agent = _posix_principal(agent_identity())
    service = _posix_principal(service_identity())
    for path in _objects(root, shallow):
        try:
            info = path.stat()
        except OSError as exc:
            if transient_children and path != root and isinstance(exc, FileNotFoundError):
                continue
            raise
        checked += 1
        if info.st_uid == agent[0] or _posix_permissions(info, agent) & 2:
            findings.append(f"{path}: the declared agent may modify it")
        if not _posix_permissions(info, service) & 4:
            findings.append(f"{path}: the gate service cannot read it")
    for parent in _ancestors(root, anchor):
        if _posix_permissions(parent.stat(), agent) & 2:
            findings.append(f"{parent}: above the vault, this user may write the folder (it could rename the vault away)")
    return {"ok": not findings, "findings": findings, "checked": checked, "agent_token": f"uid {os.geteuid()}",
            "owner_can_change_with_elevated_token": None}


def boundary(root: Path, trusted_owners: Optional[tuple[str, ...]] = None, anchor: Optional[Path] = None,
             shallow: bool = False, agent_sid: Optional[str] = None,
             transient_children: bool = False) -> dict[str, Any]:
    """Judge a vault folder by the operating system's own access check, for the token an agent session has. ``anchor`` names an
    ancestor already known to be out of the agent's reach (a test's sealed root); the walk above the vault stops there.
    ``shallow`` judges the folder and its first level only (a protected root, not the vault). ``agent_sid`` names the
    agent identity the trusted service declares (its own token is the service identity, never the agent's)."""
    root = Path(root)
    try:
        if os.name == "nt":
            return _windows_boundary(root, trusted_owners or trusted_owner_sids(), anchor, shallow, agent_sid,
                                     transient_children=transient_children)
        return _posix_boundary(root, anchor, shallow, transient_children=transient_children)
    except OSError as exc:
        return {"ok": False, "checked": 0, "findings": [f"the boundary could not be enumerated ({exc})"],
                "agent_token": "unjudged", "owner_can_change_with_elevated_token": None}


def trusted_service_sid() -> Optional[str]:
    """The real identity of the trusted gate service (``NT SERVICE\\CosmosGateVault``), derived by Windows from the service
    name the installation declares. The DACL the installer writes, the service host's environment, and every boundary
    check name the identity the service will actually hold — never a made-up SID."""
    if os.name != "nt":
        return None
    return _acl().service_sid(SERVICE_NAME)


def agent_identity() -> Optional[str]:
    """The identity an agent session runs as, declared by the installation (``COSMOS_VAULT_AGENT_SID``). The trusted
    service declares it, because the service's own token is the service identity and judging that as the agent's reports
    the service's legitimate access as a vulnerability (and hides a real agent's denial)."""
    return os.environ.get("COSMOS_VAULT_AGENT_SID") or None


def agent_mask(path: Path, agent_sid: Optional[str] = None) -> tuple[int, Optional[str]]:
    """(access mask, why). The complete access an agent session holds on one object, judged by the OS.

    An agent session's identity is not one SID: it is the token's user, its supplementary groups, and every ACE that
    names either of them. A declared group SID alone cannot see an ACE that names the agent *user*, so the declared
    identity is combined with the caller's own filtered token — which is exactly an agent session's complete identity
    (Administrators deny-only), and the DACL is judged for both. Only a trusted service caller cannot expand an agent
    session's token, and then the declared identity is all that can be judged (and its absence fails closed, because
    judging the service's own token as the agent's has produced both false vulnerability findings and false seals)."""
    acl = _acl()
    mask = 0
    if agent_sid:
        mask |= acl.sid_rights(path, agent_sid)
    if os.name == "nt":
        account = acl.process_account()
        if account and account.upper().startswith("NT SERVICE\\"):
            if agent_sid:
                try:
                    trusted = (*trusted_owner_sids(), trusted_service_sid())
                    mask |= acl.unprivileged_rights(path, tuple(value for value in trusted if value))
                except (OSError, ValueError, AttributeError) as exc:
                    return mask, f"the service cannot judge complete non-privileged DACL grants ({type(exc).__name__})"
                return mask, None
            return 0, (f"this process is the trusted service ({account}): its token is the service identity, so the agent "
                       "identity must be declared (COSMOS_VAULT_AGENT_SID) and cannot be judged from here")
    token = acl.filtered_token()
    try:
        mask |= acl.granted(path, token)
    finally:
        acl.close(token)
    return mask, None


def service_identity() -> Optional[str]:
    """The identity of the trusted gate service, for the baseline's service-writability proof (F-009). The installation
    names it (COSMOS_VAULT_SERVICE_SID); a real service process can also be recognized by its own account, because a
    Windows service running as a virtual account is that account (NT SERVICE\\CosmosGateVault). A filtered-token agent
    session is a plain user account, never a service account, so derivation cannot mistake an agent for the service."""
    override = os.environ.get("COSMOS_VAULT_SERVICE_SID")
    if override:
        return override
    if os.name == "nt":
        account = _acl().process_account()
        if account and account.upper().startswith("NT SERVICE\\"):
            return account
    return None


# the protocol the protected service requires of candidate dispatch (the installation slice owns the worker and the host;
# the gate and the holdout parent own their wiring). The marker is set on a module only once every candidate path on it
# dispatches restricted: the service host refuses to start a module that carries it without the wiring.
CANDIDATE_EXECUTION_PROTOCOL = "cosmos.vault.restricted/1"

TRUSTED_HOST_ENVIRONMENT = (
    "COSMOS_VAULT_SERVICE_SID",     # the trusted service identity (or derived from the service account itself)
    "COSMOS_VAULT_AGENT_SID",       # the agent identity the service declares, so it never judges its own token as one
    "COSMOS_VAULT_ACCEPTED_HOME",   # where the accepted baseline lives (the host's data/accepted)
    "COSMOS_VAULT_INSTALL",         # the installation folder that owns cosmos_vault_worker.py
    "COSMOS_VAULT_PROTECTED_ROOT",  # the protected runtime bundle the candidate executables must come from
    "COSMOS_VAULT_DEPENDENCIES",    # os.pathsep-joined dependency dirs inside the bundle
    "COSMOS_VAULT_REQUIRED_PROTOCOL",  # set by the service host: dispatch must be restricted or fail closed
    "COSMOS_HOLDOUT_PYTHON",        # the interpreter the restricted child runs (the bundle's python)
    "COSMOS_HOLDOUT_TIMEOUT",       # seconds a restricted binding may take
)


def restricted_dispatch_required() -> bool:
    """True when the host requires the restricted-execution protocol (the protected service's environment names it). Then
    every candidate path fails closed rather than falling back to an unrestricted dispatch."""
    return (os.environ.get("COSMOS_VAULT_REQUIRED_PROTOCOL") or "") == CANDIDATE_EXECUTION_PROTOCOL


def trusted_host_environment(rules_root: Optional[Path] = None) -> dict[str, Any]:
    """The one place the trusted host resolves the installation's wiring (the coordination surface with the installation
    slice). The restricted child never sees any of these: the worker builds the child's environment from its own runtime
    bundle. The gate and the holdout parent read the installation through here and nowhere else."""
    return {
        "names": list(TRUSTED_HOST_ENVIRONMENT),
        "accepted_home": str(accepted_home(rules_root or Path.cwd())),
        "service_identity": service_identity(),
        "install": os.environ.get("COSMOS_VAULT_INSTALL") or None,
        "protected_root": os.environ.get("COSMOS_VAULT_PROTECTED_ROOT") or None,
        "dependency_dirs": [part for part in (os.environ.get("COSMOS_VAULT_DEPENDENCIES") or "").split(os.pathsep)
                            if part],
        "required_protocol": os.environ.get("COSMOS_VAULT_REQUIRED_PROTOCOL") or None,
        "restricted_required": restricted_dispatch_required(),
        "holdout_python": os.environ.get("COSMOS_HOLDOUT_PYTHON") or sys.executable,
        "holdout_timeout": float(os.environ.get("COSMOS_HOLDOUT_TIMEOUT") or 120),
        # the trusted system executables the gate's own required checks may name (R08): the interpreter the demos call
        # and the PowerShell host, declared by the installation and never inherited from a PATH
        "system_executables": [part for part in
                               (os.environ.get("COSMOS_VAULT_SYSTEM_EXECUTABLES") or "").split(os.pathsep) if part],
    }


_worker_cache: dict[Any, Any] = {}


def _worker_search_paths(install: Optional[str] = None) -> list[Path]:
    """Where the installation's worker module may live, in order: an explicit folder, COSMOS_VAULT_INSTALL, the installed
    bundle's ``Lib/site-packages/tools``, the staged bundle's ``tools/``, and the rules home's install folder. The worker
    is the reviewed one the installation carries; a worker outside a declared protected root is refused."""
    roots: list[Path] = []
    if install:
        roots.append(Path(install))
    override = os.environ.get("COSMOS_VAULT_INSTALL")
    if override:
        roots.append(Path(override))
    protected = os.environ.get("COSMOS_VAULT_PROTECTED_ROOT")
    if protected:
        roots.append(Path(protected) / "Lib" / "site-packages" / "tools")  # the installed runtime layout
        roots.append(Path(protected) / "tools")                             # the staged bundle layout
    try:
        from tools.cosmos_gate import rules_home
        roots.append(rules_home() / "install")
    except Exception:  # a bare import (tests, demos) without the gate: the environment decides
        pass
    return roots


def _worker_key(install: Optional[str] = None) -> tuple[str, str, str, str]:
    """The declaration a worker lookup depends on: a different installation never reuses another one's worker."""
    declared = os.environ.get("COSMOS_VAULT_PROTECTED_ROOT") or ""
    protected = str(Path(declared).resolve()) if declared else ""
    return ("worker", install or "", os.environ.get("COSMOS_VAULT_INSTALL") or "", protected)


def worker_module(install: Optional[str] = None) -> dict[str, Any]:
    """The installation's restricted worker, loaded by absolute path under its own name (never as
    ``tools.cosmos_vault_worker``: that name would resolve through sys.path and could hand the trusted process a
    candidate's module). Cached per declaration. Returns {path, module} or {path: None, why} — a missing, drifted or
    out-of-installation worker is a blocked or failed case, never a silent fallback.

    The declaration decides: when COSMOS_VAULT_PROTECTED_ROOT names the protected installation, the worker must live
    inside it (that is the reviewed bundle the candidate executables must also come from); without that declaration a
    worker inside this checkout is refused, because a checkout's tools/ is exactly what a candidate ships."""
    declared = os.environ.get("COSMOS_VAULT_PROTECTED_ROOT") or ""
    protected = Path(declared).resolve() if declared else None
    key = _worker_key(install)
    if key in _worker_cache:
        return _worker_cache[key]
    import importlib.util
    import inspect
    checkout = Path(__file__).resolve().parents[1]
    result: dict[str, Any] = {"path": None, "module": None, "why": None}
    for root in _worker_search_paths(install):
        try:
            path = (root / "cosmos_vault_worker.py").resolve()
        except OSError:
            continue
        if not path.is_file():
            continue
        if protected is not None:
            if not _under(path, protected):
                result["why"] = (f"the declared protected installation ({protected}) does not carry this worker "
                                 f"({path}); a worker outside the installation is refused")
                break
        elif _under(path, checkout):
            result["why"] = (f"a worker inside this checkout ({path}) is not the installation's; declare the protected "
                             "installation with COSMOS_VAULT_PROTECTED_ROOT (or name its folder with COSMOS_VAULT_INSTALL)")
            break
        try:
            spec = importlib.util.spec_from_file_location("cosmos_vault_worker_trusted", path)
            if spec is None or spec.loader is None:
                raise ImportError("the worker module cannot be loaded")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            for function, keywords in (("bind_candidate", ("protected_root", "dependency_dirs")),
                                       ("run_candidate", ("protected_root", "dependency_dirs"))):
                parameters = inspect.signature(getattr(module, function)).parameters
                for name in keywords:
                    if parameters[name].kind is not inspect.Parameter.KEYWORD_ONLY:
                        raise TypeError(f"{function}({name}) must be keyword-only")
        except (OSError, ImportError, AttributeError, TypeError, KeyError, SyntaxError) as exc:
            result["why"] = f"the restricted worker at {path} does not match the frozen contract: {type(exc).__name__}: {exc}"
            break
        result.update({"path": str(path), "module": module})
        break
    if result["module"] is None and not result["why"]:
        result["why"] = ("no restricted worker is installed (set COSMOS_VAULT_PROTECTED_ROOT to the protected installation "
                         "that carries it, or COSMOS_VAULT_INSTALL to the folder that owns the worker); the trusted process "
                         "does not import candidate code (F-009)")
    _worker_cache[key] = result
    return result


def status(gate_home: Path, trusted_owners: Optional[tuple[str, ...]] = None,
           anchor: Optional[Path] = None) -> dict[str, Any]:
    """absent (no vault installed), sealed (installed and out of an agent's reach) or broken (installed but reachable). The
    report also carries the accepted-profile baseline and the protected roots: a sealed vault whose baseline the service
    cannot advance, or whose roots an agent can replace, protects nothing.

    A declared protected installation is judged from its own manifest: EVERY required root, its ancestors and the reviewed
    file set decide. A missing manifest, a drifting one, an escaping dependency or a missing root is broken (fail closed)."""
    try:
        config = installation_config()
    except InstallationError as exc:
        config = None
        declared = {"state": "broken", "home": str(gate_home),
                    "findings": [str(exc)], "roots": {},
                    "detail": f"the declared protected installation cannot be judged: {exc}"}
    else:
        declared = None
    if declared is not None:
        report = declared
    elif config is not None:
        anchors = (anchor,) if anchor is not None else None
        report = installation_status(gate_home, config, trusted_owners, anchors, agent_sid=agent_identity())
    else:
        home = default_home()
        if home is None or not home.exists():
            report = {"state": "absent", "home": str(home) if home else None, "findings": [],
                      "detail": "no vault installed: the rules are tamper-evident (owner-approved hashes), "
                                "not tamper-proof; install steps: "
                                f"{INSTALL_DOC}"}
        else:
            try:
                report = boundary(home, trusted_owners, anchor, agent_sid=agent_identity())
            except OSError as exc:  # fail closed: a vault the gate cannot judge is not a vault
                report = {"state": "broken", "home": str(home), "findings": [f"the boundary could not be checked: {exc}"],
                          "detail": "the vault exists but the gate could not judge it"}
            else:
                if report["ok"]:
                    report = {"state": "sealed", "home": str(home), "findings": [], "checked": report["checked"],
                              "detail": f"{report['checked']} objects, none changeable by an agent session"}
                else:
                    report = {"state": "broken", "home": str(home), "findings": report["findings"][:12],
                              "detail": f"the vault is reachable by an agent session ({len(report['findings'])} "
                                        f"findings); repair it from an elevated prompt: {INSTALL_DOC}"}
    report["baseline"] = baseline_summary(gate_home)
    report["baseline_boundary"] = baseline_boundary(rules_home(gate_home), agent_sid=agent_identity())
    report["private_stores"] = private_stores_boundary(rules_home(gate_home), agent_sid=agent_identity())
    if "roots" not in report:
        report["roots"] = roots_status(gate_home, trusted_owners)
    return report


def private_stores_boundary(rules_root: Path, service_sid: Optional[str] = None,
                            agent_sid: Optional[str] = None,
                            required: tuple[str, ...] = ("approvals", "holdout")) -> dict[str, Any]:
    """Judge every PRIVATE store under the rules home (F-009; R01): the approvals, the override ledger and the holdout
    copy. An agent session may not READ them (a readable holdout is a disclosed holdout and readable approvals are
    authority an agent can copy before it is used), and the trusted service must be able to read what the gate compares.

    Three rules the previous version missed:

    * the store's RECORDS are judged, not only the folder that holds them: a private store is its contents, and a folder
      whose DACL denies an agent while the case file itself grants it is a disclosed case file;
    * the agent identity is judged with the *intended* caller's semantics: the trusted service declares one SID, and a
      caller that names no agent identity while running as the service is INDETERMINATE, not sealed — an unjudged private
      store is a failure, because an unjudged disclosure is a disclosure nobody has ruled out;
    * a store the installation REQUIRES (the owner's approvals, the private holdout copy) that does not exist is a
      missing private store, not an absent one: the gate compares against evidence that is not there, so nothing may be
      sealed on its strength. The override ledger is provisioned lazily, so it stays optional.
    """
    root = Path(rules_root)
    service_sid = service_sid or service_identity()
    agent_sid = agent_sid or agent_identity()
    acl = _acl() if os.name == "nt" else None
    entries: dict[str, dict[str, Any]] = {}
    findings: list[str] = []
    for name, relative in (("approvals", APPROVALS), ("holdout", HOLDOUT),
                           ("overrides", Path(OVERRIDES))):
        path = root / relative
        needed = name in required
        if not path.exists():
            entries[name] = ({"state": "missing", "path": str(path), "findings": [
                f"the required private store {name} does not exist: the gate compares against evidence that is not there"]}
                if needed else {"state": "absent", "path": str(path), "findings": []})
            findings.extend(entries[name]["findings"])
            continue
        if os.name != "nt":
            store = _posix_private_store(path)
            entries[name] = store
            findings.extend(store["findings"])
            continue
        # the store's objects: the folder itself and every record inside it
        store_problems: list[str] = []
        try:
            objects = [path] + sorted(path.rglob("*")) if path.is_dir() else [path.parent, path]
        except OSError as exc:
            objects = []
            store_problems.append(f"{path}: the private store cannot be enumerated ({type(exc).__name__})")
        unjudged = None if agent_sid else ("the installation does not name the agent identity "
                                           "(COSMOS_VAULT_AGENT_SID): a private store nobody can judge for the agent is "
                                           "indeterminate, not sealed")
        for target in objects:
            problem = _object_problem(target)
            if problem:
                store_problems.append(f"{target}: {problem}")
                continue
            # the declared identity is the agent side for a service caller (it cannot expand an agent session's token);
            # the records are judged individually, so a granted case file is named
            agent, agent_problem = agent_mask(target, agent_sid)
            if agent_problem:
                store_problems.append(agent_problem)
            service = acl.sid_rights(target, service_sid) if service_sid else 0
            store_problems.extend(acl.private_verdict(agent, service)["findings"])
        if unjudged:
            store_problems.append(unjudged)
        entries[name] = {"state": "broken" if store_problems else "sealed", "path": str(path),
                         "findings": store_problems[:4], "objects": len(objects)}
        findings.extend(store_problems)
    return {"state": "sealed" if not findings else "broken", "stores": entries, "findings": findings[:8],
            "agent_sid": agent_sid}


def _object_problem(path: Path) -> Optional[str]:
    """Why one object inside a private store is not what it claims to be, or None. A private store holds directories
    and records both, so a directory is a legal object here (only a link, a hard link, a device or any other
    non-directory, non-regular file is not): a record the vault did not write the bytes of is not a record, and a
    private store whose objects can be swapped for something else is not private."""
    path = Path(path)
    try:
        if _is_reparse(path):
            return "is a link or reparse point: its bytes are not the store's, so its content cannot be the truth"
        info = os.lstat(path)
    except OSError as exc:
        return f"cannot be judged ({type(exc).__name__})"
    import stat as _stat
    if _stat.S_ISDIR(info.st_mode):
        return None
    if not _stat.S_ISREG(info.st_mode):
        return "is not a regular file or a directory (a replaced object path is fail-closed, never a new record)"
    if info.st_nlink > 1:
        return f"is hard-linked ({info.st_nlink} names): its bytes are shared with a path the store does not own"
    return None


def _posix_private_store(path: Path) -> dict[str, Any]:
    """The POSIX leg of the private-store judge: group/other may not READ the store or anything inside it."""
    problems: list[str] = []
    agent = _posix_principal(agent_identity())
    service = _posix_principal(service_identity())
    objects = [path] + sorted(path.rglob("*")) if path.is_dir() else [path.parent, path]
    for target in objects:
        info = target.stat()
        if info.st_uid == agent[0] or _posix_permissions(info, agent) & 6:
            problems.append(f"{target}: the declared agent may read or modify the private store")
        if not _posix_permissions(info, service) & 4:
            problems.append(f"{target}: the declared service cannot read the private store")
        if _posix_permissions(info, service) & 2:
            problems.append(f"{target}: the declared service may write owner-only private authority")
    return {"state": "broken" if problems else "sealed", "path": str(path), "findings": problems[:4],
            "objects": len(objects)}


def is_sealed(gate_home: Path) -> bool:
    return status(gate_home)["state"] == "sealed"


def refusals(gate_home: Path, state: Optional[dict[str, Any]] = None) -> list[str]:
    """Why the gate may not merge. A broken vault is worse than none: the approvals in it may have been written by an agent.
    A sealed vault refuses too when what it protects is bypassable: a trusted root still on an agent-writable legacy path
    (the vault would guard a record that a replaced launcher or runtime can ignore), or an accepted-profile baseline the
    trusted service cannot advance (an owner-only baseline stops moving and the next profile is judged against an old one).
    Empty when no vault is installed (tamper-evident only) or when every one of these holds."""
    state = state or status(gate_home)
    if state["state"] == "broken":
        return [f"the vault is broken: {state['detail']}; first finding: {(state['findings'] or ['none'])[0]}"]
    baseline = state.get("baseline") or {}
    if baseline.get("state") == "broken":
        return [f"the accepted-profile baseline does not verify: {baseline['detail']}"]
    if state["state"] != "sealed":
        return []
    roots = state.get("roots") or {}
    if isinstance(roots.get("state"), str):
        roots_state = roots["state"]
        roots_findings = roots.get("findings") or state.get("findings")
        roots_detail = roots.get("detail", state.get("detail"))
    else:
        # installation_status() sets state["roots"] to the per-root entries dict directly, so roots["state"] is
        # the entry for data\state rather than a string verdict.
        per_root = [entry for entry in roots.values() if isinstance(entry, dict)]
        if per_root and len(per_root) == len(roots) and all(entry.get("state") == "sealed" for entry in per_root):
            roots_state = state["state"]
        else:
            non_sealed = [entry.get("state") for entry in per_root if entry.get("state") != "sealed"]
            roots_state = non_sealed[0] if non_sealed else ("broken" if len(per_root) != len(roots) else "absent")
        roots_findings = state.get("findings")
        roots_detail = state.get("detail")
    if roots_state != "sealed":
        first = (roots_findings or ["no protected root was judged"])[0]
        return [f"the vault is sealed but its trusted roots are not ({roots_state}): {roots_detail}; "
                f"first finding: {first}. Relocate the interpreter, its dependencies, the runtime, the launcher and the "
                f"state under an OS-managed anchor ({INSTALL_DOC})"]
    edge = state.get("baseline_boundary") or {}
    if edge.get("state") != "service-writable":
        return [f"the vault is sealed but its accepted-profile baseline is not service-writable ({edge.get('state')}): "
                f"{edge.get('detail')}; first finding: {(edge.get('findings') or ['none'])[0]}. The baseline the service "
                f"cannot advance is refused (F-009): an owner-only baseline stops moving and the next profile is judged "
                f"against an old one"]
    private = state.get("private_stores") or {}
    if private.get("state") == "broken":
        first = (private.get("findings") or ["no private store was judged"])[0]
        missing = [name for name, entry in (private.get("stores") or {}).items()
                   if entry.get("state") == "missing"]
        detail = (f"the required private store(s) {', '.join(missing)} are missing: the gate compares against evidence "
                  f"that is not there" if missing else "a private store is not private")
        return [f"the vault is sealed but its private stores are not ({detail}; first finding: {first}). The holdout the "
                f"gate compares against, and the owner's approvals, must be unreadable to the agent identity (F-009; R01)"]
    return []


# --- the accepted-profile baseline: what the trusted service may advance (F-009) ---------------------------------------

class BaselineError(RuntimeError):
    """The baseline cannot be read or does not verify. The gate fails closed: a baseline it cannot judge cannot bound an
    acceptance, and accepting anyway is what let a weaker profile follow a stronger one."""


class BaselineRefused(RuntimeError):
    """A profile is weaker than the accepted baseline. ``findings`` names each change and ``alternatives`` a safer way."""

    def __init__(self, findings: list[str], alternatives: list[str]):
        self.findings = list(findings)
        self.alternatives = list(alternatives)
        super().__init__("; ".join(self.findings) or "weaker than the accepted baseline")


def profile_sha256(profile: dict[str, Any]) -> str:
    """The profile's identity. The same formula as tools.cosmos_gate.profile_hash; a test pins the two together so the
    baseline and the owner's approval can never describe different profiles."""
    return hashlib.sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest()


def accepted_home(rules_root: Path) -> Path:
    """Where the accepted baseline lives, decided once: the host's ``COSMOS_VAULT_ACCEPTED_HOME`` when the installation
    supplies it (the service-writable protected state, e.g. <data>/accepted), else ``baseline/`` beside the rules in the
    vault. A relative override is resolved against the protected root when the installation names one, else against the
    rules root — never against the working directory, which a service leaves unset. The restricted child never names this
    path; only the trusted host and the owner's session see it."""
    override = os.environ.get("COSMOS_VAULT_ACCEPTED_HOME")
    if not override:
        return Path(rules_root) / BASELINE.parent
    home = Path(override)
    if not home.is_absolute():
        base = os.environ.get("COSMOS_VAULT_PROTECTED_ROOT") or rules_root
        home = Path(base) / home
    try:
        return home.resolve()
    except OSError:  # a path that cannot be resolved is judged as given; the boundary check fails closed on it
        return home


def baseline_path(rules_root: Path) -> Path:
    return accepted_home(rules_root) / "accepted.json"


_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


def _local_lock(path: Path) -> threading.Lock:
    """The in-process mutex for one lock file, shared by every thread that names the same path."""
    key = os.path.normcase(os.path.abspath(str(path)))
    with _LOCAL_LOCKS_GUARD:
        return _LOCAL_LOCKS.setdefault(key, threading.Lock())


@contextlib.contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """One writer at a time around read-compare-write.

    Two locks, because one is not enough on Windows: a per-path mutex inside this process, and an advisory file lock that
    excludes other processes and is dropped by the operating system with the handle, so a crashed writer never leaves the
    record locked. The CRT retries ``LK_LOCK`` once a second and gives up after ten, so threads of one process that relied
    on the file lock alone queued in one-second steps (eight writers took seven seconds) and could time out with EACCES
    while no writer was slow. The mutex hands the section over immediately; the file lock keeps its cross-process meaning."""
    local = _local_lock(path)
    with local:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()


def _fsync_dir(path: Path) -> None:
    """Make the rename durable where the operating system allows it (Windows has no directory fsync; its rename is atomic)."""
    if os.name == "nt":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def record_problem(path: Path) -> Optional[str]:
    """Why a path cannot hold the vault's own record, or None when it can (a plain file with one name).

    A record the vault did not write the bytes of is not a record: a link, a hard link, a directory or a device at the
    record's path is content the vault does not own, and reading it as the truth is exactly how an agent that can write
    somewhere else would repoint a baseline. The caller fails closed with this reason rather than reading bytes that
    are not the vault's, and never silently treats a replaced record as an absent one."""
    try:
        if path.is_symlink():
            return f"the record at {path} is a link: its bytes are not the vault's, so its content cannot be the truth"
        if not path.exists():
            return None  # nothing was ever published here: the caller decides what an absent record means
        if not path.is_file():
            return f"the record at {path} is not a regular file (a replaced record path is fail-closed, never a new chain)"
        try:
            names = path.stat().st_nlink
        except OSError as exc:
            return f"the record at {path} cannot be judged ({exc})"
        if names > 1:
            return (f"the record at {path} is hard-linked ({names} names): its bytes are shared with a path the vault "
                    "does not own")
    except OSError as exc:
        return f"the record at {path} cannot be judged ({exc})"
    return None


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write beside the target, flush it to the disk, then rename over it: a reader sees the old file or the new one, never
    half of either, and a crash leaves the previous baseline intact.

    The temp name includes the thread id so concurrent writers in one process never share a temp file. On Windows,
    ``os.replace`` fails with ERROR_ACCESS_DENIED when the target is open by any handle (a concurrent lock-free reader,
    an antivirus scan, the indexer). A brief read must never break an approval or baseline write, so the replace is
    retried: a held-open file is closed almost at once, and the next attempt succeeds.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, indent=1, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "nt":
            last_error: Optional[OSError] = None
            for attempt in range(10):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError as exc:  # the target is open by another handle: retry once it closes
                    last_error = exc
                    time.sleep(0.05 * (attempt + 1))
            else:
                raise last_error  # type: ignore[misc]
        else:
            os.replace(tmp, path)
        _fsync_dir(path.parent)
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()


def read_baseline(rules_root: Path) -> Optional[dict[str, Any]]:
    """The accepted baseline, or None when the service has not accepted a profile yet. An unreadable record, an unknown
    version or content that does not match its own sha256 is an error, never an empty baseline. A record the vault does
    not own (a link, a hard link or any other non-regular file) is an error too: reading it would let a path the agent
    controls decide what the strongest accepted profile is."""
    path = baseline_path(rules_root)
    problem = record_problem(path)
    if problem:
        raise BaselineError(f"{problem}; repair it from an elevated prompt")
    if not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BaselineError(f"the accepted baseline cannot be read ({exc}); repair it from an elevated prompt") from exc
    return validate_baseline_record(record)


def validate_baseline_record(record: Any) -> dict[str, Any]:
    """An accepted-baseline record as the vault writes it, or BaselineError: the known version, a profile, a chain of at
    least one link, and content that matches its own sha256."""
    if not isinstance(record, dict) or record.get("version") != BASELINE_VERSION:
        version = record.get("version") if isinstance(record, dict) else type(record).__name__
        raise BaselineError(f"the accepted baseline has an unknown version ({version}); repair it from an elevated prompt")
    profile, chain, sha = record.get("accepted"), record.get("chain"), record.get("accepted_sha256")
    if not isinstance(profile, dict) or not isinstance(chain, int) or isinstance(chain, bool) or not isinstance(sha, str):
        raise BaselineError("the accepted baseline is incomplete (accepted, chain, accepted_sha256)")
    if chain < 1 or profile_sha256(profile) != sha:
        raise BaselineError("the accepted baseline was edited: its content does not match its own sha256")
    return record


def accepted_profile(rules_root: Path) -> Optional[dict[str, Any]]:
    """The profile the service last accepted: the floor the next profile is compared with."""
    record = read_baseline(rules_root)
    return record["accepted"] if record else None


def _advance_locked(root: Path, previous: Optional[dict[str, Any]], profile: dict[str, Any], *, by: str,
                    floor: Optional[dict[str, Any]] = None, at: Optional[str] = None) -> tuple[dict[str, Any], bool]:
    """Write one accepted link. The caller holds the baseline lock and has read ``previous`` under it. ``floor`` seeds an
    EMPTY chain only (the owner's content at migration); once a link exists the stored link is the comparison, so no caller
    can lower it. A profile weaker than the comparison raises BaselineRefused and leaves the file untouched."""
    sha = profile_sha256(profile)
    if previous is not None and previous["accepted_sha256"] == sha:
        return previous, False
    # A stored chain is ALWAYS the floor. A supplied floor may only seed an empty chain: letting a caller pass an older
    # owner approval as the comparison would let it reset a stronger stored link (the monotonicity bypass this closes).
    compare = previous["accepted"] if previous is not None else floor
    if compare is not None:
        weak = profile_rules.weakenings(compare, profile)
        if weak:
            raise BaselineRefused([w["reason"] for w in weak], [w["alternative"] for w in weak])
    record = {"version": BASELINE_VERSION, "chain": (previous["chain"] if previous else 0) + 1,
              "accepted_sha256": sha, "accepted": profile,
              "previous_sha256": previous["accepted_sha256"] if previous else None,
              "floor_sha256": profile_sha256(compare) if compare is not None else None,
              "diff": profile_rules.difference(compare, profile) if compare is not None else None,
              "by": by, "at": at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    _write_json_atomic(baseline_path(root), record)
    return record, True


def advance_baseline(rules_root: Path, profile: dict[str, Any], *, by: str, floor: Optional[dict[str, Any]] = None,
                     at: Optional[str] = None) -> tuple[dict[str, Any], bool]:
    """Record one non-weakening acceptance, atomically, and return (record, advanced). The comparison is against the last
    ACCEPTED profile read under the lock — never a stale one, and never the owner's per-SHA approval once a chain exists:
    B accepted after A bounds C even when the owner approved only A. A caller may name the owner's content as the floor
    only to seed an empty chain; an explicit owner approval never lowers a stored link. Re-accepting the accepted profile is
    idempotent (advanced False), so a restart does not grow the chain."""
    root = Path(rules_root)
    with _exclusive(baseline_path(root).with_name("accepted.lock")):
        previous = read_baseline(root)
        return _advance_locked(root, previous, profile, by=by, floor=floor, at=at)


class MigrationRefused(RuntimeError):
    """The legacy rules cannot be migrated (or cut over) as reviewed; this call left nothing at the destination."""


class MigrationIncomplete(MigrationRefused):
    """A migration failed AND could not remove everything it wrote: ``retained`` names the records left behind. The
    installation must not be started or cut over until a reviewed recovery has dealt with them."""

    def __init__(self, message: str, retained: list[Path]):
        super().__init__(message)
        self.retained = retained


MIGRATION_MARKER = "migration.inprogress.json"  # written first: a migration that never finished leaves it behind
MIGRATION_RECEIPT = "migration.json"  # written last: what was migrated, from which legacy bytes, to which records


def _legacy_snapshot(legacy_home: Path, holdout: bool) -> dict[str, Optional[bytes]]:
    """Every legacy source record's bytes (None: absent), each a plain record the vault owns."""
    paths = {"approvals": legacy_home / APPROVALS, "baseline": legacy_home / BASELINE}
    if holdout:
        paths["holdout"] = legacy_home / HOLDOUT
    snapshot: dict[str, Optional[bytes]] = {}
    for name, path in paths.items():
        problem = record_problem(path)
        if problem:
            raise MigrationRefused(problem)
        snapshot[name] = path.read_bytes() if path.is_file() else None
    return snapshot


def _sha(content: Optional[bytes]) -> Optional[str]:
    return hashlib.sha256(content).hexdigest() if content is not None else None


@contextlib.contextmanager
def _legacy_writers_held(legacy_home: Path) -> Iterator[None]:
    """Hold the legacy gate's own writer locks, in the gate's own order (an approval holds only the approvals lock; an
    acceptance holds only the baseline lock), so neither writer can change a source while it is read, copied and
    rechecked. Only those lock files may be created; no record is touched."""
    with _exclusive(approvals_lock_path(legacy_home)), _exclusive(legacy_home / BASELINE.parent / "accepted.lock"):
        yield


def _write_new(path: Path, content: bytes, created: list[Path]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as handle:  # exclusive create: an existing record is never overwritten
        created.append(path)
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    _fsync_dir(path.parent)


def migrate_legacy_rules(legacy_home: Path, rules_root: Path, *, repo: str, expected_baseline_sha256: Optional[str],
                         holdout: bool = True, promote_override_chain: bool = False) -> dict[str, Any]:
    """Move the owner's rules from the legacy gate home into an installation, byte for byte, without losing the accepted
    chain (the owner's elevated provisioning step; the trusted service is not running yet).

    Copied, never moved: ``approvals.json`` (every per-SHA approval, the approved profile and its content),
    ``holdout/cases.json`` and, when the legacy gate has one, ``baseline/accepted.json`` into the installation's rules home
    and its accepted home (``COSMOS_VAULT_ACCEPTED_HOME``). The originals are not touched.

    The legacy gate's writer locks are held for the whole operation, so its approvals and acceptances wait; one snapshot of
    every source (the baseline's absence included) is validated, copied, and rechecked as a set before success, so a
    change by any writer, late or not, is refused rather than half-migrated. A marker is written before the first record
    and a receipt (the migrated legacy bytes and destination records) after the last; ``verify_migration`` binds that
    receipt to the cutover.

    When ``promote_override_chain`` is True and the legacy chain trails the owner's approved content solely because of a
    valid, non-stale owner override at ``record["chain"]`` (``approved_chain == record["chain"]`` with a non-agent
    approver), the migration promotes the legacy link cleanly to ``chain + 1`` pointing ``previous_sha256`` at the legacy
    link and storing the approved content as ``accepted``; default (False) and all unapproved weakenings still raise
    ``MigrationRefused``.

    Refused (MigrationRefused, nothing left behind): a source or destination that is not the vault's own plain record;
    approved content that does not match its approval; drift from the reviewed accepted-record sha256, a record the review
    did not name, or a named record that is gone; a legacy record that is not a valid accepted baseline or is weaker than
    the approved content without an enabled valid owner-override generation match; ANY existing destination record, marker
    or receipt (an earlier or interrupted migration needs a reviewed recovery, never an overwrite or a reset); a source
    that changed before the recheck; a migrated chain that does not read back as the expected link. A failure whose
    cleanup cannot remove what it wrote raises MigrationIncomplete naming the records left behind.

    Without a legacy accepted record the installed gate seeds its chain from the approved content (``acceptance``); with
    one, the migrated record IS the chain, so a later profile is judged against the last accepted link, never against the
    older owner approval."""
    legacy_home, rules_root = Path(legacy_home), Path(rules_root)
    targets = {"approvals": rules_root / APPROVALS, "holdout": rules_root / HOLDOUT, "baseline": baseline_path(rules_root)}
    marker, receipt = rules_root / MIGRATION_MARKER, rules_root / MIGRATION_RECEIPT
    with _legacy_writers_held(legacy_home), _exclusive(targets["baseline"].with_name("accepted.lock")):
        snapshot = _legacy_snapshot(legacy_home, holdout)
        for name in [name for name in ("approvals", "holdout") if name in snapshot]:
            if snapshot[name] is None:
                raise MigrationRefused(f"the legacy {name} record is absent in {legacy_home}")
        try:
            approvals = json.loads(snapshot["approvals"])
        except ValueError as exc:
            raise MigrationRefused(f"the legacy approvals cannot be read ({exc})") from exc
        floor = approvals.get(f"profile_content:{repo}") if isinstance(approvals, dict) else None
        authority = (approvals.get(f"profile:{repo}") if isinstance(approvals, dict) else None) or {}
        if not isinstance(floor, dict) or not isinstance(authority, dict) or authority.get("sha256") != profile_sha256(floor):
            raise MigrationRefused(f"the legacy approved profile and its content do not match for {repo}")
        record: Optional[dict[str, Any]] = None
        out_record: Optional[dict[str, Any]] = None
        override_promoted = False
        expected_writes = dict(snapshot)
        if snapshot["baseline"] is not None:
            digest = _sha(snapshot["baseline"])
            if expected_baseline_sha256 is None:
                raise MigrationRefused(f"the legacy gate has an accepted baseline ({digest}) the reviewed packet does not "
                                       f"name")
            if digest != expected_baseline_sha256:
                raise MigrationRefused(f"the legacy accepted baseline drifted since review: {digest}, reviewed "
                                       f"{expected_baseline_sha256}")
            try:
                record = validate_baseline_record(json.loads(snapshot["baseline"]))
            except (ValueError, BaselineError) as exc:
                raise MigrationRefused(f"the legacy accepted baseline is not a valid record ({exc})") from exc
            out_record = record
            if profile_rules.weakenings(floor, record["accepted"]):
                if not promote_override_chain:
                    raise MigrationRefused("the legacy accepted profile is weaker than the owner's approved content: it is not "
                                           "a chain this gate wrote")
                approved_by = authority.get("by")
                approved_chain = authority.get("approved_chain")
                if (not isinstance(approved_by, str) or not approved_by.strip()
                        or approved_by.startswith(("cosmos", "agent"))):
                    raise MigrationRefused("the legacy accepted profile is weaker than the owner's approved content and has "
                                           "no valid owner approval")
                if isinstance(approved_chain, bool) or not isinstance(approved_chain, int) or approved_chain != record["chain"]:
                    raise MigrationRefused(f"the legacy override approval generation ({approved_chain}) does not match "
                                           f"legacy chain {record['chain']}")
                out_record = {
                    "version": BASELINE_VERSION,
                    "chain": record["chain"] + 1,
                    "accepted_sha256": profile_sha256(floor),
                    "accepted": floor,
                    "previous_sha256": record["accepted_sha256"],
                    "floor_sha256": record["accepted_sha256"],
                    "diff": profile_rules.difference(record["accepted"], floor),
                    "by": f"{approved_by} (owner override migration from chain {record['chain']})",
                    "at": authority.get("at") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }
                expected_writes["baseline"] = (json.dumps(out_record, indent=1, sort_keys=True) + "\n").encode("utf-8")
                override_promoted = True
        elif expected_baseline_sha256 is not None:
            raise MigrationRefused(f"the reviewed packet names an accepted baseline ({expected_baseline_sha256}), but the "
                                   f"legacy gate has none at {legacy_home / BASELINE}")
        # every destination, whatever the legacy side holds: an absent legacy chain never lets a stored one stand unnamed
        for path in [marker, receipt, *targets.values()]:  # an interrupted migration is named as one
            problem = record_problem(path)
            if problem:
                raise MigrationRefused(problem)
            if path.exists():
                raise MigrationRefused((f"an earlier migration did not finish: {marker} remains with what it wrote"
                                        if path == marker else f"the installation already has {path}") +
                                       "; a reviewed recovery decides, never an overwrite or a reset")
        copies = [(name, expected_writes[name]) for name, content in snapshot.items() if content is not None]
        plan = {"legacy_home": str(legacy_home), "sources_sha256": {name: _sha(c) for name, c in snapshot.items()},
                "targets_sha256": {name: _sha(content) for name, content in copies},
                "targets": {name: str(targets[name]) for name, _content in copies}}
        created: list[Path] = []
        try:
            _write_new(marker, json.dumps(plan, indent=1, sort_keys=True).encode("utf-8"), created)
            for name, content in copies:  # the accepted record last: it names the chain the rules belong to
                _write_new(targets[name], content, created)
                if targets[name].read_bytes() != content:
                    raise MigrationRefused(f"the migrated {name} record does not read back as the expected bytes")
            if _legacy_snapshot(legacy_home, holdout) != snapshot:  # the whole set, the baseline's absence included
                raise MigrationRefused("a legacy record changed while the rules were migrated")
            if record is not None and out_record is not None:
                migrated = read_baseline(rules_root)
                if (migrated is None or migrated["chain"] != out_record["chain"]
                        or migrated["accepted_sha256"] != out_record["accepted_sha256"]
                        or (override_promoted and migrated.get("previous_sha256") != record["accepted_sha256"])):
                    raise MigrationRefused("the migrated accepted baseline does not read back as the expected chain")
            summary = {"approvals_sha256": _sha(snapshot["approvals"]), "approval_entries": len(approvals),
                       "holdout_sha256": _sha(snapshot.get("holdout")), "baseline_sha256": _sha(snapshot["baseline"]),
                       "chain": out_record["chain"] if out_record is not None else 0,
                       "accepted_sha256": out_record["accepted_sha256"] if out_record is not None else None,
                       "approved_floor_sha256": profile_sha256(floor), "originals_kept": True}
            if override_promoted and record is not None:
                summary.update({"override_promoted": True, "legacy_chain": record["chain"],
                                "legacy_accepted_sha256": record["accepted_sha256"]})
            _write_new(receipt, json.dumps({**plan, "summary": summary}, indent=1, sort_keys=True).encode("utf-8"), created)
            marker.unlink()
            created.remove(marker)
            _fsync_dir(marker.parent)
        except BaseException as exc:
            retained: list[Path] = []
            for path in reversed(created):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    retained.append(path)
            if retained:
                raise MigrationIncomplete(
                    f"the migration failed ({type(exc).__name__}: {exc}) and could not remove what it wrote: "
                    f"{', '.join(str(path) for path in retained)}; do not start the service or cut over", retained) from exc
            raise
    return summary


def verify_migration(legacy_home: Path, rules_root: Path, *, holdout: bool = True) -> dict[str, Any]:
    """The cutover guard: the completed migration's receipt still describes both sides. Refused (MigrationRefused) when the
    migration never finished (its marker remains) or has no receipt, when a legacy record changed after it (a later
    approval, a later acceptance, an accepted baseline that appeared or went away), or when a migrated record changed.
    Read under the legacy gate's own writer locks. Returns the migration summary."""
    legacy_home, rules_root = Path(legacy_home), Path(rules_root)
    marker, receipt = rules_root / MIGRATION_MARKER, rules_root / MIGRATION_RECEIPT
    if marker.exists() or marker.is_symlink():
        raise MigrationRefused(f"the migration did not finish ({marker} remains): do not start the service or cut over")
    problem = record_problem(receipt)
    if problem or not receipt.is_file():
        raise MigrationRefused(problem or f"no completed migration at {receipt}: do not start the service or cut over")
    try:
        done = json.loads(receipt.read_text(encoding="utf-8"))
        expected, migrated = dict(done["sources_sha256"]), dict(done["targets"])
        expected_targets = dict(done.get("targets_sha256") or expected)
        summary = dict(done["summary"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise MigrationRefused(f"the migration receipt cannot be read ({exc})") from exc
    if Path(done.get("legacy_home", "")) != legacy_home:
        raise MigrationRefused(f"the migration receipt names another legacy home ({done.get('legacy_home')})")
    with _legacy_writers_held(legacy_home):
        now = {name: _sha(content) for name, content in _legacy_snapshot(legacy_home, holdout).items()}
    changed = sorted(name for name in set(expected) | set(now) if expected.get(name) != now.get(name))
    if changed:
        raise MigrationRefused(f"legacy records changed after the migration ({', '.join(changed)}): re-provision through "
                               f"a reviewed recovery; do not cut over")
    for name, target in migrated.items():
        path = Path(target)
        expected_digest = expected_targets.get(name)
        if not summary.get("override_promoted") and expected_digest != expected.get(name):
            raise MigrationRefused(f"the migrated {name} receipt digest differs from the legacy source: do not cut over")
        if record_problem(path) or not path.is_file() or _sha(path.read_bytes()) != expected_digest:
            raise MigrationRefused(f"the migrated {name} record changed after the migration ({path}): do not cut over")
    if summary.get("override_promoted"):
        migrated_baseline = read_baseline(rules_root)
        if (migrated_baseline is None or migrated_baseline["chain"] != summary.get("chain")
                or migrated_baseline["accepted_sha256"] != summary.get("approved_floor_sha256")
                or migrated_baseline.get("previous_sha256") != summary.get("legacy_accepted_sha256")):
            raise MigrationRefused("the promoted baseline record does not match the migration receipt: do not cut over")
    return summary


def _owner_approval_at(root: Path, profile: dict[str, Any]) -> Optional[str]:
    """When the owner approved THIS exact profile, read from the approval record the gate itself wrote — or None when no
    record names it (a direct caller stands in for the owner's terminal, and the older record formats carry no stamp).

    The vault reads the record rather than trusting the caller's word, so the freshness of an approval is a property of
    the sealed record and not of the argument that happens to be passed. An unreadable record yields None as well: the
    gate has already failed closed on it before it reached this decision."""
    try:
        data = read_approvals(root)
    except ApprovalRecordError:
        return None
    if not data:
        return None
    sha = profile_sha256(profile)
    stamps = [str(record.get("at")) for key, record in data.items()
              if key.startswith(PROFILE_KEY_PREFIX) and isinstance(record, dict)
              and record.get("sha256") == sha and record.get("at")]
    return max(stamps) if stamps else None


def approval_generation(rules_root: Path, profile: dict[str, Any], chain: int,
                        repo: Optional[str] = None) -> int:
    """How many links the accepted chain has advanced since the owner approved this profile FOR THIS REPOSITORY (R04).

    Authority is bound to the repository and the accepted generation, not to a wall clock: the approval record carries
    the chain it was approved against, so an approval recorded at generation G is spent once the chain reaches a later
    generation. Zero (fresh: the approval stands) is what a new approval of the current chain reports, and a positive
    number is what a replay reports — including two events recorded inside the same second, which no clock could order.

    ONLY this repository's approval record counts: an approval of the same profile signed for another repository is a
    different authority, and letting it refresh this one would let one owner terminal spend two approvals at once. That
    is why the repository is now part of the question — an approval identified only by a profile hash cannot say which
    repository it was for.

    An unreadable record proves nothing, so it is treated as stale (fail closed); a record written before this rule is
    JUDGED STALE rather than guessed at by a timestamp, because a legacy record cannot prove its own repository either,
    and a tie is exactly the replay a generation exists to refuse."""
    try:
        data = read_approvals(rules_root)
    except ApprovalRecordError:
        return max(chain, 1)  # an unreadable record proves nothing: the approval is treated as stale (fail closed)
    sha = profile_sha256(profile)
    records = [record for key, record in data.items()
               if _approval_is_for(repo, key, record, sha)]
    generations = [int(record["approved_chain"]) for record in records
                   if isinstance(record.get("approved_chain"), int)
                   and not isinstance(record.get("approved_chain"), bool)]
    if generations:
        return max(0, chain - max(generations))
    if records:
        # a record exists for this repository but carries no generation: it was written before the rule. It cannot prove
        # which generation it was signed against, so it is stale rather than replayed on a clock's word.
        return max(chain, 1)
    # A gate caller names its repository. If its earlier snapshot no longer has matching authority, another approval
    # replaced it; missing authority cannot refresh that snapshot. Only an intentional direct owner call omits repo.
    return max(chain, 1) if repo is not None else 0


def _approval_is_for(repo: Optional[str], key: str, record: Any, sha: str) -> bool:
    """Whether one approvals entry is an authority over THIS profile, signed for THIS repository."""
    if not key.startswith(PROFILE_KEY_PREFIX) or not isinstance(record, dict):
        return False
    if record.get("sha256") != sha:
        return False
    if repo is None:
        return True  # a caller that names no repository asks for any record's authority (the legacy direct call)
    return key == f"{PROFILE_KEY_PREFIX}{repo}" or key.startswith(f"{PROFILE_KEY_PREFIX}{repo}#")


def _legacy_approval_generation(rules_root: Path, data: dict[str, Any], sha: str, chain: int) -> int:
    """An approval written before the generation rule cannot prove which repository or generation it was signed against,
    so a legacy record is treated as stale: the replay a generation exists to refuse must not be decided by a clock."""
    return max(chain, 1)


def acceptance(rules_root: Path, profile: dict[str, Any], *, approved_by: Optional[str] = None,
               approved_content: Optional[dict[str, Any]] = None, at: Optional[str] = None,
               repo: Optional[str] = None) -> dict[str, Any]:
    """The one acceptance decision (F-009), under the baseline lock end to end: the baseline is read inside the lock, so an
    interleaved writer's stronger link is never overwritten by a decision made against a stale read.

    The floor is the freshly-read accepted baseline. The owner's approved content is the floor only when no chain exists yet
    (the migration input). Not weaker than the floor: accepted, and the baseline advances atomically (the trusted service's
    write, not the owner's approval). Weaker: refused with the safer alternatives, unless the owner explicitly approved this
    exact profile (``approved_by`` names the owner of THAT profile) — an owner weakening runs, is reported as an override,
    and NEVER lowers the accepted baseline. The first profile needs the owner, and that first approval both records the
    approval and writes the chain's first link: an acceptance that reported success with nothing stored left the next
    profile judged against no floor at all. ``repo`` names the repository whose approval authority is consulted (R04): an
    approval signed for another repository never refreshes this one."""
    root = Path(rules_root)
    owner = str(approved_by or "")
    owner_approval = bool(owner) and not owner.startswith(("cosmos", "agent"))
    with _exclusive(baseline_path(root).with_name("accepted.lock")):
        previous = read_baseline(root)
        sha = profile_sha256(profile)
        decision: dict[str, Any] = {"profile": sha, "accepted": False, "advanced": False, "owner_override": False,
                                    "chain": previous["chain"] if previous else 0, "floor_sha256": None,
                                    "findings": [], "alternatives": []}
        if previous is not None and previous["accepted_sha256"] == sha:
            decision.update({"accepted": True, "floor_sha256": previous.get("floor_sha256"),
                             "detail": "the accepted baseline is this profile"})
            return decision
        # the migration input is content the vault was handed, so it must be a profile: an unparseable one fails closed
        # with a clear reason instead of crashing inside the comparison (or seeding a chain from nothing)
        if previous is None and approved_content is not None and not isinstance(approved_content, dict):
            raise BaselineError(f"the owner's approved profile content is not a profile "
                                f"({type(approved_content).__name__}); the migration input cannot seed the accepted "
                                f"baseline — repair the approval record from an elevated prompt")
        # the floor is the fresh link; the owner's content only seeds an empty chain and never resets a stored one
        floor = previous["accepted"] if previous is not None else approved_content
        decision["floor_sha256"] = profile_sha256(floor) if floor is not None else None
        if floor is None:
            if not owner_approval:
                decision["detail"] = "no profile was ever approved on this machine: the owner approves the first profile"
                return decision
            # The owner's FIRST approval is also the chain's first link: without it an acceptance reported success while
            # nothing was stored, and the next profile was judged against no floor at all.
            try:
                record, moved = _advance_locked(root, previous, profile, by=owner, floor=profile, at=at)
            except OSError as exc:  # fail closed: an acceptance that cannot be recorded is not an acceptance
                raise BaselineError(f"the accepted baseline could not be advanced ({exc}); the trusted service must be able "
                                    f"to write {baseline_path(root)}") from exc
            decision.update({"accepted": True, "advanced": moved, "chain": record["chain"],
                             "detail": f"the owner approved this exact profile and it is the accepted baseline's first link "
                                       f"(chain {record['chain']}, {record['accepted_sha256'][:12]})"})
            return decision
        weak = profile_rules.weakenings(floor, profile)
        if weak and not owner_approval:
            decision.update({"findings": [w["reason"] for w in weak], "alternatives": [w["alternative"] for w in weak],
                             "detail": f"weaker than the accepted profile ({decision['floor_sha256'][:12]})"})
            return decision
        if weak:  # the owner's explicit approval runs the weaker profile; the accepted baseline never lowers
            findings, alternatives = [w["reason"] for w in weak], [w["alternative"] for w in weak]
            if previous is None:
                # An empty chain with a migration floor: the first link is the FLOOR, never the weaker profile, so the
                # chain starts at the strongest content the vault was handed. The owner's override still runs it.
                try:
                    record, _moved = _advance_locked(root, previous, floor, by=owner, floor=floor, at=at)
                except OSError as exc:
                    raise BaselineError(f"the accepted baseline could not be advanced ({exc}); the trusted service must be "
                                        f"able to write {baseline_path(root)}") from exc
                decision.update({"accepted": True, "owner_override": True, "chain": record["chain"],
                                 "floor_sha256": record["floor_sha256"], "findings": findings,
                                 "alternatives": alternatives,
                                 "detail": f"the owner approved this weaker profile explicitly (by {owner}); it runs as an "
                                           f"override and the accepted baseline starts at chain {record['chain']} "
                                           f"({record['accepted_sha256'][:12]}), never below the migration floor"})
                return decision
            # R04: an override needs a NEW owner approval, and freshness is bound to the repository and the accepted
            # generation, never to a wall clock. An approval whose recorded generation is older than the chain's
            # current one is authority the chain has already moved past: re-running it replays an approval that was
            # consumed by a later acceptance, including one recorded inside the same second.
            stale = approval_generation(root, profile, previous["chain"], repo=repo) > 0
            if stale:
                replay = (f"the owner's approval of this profile predates the accepted generation "
                          f"(chain {previous['chain']}): running it again would replay authority the chain has "
                          f"already moved past, so a NEW owner approval is required")
                decision.update({"findings": [replay, *findings], "alternatives": alternatives,
                                 "detail": f"{replay} (the owner approves it from a terminal with `cosmos gate "
                                           f"approve-profile --by <name>`)"})
                return decision
            decision.update({"accepted": True, "owner_override": True, "findings": findings, "alternatives": alternatives,
                             "detail": f"an override ran (by {owner}) and the accepted baseline stays at chain "
                                       f"{previous['chain']} ({previous['accepted_sha256'][:12]}): the owner approved this "
                                       f"weaker profile explicitly, and an override never lowers the stored chain"})
            return decision
        by = owner if owner_approval else f"cosmos: not weaker than {decision['floor_sha256'][:12]}"
        try:
            record, moved = _advance_locked(root, previous, profile, by=by, floor=floor, at=at)
        except BaselineRefused as refused:  # an interleaved writer advanced to something this profile is weaker than
            decision.update({"findings": refused.findings, "alternatives": refused.alternatives,
                             "detail": "another acceptance advanced the baseline first"})
            return decision
        except OSError as exc:  # fail closed: an acceptance that cannot be recorded is not an acceptance
            raise BaselineError(f"the accepted baseline could not be advanced ({exc}); the trusted service must be able to "
                                f"write {baseline_path(root)}") from exc
        decision.update({"accepted": True, "advanced": moved, "chain": record["chain"],
                         "detail": f"accepted; the accepted baseline is chain {record['chain']} "
                                   f"({record['accepted_sha256'][:12]})"})
        return decision


def baseline_summary(gate_home: Path) -> dict[str, Any]:
    """The accepted baseline for the operator's report (no profile content: the hash, the chain and who advanced it)."""
    root = rules_home(gate_home)
    path = baseline_path(root)
    try:
        record = read_baseline(root)
    except BaselineError as exc:
        return {"state": "broken", "path": str(path), "detail": str(exc)}
    if record is None:
        return {"state": "absent", "path": str(path), "detail": "the service has not accepted a profile yet"}
    return {"state": "accepted", "path": str(path), "chain": record["chain"], "sha256": record["accepted_sha256"],
            "previous_sha256": record.get("previous_sha256"), "at": record.get("at"), "by": record.get("by")}


def baseline_boundary(rules_root: Path, service_sid: Optional[str] = None,
                      agent_sid: Optional[str] = None) -> dict[str, Any]:
    """Judge the accepted-profile baseline's folder AND the records in it: an agent session may read them and never change
    them; the trusted service (``service_sid``, default the installation's COSMOS_VAULT_SERVICE_SID) must be able to
    create, replace and read them, or the baseline cannot advance. A sealed, owner-only baseline is refused: its chain
    would stop moving.

    The folder alone is not the proof: a live chain advances by replacing the existing accepted.json and taking its lock,
    so every existing record is judged for the service too — read, write and replace (delete) — and for the agent, which
    may hold nothing that changes a record. A record the vault does not own (a link, a hard link, any non-regular file) is
    reported rather than read, so a repointed record can never look like a sealed baseline.

    Two identities, never one token: the agent side is judged from the agent identity (``agent_sid``, default the
    installation's COSMOS_VAULT_AGENT_SID), and the service side from the service's own identity. Inside the trusted
    service the caller's token is the service's, so a service's legitimate write access can never be reported as an
    agent's, and a caller with no agent identity declared is not judged at all rather than mis-judged."""
    directory = baseline_path(rules_root).parent
    service_sid = service_sid or service_identity()
    agent_sid = agent_sid or agent_identity()
    if not directory.is_dir():
        return {"state": "absent", "path": str(directory), "findings": [],
                "detail": "the baseline folder does not exist yet; the installer creates it with the service's DACL"}
    if os.name != "nt":
        findings = []
        agent = _posix_principal(agent_identity())
        service = _posix_principal(service_sid)
        for target in [directory, *directory.iterdir()]:
            problem = _object_problem(target)
            if problem:
                findings.append(f"{target}: {problem}")
                continue
            info = target.stat()
            if info.st_uid == agent[0] or _posix_permissions(info, agent) & 2:
                findings.append(f"{target}: the declared agent may modify the baseline")
            required = 7 if target.is_dir() else 6
            if _posix_permissions(info, service) & required != required:
                findings.append(f"{target}: the declared service cannot read/write the baseline")
        return {"state": "broken" if findings else "service-writable", "path": str(directory), "findings": findings,
                "detail": "POSIX: the baseline folder is owned by root:cosmos with the service in the group"}
    acl = _acl()
    agent, unjudged = agent_mask(directory, agent_sid)
    service = acl.sid_rights(directory, service_sid) if service_sid else 0
    verdict = acl.baseline_verdict(agent, service)
    try:
        files = sorted(directory.iterdir(), key=str) if directory.is_dir() else []
    except PermissionError:
        files = []  # the agent cannot even list the accepted store: there is nothing there it could change
    findings = list(verdict["findings"])
    if unjudged:
        findings.append(unjudged)
    changed = acl.FILE_WRITE_DATA | acl.DELETE | acl.WRITE_DAC | acl.WRITE_OWNER
    for path in files:
        problem = record_problem(path)
        if problem:
            findings.append(f"{path}: {problem}")
        mask, why = agent_mask(path, agent_sid)
        if why:
            findings.append(why)
        elif mask & changed:
            findings.append(f"{path}: an agent session may change the accepted baseline file")
        if service_sid and not problem:
            rights = acl.sid_rights(path, service_sid)
            missing = [name for name, bit in acl.BASELINE_SERVICE_RIGHTS.items() if not rights & bit]
            if missing:
                findings.append(f"{path}: the trusted service cannot {', '.join(missing)} the existing baseline record "
                                "(an owner-only record stops the chain from advancing)")
    if not service_sid:
        findings.append("the installation does not name the trusted service identity (COSMOS_VAULT_SERVICE_SID), so the "
                        "baseline cannot be shown to be service-writable")
    state = "service-writable" if not findings else ("broken" if any(("agent session may" in f) or ("cannot be judged" in f)
                                                     for f in findings) else "owner-only")
    return {"state": state, "path": str(directory), "findings": findings[:6], "service_sid": service_sid,
            "agent_sid": agent_sid,
            "detail": "the trusted service may advance the baseline and an agent session may only read it" if not findings
                      else f"the baseline folder is {state}: the service must be able to advance it"}


# --- the owner's approval records: one locked, atomic transaction (F-009; R05) -----------------------------------------

class ApprovalRecordError(RuntimeError):
    """The approval record cannot be read or is not a record. The caller fails closed: an approvals file it cannot parse
    is not an empty one, because treating it as empty would silently drop every owner approval it holds."""


def approvals_path(rules_root: Path) -> Path:
    """The one file that holds the owner's per-SHA profile approvals and every other approval record (the gate's
    ``approvals_file()`` names the same path, so the lock below covers the gate's writes too)."""
    return Path(rules_root) / APPROVALS


def approvals_lock_path(rules_root: Path) -> Path:
    """The dedicated advisory lock beside the approvals record. An approval is a read-compare-write over a shared file:
    without one writer, two concurrent approvals interleave and one of them is lost (and a reader can observe a
    half-written file). One lock beside the record serialises them all."""
    return approvals_path(rules_root).with_name(APPROVALS_LOCK)


def read_approvals(rules_root: Path) -> dict[str, Any]:
    """Every approval record, or {} when the owner has approved nothing yet. A record the vault does not own (a link or
    any other non-regular file) and a record that does not parse are errors, never empty ones."""
    path = approvals_path(rules_root)
    problem = record_problem(path)
    if problem:
        raise ApprovalRecordError(f"{problem}; the approval record is the owner's authority and is repaired from an "
                                  f"elevated prompt")
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ApprovalRecordError(f"the approval record at {path} cannot be read ({exc}); repair it from an elevated "
                                  f"prompt") from exc
    if not isinstance(data, dict):
        raise ApprovalRecordError(f"the approval record at {path} is not a record of approvals "
                                  f"({type(data).__name__})")
    return data


@contextlib.contextmanager
def locked_approvals(rules_root: Path, write: bool = True) -> Iterator[dict[str, Any]]:
    """One approval write at a time, and atomic: the record is read under the lock, the caller mutates it, and the block
    writes it back with a replace beside the target. A concurrent approval is never lost (each writer merges into what
    the previous one left), a reader sees the old file or the new one — never half of either — and an unrelated record
    (another repo's profile approval, the override ledger, the accepted baseline) survives every write. A body that
    raises writes nothing, so a failed approval transaction leaves the owner's authority exactly as it was.

    ``write=False`` is a READ-ONLY inspection: nothing is written, and the transaction does not even create the lock file
    a writer would. An inspection (a dry run, a status check) must never touch the owner's authority records — not the
    bytes, not the lock, not the modification time."""
    root = Path(rules_root)
    path = approvals_path(root)
    if not write:
        yield read_approvals(root)
        return
    with _exclusive(approvals_lock_path(root)):
        data = read_approvals(root)
        published = False
        try:
            yield data
            published = True
        finally:
            if published:
                _write_json_atomic(path, data)


# --- protected roots: what runs the gate must sit where an agent cannot replace it (F-009; X-110) ----------------------

ANCHOR_FOLDER = "Cosmos"
WINDOWS_ANCHOR_PARENTS = ("Program Files", "Program Files (x86)", "ProgramData")
POSIX_ANCHORS = ("/var/lib/cosmos", "/etc/cosmos", "/opt/cosmos")


def is_protected_parent(parent: Path) -> bool:
    """Whether a proposed installation parent is an OS-managed anchor: a ``Cosmos`` directory directly under Program Files,
    Program Files (x86) or ProgramData on Windows, or one of the OS-owned roots on Linux.

    The installer (``tools/cosmos_vault_bundle.build``) and this validator share the predicate, so a layout the installer
    generates can never be judged ``unprotected`` here, and a directory an ordinary session can create always is."""
    resolved = Path(parent)
    if os.name == "nt":
        return any(os.path.normcase(os.path.abspath(resolved)) == os.path.normcase(str(anchor))
                   for anchor in trusted_anchors())
    return resolved.as_posix() in POSIX_ANCHORS


def trusted_anchors() -> tuple[Path, ...]:
    """The OS-managed anchors the installer relocates the trusted roots into: created by an elevated administrator, out of
    an agent session's reach, and never inside a user profile.

    Both are accepted, because the installer uses both: the protected runtime bundle is relocated under
    ``%ProgramFiles%\\Cosmos`` (its default ACL lets only Administrators and SYSTEM write) and the sealed data may live under
    ``%ProgramData%\\Cosmos`` (which only Administrators and SYSTEM create children in)."""
    if os.name == "nt":
        import ctypes
        found: list[Path] = []
        # OS-known folders, not environment variables or an arbitrary directory named "Program Files".
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        for folder_id in (0x23, 0x26, 0x2A):  # CommonApplicationData, ProgramFiles, ProgramFilesX86
            buffer = ctypes.create_unicode_buffer(32768)
            if shell.SHGetFolderPathW(None, folder_id, None, 0, buffer) != 0 or not buffer.value:
                continue
            anchor = Path(buffer.value) / ANCHOR_FOLDER
            if anchor not in found:
                found.append(anchor)
        if found:
            return tuple(found)
        return ()  # an unknown OS anchor is never guessed from its name
    return tuple(Path(item) for item in POSIX_ANCHORS)


def protected_roots(gate_home: Path) -> dict[str, Path]:
    """The roots that run or govern the gate: the deployed runtime copy, the logon launcher, the interpreter with its
    dependencies, and the gate's state (the bootstrap). Legacy ``~/.cosmos`` paths are migration inputs until they are
    relocated under an anchor: an owner-writable parent can replace a supposedly protected descendant."""
    home = Path(gate_home)
    return {"runtime": home / "runtime" / "code",
            "launcher": home.parent / "launchers",
            "interpreter": Path(sys.executable).resolve().parent,
            "state": home}


def _under(path: Path, anchor: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(anchor).resolve())
        return True
    except (OSError, ValueError):
        return False


# --- the protected installation: every required root, from the installation's own manifest (F-009) ---------------------

INSTALL_MANIFEST = "cosmos-install.json"
SERVICE_CONFIG = "service.json"
ROLE_ROOTS = ("rules", "accepted", "state", "credentials", "scratch", "home")
REVIEWED_FILES = ("python.exe", "Lib/site-packages/tools/cosmos_vault_worker.py",
                  "Lib/site-packages/tools/cosmos_gate.py", "Lib/site-packages/tools/cosmos_gate_holdout.py",
                  "Lib/site-packages/tools/cosmos_vault.py")


class InstallationError(RuntimeError):
    """The protected installation cannot be judged: no manifest, an unreadable or drifting one, or a configuration that
    names paths it does not own. The gate fails closed on it."""


def installation_config() -> Optional[dict[str, Any]]:
    """The protected installation's configuration: its manifest, or None when no installation is declared. An incomplete
    declaration is an error, never an empty answer: a missing manifest under a declared protected root means the service
    environment names an installation that is not there."""
    raw = os.environ.get("COSMOS_VAULT_PROTECTED_ROOT") or ""
    if not raw:
        return None
    root = Path(raw)
    manifest = root / INSTALL_MANIFEST
    if not manifest.is_file():
        raise InstallationError(f"the declared protected installation ({root}) has no {INSTALL_MANIFEST}: "
                                "incomplete installation")
    try:
        config = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InstallationError(f"the installation manifest cannot be read ({exc})") from exc
    if not isinstance(config, dict) or config.get("schema") != 1:
        raise InstallationError("the installation manifest has an unknown schema")
    runtime, data = Path(str(config.get("runtime_root") or "")), Path(str(config.get("data_root") or ""))
    if not runtime.is_absolute() or not data.is_absolute():
        raise InstallationError("the installation manifest must name absolute runtime and data roots")
    if not _under(root, runtime) or not _under(runtime, root) or runtime.resolve() != root.resolve():
        raise InstallationError(f"manifest drift: the manifest names runtime {runtime}, not the declared root {root}")
    return config


def installation_roots(config: dict[str, Any]) -> dict[str, Path]:
    """EVERY root the installation requires: the runtime (trusted code, interpreter and launcher configuration), each
    declared dependency, and each protected data role. One sealed root never compensates for a missing or writable sibling.

    The roots are the paths the manifest DECLARES, kept in their original spelling: a root that only resolves to the
    protected one through a link is not the protected root (R06). The caller checks the spelling against the anchor before
    resolving."""
    runtime = Path(config["runtime_root"])
    data = Path(config["data_root"])
    roots: dict[str, Path] = {"runtime": runtime, "interpreter": runtime / "python.exe",
                              "service": runtime / SERVICE_CONFIG}
    for index, dependency in enumerate(config.get("dependency_dirs") or []):
        path = Path(str(dependency))
        key = f"dependency:{path.name or index}"
        if key in roots:
            key = f"{key}:{index}"
        roots[key] = path
    for role in ROLE_ROOTS:
        roots[role] = data / role
    return roots


def anchor_of(root: Path, anchors: tuple[Path, ...]) -> Optional[Path]:
    """The anchor a root sits under, judged on the path the manifest wrote (not on a link-resolved one): a root that
    reaches an anchor only by following a link is not under it (R06)."""
    return next((anchor for anchor in anchors if _under_declared(root, anchor)), None)


def _under_declared(path: Path, anchor: Path) -> bool:
    """Whether ``path`` is the anchor or below it, comparing the DECLARED segments. ``relative_to`` is case-sensitive on
    Windows, and a manifest may name a path in any case, so the comparison is case-insensitive the way the OS is.
    No reparse point is followed, so a link cannot make an unanchored root look anchored."""
    try:
        relative = Path(path).relative_to(Path(anchor))
        return True
    except (OSError, ValueError):
        pass
    try:  # the OS compares names case-insensitively; the declared segments must agree with the anchor's
        return os.path.normcase(str(Path(path))).startswith(
            os.path.normcase(str(Path(anchor))).rstrip("/\\") + os.sep)
    except (OSError, ValueError):
        return False


def installation_problems(config: dict[str, Any], gate_home: Optional[Path] = None) -> list[str]:
    """Drift, escapes and incompleteness: the reviewed launcher configuration must be the reviewed manifest, every declared
    dependency must live inside the runtime as a distinct directory, every reviewed file must be present AND the reviewed
    bytes, no required root may be a link, and the gate must run from this installation's own state (R06)."""
    problems: list[str] = []
    runtime = Path(config["runtime_root"]).resolve()
    data = Path(config["data_root"]).resolve()
    declared: list[Path] = []
    for dependency in config.get("dependency_dirs") or []:
        path = Path(str(dependency))
        if not path.is_absolute() or not _under(path, runtime):
            problems.append(f"a declared dependency escapes the protected runtime: {path}")
            continue
        if _is_reparse(path):
            problems.append(f"a declared dependency is a link or reparse point: {path}")
        if not path.is_dir():
            problems.append(f"a declared dependency is not a directory: {path}")
            continue
        if any(path == other or path.is_relative_to(other) for other in declared):
            problems.append(f"a declared dependency is not a distinct root (it is inside another one): {path}")
        declared.append(path)
    service = runtime / SERVICE_CONFIG
    if not service.is_file():
        problems.append("the installation has no reviewed service configuration")
    else:
        try:
            other = json.loads(service.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            problems.append("the reviewed service configuration cannot be read")
        else:
            if other != config:
                problems.append("manifest drift: the service configuration differs from the reviewed install manifest")
    for relative in REVIEWED_FILES:
        root = runtime / relative
        if _is_reparse(root):
            problems.append(f"a reviewed file is a link or reparse point: {relative}")
        elif not root.is_file():
            problems.append(f"incomplete installation: missing {relative}")
    reviewed = config.get("files")
    if isinstance(reviewed, dict):
        missing, changed = [], []
        for relative, digest in reviewed.items():
            root = runtime / relative
            if _is_reparse(root) or not root.is_file():
                missing.append(relative)
                continue
            try:
                actual = hashlib.sha256(root.read_bytes()).hexdigest()
            except OSError as exc:
                changed.append(f"{relative} ({type(exc).__name__})")
                continue
            if actual != digest:
                changed.append(relative)
        if missing:
            problems.append(f"incomplete installation: {len(missing)} reviewed file(s) are missing "
                            f"(first: {missing[0]})")
        if changed:
            problems.append(f"the installed bytes differ from the reviewed tree: {len(changed)} file(s) "
                            f"(first: {changed[0]})")
    if gate_home is not None:
        home = Path(gate_home).resolve()
        if home != (data / "state").resolve():
            problems.append(f"the gate runs from {home}, not the installation's protected state {data / 'state'}")
    # a nested reparse point anywhere below the protected runtime (R06): the top level is only what an agent replaces
    # FIRST, and a module linked in one directory deeper is the module that runs
    nested = _nested_reparse(runtime, limit=1)
    if nested:
        problems.append(f"a nested reparse point below the protected runtime: {nested[0]}")
    return problems


def _nested_reparse(root: Path, limit: int = 1) -> list[str]:
    """Every reparse point below ``root`` (the root itself excluded), bounded by ``limit``. An object that cannot be
    listed is not reported as a link: it is the deep walk's failure to report, and this function only walks what the
    OS lets it enumerate."""
    root = Path(root)
    found: list[str] = []
    stack = [root]
    while stack and len(found) < limit:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue  # an unreadable directory is the deep walk's finding, not a false negative here
        for entry in entries:
            path = Path(entry.path)
            if _is_reparse(path):
                found.append(str(path))
            elif entry.is_dir(follow_symlinks=False):
                stack.append(path)
            if len(found) >= limit:
                break
    return found


def deep_tree_problems(root: Path, agent_sid: Optional[str] = None, max_findings: int = 6) -> list[str]:
    """Every writable object below a protected root, judged for the agent identity (R06).

    The first level of a protected root is not the whole tree: a runtime holds thousands of files, and a writable module
    anywhere below it is a module an agent session can swap for its own. The walk is the OS's own enumeration, so a
    directory that cannot be listed is a refusal (never a silent pass: an unreadable directory is exactly where an agent
    would hide a replacement), and a nested reparse point is reported at its path. ``max_findings`` bounds the report."""
    root = Path(root)
    if _is_reparse(root):
        return [f"{root}: the protected root itself is a link or reparse point"]
    if os.name != "nt":
        findings: list[str] = []
        checked = 0
        for current, directories, files in os.walk(root):
            checked += len(directories) + len(files)
            for name in directories + files:
                path = Path(current) / name
                info = path.stat()
                if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                    findings.append(f"{path}: group or other may write it (mode {stat.filemode(info.st_mode)})")
                elif path.is_symlink():
                    findings.append(f"{path}: a nested reparse point")
            if len(findings) >= max_findings:
                break
        return findings[:max_findings]
    acl = _acl()
    change = sum(acl.MODIFY_RIGHTS.values()) | acl.FILE_DELETE_CHILD
    findings = []
    checked = 0
    stack = [root]
    while stack and len(findings) < max_findings:
        current = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda entry: entry.path)
        except OSError as exc:
            findings.append(f"{current}: the protected tree cannot be enumerated ({type(exc).__name__}); "
                            f"an unreadable directory is a refusal, never a silent pass")
            continue
        for entry in entries:
            checked += 1
            if _is_reparse(Path(entry.path)):
                findings.append(f"{entry.path}: a nested reparse point below the protected root")
                continue
            try:
                path = Path(entry.path)
                # the AGENT identity is the one the installation declares: the judge is the trusted service, and it
                # cannot expand an agent session's token (nor may its own rights stand in for one)
                mask = acl.sid_rights(path, agent_sid) if agent_sid else 0
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
            except OSError as exc:
                findings.append(f"{entry.path}: cannot be judged ({type(exc).__name__})")
                continue
            can = [name for name, bit in acl.MODIFY_RIGHTS.items() if mask & bit]
            if entry.is_dir(follow_symlinks=False) and mask & acl.FILE_DELETE_CHILD:
                can.append("delete a child")
            if can:
                findings.append(f"{entry.path}: an agent session may {', '.join(can)}")
    return findings[:max_findings]


def _is_reparse(path: Path) -> bool:
    """A symlink, junction or any other reparse point: never followed, never judged as what it replaces."""
    path = Path(path)
    try:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            return True
        info = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def installation_status(gate_home: Path, config: dict[str, Any], trusted_owners: Optional[tuple[str, ...]] = None,
                        anchors: Optional[tuple[Path, ...]] = None,
                        agent_sid: Optional[str] = None) -> dict[str, Any]:
    agent_sid = agent_sid or agent_identity()
    """Judge a declared installation: every required root exists, sits under an OS-managed anchor (or a sealed root the
    caller names), is not a link, is out of an agent session's reach, and has no replacement-capable ancestor. Missing,
    drifting, escaping or incomplete configurations are broken, never sealed."""
    anchors = anchors or trusted_anchors()
    roots = installation_roots(config)
    entries: dict[str, dict[str, Any]] = {}
    broken: list[str] = []
    findings: list[str] = list(installation_problems(config, gate_home))
    if findings:
        broken.append("manifest")
    for name, root in roots.items():
        entry: dict[str, Any] = {"path": str(root), "exists": root.exists(), "anchor": None, "state": "missing",
                                 "findings": []}
        if not entry["exists"]:
            entry["state"] = "missing"
            entry["findings"].append("required by the installation and missing")
            broken.append(name)
            entries[name] = entry
            continue
        target = root if root.is_dir() else root.parent
        # the anchor is judged on the DECLARED path (R06): a root that reaches an anchor only through a link is not
        # under it, and a required root that is itself a link is a reparse point, not a root
        anchor = anchor_of(target, anchors)
        if anchor is None:
            entry["state"] = "unprotected"
            entry["findings"].append("not under an OS-managed anchor: an owner-writable parent can replace it")
            broken.append(name)
            entries[name] = entry
            continue
        if _is_reparse(target):
            entry["state"] = "broken"
            entry["findings"].append("the required root is a link or reparse point: the protected root is a real "
                                     "directory, not a path that resolves through one")
            broken.append(name)
            entries[name] = entry
            continue
        entry["anchor"] = str(anchor)
        try:
            report = boundary(target, trusted_owners, anchor, shallow=True, agent_sid=agent_sid,
                              transient_children=(name == "scratch"))
        except OSError as exc:
            entry["state"] = "broken"
            entry["findings"].append(f"the boundary could not be checked: {exc}")
            broken.append(name)
        else:
            entry["state"] = "sealed" if report["ok"] else "broken"
            entry["findings"] = report["findings"][:6]
            if not report["ok"]:
                broken.append(name)
        # the deep scan (R06): the first level is what an agent replaces first, but a protected runtime holds thousands
        # of files, and a writable module ANYWHERE below the root is a module the agent can swap. Enumeration that fails
        # is a refusal, never a silent pass, and a nested reparse point is reported where it is.
        if name in ("runtime", "interpreter") or name.startswith("dependency:"):
            deep = deep_tree_problems(target, agent_sid, max_findings=6)
            if deep:
                entry["findings"] = [*entry["findings"], *deep][:8]
                entry["state"] = "broken"
                if name not in broken:
                    broken.append(name)
        entries[name] = entry
    state = "broken" if broken else "sealed"
    detail = ("every required root of the protected installation exists, sits under an OS-managed anchor and is out of an "
              "agent session's reach" if state == "sealed" else
              f"the protected installation is broken: {', '.join(dict.fromkeys(broken))}")
    return {"state": state, "home": str(Path(gate_home)), "roots": entries,
            "findings": [*findings, *[f"{name} ({entry['path']}): {finding}" for name, entry in entries.items()
                                      for finding in entry["findings"]]][:12],
            "broken": broken, "anchors": [str(anchor) for anchor in anchors], "detail": detail,
            "installation": {"runtime_root": config["runtime_root"], "data_root": config["data_root"],
                             "tree_sha256": config.get("tree_sha256")}}


def roots_status(gate_home: Path, trusted_owners: Optional[tuple[str, ...]] = None,
                 roots: Optional[dict[str, Path]] = None, anchors: Optional[tuple[Path, ...]] = None,
                 agent_sid: Optional[str] = None) -> dict[str, Any]:
    agent_sid = agent_sid or agent_identity()
    """Judge every protected root: under an OS-managed anchor, out of an agent session's reach, with no ancestor above it
    that an agent session could replace. ``legacy`` names the user-writable paths still trusted (migration inputs);
    ``broken`` names a root that is anchored but reachable. ``roots`` and ``anchors`` let the installer and the tests judge
    a planned layout before it is created."""
    roots = roots or protected_roots(gate_home)
    anchors = anchors or trusted_anchors()
    entries: dict[str, dict[str, Any]] = {}
    legacy: list[str] = []
    broken: list[str] = []
    for name, root in roots.items():
        entry: dict[str, Any] = {"path": str(root), "exists": root.exists(), "anchor": None, "state": "absent",
                                 "findings": []}
        if entry["exists"]:
            anchor = next((a for a in anchors if _under(root, a)), None)
            if anchor is None:
                entry["state"] = "legacy"
                legacy.append(name)
                entry["findings"].append("a user-writable path: a migration input, not a trusted root until it is "
                                         "relocated under an OS-managed anchor")
            else:
                entry["anchor"] = str(anchor)
                try:
                    report = boundary(root, trusted_owners, anchor, shallow=True, agent_sid=agent_sid)
                except OSError as exc:  # fail closed
                    entry["state"] = "broken"
                    entry["findings"].append(f"the boundary could not be checked: {exc}")
                    broken.append(name)
                else:
                    entry["state"] = "sealed" if report["ok"] else "broken"
                    entry["findings"] = report["findings"][:6]
                    if not report["ok"]:
                        broken.append(name)
        entries[name] = entry
    if broken:
        state = "broken"
    elif legacy:
        state = "legacy"
    elif any(entry["state"] == "sealed" for entry in entries.values()):
        state = "sealed"
    else:
        state = "absent"
    findings = [f"{name} ({entry['path']}): {finding}" for name, entry in entries.items()
                for finding in entry["findings"]]
    detail = {"sealed": "every protected root sits under an OS-managed anchor, out of an agent session's reach",
              "legacy": f"still trusted from user-writable paths (migration inputs): {', '.join(legacy)}",
              "broken": f"a protected root is reachable by an agent session: {', '.join(broken)}",
              "absent": "no protected root exists"}[state]
    return {"state": state, "roots": entries, "findings": findings[:12], "legacy": legacy, "broken": broken,
            "anchors": [str(anchor) for anchor in anchors], "detail": detail}


# --- the weakening detector (H-06) --------------------------------------------------------------------------------------

def detect_weakening(approved: Optional[dict[str, Any]], live: dict[str, Any]) -> dict[str, Any]:
    """Compare the live profile with the owner-approved one (the content held in the sealed approvals). Every weakening names
    the exact change and a safer alternative. Pure: it reads nothing and writes nothing."""
    if approved is None:
        return {"weakened": False, "baseline": False, "findings": [], "alternatives": [],
                "detail": "no approved profile to compare with: the owner approves the first profile"}
    found = profile_rules.weakenings(approved, live)
    return {"weakened": bool(found), "baseline": True,
            "findings": [{"what": "profile", "change": w["reason"]} for w in found],
            "alternatives": [w["alternative"] for w in found],
            "detail": "not weaker than the approved profile" if not found else f"{len(found)} weakening(s) refused"}


# --- command line -----------------------------------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m tools.cosmos_vault",
                                     description="Report on the Cosmos Vault. Reads only; it never changes a permission.")
    parser.add_argument("command", choices=["status"], help="status: absent, sealed or broken, with what an agent session may do")
    parser.add_argument("--home", default="", help="a vault folder to judge (default: the machine's vault)")
    args = parser.parse_args(argv)
    if args.home:
        os.environ["COSMOS_VAULT_HOME"] = args.home
    from tools import cosmos_gate as gate
    report = status(gate.gate_home())
    if os.name == "nt" and report["state"] != "absent":
        report["token"] = _acl().elevation()
    print(json.dumps(report, indent=1))
    return 0 if report["state"] in ("absent", "sealed") else 1


if __name__ == "__main__":
    sys.exit(main())
