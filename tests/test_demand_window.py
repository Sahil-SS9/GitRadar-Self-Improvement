"""Stage 4a checkpoint 2, defect 1: the search window, checked through the command.

An issue or discussion search carries the one approved 365-day window, as
``created:>DATE``, and nothing else: no ``pushed:`` or ``updated:`` window like
the radar's, and no window written into the idea text by whoever typed it.
"""

import unittest

from demand_harness import CommandCase, NOW, WINDOW_START, good_issues, good_discussions, page, refusal


class WindowTests(CommandCase):
    def test_issues_and_discussions_carry_only_the_fixed_365_day_window(self):
        self.write_settings(issues=True, discussions=True)
        code, _, _, requests = self.command([good_issues(), good_discussions()])
        self.assertEqual(code, 0)
        self.assertEqual(len(requests), 2)
        for request in requests:
            text = self.query_text(request)
            self.assertEqual(text.count("created:"), 1, text)
            self.assertIn(f"created:>{WINDOW_START}", text)
            for radar_window in ("pushed:", "updated:", "stars:", "created:<", "created:20"):
                self.assertNotIn(radar_window, text)

    def test_an_idea_cannot_write_its_own_window_into_the_search(self):
        idea = "agent memory pushed:>2020-01-01 created:<2019-01-01 -label:wontfix repo:acme/tool"
        self.write_settings(issues=True, discussions=True)
        _, _, _, requests = self.command([good_issues(), good_discussions()], idea=idea)
        for request in requests:
            text = self.query_text(request)
            self.assertEqual(text.count("created:"), 1, text)
            self.assertIn(f"created:>{WINDOW_START}", text)
            for qualifier in ("pushed:", "label:", "repo:", "created:<"):
                self.assertNotIn(qualifier, text)
            self.assertIn("agent memory", text, "the idea's words must still be searched")
