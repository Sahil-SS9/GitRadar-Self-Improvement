"""Shared fixtures for the Stage 4b learning tests.

Everything is built in a temporary folder. Marks are FIXTURES: written straight
into a temporary outcomes file by the test, never read from or written to the
radar's real one, and never produced by any learning code.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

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

    def radar(self):
        from unittest import mock
        with mock.patch.object(sys, "argv", ["probe", "--settings", self.settings]):
            return self.module.load_radar_module()

    def marks(self):
        return FixtureMarks(self.radar(), self.folder)

    @property
    def data_dir(self):
        return os.path.join(self.folder, "data")

    @property
    def learn_dir(self):
        return os.path.join(self.data_dir, "learning")


def load_learn(testcase):
    """The learning script, loaded the way the idea check loads it."""
    import importlib.util
    from test_gitradar import ROOT
    spec = importlib.util.spec_from_file_location("gitradar_learn_under_test", ROOT / LEARN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FixtureMarks:
    """Marks written straight into a temporary outcomes file, as the recorder would.

    Never the real file: the path comes from the radar module a test case built
    over its own temporary data folder, and a test fails if it is not inside it.
    """

    def __init__(self, radar, folder):
        assert os.path.realpath(radar.OUTCOMES_FILE).startswith(os.path.realpath(folder)), radar.OUTCOMES_FILE
        self.radar = radar
        self.events = {}

    def add(self, repo, state, at, source="idea-check", count=1):
        key = f"{repo.lower()}|{state}"
        self.events[key] = {"finding": repo.lower(), "state": state, "count": count,
                            "first_at": at if isinstance(at, str) else iso(at),
                            "last_at": at if isinstance(at, str) else iso(at),
                            "source": source, "note": ""}
        return self

    def write(self):
        os.makedirs(os.path.dirname(self.radar.OUTCOMES_FILE), exist_ok=True)
        with open(self.radar.OUTCOMES_FILE, "w", encoding="utf-8") as handle:
            json.dump({"schema": 1, "events": self.events}, handle)
        return self
