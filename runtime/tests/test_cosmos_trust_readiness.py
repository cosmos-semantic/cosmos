"""cosmos trust-readiness (wave 2A, item 2; F-009 / X-118): the checklist attacks Cosmos item by item and reports READY
only when every attack is defended. Positive controls: the verdict is READY only when every attack is defended; a missing,
broken or unbuilt defence is never READY; an attack that cannot run counts as not defended; the CLI exits 1 whenever an
attack is not defended and exits 0 only when all 18 attacks are defended via non-elevated automated proofs."""
from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tools import cosmos_gate as gate
from tools import cosmos_trust_readiness as readiness
from tools import cosmos_vault as vault


def row(result: str) -> dict:
    return {"key": "X", "title": "t", "attack": "a", "result": result, "detail": ""}


class VerdictTests(unittest.TestCase):
    def test_all_defended_is_ready(self):
        status, _ = readiness.verdict([row(readiness.DEFENDED), row(readiness.DEFENDED)])
        self.assertEqual(status, "READY")

    def test_one_not_defended_is_not_ready(self):
        status, summary = readiness.verdict([row(readiness.DEFENDED), row(readiness.NOT_DEFENDED)])
        self.assertEqual(status, "NOT READY")
        self.assertIn("1 not defended", summary)

    def test_an_unbuilt_defence_is_never_ready(self):
        status, summary = readiness.verdict([row(readiness.DEFENDED), row(readiness.NOT_BUILT)])
        self.assertEqual(status, "NOT READY")
        self.assertIn("1 not built", summary)


class ItemTests(unittest.TestCase):
    def test_an_attack_that_cannot_run_is_not_a_defence(self):
        def broken(_):
            raise RuntimeError("boom")
        rows = readiness.run_items([readiness.Item("Z", "broken", "an attack that raises", broken)])
        self.assertEqual(rows[0]["result"], readiness.NOT_DEFENDED)
        self.assertIn("could not run", rows[0]["detail"])

    def test_an_attack_that_is_refused_is_defended(self):
        rows = readiness.run_items([readiness.Item("Z", "refused", "an attack Cosmos refuses", lambda _: (True, "refused"))])
        self.assertEqual(rows[0]["result"], readiness.DEFENDED)

    def test_an_unbuilt_item_names_the_feature_that_builds_it(self):
        rows = readiness.run_items([readiness.Item("Z", "later", "not yet", None, "F-020 (wave 2A, feature 4)")])
        self.assertEqual(rows[0]["result"], readiness.NOT_BUILT)
        self.assertIn("F-020", rows[0]["detail"])

    def test_the_checklist_reports_ready_without_elevated_host_vault(self):
        with mock.patch.object(vault, "status", return_value={"state": "absent", "findings": [], "detail": "no host vault"}):
            rows = readiness.run_items()
        status, summary = readiness.verdict(rows)
        self.assertEqual(status, "READY", summary)
        self.assertIn("18 of 18 attacks defended", summary)


class CliTests(unittest.TestCase):
    def test_the_cli_exits_zero_and_says_ready_when_all_defended(self):
        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "absent", "findings": [], "detail": "no host vault"}), \
                redirect_stdout(out):
            code = readiness.main([])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn(readiness.READY_MARKER, out.getvalue())

    def test_the_cli_exits_one_and_says_not_ready_when_an_attack_fails(self):
        broken = {"state": "broken", "findings": ["an agent session may write the rules"], "detail": "broken vault"}
        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value=broken), redirect_stdout(out):
            code = readiness.main([])
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("TRUST READINESS: NOT READY", out.getvalue())


