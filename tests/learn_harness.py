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

    def lists_dir(self):
        """A folder of saved daily lists, named in the settings the way the index names it."""
        path = os.path.join(self.folder, "lists")
        with open(self.settings, encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["index"]["radar_lists_dir"] = path
        with open(self.settings, "w", encoding="utf-8") as handle:
            json.dump(settings, handle)
        self.reload()
        return path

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


def daily_line(name, stars=10):
    return (f"[REPO] {name} | stars:{stars} | lang:Python | classification:PLUGIN/SKILL | score:90.0 "
            f"| url:https://github.com/{name}\n  Description: invented {name}\n  Why it matters: invented\n")


def write_daily(folder, day, names, stars=10, daily=True, prefix="gitradar"):
    """A saved daily radar list, as the radar writes it: a header, then one [REPO] block per repo."""
    path = os.path.join(folder, day)
    os.makedirs(path, exist_ok=True)
    name = f"{prefix}-repos-daily.txt" if daily else f"{prefix}-repos.txt"
    with open(os.path.join(path, name), "w", encoding="utf-8") as handle:
        handle.write("**GitHub Radar** · invented header\n\n---REPOS---\n")
        for repo in names:
            handle.write(daily_line(repo, stars))
    return os.path.join(path, name)


def write_impressions(learn_dir, entries):
    """entries: (time, idea, repos) or (time, idea, repos, {repo: features})."""
    os.makedirs(learn_dir, exist_ok=True)
    with open(os.path.join(learn_dir, "impressions.jsonl"), "w", encoding="utf-8") as handle:
        for entry in entries:
            at, idea, repos = entry[:3]
            feats = entry[3] if len(entry) > 3 else {}
            handle.write(json.dumps({"v": 1, "kind": "idea-check", "at": iso(at), "idea": idea,
                                     "candidates": [{"repo": r, "pos": i,
                                                     "f": feats.get(r, ["source:library", "stars:1-9"])}
                                                    for i, r in enumerate(repos)]}) + "\n")


def run_learn(settings, *args):
    """The learning command through its real main(), with output captured."""
    import io
    from contextlib import redirect_stderr, redirect_stdout
    module = load_learn(None)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = module.main(["gitradar-learn.py", *args, "--settings", settings])
    return code, out.getvalue(), err.getvalue()


def fill(case, useful, irrelevant, lost=0, start=NOON, gap=timedelta(hours=1), features=None):
    """Fixture marks and the list each was made from: one idea check per mark, `lost` marks with none.

    Marks alternate useful / not useful so the oldest and newest marks hold both.
    Marks are spaced an hour apart so the bulk-write tripwire stays quiet.
    `features(index, label)` names the features of the marked repo in its list.
    """
    fixture = case.marks()
    entries, at = [], start
    queue = []
    pools = {"useful": useful, "irrelevant": irrelevant}
    counts = {"useful": 0, "irrelevant": 0}
    while any(counts[k] < pools[k] for k in pools):
        for state in ("useful", "irrelevant"):
            if counts[state] < pools[state]:
                queue.append((state, counts[state]))
                counts[state] += 1
    for index, (state, number) in enumerate(queue):
        repo = f"fix/{state}-{number}"
        fixture.add(repo, state, at + timedelta(minutes=30))
        mine = (features or (lambda i, label: ["source:library", "stars:1-9"]))(index, 1 if state == "useful" else 0)
        entries.append((at, f"idea {state} {number}", ["x/first", repo, "x/last"], {repo: mine}))
        at += gap
    for number in range(lost):
        fixture.add(f"fix/lost-{number}", "useful", at + timedelta(minutes=30))
        at += gap
    write_impressions(case.learn_dir, entries)
    fixture.write()
    return fixture


def write_version(case, learn, weights, active=None, number=1):
    """A saved version with the weights given, hash and all, as `train` would have written it."""
    version = {"id": number, "created": iso(NOON), "parent": None, "features": list(learn.FEATURES),
               "weights": {**{name: 0.0 for name in learn.FEATURES}, **weights},
               "trained_on": {"n": 70, "from": iso(NOON), "to": iso(NOON)},
               "held_out": {"n": 30, "from": iso(NOON), "to": iso(NOON)}, "report": None}
    version["hash"] = learn.version_hash(version)
    os.makedirs(case.learn_dir, exist_ok=True)
    with open(os.path.join(case.learn_dir, "versions.json"), "w", encoding="utf-8") as handle:
        json.dump({"schema": 1, "versions": [version], "active": active, "events": []}, handle)
    return version
