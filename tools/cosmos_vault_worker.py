"""F-009/H-04: run candidate binding outside the trusted holdout process.

The caller retains private expectations. Only a copied project and its task enter the child.
Windows checks receive a restricted token, private desktop and kill-on-close job; missing
primitives or privileges are errors, never a fallback to the service's unrestricted token.
"""
from __future__ import annotations

from contextlib import contextmanager

import errno
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile
import threading
import time
import uuid

_REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
_DESKTOP_LOCK = threading.Lock()  # SetProcessWindowStation is process-wide; restore it before another worker creates one.
_LAUNCH_OBSERVATION = threading.local()  # trusted parent facts, never child-writable capture metadata
OUTPUT_LIMIT_EXIT = 0xE0000001
CAPTURE_ERROR_EXIT = 0xE0000002


def _windows():
    if os.name != "nt":
        raise RuntimeError("the Windows restricted worker requires Windows; no unrestricted fallback")
    try:
        import pywintypes
        import win32api
        import win32con
        import win32event
        import win32file
        import win32job
        import win32process
        import win32security
        import win32service
    except ImportError as exc:
        raise RuntimeError("the restricted worker requires the installed pywin32 components") from exc
    return locals()


_JOB_WINSTA_ACCESS = 0x20066  # READ_CONTROL | WINSTA_EXITWINDOWS | WINSTA_ACCESSGLOBALATOMS | WINSTA_ACCESSCLIPBOARD | WINSTA_READATTRIBUTES


def restricted_token(job_sid: str):
    """OS runtime restricting SIDs enable Windows DLL/runtime startup; the unique SID gates only this job's workspace.

    Neither OS restricting SID grants access to private trust roots, sibling jobs, or privileged
    host pipes. Restricted tokens require BOTH the primary token check and at least one restricting-SID
    check to pass. TokenDefaultDacl lets the child access objects created with its own token.
    """
    api = _windows()
    security, con = api["win32security"], api["win32con"]
    source = security.OpenProcessToken(
        api["win32api"].GetCurrentProcess(),
        con.TOKEN_QUERY | con.TOKEN_DUPLICATE | con.TOKEN_ASSIGN_PRIMARY | con.TOKEN_ADJUST_DEFAULT,
    )
    try:
        owner = security.ConvertSidToStringSid(security.GetTokenInformation(source, security.TokenUser)[0])
        restrict = [(security.ConvertStringSidToSid(sid), 0)
                    for sid in ("S-1-5-32-545", "S-1-5-12", "S-1-1-0", job_sid)]
        token = security.CreateRestrictedToken(source, 1, [], [], restrict)  # DISABLE_MAX_PRIVILEGE, not WRITE_RESTRICTED
        try:
            default_dacl = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
                f"D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;{owner})(A;;GA;;;{job_sid})", 1
            ).GetSecurityDescriptorDacl()
            security.SetTokenInformation(token, security.TokenDefaultDacl, default_dacl)
            return token
        except Exception:
            token.Close()
            raise
    finally:
        source.Close()


def _workspace_acl(root: Path, job_sid: str) -> None:
    api = _windows()
    security, con = api["win32security"], api["win32con"]
    token = security.OpenProcessToken(api["win32api"].GetCurrentProcess(), con.TOKEN_QUERY)
    try:
        user = security.ConvertSidToStringSid(security.GetTokenInformation(token, security.TokenUser)[0])
    finally:
        token.Close()
    # No Users ACE: another interactive user cannot read or replace this job's input/output.
    sd = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;{user})(A;OICI;FA;;;{job_sid})(A;OICI;RC;;;OW)", 1)
    security.SetNamedSecurityInfo(str(root), security.SE_FILE_OBJECT,
                                  security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                  None, None, sd.GetSecurityDescriptorDacl(), None)


