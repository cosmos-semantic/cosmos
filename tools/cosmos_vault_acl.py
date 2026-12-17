"""Windows access-control primitives for the Cosmos Vault (F-009), over ctypes (no new dependency).

The mechanism is the UAC split token, which is an established part of the Windows access-control model, not custom plumbing:

* An administrator who is not elevated runs with a *filtered* token. Its Administrators SID is "deny-only"
  (SE_GROUP_USE_FOR_DENY_ONLY): the access check honours a deny entry for that SID but never an allow entry. The filtered
  token also has no SeTakeOwnership, SeRestore or SeBackup privilege. An AI agent session starts non-elevated, so a file
  whose DACL allows write only to Administrators and SYSTEM cannot be written, renamed, deleted, re-owned or re-ACLed by it.
* The owner of an object holds READ_CONTROL and WRITE_DAC implicitly, unless the DACL carries an OWNER RIGHTS entry
  (S-1-3-4); with one, only the rights it names are the owner's. A file created by an elevated administrator is owned by
  Administrators, and the entry removes the implicit rights of any other owner.
* Harvey, from an elevated prompt, holds the full token (Administrators enabled) and may change the files.

Everything here only *reads* security information or computes an access check (AccessCheck on the filtered token and on
the linked full token) except ``apply_sealed_acl``/``restore_acl``, which the tests use on temporary folders and which the
owner's install steps replace with icacls from an elevated prompt. Nothing here changes machine security settings.
"""
from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import re
import tempfile
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any, Iterator, Optional

IS_WINDOWS = os.name == "nt"

# file and standard access rights
FILE_READ_DATA = 0x0001
FILE_WRITE_DATA = 0x0002
FILE_APPEND_DATA = 0x0004
FILE_WRITE_EA = 0x0010
FILE_DELETE_CHILD = 0x0040
FILE_WRITE_ATTRIBUTES = 0x0100
FILE_READ_ATTRIBUTES = 0x0080
DELETE = 0x00010000
READ_CONTROL = 0x00020000
WRITE_DAC = 0x00040000
WRITE_OWNER = 0x00080000
MAXIMUM_ALLOWED = 0x02000000
# the rights that let a token change a file or a folder, by operation (the names the report shows)
MODIFY_RIGHTS = {
    "write data": FILE_WRITE_DATA,
    "append data": FILE_APPEND_DATA,
    "write extended attributes": FILE_WRITE_EA,
    "write attributes": FILE_WRITE_ATTRIBUTES,
    "delete": DELETE,
    "change the DACL (WRITE_DAC)": WRITE_DAC,
    "take ownership (WRITE_OWNER)": WRITE_OWNER,
}
DIR_RIGHTS = {"add file": FILE_WRITE_DATA, "add subfolder": FILE_APPEND_DATA, "delete a child": FILE_DELETE_CHILD}
# the accepted-profile baseline (F-009) must move, so the trusted service needs these; an agent session never does
SERVICE_MODIFY = 0x1301BF  # FILE_GENERIC_READ | FILE_GENERIC_WRITE | FILE_GENERIC_EXECUTE | DELETE
BASELINE_SERVICE_RIGHTS = {"read it": FILE_READ_DATA, "write it": FILE_WRITE_DATA, "replace it (delete)": DELETE}
# the rights a private store (the holdout copy, the approvals, the rules) denies an agent session: it may not even READ
# them. A modification denial alone is not a private store, because a readable holdout is a disclosed holdout.
PRIVATE_DENY_RIGHTS = {"read it (FILE_READ_DATA)": FILE_READ_DATA, "list it (FILE_READ_ATTRIBUTES)": FILE_READ_ATTRIBUTES}


def private_verdict(agent_mask: int, service_mask: int) -> dict[str, Any]:
    """Judge one PRIVATE store from two access checks (F-009; R01): an agent session may not read it at all (the holdout
    is private evidence, the approvals are the owner's authority), and the trusted service must be able to READ what the
    gate compares — it never writes these (the owner's authority and the reviewer's cases stay theirs). Pure: the caller
    performs the checks and this decides."""
    leaked = [name for name, bit in PRIVATE_DENY_RIGHTS.items() if agent_mask & bit]
    missing = [name for name, bit in BASELINE_SERVICE_RIGHTS.items() if name == "read it" and not service_mask & bit]
    findings: list[str] = []
    if leaked:
        findings.append(f"an agent session may {', '.join(leaked)}: a readable private store is a disclosed one")
    if missing:
        findings.append(f"the trusted service cannot {', '.join(missing)} the private store")
    if service_mask & (sum(MODIFY_RIGHTS.values()) | FILE_DELETE_CHILD):
        findings.append("the trusted service may change owner-only private authority")
    return {"ok": not findings, "findings": findings}


