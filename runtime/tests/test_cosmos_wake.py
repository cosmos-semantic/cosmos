"""F-017 parts C and D: which calls are timers or sleeps, the wait command the refusal names, and the wake-latency times
(tools/cosmos_wake.py). Pure functions; no process starts, no network."""
from __future__ import annotations

import unittest

from tools import cosmos_wake


class CallKindTests(unittest.TestCase):
    def test_timers_are_timers(self):
        self.assertEqual(cosmos_wake.call_kind("ScheduleWakeup", {"delaySeconds": 600}), "timer")
        self.assertEqual(cosmos_wake.call_kind("CronCreate", {}), "timer")

    def test_shell_sleeps_in_every_form_are_sleeps(self):
        for command in ("sleep 600", "Start-Sleep -Seconds 60", "timeout /t 30", "ping -n 30 127.0.0.1"):
            self.assertEqual(cosmos_wake.call_kind("Bash", {"command": command}), "sleep", command)

    def test_ordinary_commands_are_not_matched(self):
        self.assertIsNone(cosmos_wake.call_kind("Bash", {"command": "python -m unittest"}))
        self.assertIsNone(cosmos_wake.call_kind("Read", {"file_path": "x.py"}))

    def test_a_disguised_sleep_is_not_matched_and_is_left_to_wake_latency(self):
        self.assertIsNone(cosmos_wake.call_kind("Bash", {"command": 'python -c "import time; time.sleep(600)"'}))


class WaitCommandTests(unittest.TestCase):
    def test_the_refusal_names_the_exact_wait_command(self):
        self.assertEqual(cosmos_wake.wait_command(7),
                         "cosmos wait --pr 7 --until merged,refused,needs_approval --timeout 3600")

    def test_without_a_pr_the_command_still_waits_on_the_events(self):
        self.assertTrue(cosmos_wake.wait_command(None).startswith("cosmos wait --until"))


class TimeTests(unittest.TestCase):
    def test_event_times_parse_with_and_without_fractions(self):
        self.assertAlmostEqual(cosmos_wake._seconds("2026-10-12T17:00:00.500Z")
                               - cosmos_wake._seconds("2026-10-12T17:00:00Z"), 0.5, places=3)


if __name__ == "__main__":
    unittest.main()