def child_environment(home: Path, parent: dict[str, str]) -> dict[str, str]:
    """Do not hand the candidate credentials, the vault location or the service's Python path.

    R09 (a disposable repository): the candidate must be able to run Git inside its own case workspace, and git's own
    configuration must be the workspace's. Two per-workspace files (``GIT_CONFIG_GLOBAL`` and ``GIT_CONFIG_SYSTEM``) are
    generated here and named in the environment, so the operator's profile, a compiled-in system config and any inherited
    credential helper are out of reach while ``git init``/``add``/``commit``/``log``/``config`` still work against a
    configuration the job owns. Nothing else is inherited from ``parent`` beyond the five system keys: no askpass, no
    credential helper, no git state and no path to the private holdout or the gate's state."""
    # Windows os.environ is case-insensitive, but dict(os.environ) has uppercase keys. Preserve the declared OS key
    # even when the caller handed us that ordinary dict; dropping SYSTEMROOT prevents managed PowerShell startup.
    lookup = {key.upper(): value for key, value in parent.items()}
    keep = {key: lookup[key.upper()] for key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "NUMBER_OF_PROCESSORS")
            if key.upper() in lookup}
    system = Path(lookup.get("SYSTEMROOT", r"C:\Windows"))
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    # R09: the job's own git configuration, generated empty: git reads this file for global and for system scope, so a
    # commit inside the case works while the operator's profile and any credential helper stay out of reach.
    git_config = home / "gitconfig"
    git_config.write_text("", encoding="utf-8")
    keep.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"),
                LOCALAPPDATA=str(home / "AppData" / "Local"), TEMP=str(home), TMP=str(home),
                PATH=str(system / "System32"), PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                CODEX_HOME=str(home / ".codex"), XDG_CONFIG_HOME=str(home / ".config"),
                XDG_DATA_HOME=str(home / ".local/share"), XDG_CACHE_HOME=str(home / ".cache"),
                GIT_CONFIG_GLOBAL=str(git_config), GIT_CONFIG_SYSTEM=str(git_config),
                GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    return keep


def runtime_environment(home: Path, protected_root: Path, dependency_dirs: list[Path]) -> dict[str, str]:
    """Dependency directories come from protected configuration, never an inherited PATH."""
    protected_root = protected_root.resolve(strict=True)
    directories = []
    for directory in dependency_dirs:
        directory = Path(directory)
        if not directory.is_absolute() or not directory.resolve(strict=True).is_relative_to(protected_root):
            raise ValueError("candidate dependencies must be explicit directories within the protected bundle")
        if not directory.is_dir():
            raise ValueError("candidate dependency path is not a directory")
        directories.append(str(directory.resolve()))
    env = child_environment(home, dict(os.environ))
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    env["PATH"] = os.pathsep.join([str(protected_root), *directories, env["PATH"],
                                   str(windows / "System32/WindowsPowerShell/v1.0")])
    return env


class CandidateOutputLimit(RuntimeError):
    def __init__(self, result):
        super().__init__("restricted candidate exceeded its captured-output bound; partial evidence retained")
        self.result = result


# CPython 3.13+ on Windows passes D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW) when os.mkdir(path, 0o700)
# is called (tempfile.mkdtemp / TemporaryDirectory / ensurepip). That protected DACL strips the parent workspace's
# inherited job_sid ACE, and OWNER RIGHTS (S-1-3-4) is never in RestrictedSids, locking the child out of its own
# temp folder. Inside a restricted Windows token (IsTokenRestricted == True) ONLY, inherit the already job-isolated
# parent DACL (which excludes BU and other jobs) instead of passing 0o700.
RESTRICTED_TEMP_SITECUSTOMIZE = """\
import os as _os

if _os.name == "nt":
    def _cosmos_install_restricted_mkdir():
        import ctypes
        from ctypes import wintypes as _wt
        if getattr(_os.mkdir, "_cosmos_restricted_patched", False):
            return
        _adv = ctypes.WinDLL("advapi32", use_last_error=True)
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.GetCurrentProcess.restype = _wt.HANDLE
        _k32.CloseHandle.argtypes = [_wt.HANDLE]
        _adv.OpenProcessToken.argtypes = [_wt.HANDLE, _wt.DWORD, ctypes.POINTER(_wt.HANDLE)]
        _adv.OpenProcessToken.restype = _wt.BOOL
        _adv.IsTokenRestricted.argtypes = [_wt.HANDLE]
        _adv.IsTokenRestricted.restype = _wt.BOOL
        token = _wt.HANDLE()
        if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            return
        try:
            if not _adv.IsTokenRestricted(token):
                return
        finally:
            _k32.CloseHandle(token)
        _orig_mkdir = _os.mkdir

        def _restricted_mkdir(path, mode=0o777, *, dir_fd=None):
            if mode == 0o700:
                mode = 0o777
            if dir_fd is None:
                return _orig_mkdir(path, mode)
            return _orig_mkdir(path, mode, dir_fd=dir_fd)

        _restricted_mkdir._cosmos_restricted_patched = True
        _os.mkdir = _restricted_mkdir

    _cosmos_install_restricted_mkdir()
"""


