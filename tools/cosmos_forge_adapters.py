#!/usr/bin/env python3
"""Cosmos forge adapters (spec R5) — vendor-neutral server-side enforcement wiring.

Customers run on many git hosts, not just GitHub. This generates, from ONE
catalog (``catalogs/forges.json``), each host's server-side enforcement wiring.
The enforced checks are IDENTICAL across hosts — they all invoke the existing
``tools/cosmos_enforce.py`` dispatcher (which itself reuses the existing hygiene /
check-runner / obligations engines). Only the wiring mechanism differs:

* **github**      : a GitHub Actions workflow that runs ``cosmos_enforce push`` and
                    is registered as the required ``cosmos-certification`` status
                    check; the branch-protection ruleset is DOCUMENTED (applied by
                    the operator's admin account, not by an agent).
* **gitlab**      : a ``.gitlab-ci.yml`` enforcement stage + push-rule documentation.
* **generic-git** : a server-side ``pre-receive`` hook — the layer that catches a
                    client-side ``--no-verify``, because the server re-runs enforce.

This adds NO verification logic; it only emits wiring that calls the existing
engine (RC-7 avoidance). Emitting to stdout by default is safe (no writes);
``--write`` materializes the artifacts for the operator to install.

CLI::

    python tools/cosmos_forge_adapters.py list
    python tools/cosmos_forge_adapters.py generate <github|gitlab|generic-git> [--write]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CATALOG_RELATIVE = Path("catalogs") / "forges.json"


def load_catalog(root: Path) -> dict[str, Any]:
    return json.loads((root / CATALOG_RELATIVE).read_text(encoding="utf-8"))


def _github_workflow(check_name: str, branch: str) -> str:
    return f"""name: {check_name}

# Spec R5 (GitHub adapter): server-side enforcement. Runs the EXISTING
# cosmos_enforce dispatcher; does NOT replace other workflows. Register this
# job's name as a required status check in branch protection for '{branch}'.

on:
  pull_request:
    branches: [{branch}]
  push:
    branches-ignore: [{branch}]

permissions:
  contents: read

jobs:
  {check_name}:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install jsonschema
      - name: Cosmos enforce (push profile)
        run: python tools/cosmos_enforce.py push --root .
"""


def _github_protection_doc(check_name: str, branch: str, slug: str = "<owner/repo>") -> str:
    return (
        "# GitHub branch-protection ruleset (operator, admin account)\n\n"
        f"Apply once so `{branch}` accepts only certified, reviewed merges:\n\n"
        "```sh\n"
        f"gh api -X PUT repos/{slug}/branches/{branch}/protection \\\n"
        "  -F required_pull_request_reviews.required_approving_review_count=1 \\\n"
        f"  -F 'required_status_checks.contexts[]={check_name}' \\\n"
        "  -F required_status_checks.strict=true -F enforce_admins=true -F restrictions=null\n"
        "```\n\n"
        "The agent token must NOT carry repo-administration (see Layer J); only the\n"
        "operator applies this.\n"
    )


def _gitlab_ci(check_name: str, branch: str) -> str:
    return f"""# Spec R5 (GitLab adapter): enforcement stage running the EXISTING cosmos_enforce.
# Add project Push Rules requiring the Work-Unit trailer and protect '{branch}'.

stages:
  - cosmos-enforce

{check_name}:
  stage: cosmos-enforce
  image: python:3.12
  script:
    - pip install jsonschema
    - python tools/cosmos_enforce.py push --root .
  rules:
    - if: '$CI_COMMIT_BRANCH != "{branch}"'
    - if: '$CI_MERGE_REQUEST_TARGET_BRANCH_NAME == "{branch}"'
"""


def _pre_receive(check_name: str) -> str:
    return """#!/usr/bin/env sh
# Spec R5 (generic-git adapter): SERVER-SIDE pre-receive hook. Runs the EXISTING
# cosmos_enforce against the pushed tree and REJECTS the push on failure. This is
# the layer that catches a client-side --no-verify, because the server re-checks.
# Install on the bare repo as hooks/pre-receive (chmod +x). Fail-closed.
set -e
WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT
while read -r oldrev newrev refname; do
  [ "$newrev" = "0000000000000000000000000000000000000000" ] && continue
  git archive "$newrev" | tar -x -C "$WORKDIR"
  if [ -f "$WORKDIR/tools/cosmos_enforce.py" ]; then
    if ! python "$WORKDIR/tools/cosmos_enforce.py" push --root "$WORKDIR"; then
      echo "[cosmos] pre-receive: cosmos_enforce failed for $refname; push rejected." >&2
      exit 1
    fi
  else
    echo "[cosmos] pre-receive: cosmos_enforce not found in pushed tree; push rejected (fail-closed)." >&2
    exit 1
  fi
done
exit 0
"""


def generate(root: Path, host: str) -> dict[str, Any]:
    catalog = load_catalog(root)
    check = catalog.get("required_check_name", "cosmos-certification")
    branch = catalog.get("protected_branch", "main")
    forges = catalog.get("forges", {})
    if host not in forges:
        raise KeyError(f"unknown forge {host!r}; known: {', '.join(forges)}")
    entry = forges[host]
    if host == "github":
        artifacts = {
            ".github/workflows/cosmos-enforce.yml": _github_workflow(check, branch),
            "docs/operations/github-branch-protection.md": _github_protection_doc(check, branch),
        }
    elif host == "gitlab":
        artifacts = {".gitlab-ci.cosmos-enforce.yml": _gitlab_ci(check, branch)}
    elif host == "generic-git":
        artifacts = {"forge-wiring/generic-git/pre-receive": _pre_receive(check)}
    else:
        raise KeyError(f"no generator for {host!r}")
    return {"host": host, "label": entry.get("label"), "server_side_hook": entry.get("server_side_hook"),
            "artifacts": artifacts}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path.cwd()

    def option(name: str, default: str) -> str:
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default

    if args and args[0] == "list":
        catalog = load_catalog(root)
        for host, entry in catalog.get("forges", {}).items():
            print(f"{host:<14} {entry.get('label'):<28} wiring={entry.get('wiring')} "
                  f"server_side_hook={entry.get('server_side_hook')}")
        return 0
    if len(args) >= 2 and args[0] == "generate":
        result = generate(root, args[1])
        write = "--write" in args
        for rel, content in result["artifacts"].items():
            if write:
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
                print(f"wrote {rel}")
            else:
                print(f"===== {rel} =====")
                print(content)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