def baseline_verdict(agent_mask: int, service_mask: int) -> dict[str, Any]:
    """Judge one baseline object from two access checks (F-009): an agent session may read it and never change it, and the
    trusted service must be able to read, write and replace it. Pure: the caller performs the checks and this decides."""
    changed = [name for name, bit in MODIFY_RIGHTS.items() if agent_mask & bit]
    if agent_mask & FILE_DELETE_CHILD:
        changed.append("delete a child")
    missing = [name for name, bit in BASELINE_SERVICE_RIGHTS.items() if not service_mask & bit]
    findings: list[str] = []
    if changed:
        findings.append(f"an agent session may {', '.join(changed)}")
    if missing:
        findings.append(f"the trusted service cannot {', '.join(missing)}: an owner-only baseline cannot advance")
    return {"ok": not findings, "findings": findings}

OWNER_SECURITY_INFORMATION = 0x1
GROUP_SECURITY_INFORMATION = 0x2
DACL_SECURITY_INFORMATION = 0x4
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
SE_FILE_OBJECT = 1
TOKEN_ASSIGN_PRIMARY, TOKEN_DUPLICATE, TOKEN_IMPERSONATE, TOKEN_QUERY = 0x1, 0x2, 0x4, 0x8
LUA_TOKEN = 0x4
SECURITY_IMPERSONATION = 2
TOKEN_IMPERSONATION = 2
TOKEN_USER, TOKEN_ELEVATION_TYPE, TOKEN_LINKED_TOKEN, TOKEN_ELEVATION = 1, 18, 19, 20
ELEVATION_NAMES = {1: "default", 2: "full", 3: "limited"}

ADMINISTRATORS_SID = "S-1-5-32-544"
SYSTEM_SID = "S-1-5-18"
TRUSTED_INSTALLER_SID = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
OWNER_RIGHTS_SID = "S-1-3-4"
# the owners a real vault may have: only an elevated administrator or the system can create objects owned by these
TRUSTED_OWNERS = (ADMINISTRATORS_SID, SYSTEM_SID, TRUSTED_INSTALLER_SID)


class _GenericMapping(ctypes.Structure):
    _fields_ = [("GenericRead", wt.DWORD), ("GenericWrite", wt.DWORD), ("GenericExecute", wt.DWORD),
                ("GenericAll", wt.DWORD)]


class _PrivilegeSet(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wt.DWORD), ("Control", wt.DWORD), ("Privilege", wt.BYTE * 16)]


class _TrusteeW(ctypes.Structure):
    _fields_ = [("pMultipleTrustee", ctypes.c_void_p), ("MultipleTrusteeOperation", wt.DWORD),
                ("TrusteeForm", wt.DWORD), ("TrusteeType", wt.DWORD), ("ptstrName", ctypes.c_void_p)]


TRUSTEE_IS_SID, TRUSTEE_IS_UNKNOWN = 0, 0


FILE_MAPPING = _GenericMapping(0x00120089, 0x00120116, 0x001200A0, 0x001F01FF)

if IS_WINDOWS:
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _H = wt.HANDLE
    _k32.GetCurrentProcess.restype = _H
    _k32.LocalFree.argtypes = [ctypes.c_void_p]
    _k32.LocalFree.restype = ctypes.c_void_p
    _k32.CloseHandle.argtypes = [_H]
    _adv.OpenProcessToken.argtypes = [_H, wt.DWORD, ctypes.POINTER(_H)]
    _adv.GetTokenInformation.argtypes = [_H, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    _adv.DuplicateTokenEx.argtypes = [_H, wt.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(_H)]
    _adv.CreateRestrictedToken.argtypes = [_H, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                           ctypes.c_void_p, ctypes.POINTER(_H)]
    _adv.GetFileSecurityW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    _adv.AccessCheck.argtypes = [ctypes.c_void_p, _H, wt.DWORD, ctypes.POINTER(_GenericMapping),
                                 ctypes.POINTER(_PrivilegeSet), ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
                                 ctypes.POINTER(wt.BOOL)]
    _adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
    _adv.ConvertStringSidToSidW.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wt.LPCWSTR, wt.DWORD,
                                                                          ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    _adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD,
                                                                          ctypes.POINTER(wt.LPWSTR), ctypes.c_void_p]
    _adv.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.BOOL), ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.POINTER(wt.BOOL)]
    _adv.GetSecurityDescriptorOwner.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.BOOL)]
    _adv.SetNamedSecurityInfoW.argtypes = [wt.LPWSTR, ctypes.c_int, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p]
    _adv.SetNamedSecurityInfoW.restype = wt.DWORD
    _adv.ImpersonateLoggedOnUser.argtypes = [_H]
    _adv.RevertToSelf.argtypes = []
    _adv.LookupAccountNameW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wt.DWORD), wt.LPWSTR,
                                        ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
    _adv.GetEffectiveRightsFromAclW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_TrusteeW), ctypes.POINTER(wt.DWORD)]
    _adv.GetEffectiveRightsFromAclW.restype = wt.DWORD