def _patch_restricted_mkdir() -> None:
    if os.name == "nt":
        exec(compile(RESTRICTED_TEMP_SITECUSTOMIZE, "<cosmos_restricted_mkdir>", "exec"), {})


def _exec_candidate(root: Path) -> int:
    """Restricted shim: only its own command pipes/files exist, no privileged handles.

    The trusted parent has already assigned this shim to a kill-on-close job. Its
    child inherits that job and restricted token; the shim cannot create an escape.
    """
    _patch_restricted_mkdir()
    from tools import cosmos_proc as proc
    request = json.loads((root / "execute.json").read_text(encoding="utf-8"))
    if set(request) != {"argv", "cwd", "max_output_bytes"}:
        raise ValueError("candidate execution protocol has unexpected fields")
    maximum = int(request["max_output_bytes"])
    if maximum <= 0:
        raise ValueError("candidate capture must have a positive output bound")
    used, exceeded, capture_errors = 0, False, []
    lock = threading.Lock()
    process = proc.Popen(request["argv"], cwd=request["cwd"], stdin=proc.DEVNULL,
                         stdout=proc.PIPE, stderr=proc.PIPE, close_fds=True)

    def drain(pipe, target):
        nonlocal used, exceeded
        try:
            with target.open("wb") as output:
                while chunk := pipe.read(65536):
                    with lock:
                        remaining = max(0, maximum - used)
                        output.write(chunk[:remaining])
                        used += min(remaining, len(chunk))
                        if len(chunk) > remaining:
                            exceeded = True
                            try:
                                process.kill()  # owned handle only, never another service/process
                            except OSError:
                                pass
                    output.flush()
        except Exception as exc:
            with lock:
                capture_errors.append(type(exc).__name__)
            try:
                process.kill()
            except OSError:
                pass
        finally:
            pipe.close()

    readers = [threading.Thread(target=drain, args=(pipe, root / name), daemon=True)
               for pipe, name in ((process.stdout, "stdout.bin"), (process.stderr, "stderr.bin"))]
    for reader in readers:
        reader.start()
    code = process.wait()
    for reader in readers:
        reader.join()  # parent deadline kills the whole job if a descendant keeps a pipe open
    (root / "exit.json").write_text(json.dumps({"returncode": code, "output_limit": exceeded,
                                                "capture_errors": capture_errors}), encoding="utf-8")
    return CAPTURE_ERROR_EXIT if capture_errors else OUTPUT_LIMIT_EXIT if exceeded else code


def _capture_file(root: Path, name: str, maximum: int) -> tuple[str, bool]:
    path = root / name
    if not path.exists():
        return "", False
    if (path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) or
        getattr(path.lstat(), "st_file_attributes", 0) & 0x400 or not path.resolve().is_relative_to(root.resolve())):
        raise RuntimeError("candidate capture path is a reparse point or escapes its job")
    with path.open("rb") as stream:
        captured = stream.read(maximum + 1)
    return captured[:maximum].decode("utf-8", errors="replace"), len(captured) > maximum


def _retain_evidence(root: Path, workspace: Path, maximum: int = 8 * 1024 * 1024) -> Path:
    """Copy the bounded capture out of the job workspace before anything can clean it up (R13).

    The job workspace is disposable: the gate removes it as soon as its round is over (``shutil.rmtree(workspace)``), so
    an evidence path published inside it is a path that stops existing. The capture files are copied to a directory
    in the protected service's evidence store; this is outside the OUTER job as well as a nested per-check workspace.
    A direct uninstalled caller retains beside its workspace. A failed or timed-out run keeps bounded full and partial
    streams after the gate removes its disposable copies.

    Every source is read as one validate-and-open step, exactly as the case copies read theirs: a capture file that is
    a link, or that was replaced between its validation and its open, is refused instead of copied (R02's rule applies to
    the evidence store too), so a link can never be laundered into an ordinary file inside the published evidence."""
    parent = Path(workspace).parent
    if os.environ.get("COSMOS_VAULT_REQUIRED_PROTOCOL") == "cosmos.vault.restricted/1":
        named = os.environ.get("COSMOS_GATE_HOME")
        if not named or not Path(named).is_absolute():
            raise RuntimeError("protected capture retention requires the trusted gate home")
        parent = Path(named) / "evidence/restricted"
        parent.mkdir(parents=True, exist_ok=True)
    retained = Path(tempfile.mkdtemp(prefix="cosmos-evidence-", dir=str(parent)))
    refused: list[str] = []
    for name in ("execute.json", "stdout.bin", "stderr.bin", "exit.json"):
        source = Path(root) / name
        try:
            source.lstat()
        except FileNotFoundError:
            continue  # a timeout need not have produced exit metadata or both streams
        if _is_reparse(source):
            refused.append(f"{name} (a link or reparse point)")
            continue
        try:
            stream = name.endswith(".bin")
            content, why = read_pinned(source, maximum=maximum if stream else 65536, truncate=stream)
        except OSError as exc:  # a capture the worker never wrote is simply not there
            if exc.errno != errno.ENOENT:
                refused.append(f"{name} ({type(exc).__name__})")
            continue
        if content is None:
            refused.append(f"{name} ({why})")
            continue
        (retained / name).write_bytes(content)
    if refused:
        (retained / "REFUSED.txt").write_text("\n".join(refused) + "\n", encoding="utf-8")
    return retained


