from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import RuntimeConfig
from .services import build_services


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cosmos-runtime")
    sub = parser.add_subparsers(dest="command", required=True)
    health = sub.add_parser("health", help="initialize runtime state and report health")
    health.add_argument("--db", type=Path, default=None)
    continuation = sub.add_parser(
        "continuation",
        help="autonomous continuation: what is actionable now, from durable truth",
    )
    continuation.add_argument("--db", type=Path, default=None)
    continuation.add_argument(
        "--json", action="store_true", help="emit full JSON verdict detail",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = RuntimeConfig.from_env()
    if args.db is not None:
        config = RuntimeConfig(
            database_path=args.db,
            environment_ref=config.environment_ref,
            log_level=config.log_level,
        )
    services = build_services(config)
    if args.command == "health":
        result = services.store.health()
        result.update({
            "runtime": "cosmos",
            "environment_ref": services.config.environment_ref,
            "database_path": str(services.config.database_path),
        })
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] == "ok" else 1
    if args.command == "continuation":
        engine = services.continuation()
        verdict = engine.select_next()
        result = verdict.to_dict()
        result["actionable_tasks"] = [t.task_ref for t in engine.actionable_tasks()]
        result["verification_pending"] = [t.task_ref for t in engine.verification_pending_tasks()]
        result["human_required"] = [t.task_ref for t in engine.human_required_tasks()]
        result["in_flight"] = [t.task_ref for t in engine.in_flight_tasks()]
        print(json.dumps(result, sort_keys=True, indent=2 if args.json else None))
        # Exit codes: 0 = continue (work exists), 3 = escalate, 4 = finish.
        if verdict.decision.value == "escalate":
            return 3
        if verdict.decision.value == "finish":
            return 4
        return 0
    return 2
