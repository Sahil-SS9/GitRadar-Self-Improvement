"""The web lane stays off by default, and stays the size it is.

The measurement on the 02/12 briefs found web search added no answer the two GitHub
lanes did not already have, at a socket and a token per run. It is kept, not extended:
off unless the settings say otherwise, and an answer built on the default settings
never calls it.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module

INDEX = "scripts/gitradar-index.py"
DISCOVER = "scripts/gitradar-discover.py"


class WebDefaultTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-webdefault-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            self.example = json.load(handle)
        self.example["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                                 "output_dir": os.path.join(self.folder, "out")}
        self.example["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        self.example["meaning"] = {"enabled": False}
        self.example["phrases"] = {"enabled": False}
        json.dump(self.example, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            self.module = load_module("web_default", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def test_the_shipped_settings_leave_the_web_lane_off(self):
        self.assertIs(self.example["web"]["enabled"], False)
        discover = load_module("web_default_settings", DISCOVER, argv=["probe"])
        self.assertIs(discover.SETTING_SPECS["web.enabled"].default, False)

    def test_an_answer_on_the_default_settings_never_calls_it(self):
        called = []

        def searcher(radar, query, per_page=100, token=None, timeout=None):
            return [], {"state": "ok", "detail": ""}

        def web(*args, **kwargs):
            called.append(args)
            raise AssertionError("the web lane was called while switched off")

        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(self.module, "search_github", searcher))
            stack.enter_context(mock.patch.object(self.module, "WebSearch", web))
            stack.enter_context(mock.patch.object(sys, "argv",
                                                  [str(ROOT / INDEX), "--settings", self.settings]))
            stack.enter_context(redirect_stdout(out))
            stack.enter_context(redirect_stderr(io.StringIO()))
            code = self.module.main([str(ROOT / INDEX), "idea-check", "a local notes index",
                                     "--json", "--settings", self.settings])
        self.assertEqual(code, 0, out.getvalue()[:500])
        self.assertEqual(called, [])
        answer = json.loads(out.getvalue())
        lane = {one["lane"]: one for one in answer["lanes"]}["web"]
        self.assertEqual(lane["state"], "off")

    def test_the_lane_is_not_bigger_than_it_was(self):
        """No new web settings, and the same five searches and ten rows a call."""
        discover = load_module("web_default_size", DISCOVER, argv=["probe"])
        keys = sorted(key for key in discover.SETTING_SPECS if key.startswith("web."))
        self.assertEqual(keys, ["web.enabled", "web.limit", "web.max_searches",
                               "web.timeout", "web.token_env", "web.url"])
        self.assertEqual(discover.SETTING_SPECS["web.max_searches"].default, 5)
        self.assertEqual(discover.SETTING_SPECS["web.limit"].default, 10)


if __name__ == "__main__":
    unittest.main()