def _is_reparse(path: Path) -> bool:
    """A symlink, junction or any other reparse point at one path: never followed, never copied as an ordinary file."""
    path = Path(path)
    try:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            return True
        info = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE)


@contextmanager
def pinned_parent(path: Path):
    """Keep resolution on plain ancestor directories for the whole source read.

    Windows handles deny write/delete sharing on each ancestor, preventing rename/reparse substitution. POSIX uses
    no-follow directory descriptors and opens the leaf relative to the pinned parent rather than resolving its path
    again. Before/after pathname snapshots alone cannot detect a swap followed by restoration.
    """
    path = Path(os.path.abspath(path))
    handles = []
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        info = kernel.GetFileInformationByHandleEx
        info.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        try:
            for ancestor in reversed(path.parents):
                handle = create(str(ancestor), 0x80, 1, None, 3, 0x02200000, None)
                if handle == wintypes.HANDLE(-1).value:
                    raise ctypes.WinError(ctypes.get_last_error())
                handles.append(handle)
                attributes = (wintypes.DWORD * 2)()
                if not info(handle, 9, attributes, ctypes.sizeof(attributes)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if attributes[0] & _REPARSE or not attributes[0] & 0x10:
                    raise OSError("source ancestor is not a plain directory")
            yield None
        finally:
            for handle in reversed(handles):
                close(handle)
    else:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            current = os.open(path.anchor, flags)
            handles.append(current)
            for component in path.parent.parts[1:]:
                current = os.open(component, flags, dir_fd=current)
                handles.append(current)
            yield current
        finally:
            for handle in reversed(handles):
                os.close(handle)


def read_pinned(path: Path, maximum: Optional[int] = None, truncate: bool = False) -> tuple[Optional[bytes], Optional[str]]:
    """Read one source object as a single validate-and-open step (the copy's unit of work, R02/R13).

    The object that was validated is the object that is read: its identity (device + object index) is taken before the
    open and again on the opened handle, and a link, a special file, or a replacement between the two is refused rather
    than read. Opening with ``O_NOFOLLOW`` where the platform has it means a symlink swap cannot be followed even if the
    identity check is somehow bypassed. Bytes never reach a destination the object did not vouch for."""
    path = Path(path)
    if _is_reparse(path):
        return None, f"{path.name} is a link or reparse point; refused before copying"
    try:
        validated = os.lstat(path)
    except OSError as exc:
        return None, f"{path.name} could not be read ({type(exc).__name__})"
    import stat
    if not stat.S_ISREG(validated.st_mode):
        return None, f"{path.name} is not a plain file"
    handle = None
    try:
        with pinned_parent(path) as parent:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            handle = os.open(path if parent is None else path.name, flags, **({} if parent is None else {"dir_fd": parent}))
            opened = os.fstat(handle)
            if (opened.st_dev, opened.st_ino) != (validated.st_dev, validated.st_ino):
                os.close(handle)
                handle = None
                return None, f"{path.name} was replaced between the check and the copy; refused"
    except OSError as exc:
        if handle is not None:
            os.close(handle)
        return None, f"{path.name} could not be opened ({type(exc).__name__})"
    try:
        if (opened.st_dev, opened.st_ino) != (validated.st_dev, validated.st_ino):
            return None, f"{path.name} was replaced between the check and the copy; refused"
        if getattr(opened, "st_file_attributes", 0) & _REPARSE:
            return None, f"{path.name} became a link or reparse point; refused"
        with os.fdopen(handle, "rb") as reader:
            handle = None
            content = reader.read() if maximum is None else reader.read(maximum + 1)
            if maximum is not None and len(content) > maximum and not truncate:
                return None, f"{path.name} exceeds the retained evidence bound"
            return content, None
    except OSError as exc:
        return None, f"{path.name} could not be read ({type(exc).__name__})"
    finally:
        if handle is not None:
            os.close(handle)


def permitted_executable(command: list[str], protected_root: Path,
                         system_executables: Optional[list[Path]] = None) -> Optional[str]:
    """Which executable the restricted child may run (R08), or why it may not. Two sources only: the protected bundle's
    own (the reviewed runtime), and the narrow set the installation declares as trusted system executables (the
    interpreter the gate's demos name, the PowerShell host) — a set the owner reviewed and the service host names, never
    an inherited PATH. Everything else, including anything a candidate owns, is refused."""
    if not command:
        return "no command"
    executable = Path(command[0])
    if not executable.is_absolute():
        return "a candidate command must name an absolute executable"
    try:
        resolved = executable.resolve(strict=True)
    except OSError as exc:
        return f"the candidate executable cannot be read ({type(exc).__name__})"
    protected = Path(protected_root).resolve(strict=True)
    if resolved.is_relative_to(protected):
        return None
    for allowed in system_executables or []:
        if resolved == Path(allowed).resolve(strict=True):
            return None
    return (f"the executable {resolved} is neither inside the protected runtime bundle "
            f"({protected}) nor one of the installation's trusted system executables")


def run_candidate(command: list[str], *, cwd: Path, workspace: Path, python: Path,
                  protected_root: Path, dependency_dirs: list[Path], timeout: float = 120,
                  system_executables: Optional[list[Path]] = None,
                  max_output_bytes: int = 8 * 1024 * 1024):
    """CompletedProcess-compatible gate command, with full bounded stdout/stderr.

    The bounded capture is retained OUTSIDE the job workspace (R13) before this returns
    or raises, so a failed or timed-out run keeps its full and partial streams and the published
    evidence_dir stays valid after the caller deletes the workspace. The caller owns the
    retained directory's eventual cleanup. Output overflow is a failed check, never a
    truncated success; deadline raises TimeoutExpired with retained partial output.
    """
    from tools import cosmos_proc as proc
    _windows()
    workspace, cwd = Path(workspace).resolve(strict=True), Path(cwd).resolve(strict=True)
    protected_root, python = Path(protected_root).resolve(strict=True), Path(python).resolve(strict=True)
    if cwd == workspace or not cwd.is_relative_to(workspace):
        raise ValueError("candidate working directory must be a disposable copy beneath its job workspace")
    refused = permitted_executable(command, protected_root, system_executables)
    if refused:
        raise ValueError(f"the candidate command was refused: {refused}")
    if not python.is_relative_to(protected_root) or not Path(__file__).resolve().is_relative_to(protected_root):
        raise ValueError("candidate shim and interpreter must belong to the protected runtime bundle")
    if timeout <= 0 or max_output_bytes <= 0:
        raise ValueError("candidate time and output bounds must be positive")
    job_sid = f"S-1-5-21-0-0-0-{secrets.randbits(31) + 1}"
    _workspace_acl(cwd, job_sid)
    root = Path(tempfile.mkdtemp(prefix="command-", dir=workspace))
    _workspace_acl(root, job_sid)
    env = runtime_environment(root, protected_root, dependency_dirs)
    request = {"argv": [str(part) for part in command], "cwd": str(cwd), "max_output_bytes": max_output_bytes}
    (root / "execute.json").write_text(json.dumps(request), encoding="utf-8")
    timed_out = False
    _LAUNCH_OBSERVATION.value = None
    try:
        shim_code = run_restricted([str(python), "-I", "-B", str(Path(__file__).resolve()), "--exec", str(root)],
                                   root, env, job_sid, timeout)
    except TimeoutError:
        timed_out = True
        shim_code = 124
    except Exception as exc:
        # a refused launch is a failure of its own: whatever the child left behind is retained before the job
        # workspace is cleaned up, and the published path names where it is
        retained = _retain_evidence(root, workspace, max_output_bytes)
        raise RuntimeError(f"{exc} (evidence retained at {retained})") from exc
    # R13: the bounded full and partial streams are retained here, before the caller's cleanup, and the published
    # evidence directory is the retained one — the job workspace itself is the caller's to delete.
    retained = _retain_evidence(root, workspace, max_output_bytes)
    if (retained / "REFUSED.txt").exists():
        raise RuntimeError(f"candidate evidence was refused; evidence retained at {retained}")
    stdout, stdout_overflow = _capture_file(retained, "stdout.bin", max_output_bytes)
    stderr, stderr_overflow = _capture_file(retained, "stderr.bin", max_output_bytes)
    if timed_out:
        error = proc.TimeoutExpired(command, timeout, output=stdout, stderr=stderr)
        error.evidence_dir = str(retained)
        raise error
    # The authoritative return code is observed through the OS process handle, not
    # a writable child JSON file. The child cannot forge a pass by replacing metadata.
    if shim_code == 0 and not all((root / name).is_file() for name in ("stdout.bin", "stderr.bin")):
        raise RuntimeError(f"candidate exited without complete capture files; evidence retained at {retained}")
    result = proc.CompletedProcess(command, shim_code, stdout, stderr)
    result.evidence_dir = str(retained)
    result.restricted_launch = getattr(_LAUNCH_OBSERVATION, "value", None)
    if result.restricted_launch:
        result.restricted_launch = {**result.restricted_launch, "candidate_cwd": str(cwd)}
    if (shim_code == OUTPUT_LIMIT_EXIT or stdout_overflow or stderr_overflow or
        len(stdout.encode("utf-8")) + len(stderr.encode("utf-8")) > max_output_bytes):
        raise CandidateOutputLimit(result)
    return result


def harden_trusted_process() -> None:
    """Prevent a restricted descendant from reopening its parent's full-authority token.

    Run only in the installed service host, before it creates the gate process. The
    protected default DACL is inherited by the gate's full token and its kernel objects.
    """
    api = _windows()
    security, con = api["win32security"], api["win32con"]
    token = security.OpenProcessToken(api["win32api"].GetCurrentProcess(),
                                     con.TOKEN_QUERY | con.TOKEN_ADJUST_DEFAULT)
    try:
        owner = security.ConvertSidToStringSid(security.GetTokenInformation(token, security.TokenUser)[0])
        descriptor = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;{owner})(A;;RC;;;OW)", 1)
        acl = descriptor.GetSecurityDescriptorDacl()
        security.SetSecurityInfo(api["win32api"].GetCurrentProcess(), security.SE_KERNEL_OBJECT,
                                 security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                                 None, None, acl, None)
        security.SetTokenInformation(token, security.TokenDefaultDacl, acl)
    finally:
        token.Close()


