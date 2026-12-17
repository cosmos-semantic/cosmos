"""Verify the immutable Cosmos 1.5 source-release archive metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "releases" / "cosmos-1.5" / "manifest.json"


# W1.02: bounded git children in the release verifier (bulk local ops).
GIT_TIMEOUT = 120


def _run(args: list[str], *, cwd: Path = ROOT, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        check=True,
        text=True,
        capture_output=capture,
        env={**os.environ, "PYTHONPATH": str(cwd)},
        timeout=GIT_TIMEOUT,
    )


def _resolve_commit(ref: str) -> str:
    return _run(["git", "rev-parse", f"{ref}^{{commit}}"]).__getattribute__("stdout").strip()


def _archive_digest(commit: str) -> str:
    completed = subprocess.run(
        ["git", "archive", "--format=tar", commit],
        cwd=ROOT,
        check=True,
        capture_output=True,
        timeout=GIT_TIMEOUT,
    )
    return hashlib.sha256(completed.stdout).hexdigest()


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_checksums(path: Path) -> list[str]:
    errors: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, relative = line.split("  ", 1)
        target = (ROOT / relative).resolve()
        try:
            target.relative_to(ROOT.resolve())
        except ValueError:
            errors.append(f"checksum target escapes repository: {relative}")
            continue
        if not target.is_file():
            errors.append(f"checksum target is missing: {relative}")
        elif _file_digest(target) != expected:
            errors.append(f"checksum mismatch: {relative}")
    return errors


def verify_metadata() -> dict[str, object]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    errors: list[str] = []

    release_commit = manifest["release_commit"]
    release_tree = manifest["release_tree"]
    architecture_commit = manifest["architecture_freeze_commit"]
    architecture_tree = manifest["architecture_freeze_tree"]
    tag = manifest["release_tag"]

    for label, value in (("release_commit", release_commit), ("architecture_freeze_commit", architecture_commit)):
        try:
            resolved = _resolve_commit(str(value))
        except subprocess.CalledProcessError:
            errors.append(f"{label} is not present in the Git object database: {value}")
            continue
        if resolved != value:
            errors.append(f"{label} resolves to {resolved}, expected {value}")

    for label, commit, expected in (
        ("release_tree", release_commit, release_tree),
        ("architecture_freeze_tree", architecture_commit, architecture_tree),
    ):
        try:
            actual = _run(["git", "rev-parse", f"{commit}^{{tree}}"]).__getattribute__("stdout").strip()
            if actual != expected:
                errors.append(f"{label} is {actual}, expected {expected}")
        except subprocess.CalledProcessError:
            errors.append(f"could not resolve {label} from {commit}")

    try:
        tag_type = _run(["git", "cat-file", "-t", tag]).stdout.strip()
        tag_commit = _resolve_commit(tag)
        if tag_type != "tag":
            errors.append(f"{tag} must be an annotated tag, found {tag_type}")
        if tag_commit != release_commit:
            errors.append(f"{tag} resolves to {tag_commit}, expected {release_commit}")
    except subprocess.CalledProcessError:
        errors.append(f"release tag is missing: {tag}")

    actual_digest = _archive_digest(str(release_commit))
    expected_digest = manifest["source_archive"]["sha256"]
    if actual_digest != expected_digest:
        errors.append(f"source archive SHA-256 is {actual_digest}, expected {expected_digest}")

    required = [
        ROOT / manifest["dependency_lock"],
        ROOT / manifest["sbom"],
        ROOT / manifest["certification"],
        ROOT / manifest["empirical_baseline"],
        ROOT / manifest["recovery_runbook"],
        *(ROOT / value for value in manifest["release_assets"].values()),
    ]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.is_file()]
    if missing:
        errors.append(f"release evidence files are missing: {', '.join(missing)}")
    else:
        errors.extend(_verify_checksums(ROOT / manifest["release_assets"]["checksums"]))

    try:
        bundle = ROOT / manifest["release_assets"]["git_bundle"]
        _run(["git", "bundle", "verify", str(bundle)])
    except subprocess.CalledProcessError as exc:
        errors.append(f"Git bundle verification failed: {exc.stderr}")

    return {
        "passed": not errors,
        "product": manifest["product"],
        "version": manifest["version"],
        "release_tag": tag,
        "release_commit": release_commit,
        "release_tree": release_tree,
        "architecture_freeze_commit": architecture_commit,
        "architecture_freeze_tree": architecture_tree,
        "source_archive_sha256": actual_digest,
        "cryptographically_signed": manifest["signature"]["cryptographic_signature"],
        "errors": errors,
    }


def verify_clean_checkout(python: str, full: bool) -> list[dict[str, object]]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    commit = manifest["release_commit"]
    results: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="cosmos15-release-") as tmp:
        checkout = Path(tmp) / "source"
        checkout.mkdir()
        bundle = ROOT / manifest["release_assets"]["git_bundle"]
        _run(["git", "init", "--quiet"], cwd=checkout)
        _run(["git", "fetch", "--quiet", str(bundle), f"refs/tags/{manifest['release_tag']}:refs/tags/{manifest['release_tag']}"], cwd=checkout)
        _run(["git", "checkout", "--quiet", "--detach", manifest["release_tag"]], cwd=checkout)
        if _resolve_checkout_state(checkout) != (commit, manifest["release_tree"]):
            raise RuntimeError("offline bundle checkout does not match the release commit/tree")
        if _run(["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=checkout).stdout.strip():
            raise RuntimeError("offline bundle checkout is not clean")
        commands = [[python, "-m", "tools.verify_cosmos15_baseline"]]
        if full:
            commands.extend(
                [
                    [python, "-m", "unittest", "discover", "-s", "runtime/tests", "-v"],
                    [python, "tools/validate_ontology.py"],
                ]
            )
        for command in commands:
            completed = _run(command, cwd=checkout)
            results.append(
                {
                    "command": command,
                    "passed": True,
                    "stdout_tail": completed.stdout[-2000:],
                    "stderr_tail": completed.stderr[-2000:],
                }
            )
    return results


def _resolve_checkout_state(checkout: Path) -> tuple[str, str]:
    commit = _run(["git", "rev-parse", "HEAD"], cwd=checkout).stdout.strip()
    tree = _run(["git", "rev-parse", "HEAD^{tree}"], cwd=checkout).stdout.strip()
    return commit, tree


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clean-checkout", action="store_true", help="clone and verify the release commit")
    parser.add_argument("--full", action="store_true", help="run the full committed runtime suite and ontology validation")
    parser.add_argument("--python", default=sys.executable, help="Python executable for clean-checkout verification")
    args = parser.parse_args()

    result = verify_metadata()
    if result["passed"] and args.clean_checkout:
        try:
            result["clean_checkout"] = verify_clean_checkout(args.python, args.full)
        except subprocess.CalledProcessError as exc:
            result["passed"] = False
            result["errors"].append(
                f"clean-checkout command failed ({exc.returncode}): {' '.join(exc.cmd)}\n{exc.stdout}\n{exc.stderr}"
            )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
