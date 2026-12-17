"""F-009 Windows protected-runtime installer. Planning is read-only; apply is explicit.

The owner stages an independently prepared, complete Python/pywin32/Cosmos bundle in
an administrator-owned directory, reviews its tree digest, then runs this module from
that bundle in an elevated terminal. This does not elevate, prompt, copy private cases,
provision credentials, stop the legacy gate, or start a second gate.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from tools.cosmos_vault_service import SERVICE_NAME

# the identity an agent session runs as: every interactive session, including an AI agent's, is a member. The installer
# declares it in the manifest and the service environment resolves it to the agent identity it judges the boundary for,
# so the trusted service never judges its own token as the agent's.
AGENT_GROUP = "BUILTIN\\Users"

ROLE_ACCESS = {
    "runtime": {"owner": "full", "gate": "read", "agent": "read"},
    "rules": {"owner": "full", "gate": "read", "agent": "none"},
    "accepted": {"owner": "full", "gate": "full", "agent": "none"},
    "state": {"owner": "full", "gate": "full", "agent": "none"},
    "credentials": {"owner": "full", "gate": "full", "agent": "none"},
    "scratch": {"owner": "full", "gate": "full", "agent": "none"},
    "home": {"owner": "full", "gate": "full", "agent": "none"},
}


def inventory(bundle: Path) -> dict[str, str]:
    if bundle.is_symlink() or (hasattr(bundle, "is_junction") and bundle.is_junction()):
        raise ValueError("runtime bundle root cannot be a link or junction")
    bundle = bundle.resolve(strict=True)
    result = {}
    def failed(error):
        raise error
    entries = []
    for directory, children, files in os.walk(bundle, followlinks=False, onerror=failed):
        entries.extend(Path(directory) / name for name in [*children, *files])
    to_hash = []
    for item in sorted(entries):
        if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()) or getattr(item.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("runtime bundles cannot contain links or junctions")
        if not item.is_dir() and not item.is_file():
            raise ValueError("runtime bundles cannot contain special files")
        if item.is_file():
            if item.name == "pyvenv.cfg":
                raise ValueError("a venv is not a standalone protected interpreter bundle")
            if item.suffix in (".pth", "._pth"):
                for line in item.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        if line == "import pywin32_bootstrap" and any(p.is_file() for p in
                            (item.parent / "pywin32_bootstrap.py", item.parent / "win32/lib/pywin32_bootstrap.py")):
                            continue  # the protected, hashed upstream pywin32 DLL bootstrap
                        if line.startswith("import ") or not (item.parent / line).resolve().is_relative_to(bundle):
                            raise ValueError("bundle .pth files cannot execute imports or escape the runtime")
            to_hash.append((item.relative_to(bundle).as_posix(), item))
    # Only the hashing is parallel: entry collection, every validation check above and the
    # required-file check below keep their exact serial order and behaviour. Assembling in
    # sorted path order makes the returned dict byte-identical to the serial walk.
    def digest(pair):
        key, path = pair
        return key, hashlib.sha256(path.read_bytes()).hexdigest()
    with ThreadPoolExecutor(max_workers=min(8, (os.cpu_count() or 1))) as executor:
        pairs = list(executor.map(digest, to_hash))
    for key, value in sorted(pairs):
        result[key] = value
    for required in ("python.exe", "Lib/os.py", "Lib/site-packages/tools/cosmos_vault_service.py",
                     "Lib/site-packages/tools/cosmos_gate.py", "Lib/site-packages/tools/cosmos_vault_worker.py",
                     "Lib/site-packages/tools/cosmos_vault_install.py"):
        if required not in result:
            raise ValueError(f"incomplete runtime bundle: missing {required}")
    return result


def plan(bundle: Path, runtime: Path, data: Path, digest: str, gate_args: list[str],
         linux_docker: dict | None = None) -> dict:
    if not bundle.is_absolute() or not runtime.is_absolute() or not data.is_absolute():
        raise ValueError("installation paths must be explicit absolute paths")
    paths = [p.resolve() for p in (bundle, runtime, data)]
    if any(a == b or a.is_relative_to(b) for i, a in enumerate(paths) for j, b in enumerate(paths) if i != j):
        raise ValueError("bundle, runtime and data must be separate non-nested roots")
    files = inventory(bundle)
    actual = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if actual != digest:
        raise ValueError("the staged runtime tree does not match the owner-reviewed digest")
    result = {"schema": 1, "bundle": str(paths[0]), "runtime_root": str(paths[1]), "data_root": str(paths[2]),
            "tree_sha256": actual, "files": files, "gate_args": list(gate_args),
            "dependency_dirs": [str(paths[1] / part) for part in ("bin/Git/cmd", "bin/Git/bin", "bin/GitHubCLI", "Scripts")],
            "service": SERVICE_NAME, "start": "demand; not started by installation", "roles": ROLE_ACCESS,
            # the identity an agent session runs as: declared here, so the trusted service judges the boundary for it
            # instead of for its own token
            "agent_group": AGENT_GROUP}
    if linux_docker is not None:
        from tools.cosmos_gate_linux import PIPE
        import re
        if (set(linux_docker) != {"executable", "sha256", "host", "buildx", "buildx_sha256"} or
                not Path(linux_docker["executable"]).is_absolute() or
                not Path(linux_docker["buildx"]).is_absolute() or
                any(not Path(linux_docker[key]).resolve().is_relative_to(paths[1]) for key in ("executable", "buildx")) or
                not all(re.fullmatch(r"[0-9a-f]{64}", linux_docker[key]) for key in ("sha256", "buildx_sha256")) or
                not PIPE.fullmatch(linux_docker["host"])):
            raise ValueError("the Linux proof needs an exact reviewed Docker executable/digest/named-pipe endpoint")
        result["linux_docker"] = dict(linux_docker)
    return result


def acl_text(role: str, service_sid: str) -> str:
    access = ROLE_ACCESS[role]
    # OWNER RIGHTS removes the implicit WRITE_DAC grant of ownership. The ordinary
    # filtered user has no administrator allow ACE; the gate has its own service SID.
    text = "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)"
    text += f"(A;OICI;{'FA' if access['gate'] == 'full' else 'FRFX'};;;{service_sid})"
    if access["agent"] == "read":
        text += "(A;OICI;FRFX;;;BU)"
    return text


def _grant_parent_metadata(parent: Path, service_sid: str) -> None:
    """Grant the service account non-inheritable metadata read on the vault parent so pinned_parent() can inspect ancestors."""
    import win32security as security
    if parent.is_symlink() or (hasattr(parent, "is_junction") and parent.is_junction()) or getattr(parent.lstat(), "st_file_attributes", 0) & 0x400:
        raise RuntimeError(f"protected installation parent cannot be a symlink or junction: {parent}")
    from tools import cosmos_vault_acl as acl
    if (acl.rights_on(acl.sddl(parent), service_sid) & 0x120080) == 0x120080:
        return
    sid = security.ConvertStringSidToSid(service_sid)
    desc = security.GetNamedSecurityInfo(str(parent), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
    was_protected = bool(desc.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED)
    dacl = desc.GetSecurityDescriptorDacl()
    if dacl is None:
        raise RuntimeError(f"protected installation parent has a null DACL: {parent}")
    dacl.AddAccessAllowedAceEx(security.ACL_REVISION, 0, 0x120080, sid)
    flags = security.DACL_SECURITY_INFORMATION | (security.PROTECTED_DACL_SECURITY_INFORMATION if was_protected else 0)
    security.SetNamedSecurityInfo(str(parent), security.SE_FILE_OBJECT, flags, None, None, dacl, None)


def _protect(path: Path, role: str, sid: str) -> None:
    import win32security as security
    sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(acl_text(role, sid), 1)
    flags = (security.OWNER_SECURITY_INFORMATION | security.GROUP_SECURITY_INFORMATION |
             security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION)
    for target in [path, *path.rglob("*")]:
        security.SetNamedSecurityInfo(str(target), security.SE_FILE_OBJECT, flags,
                                     sd.GetSecurityDescriptorOwner(), sd.GetSecurityDescriptorGroup(),
                                     sd.GetSecurityDescriptorDacl(), None)


# add/write, delete-child, DELETE, WRITE_DAC, WRITE_OWNER: any one lets a holder replace a path component
REPLACEMENT_RIGHTS = 0x2 | 0x40 | 0x10000 | 0x40000 | 0x80000


def _protected_chain(path: Path) -> None:
    """A filtered administrator must not be able to replace any path component.

    Windows' own AccessCheck of each component's actual security descriptor, against the
    UAC-filtered token an agent session holds (cosmos_vault_acl.filtered_token); nothing is
    opened, written or re-ACLed. A parent allowing replacement defeats a protected child, so
    check to drive. A descriptor, token or check that cannot be had fails closed. (The earlier
    probe impersonated the elevated token's linked token, which Windows hands out at
    identification level, so every open failed with error 1346 in the owner's terminal.)
    """
    if any(p.is_symlink() or (hasattr(p, "is_junction") and p.is_junction()) for p in (path, *path.parents)):
        raise RuntimeError("protected installation paths cannot contain symlinks or junctions")
    from tools import cosmos_vault_acl as acl
    token = acl.filtered_token()
    try:
        for target in [path, *path.parents]:
            mask = acl.granted(target, token)
            if mask & REPLACEMENT_RIGHTS:
                raise RuntimeError(f"an agent-equivalent token can replace protected path {target} "
                                   f"(granted 0x{mask:08x})")
    finally:
        acl.close(token)


def _bootstrap(bundle: Path) -> None:
    if not all(p.resolve().is_relative_to(bundle) for p in (Path(sys.executable), Path(sys.base_prefix), Path(__file__))):
        raise RuntimeError("run the installer from the protected staged bundle, not a source checkout or host Python")


def _verify_tree(runtime: Path, spec: dict) -> None:
    actual = inventory(runtime)
    expected = dict(spec["files"])
    for name in ("service.json", "cosmos-install.json"):
        expected[name] = hashlib.sha256(json.dumps(spec, indent=2).encode("utf-8")).hexdigest()
    if actual != expected:
        raise RuntimeError("installed runtime differs from the complete owner-reviewed tree")


# OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE: Windows keeps them on a directory's entries and stores a file's without them
_CONTAINER_INHERITANCE = 0x1 | 0x2


def _verify_role(root: Path, role: str, sid: str) -> None:
    """Every object under ``root`` carries exactly the reviewed role DACL in the form Windows stores for its kind.

    A directory must hold the reviewed entries as written (inheritance flags included). A file must hold the same entries,
    in the same order, with the same types, accounts and rights, and without the container/object inheritance flags,
    which apply only to directories. Owner, group and DACL protection must match for both. Nothing else is tolerated."""
    import win32security as security
    expected = security.ConvertStringSecurityDescriptorToSecurityDescriptor(acl_text(role, sid), 1)

    def entries(sd):
        acl = sd.GetSecurityDescriptorDacl()
        return [acl.GetAce(i) for i in range(acl.GetAceCount())]

    directory_form = entries(expected)
    file_form = [((kind, flags & ~_CONTAINER_INHERITANCE), *rest) for (kind, flags), *rest in directory_form]
    for target in [root, *root.rglob("*")]:
        actual = security.GetNamedSecurityInfo(str(target), security.SE_FILE_OBJECT,
            security.OWNER_SECURITY_INFORMATION | security.GROUP_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION)
        if (actual.GetSecurityDescriptorOwner() != expected.GetSecurityDescriptorOwner() or
            actual.GetSecurityDescriptorGroup() != expected.GetSecurityDescriptorGroup() or
            not actual.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED or
            entries(actual) != (directory_form if target.is_dir() else file_form)):
            raise RuntimeError(f"protected role ACL differs at {target}")


def _seal_profile(rules: Path, sid: str, expected_sha256: str) -> str:
    """Hash-check, seal and verify the owner profile written into an installed ``rules`` role, as one step.

    A file written after its role was sealed carries inherited, unprotected entries, which ``_verify_role`` refuses.
    The profile must be the reviewed bytes before its DACL is touched, the whole role must verify after sealing, and the
    bytes must be unchanged afterwards. Any other outcome raises and nothing is reported complete."""
    target = rules / "profile.json"
    if target.is_symlink() or not target.is_file():
        raise RuntimeError(f"the installed profile is missing or not a regular file: {target}")
    if hashlib.sha256(target.read_bytes()).hexdigest() != expected_sha256:
        raise RuntimeError("installed profile differs from the reviewed profile")
    _protect(target, "rules", sid)
    _verify_role(rules, "rules", sid)
    if hashlib.sha256(target.read_bytes()).hexdigest() != expected_sha256:
        raise RuntimeError("installed profile changed during sealing")
    return expected_sha256


def seal_profile(spec: dict, expected_sha256: str) -> dict:
    """Seal the reviewed profile into a complete installation of ``spec``; never starts or stops the service."""
    if os.name != "nt":
        raise RuntimeError("Windows service installation requires Windows; no permission-bit fallback")
    if len(expected_sha256) != 64 or expected_sha256.strip("0123456789abcdef"):
        raise ValueError("the reviewed profile sha256 must be 64 lowercase hex characters")
    import win32api
    import win32con
    import win32security as security
    current = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        if not security.GetTokenInformation(current, security.TokenElevation):
            raise RuntimeError("owner must run the reviewed protected installer in an elevated terminal")
    finally:
        current.Close()
    bundle, runtime, data = (Path(spec[key]) for key in ("bundle", "runtime_root", "data_root"))
    if plan(bundle, runtime, data, spec["tree_sha256"], spec["gate_args"], spec.get("linux_docker")) != spec:
        raise ValueError("installation plan changed after review")
    _bootstrap(bundle)
    _protected_chain(bundle)
    marker = runtime / "cosmos-install.json"
    if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")) != spec:
        raise RuntimeError("the profile is sealed only into the complete installation of this reviewed plan")
    _protected_chain(runtime)
    _protected_chain(data)
    _verify_tree(runtime, spec)
    sid = security.ConvertSidToStringSid(security.LookupAccountName(None, "NT SERVICE\\" + SERVICE_NAME)[0])
    # Refuse a service whose stored descriptor does not match before writing the owner profile.
    # Verify again after sealing so concurrent service changes cannot be reported complete.
    _verify_service(spec)
    sealed = _seal_profile(data / "rules", sid, expected_sha256)
    _verify_service(spec)
    return {"profile_sealed": True, "profile_sha256": sealed, "started": False}


# The reviewed service DACL as the installer writes it, and Windows' service-specific mapping of the generic rights it uses.
# The SCM stores GENERIC_ALL as SERVICE_ALL_ACCESS (read from the installed CosmosGateVault, Block S, 2026-10-29). No other
# generic right is used, so no other mapping is assumed: an expected entry carrying one is refused rather than guessed.
SERVICE_DACL = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;RC;;;OW)(A;;LC;;;BU)"
_GENERIC_ALL, _GENERIC_RIGHTS, _SERVICE_ALL_ACCESS = 0x10000000, 0xF0000000, 0xF01FF


def _service_stored_form(entries: list) -> list:
    """The reviewed entries with generic rights mapped as the SCM stores them; principals, types, flags and order unchanged."""
    stored = []
    for (kind, flags), mask, sid in entries:
        if mask & _GENERIC_RIGHTS & ~_GENERIC_ALL:
            raise ValueError(f"no reviewed service mapping for generic rights 0x{mask & _GENERIC_RIGHTS:08x}")
        if mask & _GENERIC_ALL:
            mask = (mask & ~_GENERIC_ALL) | _SERVICE_ALL_ACCESS
        stored.append(((kind, flags), mask, sid))
    return stored


def _verify_service(spec: dict) -> None:
    import win32service as services
    import win32security as security
    from tools import cosmos_proc as proc
    manager = services.OpenSCManager(None, None, services.SC_MANAGER_CONNECT)
    service = None
    try:
        service = services.OpenService(manager, SERVICE_NAME, services.SERVICE_QUERY_CONFIG | 0x20000)
        actual = services.QueryServiceConfig(service)
        expected_command = proc.list2cmdline([str(Path(spec["runtime_root"]) / "python.exe"), "-I", "-B", "-m",
            "tools.cosmos_vault_service", str(Path(spec["runtime_root"]) / "service.json")])
        if (actual[0] != services.SERVICE_WIN32_OWN_PROCESS or actual[1] != services.SERVICE_DEMAND_START or
            actual[3] != expected_command or actual[7].casefold() != ("NT SERVICE\\" + SERVICE_NAME).casefold()):
            raise RuntimeError("installed service configuration differs from the reviewed protected command")
        sd = services.QueryServiceObjectSecurity(service, security.DACL_SECURITY_INFORMATION)
        expected = security.ConvertStringSecurityDescriptorToSecurityDescriptor(SERVICE_DACL, 1)
        def entries(descriptor):
            acl = descriptor.GetSecurityDescriptorDacl()
            return [acl.GetAce(i) for i in range(acl.GetAceCount())] if acl is not None else None
        # exactly the reviewed entries in the SCM's stored form, and a protected DACL; nothing else is tolerated
        if (entries(sd) != _service_stored_form(entries(expected)) or
                not sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED):
            raise RuntimeError("installed service controls permit an unreviewed principal")
    finally:
        if service is not None:
            services.CloseServiceHandle(service)
        services.CloseServiceHandle(manager)


def checked_dependency_dirs(spec: dict) -> list[Path]:
    """Every declared dependency directory must resolve inside the reviewed runtime root (F-009)."""
    runtime = Path(spec["runtime_root"]).resolve()
    result = []
    for dependency in spec.get("dependency_dirs") or []:
        path = Path(dependency).resolve()
        if not path.is_relative_to(runtime):
            raise ValueError(f"dependency_dirs entry outside the runtime root: {dependency}")
        result.append(path)
    return result


def apply(spec: dict) -> dict:
    """Apply an owner-reviewed plan, without starting or stopping any service.

    Existing installations are immutable: an identical plan is idempotent, and a
    different plan needs a separately reviewed upgrade rather than an in-place edit.
    """
    if os.name != "nt":
        raise RuntimeError("Windows service installation requires Windows; no permission-bit fallback")
    import win32api
    import win32con
    import win32security as security
    import win32service as services
    import pywintypes
    current = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        if not security.GetTokenInformation(current, security.TokenElevation):
            raise RuntimeError("owner must run the reviewed protected installer in an elevated terminal")
    finally:
        current.Close()
    bundle, runtime, data = (Path(spec[key]) for key in ("bundle", "runtime_root", "data_root"))
    checked = plan(bundle, runtime, data, spec["tree_sha256"], spec["gate_args"], spec.get("linux_docker"))
    if checked != spec:
        raise ValueError("installation plan changed after review")
    # Refuse an escaping dependency_dirs entry before elevation, service creation or any filesystem write.
    checked_dependency_dirs(spec)
    # The bootstrap is itself part of the reviewed, sealed staging bundle, including
    # its interpreter and base library; an elevated import from a writable checkout is refused.
    _bootstrap(bundle)
    _protected_chain(bundle)
    for parent in (runtime.parent, data.parent):
        _protected_chain(parent)
    marker = runtime / "cosmos-install.json"
    if runtime.exists() or data.exists():
        if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")) != spec:
            raise RuntimeError("refusing to overwrite an existing or partial installation")
        _protected_chain(runtime)
        _protected_chain(data)
        _verify_tree(runtime, spec)
        sid = security.ConvertSidToStringSid(security.LookupAccountName(None, "NT SERVICE\\" + SERVICE_NAME)[0])
        _verify_role(runtime, "runtime", sid)
        for role in ROLE_ACCESS:
            if role != "runtime":
                _verify_role(data / role, role, sid)
        _verify_service(spec)
        return {"installed": True, "started": False, "unchanged": True}
    from tools import cosmos_proc as proc
    command = proc.list2cmdline([str(runtime / "python.exe"), "-I", "-B", "-m", "tools.cosmos_vault_service",
                                str(runtime / "service.json")])
    manager = services.OpenSCManager(None, None, services.SC_MANAGER_CREATE_SERVICE)
    service = None
    try:
        # Demand start: no installation action can launch a second gate or run
        # candidate code before the restricted-dispatch integration is accepted.
        service = services.CreateService(manager, SERVICE_NAME, "Cosmos protected merge gate",
            services.SERVICE_ALL_ACCESS, services.SERVICE_WIN32_OWN_PROCESS, services.SERVICE_DEMAND_START,
            services.SERVICE_ERROR_NORMAL, command, None, 0, None, "NT SERVICE\\" + SERVICE_NAME, None)
        sid = security.ConvertSidToStringSid(security.LookupAccountName(None, "NT SERVICE\\" + SERVICE_NAME)[0])
        # Create roots with no ordinary-user access before copying any trusted bytes.
        attrs = pywintypes.SECURITY_ATTRIBUTES()
        attrs.SECURITY_DESCRIPTOR = security.ConvertStringSecurityDescriptorToSecurityDescriptor(acl_text("rules", sid), 1)
        import win32file
        win32file.CreateDirectory(str(runtime), attrs)
        win32file.CreateDirectory(str(data), attrs)
        shutil.copytree(bundle, runtime, dirs_exist_ok=True)
        for dependency in spec.get("dependency_dirs") or []:
            dep_path = Path(dependency)
            dep_path.mkdir(parents=True, exist_ok=True)
            _protect(dep_path, "runtime", sid)
        for role in ROLE_ACCESS:
            if role != "runtime":
                (data / role).mkdir()
                _protect(data / role, role, sid)
        encoded = json.dumps(spec, indent=2).encode("utf-8")
        (runtime / "service.json").write_bytes(encoded)
        marker.write_bytes(encoded)
        _protect(runtime, "runtime", sid)
        _protect(data, "rules", sid)
        # Reapply distinct mutable stores after sealing their common ancestor.
        for role in ROLE_ACCESS:
            if role != "runtime":
                _protect(data / role, role, sid)
        _grant_parent_metadata(runtime.parent, sid)
        if data.parent != runtime.parent:
            _grant_parent_metadata(data.parent, sid)
        service_sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            "O:BAG:BAD:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;RC;;;OW)(A;;LC;;;BU)", 1)
        services.SetServiceObjectSecurity(service, security.OWNER_SECURITY_INFORMATION |
                                          security.GROUP_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
                                          service_sd)
        _protected_chain(runtime)
        _protected_chain(data)
        _verify_tree(runtime, spec)
        _verify_role(runtime, "runtime", sid)
        for role in ROLE_ACCESS:
            if role != "runtime":
                _verify_role(data / role, role, sid)
        _verify_service(spec)
        return {"installed": True, "started": False, "unchanged": False,
                "remaining": ["owner provisions private rules/holdout and forge credential without logging contents",
                              "accept restricted gate/holdout dispatch integration",
                              "stop and disable legacy gate at its round boundary before owner starts this service"]}
    except Exception:
        # Never start a partial installation. Retain protected artifacts for diagnosis;
        # do not recursively delete unknown state or silently fall back to the old token.
        raise
    finally:
        if service is not None:
            services.CloseServiceHandle(service)
        services.CloseServiceHandle(manager)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true")
    action.add_argument("--seal-profile", metavar="SHA256",
                        help="hash-check, seal and verify the written data/rules/profile.json of a complete installation")
    args = parser.parse_args(argv)
    spec = json.loads(args.plan.read_text(encoding="utf-8"))
    checked = plan(Path(spec["bundle"]), Path(spec["runtime_root"]), Path(spec["data_root"]),
                   spec["tree_sha256"], spec["gate_args"], spec.get("linux_docker"))
    if args.seal_profile:
        print(json.dumps(seal_profile(checked, args.seal_profile), indent=2))
        return 0
    print(json.dumps(apply(checked) if args.apply else checked, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
