"""F-009 non-elevated, offline protected-runtime bundle preparation.

Uses existing Python/Git/GitHub CLI distributions and explicit local wheels. It
does not download dependencies, install services, alter ACLs or elevate. Building
is a heavy proof and must use the project's serialized machine lane.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from tools import cosmos_proc as proc
from tools import cosmos_vault as cosmos_vault
from tools import cosmos_vault_install as installer


def _copy_tree(source: Path, target: Path, *, python: bool = False) -> None:
    """Copy distribution bytes, never the host's editable site-packages or links."""
    if source.is_symlink() or (hasattr(source, "is_junction") and source.is_junction()):
        raise ValueError("distribution sources cannot contain links or junctions")
    source = source.resolve(strict=True)
    if python and (source / "pyvenv.cfg").exists():
        raise ValueError("use a complete standalone Python distribution, not a venv")
    def ignore(directory, names):
        result = [name for name in names if name == "__pycache__" or name.endswith((".pyc", ".pyo"))]
        if python:
            result += [name for name in names if name in ("site-packages", "Scripts", "Doc", "include", "libs")]
            if Path(directory) == source:
                result += [name for name in names if name in
                           ("proof-inputs", "cosmos-vault-proof.json", "service.json", "cosmos-install.json")]
            if Path(directory) == source / "bin":
                # A protected bundle is also the next proof's Python distribution source. These tool roots are
                # copied independently below; retaining them here makes that real layout fail with FileExistsError.
                result += [name for name in names if name in ("Git", "GitHubCLI", "Docker")]
        for name in set(names) - set(result):
            item = Path(directory) / name
            if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
                raise ValueError("distribution sources cannot contain links or junctions")
        return result
    shutil.copytree(source, target, ignore=ignore)


def _environment(home: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "ProgramFiles") if k in os.environ}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"),
        LOCALAPPDATA=str(home / "AppData/Local"), TEMP=str(home / "tmp"), TMP=str(home / "tmp"),
        PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONDONTWRITEBYTECODE="1",
        GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    (home / "tmp").mkdir(parents=True)
    return env


def _command(argv, env, cwd):
    result = proc.run([str(arg) for arg in argv], cwd=str(cwd), env=env, capture_output=True,
                      text=True, timeout=600, stdin=proc.DEVNULL)
    if result.returncode:
        raise RuntimeError("offline bundle command failed:\n" + result.stdout + result.stderr)
    return result.stdout


BACKEND_PACKAGES = ("pip", "setuptools", "wheel")


def _is_backend(name: str) -> bool:
    """Whether one wheel is the OFFLINE BUILD BACKEND rather than protected-runtime content.

    The backend is required and hash-pinned (the restricted candidate rebuilds the judged Cosmos wheel through it with
    no network), but it must never be installed into the protected runtime: pip's and setuptools' ``.pth`` files execute
    imports at interpreter startup, and a protected bundle whose interpreter imports something on every start — that
    the sealed inventory cannot account for — is refused by the installer's own inventory. Keeping them out of the
    bundle is what lets the corrected wheel requirement and the protected-runtime rule both hold."""
    return name.lower().startswith(tuple(package + "-" for package in BACKEND_PACKAGES))


def _non_elevated() -> None:
    if os.name != "nt":
        raise RuntimeError("this builder prepares the Windows protected runtime only")
    import win32api
    import win32con
    import win32security as security
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        if security.GetTokenInformation(token, security.TokenElevation):
            raise RuntimeError("prepare the runtime bundle without elevation; only the reviewed final action is privileged")
    finally:
        token.Close()


