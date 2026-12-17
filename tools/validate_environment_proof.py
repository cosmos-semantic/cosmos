from __future__ import annotations

import argparse
import json
from pathlib import Path

from tools.reference_environment_proof import canonical_case_digest, validate_case


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Phase 8 proof cases.")
    parser.add_argument("paths", nargs="+", help="JSON proof-case file(s)")
    args = parser.parse_args(argv)

    failed = 0
    for raw in args.paths:
        path = Path(raw)
        try:
            case = json.loads(path.read_text(encoding="utf-8"))
            validate_case(case)
            digest = canonical_case_digest(case)
            print(json.dumps({
                "path": str(path),
                "case_id": case["case_id"],
                "status": "valid",
                "digest": digest,
            }, sort_keys=True))
        except Exception as exc:
            failed += 1
            print(json.dumps({
                "path": str(path),
                "status": "invalid",
                "error": str(exc),
            }, sort_keys=True))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