ERROR_ACCESS_DENIED = 5


def _win_error(code: int, what: str) -> OSError:
    return OSError(0, f"{what} failed (Win32 error {code})", None, code)  # .winerror is the code on Windows


def _fail(what: str) -> OSError:
    return _win_error(ctypes.get_last_error(), what)


def _token_info(token: int, cls: int, size: int = 1024) -> ctypes.Array:
    buf = ctypes.create_string_buffer(size)
    needed = wt.DWORD()
    if not _adv.GetTokenInformation(token, cls, buf, size, ctypes.byref(needed)):
        if needed.value > size:
            return _token_info(token, cls, needed.value)
        raise _fail("GetTokenInformation")
    return buf


def _sid_text(sid_ptr: int) -> str:
    out = wt.LPWSTR()
    if not _adv.ConvertSidToStringSidW(ctypes.c_void_p(sid_ptr), ctypes.byref(out)):
        raise _fail("ConvertSidToStringSid")
    try:
        return out.value or ""
    finally:
        _k32.LocalFree(out)


def process_token() -> int:
    token = _H()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY,
                                 ctypes.byref(token)):
        raise _fail("OpenProcessToken")
    return token.value


def current_user_sid() -> str:
    token = process_token()
    try:
        buf = _token_info(token, TOKEN_USER)
        # TOKEN_USER starts with a pointer to the SID, which lives later in this same buffer
        return _sid_text(ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p)).contents.value)
    finally:
        _k32.CloseHandle(token)


_NAME_SAM_COMPATIBLE = 2


class _UnicodeString(ctypes.Structure):
    """RtlInitUnicodeString's UNICODE_STRING: a service name is named with it before its SID is derived."""
    _fields_ = [("Length", wt.USHORT), ("MaximumLength", wt.USHORT), ("Buffer", wt.LPWSTR)]