def proof_inputs(path: Path, expected_digest: str | None = None) -> dict:
    """Resolve only the declared public offline inputs; never discover an owner's home or download at proof time."""
    encoded = path.read_bytes()
    if expected_digest and hashlib.sha256(encoded).hexdigest() != expected_digest:
        raise ValueError("public proof-input manifest differs from its reviewed hash")
    spec = json.loads(encoded)
    if spec.get("schema") != "cosmos.vault.public-proof-inputs/1":
        raise ValueError("unknown public proof-input manifest")
    def resolve(value):
        named = Path(value)
        return named.resolve(strict=True) if named.is_absolute() else (path.parent / named).resolve(strict=True)
    wheels = []
    for name, expected in spec["wheel_sha256"].items():
        wheel = resolve(name)
        if wheel.suffix != ".whl" or hashlib.sha256(wheel.read_bytes()).hexdigest() != expected:
            raise ValueError("public offline wheel differs from its reviewed hash")
        wheels.append(wheel)
    if not all(any(wheel.name.lower().startswith(package + "-") for wheel in wheels)
               for package in ("pip", "setuptools", "wheel")):
        raise ValueError("public proof inputs must carry their offline build backend")
    if not any(wheel.name.lower().startswith("psutil-7.2.2-") for wheel in wheels):
        raise ValueError("public proof inputs must carry pinned psutil==7.2.2 for protected owner cwd inspection")
    resolved = {**spec, "wheels": wheels, "manifest_sha256": hashlib.sha256(encoded).hexdigest(),
            **{key: resolve(spec[key]) for key in
            ("python_source", "git_source", "gh_source")}}
    if spec.get("linux_docker"):
        docker = dict(spec["linux_docker"])
        for key, digest in (("executable", "sha256"), ("buildx", "buildx_sha256")):
            source = resolve(docker[key])
            if hashlib.sha256(source.read_bytes()).hexdigest() != docker[digest]:
                raise ValueError("public Docker toolchain differs from its reviewed hash")
            docker[key] = str(source)
        resolved["linux_docker"] = docker
    return resolved


def candidate_wheels(source: Path, inputs: dict, output: Path) -> list[Path]:
    """Build this candidate through pip/setuptools in a disposable copy, preserving the judged repository."""
    from tools.cosmos_gate_holdout import safe_copy_tree
    output.mkdir()
    copied, driver, wheel_dir = output / "source", output / "driver", output / "wheels"
    refused = safe_copy_tree(source, copied)
    if refused:
        raise ValueError("candidate build copy refused: " + "; ".join(refused[:3]))
    wheel_dir.mkdir()
    dependencies = [wheel for wheel in inputs["wheels"] if not wheel.name.lower().startswith("cosmos_platform-")]
    environment = _environment(output / "home")
    _command([sys.executable, "-I", "-B", "-m", "venv", "--without-pip", driver], environment, output)
    interpreter = driver / "Scripts/python.exe"
    _command([sys.executable, "-I", "-B", "-m", "pip", "--python", interpreter, "install", "--no-deps",
              "--no-index", "--no-compile", *dependencies], environment, output)
    _command([interpreter, "-I", "-B", "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--no-index",
              "--wheel-dir", wheel_dir, copied], environment, output)
    generated = sorted(wheel_dir.glob("cosmos_platform-*.whl"))
    if len(generated) != 1:
        raise ValueError("candidate build did not produce exactly one Cosmos wheel")
    return [*dependencies, generated[0]]


def selected_proof_inputs(base: Path, *, explicit: str = "", expected: str | None = None,
                          bootstrap: str = "", bootstrap_expected: str | None = None) -> dict | None:
    installed = base / "cosmos-vault-proof.json"
    if installed.is_file():
        return proof_inputs(installed)  # a broken declared installed manifest raises; never try an outside fallback
    if (base / "cosmos-install.json").exists():
        raise RuntimeError("the protected runtime is missing its public offline proof inputs")
    if explicit:
        return proof_inputs(Path(explicit), expected)
    if bootstrap:
        return proof_inputs(Path(bootstrap), bootstrap_expected)
    return None


def installation_profile(python: str, reference: dict | None = None) -> dict:
    """Keep the existing approval floor, adding the merged registrations without changing their logical inputs."""
    from tools.cosmos_gate_service import strict_profile
    from tools import cosmos_gate_profile as rules
    prepared = strict_profile(python)
    if reference is None:
        return prepared  # public/candidate diagnostic template; not an owner migration receipt
    prepared["holdout"] = copy.deepcopy(reference.get("holdout"))
    prepared["real_projects"] = copy.deepcopy(reference.get("real_projects", []))
    prepared["budget_seconds"] = max(float(reference.get("budget_seconds", 0)), prepared["budget_seconds"])
    generated = {step["name"]: step for step in prepared["required"]}
    required = []
    for old in reference.get("required", []):
        step = copy.deepcopy(old)
        new = generated.pop(old["name"], None)
        if step.get("argv") and rules.normalized_argv(step)[0] == "<python>":
            step["argv"][0] = python
        if new:
            if new.get("module") != old.get("module"):
                raise ValueError("required module changed during owner profile preparation: " + old["name"])
            if new.get("always"):
                step["always"] = True
            if old.get("when_changed"):
                step["when_changed"] = list(dict.fromkeys([*old.get("when_changed", []), *new.get("when_changed", [])]))
            if new.get("timeout_s"):
                step["timeout_s"] = max(float(old.get("timeout_s", 900)), float(new["timeout_s"]))
        required.append(step)
    prepared["required"] = [*required, *generated.values()]
    required_names = {step["name"] for step in prepared["required"]}
    advisory = {step["name"]: step for step in reference.get("advisory", [])}
    advisory.update({step["name"]: step for step in prepared["advisory"]})
    prepared["advisory"] = [step for name, step in advisory.items() if name not in required_names]
    weaknesses = rules.weakenings(reference, prepared)
    if weaknesses:
        raise ValueError("owner installation profile is not additive: " + json.dumps(weaknesses))
    return prepared


