"""The judge lane: a decision model reorders the top rows by "does this already build the idea?".

Proved through main() with the judge's host faked (the same request shape Ollama Cloud's Clef and
CommandCode's Jev serve), with the lane off (the default), without a token, with a failing host, with a
redirect, and against the answer's clock.
"""

import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_check_live import FakeGitHub

INDEX = "scripts/gitradar-index.py"
TOKEN_NAME = "GITRADAR_TEST_JUDGE_TOKEN"
JUDGE_URL = "https://judge.example/v1/systemone"


def load_judge():
    spec = importlib.util.spec_from_file_location("judge_real", os.path.join(ROOT, "scripts", "gitradar-judge.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Answer:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *rest):
        return None


class FakeJudge:
    """Answers each listed repo with the probability the test gives its name (default 0.1).

    The state lists repos as "#k owner/name: description"; the questions are r1..rk.
    """

    def __init__(self, probabilities=None, fail=(), status=503):
        self.probabilities = probabilities or {}
        self.fail = set(fail)
        self.status = status
        self.calls = []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode())
        headers = {name.lower(): value for name, value in dict(request.headers).items()}
        names = [line.split(" ", 1)[1].split(":", 1)[0] for line in body["state"].splitlines()
                 if line.startswith("#")]
        self.calls.append({"names": names, "body": body, "headers": headers})
        if self.fail & set(names):
            raise urllib.error.HTTPError(request.full_url, self.status, "no", {}, None)
        return Answer({"answers": {f"r{k}": {"noul": self.probabilities.get(name, 0.1)}
                                   for k, name in enumerate(names, 1)},
                       "usage": {"input_tokens": 90}})

    def judged(self):
        return [name for call in self.calls for name in call["names"]]


def item(name, description="a tool"):
    return {"full_name": name, "name": name.split("/")[1], "description": description,
            "stargazers_count": 10, "pushed_at": "2026-12-01T00:00:00Z", "archived": False,
            "fork": False, "topics": []}


ROWS = [item(f"acme/tool-{n}", f"tool number {n} for notes") for n in range(8)]


class JudgeCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-judge-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            self.base = json.load(handle)
        self.base["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                              "output_dir": os.path.join(self.folder, "out")}
        self.base["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        self.base["meaning"] = {"enabled": False}
        self.base["phrases"] = {"enabled": False}
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                           TOKEN_NAME: "invented-judge-token"})
        env.start()
        self.addCleanup(env.stop)

    def write(self, judge=None):
        settings = dict(self.base)
        if judge is not None:
            settings["judge"] = judge
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        self.module = load_module("judge_probe", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, judge, idea="keep notes in plain files"):
        github = FakeGitHub(search=(200, {"items": ROWS, "total_count": len(ROWS)}))
        out, err = io.StringIO(), io.StringIO()

        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            if "api.github.com" in url:
                return github(request, timeout=timeout)
            raise AssertionError(f"unexpected host: {url}")

        with mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(self.module.JUDGE, "_default_opener", lambda: judge), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue())


def lane(answer, name):
    return next(line for line in answer["lanes"] if line["lane"] == name)


def shown(answer):
    return [row["full_name"] for key in ("exists", "dead", "unchecked") for row in answer["parts"][key]]


ON = {"enabled": True, "url": JUDGE_URL, "model": "clef:27b", "token_env": TOKEN_NAME,
      "top": 5, "workers": 3, "batch": 2, "timeout": 5}