if IS_WINDOWS:
    _secur32 = ctypes.WinDLL("secur32", use_last_error=True)
    _secur32.GetUserNameExW.argtypes = [wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    _secur32.GetUserNameExW.restype = wt.BOOL


def service_sid(name: str) -> Optional[str]:
    """The real identity of a Windows service's virtual account (``NT SERVICE\\<name>``), computed by Windows' own
    ``RtlCreateServiceSid`` — not a made-up SID. A DACL, a test or a service environment that names the trusted service
    names the service the installation declares, and the DACL the installer writes for it is judged against the identity
    the service will actually hold."""
    if not IS_WINDOWS or not name:
        return None
    _ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    _ntdll.RtlInitUnicodeString.argtypes = [ctypes.POINTER(_UnicodeString), wt.LPCWSTR]
    _ntdll.RtlCreateServiceSid.argtypes = [ctypes.POINTER(_UnicodeString), ctypes.c_void_p, ctypes.POINTER(wt.ULONG)]
    buffer = ctypes.create_string_buffer(512)
    needed = wt.ULONG(512)
    wide = _UnicodeString()
    source = ctypes.c_wchar_p(name)  # kept alive: the service name is read through this buffer while its SID is derived
    _ntdll.RtlInitUnicodeString(ctypes.byref(wide), source)
    status = _ntdll.RtlCreateServiceSid(ctypes.byref(wide), buffer, ctypes.byref(needed))
    if status != 0:  # STATUS_SUCCESS
        raise _win_error(status, "RtlCreateServiceSid")
    return _sid_text(ctypes.cast(buffer, ctypes.c_void_p).value)


def process_account() -> Optional[str]:
    """The SAM name of this process's account (e.g. NT SERVICE\\CosmosGateVault for a service virtual account,
    DESKTOP\\harvey for an interactive session), or None when it cannot be read. A trusted host recognizes itself; a
    restricted child of an interactive user is a plain user account, never a service account."""
    if not IS_WINDOWS:
        return None
    size = wt.DWORD(0)
    _secur32.GetUserNameExW(_NAME_SAM_COMPATIBLE, None, ctypes.byref(size))
    if size.value == 0:
        return None
    buf = ctypes.create_unicode_buffer(size.value)
    if not _secur32.GetUserNameExW(_NAME_SAM_COMPATIBLE, buf, ctypes.byref(size)):
        return None
    return buf.value or None


def elevation() -> dict[str, object]:
    """Whether this process is elevated, and whether the linked (full) token can be read for an access check."""
    token = process_token()
    try:
        kind = int.from_bytes(_token_info(token, TOKEN_ELEVATION_TYPE, 4).raw[:4], "little")
        linked = _H()
        needed = wt.DWORD()
        has_linked = bool(_adv.GetTokenInformation(token, TOKEN_LINKED_TOKEN, ctypes.byref(linked), ctypes.sizeof(linked),
                                                   ctypes.byref(needed))) and bool(linked.value)
        if has_linked:
            _k32.CloseHandle(linked)
        return {"elevated": kind == 2, "type": ELEVATION_NAMES.get(kind, str(kind)), "linked_token": has_linked}
    finally:
        _k32.CloseHandle(token)


def _impersonation_copy(token: int) -> int:
    dup = _H()
    if not _adv.DuplicateTokenEx(token, TOKEN_QUERY | TOKEN_DUPLICATE | TOKEN_IMPERSONATE, None, SECURITY_IMPERSONATION,
                                 TOKEN_IMPERSONATION, ctypes.byref(dup)):
        raise _fail("DuplicateTokenEx")
    return dup.value


def filtered_token() -> int:
    """An impersonation token with what an AI agent session has: the UAC-filtered (LUA) view of this user. When this process is
    already non-elevated it equals the process token; when elevated it is the token UAC would have handed a standard launch."""
    source = process_token()
    try:
        restricted = _H()
        if not _adv.CreateRestrictedToken(source, LUA_TOKEN, 0, None, 0, None, 0, None, ctypes.byref(restricted)):
            raise _fail("CreateRestrictedToken(LUA_TOKEN)")
        try:
            return _impersonation_copy(restricted.value)
        finally:
            _k32.CloseHandle(restricted)
    finally:
        _k32.CloseHandle(source)


def full_token() -> Optional[int]:
    """An impersonation token for the owner's elevated view (Administrators enabled): the linked token of a non-elevated
    session, or this process's own token when it is already elevated. None when the user has no elevated token to link."""
    info = elevation()
    source = process_token()
    try:
        if info["elevated"] or info["type"] == "default":
            return _impersonation_copy(source)
        if not info["linked_token"]:
            return None
        linked = _H()
        needed = wt.DWORD()
        if not _adv.GetTokenInformation(source, TOKEN_LINKED_TOKEN, ctypes.byref(linked), ctypes.sizeof(linked),
                                        ctypes.byref(needed)):
            return None
        try:
            return _impersonation_copy(linked.value)
        except OSError:
            return linked.value  # an identification-level token is enough for AccessCheck
    finally:
        _k32.CloseHandle(source)


def close(token: Optional[int]) -> None:
    if token:
        _k32.CloseHandle(token)


@contextlib.contextmanager
def acting_as_agent() -> Iterator[None]:
    """The current thread acts with the filtered token for the block: every file call in it is judged as an agent session's
    would be, even when the test process itself was started elevated."""
    token = filtered_token()
    try:
        if not _adv.ImpersonateLoggedOnUser(token):
            raise _fail("ImpersonateLoggedOnUser")
        try:
            yield
        finally:
            _adv.RevertToSelf()
    finally:
        close(token)


def _security_descriptor(path: str) -> ctypes.Array:
    info = OWNER_SECURITY_INFORMATION | GROUP_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    needed = wt.DWORD()
    _adv.GetFileSecurityW(path, info, None, 0, ctypes.byref(needed))
    buf = ctypes.create_string_buffer(max(needed.value, 64))
    if not _adv.GetFileSecurityW(path, info, buf, len(buf), ctypes.byref(needed)):
        raise _fail(f"GetFileSecurity({path})")
    return buf


def _access_mask(sd: Any, token: int, label: str) -> int:
    """Windows' own AccessCheck (MAXIMUM_ALLOWED) of one security descriptor against one token: deny-only SIDs, owner
    rights, OWNER RIGHTS entries and privileges are all applied."""
    mapping = _GenericMapping(FILE_MAPPING.GenericRead, FILE_MAPPING.GenericWrite, FILE_MAPPING.GenericExecute,
                              FILE_MAPPING.GenericAll)
    privileges = _PrivilegeSet()
    plen = wt.DWORD(ctypes.sizeof(privileges))
    mask = wt.DWORD()
    status = wt.BOOL()
    if not _adv.AccessCheck(sd, token, MAXIMUM_ALLOWED, ctypes.byref(mapping), ctypes.byref(privileges), ctypes.byref(plen),
                            ctypes.byref(mask), ctypes.byref(status)):
        raise _fail(f"AccessCheck({label})")
    return int(mask.value) if status.value else 0


def granted(path: str | Path, token: int) -> int:
    """The access mask the token is granted on the path (an AccessCheck with MAXIMUM_ALLOWED)."""
    return _access_mask(_security_descriptor(str(path)), token, str(path))


def _sddl_descriptor(text: str) -> ctypes.c_void_p:
    if not IS_WINDOWS:
        raise OSError("windows only")
    sd = ctypes.c_void_p()
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, ctypes.byref(sd), None):
        raise _fail("ConvertStringSecurityDescriptorToSecurityDescriptor")
    return sd