def owner_packet(bundle: Path, spec: dict, packet: Path, reference_profile: dict | None = None) -> None:
    """Produce a literal bootstrap for the owner's elevated terminal, not auto-run code.

    The bootstrap verifies pinned plan/manifest bytes, creates an admin-only root
    atomically, copies only manifest files, verifies copied hashes, and only then
    executes the protected installer/interpreter. It never starts a service.
    """
    manifest = {"source": str(bundle.resolve()), "files": spec["files"]}
    manifest_file, plan_file = packet / "bundle-files.json", packet / "installation-plan.json"
    manifest_file.write_bytes(json.dumps(manifest, sort_keys=True, indent=2).encode())
    plan_file.write_bytes(json.dumps(spec, indent=2).encode())
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    stage = Path(spec["bundle"])
    parent = stage.parent
    if Path(spec["runtime_root"]).parent != parent or Path(spec["data_root"]).parent != parent:
        raise ValueError("the owner packet requires one new protected parent for staging/runtime/data")
    prepared_profile = installation_profile(str(Path(spec["runtime_root"]) / "python.exe"), reference_profile)
    profile_file = packet / "profile.json"
    profile_file.write_text(json.dumps(prepared_profile, indent=2), encoding="utf-8")
    (packet / "profile-migration.json").write_text(json.dumps({
        "diagnostic_template_only": reference_profile is None,
        "reference_profile_sha256": cosmos_vault.profile_sha256(reference_profile) if reference_profile else None,
        "prepared_profile_sha256": cosmos_vault.profile_sha256(prepared_profile),
        "logical_holdout": prepared_profile.get("holdout"),
        "actual_installed_holdout": str(Path(spec["data_root"]) / "rules/holdout/cases.json"),
        "private_material_provisioned": False,
        "note": "The installed vault resolver enforces the protected copy; logical metadata preserves the approved floor."
    }, indent=2), encoding="utf-8")
    ready = reference_profile is not None and spec.get("linux_docker") is not None
    blocked = "" if ready else "throw 'Diagnostic artifact only: reviewed owner profile and protected Docker toolchain preparation are required'"
    script = f"""# Review this literal block, then paste into the owner's elevated Windows PowerShell terminal.
# Do not execute an agent-editable bootstrap file with elevated authority.
$ErrorActionPreference = 'Stop'
{blocked}
$manifestPath = {quote(manifest_file)}
$planPath = {quote(plan_file)}
$expectedManifest = {quote(hashlib.sha256(manifest_file.read_bytes()).hexdigest())}
$expectedPlan = {quote(hashlib.sha256(plan_file.read_bytes()).hexdigest())}
$profilePath = {quote(profile_file)}
$expectedProfile = {quote(hashlib.sha256(profile_file.read_bytes()).hexdigest())}
$sha = [Security.Cryptography.SHA256]::Create()
$manifestBytes = [IO.File]::ReadAllBytes($manifestPath)
$planBytes = [IO.File]::ReadAllBytes($planPath)
$profileBytes = [IO.File]::ReadAllBytes($profilePath)
$hex = {{ param($b) ([BitConverter]::ToString($sha.ComputeHash($b))).Replace('-','').ToLowerInvariant() }}
if ((& $hex $manifestBytes) -ne $expectedManifest -or (& $hex $planBytes) -ne $expectedPlan) {{ throw 'reviewed packet changed' }}
if ((& $hex $profileBytes) -ne $expectedProfile) {{ throw 'reviewed profile changed' }}
$manifest = [Text.Encoding]::UTF8.GetString($manifestBytes) | ConvertFrom-Json
$plan = [Text.Encoding]::UTF8.GetString($planBytes) | ConvertFrom-Json
$parent = {quote(parent)}
$stage = {quote(stage)}
# Validate OS-owned ancestors before executing ANY copied interpreter. This is
# deliberately conservative: unknown writable principals require owner repair.
$knownAnchors = @([Environment]::GetFolderPath('ProgramFiles'), [Environment]::GetFolderPath('ProgramFilesX86'), [Environment]::GetFolderPath('CommonApplicationData'))
$programFiles = [IO.Path]::GetDirectoryName($parent)
if ($programFiles -notin $knownAnchors) {{ throw 'protected parent must be directly under an OS-known installation folder' }}
$privileged = @('S-1-5-18','S-1-5-32-544','S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464')
$ancestor = $programFiles
while ($ancestor) {{
    $existingAcl = Get-Acl -LiteralPath $ancestor
    if ($existingAcl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $privileged) {{ throw 'OS ancestor is not privileged-owned' }}
    $danger = 0x500D0042
    if ($ancestor -eq $programFiles) {{ $danger = $danger -bor 4 }}
    foreach ($rule in $existingAcl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {{
        if ($rule.AccessControlType -eq 'Allow' -and
            -not ($rule.PropagationFlags -band [Security.AccessControl.PropagationFlags]::InheritOnly) -and
            $rule.IdentityReference.Value -notin $privileged -and ([int64]$rule.FileSystemRights -band $danger)) {{
            throw 'OS ancestor grants an unprivileged principal replacement authority'
        }}
    }}
    $ancestor = [IO.Path]::GetDirectoryName($ancestor.TrimEnd([IO.Path]::DirectorySeparatorChar))
}}
$acl = New-Object Security.AccessControl.DirectorySecurity
$acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;RC;;;OW)')
if (Test-Path -LiteralPath $parent) {{ throw 'destination exists; reviewed upgrade/recovery required' }}
[IO.Directory]::CreateDirectory($parent, $acl) | Out-Null
[IO.Directory]::CreateDirectory($stage, $acl) | Out-Null
foreach ($entry in $manifest.files.PSObject.Properties) {{
    $relative = $entry.Name.Replace('/',[IO.Path]::DirectorySeparatorChar)
    $target = [IO.Path]::GetFullPath([IO.Path]::Combine($stage,$relative))
    if (-not $target.StartsWith($stage + [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) {{ throw 'bundle path escape' }}
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target)) | Out-Null
    [IO.File]::Copy([IO.Path]::Combine($manifest.source,$relative),$target,$false)
    if ((Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.Value) {{ throw 'copied bundle hash mismatch' }}
}}
$protectedPlan = [IO.Path]::Combine($parent,'installation-plan.json')
[IO.File]::WriteAllBytes($protectedPlan,$planBytes)
& ([IO.Path]::Combine($stage,'python.exe')) -I -B -m tools.cosmos_vault_install $protectedPlan --apply
if ($LASTEXITCODE -ne 0) {{ throw 'protected installer failed; no service was started' }}
Write-Output 'Installer: installed demand-start only; the service was not started. Profile: NOT yet complete.'
# Profile: write the verified bytes (never over an existing file), then hash-check, seal and verify them in one installer step.
$profileTarget = [IO.Path]::Combine($plan.data_root,'rules','profile.json')
$profileStream = [IO.File]::Open($profileTarget,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
try {{ $profileStream.Write($profileBytes,0,$profileBytes.Length) }} finally {{ $profileStream.Dispose() }}
& ([IO.Path]::Combine($stage,'python.exe')) -I -B -m tools.cosmos_vault_install $protectedPlan --seal-profile $expectedProfile
if ($LASTEXITCODE -ne 0) {{ throw 'profile hash check, seal or verification failed; the profile is NOT complete and no service was started' }}
Write-Output 'PROFILE COMPLETE: written, hash-checked, sealed and verified; the service was not started.'
Write-Output 'Remaining: provision private rules/credential and stop legacy gate at a verified boundary before owner starts the service.'
"""
    (packet / "OWNER-FINAL-ACTION.ps1.txt").write_text(script, encoding="utf-8")


