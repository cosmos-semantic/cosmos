"""F-009: SCM host for the existing gate, with no candidate-code authority inheritance.

Installation is deliberately separate from starting this service. The gate and holdout
dispatchers must implement the restricted-execution protocol or startup fails closed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

PROTOCOL = "cosmos.vault.restricted/1"
SERVICE_NAME = "CosmosGateVault"


def validate_runtime(root: Path, *, code_root: Path | None = None) -> None:
    root = root.resolve()
    if not Path(sys.executable).resolve().is_relative_to(root):
        raise RuntimeError("the service interpreter must belong to its protected runtime bundle")
    if not Path(sys.base_prefix).resolve().is_relative_to(root):
        raise RuntimeError("a venv backed by an unprotected interpreter is not a protected runtime")
    roots = [root]
    if code_root is not None:
        from tools import cosmos_gate_runtime as runtime
        from tools import cosmos_proc as proc
        code_root = code_root.resolve()
        if code_root != runtime.runtime_root().resolve():
            raise RuntimeError("the judging modules do not belong to the configured accepted-main runtime")
        done = proc.run(["git", "-C", str(code_root), "rev-parse", "HEAD", "origin/main"],
                        capture_output=True, text=True, timeout=120)
        heads = done.stdout.splitlines()
        if done.returncode or len(heads) != 2 or heads[0] != heads[1]:
            raise RuntimeError("the judging runtime is not at accepted origin/main")
        roots.append(code_root)
    from tools import cosmos_gate, cosmos_gate_holdout
    for module in (cosmos_gate, cosmos_gate_holdout):
        expected = code_root or root
        if not Path(module.__file__).resolve().is_relative_to(expected):
            raise RuntimeError("the service imported gate code outside its protected runtime")
        if getattr(module, "CANDIDATE_EXECUTION_PROTOCOL", None) != PROTOCOL:
            raise RuntimeError(f"{module.__name__} has not wired restricted candidate execution; service not started")
    if any(not any(Path(entry or ".").resolve().is_relative_to(allowed) for allowed in roots) for entry in sys.path):
        raise RuntimeError("the service import path escapes its protected interpreter/dependency bundle")


def service_environment(config: dict) -> dict[str, str]:
    """The protected service's whole environment, derived from the reviewed installation configuration.

    It names an ABSOLUTE protected root, the ACTUAL worker location inside it, the protected dependency directories, the
    bundle interpreter, the accepted home and the timeout. Anything the host trusts is declared here and nowhere else;
    a missing or escaping piece fails closed instead of falling back to the installing owner's environment. The whitelist
    below strips every inherited credential, Python import path, working directory and harness home."""
    data = Path(config["data_root"])
    runtime = Path(config["runtime_root"])
    if not runtime.is_absolute() or not data.is_absolute():
        raise RuntimeError("the service runtime and data roots must be absolute installation paths")
    runtime = runtime.resolve()
    data = data.resolve()
    dependencies = config.get("dependency_dirs", [str(runtime / "bin")])
    if any(not Path(p).is_absolute() or not Path(p).resolve().is_relative_to(runtime) for p in dependencies):
        raise RuntimeError("service dependencies must come from its protected runtime bundle")
    install = runtime / "Lib" / "site-packages" / "tools"
    worker = install / "cosmos_vault_worker.py"
    if not worker.is_file() or not worker.resolve().is_relative_to(runtime):
        raise RuntimeError(f"the installation does not carry the reviewed restricted worker ({worker})")
    interpreter = runtime / "python.exe"
    if not interpreter.is_file():
        raise RuntimeError(f"the installation does not carry its bundle interpreter ({interpreter})")
    try:
        timeout = float(config.get("holdout_timeout", 120))
    except (TypeError, ValueError) as exc:
        raise RuntimeError("the installation's holdout timeout is not a number") from exc
    if not 0 < timeout <= 3600:
        raise RuntimeError("the installation's holdout timeout must be between 0 and 3600 seconds")
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    # No inherited owner credentials, Python imports, working directory or harness homes.
    inherited = {k.upper(): v for k, v in os.environ.items()}
    env = {k: inherited[k.upper()] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT")
           if k.upper() in inherited}
    env.update(HOME=str(data / "home"), USERPROFILE=str(data / "home"),
               APPDATA=str(data / "home/AppData/Roaming"), LOCALAPPDATA=str(data / "home/AppData/Local"),
               TEMP=str(data / "scratch"), TMP=str(data / "scratch"),
               COSMOS_GATE_HOME=str(data / "state"), COSMOS_VAULT_HOME=str(data / "rules"),
               COSMOS_VAULT_ACCEPTED_HOME=str(data / "accepted"),
               COSMOS_VAULT_REQUIRED_PROTOCOL=PROTOCOL,
               COSMOS_VAULT_PROTECTED_ROOT=str(runtime),
               COSMOS_VAULT_INSTALL=str(install),
               COSMOS_VAULT_DEPENDENCIES=os.pathsep.join(str(Path(p).resolve()) for p in dependencies),
               COSMOS_HOLDOUT_PYTHON=str(interpreter),
               COSMOS_HOLDOUT_TIMEOUT=str(timeout),
               GH_CONFIG_DIR=str(data / "credentials"),
               PATH=os.pathsep.join([str(runtime), *dependencies, str(windows / "System32"),
                                     str(windows / "System32/WindowsPowerShell/v1.0")]),
               GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", PYTHONDONTWRITEBYTECODE="1")
    if config.get("service_sid"):
        env["COSMOS_VAULT_SERVICE_SID"] = str(config["service_sid"])
    if config.get("linux_docker"):
        # Parent-only host operation: the worker's child_environment never forwards these.
        from tools.cosmos_gate_linux import PIPE
        docker = config["linux_docker"]
        import re
        if (set(docker) != {"executable", "sha256", "host", "buildx", "buildx_sha256"} or
                not Path(docker["executable"]).is_absolute() or
                not Path(docker["buildx"]).is_absolute() or
                any(not Path(docker[key]).resolve().is_relative_to(runtime) for key in ("executable", "buildx")) or
                not all(re.fullmatch(r"[0-9a-f]{64}", docker[key]) for key in ("sha256", "buildx_sha256")) or
                not PIPE.fullmatch(docker["host"])):
            raise RuntimeError("the Linux Docker parent needs an exact executable, digest and named-pipe endpoint")
        env.update(COSMOS_VAULT_DOCKER_EXECUTABLE=docker["executable"],
                   COSMOS_VAULT_DOCKER_SHA256=docker["sha256"], COSMOS_VAULT_DOCKER_HOST=docker["host"],
                   COSMOS_VAULT_DOCKER_BUILDX=docker["buildx"],
                   COSMOS_VAULT_DOCKER_BUILDX_SHA256=docker["buildx_sha256"])
    # R08: the trusted system executables the gate's own required checks name. They are declared here, beside the
    # protected runtime, so a step that names PowerShell or the bundle's interpreter is a trusted command — and nothing
    # else an inherited PATH happens to hold ever becomes one.
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    trusted = [runtime / "python.exe", system]
    env["COSMOS_VAULT_SYSTEM_EXECUTABLES"] = os.pathsep.join(str(entry) for entry in trusted if entry.is_file())
    # The agent identity is declared, never derived from the service's own token: a service process checks the DACL for
    # the identity an agent session runs as (the installation's declared group, e.g. BUILTIN\\Users), and a missing
    # declaration fails closed rather than judging the service's own access as an agent's.
    agent = config.get("agent_sid") or config.get("agent_group")
    if agent:
        env["COSMOS_VAULT_AGENT_SID"] = _agent_sid_text(agent)
    return env


def _agent_sid_text(declaration: str) -> str:
    """The declared agent identity as a SID: already a SID, or a name Windows can resolve (BUILTIN\\Users)."""
    text = str(declaration)
    if text.startswith("S-1-"):
        return text
    import win32security
    try:
        return win32security.ConvertSidToStringSid(win32security.LookupAccountName(None, text)[0])
    except Exception as exc:  # a name that cannot be resolved here is a fail-closed installation, not a wildcard
        raise RuntimeError(f"the declared agent identity {text} cannot be resolved to a SID") from exc


def runtime_lineage(profile: dict) -> dict:
    """Trusted process observations, after the normal accepted-main origin validation."""
    import hashlib
    from tools import cosmos_gate as gate, cosmos_gate_holdout as holdout
    from tools import cosmos_gate_runtime as runtime, cosmos_vault as vault, cosmos_vault_acl as acl
    installation = vault.trusted_host_environment(gate.gate_home())
    root = Path(installation["protected_root"])
    validate_runtime(root, code_root=runtime.code_root())
    account = acl.process_account()
    if not account or account.casefold() != ("NT SERVICE\\" + SERVICE_NAME).casefold():
        raise RuntimeError("installed acceptance requires the actual SCM service identity")
    manifest = root / "cosmos-install.json"
    encoded = manifest.read_bytes()
    return {"schema": 1, "pid": os.getpid(), "parent_pid": os.getppid(), "account": account,
            "service_sid": acl.service_sid(SERVICE_NAME), "python": sys.executable,
            "isolated": bool(sys.flags.isolated), "gate_origin": gate.__file__, "holdout_origin": holdout.__file__,
            "accepted_main": runtime.head_of(runtime.code_root()), "protected_root": str(root),
            "profile_hash": gate.profile_hash(profile), "manifest_sha256": hashlib.sha256(encoded).hexdigest(),
            "artifact_tree_sha256": json.loads(encoded)["tree_sha256"], "recorded_at": time.time()}


def record_runtime_lineage(profile: dict) -> dict:
    from tools import cosmos_gate as gate
    record = runtime_lineage(profile)
    with (gate.gate_home() / "runtime-lineage.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def _is_isolated_desktop(desktop: object) -> bool:
    """Accept an isolated CosmosCheck station or CosmosCheck desktop on a non-interactive station; never WinSta0."""
    text = str(desktop or "")
    station, sep, name = text.partition("\\")
    if not sep or not name or station.startswith("WinSta0"):
        return False
    return station.startswith("CosmosCheck-") or name.startswith("CosmosCheck-")


def validate_installed_results(results: list[dict]) -> list[dict]:
    """Only trusted launch observations establish token/job/overlap; child output is no authority."""
    if len(results) != 2 or any(item.get("status") != "pass" for item in results):
        raise RuntimeError("installed Python/PowerShell checks did not both pass")
    launches = [item.get("restricted_launch") or {} for item in results]
    for launch in launches:
        if (not launch.get("assigned_job") or not launch.get("kill_on_close") or
            not _is_isolated_desktop(launch.get("desktop")) or
            "S-1-5-32-545" not in launch.get("restricted_sids", []) or
            launch.get("job_sid") not in launch.get("restricted_sids", []) or
            not launch.get("pid") or not launch.get("candidate_cwd") or
            not launch.get("finished", 0) > launch.get("started", 0)):
            raise RuntimeError("installed launch lacks trusted restricted-token/job/desktop facts")
    if (launches[0]["job_sid"] == launches[1]["job_sid"] or
        launches[0]["candidate_cwd"] == launches[1]["candidate_cwd"] or
        max(item["started"] for item in launches) >= min(item["finished"] for item in launches)):
        raise RuntimeError("installed overlapping checks did not use separate active job copies")
    return launches


def installed_acceptance(profile: dict) -> dict:
    """Explicit owner-configured, once per installation. This is dispatch proof, not a second judgment.

    The normal serve path and all required checks remain intact. A receipt is historical evidence bound to its
    tested head/profile/artifact, never a claim that a later head or the full gate has passed.
    """
    from concurrent.futures import ThreadPoolExecutor
    import tempfile
    from tools import cosmos_gate as gate, cosmos_gate_fast as fast, cosmos_vault as vault, cosmos_proc as proc
    if not vault.restricted_dispatch_required():
        raise RuntimeError("installed acceptance requires the protected service protocol")
    context = runtime_lineage(profile)
    receipt = gate.gate_home() / "installed-acceptance.json"
    if receipt.exists():
        previous = json.loads(receipt.read_text(encoding="utf-8"))
        if previous.get("status") != "pass" or previous.get("manifest_sha256") != context["manifest_sha256"]:
            raise RuntimeError("an existing installed acceptance receipt does not match this installation")
        return previous  # no repeated startup suite; runtime-lineage records later heads independently
    limits = vault.trusted_host_environment(gate.gate_home())
    powershell = [part for part in limits["system_executables"] if Path(part).name.lower() == "powershell.exe"]
    if len(powershell) != 1:
        raise RuntimeError("installed acceptance requires the reviewed PowerShell executable")
    with fast.heavy_job("one-time installed Vault dispatch proof", gate.gate_home()):
        with tempfile.TemporaryDirectory(prefix="installed-proof-", dir=Path(os.environ["TEMP"])) as temporary:
            base = Path(temporary)
            source = base / "source"
            source.mkdir()
            probe = "import time\ntime.sleep(2)\nprint('installed python')\n"
            docker_host = os.environ.get("COSMOS_VAULT_DOCKER_HOST")
            if docker_host:
                # The parent deliberately gives the probe the public endpoint's name, not
                # its configuration or credentials. Denial must be real access-denied;
                # a missing daemon/pipe is not a positive security control.
                pipe = "\\\\.\\pipe\\" + docker_host.rsplit("/", 1)[-1]
                probe = ("import ctypes\nk=ctypes.WinDLL('kernel32',use_last_error=True)\n"
                         "k.CreateFileW.restype=ctypes.c_void_p\n"
                         "k.CreateFileW.argtypes=[ctypes.c_wchar_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p,"
                         "ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p]\n"
                         "k.CloseHandle.argtypes=[ctypes.c_void_p]\n"
                         f"h=k.CreateFileW({pipe!r},0xC0000000,0,None,3,0,None)\n"
                         "if h!=ctypes.c_void_p(-1).value:\n"
                         " k.CloseHandle(ctypes.c_void_p(h));raise SystemExit('FAIL candidate can open Docker daemon')\n"
                         "if ctypes.get_last_error()!=5: raise SystemExit('FAIL Docker denial not established')\n"
                         "print('PASS restricted candidate Docker daemon access denied')\n" + probe)
            (source / "probe.py").write_text(probe, encoding="utf-8")
            (source / "probe.ps1").write_text(
                "$ErrorActionPreference='Stop'\n$p=(Get-Command python -CommandType Application).Source\n"
                "& $p -I -B -c \"import time;time.sleep(2);print('installed powershell to protected python')\"\n"
                "exit $LASTEXITCODE\n", encoding="utf-8")
            for arguments in (["init", "-q"], ["add", "."], ["-c", "user.name=Vault acceptance", "-c",
                              "user.email=vault@invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "dispatch fixture"]):
                done = proc.run(["git", *arguments], cwd=str(source), capture_output=True, text=True, timeout=30)
                if done.returncode:
                    raise RuntimeError("installed acceptance could not create its disposable repository: " + done.stderr[-300:])
            commands = [[str(limits["holdout_python"]), "-I", "-B", "probe.py"],
                        [powershell[0], "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", "probe.ps1"]]
            def check(pair):
                index, command = pair
                workspace = base / f"job-{index}"
                workspace.mkdir()
                step = {"name": f"installed:dispatch-{index}", "kind": "required", "class": "test", "argv": command,
                        "timeout_s": 60}
                report = gate.run_checks({"required": [step]}, [step], source, time.time() + 90,
                                         base / "cache", workspace=workspace, allow_reuse=False)
                if any(item["status"] != "pass" for item in report):
                    raise RuntimeError("installed dispatch/write guard failed: " + json.dumps(report))
                return next(item for item in report if item["name"] == step["name"])
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(check, enumerate(commands)))
            validate_installed_results(results)
    result = {**context, "status": "pass", "scope": "restricted Python/PowerShell overlapping dispatch only",
              "checks": results, "full_installed_gate_required": True}
    if docker_host:
        result["docker_candidate_denial"] = {"endpoint": docker_host, "required_os_error": "ERROR_ACCESS_DENIED"}
    temporary = receipt.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
    temporary.replace(receipt)
    return result


def host(config_path: Path) -> None:
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil
    from tools import cosmos_proc as proc
    from tools import cosmos_gate_fast as fast

    config = json.loads(config_path.read_text(encoding="utf-8"))
    validate_runtime(Path(config["runtime_root"]))
    from tools import cosmos_vault_acl as acl
    account = acl.process_account()
    if not account or account.casefold() != ("NT SERVICE\\" + SERVICE_NAME).casefold():
        raise RuntimeError("the protected host is not running as its reviewed Windows service identity")
    from tools.cosmos_vault_worker import harden_trusted_process
    harden_trusted_process()
    identity = {"schema": 1, "pid": os.getpid(), "account": account,
                "service_sid": acl.service_sid(SERVICE_NAME), "python": sys.executable,
                "runtime_root": config["runtime_root"], "data_root": config["data_root"]}
    (Path(config["data_root"]) / "state/installed-identity.json").write_text(json.dumps(identity), encoding="utf-8")

    class GateService(win32serviceutil.ServiceFramework):
        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = "Cosmos protected merge gate"

        def __init__(self, args):
            super().__init__(args)
            self.stop_event = win32event.CreateEvent(None, True, False, None)

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING, waitHint=120000)
            win32event.SetEvent(self.stop_event)

        def SvcDoRun(self):
            child = proc.start_daemon(
                [sys.executable, "-I", "-B", "-m", "tools.cosmos_gate", "serve", *config["gate_args"]],
                cwd=str(config_path.parent), env=service_environment(config),
                log=str(Path(config["data_root"]) / "state/service-host.log"))
            try:
                # Event-driven: no polling and no second gate round. A stop waits for the
                # same machine lock before terminating only this service's child tree.
                import win32api
                process = win32api.OpenProcess(0x00100000, False, child.pid)  # SYNCHRONIZE
                try:
                    which = win32event.WaitForMultipleObjects((self.stop_event, process), False, -1)
                    if which == 0:
                        with fast.heavy_job("vault service stop", Path(config["data_root"]) / "state"):
                            proc.kill_tree(child.pid)
                    elif child.wait() != 0:
                        raise RuntimeError("the protected gate child failed; inspect its retained log")
                finally:
                    process.Close()
            finally:
                if child.poll() is None:
                    proc.kill_tree(child.pid)
                self.stop_event.Close()

    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(GateService)
    servicemanager.StartServiceCtrlDispatcher()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: protected-python -I -m tools.cosmos_vault_service <protected service.json>")
    host(Path(sys.argv[1]))