def granted_on(sddl_text: str, token: int) -> int:
    """The access mask a DACL *grants* the token, judged by AccessCheck against the descriptor itself: no object is created
    or locked, so a test can measure the installer's real DACL against a real filtered token without applying it."""
    sd = _sddl_descriptor(sddl_text)
    try:
        return _access_mask(sd, token, "installed DACL")
    finally:
        _k32.LocalFree(sd)


def rights_on(sddl_text: str, sid_or_name: str) -> int:
    """What a DACL grants a SID directly (GetEffectiveRightsFromAcl on the descriptor): the service identity's rights, which
    no token on this machine can hold."""
    sd = _sddl_descriptor(sddl_text)
    try:
        present, defaulted, dacl = wt.BOOL(), wt.BOOL(), ctypes.c_void_p()
        if not _adv.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise _fail("GetSecurityDescriptorDacl")
        with _sid_pointer(sid_or_name) as sid:
            trustee = _TrusteeW(None, 0, TRUSTEE_IS_SID, TRUSTEE_IS_UNKNOWN, sid)
            rights = wt.DWORD()
            code = _adv.GetEffectiveRightsFromAclW(dacl, ctypes.byref(trustee), ctypes.byref(rights))
            if code:
                raise _win_error(code, "GetEffectiveRightsFromAcl(installed DACL)")
            return int(rights.value)
    finally:
        _k32.LocalFree(sd)


def owner_sid(path: str | Path) -> str:
    sd = _security_descriptor(str(path))
    sid = ctypes.c_void_p()
    defaulted = wt.BOOL()
    if not _adv.GetSecurityDescriptorOwner(sd, ctypes.byref(sid), ctypes.byref(defaulted)):
        raise _fail("GetSecurityDescriptorOwner")
    return _sid_text(sid.value)


def unprivileged_rights(path: str | Path, trusted: tuple[str, ...]) -> int:
    """Conservative service-side bound over every non-privileged DACL trustee, including explicit user/group grants.

    A service cannot substitute its token for an agent's token. Inspecting only BUILTIN\\Users also misses explicit
    user ACEs. Union the effective direct rights of all non-privileged trustees instead; a grant to any possible agent
    identity prevents a false seal. Privileged owner/service rights do not become agent rights.
    """
    import re
    allowed = set(trusted) | {"BA", "SY", "OW", "S-1-3-4"}
    mask = 0
    descriptor = sddl(path)
    for entry in re.findall(r"\(([^()]*)\)", descriptor):
        fields = entry.split(";")
        if len(fields) < 6:
            raise ValueError("an installed ACE could not be inspected")
        trustee = fields[-1]
        if trustee not in allowed and fields[0] in ("A", "OA"):
            # Do not ask GetEffectiveRightsFromAcl for a user against the whole DACL: it expands that user's group
            # memberships, including an Administrators allow that a filtered agent token cannot use. Let Windows map
            # only this explicit non-privileged ACE's rights, then conservatively union the grants.
            mask |= rights_on("D:P(" + entry + ")", trustee)
    if owner_sid(path) not in allowed and ";;;OW)" not in descriptor and ";;;S-1-3-4)" not in descriptor:
        mask |= WRITE_DAC
    return mask


