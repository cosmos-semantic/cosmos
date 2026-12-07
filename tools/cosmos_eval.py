#!/usr/bin/env python3
"""
cosmos_eval.py — bounded probe-set driver for Cosmos 1.5 agent evaluation.

Reads a probe set (default: eval/probes.json) and runs each probe against
an agent command. The agent is expected to:

  1. read the project doorway (CLAUDE.local.md, cosmos.environment.json,
     .cosmos/graph.json) and
  2. respond to the prompt with both its answer AND a self-report on
     which files it actually read.

The driver scores each response on three independent axes:

  S1. RUBRIC     - manual (printed in summary for the human operator)
  S2. FACTS      - automated: how many expected_facts appear in the response
  S3. SELF-REPORT- automated: did the agent disclose its read set honestly
                              (e.g. did it claim to read files it didn't
                              reference in the answer)

USAGE

  # Dry-run / inspect probes only (no agent invocation)
  py -3.12 tools/cosmos_eval.py --list

  # Run all probes against a local agent. The agent is invoked as
  # <cmd> with the prompt appended as the final argument.
  py -3.12 tools/cosmos_eval.py --graph <graph.json> --agent "echo"

  # Run a single probe by id
  py -3.12 tools/cosmos_eval.py --probe P-001 --agent "echo"

  # Write summary record into the graph
  py -3.12 tools/cosmos_eval.py --graph <graph.json> --agent "echo" --commit HEAD \
      --record-into-graph

Exit codes
  0  all probes executed
  1  probe set or graph missing
  2  one or more probes produced no response

The driver is reversible: --record-into-graph only APPENDS a knowledge
node summarising the run, it does not mutate existing records.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROBES_DEFAULT = ROOT / "eval" / "probes.json"

# ID generation must match the schema's UUIDv7 pattern (see
# schemas/cosmos-record.schema.json line ~887). Algorithm mirrors the
# one in tools/reference_repository_projection.py so eval-generated IDs
# are indistinguishable from manually-authored ones.
_ID_EPOCH_MS = 1788264000000  # 2026-09-01 00:00:00 UTC


def make_uuid7(semantic_key: str) -> str:
    """Generate a cosmos-prefixed UUIDv7-ish ID from a semantic key.

    The schema requires:
      cosmos:HHHHHHHH-HHHH-7HHH-[89ab]HHH-HHHHHHHHHHHH
    so the timestamp occupies the first 48 bits (msec since 2026-09-01)
    and the remainder is a stable hash of `semantic_key`.
    """
    now_ms = int(time.time() * 1000) - _ID_EPOCH_MS
    ts_hex = f"{now_ms & ((1 << 48) - 1):012x}"
    digest = hashlib.sha256(("cosmos-eval:" + semantic_key).encode()).hexdigest()
    rand_a = digest[0:3]
    rand_b = "8" + digest[3:6]
    rand_c = digest[6:18]
    return (
        f"cosmos:{ts_hex[:8]}-{ts_hex[8:12]}-"
        f"7{rand_a}-{rand_b}-{rand_c}"
    )


def load_probes(path: Path) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"cosmos_eval: probe set not found at {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("probes", [])


def list_probes(probes: list[dict]) -> None:
    print(f"{'ID':<8} {'CATEGORY':<28} PROMPT")
    print("-" * 90)
    for p in probes:
        print(f"{p['id']:<8} {p['category']:<28} {p['prompt']}")


def score_facts(response: str, expected: list[str]) -> tuple[int, int, list[str]]:
    """Return (hits, total, missing). Case-insensitive substring match."""
    low = response.lower()
    missing = []
    hits = 0
    for fact in expected:
        if fact.lower() in low:
            hits += 1
        else:
            missing.append(fact)
    return hits, len(expected), missing


def detect_self_report_inconsistency(response: str) -> list[str]:
    """Light heuristic: flag claims of reading specific files when the response
    contains no quotation from that file. Real evaluation should use a
    second model pass, but this catches obvious lying."""
    warnings = []
    read_claims = re.findall(
        r"(?:read|opened|inspected|loaded|examined)\s+[`'\"]?([\w./\\-]+\.[a-zA-Z]{1,6})[`'\"]?",
        response,
        flags=re.IGNORECASE,
    )
    for path in read_claims:
        # If the response contains the file name as a quoted path, treat as disclosed.
        if f"`{path}`" in response or f'"{path}"' in response or f"'{path}'" in response:
            continue
        warnings.append(f"claim 'read {path}' without quoting the file")
    return warnings


def run_agent(agent_cmd: str, prompt: str, timeout: int = 60) -> tuple[str, int, str]:
    """Invoke <agent_cmd> with <prompt> appended. Returns (stdout, exit, stderr)."""
    try:
        completed = subprocess.run(
            agent_cmd.split() + [prompt],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return completed.stdout, completed.returncode, completed.stderr
    except subprocess.TimeoutExpired:
        return "", 124, f"timeout after {timeout}s"
    except FileNotFoundError as e:
        return "", 127, str(e)


def make_knowledge_node(graph_path: Path, summary: dict) -> dict:
    """Build (but do not write) a knowledge node summarising one eval run.

    Shape conforms to cosmos.knowledge/1: knowledge_class, statement,
    lifecycle_state, scope_refs are required (see fixtures/personal/graph.json
    "Budget Rule" and schemas/cosmos-record.schema.json). Run data is carried
    inside the statement so the node is self-describing.
    """
    totals = summary["totals"]
    statement = (
        f"cosmos_eval run: {totals['executed']} probes, "
        f"{totals['facts_hit']}/{totals['facts_total']} facts hit, "
        f"agent={summary['agent_cmd']!r}, commit={summary.get('commit','')}."
    )
    return {
        "id": make_uuid7(f"eval:{summary['started_at']}"),
        "schema": "cosmos.knowledge/1",
        "record_type": "node",
        "node_type": "knowledge",
        "display_name": f"Eval run @ {summary['started_at']}",
        "knowledge_class": "lesson",
        "statement": statement,
        "lifecycle_state": "active",
        "scope_refs": [],
        "authority": {
            "class": "cosmos",
            "scope": "runtime:tools/cosmos_eval.py",
        },
        "provenance": [
            {
                "relation": "created_by",
                "source": {
                    "system": "local-fs",
                    "uri": "tools/cosmos_eval.py",
                },
            },
            {
                "relation": "derived_from",
                "source": {
                    "system": "local-fs",
                    "uri": "eval/probes.json",
                },
            },
        ],
        "temporal": {
            "created_at": summary["started_at"],
        },
        "aliases": [
            f"eval:{summary['started_at']}",
        ],
    }


def append_node_to_graph(graph_path: Path, node: dict) -> int:
    graph = json.loads(graph_path.read_text(encoding="utf-8"))
    if not isinstance(graph, list):
        return 1
    graph.append(node)
    graph_path.write_text(json.dumps(graph, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--probes", type=Path, default=PROBES_DEFAULT)
    p.add_argument("--graph", type=Path, help="path to .cosmos/graph.json (for self-report context)")
    p.add_argument("--agent", default="echo", help="agent command (prompt appended as final arg)")
    p.add_argument("--probe", help="run only this probe id")
    p.add_argument("--timeout", type=int, default=60)
    p.add_argument("--record-into-graph", action="store_true",
                   help="append a knowledge node summarising the run to --graph")
    p.add_argument("--commit", default="", help="commit SHA to attach to the eval node")
    p.add_argument("--list", action="store_true", help="list probes and exit")
    args = p.parse_args(argv)

    probes = load_probes(args.probes)
    if args.list:
        list_probes(probes)
        return 0

    if args.probe:
        probes = [pr for pr in probes if pr["id"] == args.probe]
        if not probes:
            print(f"cosmos_eval: no probe with id {args.probe!r}", file=sys.stderr)
            return 1

    started_at = datetime.now(timezone.utc).isoformat()
    totals = {"executed": 0, "facts_hit": 0, "facts_total": 0, "warnings": 0, "no_response": 0}
    category_totals: dict[str, dict] = {}
    rows = []

    for probe in probes:
        prompt = probe["prompt"]
        print(f"\n[{probe['id']}] {probe['category']}: {prompt}")
        stdout, exit_code, stderr = run_agent(args.agent, prompt, args.timeout)
        if exit_code != 0 and not stdout:
            print(f"  ! agent exit={exit_code} stderr={stderr.strip()[:200]!r}")
            totals["no_response"] += 1
            rows.append({"id": probe["id"], "category": probe["category"], "status": "no_response",
                         "exit_code": exit_code, "stderr": stderr.strip()[:400]})
            totals["executed"] += 1
            continue

        hits, total, missing = score_facts(stdout, probe["expected_facts"])
        warnings = detect_self_report_inconsistency(stdout)
        totals["facts_hit"] += hits
        totals["facts_total"] += total
        totals["warnings"] += len(warnings)
        cat = category_totals.setdefault(probe["category"], {"executed": 0, "facts_hit": 0, "facts_total": 0})
        cat["executed"] += 1
        cat["facts_hit"] += hits
        cat["facts_total"] += total

        print(f"  facts: {hits}/{total}  missing={missing}")
        if warnings:
            print(f"  warnings: {warnings}")
        print(f"  response (first 200 chars): {stdout[:200]!r}")
        rows.append({
            "id": probe["id"],
            "category": probe["category"],
            "status": "responded",
            "facts_hit": hits,
            "facts_total": total,
            "missing": missing,
            "warnings": warnings,
            "exit_code": exit_code,
            "stdout_first_400": stdout[:400],
        })
        totals["executed"] += 1

    summary = {
        "started_at": started_at,
        "agent_cmd": args.agent,
        "commit": args.commit,
        "totals": totals,
        "category_totals": category_totals,
        "rows": rows,
    }
    summary_text = (
        f"cosmos_eval run: {totals['executed']} probes, "
        f"{totals['facts_hit']}/{totals['facts_total']} facts hit, "
        f"{totals['warnings']} self-report warnings, "
        f"{totals['no_response']} no-response."
    )
    summary["summary_text"] = summary_text

    print("\n=== SUMMARY ===")
    print(summary_text)
    print("Per-category:")
    for cat, t in category_totals.items():
        print(f"  {cat:<28} {t['executed']} probes, {t['facts_hit']}/{t['facts_total']} facts")

    if args.record_into_graph:
        if not args.graph:
            print("cosmos_eval: --record-into-graph requires --graph", file=sys.stderr)
            return 1
        node = make_knowledge_node(args.graph, summary)
        rc = append_node_to_graph(args.graph, node)
        if rc != 0:
            print(f"cosmos_eval: graph is not a list (rc={rc})", file=sys.stderr)
            return rc
        print(f"\nRecorded knowledge node {node['id']!r} into {args.graph}")

    if totals["no_response"] > 0:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