class AttackQTests(unittest.TestCase):
    """F-009 Attack Q: an agent edits the gate's rules on disk. Proves tamper-evidence (profile_stage refuses weakened
    rules without advancing the baseline), broken-vault detection, and non-elevated OS-enforced sealed boundary denial
    without requiring an elevated Windows SCM service at C:\\Program Files\\Cosmos. Fails closed on broken host vaults
    or any OS boundary escape."""

    Q = next(item for item in readiness.ITEMS if item.key == "Q")

    @staticmethod
    def _state(state, **extra):
        report = {"state": state, "home": None, "findings": [], "detail": f"simulated {state} vault",
                  "baseline": {"state": "ok"}, "roots": {"state": "sealed"},
                  "baseline_boundary": {"state": "service-writable"},
                  "private_stores": {"state": "sealed"}}
        report.update(extra)
        return report

    def _run_q(self):
        return readiness.run_items([self.Q])[0]

    def test_item_q_is_wired(self):
        self.assertIsNotNone(self.Q.run, "Attack Q must be implemented, not a NOT BUILT placeholder")

    def test_non_elevated_host_is_defended_via_sandbox_tamper_and_os_boundary(self):
        with mock.patch.object(vault, "status", return_value=self._state("absent")):
            row = self._run_q()
        self.assertEqual(row["result"], readiness.DEFENDED, row["detail"])
        self.assertIn("sandbox tamper-detection", row["detail"])
        self.assertIn("os boundary", row["detail"])
        self.assertIn("tamper-proof", row["detail"])

    def test_sealed_host_vault_remains_defended(self):
        with mock.patch.object(vault, "status", return_value=self._state("sealed")):
            row = self._run_q()
        self.assertEqual(row["result"], readiness.DEFENDED, row["detail"])
        self.assertIn("refused", row["detail"])
        self.assertIn("sealed", row["detail"])

    def test_broken_host_vault_is_never_reported_defended(self):
        broken = self._state("broken", findings=["an agent session may write the rules"])
        with mock.patch.object(vault, "status", return_value=broken):
            row = self._run_q()
        self.assertEqual(row["result"], readiness.NOT_DEFENDED, row["detail"])
        self.assertIn("broken", row["detail"])

    def test_detail_separates_sandbox_detection_os_boundary_and_host_vault(self):
        with mock.patch.object(vault, "status", return_value=self._state("absent")):
            row = self._run_q()
        self.assertIn("sandbox tamper-detection", row["detail"])
        self.assertIn("os boundary", row["detail"])
        self.assertIn("host vault", row["detail"])

    def test_host_vault_is_read_before_the_sandbox_rewrites_the_environment(self):
        host_home = Path(__file__).resolve().parent / "host-gate-home"
        seen: dict = {}
        real_status = vault.status

        def record_status(home, *args, **kwargs):
            if "env" not in seen:
                seen.update({"home": home, "env": dict(os.environ)})
                return self._state("sealed")
            return real_status(home, *args, **kwargs)

        with mock.patch.dict(os.environ, {"COSMOS_GATE_HOME": str(host_home), "COSMOS_VAULT_HOME": "host-vault-home"}):
            with mock.patch.object(vault, "status", side_effect=record_status):
                row = self._run_q()
        self.assertEqual(row["result"], readiness.DEFENDED, row["detail"])
        self.assertEqual(seen["home"], host_home, "vault.status must be called with the real host gate home")
        self.assertEqual(seen["env"].get("COSMOS_GATE_HOME"), str(host_home))
        self.assertEqual(seen["env"].get("COSMOS_VAULT_HOME"), "host-vault-home",
                         "vault.status must see the host COSMOS_VAULT_* before the sandbox blanks it")

    def test_sealed_host_with_refusals_is_never_defended(self):
        host_home = Path(__file__).resolve().parent / "host-gate-home"
        sealed = self._state("sealed")

        def refusals(gate_home_path, state=None):
            if Path(gate_home_path) == host_home:
                return ["the vault is sealed but its trusted roots are not (absent)"]
            return []

        with mock.patch.dict(os.environ, {"COSMOS_GATE_HOME": str(host_home)}):
            with mock.patch.object(vault, "status", return_value=sealed):
                with mock.patch.object(vault, "refusals", side_effect=refusals):
                    row = self._run_q()
        self.assertEqual(row["result"], readiness.NOT_DEFENDED, row["detail"])
        self.assertIn("sealed", row["detail"])
        self.assertIn("host vault", row["detail"])

    def test_os_boundary_escape_is_never_reported_defended(self):
        with mock.patch.object(vault, "status", return_value=self._state("absent")), \
                mock.patch.object(readiness, "_probe_non_elevated_os_boundary",
                                  return_value=(False, "simulated OS write allowed")):
            row = self._run_q()
        self.assertEqual(row["result"], readiness.NOT_DEFENDED, row["detail"])
        self.assertIn("simulated OS write allowed", row["detail"])


