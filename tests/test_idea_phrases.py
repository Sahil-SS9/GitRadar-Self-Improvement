"""Short search phrases instead of the whole sentence, through main().

The chat model is faked with an OpenAI-shaped reply; GitHub is faked with the
same recorder the live tests use. Nothing here touches a real model or network.
"""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_check_live import FakeGitHub, item

INDEX = "scripts/gitradar-index.py"


class PhrasesCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-phrases-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": True, "endpoint": "http://127.0.0.1:1/v1/chat/completions",
                               "model": "auto", "timeout": 1}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        self.module = self.load()
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)
        self.chat_reply = json.dumps({"keywords": ["local file", "on device"],
                                      "phrases": ["local file recall", "on device index"]})
        self.chat_calls = []

    def load(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value"}):
            return load_module("phrases_probe", INDEX,
                               argv=["probe", "--settings", self.settings], testcase=self)

    def answer_body(self):
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": self.chat_reply}}]}).encode())

    def run_main(self, idea="a recall layer for local files", github=None):
        github = github or FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        out, err = io.StringIO(), io.StringIO()
        self.chat_calls = []

        def fake_open(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            if "chat/completions" in url:
                self.chat_calls.append(json.loads(request.data.decode("utf-8")))
                if self.chat_reply is None:
                    raise OSError("model server down")
                return self.answer_body()
            return github(request, timeout=timeout)

        with mock.patch("urllib.request.urlopen", fake_open), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                          "GITRADAR_GITHUB_TOKEN": "invented-search-value"}), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue()), github

    def test_the_live_search_uses_the_model_terms_not_the_sentence(self):
        answer, github = self.run_main()
        # The calls leave in any order now that they go at once; the answer's own
        # list is the plan's order, which is what the votes read.
        self.assertEqual(sorted(query.split(" in:")[0] for query in github.queries()),
                         sorted(["local file", "local file recall", "on device", "on device index"]))
        self.assertEqual(answer["live"]["phrases"],
                         ["local file", "local file recall", "on device", "on device index"])
        self.assertEqual(answer["live"]["phrase_method"], "model")

    def test_the_model_is_asked_at_temperature_zero_for_a_short_list(self):
        self.run_main()
        self.assertEqual(len(self.chat_calls), 1)
        self.assertEqual(self.chat_calls[0]["temperature"], 0)
        self.assertIn("keywords", self.chat_calls[0]["messages"][0]["content"])

    def test_more_terms_than_the_caps_keep_the_first_ten_and_six(self):
        self.chat_reply = json.dumps({
            "keywords": [f"{word} alpha" for word in
                         ("one", "two", "three", "four", "five", "six", "seven", "eight",
                          "nine", "ten", "eleven", "twelve")],
            "phrases": [f"{word} beta" for word in
                        ("one", "two", "three", "four", "five", "six", "seven", "eight")]})
        answer, github = self.run_main()
        lane = [one for one in answer["lanes"] if one["lane"] == "phrases"][0]
        self.assertIn("10 keywords and 6 phrases", lane["detail"])
        # A cap, not a window: sixteen terms go out at once, so all of them are asked.
        self.assertEqual(len(github.queries()), 16)
        keywords = [f"{word} alpha" for word in
                    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")]
        phrases = [f"{word} beta" for word in ("one", "two", "three", "four", "five", "six")]
        self.assertEqual(sorted(github.queries()),
                         sorted(keywords + phrases))
        self.assertEqual(sorted(answer["live"]["phrases"]),
                         sorted(term for pair in zip(keywords, phrases + [""] * 4)
                                for term in pair if term))

    def test_a_long_or_one_word_phrase_from_the_model_is_dropped(self):
        self.chat_reply = json.dumps({
            "keywords": ["one two three four"],
            "phrases": ["this phrase is far too long to search", "local file recall"]})
        answer, github = self.run_main()
        self.assertEqual([query.split(" in:")[0] for query in github.queries()],
                         ["local file recall"])

    def test_when_the_model_is_down_the_own_words_are_used_and_the_answer_says_so(self):
        self.chat_reply = None
        answer, github = self.run_main()
        self.assertEqual(answer["live"]["phrase_method"], "words")
        self.assertTrue(github.queries(), "no live search was made")
        for query in [one for one in github.queries() if " in:" not in one]:
            words = query.split()
            self.assertGreaterEqual(len(words), 2, query)
            self.assertLessEqual(len(words), 4, query)
        self.assertEqual(answer["live"]["state"], "ok")

    def test_with_phrases_off_the_sentence_is_still_sent(self):
        with open(self.settings, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["phrases"]["enabled"] = False
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        module = self.load()
        github = FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", github), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out):
            module.main([str(ROOT / INDEX), "idea-check", "a recall layer for local files", "--json",
                         "--settings", self.settings])
        answer = json.loads(out.getvalue())
        self.assertEqual(answer["live"]["phrase_method"], "sentence")
        self.assertEqual(github.queries(), ["a recall layer for local files"])


if __name__ == "__main__":
    unittest.main()