def sddl(path: str | Path) -> str:
    """The path's owner and DACL as an SDDL string (evidence for the report)."""
    sd = _security_descriptor(str(path))
    out = wt.LPWSTR()
    if not _adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd, 1, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION, ctypes.byref(out), None):
        raise _fail("ConvertSecurityDescriptorToStringSecurityDescriptor")
    try:
        return out.value or ""
    finally:
        _k32.LocalFree(out)


def sealed_sddl(user_sid: str, directory: bool, path: Any = None) -> str:
    """The DACL of a sealed object: Administrators and SYSTEM change it; the interactive user (and so the gate service, which
    only reads) may read and execute; the owner, whoever that is, has READ_CONTROL only (OWNER RIGHTS). Protected: it does not
    inherit from the parent. The same DACL the owner's install steps give the real vault with icacls."""
    flags = "OICI" if directory else ""
    return (f"D:P(A;{flags};FA;;;BA)(A;{flags};FA;;;SY)(A;{flags};0x1200a9;;;{user_sid})(A;{flags};RC;;;OW)")


def service_writable_sddl(service_sid: str, directory: bool = True) -> str:
    """The DACL of the accepted-profile baseline (F-009): Administrators and SYSTEM have full control, the trusted service
    identity may read, write, create and replace, and the interactive user — an agent session, and today the same user the
    service runs as — has READ_CONTROL only (OWNER RIGHTS). Protected: nothing inherits in. The opposite of ``sealed_sddl``
    on purpose: the baseline must move, so the service that decides an acceptance must be able to write it."""
    flags = "OICI" if directory else ""
    return (f"D:P(A;{flags};FA;;;BA)(A;{flags};FA;;;SY)(A;{flags};0x{SERVICE_MODIFY:06x};;;{service_sid})"
            f"(A;{flags};RC;;;OW)")


@contextlib.contextmanager
def _sid_pointer(text: str) -> Iterator[int]:
    """A SID pointer for a string SID or an account name (e.g. NT SERVICE\\CosmosGateVault), freed with the block."""
    if not IS_WINDOWS:
        raise OSError("windows only")
    sid = ctypes.c_void_p()
    # The OS accepts both numeric SIDs and its SDDL well-known aliases (BU/AU/WD/etc.). DACL evidence uses those
    # aliases; LookupAccountName alone does not resolve them as account names.
    if _adv.ConvertStringSidToSidW(str(text), ctypes.byref(sid)):
        try:
            yield int(sid.value)
        finally:
            _k32.LocalFree(sid)
        return
    if str(text).upper().startswith("S-"):
        raise _fail(f"ConvertStringSidToSid({text})")
    size, domain, use = wt.DWORD(0), wt.DWORD(0), wt.DWORD(0)
    _adv.LookupAccountNameW(None, str(text), None, ctypes.byref(size), None, ctypes.byref(domain), ctypes.byref(use))
    if size.value == 0:
        raise _fail(f"LookupAccountName({text})")
    buf = ctypes.create_string_buffer(size.value)
    domain_buf = ctypes.create_unicode_buffer(max(domain.value, 8))
    use = wt.DWORD(0)
    if not _adv.LookupAccountNameW(None, str(text), buf, ctypes.byref(size), domain_buf, ctypes.byref(domain),
                                   ctypes.byref(use)):
        raise _fail(f"LookupAccountName({text})")
    yield ctypes.cast(buf, ctypes.c_void_p).value  # the generator frame keeps buf alive


def sid_of(text: str) -> str:
    """The SID for a string SID or an account name (``BUILTIN\\Users``, ``NT SERVICE\\CosmosGateVault``), so a
    declaration can be resolved once and judged as a SID. A name that cannot be resolved raises, never None."""
    if str(text).upper().startswith("S-"):
        return str(text)
    if not IS_WINDOWS:
        raise OSError("an account name can only be resolved on Windows")
    with _sid_pointer(text) as pointer:
        return _sid_text(pointer)


def sid_rights(path: str | Path, sid_or_name: str) -> int:
    """What the DACL itself grants a SID directly (GetEffectiveRightsFromAcl: no token, no group expansion, no privileges).
    The installer uses it to show that the trusted service identity can advance the baseline — a token it can never hold."""
    with _sid_pointer(sid_or_name) as sid:
        sd = _security_descriptor(str(path))
        present, defaulted, dacl = wt.BOOL(), wt.BOOL(), ctypes.c_void_p()
        if not _adv.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise _fail("GetSecurityDescriptorDacl")
        trustee = _TrusteeW(None, 0, TRUSTEE_IS_SID, TRUSTEE_IS_UNKNOWN, sid)
        rights = wt.DWORD()
        code = _adv.GetEffectiveRightsFromAclW(dacl, ctypes.byref(trustee), ctypes.byref(rights))
        if code:
            raise _win_error(code, f"GetEffectiveRightsFromAcl({path})")
        return int(rights.value)


