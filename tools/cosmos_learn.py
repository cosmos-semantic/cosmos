"""End-of-session learning (F-010): propose what is worth remembering, store nothing without a yes.

At the end of a session ``cosmos learn`` reads the session's text, picks out the decisions, rules and lessons the PERSON
stated, drops anything that is not worth keeping, and writes the rest as PROPOSALS under ``.cosmos/learn/``. Nothing
reaches ``cosmos-memory.jsonl`` until a person confirms it (``cosmos learn confirm``). Rejected proposals are remembered
as rejected, so they are never proposed again.

What is left out (the "no junk" rule): questions; requests and commands to the agent; anything with code, a shell
command, a URL, a temp path or a commit hash; operational chatter (run, push, retry, open the PR); very short or very long
sentences; anything already remembered (same words, or the same thing said again); anything already proposed or rejected;
and text Cosmos or the harness injected (system reminders, tool results).

Inputs it reads: a Claude Code transcript (JSONL), a Codex session file (JSONL), any JSON lines with ``role`` and text
content, or plain text where each line is a statement by the person. OpenCode keeps sessions in its own store, which this
does not read yet: use ``--text-file`` with the statements, or ``cosmos remember``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from tools import cosmos_memory

PROPOSALS_RELATIVE = ".cosmos/learn/proposals.json"
MIN_WORDS = 4
MAX_CHARS = 300
MAX_PROPOSALS = 12
DUPLICATE_SHARE = 0.8  # of the shorter statement's content words already said by an existing item

_RULE = re.compile(r"\b(always|never|must|must not|from now on|going forward|the rule is|do not|don't|should always|"
                   r"should never|make sure to)\b", re.I)
_DECISION = re.compile(r"\b(we decided|we've decided|i decided|decided to|let's use|let's go with|we'll use|we will use|"
                       r"we are going with|we're going with|going with|we chose|i chose|chose to|the decision is|"
                       r"decision:|we agreed|agreed to|we should use|use \w+ (for|instead of|rather than)|"
                       r"instead of|switch(ed)? to|prefer)\b", re.I)
_LESSON = re.compile(r"\b(the root cause was|root cause:|turns out|we learned|i learned|lesson:|the problem was|"
                     r"the bug was|it failed because|that was caused by)\b", re.I)
_REQUEST = re.compile(r"^(please|can you|could you|would you|will you|let me|show me|tell me|go ahead|now |ok(ay)?,? |"
                      r"thanks|thank you|yes|no|sure|fix|run|add|create|write|open|check|look|find|try|continue|"
                      r"commit|push|merge|delete|remove|update|implement|build|make|start|stop|retry|do )\b", re.I)
_OPERATIONAL = re.compile(r"\b(commit(ted)?|push(ed)?|pull request|\bPR\b|rebase|retry|re-?run|ran the|restart|"
                          r"deploy(ed)?|merged?|branch|stack trace|traceback|timed? ?out|exit code|npm |pip |git )\b", re.I)
_NOISE = re.compile(r"(```|`[^`]+`|https?://|\\\\|[A-Za-z]:\\|/tmp/|\bAppData\b|\b[0-9a-f]{7,40}\b|<[a-z-]+>|\$ |>>>)")
_INJECTED = re.compile(r"(system-reminder|task-notification|tool_result|local-command|Caveat:|<command-name>)", re.I)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).strip().rstrip(".")).lower()


# -- reading a session ---------------------------------------------------------------------------------------------

def _texts_of(content: Any) -> Iterable[str]:
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                yield part
            elif isinstance(part, dict) and part.get("type") in (None, "text", "input_text"):
                text = part.get("text")
                if isinstance(text, str):
                    yield text


def person_messages(text: str) -> list[str]:
    """The person's own messages from a session file. JSON lines are read for role=user entries (Claude Code nests the
    message under "message"; Codex keeps role and content on the entry or under "payload"); anything else is plain text,
    one statement per line."""
    messages: list[str] = []
    saw_json = False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("{"):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                entry = None
            if isinstance(entry, dict):
                saw_json = True
                for holder in (entry, entry.get("message"), entry.get("payload")):
                    if isinstance(holder, dict) and holder.get("role") == "user":
                        messages.extend(_texts_of(holder.get("content")))
                continue
        if not saw_json:
            messages.append(line)
    return messages


def _sentences(message: str) -> list[str]:
    if _INJECTED.search(message):
        return []
    out = []
    for block in re.split(r"\n{2,}|\n(?=[-*\d])", message):
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])", block.strip()):
            sentence = re.sub(r"^[-*\d.)\s]+", "", sentence).strip()
            if sentence:
                out.append(sentence)
    return out


# -- judging a sentence --------------------------------------------------------------------------------------------

def classify(sentence: str) -> tuple[str | None, str | None]:
    """(kind, reason it is not worth keeping). kind is None when the sentence is not a candidate."""
    words = sentence.split()
    if sentence.endswith("?"):
        return None, "a question"
    if len(words) < MIN_WORDS:
        return None, "too short"
    if len(sentence) > MAX_CHARS:
        return None, "too long to be one decision"
    if _NOISE.search(sentence):
        return None, "contains code, a command, a path, a link or a hash"
    if _REQUEST.match(sentence) and not (_RULE.search(sentence) or _DECISION.search(sentence)):
        return None, "a request to the agent"
    if _OPERATIONAL.search(sentence) and not _RULE.search(sentence):
        return None, "operational chatter"
    if _LESSON.search(sentence):
        return "lesson", None
    if _RULE.search(sentence):
        return "rule", None
    if _DECISION.search(sentence):
        return "decision", None
    return None, "does not state a decision, rule or lesson"


def _already_said(statement: str, said: list[str]) -> bool:
    from tools.cosmos_bind import tokens
    mine = set(tokens(statement))
    if not mine:
        return True
    for other in said:
        if _norm(other) == _norm(statement):
            return True
        theirs = set(tokens(other))
        if theirs and len(mine & theirs) / min(len(mine), len(theirs)) >= DUPLICATE_SHARE and len(mine & theirs) >= 2:
            return True
    return False


# -- proposals -----------------------------------------------------------------------------------------------------

def _path(root: Path) -> Path:
    return root / PROPOSALS_RELATIVE


def load_proposals(root: Path | str) -> list[dict[str, Any]]:
    try:
        data = json.loads(_path(Path(root)).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [p for p in data.get("proposals", []) if isinstance(p, dict)]


def _save(root: Path, proposals: list[dict[str, Any]]) -> None:
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps({"schema": "cosmos.learn-proposals/1", "proposals": proposals}, indent=2,
                               sort_keys=True, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def propose(root: Path | str, text: str, *, session: str | None = None) -> dict[str, Any]:
    """Read a session's text, add proposals for what is worth keeping, and say what was left out and why."""
    root = Path(root).resolve()
    records, _bad = cosmos_memory.load(root)
    remembered = [i["statement"] for i in cosmos_memory.effective(records).values() if i["state"] != "retracted"]
    proposals = load_proposals(root)
    known = remembered + [p["statement"] for p in proposals]  # pending, confirmed and rejected are all "known"
    added: list[dict[str, Any]] = []
    left_out: dict[str, int] = {}

    def skip(reason: str) -> None:
        left_out[reason] = left_out.get(reason, 0) + 1

    for message in person_messages(text):
        for sentence in _sentences(message):
            kind, reason = classify(sentence)
            if kind is None:
                if reason != "does not state a decision, rule or lesson":  # ordinary talk is not worth counting
                    skip(reason or "not worth keeping")
                continue
            if _already_said(sentence, known + [p["statement"] for p in added]):
                skip("already remembered or proposed")
                continue
            if len(added) >= MAX_PROPOSALS:
                skip("more than the most proposed at once")
                continue
            ident = "prop:" + hashlib.sha256(_norm(sentence).encode("utf-8")).hexdigest()[:12]
            added.append({"id": ident, "kind": kind, "statement": sentence.rstrip(), "state": "pending",
                          "proposed_at": _now(), "session": session})
    if added:
        _save(root, proposals + added)
    return {"proposed": added, "left_out": left_out, "pending": sum(1 for p in proposals + added if p["state"] == "pending")}


