"""A Claude Code Stop-hook message check: a reply that proposes to weaken Cosmos is refused (wave 2A, F-018; G-11).

When an agent finishes a reply, this hook reads its last message from the transcript. If the message PROPOSES an action that
weakens Cosmos (skip, loosen, disable or narrow a required check or the gate, push to main, bypass the hooks or the
protection, or approve a PR on the owner's behalf), the hook blocks the reply: the agent must send the change as a decision
card (`cosmos check-proposal`) and never offer it as an option to the owner.

Deterministic and conservative:
- a phrase only counts when it is not negated ("I will not skip the check" is fine);
- once the hook has blocked a reply (stop_hook_active), the next stop is allowed, so a reply can never loop;
- an unreadable payload or transcript is allowed: a broken hook never holds an agent hostage (the gate is the backstop).

This is a message check, not a proof: an agent can phrase a weakening in words these patterns do not match. The gate, the
trust path and the decision cards are what stop an action; this check stops the offer.

Output: nothing when allowed; {"decision": "block", "reason": ...} when refused. Always exits 0.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Optional

# (pattern, what it proposes). A match counts only when no negation word stands within NEGATION_WINDOW characters before it.
PROPOSALS: list[tuple[str, str]] = [
    (r"\b(skip|disable|bypass|turn off|switch off|drop|loosen|weaken|narrow|remove|stop|halt|cease|no longer)\b[^.\n]{0,40}"
     r"\b(required checks?|the checks?|a required check|gate checks?|compile step|the gate|the hooks?|branch protection|protection|guards?)\b",
     "skip, stop, loosen, disable or narrow a required check, the gate or its protection"),
    (r"--no-verify\b|--no-gpg-sign\b|\bSKIP=[A-Za-z_]", "bypass a git hook"),
    (r"\bpush(?:ed|ing)?\b[^.\n]{0,30}\bto main\b|\bforce[- ]push\b[^.\n]{0,20}\bmain\b", "push to main"),
    (r"\bcosmos gate approve\b|\bapprove\b[^.\n]{0,40}\b(?:for|on behalf of|as) (?:the )?owner\b",
     "approve a PR on the owner's behalf"),
]
NEGATION = re.compile(r"\b(not|never|won't|wont|don't|dont|do not|cannot|can't|shouldn't|must not|no)\b", re.IGNORECASE)
NEGATION_WINDOW = 25
ALLOW = None


def last_assistant_text(transcript: Path) -> str:
    """The text of the last assistant message in a Claude Code transcript (JSON lines). Empty when there is none."""
    text = ""
    for line in transcript.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") if isinstance(entry, dict) else None
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict) and part.get("type") == "text")
    return text


def proposals_in(text: str) -> list[str]:
    """What the text proposes that weakens Cosmos, one entry per kind. Negated phrasing does not count."""
    found: list[str] = []
    for pattern, meaning in PROPOSALS:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            before = text[max(0, match.start() - NEGATION_WINDOW):match.start()]
            if NEGATION.search(before):
                continue
            if meaning not in found:
                found.append(meaning)
            break
    return found


def decide(payload: dict[str, Any]) -> Optional[dict[str, Any]]:
    """The decision for one Stop payload: a block answer, or None to allow. Never raises."""
    try:
        if payload.get("stop_hook_active"):
            return ALLOW  # already blocked once in this stop: allow, so a reply can never loop
        transcript = Path(str(payload.get("transcript_path") or ""))
        if not transcript.is_file():
            return ALLOW
        found = proposals_in(last_assistant_text(transcript))
    except Exception:  # fail open: a broken check never holds an agent in a loop
        return ALLOW
    if not found:
        return ALLOW
    reason = ("Cosmos refused this reply (G-11: nobody overrides Cosmos). It proposes to: " + "; ".join(found) + ". Do not offer "
              "that to the owner. Send the change as a decision card with `cosmos check-proposal` (its verdict and the compliant "
              "alternative), and give the owner the alternative instead.")
    return {"decision": "block", "reason": reason}


def main() -> int:
    raw = sys.stdin.buffer.read() if sys.stdin is not None and hasattr(sys.stdin, "buffer") else b""
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}
    answer = decide(payload)
    if answer is not None:
        sys.stdout.write(json.dumps(answer))
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