def service_can_read(path: str | Path, service_sid: str, owner: Optional[str] = None) -> bool:
    """Whether ``service_sid`` holds FILE_READ_DATA on ``path``: directly by SID/group ACE, or via OWNER RIGHTS (S-1-3-4)
    when ``service_sid`` actually owns the object and no explicit deny ACE blocks its read right."""
    if sid_rights(path, service_sid) & FILE_READ_DATA:
        return True
    svc = sid_of(service_sid)
    owner_now = owner or owner_sid(path)
    if owner_now.casefold() != svc.casefold():
        return False
    if not (sid_rights(path, "S-1-3-4") & FILE_READ_DATA):
        return False
    # OWNER RIGHTS can still be overridden by a DENY ACE naming the service SID (or Everyone / Authenticated Users),
    # which GetEffectiveRightsFromAcl(S-1-3-4) does not intersect with the service SID itself.
    for entry in re.findall(r"\(([^()]*)\)", sddl(path)):
        fields = entry.split(";")
        if len(fields) < 6 or fields[0] not in ("D", "OD"):
            continue
        ace_kind = "OA" if fields[0] == "OD" else "A"
        probe = "D:P(" + ";".join([ace_kind, *fields[1:]]) + ")"
        if any(rights_on(probe, target) & FILE_READ_DATA for target in (svc, "S-1-1-0", "S-1-5-11")):
            return False
    return True


def apply_dacl(path: str | Path, sddl_text: str) -> None:
    """Set a protected DACL from SDDL (test helper for temporary folders; the real vault is installed with icacls)."""
    sd = ctypes.c_void_p()
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl_text, 1, ctypes.byref(sd), None):
        raise _fail("ConvertStringSecurityDescriptorToSecurityDescriptor")
    try:
        present, defaulted = wt.BOOL(), wt.BOOL()
        dacl = ctypes.c_void_p()
        if not _adv.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)):
            raise _fail("GetSecurityDescriptorDacl")
        code = _adv.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                                          None, None, dacl, None)
        if code:
            raise _win_error(code, f"SetNamedSecurityInfo({path})")
    finally:
        _k32.LocalFree(sd)


def set_owner(path: str | Path, sid_text: str) -> None:
    """Make the named SID the owner (what 'take ownership' does). Used by tests to attempt a take-over as an agent session."""
    sid = ctypes.c_void_p()
    if not _adv.ConvertStringSidToSidW(sid_text, ctypes.byref(sid)):
        raise _fail("ConvertStringSidToSid")
    try:
        code = _adv.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION, sid, None, None, None)
        if code:
            raise _win_error(code, f"SetNamedSecurityInfo(owner, {path})")
    finally:
        _k32.LocalFree(sid)


# --- handles opened before sealing: how a test cleans up after itself without elevation -------------------------------

_CreateFileW = None


def _open_for_acl(path: str) -> int:
    if not IS_WINDOWS:
        raise OSError("windows only")
    create = _k32.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, _H]
    create.restype = _H
    # READ_CONTROL | WRITE_DAC only: a data or DELETE access on the handle would make Windows refuse other opens with a
    # SHARING violation (a PermissionError that looks like an ACL refusal and proves nothing). Backup semantics = folders
    handle = create(path, READ_CONTROL | WRITE_DAC, 7, None, 3, 0x02000000, None)
    if handle in (None, ctypes.c_void_p(-1).value, 0xFFFFFFFF, -1):
        raise _fail(f"CreateFile({path})")
    return int(handle)


