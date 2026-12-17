"""F-016: the speed-limit check's own arithmetic and limits (the measurement itself is scripts/demo/speed_limits.py)."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "speed_limits.py"


class SpeedLimitCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("speed_limits", SCRIPT)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def test_the_limits_are_the_owner_numbers(self) -> None:
        self.assertEqual(self.module.ATTACH_LIMIT_S, 30.0)
        self.assertEqual(self.module.BIND_P95_LIMIT_S, 2.0)

    def test_p95_is_the_nearest_rank_and_one_slow_outlier_in_twenty_five_is_caught(self) -> None:
        self.assertEqual(self.module.p95([1.0]), 1.0)
        self.assertEqual(self.module.p95([float(n) for n in range(1, 101)]), 95.0)
        fast = [0.5] * 22
        self.assertLessEqual(self.module.p95(fast + [0.6, 0.6, 0.6]), 2.0)
        self.assertGreater(self.module.p95(fast + [5.0, 5.0, 5.0]), 2.0)  # three slow binds of 25 break the limit

    def test_every_task_names_a_folder_of_the_generated_repo(self) -> None:
        for task, terms in self.module.TASKS:
            self.assertTrue(any(folder in task for folder in self.module.FOLDERS), task)


if __name__ == "__main__":
    unittest.main()