def _add_winsta_ace(security, station, sid_str: str, access_mask: int) -> None:
    """Grant one job SID non-write WindowStation access while leaving other concurrent jobs' ACEs intact."""
    sd = security.GetUserObjectSecurity(station, security.DACL_SECURITY_INFORMATION)
    dacl = sd.GetSecurityDescriptorDacl() or security.ACL()
    dacl.AddAccessAllowedAce(security.ACL_REVISION, access_mask, security.ConvertStringSidToSid(sid_str))
    sd.SetSecurityDescriptorDacl(1, dacl, 0)
    security.SetUserObjectSecurity(station, security.DACL_SECURITY_INFORMATION, sd)


def _remove_winsta_ace(security, station, sid_str: str) -> None:
    """Remove only this job SID's ACE from the logon WindowStation so overlapping workers do not clobber each other."""
    sd = security.GetUserObjectSecurity(station, security.DACL_SECURITY_INFORMATION)
    dacl = sd.GetSecurityDescriptorDacl()
    if dacl is None:
        return
    target = security.ConvertStringSidToSid(sid_str)
    kept = security.ACL()
    for idx in range(dacl.GetAceCount()):
        header, mask, ace_sid = dacl.GetAce(idx)
        if ace_sid == target:
            continue
        ace_type, ace_flags = header
        if ace_type == security.ACCESS_ALLOWED_ACE_TYPE:
            kept.AddAccessAllowedAceEx(security.ACL_REVISION, ace_flags, mask, ace_sid)
        elif ace_type == security.ACCESS_DENIED_ACE_TYPE:
            kept.AddAccessDeniedAceEx(security.ACL_REVISION, ace_flags, mask, ace_sid)
    sd.SetSecurityDescriptorDacl(1, kept, 0)
    security.SetUserObjectSecurity(station, security.DACL_SECURITY_INFORMATION, sd)


