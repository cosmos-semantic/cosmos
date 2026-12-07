"""Trusted parent for the existing F-009 Docker identity proof.

The candidate supplies only a disposable public build context. It never receives a Docker
socket, host mount, service environment or Docker client authority. This module is imported
by the accepted-main gate, not from the candidate's tools directory.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import uuid

from tools import cosmos_proc as proc

MAXIMUM = 8 * 1024 * 1024
PIPE = re.compile(r"^npipe:////\./pipe/[A-Za-z0-9_.-]+$")
IMAGE = re.compile(r"^sha256:[0-9a-f]{64}$")


def canonical_step(step: dict) -> bool:
    """A profile name cannot turn arbitrary candidate argv into a trusted command."""
    argv = list(step.get("argv", []))
    if len(argv) > 1 and argv[1] == "-B":
        argv.pop(1)
    return (step.get("name") == "demo:vault_linux" and len(argv) == 2 and
            Path(str(argv[0])).name.lower() in {"python", "python.exe", "python3", "python3.exe"} and
            str(argv[1]).replace("\\", "/") == "scripts/demo/vault_linux_demo.py")


def _command(argv: list[str], environment: dict[str, str], cwd: Path,
             deadline: float) -> tuple[int, str]:
    """Bound both streams while running; output overflow and timeout are failures."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("the Linux proof exhausted its check budget")
    child = proc.Popen(argv, cwd=str(cwd), env=environment, stdin=proc.DEVNULL,
                       stdout=proc.PIPE, stderr=proc.PIPE)
    captured: list[bytes] = [b"", b""]
    overflow = threading.Event()
    capture_errors: list[str] = []

    def read(stream, index):
        chunks, size = [], 0
        try:
            while True:
                block = stream.read(65536)
                if not block:
                    break
                remaining = MAXIMUM - size
                if remaining > 0:
                    chunks.append(block[:remaining])
                size += len(block)
                if size > MAXIMUM:
                    overflow.set()
                    proc.kill_tree(child.pid)
                    break
        except Exception as exc:
            capture_errors.append(type(exc).__name__)
            proc.kill_tree(child.pid)
        finally:
            try:
                stream.close()
            except Exception as exc:
                capture_errors.append(type(exc).__name__)
            captured[index] = b"".join(chunks)

    threads = [threading.Thread(target=read, args=(stream, i), daemon=True)
               for i, stream in enumerate((child.stdout, child.stderr))]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        code = child.wait(timeout=left)
    except proc.TimeoutExpired:
        proc.kill_tree(child.pid)
        child.wait(timeout=15)
        timed_out = True
    finally:
        for thread in threads:
            thread.join(timeout=15)
    text = b"\n".join(captured).decode("utf-8", "replace")
    problem = ("the Linux proof command timed out" if timed_out else
               "the Linux proof output capture failed: " + ",".join(capture_errors) if capture_errors else
               "the Linux proof exceeded bounded output capture" if overflow.is_set() or any(t.is_alive() for t in threads)
               else None)
    if problem:
        error = TimeoutError(problem) if timed_out else RuntimeError(problem)
        error.capture = text
        raise error
    return code, text


