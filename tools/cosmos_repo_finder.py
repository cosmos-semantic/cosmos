"""Cosmos 1.5 — Local Repository Finder and Zero-Duplicate Resolver.

Given a remote Git URL (GitHub, GitLab, Bitbucket, Codeberg, etc.), this tool:
1. Normalizes the URL into a canonical provider/owner/repo identity.
2. Checks the durable ~/.cosmos/registry.json cache.
3. Scans common local developer roots (~, ~/Projects, ~/source/repos, ~/Desktop, etc.)
   for matching .git/config remotes (takes ~1-5ms).
4. If found locally, reuses the existing repository and NEVER double-clones.
5. Only if completely absent locally does it clone into ~/.cosmos/workspaces.
6. Automatically ensures Cosmos world initialization (init) and returns the bound brief.
"""
from __future__ import annotations

import json
import os
import re
from tools import cosmos_proc as subprocess
from pathlib import Path
from typing import Any

REGISTRY_PATH = Path.home() / ".cosmos" / "registry.json"


def normalize_git_url(url: str) -> str:
    """Convert any HTTPS, SSH, or Git URL into a canonical normalized signature."""
    url = url.strip().lower()
    url = re.sub(r"^(https?://|git@|ssh://git@|ssh://)", "", url)
    url = url.replace(":", "/")
    url = re.sub(r"\.git$", "", url)
    return url.rstrip("/")


def read_registry() -> dict[str, str]:
    if not REGISTRY_PATH.is_file():
        return {}
    try:
        data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items() if Path(v).is_dir()}
    except Exception:
        return {}


def register_repo(norm_url: str, local_path: Path) -> None:
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    registry = read_registry()
    registry[norm_url] = str(local_path.resolve())
    try:
        REGISTRY_PATH.write_text(json.dumps(registry, indent=2), encoding="utf-8")
    except Exception:
        pass


def _check_git_remote(dir_path: Path, target_norm: str) -> bool:
    git_config = dir_path / ".git" / "config"
    if not git_config.is_file():
        return False
    try:
        content = git_config.read_text(encoding="utf-8", errors="ignore")
        for line in content.splitlines():
            line_str = line.strip()
            if line_str.startswith("url ="):
                raw_url = line_str.split("=", 1)[1].strip()
                if normalize_git_url(raw_url) == target_norm:
                    return True
    except Exception:
        pass
    return False


def find_local_repo(target_url: str) -> Path | None:
    target_norm = normalize_git_url(target_url)
    if not target_norm:
        return None

    # Step 1: Check registry cache
    registry = read_registry()
    if target_norm in registry:
        cached = Path(registry[target_norm])
        if cached.is_dir() and _check_git_remote(cached, target_norm):
            return cached

    # Step 2: Check current working directory and parents
    cwd = Path.cwd().resolve()
    for candidate in [cwd, *cwd.parents]:
        if _check_git_remote(candidate, target_norm):
            register_repo(target_norm, candidate)
            return candidate

    # Step 3: Scan candidate developer folders
    home = Path.home().resolve()
    candidate_roots = [
        home / ".cosmos" / "workspaces",
        home / "Projects",
        home / "projects",
        home / "source" / "repos",
        home / "dev",
        home / "code",
        home / "Cosmos",
        home / "Desktop",
        home / "Documents",
        home,
    ]

    for base in candidate_roots:
        if not base.is_dir():
            continue
        if _check_git_remote(base, target_norm):
            register_repo(target_norm, base)
            return base
        try:
            for child in base.iterdir():
                if child.is_dir() and not child.name.startswith("."):
                    if _check_git_remote(child, target_norm):
                        register_repo(target_norm, child)
                        return child
        except Exception:
            pass

    return None


def resolve_or_clone_repo(
    url: str,
    *,
    branch: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    url = url.strip()
    target_norm = normalize_git_url(url)
    if not target_norm:
        return {"is_error": True, "error": "url is empty or invalid"}

    # 1. Search locally first!
    existing = find_local_repo(url)
    if existing is not None:
        target_dir = existing
        action = "located_existing"
        clone_needed = False
    else:
        # 2. Not found anywhere -> clone to ~/.cosmos/workspaces
        action = "cloned_new"
        clone_needed = True
        parts = [p for p in re.split(r"[/:]", target_norm) if p]
        repo_name = parts[-1] if parts else "project"
        owner_name = parts[-2] if len(parts) >= 2 else "remote"
        folder_name = f"{owner_name}_{repo_name}".replace(".", "_")
        workspaces_dir = Path.home() / ".cosmos" / "workspaces"
        workspaces_dir.mkdir(parents=True, exist_ok=True)
        target_dir = workspaces_dir / folder_name

        cmd = ["git", "clone"]
        if branch:
            cmd.extend(["--branch", branch])
        cmd.extend([url, str(target_dir)])
        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
        except subprocess.TimeoutExpired as exc:
            # W1.02: bounded, loud — a hung clone is an explicit error result,
            # never an infinite wait and never a silent "cloned" success.
            return {
                "is_error": True,
                "error": f"git clone timed out after 120s: {exc}",
                "url": url,
            }
        except subprocess.CalledProcessError as exc:
            return {
                "is_error": True,
                "error": f"git clone failed: {exc.stderr.strip() or str(exc)}",
                "url": url,
            }
        register_repo(target_norm, target_dir)

    # 3. Ensure Cosmos is initialized in the target repository
    try:
        from tools.cosmos15_operator import (
            bootstrap_developer_project,
            attach_adapters,
            install_git_hooks,
            MANIFEST_NAME,
        )
        display_name = name or target_dir.name
        manifest_path = target_dir / MANIFEST_NAME
        bootstrapped = False
        if not manifest_path.exists():
            bootstrap_developer_project(target_dir, name=display_name)
            bootstrapped = True
        attach_res = attach_adapters(target_dir, None)
        install_git_hooks(target_dir)
    except Exception as exc:
        return {
            "is_error": True,
            "error": f"Cosmos initialization failed on {target_dir}: {exc}",
            "local_path": str(target_dir),
        }

    # 4. Extract session brief from generated doorway
    agents_md = target_dir / "AGENTS.md"
    brief = ""
    if agents_md.is_file():
        brief = agents_md.read_text(encoding="utf-8")

    return {
        "ok": True,
        "action": action,
        "cloned": clone_needed,
        "url": url,
        "normalized_signature": target_norm,
        "local_path": str(target_dir.resolve()),
        "bootstrapped": bootstrapped,
        "adapters_attached": len(attach_res.get("attached", [])),
        "session_brief": brief,
        "message": (
            f"Existing repository found on disk at {target_dir}. Reused without double cloning."
            if not clone_needed
            else f"Repository cloned to {target_dir} and initialized into Cosmos."
        ),
    }