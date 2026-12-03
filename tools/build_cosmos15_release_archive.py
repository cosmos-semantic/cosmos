"""Build deterministic offline assets for the immutable Cosmos 1.5 release."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys as _cosmos_sys
import pathlib as _cosmos_pathlib
_cosmos_root = str(_cosmos_pathlib.Path(__file__).resolve().parents[1])  # the file can run as a script from any folder
if _cosmos_root not in _cosmos_sys.path:
    _cosmos_sys.path.insert(0, _cosmos_root)
from tools import cosmos_proc as subprocess


ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "releases" / "cosmos-1.5"
MANIFEST = RELEASE / "manifest.json"
ASSETS = RELEASE / "assets"


# W1.02: bounded git children in the release packager (bulk local ops).
GIT_TIMEOUT = 120


def _run(args: list[str], *, binary: bool = False) -> bytes | str:
    completed = subprocess.run(args, cwd=ROOT, check=True, capture_output=True,
                               text=not binary, timeout=GIT_TIMEOUT)
    return completed.stdout


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    tag = manifest["release_tag"]
    commit = manifest["release_commit"]
    resolved = str(_run(["git", "rev-parse", f"{tag}^{{commit}}"])).strip()
    if resolved != commit:
        raise RuntimeError(f"{tag} resolves to {resolved}, expected {commit}")

    ASSETS.mkdir(parents=True, exist_ok=True)
    bundle = ROOT / manifest["release_assets"]["git_bundle"]
    source = ROOT / manifest["release_assets"]["source_tar_gz"]
    for generated in (bundle, source):
        if generated.exists():
            generated.unlink()

    subprocess.run(["git", "bundle", "create", str(bundle), tag], cwd=ROOT, check=True,
                   timeout=GIT_TIMEOUT)
    subprocess.run(
        ["git", "archive", "--format=tar.gz", f"--prefix=cosmos-1.5.0/", "-o", str(source), commit],
        cwd=ROOT,
        check=True,
        timeout=GIT_TIMEOUT,
    )

    inventory_path = ROOT / manifest["release_assets"]["source_inventory"]
    listing = _run(["git", "ls-tree", "-r", "-z", commit], binary=True)
    assert isinstance(listing, bytes)
    entries: list[str] = []
    for record in listing.split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        _mode, object_type, object_id = metadata.decode("ascii").split()
        if object_type != "blob":
            continue
        payload = _run(["git", "cat-file", "blob", object_id], binary=True)
        assert isinstance(payload, bytes)
        path = raw_path.decode("utf-8")
        entries.append(f"{hashlib.sha256(payload).hexdigest()}  {path}")
    inventory_path.write_text("\n".join(entries) + "\n", encoding="utf-8", newline="\n")

    checksum_targets = [
        bundle,
        source,
        inventory_path,
        RELEASE / "requirements-lock.txt",
        RELEASE / "sbom.spdx.json",
        RELEASE / "certification-index.json",
        RELEASE / "THIRD-PARTY-NOTICES.md",
        RELEASE / "evidence" / "reconstruction.json",
        RELEASE / "evidence" / "rollback-drill.json",
    ]
    checksum_targets.extend(sorted((RELEASE / "wheelhouse").glob("*.whl")))
    checksums_path = ROOT / manifest["release_assets"]["checksums"]
    lines = [f"{_sha256(path)}  {path.relative_to(ROOT).as_posix()}" for path in checksum_targets]
    checksums_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    print(json.dumps({
        "passed": True,
        "tag": tag,
        "commit": commit,
        "git_bundle": {"path": str(bundle), "bytes": bundle.stat().st_size, "sha256": _sha256(bundle)},
        "source_tar_gz": {"path": str(source), "bytes": source.stat().st_size, "sha256": _sha256(source)},
        "source_inventory_entries": len(entries),
        "checksums": str(checksums_path),
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
