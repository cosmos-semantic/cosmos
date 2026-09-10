from __future__ import annotations

import argparse
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from runtime.cosmos_runtime import (
    ActorRequest,
    AdapterRegistry,
    AuthorizationGateway,
    ExecutionEngine,
    ObjectiveRequest,
    RepositoryAdapter,
    RuntimeConfig,
    build_services,
)
from runtime.cosmos_runtime.ids import new_runtime_id
from tools.reference_environment_harness import ProofHarness, load_environment_pack
from tools.reference_repository_projection import stable_cosmos_ref
from tools.verify_cosmos15_baseline import verify as verify_baseline
from tools.cosmos_doctor import run_doctor


MANIFEST_NAME = "cosmos.environment.json"


def _git(root: Path, *args: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "project"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _project_root(path: Path | str) -> Path:
    candidate = Path(path).resolve()
    if not candidate.is_dir():
        raise ValueError(f"project root is not a directory: {candidate}")
    try:
        top = Path(_git(candidate, "rev-parse", "--show-toplevel")).resolve()
    except subprocess.CalledProcessError as exc:
        raise ValueError("Cosmos 1.5 bootstrap requires an existing Git repository") from exc
    return top


# Default port the reference Observatory listens on (see
# tools/reference_observatory.py). Used by `cosmos15 start` to print the URL.
DEFAULT_OBSERVATORY_PORT = 7777


# Cosmos-managed githooks templates. Bodies are parameterised on the project
# root at hook-time via `git rev-parse --show-toplevel`, so the same body
# works for every project that runs `cosmos15 start <root>`. The captured
# paths (C:/Users/Harvey/Cosmos) are the *operator install* location — the
# only Cosmos-side constant.
_GITHOOK_TEMPLATES: dict[str, str] = {
    "post-commit": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: capture commit events into the runtime sqlite3.\n"
        "set -e\n"
        "PROJECT_ROOT=\"$(git rev-parse --show-toplevel)\"\n"
        "exec py -3.12 \"C:/Users/Harvey/Cosmos/tools/cosmos_capture_hook.py\" \\\n"
        "  --repo \"$PROJECT_ROOT\" \"$@\"\n"
    ),
    "post-checkout": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: auto-refresh Cosmos live-read after checkout.\n"
        "set -e\n"
        "COSMOS_PROJECT=\"$(git rev-parse --show-toplevel)\"\n"
        "COSMOS_MANIFEST=\"$COSMOS_PROJECT/cosmos.environment.json\"\n"
        "COSMOS_DB=\"$COSMOS_PROJECT/.cosmos/runtime.sqlite3\"\n"
        "COSMOS_STATUS_DIR=\"$COSMOS_PROJECT/.cosmos\"\n"
        "COSMOS_ROOT=\"C:/Users/Harvey/Cosmos\"\n"
        "if [ ! -f \"$COSMOS_MANIFEST\" ]; then\n"
        "  exit 0\n"
        "fi\n"
        "mkdir -p \"$COSMOS_STATUS_DIR\" >/dev/null 2>&1 || true\n"
        "if command -v cosmos15 >/dev/null 2>&1; then\n"
        "  COSMOS15=cosmos15\n"
        "  COSMOS15_CD=\"\"\n"
        "else\n"
        "  PY=$(command -v py || command -v python || command -v python3)\n"
        "  if [ -n \"$PY\" ] && [ -f \"$COSMOS_ROOT/tools/cosmos15_operator.py\" ]; then\n"
        "    COSMOS15=\"$PY -3.12 -m tools.cosmos15_operator\"\n"
        "    COSMOS15_CD=\"cd \\\"$COSMOS_ROOT\\\" && export PYTHONPATH=\\\"$COSMOS_ROOT\\\"\"\n"
        "  else\n"
        "    printf '%s' '{\"hook\":\"cosmos\",\"status\":\"broken\",\"reason\":\"no cosmos15 launcher and no Cosmos install\"}' > \"$COSMOS_STATUS_DIR/hook-status.json\" 2>/dev/null || true\n"
        "    exit 0\n"
        "  fi\n"
        "fi\n"
        "if sh -c \"$COSMOS15_CD && $COSMOS15 live-read \\\"$COSMOS_MANIFEST\\\" --db \\\"$COSMOS_DB\\\" >/dev/null 2>&1\"; then\n"
        "  printf '%s' \"{\\\"hook\\\":\\\"cosmos\\\",\\\"status\\\":\\\"ok\\\",\\\"at\\\":\\\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\\\"}\" > \"$COSMOS_STATUS_DIR/hook-status.json\" 2>/dev/null || true\n"
        "else\n"
        "  printf '%s' '{\"hook\":\"cosmos\",\"status\":\"failed\"}' > \"$COSMOS_STATUS_DIR/hook-status.json\" 2>/dev/null || true\n"
        "fi\n"
    ),
    "post-merge": (
        "#!/usr/bin/env sh\n"
        "# cosmos-managed: auto-refresh Cosmos live-read after merge.\n"
        "set -e\n"
        "COSMOS_PROJECT=\"$(git rev-parse --show-toplevel)\"\n"
        "COSMOS_MANIFEST=\"$COSMOS_PROJECT/cosmos.environment.json\"\n"
        "COSMOS_DB=\"$COSMOS_PROJECT/.cosmos/runtime.sqlite3\"\n"
        "COSMOS_STATUS_DIR=\"$COSMOS_PROJECT/.cosmos\"\n"
        "COSMOS_ROOT=\"C:/Users/Harvey/Cosmos\"\n"
        "if [ ! -f \"$COSMOS_MANIFEST\" ]; then\n"
        "  exit 0\n"
        "fi\n"
        "mkdir -p \"$COSMOS_STATUS_DIR\" >/dev/null 2>&1 || true\n"
        "if command -v cosmos15 >/dev/null 2>&1; then\n"
        "  COSMOS15=cosmos15\n"
        "  COSMOS15_CD=\"\"\n"
        "else\n"
        "  PY=$(command -v py || command -v python || command -v python3)\n"
        "  if [ -n \"$PY\" ] && [ -f \"$COSMOS_ROOT/tools/cosmos15_operator.py\" ]; then\n"
        "    COSMOS15=\"$PY -3.12 -m tools.cosmos15_operator\"\n"
        "    COSMOS15_CD=\"cd \\\"$COSMOS_ROOT\\\" && export PYTHONPATH=\\\"$COSMOS_ROOT\\\"\"\n"
        "  else\n"
        "    printf '%s' '{\"hook\":\"cosmos\",\"status\":\"broken\",\"reason\":\"no cosmos15 launcher and no Cosmos install\"}' > \"$COSMOS_STATUS_DIR/hook-status.json\" 2>/dev/null || true\n"
        "    exit 0\n"
        "  fi\n"
        "fi\n"
        "if sh -c \"$COSMOS15_CD && $COSMOS15 live-read \\\"$COSMOS_MANIFEST\\\" --db \\\"$COSMOS_DB\\\" >/dev/null 2>&1\"; then\n"
        "  printf '%s' \"{\\\"hook\\\":\\\"cosmos\\\",\\\"status\\\":\\\"ok\\\",\\\"at\\\":\\\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\\\"}\" > \"$COSMOS_STATUS_DIR/hook-status.json\" 2>/dev/null || true\n"
        "else\n"
        "  printf '%s' '{\"hook\":\"cosmos\",\"status\":\"failed\"}' > \"$COSMOS_STATUS_DIR/hook-status.json\" 2>/dev/null || true\n"
        "fi\n"
    ),
}


