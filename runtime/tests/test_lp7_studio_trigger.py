"""LC1.33 G3 / unit LC1.20 (LP7): the Actor routing + modality guard firing record.

LP3 handed row #9 off (docs/verification/evidence/2026-09-27-lc1-reopen/
lc133-lp3-auto-trigger-firing.json) because ``tools/cosmos_studio_app.py`` is
not LP3-owned: the record had to be appended by the lane that owns the Studio
dispatch surface. The contract for that row:

* one machine-matched record per **real** route decision, written through
  ``tools/cosmos_session_start.py::record_trigger`` into
  ``.cosmos/triggers/actor-routing-modality-guard.jsonl`` — the commissioned
  register id ``cosmos_capability_health`` probes as
  ``actor-routing-modality-guard``;
* the firing must happen on the commissioned production route — the BYOM
  ``dispatch_llm`` path and its pre-dispatch ``_check_modality_support`` guard
  — never through a test-only helper;
* ``head_sha`` is the 40-hex HEAD at fire time (the machine match LC1.34
  verifies);
* the writer is best-effort and must never raise into the Studio path;
* ``.cosmos/`` is gitignored, so firing must never dirty the tree.

The tests fire into this checkout's own ``.cosmos/triggers/`` on purpose: that
is the live evidence LC1.34 verifies, the pollution guard exempts the
``triggers/`` prefix (``runtime/tests/_pollution_guard.py``), and git ignores
it. Assertions are deltas, so repeated runs only ever append.
"""
from __future__ import annotations

import json
import os
import re
from tools import cosmos_proc as subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import cosmos_session_start as S
from tools import cosmos_studio_app as studio

HEX40 = re.compile(r"^[0-9a-f]{40}$")
COMMISSIONED_CAPABILITY = "actor-routing-modality-guard"
COMMISSIONED_TRIGGER = "studio:route-decision"

IMAGE_MESSAGE = [{
    "role": "user",
    "content": [
        {"type": "text", "text": "What is in this image?"},
        {"type": "image_url", "image_url": {"url": "http://127.0.0.1/x.png"}},
    ],
}]

