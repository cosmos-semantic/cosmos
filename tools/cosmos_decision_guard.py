"""Decision cards: an agent's question to the owner reaches the screen only as a card (F-019, the enforceable slice; owner
directive 2026-10-13).

A Claude Code PreToolUse hook on AskUserQuestion. Inside scope (a session whose working folder is the Cosmos repository or
one of its worktrees), every question must carry:

- "Asked by: <role>";
- "Recommended: <option>", naming one of the options;
- an option whose label starts with "Cosmos" that either says "not yet computable (F-019 pending)" or carries a Cosmos check
  id that is in the decisions log (COSMOS_DECISIONS_FILE, default ~/.cosmos/decisions.jsonl). Until F-019 computes verdicts,
  a verdict claimed without a check id is refused, and so is an id the log does not hold (a faked verdict).

A question that does not carry these is denied with a reason that names each missing part and tells the agent to send the
question to Cosmos Planner through SendMessage instead. Fail closed inside scope: a payload that cannot be read is denied.
Fail open outside scope: another project is never blocked, including on this hook's own errors.

The hook prints nothing when it allows, and always exits 0, so it never stops the agent by crashing.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
ROOT_ENV = "COSMOS_DECISION_GUARD_ROOT"  # test hook: the Cosmos repository to compare against (the install's own by default)
DECISIONS_ENV = "COSMOS_DECISIONS_FILE"  # test hook: the decisions log (F-019 writes it; until then it is empty)
NOT_YET = "not yet computable (F-019 pending)"
VERDICT = re.compile(r"\b(compliant|conflicts|approve|deny)\b", re.IGNORECASE)
CHECK_ID = re.compile(r"check id[:\s]+([A-Za-z0-9_\-]{4,})", re.IGNORECASE)
ASKED = re.compile(r"Asked by:[ \t]*(\S[^\n]*)", re.IGNORECASE)
RECOMMENDED = re.compile(r"Recommended:[ \t]*(\S[^\n]*)", re.IGNORECASE)


def _subprocess():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from tools import cosmos_proc  # the static guard: every process start goes through the launcher
    return cosmos_proc


def cosmos_root() -> Path:
    return Path(os.environ.get(ROOT_ENV) or ROOT)


def _common_dir(folder: Path) -> Optional[str]:
    """The repository's common git folder, which a worktree shares with its repository. None when it is not a repository."""
    try:
        done = _subprocess().run(["git", "-C", str(folder), "rev-parse", "--git-common-dir"], capture_output=True,
                                 text=True, timeout=10)
    except Exception:  # not runnable here: not a repository we can recognise
        return None
    if done.returncode != 0 or not done.stdout.strip():
        return None
    found = Path(done.stdout.strip())
    if not found.is_absolute():
        found = folder / found
    return os.path.normcase(str(found.resolve()))


def in_scope(folder: Path) -> bool:
    """True when the folder is the Cosmos repository or one of its worktrees (they share one common git folder)."""
    mine = _common_dir(folder)
    home = _common_dir(cosmos_root())
    return mine is not None and home is not None and mine == home


def decisions_rows() -> dict[str, dict[str, Any]]:
    """The decisions log by check id. A missing or unreadable log holds none, so no claimed id is trusted."""
    path = Path(os.environ.get(DECISIONS_ENV) or (Path.home() / ".cosmos" / "decisions.jsonl"))
    rows: dict[str, dict[str, Any]] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                if isinstance(row, dict) and row.get("check_id"):
                    rows[str(row["check_id"])] = row
    except (OSError, ValueError):
        return {}
    return rows


def decisions_ids() -> set[str]:
    """The check ids in the decisions log."""
    return set(decisions_rows())