def run_restricted(command: list[str], cwd: Path, env: dict[str, str], job_sid: str, timeout: float = 120) -> int:
    """Run exactly this child tree. Handles never leak to it; job closure kills every descendant."""
    api = _windows()
    con, security = api["win32con"], api["win32security"]
    jobs, processes = api["win32job"], api["win32process"]
    from tools import cosmos_proc as proc  # formatting only; CreateProcessAsUser is the restricted launch
    token = restricted_token(job_sid)
    desktop = station = job = process = thread = None
    added_winsta_ace = created_station = False
    try:
        job = jobs.CreateJobObject(None, "")
        limits = jobs.QueryInformationJobObject(job, jobs.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= jobs.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        jobs.SetInformationJobObject(job, jobs.JobObjectExtendedLimitInformation, limits)
        attrs = api["pywintypes"].SECURITY_ATTRIBUTES()
        owner = security.ConvertSidToStringSid(security.GetTokenInformation(token, security.TokenUser)[0])
        if job_sid.casefold() == owner.casefold():
            raise ValueError("job_sid must be distinct from process owner")
        attrs.SECURITY_DESCRIPTOR = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;{owner})(A;;GA;;;{job_sid})(A;;RC;;;OW)", 1)
        name = "CosmosCheck-" + uuid.uuid4().hex
        with _DESKTOP_LOCK:
            # In Session 0 SCM already assigns a private Service-0x0-<LUID>$ station to the service process;
            # CreateWindowStation(None, ...) throws Error 5 there, so reuse the existing service station when present.
            station = api["win32service"].GetProcessWindowStation()
            winsta_name = api["win32service"].GetUserObjectInformation(station, con.UOI_NAME)
            previous = station
            if not winsta_name.casefold().startswith("service-0x"):
                station = api["win32service"].CreateWindowStation(None, 0, 0xF037F, None)  # WINSTA_ALL_ACCESS on own station
                winsta_name = api["win32service"].GetUserObjectInformation(station, con.UOI_NAME)
                created_station = True
            if winsta_name.casefold().startswith("winsta0"):
                raise RuntimeError("restricted candidate cannot run on interactive WinSta0")
            _add_winsta_ace(security, station, job_sid, _JOB_WINSTA_ACCESS)
            added_winsta_ace = True
            if created_station:
                try:
                    station.SetProcessWindowStation()
                    desktop = api["win32service"].CreateDesktop(name, 0, con.GENERIC_ALL, attrs)
                finally:
                    previous.SetProcessWindowStation()
            else:
                desktop = api["win32service"].CreateDesktop(name, 0, con.GENERIC_ALL, attrs)
        info = processes.STARTUPINFO()
        info.lpDesktop = f"{winsta_name}\\{name}"
        info.dwFlags = con.STARTF_USESHOWWINDOW
        info.wShowWindow = con.SW_HIDE
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        set_thread_error_mode = kernel32.SetThreadErrorMode
        set_thread_error_mode.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
        set_thread_error_mode.restype = wintypes.BOOL
        previous_error_mode = wintypes.DWORD()
        # Suppress Windows 16-bit/bad-image dialogs (e.g. when host error mode is 0 in pythonw) on refused launches.
        changed_error_mode = bool(set_thread_error_mode(0x8003, ctypes.byref(previous_error_mode)))
        try:
            process, thread, _pid, _tid = processes.CreateProcessAsUser(
                token, command[0], proc.list2cmdline(command), None, None, False,
                con.CREATE_NO_WINDOW | con.CREATE_SUSPENDED, env, str(cwd), info)
        finally:
            if changed_error_mode:
                set_thread_error_mode(previous_error_mode.value, ctypes.byref(wintypes.DWORD()))
        jobs.AssignProcessToJobObject(job, process)  # suspended until ownership by the kill job is established
        restricted = [security.ConvertSidToStringSid(sid) for sid, _attributes in
                      security.GetTokenInformation(token, security.TokenRestrictedSids)]
        observed_limits = jobs.QueryInformationJobObject(job, jobs.JobObjectExtendedLimitInformation)
        _LAUNCH_OBSERVATION.value = {"pid": _pid, "job_sid": job_sid, "restricted_sids": restricted,
            "assigned_job": True,
            "kill_on_close": bool(observed_limits["BasicLimitInformation"]["LimitFlags"] &
                                  jobs.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE),
            "desktop": info.lpDesktop, "started": time.monotonic()}
        processes.ResumeThread(thread)
        if api["win32event"].WaitForSingleObject(process, int(timeout * 1000)) == con.WAIT_TIMEOUT:
            raise TimeoutError(f"restricted candidate exceeded {timeout}s")
        _LAUNCH_OBSERVATION.value["finished"] = time.monotonic()
        return int(processes.GetExitCodeProcess(process))
    except api["pywintypes"].error as exc:
        raise RuntimeError(f"restricted candidate launch failed; no unrestricted retry: {exc}") from exc
    finally:
        if job is not None:
            jobs.TerminateJobObject(job, 1)
        if process is not None:
            # Also covers an AssignProcessToJobObject failure before the suspended child joined the job.
            try:
                processes.TerminateProcess(process, 1)
            except api["pywintypes"].error:
                pass
        for handle in (thread, process, job, token):
            if handle is not None:
                handle.Close()
        if desktop is not None or station is not None:
            with _DESKTOP_LOCK:
                if desktop is not None:
                    try:
                        desktop.CloseDesktop()
                    except api["pywintypes"].error:
                        pass
                if station is not None:
                    try:
                        if added_winsta_ace:
                            _remove_winsta_ace(security, station, job_sid)
                    except api["pywintypes"].error:
                        pass
                    finally:
                        if created_station:
                            station.CloseWindowStation()