# Hermetic provider environment: no dispatch below may reach the network, so
# the route decision is exercised and then fails closed on credentials.
NO_KEYS = {
    "OPENAI_API_KEY": "",
    "DEEPSEEK_API_KEY": "",
    "ANTHROPIC_API_KEY": "",
    "GEMINI_API_KEY": "",
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()


class StudioRouteTriggerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(studio.REPO_ROOT)
        self.record_path = self.root / ".cosmos" / "triggers" / f"{COMMISSIONED_CAPABILITY}.jsonl"

    # ------------------------------------------------------------------ helpers

    def _records(self) -> list[dict]:
        if not self.record_path.is_file():
            return []
        return [json.loads(line)
                for line in self.record_path.read_text(encoding="utf-8").splitlines()
                if line.strip()]

    def _route_records(self) -> list[dict]:
        return [r for r in self._records() if r.get("trigger") == COMMISSIONED_TRIGGER]

    def _fired_since(self, count: int) -> list[dict]:
        fresh = self._route_records()[count:]
        self.assertEqual(len(fresh), 1, "one record per real route decision")
        return fresh

    def assert_machine_matched(self, entry: dict) -> None:
        for field in ("schema", "capability", "trigger", "head_sha", "ts", "result"):
            self.assertIn(field, entry, f"record is missing required field {field!r}")
        self.assertEqual(entry["schema"], "cosmos.trigger-record/1")
        self.assertEqual(entry["capability"], COMMISSIONED_CAPABILITY)
        self.assertEqual(entry["trigger"], COMMISSIONED_TRIGGER)
        self.assertRegex(entry["head_sha"] or "", HEX40)
        self.assertEqual(entry["head_sha"], _git(self.root, "rev-parse", "HEAD").lower())
        self.assertTrue(entry["result"])
        self.assertTrue(entry["source"])
        # LC1.20 brief: the record carries the chosen adapter and the decision.
        for field in ("adapter", "decision"):
            self.assertIn(field, entry.get("detail", {}), f"detail is missing {field!r}")

    # -------------------------------------------------------------- real route

    def test_commissioned_capability_id_is_pinned(self):
        self.assertEqual(studio.TRIGGER_CAP_ACTOR_ROUTING, COMMISSIONED_CAPABILITY)
        self.assertEqual(studio.TRIGGER_KIND_ROUTE_DECISION, COMMISSIONED_TRIGGER)

    def test_modality_denial_fires_on_the_real_dispatch_route(self):
        """The commissioned production route: ``dispatch_llm`` on an image
        payload for a text-only model is blocked by the guard *and* appends
        exactly one machine-matched record."""
        before = len(self._route_records())
        status, body = studio.dispatch_llm({"model": "deepseek-v4-pro", "messages": IMAGE_MESSAGE})
        self.assertEqual(status, 400)
        self.assertEqual(body.get("blocked_by"), "modality_guard")
        record = self._fired_since(before)[0]
        self.assert_machine_matched(record)
        self.assertEqual(record["result"], "modality-denied")
        self.assertEqual(record["detail"]["decision"], "modality-denied")
        self.assertEqual(record["detail"]["adapter"], "deepseek")
        self.assertEqual(record["detail"]["modality"], "image")
        self.assertEqual(record["detail"]["verdict"], "deny")

    def test_routed_decision_names_the_adapter_the_dispatch_selected(self):
        """A permitted payload records the route the dispatch actually takes;
        the credential fail-closed keeps the test hermetic (no network)."""
        before = len(self._route_records())
        with mock.patch.dict(os.environ, NO_KEYS):
            status, body = studio.dispatch_llm({"model": "deepseek-v4-pro", "prompt": "hi"})
        self.assertEqual(status, 400)
        self.assertIn("DeepSeek API key required", body.get("error", ""))
        record = self._fired_since(before)[0]
        self.assert_machine_matched(record)
        self.assertEqual(record["result"], "routed")
        self.assertEqual(record["detail"]["adapter"], "deepseek")
        self.assertEqual(record["detail"]["verdict"], "allow")
        self.assertEqual(record["detail"]["modality"], "text")

    def test_guard_decision_site_fires_without_dispatch(self):
        """Write site ``_check_modality_support``: the commissioned capability
        probe exercises the guard directly, and a denial decided there is a
        real route decision — it must record itself too."""
        before = len(self._route_records())
        allowed, reason = studio._check_modality_support("deepseek-v4-pro", IMAGE_MESSAGE)
        self.assertFalse(allowed, reason)
        record = self._fired_since(before)[0]
        self.assert_machine_matched(record)
        self.assertEqual(record["result"], "modality-denied")
        self.assertEqual(record["source"], "tools/cosmos_studio_app.py _check_modality_support")

    # ------------------------------------------------------------- never raises

    def test_firing_never_raises_into_the_studio_path(self):
        """A writer that throws must not change the dispatch verdict."""
        before = len(self._route_records())
        with mock.patch.dict(os.environ, NO_KEYS), \
                mock.patch.object(S, "record_trigger", side_effect=RuntimeError("writer exploded")):
            status, body = studio.dispatch_llm({"model": "deepseek-v4-pro", "messages": IMAGE_MESSAGE})
            self.assertEqual((status, body.get("blocked_by")), (400, "modality_guard"))
            status, body = studio.dispatch_llm({"model": "deepseek-v4-pro", "prompt": "hi"})
            self.assertEqual(status, 400)
            self.assertIn("DeepSeek API key required", body.get("error", ""))
        self.assertEqual(len(self._route_records()), before, "no record when the writer failed")

    def test_firing_never_raises_when_the_record_root_is_unwritable(self):
        with tempfile.TemporaryDirectory(prefix="cosmos-lp7-root-") as tmp:
            blocker = Path(tmp) / "not-a-directory"
            blocker.write_text("x\n", encoding="utf-8")
            with mock.patch.dict(os.environ, NO_KEYS), mock.patch.object(studio, "REPO_ROOT", blocker):
                status, body = studio.dispatch_llm({"model": "deepseek-v4-pro", "prompt": "hi"})
                self.assertEqual(status, 400)
                self.assertIn("DeepSeek API key required", body.get("error", ""))

    # ----------------------------------------------------------- durability

    def test_record_file_is_gitignored_and_the_tree_stays_clean(self):
        """A firing record must never create work progress (LC1.20)."""
        with mock.patch.dict(os.environ, NO_KEYS):
            studio.dispatch_llm({"model": "deepseek-v4-pro", "prompt": "hi"})
        self.assertTrue(self.record_path.is_file(), "the firing record must exist")
        ignored = subprocess.run(["git", "-C", str(self.root), "check-ignore", "-q",
                                  str(self.record_path.relative_to(self.root).as_posix())],
                                 capture_output=True)
        self.assertEqual(ignored.returncode, 0, "trigger records must be ignored by git")
        status = _git(self.root, "status", "--porcelain")
        self.assertNotIn(".cosmos", status, "firing must not dirty the tree")


if __name__ == "__main__":
    unittest.main()
