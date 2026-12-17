"""The popup rule and the launcher's window flags, tested without opening any window (owner directive, 2026-10-11)."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from tools import cosmos_popup_check as check
from tools import cosmos_proc as proc


class PopupRuleTests(unittest.TestCase):
    def test_a_new_window_of_the_check_tree_is_a_popup(self):
        popups = check.classify_new_windows({}, {1: {"pid": 5, "class": "X", "title": ""}}, {5: "python.exe"}, {5}, set())
        self.assertEqual([p["pid"] for p in popups], [5])
        self.assertTrue(popups[0]["from_check_tree"])

    def test_a_new_console_window_is_a_popup_even_outside_the_tree(self):
        popups = check.classify_new_windows({}, {2: {"pid": 9, "class": "ConsoleWindowClass", "title": "x"}},
                                             {9: "cmd.exe"}, {5}, set())
        self.assertEqual(len(popups), 1)

    def test_a_window_that_was_already_there_is_not_a_popup(self):
        popups = check.classify_new_windows({1: {"pid": 5, "class": "X", "title": ""}},
                                             {1: {"pid": 5, "class": "X", "title": ""}}, {5: "python.exe"}, {5}, set())
        self.assertEqual(popups, [])

    def test_an_unrelated_new_window_is_not_a_cosmos_popup(self):
        popups = check.classify_new_windows({}, {3: {"pid": 7, "class": "Y", "title": "z"}}, {7: "explorer.exe"}, {5},
                                             set())
        self.assertEqual(popups, [])

    def test_a_window_is_counted_once(self):
        seen: set[int] = set()
        now = {1: {"pid": 5, "class": "X", "title": ""}}
        first = check.classify_new_windows({}, now, {5: "python.exe"}, {5}, seen)
        second = check.classify_new_windows({}, now, {5: "python.exe"}, {5}, seen)
        self.assertEqual((len(first), len(second)), (1, 0))


class LauncherFlagTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "STARTUPINFO is Windows-only")
    def test_every_windows_launch_gets_create_no_window_and_never_a_detached_process(self):
        with mock.patch.object(os, "name", "nt"):
            kwargs = proc._hidden({"creationflags": proc.DETACHED_PROCESS | proc.CREATE_NEW_CONSOLE})
        flags = kwargs["creationflags"]
        self.assertTrue(flags & proc.CREATE_NO_WINDOW)
        self.assertFalse(flags & proc.DETACHED_PROCESS)
        self.assertFalse(flags & proc.CREATE_NEW_CONSOLE)

    @unittest.skipUnless(os.name == "nt", "STARTUPINFO is Windows-only")
    def test_a_windows_launch_hides_its_window_for_gui_capable_programs_too(self):
        with mock.patch.object(os, "name", "nt"):
            kwargs = proc._hidden({})
        self.assertEqual(kwargs["startupinfo"].wShowWindow, proc.SW_HIDE)
        self.assertTrue(kwargs["startupinfo"].dwFlags & proc.STARTF_USESHOWWINDOW)

    def test_a_caller_startupinfo_is_kept(self):
        info = proc._sp.STARTUPINFO() if os.name == "nt" else object()
        with mock.patch.object(os, "name", "nt"):
            kwargs = proc._hidden({"startupinfo": info})
        self.assertIs(kwargs["startupinfo"], info)


class InProcessProcessTests(unittest.TestCase):
    def test_liveness_is_answered_in_process_without_starting_a_process(self):
        self.assertTrue(proc.is_alive(os.getpid()))
        self.assertFalse(proc.is_alive(0))

    @unittest.skipUnless(os.name == "nt", "Toolhelp snapshot is Windows-only")
    def test_the_process_table_lists_this_process(self):
        pids = {row["pid"] for row in proc.process_table()}
        self.assertIn(os.getpid(), pids)


if __name__ == "__main__":
    unittest.main()
