"""Shared fixtures for the Stage 4b learning tests.

Everything is built in a temporary folder. Marks are FIXTURES: written straight
into a temporary outcomes file by the test, never read from or written to the
radar's real one, and never produced by any learning code.
"""

import json
import os
import sys
from datetime import datetime, timezone

from test_idea_check_live import INDEX, LiveCase

LEARN = "scripts/gitradar-learn.py"
NOON = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class LearnCase(LiveCase):
    """An idea-check case whose settings can carry a learning block."""

    def learning(self, **values):
        with open(self.settings, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings.setdefault("learning", {}).update(values)
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        self.reload()

    def reload(self):
        from unittest import mock
        from test_gitradar import load_module
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("learn_probe", INDEX, argv=["probe", "--settings", self.settings],
                                      testcase=self)

    def repos(self, names, stars=10, sources="library"):
        self.make_index([{"full_name": name, "description": "memory store", "stars": stars,
                          "sources": sources} for name in names])

    def shown(self, answer):
        return [row["full_name"] for row in answer["parts"]["exists"]]

    @property
    def data_dir(self):
        return os.path.join(self.folder, "data")

    @property
    def learn_dir(self):
        return os.path.join(self.data_dir, "learning")