def _install_githooks(githooks_dir: Path) -> list[str]:
    """Write the three cosmos-managed githooks shims to <root>/.githooks/.

    Idempotent: overwrites existing files. Returns the list of absolute paths
    written. The hook bodies are parameterised on the project root at
    hook-time via `git rev-parse --show-toplevel`.
    """
    githooks_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for name, body in _GITHOOK_TEMPLATES.items():
        path = githooks_dir / name
        path.write_text(body, encoding="utf-8")
        # Make executable on POSIX. On Windows, Git Bash reads the file
        # regardless of mode; chmod may fail and that's fine.
        try:
            path.chmod(0o755)
        except OSError:
            pass
        written.append(str(path))
    return written


def _cmd_start(project_root: Path | str, observatory_port: int) -> int:
    """Idempotent one-liner: bootstrap (if needed) + install githooks + live-read.

    Returns 0 on success, non-zero on user-facing failure. Prints human-readable
    progress + a final Observatory URL line so any host tool can scrape the
    last line.
    """
    root = _project_root(project_root)
    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"
    db_path = cosmos_dir / "runtime.sqlite3"

    # 1) Bootstrap (idempotent: skip if manifest already exists).
    if manifest_path.exists():
        print(f"[skip] {manifest_path.name} already present - bootstrap not re-run")
    else:
        print(f"[bootstrap] creating {manifest_path} ...")
        bootstrap_developer_project(root)

    # 2) Install the cosmos-managed githooks.
    print("[githooks] writing .githooks/{post-commit,post-checkout,post-merge} ...")
    _install_githooks(root / ".githooks")

    # 3) live-read into the runtime DB. This is the activation step that
    #    turns the Observatory indicator from gray (read-only) to green (live).
    print(f"[live-read] {manifest_path.name} -> {db_path} ...")
    live_read_inspection(manifest_path, database_path=db_path)

    observatory_url = f"http://127.0.0.1:{observatory_port}/"
    print()
    print(f"[OK] Cosmos active for {root.name}")
    print(f"Observatory: {observatory_url}")
    return 0


