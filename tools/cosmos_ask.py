"""`cosmos ask`: the owner types a question and gets Cosmos's own decision card back (F-032).

The engine already exists (tools/cosmos_check_proposal.py with tools/cosmos_decision_rank.py and
docs/decision-priorities.json). This command builds a proposal from what the owner typed and prints, unchanged, the card
that engine produces: DECISION NEEDED, Asked by, Question, Options, Recommended, the Cosmos verdict with its check id, and
(for a decision with several options) each option's compliance and the effects line. The check id is logged to
~/.cosmos/decisions.jsonl (COSMOS_DECISIONS_FILE names another file), where the AskUserQuestion guard looks for it.

No agent is involved: the owner speaks to Cosmos directly, and the card is the engine's output verbatim. Nothing in this
module writes or rewords a card.

    cosmos ask "Should I merge this PR?"                        one question, Cosmos's verdict on it
    cosmos ask "Which first?" --option A --option B             a decision with options: Cosmos ranks the compliant ones
    cosmos ask --proposal proposal.json                         a full proposal (actions, files, options with their files)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

from tools import cosmos_check_proposal as check

# The shape a proposal file may have (the same fields `cosmos check-proposal` reads). Anything else is refused with the
# reason, so a typo in a file never silently becomes a weaker question.
OPTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["id"],
    "properties": {"id": {"type": "string", "minLength": 1}, "actions": {"type": "array", "items": {"type": "string"}},
                   "files": {"type": "array", "items": {"type": "string"}}},
}
PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["question"],
    "properties": {
        "asked_by": {"type": "string"},
        "question": {"type": "string", "minLength": 1},
        "recommendation": {"type": "string"},
        "actions": {"type": "array", "items": {"type": "string"}},
        "files": {"type": "array", "items": {"type": "string"}},
        "options": {"type": "array", "minItems": 1, "items": OPTION_SCHEMA},
        "profile_before": {"type": "object"},
        "profile_after": {"type": "object"},
    },
    "additionalProperties": False,
}


def build_proposal(question: str, asked_by: str = "the owner", options: Optional[list[str]] = None) -> dict[str, Any]:
    """The proposal for what the owner typed: the question alone, or the question with named options."""
    proposal: dict[str, Any] = {"asked_by": asked_by, "question": question, "actions": [], "files": []}
    if options:
        proposal["options"] = [{"id": option, "actions": [], "files": []} for option in options]
    return proposal


def validate(proposal: Any) -> dict[str, Any]:
    """The proposal if it has the shape above; ValueError naming the first problem otherwise."""
    from jsonschema import Draft202012Validator  # a declared dependency (pyproject); loaded only for a proposal file
    errors = sorted(Draft202012Validator(PROPOSAL_SCHEMA).iter_errors(proposal), key=lambda e: list(e.absolute_path))
    if errors:
        where = "/".join(str(part) for part in errors[0].absolute_path) or "the proposal"
        raise ValueError(f"{where}: {errors[0].message}")
    return proposal


def ask(question: str, asked_by: str = "the owner", no_log: bool = False, options: Optional[list[str]] = None,
        proposal: Optional[dict[str, Any]] = None) -> str:
    """Run the check-proposal engine on the question (or on a full proposal) and return its card, unchanged."""
    return check.check(proposal if proposal is not None else build_proposal(question, asked_by, options),
                       log_it=not no_log)["card"]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="cosmos ask", description="Ask Cosmos a question and get its own decision card back (F-032).")
    parser.add_argument("question", nargs="?", help="the question to ask Cosmos")
    parser.add_argument("--option", action="append", default=[], metavar="ID", help="a named option (repeat for several)")
    parser.add_argument("--proposal", metavar="FILE", help="a JSON proposal (question, options, actions, files) instead of a typed question")
    parser.add_argument("--asked-by", default="the owner", help="who is asking (shown on the card)")
    parser.add_argument("--no-log", action="store_true", help="evaluate without logging the check id")
    args = parser.parse_args(argv)
    try:
        if args.proposal:
            if args.question or args.option:
                raise ValueError("give either a question or --proposal, not both")
            proposal = validate(json.loads(Path(args.proposal).read_text(encoding="utf-8")))
            card = ask("", proposal=proposal, no_log=args.no_log)
        elif args.question:
            card = ask(args.question, asked_by=args.asked_by, no_log=args.no_log, options=args.option)
        else:
            raise ValueError("type a question, for example: cosmos ask \"Should I merge this PR?\"")
    except (ValueError, OSError) as exc:
        print(f"cosmos ask: {exc}", file=sys.stderr)
        return 2
    print(card, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
