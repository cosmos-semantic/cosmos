"""Master-plan current-revision identity (R5 filing repair, 2026-10-01).

Before the repair the launch-convergence master plan header began

    **Revision:** R4 — ... **Revision: R5 — ...

so a deterministic reader could still identify the authoritative plan as R4
even while R5 was cited as current. The repaired invariant, enforced here:

- exactly ONE bolded current-revision declaration exists in the plan;
- its value is R6;
- duplicate or conflicting current-revision declarations raise;
- R5/R4/R3 remain present as plain "Prior revision:" lineage, never as a
  second bolded declaration.

Bold `**Revision...` is the current-revision marker; the unbolded
`Prior revision: R<n>` phrases are lineage and are deliberately not counted.

This is the ONLY test in the repository that asserts the plan's *current*
revision. Historical evidence validators (W1.01) pin the revision and plan
hash that the evidence was actually bound to and must never be re-pointed
here; see `test_w101_preservation.py`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLAN = REPO / "docs" / "plans" / "2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md"

# Matches a bolded current-revision declaration in either historical bold
# placement: `**Revision:** R6` (value outside the bold) and
# `**Revision: R6 ...**` (value inside the bold). `[^R]{0,10}?` is the short,
# R-free gap between the `Revision` marker and its value.
_REVISION_DECL_RE = re.compile(r"\*\*Revision[^R]{0,10}?R(\d+)")

# The revision this repository currently declares. Advance this value ONLY
# together with an attested master-plan revision bump — never to make an
# evidence test pass.
CURRENT_REVISION = 6

# Lineage that must remain readable as unbolded prior-revision text.
PRIOR_REVISIONS = (5, 4, 3)


def parse_current_revisions(text: str) -> list[int]:
    """Every bolded current-revision declaration in *text* (order preserved)."""
    return [int(m.group(1)) for m in _REVISION_DECL_RE.finditer(text)]


def require_single_current_revision(text: str) -> int:
    """Return the one current revision in *text*, or raise ValueError.

    This is the deterministic-reader contract: duplicate or
    current-conflicting revision declarations must fail, never be silently
    resolved by reading the first or the last one.
    """
    decls = parse_current_revisions(text)
    if len(decls) != 1:
        raise ValueError(
            "expected exactly one current-revision declaration, found "
            f"{len(decls)}: {decls}"
        )
    return decls[0]


class MasterPlanRevisionIdentityTests(unittest.TestCase):

    def test_plan_declares_exactly_one_current_revision_and_it_is_r6(self) -> None:
        text = PLAN.read_text(encoding="utf-8")
        decls = parse_current_revisions(text)
        self.assertEqual(
            len(decls), 1,
            f"master plan must declare exactly one current revision, found {decls}",
        )
        self.assertEqual(
            decls[0], CURRENT_REVISION,
            f"the single current revision must be R{CURRENT_REVISION}",
        )

    def test_r5_r4_and_r3_remain_as_unbolded_prior_revision_lineage(self) -> None:
        text = PLAN.read_text(encoding="utf-8")
        for n in PRIOR_REVISIONS:
            with self.subTest(prior_revision=n):
                self.assertIn(
                    f"Prior revision: R{n}", text,
                    f"R{n} must be preserved as prior-revision lineage",
                )
        # Lineage must never be promoted to a second bolded declaration.
        self.assertEqual(parse_current_revisions(text), [CURRENT_REVISION])

    def test_duplicate_current_revision_declarations_fail(self) -> None:
        dup = (
            "**Revision:** R5 — current head.\n"
            "Some content line.\n"
            "**Revision: R5 — a second declaration.\n"
        )
        with self.assertRaises(ValueError):
            require_single_current_revision(dup)

    def test_conflicting_current_revision_declarations_fail(self) -> None:
        # Exact shape of the pre-repair defect: bolded R4 at the head of the
        # line plus an inline bolded R5 later on the same line.
        conflict = (
            "**Revision:** R4 — old head text.\n"
            "**Revision: R5 — inline conflicting note.\n"
        )
        with self.assertRaises(ValueError):
            require_single_current_revision(conflict)

    def test_single_declaration_passes_and_returns_its_value(self) -> None:
        self.assertEqual(require_single_current_revision("**Revision:** R6 — x.\n"), 6)

    def test_lineage_only_text_has_no_current_revision(self) -> None:
        with self.assertRaises(ValueError):
            require_single_current_revision("Prior revision: R4 — lineage only.\n")


if __name__ == "__main__":
    unittest.main()