class JudgeLaneTests(JudgeCase):
    def test_off_by_default_asks_nobody_and_says_off(self):
        self.write()
        fake = FakeJudge()
        answer = self.run_main(fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(lane(answer, "judge")["state"], "off")

    def test_the_row_the_judge_believes_rises_to_the_top(self):
        self.write(ON)
        baseline = self.run_main(FakeJudge())
        last_judged = shown(baseline)[4]                  # fifth row: inside the judged top 5
        answer = self.run_main(FakeJudge({last_judged: 0.95}))
        self.assertEqual(shown(answer)[0], last_judged)
        line = lane(answer, "judge")
        self.assertEqual(line["state"], "ok", line)
        self.assertEqual(line["searches"], 5)

    def test_only_the_top_rows_are_sent_with_the_idea_and_the_token(self):
        self.write(ON)
        fake = FakeJudge()
        self.run_main(fake, idea="keep notes in plain files")
        self.assertEqual(len(fake.judged()), 5)
        self.assertEqual(len(fake.calls), 3)               # batches of two: 2 + 2 + 1
        for call in fake.calls:
            self.assertIn("Idea: keep notes in plain files", call["body"]["state"])
            self.assertEqual(sorted(call["body"]["questions"]),
                             [f"r{k}" for k in range(1, len(call["names"]) + 1)])
            self.assertEqual(call["body"]["model"], "clef:27b")
            self.assertEqual(call["headers"]["authorization"].split(" ", 1), ["Bearer", os.environ[TOKEN_NAME]])

    def test_rows_below_the_top_keep_their_place(self):
        self.write(ON)
        baseline = shown(self.run_main(FakeJudge()))
        answer = shown(self.run_main(FakeJudge({name: 0.99 for name in baseline[5:]})))
        self.assertEqual(answer[5:], baseline[5:])         # never judged, never moved

    def test_no_token_reads_unavailable_and_changes_nothing(self):
        self.write(ON)
        baseline = shown(self.run_main(FakeJudge()))
        with mock.patch.dict(os.environ, {TOKEN_NAME: ""}):
            fake = FakeJudge({baseline[4]: 0.99})
            answer = self.run_main(fake)
        self.assertEqual(fake.calls, [])
        self.assertEqual(shown(answer), baseline)
        self.assertEqual(lane(answer, "judge")["state"], "unavailable")

    def test_a_failing_host_reads_failed_and_changes_nothing(self):
        self.write(ON)
        baseline = shown(self.run_main(FakeJudge()))
        answer = self.run_main(FakeJudge(fail=set(baseline)))
        self.assertEqual(shown(answer), baseline)
        line = lane(answer, "judge")
        self.assertEqual(line["state"], "failed", line)
        self.assertIn("HTTP 503", line["detail"])

    def test_some_rows_failing_reads_partial(self):
        self.write(ON)
        baseline = shown(self.run_main(FakeJudge()))
        line = lane(self.run_main(FakeJudge(fail={baseline[0]})), "judge")
        self.assertEqual(line["state"], "partial", line)
        self.assertIn("2 HTTP 503", line["detail"])         # the whole batch of two


class ModuleTests(unittest.TestCase):
    def test_a_redirect_is_refused_not_followed(self):
        judge = load_judge()
        handler = judge._NoRedirect()
        request = urllib.request.Request(JUDGE_URL)
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(request, None, 302, "Found", {}, "https://elsewhere.example/")

    def test_rows_after_the_time_are_not_sent(self):
        judge = load_judge()
        clock = {"now": 0.0}
        sent = []

        def opener(request, timeout=None):
            sent.append(1)
            clock["now"] += 3.0                            # every call costs three seconds
            return Answer({"answers": {"builds": {"noul": 0.5}}})

        def opener_batch(request, timeout=None):
            sent.append(1)
            clock["now"] += 3.0                            # every call costs three seconds
            k = len(json.loads(request.data.decode())["questions"])
            return Answer({"answers": {f"r{n}": {"noul": 0.5} for n in range(1, k + 1)}})

        j = judge.Judge(JUDGE_URL, "clef:27b", token="t", workers=1, batch=1, opener=opener_batch)
        scores, outcome = j.judge("idea", [{"full_name": f"a/b{n}"} for n in range(6)], seconds=7,
                                  stopwatch=lambda: clock["now"])
        self.assertLess(len(sent), 6)
        self.assertEqual(outcome["state"], "partial")
        self.assertIn("stopped", outcome["detail"])

    def test_an_answer_outside_zero_to_one_is_not_trusted(self):
        judge = load_judge()
        j = judge.Judge(JUDGE_URL, "clef:27b", token="t", workers=1,
                        opener=lambda request, timeout=None: Answer({"answers": {"r1": {"noul": 7}}}))
        scores, outcome = j.judge("idea", [{"full_name": "a/b"}], seconds=10)
        self.assertEqual(scores, {})
        self.assertEqual(outcome["state"], "failed")

    def test_a_too_many_requests_answer_is_retried_once(self):
        judge = load_judge()
        tries = []

        def opener(request, timeout=None):
            tries.append(1)
            if len(tries) == 1:
                raise urllib.error.HTTPError(JUDGE_URL, 429, "slow down", {}, None)
            return Answer({"answers": {"r1": {"noul": 0.8}}})

        j = judge.Judge(JUDGE_URL, "clef:27b", token="t", workers=1, batch=1, opener=opener,
                        sleeper=lambda s: None)
        scores, outcome = j.judge("idea", [{"full_name": "a/b"}], seconds=10)
        self.assertEqual(len(tries), 2)
        self.assertEqual(scores, {"a/b": 0.8})
        self.assertEqual(outcome["state"], "ok")

    def test_unanswered_rows_sit_in_the_middle(self):
        judge = load_judge()
        rows = [{"full_name": n} for n in ("low", "none", "high")]
        ordered = judge.reorder(rows, {"low": 0.1, "high": 0.9})
        self.assertEqual([row["full_name"] for row in ordered], ["high", "none", "low"])


if __name__ == "__main__":
    unittest.main()