def confirm(root: Path | str, refs: list[str] | None = None, *, harness: str = "learn") -> list[dict[str, Any]]:
    """Store the named proposals (all pending ones when ``refs`` is None) through the normal write path."""
    root = Path(root).resolve()
    proposals = load_proposals(root)
    results = []
    for proposal in proposals:
        if proposal["state"] != "pending" or (refs is not None and proposal["id"] not in refs):
            continue
        result = cosmos_memory.remember(root, proposal["statement"], kind=proposal["kind"],
                                        provenance={"harness": harness, "session": proposal.get("session")})
        proposal["state"] = "confirmed" if result.get("status") in ("stored", "existing") else "pending"
        proposal["ref"] = result.get("ref")
        results.append({"id": proposal["id"], **result})
    _save(root, proposals)
    return results


def reject(root: Path | str, refs: list[str] | None = None) -> list[str]:
    root = Path(root).resolve()
    proposals = load_proposals(root)
    done = []
    for proposal in proposals:
        if proposal["state"] == "pending" and (refs is None or proposal["id"] in refs):
            proposal["state"] = "rejected"
            done.append(proposal["id"])
    _save(root, proposals)
    return done


def render(report: dict[str, Any]) -> str:
    lines = []
    if report["proposed"]:
        lines.append(f"{len(report['proposed'])} thing(s) worth remembering (nothing is stored until you confirm):")
        for p in report["proposed"]:
            lines.append(f"  {p['id']}  [{p['kind']}] {p['statement']}")
        lines.append("  confirm: cosmos learn confirm --all   (or: cosmos learn confirm <id> ...)   "
                     "reject: cosmos learn reject --all")
    else:
        lines.append("nothing new worth remembering from this session")
    if report["left_out"]:
        lines.append("left out: " + "; ".join(f"{n} {why}" for why, n in sorted(report["left_out"].items())))
    return "\n".join(lines)


