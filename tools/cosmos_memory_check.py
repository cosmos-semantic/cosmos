"""Memory maintenance (F-012): flag remembered items that have gone stale or contradict each other.

Nothing here changes memory. ``check`` only reports; the person (or the agent, with the person's say) then retracts an item
(``cosmos memory retract``) or replaces it (``cosmos remember ... --supersedes``). A retracted item stays in the file, is
never bound again and is shown as retracted.

Findings, each naming the refs involved and what to do:
* ``stale``: an item's ``about`` names paths that are all gone from the project (deleted or renamed), so the item may no
  longer describe anything real;
* ``contradiction``: two active items of the same kind (decision or rule) talk about the same thing in different words
  (statement-based: they share content words). It is a *possible* conflict for a person to judge, not a proof;
* ``duplicate``: two active items of the same kind that say the same thing in different words.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from tools import cosmos_memory
from tools import cosmos_proc as subprocess


def _tracked_paths(root: Path) -> set[str] | None:
    try:
        done = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return {p for p in done.stdout.split("\0") if p}


def _looks_like_path(text: str) -> bool:
    return "/" in text or ("." in text and " " not in text and not text.replace(".", "").isdigit())


def _exists(about: str, tracked: set[str], root: Path) -> bool:
    norm = cosmos_memory._norm_path(about)
    lowered = {p.lower() for p in tracked}
    if norm in lowered or any(p.startswith(norm + "/") for p in lowered):
        return True
    return (root / about).exists()


def check(root: Path | str) -> dict[str, Any]:
    from tools.cosmos_bind import tokens
    root = Path(root).resolve()
    records, malformed = cosmos_memory.load(root)
    items = cosmos_memory.effective(records)
    active = [i for i in sorted(items.values(), key=lambda i: i.get("_line", 0)) if i["state"] == "active"]
    findings: list[dict[str, Any]] = []

    tracked = _tracked_paths(root)
    if tracked is not None:
        for item in active:
            paths = [a for a in item.get("about") or [] if _looks_like_path(str(a))]
            gone = [a for a in paths if not _exists(str(a), tracked, root)]
            if paths and len(gone) == len(paths):
                findings.append({
                    "type": "stale", "refs": [item["id"]], "statements": [item["statement"]],
                    "detail": "it is about " + ", ".join(gone) + ", which is no longer in the project",
                    "suggest": f"cosmos memory retract {item['id']} --reason \"<why>\", or replace it with "
                               f"cosmos remember \"...\" --supersedes {item['id']}"})

    for n, a in enumerate(active):
        for b in active[n + 1:]:
            if a.get("kind") != b.get("kind") or a.get("kind") not in ("decision", "rule"):
                continue
            if not cosmos_memory.same_topic(a["statement"], b["statement"]):
                continue
            same_words = set(tokens(a["statement"])) == set(tokens(b["statement"]))
            findings.append({
                "type": "duplicate" if same_words else "contradiction", "refs": [a["id"], b["id"]],
                "statements": [a["statement"], b["statement"]],
                "detail": ("they say the same thing in different words" if same_words else
                           "they talk about the same thing and may disagree"),
                "suggest": f"keep one: cosmos memory retract <the one that is wrong> --reason \"<why>\" "
                           f"(refs {a['id']}, {b['id']})"})
    return {"schema": "cosmos.memory-check/1", "project": str(root), "active_items": len(active),
            "malformed_lines": malformed, "findings": findings, "git_available": tracked is not None}


def render_text(report: dict[str, Any]) -> str:
    lines = [f"memory check: {report['active_items']} active item(s), {len(report['findings'])} finding(s)"]
    if not report["git_available"]:
        lines.append("  (git was not available, so stale paths were not checked)")
    if report["malformed_lines"]:
        lines.append(f"  {report['malformed_lines']} unreadable line(s) in {cosmos_memory.MEMORY_FILE}")
    for finding in report["findings"]:
        lines.append(f"- {finding['type']}: {finding['detail']}")
        for ref, statement in zip(finding["refs"], finding["statements"]):
            lines.append(f"    {ref}: {statement}")
        lines.append(f"    to fix: {finding['suggest']}")
    if not report["findings"]:
        lines.append("  nothing stale or contradicting")
    return "\n".join(lines)