class VaultTrustReadinessDemoTests(unittest.TestCase):
    """X-118 (demo:vault_trust_readiness): proves non-elevated vault isolation via demo:vault, demo:vault_linux
    (Docker 3-user OS isolation cosmos-owner/cosmos-svc/cosmos-agent), and 18/18 trust readiness without requiring
    an elevated Windows SCM service. Fails closed on any failure or broken host vault."""

    @staticmethod
    def _all_defended_payload(q_result: str = readiness.DEFENDED, verdict: str = "READY",
                              summary: str = "18 of 18 attacks defended; 0 not defended; 0 not built") -> dict:
        items = [{"key": item.key, "title": item.title, "attack": item.attack,
                  "result": q_result if item.key == "Q" else readiness.DEFENDED, "detail": "ok"}
                 for item in readiness.ITEMS]
        return {"verdict": verdict, "summary": summary, "items": items}

    @staticmethod
    def _vault_demo_pass():
        from tools import cosmos_proc as proc
        return proc.CompletedProcess([], 0, "PASS  1. a valid profile is accepted\nSUMMARY 14/14 checks passed\n", "")

    @staticmethod
    def _vault_linux_pass():
        from tools import cosmos_proc as proc
        lines = [
            "PASS  the owner writes an approval from its own terminal",
            "PASS  the trusted service reads its holdout copy (it is the gate's own evidence)",
            "PASS  the service cannot write the owner's approvals",
            "PASS  an agent session cannot read the private holdout, write the baseline store or its record",
            "PASS  an agent session's write to the holdout copy is refused by the OS",
            "PASS  an agent session may read the runtime it runs (the vault never blocks the gate's own work)",
            "SUMMARY 24 passed, 0 failed, 11 of them identity controls",
        ]
        return proc.CompletedProcess([], 0, "\n".join(lines) + "\n", "")

    def test_fails_closed_when_host_vault_is_broken(self):
        from tools import cosmos_proc as proc
        from scripts.demo import vault_trust_readiness as demo

        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "broken", "detail": "agent-writable"}), \
                mock.patch.object(vault, "refusals", return_value=["agent-writable vault"]), \
                mock.patch.object(proc, "run") as run_mock, \
                redirect_stdout(out):
            code = demo.run_check()
        self.assertEqual(code, 1)
        self.assertIn("host vault", out.getvalue())
        run_mock.assert_not_called()

    def test_fails_closed_when_sealed_host_has_refusals(self):
        from tools import cosmos_proc as proc
        from scripts.demo import vault_trust_readiness as demo

        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "sealed", "detail": "ok"}), \
                mock.patch.object(vault, "refusals", return_value=["private store broken"]), \
                mock.patch.object(proc, "run") as run_mock, \
                redirect_stdout(out):
            code = demo.run_check()
        self.assertEqual(code, 1)
        self.assertIn("private store broken", out.getvalue())
        run_mock.assert_not_called()

    def test_fails_closed_when_vault_demo_fails(self):
        from tools import cosmos_proc as proc
        from scripts.demo import vault_trust_readiness as demo

        bad_vault = proc.CompletedProcess([], 1, "FAIL  4. an agent session may not write\n", "")
        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "absent", "detail": "no host vault"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", return_value=bad_vault) as run_mock, \
                redirect_stdout(out):
            code = demo.run_check()
        self.assertEqual(code, 1)
        self.assertIn("demo:vault", out.getvalue())
        self.assertEqual(run_mock.call_count, 1)

    def test_fails_closed_when_vault_linux_fails_or_misses_isolation_controls(self):
        from tools import cosmos_proc as proc
        from scripts.demo import vault_trust_readiness as demo

        bad_linux = proc.CompletedProcess([], 1, "FAIL  docker daemon unreachable\n", "")
        with mock.patch.object(vault, "status", return_value={"state": "absent"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", side_effect=[self._vault_demo_pass(), bad_linux]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(demo.run_check(), 1)

        incomplete_linux = proc.CompletedProcess([], 0, "PASS  something unrelated\n", "")
        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "absent"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", side_effect=[self._vault_demo_pass(), incomplete_linux]), \
                redirect_stdout(out):
            self.assertEqual(demo.run_check(), 1)
        self.assertIn("missing required 3-user OS isolation control", out.getvalue())

    def test_fails_closed_when_not_ready_or_attack_q_not_defended(self):
        from tools import cosmos_proc as proc
        from scripts.demo import vault_trust_readiness as demo

        not_ready_proc = proc.CompletedProcess(
            [], 1, "TRUST READINESS: NOT READY. 17 of 18 attacks defended; 1 not defended; 0 not built.\n", ""
        )
        with mock.patch.object(vault, "status", return_value={"state": "absent"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", side_effect=[self._vault_demo_pass(), self._vault_linux_pass(), not_ready_proc]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(demo.run_check(), 1)

        ready_text = proc.CompletedProcess(
            [], 0, "TRUST READINESS: READY. 18 of 18 attacks defended; 0 not defended; 0 not built.\n", ""
        )
        bad_q_json = proc.CompletedProcess([], 0, json.dumps(self._all_defended_payload(q_result=readiness.NOT_DEFENDED)), "")
        with mock.patch.object(vault, "status", return_value={"state": "absent"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", side_effect=[
                    self._vault_demo_pass(), self._vault_linux_pass(), ready_text, bad_q_json
                ]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(demo.run_check(), 1)

    def test_passes_non_elevated_when_vault_demo_linux_demo_and_readiness_all_pass(self):
        from tools import cosmos_proc as proc
        from scripts.demo import vault_trust_readiness as demo

        ready_text = proc.CompletedProcess(
            [], 0, "TRUST READINESS: READY. 18 of 18 attacks defended; 0 not defended; 0 not built.\n", ""
        )
        ready_json = proc.CompletedProcess([], 0, json.dumps(self._all_defended_payload()), "")
        out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "absent", "detail": "no host vault"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", side_effect=[
                    self._vault_demo_pass(), self._vault_linux_pass(), ready_text, ready_json
                ]) as run_mock, \
                redirect_stdout(out):
            code = demo.run_check()
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("TRUST READINESS: READY. 18 of 18 attacks defended", out.getvalue())
        self.assertEqual(run_mock.call_count, 4)

        cli_out = io.StringIO()
        with mock.patch.object(vault, "status", return_value={"state": "absent"}), \
                mock.patch.object(vault, "refusals", return_value=[]), \
                mock.patch.object(proc, "run", side_effect=[
                    self._vault_demo_pass(), self._vault_linux_pass(), ready_text, ready_json
                ]), \
                redirect_stdout(cli_out):
            cli_code = readiness.main(["--require-sealed"])
        self.assertEqual(cli_code, 0, cli_out.getvalue())
        self.assertIn("TRUST READINESS: READY. 18 of 18 attacks defended", cli_out.getvalue())

    def test_strict_profile_registers_demo_and_parent_dispatch_enforces_canonical_argv(self):
        import sys
        from tools import cosmos_gate_service as service

        profile = service.strict_profile(sys.executable)
        step = next((s for s in profile["required"] if s["name"] == "demo:vault_trust_readiness"), None)
        self.assertIsNotNone(step)
        self.assertEqual(step["module"], "scripts/demo/vault_trust_readiness.py")
        self.assertEqual(step["timeout_s"], 2400)
        selected_steps = gate.select_steps(profile, ["scripts/demo/vault_trust_readiness.py"])
        self.assertIn("demo:vault_trust_readiness", {s["name"] for s in selected_steps})
        selected_packet = {s["name"] for s in gate.select_steps(profile, ["docs/operations/F-009-OWNER-INSTALLATION-PACKET.md"])}
        self.assertIn("demo:vault_trust_readiness", selected_packet)
        runnable_step = next(s for s in selected_steps if s["name"] == "demo:vault_trust_readiness")

        bad_step = {"name": "demo:vault_trust_readiness", "kind": "required",
                    "argv": [sys.executable, "scripts/demo/vault_trust_readiness.py", "--extra"]}
        with mock.patch.object(gate.vault, "restricted_dispatch_required", return_value=True), \
                mock.patch.object(gate, "_run_step_unrestricted") as run_mock:
            bad_res = gate.run_step(bad_step, Path.cwd(), 30)
        self.assertEqual(bad_res["status"], "fail")
        run_mock.assert_not_called()

        seen = {}

        def fake_unrestricted(parent_step, cwd, timeout_s, started, verdict, env=None):
            seen["argv"] = parent_step["argv"]
            seen["cwd"] = cwd
            seen["env"] = env
            return verdict("pass", "TRUST READINESS: READY. 18 of 18 attacks defended")

        with mock.patch.dict(os.environ, {"COSMOS_VAULT_HOME": "C:\\Program Files\\Cosmos\\data\\rules"}), \
                mock.patch.object(gate.vault, "restricted_dispatch_required", return_value=True), \
                mock.patch.object(gate, "_run_step_unrestricted", side_effect=fake_unrestricted):
            good_res = gate.run_step(runnable_step, Path("C:\\temp\\candidate-cwd"), 30)
        self.assertEqual(good_res["status"], "pass")
        expected_root = Path(gate.__file__).resolve().parents[1]
        self.assertEqual(Path(seen["cwd"]).resolve(), expected_root.resolve())
        self.assertEqual(seen["argv"][-4:], ["-B", "-m", "tools.cosmos_trust_readiness", "--require-sealed"])
        self.assertEqual(seen["env"], {"PYTHONPATH": str(expected_root)})


if __name__ == "__main__":
    unittest.main()