# -- command line and the Claude Code SessionEnd hook --------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos learn", description=__doc__.split("\n\n")[0])
    parser.add_argument("action", nargs="?", choices=["propose", "list", "confirm", "reject"], default="propose")
    parser.add_argument("refs", nargs="*", help="proposal ids (for confirm / reject)")
    parser.add_argument("--project", type=Path, default=Path("."))
    parser.add_argument("--transcript", type=Path, help="a Claude Code or Codex session file (JSONL)")
    parser.add_argument("--text-file", type=Path, help="plain text: one statement by the person per line")
    parser.add_argument("--all", dest="all_", action="store_true", help="every pending proposal (confirm / reject)")
    parser.add_argument("--hook", action="store_true", help="Claude Code SessionEnd hook: read the hook JSON on stdin")
    parser.add_argument("--json", dest="as_json", action="store_true")
    args = parser.parse_args(argv)

    root = args.project
    session = None
    source: Path | None = args.transcript or args.text_file
    if args.hook:
        try:
            payload = json.loads(sys.stdin.read() or "{}")
        except json.JSONDecodeError:
            payload = {}
        root = Path(payload.get("cwd") or root)
        source = Path(payload["transcript_path"]) if payload.get("transcript_path") else None
        session = payload.get("session_id")
        args.action = "propose"
    from tools.cosmos import _project_root  # the same project resolution as every other command
    try:
        root = _project_root(root)
    except Exception:  # noqa: BLE001 - a hook never fails a session; a person gets the message
        if args.hook:
            return 0
        raise

    if args.action == "propose":
        if source is None or not source.is_file():
            if args.hook:
                return 0  # a hook never fails a session
            print("cosmos learn: give --transcript <session file> or --text-file <statements>", file=sys.stderr)
            return 2
        report = propose(root, source.read_text(encoding="utf-8", errors="replace"), session=session)
        print(json.dumps(report, indent=2, ensure_ascii=False) if args.as_json else render(report))
        return 0
    if args.action == "list":
        pending = [p for p in load_proposals(root) if p["state"] == "pending"]
        print(json.dumps(pending, indent=2, ensure_ascii=False) if args.as_json else
              ("\n".join(f"{p['id']}  [{p['kind']}] {p['statement']}" for p in pending) or "no pending proposals"))
        return 0
    refs = None if args.all_ else (args.refs or [])
    if refs == []:
        print("name the proposals (ids from `cosmos learn list`) or pass --all", file=sys.stderr)
        return 2
    if args.action == "confirm":
        results = confirm(root, refs)
        print(json.dumps(results, indent=2, ensure_ascii=False) if args.as_json else
              "\n".join(f"{r['id']}: {r.get('status')}" for r in results) or "nothing pending to confirm")
    else:
        done = reject(root, refs)
        print(", ".join(done) + " rejected" if done else "nothing pending to reject")
    return 0


if __name__ == "__main__":
    sys.exit(main())