def bind_candidate(candidate: Path, project_copy: Path, task: str, python: Path, workspace: Path,
                   timeout: float = 120, *, protected_root: Path, dependency_dirs: list[Path]) -> dict:
    """Trusted holdout integration point. Never pass a case dictionary or private expectations here.

    The caller compares returned items with its private expected/absent values. The project must
    already be a disposable copy; this function never reads the private holdout store.
    """
    _windows()
    workspace = Path(workspace).resolve()
    candidate, project_copy = Path(candidate).resolve(), Path(project_copy).resolve()
    for root in (candidate, project_copy):
        if root == workspace or not root.is_relative_to(workspace):
            raise ValueError("candidate and project must be disposable copies below the job workspace")
        for path in [root, *root.rglob("*")]:
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()) or not path.resolve().is_relative_to(root):
                raise ValueError("candidate workspace must not contain links to objects outside its copy")
    job_sid = f"S-1-5-21-0-0-0-{secrets.randbits(31) + 1}"
    for root in (candidate, project_copy):
        _workspace_acl(root, job_sid)
    with tempfile.TemporaryDirectory(prefix="binding-", dir=workspace) as temporary:
        root = Path(temporary)
        _workspace_acl(root, job_sid)
        # No private expectation, full case list, credential or vault path enters this protocol.
        request = {"candidate": str(candidate), "project": str(project_copy), "task": str(task)}
        (root / "request.json").write_text(json.dumps(request), encoding="utf-8")
        code = run_restricted([str(python), "-I", "-B", str(Path(__file__).resolve()), "--child", str(root)],
                              root, runtime_environment(root, protected_root, dependency_dirs), job_sid, timeout)
        if code != 0 or not (root / "result.json").is_file():
            raise RuntimeError(f"restricted binding failed with exit {code}")
        captured, overflow = _capture_file(root, "result.json", 8 * 1024 * 1024)
        if overflow:
            raise ValueError("candidate binding payload exceeds the bounded protocol")
        payload = json.loads(captured)
        if not isinstance(payload, dict) or not isinstance(payload.get("items", []), list):
            raise ValueError("candidate returned an invalid binding payload")
        return payload


def _child(root: Path) -> int:
    _patch_restricted_mkdir()
    request = json.loads((root / "request.json").read_text(encoding="utf-8"))
    if set(request) != {"candidate", "project", "task"}:
        raise ValueError("the candidate protocol accepts only candidate root, project copy and task")
    candidate = Path(request["candidate"]).resolve()
    sys.path.insert(0, str(candidate))
    from tools import cosmos_bind
    if not Path(cosmos_bind.__file__).resolve().is_relative_to(candidate):
        raise RuntimeError("the candidate binder did not import from the judged candidate")
    result = cosmos_bind.bind(Path(request["project"]), request["task"])
    (root / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("--child", "--exec"):
        raise SystemExit("only the trusted holdout parent may start a prepared restricted child")
    raise SystemExit((_child if sys.argv[1] == "--child" else _exec_candidate)(Path(sys.argv[2])))