def build(python_source: Path, git_source: Path, gh_source: Path, wheels: list[Path],
          output: Path, protected_parent: Path, gate_args: list[str], reference_profile: dict | None = None,
          linux_docker: dict | None = None) -> dict:
    _non_elevated()
    if output.exists():
        raise ValueError("choose a new bundle output; existing artifacts are never overwritten")
    # The protected parent is judged FIRST: it is the cheapest, most local refusal, and a caller who named a
    # user-writable parent needs to hear that before being told about a wheel set. The order of refusals is part of
    # the interface the caller reads.
    if not protected_parent.is_absolute() or not cosmos_vault.is_protected_parent(protected_parent):
        raise ValueError("choose a new protected parent: a Cosmos directory directly under Program Files, "
                         "Program Files (x86) or ProgramData (the OS-managed anchors the validator accepts)")
    if not wheels or any(p.suffix.lower() != ".whl" or not p.is_file() for p in wheels):
        raise ValueError("provide the exact local Cosmos and dependency wheels; network resolution is disabled")
    if len({p.name for p in wheels}) != len(wheels):
        raise ValueError("wheel filenames must be unique for unambiguous provenance")
    if not all(any(wheel.name.lower().startswith(package + "-") for wheel in wheels)
               for package in ("pip", "setuptools", "wheel")):
        raise ValueError("provide pinned pip, setuptools and wheel wheels for the offline candidate proof")
    if not any(wheel.name.lower().startswith("psutil-7.2.2-") for wheel in wheels):
        raise ValueError("provide the pinned psutil==7.2.2 wheel for protected owner cwd inspection")
    output.mkdir(parents=True)
    bundle, home, packet = output / "bundle", output / "build-home", output / "owner-packet"
    packet.mkdir()
    _copy_tree(python_source, bundle, python=True)
    _copy_tree(git_source, bundle / "bin/Git")
    _copy_tree(gh_source, bundle / "bin/GitHubCLI")
    (bundle / "Lib/site-packages").mkdir(parents=True, exist_ok=True)
    from tools.cosmos_vault_worker import RESTRICTED_TEMP_SITECUSTOMIZE
    (bundle / "Lib/sitecustomize.py").write_text(RESTRICTED_TEMP_SITECUSTOMIZE, encoding="utf-8")
    (bundle / "Scripts").mkdir(exist_ok=True)
    env = _environment(home)
    python = bundle / "python.exe"
    # The OFFLINE BUILD BACKEND (pip, setuptools, wheel) is a proof input, never protected-runtime content: its .pth
    # files execute imports at the interpreter's startup, which is exactly what the protected inventory refuses
    # (setuptools' distutils-precedence.pth runs a SETUPTOOLS_USE_DISTUTILS shim on every start). It stays required
    # and hash-pinned in proof-inputs, because the restricted candidate rebuilds the judged source through it, but
    # only the runtime's own wheels reach the bundle's site-packages.
    installed_wheels = [wheel for wheel in wheels if not _is_backend(wheel.name)]
    _command([sys.executable, "-I", "-B", "-m", "pip", "--python", python, "install", "--ignore-installed",
              "--no-deps", "--no-index", "--no-compile", *installed_wheels], env, output)
    _command([sys.executable, "-I", "-B", "-m", "pip", "--python", python, "check"], env, output)
    # Public, read-only offline inputs are part of the manifest/inventory and reachable by the restricted candidate.
    # They contain no owner home, credentials, private holdout or baseline. Future no-argument bundle proofs rebuild
    # the judged source with these dependencies rather than accepting the installed Cosmos wheel as candidate proof.
    proof = bundle / "proof-inputs"
    proof.mkdir()
    for wheel in wheels:
        shutil.copy2(wheel, proof / wheel.name)
    public_inputs = {"schema": "cosmos.vault.public-proof-inputs/1", "python_source": ".",
                     "git_source": "bin/Git", "gh_source": "bin/GitHubCLI",
                     "wheel_sha256": {"proof-inputs/" + p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in wheels}}
    installed_docker = None
    if linux_docker is not None:
        # The public artifact carries the CLI and its build frontend in the SAME complete
        # installation inventory. The trusted service never executes a user-local Docker binary.
        from tools.cosmos_vault_worker import read_pinned
        copied_docker = dict(linux_docker)
        installed_docker = dict(linux_docker)
        for key, digest_key, relative in (("executable", "sha256", "bin/Docker/docker.exe"),
                                          ("buildx", "buildx_sha256", "bin/Docker/plugins/docker-buildx.exe")):
            content, why = read_pinned(Path(linux_docker[key]))
            if content is None or hashlib.sha256(content).hexdigest() != linux_docker[digest_key]:
                raise ValueError("reviewed public Docker source changed: " + str(why or key))
            destination = bundle / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
            copied_docker[key] = relative
            installed_docker[key] = str(protected_parent / "runtime" / relative)
        public_inputs["linux_docker"] = copied_docker
    (bundle / "cosmos-vault-proof.json").write_text(json.dumps(public_inputs, indent=2), encoding="utf-8")
    # Pip launchers embed the temporary build interpreter path. They must never
    # become elevated owner entry points after relocation; use protected Python -I -m.
    for launcher in (bundle / "Scripts").iterdir():
        if launcher.is_dir():
            shutil.rmtree(launcher)
        else:
            launcher.unlink()
    for binary in (bundle / "bin/Git/cmd/git.exe", bundle / "bin/GitHubCLI/gh.exe"):
        if not binary.is_file():
            raise ValueError("complete Git and GitHub CLI distributions are required")
        _command([binary, "--version"], env, output)
    # Probe the actual protected runtime modules and the pinned owner-side process inspector.
    # The packet uses psutil to verify the legacy process's real cwd without executing legacy
    # Python elevated. Its Python/native origins and every judged module must stay in the bundle.
    probe = ("import json,sys; from pathlib import Path; import win32api,win32security,win32process,servicemanager;"
             " import psutil;from tools import cosmos_gate,cosmos_gate_holdout,cosmos_gate_linux,cosmos_vault_service,cosmos_vault_worker,cosmos_vault_install;"
             " root=Path(sys.executable).resolve().parent; assert Path(sys.base_prefix).resolve()==root;"
             " assert all(Path(p or '.').resolve().is_relative_to(root) for p in sys.path);"
             " modules=(cosmos_gate,cosmos_gate_holdout,cosmos_gate_linux,cosmos_vault_service,cosmos_vault_worker,cosmos_vault_install);"
             " assert all(Path(m.__file__).resolve().is_relative_to(root) for m in modules);"
             " assert psutil.__version__=='7.2.2';"
             " assert all(Path(p).resolve().is_relative_to(root) for p in (psutil.__file__,psutil._psplatform.cext.__file__));"
             " print(json.dumps({'python':sys.executable,'base_prefix':sys.base_prefix,'origins':[m.__file__ for m in modules]}))")
    origins = json.loads(_command([python, "-I", "-B", "-c", probe], env, output))
    files = installer.inventory(bundle)
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    # plan() hashes the actual built bytes; the owner's literal bootstrap will copy
    # those exact bytes into its protected sibling staging directory before apply.
    spec = installer.plan(bundle.resolve(), protected_parent / "runtime", protected_parent / "data", digest, gate_args,
                          installed_docker)
    spec["bundle"] = str(protected_parent / "staging")
    owner_packet(bundle, spec, packet, reference_profile)
    report = {"tree_sha256": digest, "files": files,
              "wheel_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in wheels},
              "origins": origins, "packet": str(packet), "installed": False, "service_started": False,
              "reference_profile_sha256": cosmos_vault.profile_sha256(reference_profile) if reference_profile else None}
    (output / "build-evidence.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("python-source", "git-source", "gh-source", "output", "protected-parent"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--wheel", type=Path, action="append", required=True)
    parser.add_argument("--gate-arg", action="append", default=[])
    parser.add_argument("--reference-profile", type=Path,
                        help="real owner preparation: preserve the actual approved profile's checks and logical inputs")
    parser.add_argument("--linux-docker", type=Path,
                        help="reviewed public JSON with Docker executable, sha256 and explicit npipe host; no secrets")
    args = parser.parse_args(argv)
    print(json.dumps(build(args.python_source, args.git_source, args.gh_source, args.wheel,
                           args.output, args.protected_parent, args.gate_arg,
                           json.loads(args.reference_profile.read_text(encoding="utf-8")) if args.reference_profile else None,
                           json.loads(args.linux_docker.read_text(encoding="utf-8")) if args.linux_docker else None), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