def card_problems(questions: list[Any]) -> list[str]:
    """Every missing or wrong part of each question's card. An empty list means every question is a card."""
    problems: list[str] = []
    logged = None
    for number, question in enumerate(questions, 1):
        if not isinstance(question, dict):
            problems.append(f"question {number} is not an object")
            continue
        options = [option for option in (question.get("options") or []) if isinstance(option, dict)]
        labels = [str(option.get("label", "")).strip() for option in options]
        text = "\n".join([str(question.get("question", "")), str(question.get("header", ""))] + [
            f"{option.get('label', '')}\n{option.get('description', '')}" for option in options])
        asked = ASKED.search(text)
        if not asked or not asked.group(1).strip():
            problems.append(f"question {number} has no 'Asked by: <role>' line")
        recommended = RECOMMENDED.search(text)
        if not recommended or not any(_names(recommended.group(1), label) for label in labels):
            problems.append(f"question {number} has no 'Recommended: <option>' line naming one of its options")
        cosmos = [option for option in options if str(option.get("label", "")).strip().startswith("Cosmos")]
        if not cosmos:
            problems.append(f"question {number} has no option whose label starts with 'Cosmos'")
        for option in cosmos:
            option_text = f"{option.get('label', '')} {option.get('description', '')}"
            check = CHECK_ID.search(option_text)
            lowered = option_text.lower()
            if check:
                if logged is None:
                    logged = decisions_rows()
                row = logged.get(check.group(1))
                if row is None:
                    problems.append(f"question {number}: the Cosmos option carries check id {check.group(1)}, which is not in "
                                    "the decisions log (a faked or unlogged verdict)")
                else:
                    problems += _row_problems(number, row, asked.group(1).strip() if asked else "",
                                              recommended.group(1).strip() if recommended else "")
            elif VERDICT.search(option_text):
                problems.append(f"question {number}: the Cosmos option claims a verdict without a check id (until F-019 "
                                "computes verdicts, a verdict needs an id from the decisions log)")
            elif NOT_YET.lower() not in lowered:
                problems.append(f"question {number}: the Cosmos option says neither '{NOT_YET}' nor carries a check id")
    return problems


def _row_problems(number: int, row: dict[str, Any], asked: str, recommended: str) -> list[str]:
    """The card must say what Cosmos logged: the session the check was made for (F-019, Asked by bound to the session) and, when
    Cosmos recommended one option, that option."""
    problems = []
    if row.get("asked_by_bound") and row.get("asked_by") and not asked.startswith(str(row["asked_by"])):
        problems.append(f"question {number}: 'Asked by' is not the session Cosmos checked this for ({row['asked_by']}); the card "
                        "must carry the Asked by line Cosmos wrote")
    option = row.get("recommends")
    if option and not re.search(r"(?<![\w-])" + re.escape(str(option)) + r"(?![\w-])", recommended):
        problems.append(f"question {number}: 'Recommended' does not name {option}, the option Cosmos recommended in this check")
    return problems


def _names(recommended: str, label: str) -> bool:
    value = recommended.strip().lower()
    return bool(label) and (value == label.lower() or value.startswith(label.lower()))


def _deny(problems: list[str]) -> dict[str, Any]:
    reason = ("Decision card missing (Cosmos decision guard): " + "; ".join(problems) + ". Do not show this question to the "
              "owner. Send it to Cosmos Planner with SendMessage instead, as a card with Asked by, the options, your "
              "recommendation and the Cosmos check.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def evaluate(raw: bytes) -> Optional[dict[str, Any]]:
    """The decision for one hook payload: a deny answer, or None to allow. Never raises."""
    fallback = Path.cwd()
    try:
        payload = json.loads(raw.decode("utf-8") or "null")
        if not isinstance(payload, dict):
            raise ValueError("the payload is not a JSON object")
    except Exception as exc:  # unreadable: scope decides, the working folder is the only thing we can still read
        try:
            if in_scope(fallback):
                return _deny([f"the hook payload cannot be read ({type(exc).__name__}); a question is refused"])
        except Exception:
            pass
        return None
    try:
        folder = Path(str(payload.get("cwd") or fallback))
        if not in_scope(folder):
            return None
        if payload.get("tool_name") != "AskUserQuestion":
            return None
        tool_input = payload.get("tool_input")
        questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
        if not isinstance(questions, list) or not questions:
            return _deny(["the AskUserQuestion payload has no questions"])
        problems = card_problems(questions)
        return _deny(problems) if problems else None
    except Exception as exc:  # inside scope an error on the question is a refusal, never a silent allow
        try:
            if in_scope(fallback):
                return _deny([f"the guard failed on this question ({type(exc).__name__})"])
        except Exception:
            pass
        return None


def main() -> int:
    stdin = sys.stdin
    raw = stdin.buffer.read() if stdin is not None and hasattr(stdin, "buffer") else b""
    decision = evaluate(raw)
    if decision is not None:
        sys.stdout.write(json.dumps(decision))
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