def run(candidate: Path, timeout: float, evidence_home: Path) -> dict:
    """Run the unchanged Dockerfile/Linux controls behind fixed host-side operations.

    Executable and endpoint are owner-provisioned trusted service settings, never profile
    argv or candidate data. No default owner Docker context or credential directory is used.
    """
    from tools import cosmos_gate_holdout as holdout, cosmos_vault as vault
    started = time.monotonic()
    evidence_home.mkdir(parents=True, exist_ok=True)
    receipt = Path(tempfile.mkdtemp(prefix="vault-linux-", dir=evidence_home))
    report = {"status": "fail", "seconds": 0.0, "evidence": str(receipt)}
    try:
        executable = Path(os.environ.get("COSMOS_VAULT_DOCKER_EXECUTABLE", ""))
        buildx = Path(os.environ.get("COSMOS_VAULT_DOCKER_BUILDX", ""))
        protected = Path(os.environ.get("COSMOS_VAULT_PROTECTED_ROOT", ""))
        endpoint = os.environ.get("COSMOS_VAULT_DOCKER_HOST", "")
        if (not executable.is_absolute() or not executable.is_file() or
                not buildx.is_absolute() or not buildx.is_file() or buildx.name != "docker-buildx.exe" or
                not PIPE.fullmatch(endpoint)):
            raise RuntimeError("the protected Linux proof needs the reviewed Docker CLI and explicit named-pipe endpoint")
        if not protected.is_absolute() or any(not binary.resolve().is_relative_to(protected.resolve())
                                              for binary in (executable, buildx)):
            raise RuntimeError("the Docker toolchain must be inside the complete protected runtime bundle")
        # Use the installation's existing OS-anchor/agent-mutation assessment. An owner
        # supplying a path is not proof that a candidate cannot replace that executable.
        from tools import cosmos_vault_acl as acl
        agent = os.environ.get("COSMOS_VAULT_AGENT_SID")
        anchors = [root.parent for root in vault.trusted_anchors()]
        for binary, digest_key in ((executable, "COSMOS_VAULT_DOCKER_SHA256"),
                                   (buildx, "COSMOS_VAULT_DOCKER_BUILDX_SHA256")):
            if not agent or not any(binary.resolve().is_relative_to(root) for root in anchors):
                raise RuntimeError("the Docker toolchain is not under a trusted OS installation anchor")
            anchor = next(root for root in anchors if binary.resolve().is_relative_to(root))
            for path in dict.fromkeys((binary, *vault._ancestors(binary, anchor), anchor)):
                if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
                    raise RuntimeError("the Docker toolchain has a refused link/reparse point")
                mask, why = vault.agent_mask(path, agent)
                change = (sum(acl.MODIFY_RIGHTS.values()) if path == binary else
                          acl.DELETE | acl.WRITE_DAC | acl.WRITE_OWNER | acl.FILE_DELETE_CHILD)
                if why or mask & change or acl.owner_sid(path) not in vault.trusted_owner_sids():
                    raise RuntimeError("the agent can mutate the Docker toolchain or an ancestor")
            expected = os.environ.get(digest_key, "")
            if not re.fullmatch(r"[0-9a-f]{64}", expected) or hashlib.sha256(binary.read_bytes()).hexdigest() != expected:
                raise RuntimeError("the Docker toolchain differs from the owner's reviewed executable digests")
        with tempfile.TemporaryDirectory(prefix="cosmos-linux-parent-") as temporary:
            job = Path(temporary)
            context = job / "candidate"
            refused = holdout.safe_copy_tree(Path(candidate), context)
            if refused:
                raise RuntimeError("public Docker context copy refused: " + "; ".join(refused[:3]))
            # Git metadata may name private repositories/credentials and is not build input.
            import shutil
            shutil.rmtree(context / ".git", ignore_errors=True)
            if (context / ".git").exists():
                raise RuntimeError("Git metadata was not removed from the public Docker context")
            if not (context / "Dockerfile.vault").is_file() or not (context / "scripts/demo/vault_linux.sh").is_file():
                raise RuntimeError("the candidate is missing its required Linux recipe or identity controls")
            config = job / "docker-config"
            config.mkdir()
            # Docker's first-priority plugin directory pins buildx rather than discovering
            # an owner's plugin or a different system-wide build frontend.
            (config / "config.json").write_text(json.dumps({"cliPluginsExtraDirs": [str(buildx.parent)]}),
                                                encoding="utf-8")
            # Docker CLI has only Windows system keys and a private disposable HOME.
            inherited = {k.upper(): v for k, v in os.environ.items()}
            environment = {k: inherited[k.upper()] for k in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT")
                           if k.upper() in inherited}
            environment.update(HOME=str(job), USERPROFILE=str(job), TEMP=str(job), TMP=str(job),
                               PATH=str(executable.parent), DOCKER_CONFIG=str(config))
            prefix = [str(executable), "--config", str(config), "--host", endpoint]
            deadline = started + max(1.0, timeout)
            iid = job / "image-id"
            name = "cosmos-vault-proof-" + uuid.uuid4().hex
            code, output = _command([*prefix, "build", "-q", "--iidfile", str(iid),
                                     "-t", name, "-f", "Dockerfile.vault", "."], environment, context, deadline)
            (receipt / "build.txt").write_text(output, encoding="utf-8")
            if code:
                raise RuntimeError(f"the candidate Docker image build exited {code}")
            image = iid.read_text(encoding="utf-8").strip()
            if not IMAGE.fullmatch(image):
                raise RuntimeError("Docker did not return one image content digest")
            try:
                code, output = _command([*prefix, "run", "--rm", "--name", name, image],
                                         environment, context, deadline)
                (receipt / "run.txt").write_text(output, encoding="utf-8")
            except Exception as exc:
                if getattr(exc, "capture", None) is not None:
                    (receipt / "run-interrupted.txt").write_text(exc.capture, encoding="utf-8")
                raise
            finally:
                # Killing a Docker client alone does not stop its daemon-owned container.
                # Cleanup is scoped to our unpredictable name, never a candidate-supplied ID.
                _command([*prefix, "rm", "-f", name], environment, context, time.monotonic() + 30)
                _command([*prefix, "image", "rm", name], environment, context, time.monotonic() + 30)
            failures = [line for line in output.splitlines() if line.startswith("FAIL")]
            report.update(status="pass" if code == 0 and not failures else "fail", exit=code,
                          image=image, recipe_sha256=hashlib.sha256((context / "Dockerfile.vault").read_bytes()).hexdigest(),
                          tail=output[-400:], boundary="trusted-parent Docker; candidate has no daemon authority")
    except Exception as exc:
        if getattr(exc, "capture", None) is not None:
            (receipt / "interrupted.txt").write_text(exc.capture, encoding="utf-8")
        report["tail"] = f"trusted Linux proof refused: {type(exc).__name__}: {exc}"
    report["seconds"] = round(time.monotonic() - started, 2)
    (receipt / "result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