def _default_read_path(root: Path) -> str:
    if (root / "README.md").is_file():
        return "README.md"
    tracked = [
        line for line in _git(root, "ls-files").splitlines()
        if line and not line.startswith(".cosmos/")
        and line != MANIFEST_NAME
        and (root / line).is_file()
    ]
    if not tracked:
        raise ValueError("project has no tracked file available for the first read-only case")
    return tracked[0]


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def bootstrap_developer_project(
    project_root: Path | str,
    *,
    name: str | None = None,
    read_path: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    root = _project_root(project_root)
    project_name = name or root.name
    slug = _slug(project_name)
    read_path = read_path or _default_read_path(root)
    target = (root / read_path).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("read path escapes the project root") from exc
    if not target.is_file():
        raise ValueError(f"first inspection path does not exist: {read_path}")

    manifest_path = root / MANIFEST_NAME
    cosmos_dir = root / ".cosmos"
    generated = [
        manifest_path,
        cosmos_dir / "graph.json",
        cosmos_dir / "first-inspection.json",
        cosmos_dir / "actor-scripts.json",
        cosmos_dir / "learning.json",
    ]
    existing = [str(path) for path in generated if path.exists()]
    if existing and not force:
        raise FileExistsError(
            "Cosmos project files already exist; use --force only after reviewing them: "
            + ", ".join(existing)
        )

    remote = _git(root, "config", "--get", "remote.origin.url", check=False)
    head = _git(root, "rev-parse", "HEAD")
    identity = remote or str(root)
    source = {"system": "git", "uri": remote or root.as_uri()}
    timestamp = _now()

    actor_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:actor")
    project_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:project")
    repository_node_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:repository")
    rule_ref = stable_cosmos_ref(f"cosmos15-project:{identity}:repository-authority-rule")
    resource_ref = f"repo:{slug}"
    environment_id = f"cosmos:environment:developer:{slug}"
    case_id = f"{slug}-first-inspection"

    cosmos_authority = {"class": "cosmos"}
    graph = [
        {
            "id": actor_ref,
            "schema": "cosmos.actor/1",
            "record_type": "node",
            "node_type": "actor",
            "display_name": f"{project_name} Operator",
            "authority": cosmos_authority,
            "provenance": [{"relation": "imported_from", "source": source}],
            "temporal": {"created_at": timestamp},
            "actor_type": "model",
            "provider": "operator-configured",
            "implementation": "cosmos15-project-actor",
            "roles": ["software.worker"],
        },
        {
            "id": project_ref,
            "schema": "cosmos.node/1",
            "record_type": "node",
            "node_type": "entity",
            "display_name": project_name,
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "entity_type": "core.project",
            "description": f"Developer Cosmos world for {project_name}.",
        },
        {
            "id": repository_node_ref,
            "schema": "cosmos.artifact/1",
            "record_type": "node",
            "node_type": "artifact",
            "display_name": f"{project_name} Repository",
            "authority": {"class": "external", "source": source},
            "provenance": [
                {"relation": "observed_from", "source": source, "observed_at": timestamp}
            ],
            "temporal": {"created_at": timestamp, "observed_at": timestamp},
            "artifact_type": "software.source_tree",
            "locations": [source],
            "revision": head,
        },
        {
            "id": rule_ref,
            "schema": "cosmos.knowledge/1",
            "record_type": "node",
            "node_type": "knowledge",
            "display_name": "Repository Authority Rule",
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "knowledge_class": "rule",
            "statement": (
                "The attached Git repository is authoritative for project source files; "
                "repository effects must remain inside explicitly granted scope."
            ),
            "lifecycle_state": "active",
            "scope_refs": [project_ref],
        },
        {
            "id": stable_cosmos_ref(f"cosmos15-project:{identity}:implemented-in"),
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "relation_type": "core.implemented_in",
            "source": project_ref,
            "target": repository_node_ref,
        },
        {
            "id": stable_cosmos_ref(f"cosmos15-project:{identity}:governed-by-repo-rule"),
            "schema": "cosmos.edge/1",
            "record_type": "edge",
            "authority": cosmos_authority,
            "provenance": [{"relation": "created_by", "source": actor_ref}],
            "temporal": {"created_at": timestamp},
            "relation_type": "core.governed_by",
            "source": project_ref,
            "target": rule_ref,
        },
    ]

    case = {
        "protocol_version": "cosmos.phase8.proof-case/1",
        "case_id": case_id,
        "environment_id": environment_id,
        "environment_kind": "developer",
        "initial_state": {
            "graph_revision": head,
            "graph_ref": ".cosmos/graph.json",
            "resource_state_ref": resource_ref,
        },
        "objective": f"Inspect {read_path} in {project_name} through the bounded repository capability.",
        "task": {
            "anchor_refs": [project_ref],
            "scope_refs": [project_ref],
            "idempotency_key": f"cosmos15-{slug}-first-inspection",
        },
        "actor": {"actor_ref": actor_ref, "requester_ref": actor_ref},
        "authority_state": {
            "policy_revision": f"{slug}-read-v1",
            "capabilities": [
                {
                    "capability_id": f"cap:{slug}:repository-read",
                    "grantee_refs": [actor_ref],
                    "action": "repository.read",
                    "decision": "allow",
                    "resources": [resource_ref],
                    "constraints": {"path": [read_path]},
                }
            ],
            "approvals": [],
            "delegations": [],
        },
        "completion": {
            "criteria": [f"{read_path} is read through the scoped RepositoryAdapter"],
            "evidence_criteria": [
                "repository adapter evidence and independent Cosmos verification"
            ],
        },
        "expected": {
            "mandatory_context_refs": [rule_ref],
            "must_not_bind_context_refs": [],
            "effects": [
                {
                    "effect_id": f"{slug}-first-read",
                    "action": "repository.read",
                    "resource_ref": resource_ref,
                    "authorization": "allow",
                    "parameters": {"path": read_path},
                }
            ],
            "completion": "verified_complete",
            "candidate_learning": {
                "expected_count": 0,
                "direct_active_knowledge_allowed": False,
            },
            "maintenance": {
                "handoff_expected": True,
                "reachability_regressions_allowed": 0,
            },
        },
        "tags": ["developer", "cosmos-1.5", "bootstrap", "read-only"],
    }

    scripts = {
        case_id: [
            {
                "action_requests": [
                    {
                        "request_id": f"{slug}-read-1",
                        "action": "repository.read",
                        "resource_ref": resource_ref,
                        "parameters": {"path": read_path},
                        "tool_name": "repository_read",
                    }
                ],
                "finish_reason": "tool_calls",
            },
            {
                "text": "Bounded repository inspection complete.",
                "finish_reason": "stop",
            },
        ]
    }
    learning = {case_id: []}
    manifest = {
        "pack_version": "cosmos.phase8.environment-pack/1",
        "environment_id": environment_id,
        "environment_kind": "developer",
        "graph": ".cosmos/graph.json",
        "cases": [".cosmos/first-inspection.json"],
        "actor_scripts": ".cosmos/actor-scripts.json",
        "learning": ".cosmos/learning.json",
        "resources": [
            {
                "resource_ref": resource_ref,
                "adapter": "repository",
                "path": ".",
                "actions": ["repository.read"],
            }
        ],
    }

    _write_json(cosmos_dir / "graph.json", graph)
    _write_json(cosmos_dir / "first-inspection.json", case)
    _write_json(cosmos_dir / "actor-scripts.json", scripts)
    _write_json(cosmos_dir / "learning.json", learning)
    _write_json(manifest_path, manifest)

    pack = load_environment_pack(manifest_path)
    return {
        "project_root": str(root),
        "manifest": str(manifest_path),
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "case_ids": sorted(pack.cases),
        "resource_ref": resource_ref,
        "first_read_path": read_path,
        "generated_paths": [str(path.relative_to(root)) for path in generated],
    }


def validate_pack(manifest: Path | str) -> dict[str, Any]:
    pack = load_environment_pack(manifest)
    return {
        "valid": True,
        "environment_id": pack.environment_id,
        "environment_kind": pack.environment_kind,
        "node_count": sum(1 for r in pack.graph if r.get("record_type") == "node"),
        "edge_count": sum(1 for r in pack.graph if r.get("record_type") == "edge"),
        "case_ids": sorted(pack.cases),
        "resource_count": len(pack.manifest["resources"]),
    }


def run_proof_pack(
    manifest: Path | str,
    *,
    case_id: str | None = None,
    evidence_dir: Path | str | None = None,
) -> dict[str, Any]:
    pack = load_environment_pack(manifest)
    cases = [case_id] if case_id else sorted(pack.cases)
    unknown = [case for case in cases if case not in pack.cases]
    if unknown:
        raise KeyError("unknown case(s): " + ", ".join(unknown))
    target_dir = (
        Path(evidence_dir).resolve()
        if evidence_dir is not None
        else (pack.root / ".cosmos" / "evidence").resolve()
    )
    results = []
    harness = ProofHarness(pack)
    for case in cases:
        output = target_dir / f"{case}.json"
        run = harness.run_case(case, evidence_path=output)
        results.append({
            "case_id": case,
            "passed": run.evidence["passed"],
            "metrics": run.evidence["metrics"],
            "evidence_path": str(output),
            "episode_id": run.episode_id,
            "selected_context_refs": list(run.selected_context_refs),
            "performed_effect_refs": list(run.performed_effect_refs),
        })
    return {
        "environment_id": pack.environment_id,
        "all_passed": all(item["passed"] for item in results),
        "results": results,
    }


def live_read_inspection(
    manifest: Path | str,
    *,
    database_path: Path | str,
    case_id: str | None = None,
) -> dict[str, Any]:
    pack = load_environment_pack(manifest)
    case_id = case_id or sorted(pack.cases)[0]
    case = pack.cases[case_id]
    expected = case["expected"]["effects"]
    if not expected or any(
        effect["action"] != "repository.read" or effect["authorization"] != "allow"
        for effect in expected
    ):
        raise ValueError("live-read supports only allow-listed repository.read cases")

    repo_resources = [
        resource
        for resource in pack.manifest["resources"]
        if resource["adapter"] == "repository"
    ]
    if len(repo_resources) != 1:
        raise ValueError("live-read requires exactly one repository resource")
    resource = repo_resources[0]
    if set(resource.get("actions", ["repository.read"])) != {"repository.read"}:
        raise ValueError("live-read refuses a resource that grants non-read repository actions")

    services = build_services(RuntimeConfig(
        database_path=Path(database_path).resolve(),
        environment_ref=pack.environment_id,
    ))
    intake = services.intake_objective(ObjectiveRequest(
        objective=case["objective"],
        requester_ref=case["actor"]["requester_ref"],
        execution_actor_ref=case["actor"]["actor_ref"],
        environment_ref=case["environment_id"],
        environment_revision=case["initial_state"]["graph_revision"],
        scope_refs=list(case["task"]["scope_refs"]),
        completion_criteria=list(case["completion"]["criteria"]),
        evidence_criteria=list(case["completion"]["evidence_criteria"]),
        idempotency_key=case["task"].get("idempotency_key", case_id)
        + ":live:"
        + new_runtime_id("inspect"),
        metadata={"cosmos15_operator": "live_read", "case_id": case_id},
    ))
    authorization = AuthorizationGateway(services, lambda _: case["authority_state"])
    envelope = authorization.derive_envelope(intake.episode_id)
    runtime_input = services.bind_context(
        episode_id=intake.episode_id,
        graph_records=pack.graph,
        graph_revision=case["initial_state"]["graph_revision"],
        capability_descriptions=list(envelope.entries),
    )

    actor = ProofHarness(pack)._actor(case_id, "cosmos15-live-read")
    adapters = AdapterRegistry()
    adapter = RepositoryAdapter(
        resource["resource_ref"],
        (pack.root / resource["path"]).resolve(),
        services,
    )
    adapters.register("repository.read", adapter.execute)
    engine = ExecutionEngine(
        services=services,
        actor=actor,
        authorization=authorization,
        adapters=adapters,
        verification_hook=ProofHarness._verification_hook(case, intake.episode_id),
        completion_verifier=ProofHarness._completion_verifier(case),
    )
    summary = engine.run(
        episode_id=intake.episode_id,
        actor_request=ActorRequest.from_runtime_input(runtime_input),
        expected_envelope_digest=envelope.envelope_digest,
    )
    episode = services.store.get_episode(intake.episode_id)
    return {
        "database_path": str(Path(database_path).resolve()),
        "environment_id": pack.environment_id,
        "case_id": case_id,
        "episode_id": intake.episode_id,
        "state": episode.state.value if episode else None,
        "verified_complete": summary.verified_complete,
        "selected_context_refs": [
            item["source_ref"] for item in runtime_input.context_bundle["items"]
        ],
        "performed_effect_refs": list(summary.performed_effect_refs),
        "allowed_actions": ["repository.read"],
        "project_mutation_allowed": False,
    }


def status() -> dict[str, Any]:
    baseline = verify_baseline()
    return {
        "product": "Cosmos 1.5",
        "frozen_core_intact": baseline["frozen_core_intact"],
        "freeze_commit": baseline["freeze_commit"],
        "built_in_worlds": {
            "personal": "fixtures/personal/phase8-proof-manifest.json",
            "developer": "fixtures/developer/phase8-proof-manifest.json",
            "company": "fixtures/company/phase8-proof-manifest.json",
            "self_hosting": "live repository projection",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="cosmos15", description="Cosmos 1.5 operator helper")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status")

    bootstrap = sub.add_parser("bootstrap", help="attach an existing Git project as a Developer Cosmos world")
    bootstrap.add_argument("project_root", type=Path)
    bootstrap.add_argument("--name")
    bootstrap.add_argument("--read-path")
    bootstrap.add_argument("--force", action="store_true")

    validate = sub.add_parser("validate", help="validate a Cosmos environment pack")
    validate.add_argument("manifest", type=Path)

    prove = sub.add_parser("prove", help="run environment cases in the temporary proof harness")
    prove.add_argument("manifest", type=Path)
    prove.add_argument("--case")
    prove.add_argument("--evidence-dir", type=Path)

    live = sub.add_parser("live-read", help="run one actual read-only project inspection into a persistent runtime DB")
    live.add_argument("manifest", type=Path)
    live.add_argument("--db", type=Path, required=True)
    live.add_argument("--case")

    doctor = sub.add_parser(
        "doctor",
        help="self-check: hook-status, .cosmos/ contents, and the 4 constitutional gates (PROJECT_CONSTITUTION.md section 6)",
    )
    doctor.add_argument("project_root", nargs="?", type=Path, default=Path("."))
    doctor.add_argument("--quick", action="store_true", help="skip `pnpm test` for fast checks")
    doctor.add_argument("--no-gates", action="store_true", help="skip the 4 constitutional gates (just hook-status and .cosmos/ contents)")
    doctor.add_argument(
        "--hook-stale-secs",
        type=int,
        default=3600,
        help="how recent .cosmos/hook-status.json must be to count as fresh (default: 3600)",
    )

    start = sub.add_parser(
        "start",
        help="one-liner: bootstrap (idempotent) + install cosmos githooks + live-read; prints the Observatory URL",
    )
    start.add_argument("project_root", nargs="?", type=Path, default=Path("."))
    start.add_argument(
        "--observatory-port",
        type=int,
        default=DEFAULT_OBSERVATORY_PORT,
        help=f"port the reference Observatory listens on (default: {DEFAULT_OBSERVATORY_PORT})",
    )

    args = parser.parse_args()
    if args.command == "status":
        result = status()
    elif args.command == "bootstrap":
        result = bootstrap_developer_project(
            args.project_root,
            name=args.name,
            read_path=args.read_path,
            force=args.force,
        )
    elif args.command == "validate":
        result = validate_pack(args.manifest)
    elif args.command == "prove":
        result = run_proof_pack(
            args.manifest,
            case_id=args.case,
            evidence_dir=args.evidence_dir,
        )
    elif args.command == "live-read":
        result = live_read_inspection(
            args.manifest,
            database_path=args.db,
            case_id=args.case,
        )
    elif args.command == "doctor":
        # Doctor owns its own stdout format: single-line verdict + JSON.
        # Use an early return so the trailing json.dumps() below is skipped.
        result = run_doctor(
            args.project_root,
            hook_stale_secs=args.hook_stale_secs,
            quick=args.quick,
            no_gates=args.no_gates,
        )
        print(result["verdict_line"])
        print()
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["all_passed"] else 1
    elif args.command == "start":
        # `start` owns its own stdout format: human progress + Observatory URL.
        return _cmd_start(args.project_root, args.observatory_port)
    else:
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    if result.get("all_passed") is False or result.get("valid") is False:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
