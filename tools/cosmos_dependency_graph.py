"""Cosmos Dependency Graph & Invalidation Engine (HYG-002).

Analyzes code import dependencies (Python AST and TypeScript/JS) and computes
blast radius and invalidation impacts per spec/hygiene/COSMOS-CERTIFICATION-CONTRACT.md.
"""

from __future__ import annotations

import ast
import os
import re
from tools import cosmos_proc as subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.cosmos_certification import CertificationLedger, CosmosCertificate

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class InvalidationReport:
    changed_files: list[str]
    impacted_files: list[str]
    impacted_components: list[str]
    staled_certificates: list[str]
    unaffected_certificates: list[str]


class RepositoryDependencyGraph:
    """Extracts and queries the repository file import dependency graph."""

    def __init__(self, repo_root: Path = ROOT):
        self.repo_root = repo_root.resolve()
        self.forward_graph: dict[str, set[str]] = defaultdict(set)  # file -> imported files
        self.reverse_graph: dict[str, set[str]] = defaultdict(set)  # file -> files that import it
        self.build_graph()

    def _normalize_path(self, path: Path | str) -> str:
        p = Path(path)
        if p.is_absolute():
            try:
                return str(p.resolve().relative_to(self.repo_root)).replace("\\", "/")
            except ValueError:
                return str(p).replace("\\", "/")
        return str(p).replace("\\", "/")

    SKIP_DIRS = {".git", "node_modules", "__pycache__", ".pytest_cache", ".cosmos", ".venv", "venv", "dist", "build", ".agents", ".copilot", ".roo", ".claude"}

    def _candidate_files(self) -> list[str]:
        """Source files as git sees them: tracked plus untracked-but-not-ignored.

        Respects .gitignore and .git/info/exclude, so ignored trees (other worktrees, research
        corpora, dependency folders) are never parsed. This took a pre-commit hygiene run from
        ~10.5 minutes to seconds (Assurance Kernel program, 2026-09-17). Falls back to a
        filtered directory walk only when the root is not a git repository.
        """
        try:
            completed = subprocess.run(
                ["git", "-C", str(self.repo_root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                capture_output=True, timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            completed = None
        if completed is not None and completed.returncode == 0:
            names = [n for n in completed.stdout.decode("utf-8", errors="replace").split("\0") if n]
            return [n for n in names if not (set(Path(n).parts) & self.SKIP_DIRS)]
        found = []
        for root, dirs, files in os.walk(self.repo_root):
            dirs[:] = [d for d in dirs if d not in self.SKIP_DIRS]
            for f in files:
                found.append(self._normalize_path(Path(root) / f))
        return found

    def build_graph(self):
        """Scans python and typescript files and indexes import statements."""
        for rel_path in self._candidate_files():
            if rel_path.endswith(".py"):
                self._scan_python_file(self.repo_root / rel_path, rel_path)
            elif rel_path.endswith((".ts", ".js")):
                self._scan_ts_file(self.repo_root / rel_path, rel_path)

    def _scan_python_file(self, full_path: Path, rel_path: str):
        try:
            content = full_path.read_text(encoding="utf-8")
            tree = ast.parse(content, filename=str(full_path))
        except Exception:
            return

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    resolved = self._resolve_python_import(alias.name)
                    if resolved:
                        self.forward_graph[rel_path].add(resolved)
                        self.reverse_graph[resolved].add(rel_path)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    resolved = self._resolve_python_import(node.module)
                    if resolved:
                        self.forward_graph[rel_path].add(resolved)
                        self.reverse_graph[resolved].add(rel_path)

    def _resolve_python_import(self, module_name: str) -> str | None:
        parts = module_name.split(".")
        # Try direct file
        as_file = self.repo_root / ("/".join(parts) + ".py")
        if as_file.is_file():
            return self._normalize_path(as_file)
        # Try package __init__.py
        as_pkg = self.repo_root / ("/".join(parts)) / "__init__.py"
        if as_pkg.is_file():
            return self._normalize_path(as_pkg)
        return None

    def _scan_ts_file(self, full_path: Path, rel_path: str):
        try:
            content = full_path.read_text(encoding="utf-8")
        except Exception:
            return

        import_pattern = re.compile(r"""(?:import|from)\s+['"](\.[^'"]+)['"]""")
        parent_dir = full_path.parent
        for match in import_pattern.finditer(content):
            raw_target = match.group(1)
            base_candidate = (parent_dir / raw_target).resolve()
            candidates = [
                base_candidate,
                Path(str(base_candidate) + ".ts"),
                Path(str(base_candidate) + ".js"),
                base_candidate / "index.ts",
                base_candidate / "index.js",
            ]
            for cand in candidates:
                try:
                    if cand.is_file():
                        resolved = self._normalize_path(cand)
                        self.forward_graph[rel_path].add(resolved)
                        self.reverse_graph[resolved].add(rel_path)
                        break
                except Exception:
                    pass

    def get_transitive_impact(self, modified_files: list[str]) -> set[str]:
        """Calculates all files downstream that depend on the modified files."""
        visited: set[str] = set()
        queue = [self._normalize_path(f) for f in modified_files]

        while queue:
            current = queue.pop(0)
            if current in visited:
                continue
            visited.add(current)
            for downstream in self.reverse_graph.get(current, set()):
                if downstream not in visited:
                    queue.append(downstream)

        return visited

class DependencyInvalidationEngine:
    """Evaluates certificate staleness against repository mutations and dependency impacts."""

    def __init__(self, ledger: CertificationLedger, dep_graph: RepositoryDependencyGraph | None = None):
        self.ledger = ledger
        self.dep_graph = dep_graph or RepositoryDependencyGraph(repo_root=ledger.repo_root)

    def evaluate_invalidation(self, modified_files: list[str]) -> InvalidationReport:
        norm_modified = [self.dep_graph._normalize_path(f) for f in modified_files]
        impacted_files = self.dep_graph.get_transitive_impact(norm_modified)

        active_certs = self.ledger.get_active_certificates()
        staled = []
        unaffected = []
        impacted_components = []

        for comp_ref, cert in active_certs.items():
            if cert.state != "VALID":
                continue

            cert_deps = [self.dep_graph._normalize_path(d) for d in cert.dependencies]
            direct_hits = [d for d in cert_deps if d in norm_modified]
            transitive_hits = [d for d in cert_deps if d in impacted_files and d not in norm_modified]

            if direct_hits or transitive_hits:
                impacted_components.append(comp_ref)
                if direct_hits:
                    reason = f"Direct dependency modified: {', '.join(direct_hits)}"
                else:
                    reason = f"Upstream transitive dependency modified: {', '.join(transitive_hits)}"

                self.ledger.update_certificate_state(
                    component_ref=comp_ref,
                    new_state="STALE",
                    reason=reason,
                    verifier="hygiene:dependency-invalidation",
                )
                staled.append(cert.certificate_id)
            else:
                unaffected.append(cert.certificate_id)

        return InvalidationReport(
            changed_files=norm_modified,
            impacted_files=sorted(impacted_files),
            impacted_components=sorted(impacted_components),
            staled_certificates=sorted(staled),
            unaffected_certificates=sorted(unaffected),
        )


# W1.02: bounded git children — a hung git must never read as an empty
# "nothing modified" result (loud failure, never empty-success).
GIT_TIMEOUT = 60


def detect_git_modified_files(repo_root: Path = ROOT) -> list[str]:
    """Queries git status and git diff for modified or staged files."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain", "--untracked-files=no"],
            check=True, capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
        files = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if line:
                parts = line.split(maxsplit=1)
                if len(parts) == 2:
                    files.append(parts[1])
        return files
    except subprocess.TimeoutExpired:
        raise
    except Exception:
        return []