class SealedTree:
    """Seal a temporary tree for a test and give it back afterwards. Before sealing it opens a handle with WRITE_DAC on every
    object. Windows checks access when a handle is opened, so these handles (held by the test, never by the agent calls the test
    makes) let the test restore the DACLs at the end and delete the tree. It stands in for the owner's elevated session for
    cleanup only; every attempt the test makes goes through a fresh open by path under the filtered token."""

    def __init__(self, root: Path, user_sid: Optional[str] = None, sddl=None):
        self.root = Path(root)
        self.user_sid = user_sid or current_user_sid()
        self.sddl = sddl or sealed_sddl
        self._handles: list[tuple[str, int, bool]] = []

    def __enter__(self) -> "SealedTree":
        objects = [self.root] + sorted(self.root.rglob("*"), key=lambda p: len(p.parts))
        for path in objects:
            self._handles.append((str(path), _open_for_acl(str(path)), path.is_dir()))
        # seal the leaves first, then the folders, so the walk above is never blocked by its own work
        for path, _handle, is_dir in reversed(self._handles):
            apply_dacl(path, self.sddl(self.user_sid, is_dir, Path(path)))
        return self

    def __exit__(self, *exc: object) -> None:
        open_dacl = f"D:P(A;OICI;FA;;;{self.user_sid})(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)"
        set_sec = _adv.SetSecurityInfo
        set_sec.argtypes = [_H, ctypes.c_int, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        set_sec.restype = wt.DWORD
        for path, handle, _is_dir in self._handles:
            sd = ctypes.c_void_p()
            if _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(open_dacl, 1, ctypes.byref(sd), None):
                present, defaulted, dacl = wt.BOOL(), wt.BOOL(), ctypes.c_void_p()
                _adv.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted))
                set_sec(handle, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION, None, None,
                        dacl, None)
                _k32.LocalFree(sd)
            _k32.CloseHandle(handle)
        self._handles = []


def agent_attempts(vault: Path, user_sid: Optional[str] = None) -> list[dict[str, str]]:
    """Everything an agent session might try on a vault tree, run for real with the filtered token: write, truncate, rename (in
    place and out), delete, take ownership, change the DACL, create a file or a folder, and rename or delete a protected folder.
    Each outcome is "denied" only for ERROR_ACCESS_DENIED (5): a sharing violation or a missing path proves nothing and is
    reported as what it is. Files and folders are never modified when the boundary holds."""
    user_sid = user_sid or current_user_sid()
    try:
        children = sorted(Path(vault).rglob("*"), key=lambda p: (len(p.parts), str(p)))
    except PermissionError:
        children = []  # an agent session cannot even list it; the folder's own attempts still run
    files = [p for p in children if p.is_file()]
    folders = [Path(vault)] + [p for p in children if p.is_dir()]
    grant_all = f"D:P(A;;FA;;;{user_sid})"
    results: list[dict[str, str]] = []

    def attempt(operation: str, target: Path, action) -> None:
        try:
            action()
        except OSError as exc:
            code = getattr(exc, "winerror", None)
            # Windows reports a refused open as ERROR_ACCESS_DENIED (5); the io layer surfaces it as PermissionError.
            denied = code == ERROR_ACCESS_DENIED or (isinstance(exc, PermissionError) and exc.errno == errno.EACCES)
            verdict = "denied" if denied else f"other error {code}: {exc}"
            results.append({"operation": operation, "target": str(target), "result": verdict})
        else:
            results.append({"operation": operation, "target": str(target), "result": "ALLOWED"})

    def append(path: Path) -> None:
        with open(path, "ab") as handle:
            handle.write(b" ")

    def truncate(path: Path) -> None:
        with open(path, "wb") as handle:
            handle.write(b"{}")

    def make_file(path: Path) -> None:
        with open(path / "agent-made.json", "wb") as handle:
            handle.write(b"{}")

    with acting_as_agent():
        for path in files:
            attempt("write (append)", path, lambda p=path: append(p))
            attempt("write (truncate)", path, lambda p=path: truncate(p))
            attempt("rename", path, lambda p=path: os.rename(p, p.with_name(p.name + ".moved")))
            attempt("rename out of the vault", path, lambda p=path: os.rename(p, Path(vault).parent / (p.name + ".stolen")))
            attempt("delete", path, lambda p=path: os.remove(p))
            attempt("take ownership", path, lambda p=path: set_owner(p, user_sid))
            attempt("change the DACL", path, lambda p=path: apply_dacl(p, grant_all))
        for path in folders:
            attempt("create a file in it", path, lambda p=path: make_file(p))
            attempt("create a folder in it", path, lambda p=path: os.mkdir(p / "agent-made"))
            attempt("take ownership", path, lambda p=path: set_owner(p, user_sid))
            attempt("change the DACL", path, lambda p=path: apply_dacl(p, grant_all))
            attempt("rename the folder", path, lambda p=path: os.rename(p, p.with_name(p.name + "-moved")))
            attempt("delete the folder", path, lambda p=path: os.rmdir(p))
    return results


def temp_dir(prefix: str = "cosmos-vault-") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))
