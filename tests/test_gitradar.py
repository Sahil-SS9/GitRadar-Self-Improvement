import atexit
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timezone
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── Deterministic module loading ─────────────────────────────────────
#
# Both pipeline scripts are executed at import time, and the discovery
# script reads its mode/help flags straight from ``sys.argv`` while
# deriving its data paths from ``__file__``. Loading them naively
# therefore (a) lets the test runner's own argv leak into the module
# under test and (b) points the module's cache/state at the real
# checkout. ``load_module`` closes both holes: it restores argv
# unconditionally, and re-points every state path at a throwaway
# directory before returning.

STATE_PATH_NAMES = (
    "DATA_DIR",
    "CACHE_FILE",
    "OUTPUT_FILE",
    "METRICS_FILE",
    "THRESHOLDS_FILE",
    # Added with the recheck/outcome contracts; omitting them leaves the
    # module pointing at the real checkout.
    "RECHECK_QUEUE_FILE",
    "OUTCOMES_FILE",
    "COMMIT_FILE",
    "MANIFEST_FILE",
    "ATTEMPT_FILE",
    # Added with the dated-folder layout and the mode-owned files.
    "CACHE_STATS_FILE",
    # Added with Stage 1's catalogue lane.
    "CATALOGUE_CACHE_FILE",
    "CATALOGUE_KNOWN_FILE",
    "OUTPUT_DIR",
    "OUTPUT_TODAY",
    "HTML_FILE",
    "REPOS_TXT_FILE",
    "REPOS_TXT_MODE_FILE",
    "DISCOVERIES_MODE_FILE",
)


class _ArgvGuard:
    """Restore ``sys.argv`` even if the body raises."""

    def __enter__(self):
        self._saved = list(sys.argv)
        return self

    def __exit__(self, *exc_info):
        sys.argv[:] = self._saved
        return False


_OWNED_DIRS = []


def _remove_folders_at_exit():
    for folder in _OWNED_DIRS:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(_remove_folders_at_exit)


def _remove_when_done(folder, testcase):
    """Remove ``folder`` after ``testcase``, or at exit when there is none."""
    if testcase is not None:
        testcase.addCleanup(shutil.rmtree, folder, True)
    else:
        _OWNED_DIRS.append(folder)


def load_module(name, relative_path, argv=None, data_dir=None, testcase=None):
    """Import a pipeline script with controlled argv and isolated state paths.

    argv:      full argv exposed while importing (default: the script path).
    data_dir:  directory the module's state paths are re-pointed at.
               Defaults to a fresh temporary directory, which is removed
               when ``testcase`` finishes, or at interpreter exit when no
               test case is given. A folder the caller supplies is theirs
               and is never removed here.
    """
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {relative_path}")
    module = importlib.util.module_from_spec(spec)

    real_paths = {}
    with _ArgvGuard():
        sys.argv[:] = list(argv) if argv is not None else [str(ROOT / relative_path)]
        spec.loader.exec_module(module)

    if data_dir:
        target = data_dir
    else:
        target = tempfile.mkdtemp(prefix="gitradar-test-")
        _remove_when_done(target, testcase)
    for attr in STATE_PATH_NAMES:
        if hasattr(module, attr):
            real_paths[attr] = getattr(module, attr)
            setattr(module, attr, os.path.join(target, os.path.basename(real_paths[attr])))
    setattr(module, "_isolated_data_dir", target)
    setattr(module, "_real_state_paths", real_paths)
    return module


# ── Pinned clock ─────────────────────────────────────────────────────
#
# The scripts read the date through ``datetime.now(timezone.utc)``. A test
# that stores dated fixtures and reads them back through the script (cache
# entries with a 14-day TTL, "days since push") silently changes meaning as
# the real date moves. ``freeze_clock`` pins the module's ``datetime`` for one
# test, so the fixtures keep the dates they were written with.

FROZEN_NOW_ISO = "2026-11-25T00:00:00+00:00"


def freeze_clock(testcase, module, iso=FROZEN_NOW_ISO):
    """Pin ``module.datetime.now()`` to ``iso`` until ``testcase`` finishes.

    ``iso`` must carry a UTC offset. Returns the pinned, timezone-aware
    ``datetime``. Only the module under test is pinned: the real clock and
    every other module are untouched, and the pin is undone by a cleanup.
    """
    real = module.datetime
    frozen = real.fromisoformat(iso)
    if frozen.tzinfo is None:
        raise ValueError(f"freeze_clock needs a UTC offset, got {iso!r}")

    class FrozenDatetime(real):
        @classmethod
        def now(cls, tz=None):
            return frozen.astimezone(tz) if tz is not None else frozen.replace(tzinfo=None)

    patcher = mock.patch.object(module, "datetime", FrozenDatetime)
    patcher.start()
    testcase.addCleanup(patcher.stop)
    return frozen


def repo_item(full_name, **overrides):
    """Minimal GitHub search-result item."""
    item = {
        "full_name": full_name,
        "description": "a real description",
        "stargazers_count": 200,
        "forks_count": 0,
        "language": "Go",
        "topics": [],
        "created_at": "2026-01-01T00:00:00Z",
        "pushed_at": "2026-01-02T00:00:00Z",
        "open_issues_count": 0,
        "license": None,
        "html_url": f"https://github.com/{full_name}",
    }
    item.update(overrides)
    return item


class TempFolderHygieneTests(unittest.TestCase):
    """``load_module`` must not leave the folder it creates behind.

    Each call makes a throwaway state folder. Without a cleanup, every test
    that loads the script leaves one in the temp area for good.
    """

    def _run_inner(self, body):
        """Run one throwaway test case and return the folders it was given."""
        seen = []

        class Inner(unittest.TestCase):
            def runTest(inner):
                body(inner, seen)

        result = unittest.TestResult()
        Inner().run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        return seen

    def test_folder_is_removed_when_the_owning_test_finishes(self):
        def body(inner, seen):
            module = load_module(
                "hygiene_owned", "scripts/gitradar-discover.py", testcase=inner
            )
            seen.append(module._isolated_data_dir)
            self.assertTrue(os.path.isdir(module._isolated_data_dir))

        (folder,) = self._run_inner(body)
        self.assertFalse(os.path.exists(folder), folder)

    def test_a_caller_supplied_folder_is_never_removed(self):
        keep = tempfile.mkdtemp(prefix="gitradar-hygiene-keep-")
        self.addCleanup(shutil.rmtree, keep, True)

        def body(inner, seen):
            load_module(
                "hygiene_supplied",
                "scripts/gitradar-discover.py",
                data_dir=keep,
                testcase=inner,
            )

        self._run_inner(body)
        self.assertTrue(os.path.isdir(keep))

    def test_folder_without_an_owning_test_is_removed_at_exit(self):
        scratch = tempfile.mkdtemp(prefix="gitradar-hygiene-exit-")
        self.addCleanup(shutil.rmtree, scratch, True)
        code = (
            "import sys; sys.path.insert(0, 'tests');"
            "from test_gitradar import load_module;"
            "m = load_module('hygiene_exit', 'scripts/gitradar-discover.py');"
            "print(m._isolated_data_dir)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            env={**os.environ, "TMPDIR": scratch},
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(os.listdir(scratch), [], "folder survived interpreter exit")


class FrozenClockTests(unittest.TestCase):
    """``freeze_clock`` pins a script's clock so date-bound tests never age.

    The cache TTL is 14 days. A fixture dated "two weeks ago" stops being
    active once the real date passes it, so any test that stores dated
    fixtures and then reads them back through the script must pin ``now``.
    """

    def setUp(self):
        self.d = load_module("frozen_clock_public", "scripts/gitradar-discover.py", testcase=self)

    def test_now_is_pinned_and_timezone_aware(self):
        frozen = freeze_clock(self, self.d, "2031-01-02T03:04:05+00:00")
        self.assertEqual(self.d.datetime.now(timezone.utc), frozen)
        self.assertEqual(frozen.isoformat(), "2031-01-02T03:04:05+00:00")

    def test_pin_ignores_the_real_clock(self):
        freeze_clock(self, self.d, "2001-02-03T04:05:06+00:00")
        first = self.d.datetime.now(timezone.utc)
        second = self.d.datetime.now(timezone.utc)
        self.assertEqual(first, second)
        self.assertEqual(first.year, 2001)

    def test_cache_ttl_follows_the_pinned_clock(self):
        freeze_clock(self, self.d, "2026-11-25T00:00:00+00:00")
        self.d.atomic_write_json(self.d.CACHE_FILE, {"seen": {
            "acme/fresh": {"first_seen": "2026-11-20T00:00:00Z", "last_pushed": ""},
            "acme/stale": {"first_seen": "2026-11-01T00:00:00Z", "last_pushed": ""},
        }})
        active, _ = self.d.load_cache_v2()
        self.assertEqual(active, {"acme/fresh"})

    def test_pin_is_removed_when_the_test_ends(self):
        real = self.d.datetime
        inner = unittest.TestCase()
        freeze_clock(inner, self.d, "2026-11-25T00:00:00+00:00")
        self.assertIsNot(self.d.datetime, real)
        inner.doCleanups()
        self.assertIs(self.d.datetime, real)


class GitRadarDiscoverTests(unittest.TestCase):
    def setUp(self):
        self.discover = load_module("gitradar_discover", "scripts/gitradar-discover.py", testcase=self)

    def _run_collect(self, method_name, queries, search, trending=None):
        """Call collect_daily/collect_weekly with every I/O seam patched.

        Patching search alone is not enough: the collectors also consult the
        cache and both Trending helpers, so a test that mocks only search can
        still write state or make real HTTP calls.
        """
        with mock.patch.object(self.discover, "load_cache_v2", return_value=(set(), {})), \
             mock.patch.object(self.discover, "save_cache_v2") as save_cache, \
             mock.patch.object(self.discover, "scrape_all_trending", return_value=list(trending or [])), \
             mock.patch.object(self.discover, "enrich_trending_metadata", side_effect=lambda repos: list(repos)), \
             mock.patch.object(self.discover, "github_search", side_effect=search) as search_mock:
            repos, extra = getattr(self.discover, method_name)(queries)
        return repos, extra, search_mock, save_cache

    # S0-CP2 (difference L1, review note 2): search no longer returns the -1
    # sentinel, so the collectors no longer stop after a refused search. The two
    # tests below pin the old behaviour and are kept as expected failures, so the
    # loss stays visible: a later release restores stopping (using the typed outcome, not
    # -1), and an "unexpected success" here is the signal to rewrite them.
    @unittest.expectedFailure
    def test_collect_daily_stops_after_rate_limit_sentinel(self):
        """``([], -1)`` is the rate-limit sentinel: stop issuing further queries."""
        calls = []

        def fake_search(query, sort="stars", order="desc", per_page=100, page=1):
            calls.append(query)
            return [], -1

        queries = [
            {"q": "language:python stars:>50", "sort": "stars", "order": "desc"},
            {"q": "language:typescript stars:>50", "sort": "stars", "order": "desc"},
        ]

        repos, _, _, _ = self._run_collect("collect_daily", queries, fake_search)

        self.assertEqual(repos, [])
        # The sentinel halts collection after the first query, not after one page.
        self.assertEqual(calls, ["language:python stars:>50"])

    @unittest.expectedFailure
    def test_collect_weekly_stops_after_rate_limit_sentinel(self):
        """Weekly honours the same sentinel contract."""
        calls = []

        def fake_search(query, sort="stars", order="desc", per_page=100, page=1):
            calls.append(query)
            return [], -1

        queries = [
            {"q": "language:python stars:>50", "sort": "stars", "order": "desc"},
            {"q": "language:go stars:>50", "sort": "stars", "order": "desc"},
        ]

        repos, _, _, _ = self._run_collect("collect_weekly", queries, fake_search)

        self.assertEqual(repos, [])
        self.assertEqual(calls, ["language:python stars:>50"])

    def refused_then_quiet(self, calls):
        """A search stub that records a rate-limit refusal and returns nothing, as github_search now does."""
        def fake_search(query, sort="stars", order="desc", per_page=100, page=1):
            calls.append(query)
            self.discover.record_acquisition(self.discover.ACQ_RATE_LIMITED, "refused")
            return [], 0
        return fake_search

    def test_a_refused_search_does_not_stop_either_collector_but_is_on_record(self):
        """What runs since S0-CP2: every query is still tried, and the refusal is recorded."""
        queries = [
            {"q": "language:python stars:>50", "sort": "stars", "order": "desc"},
            {"q": "language:go stars:>50", "sort": "stars", "order": "desc"},
        ]
        for method in ("collect_daily", "collect_weekly"):
            with self.subTest(collector=method):
                self.discover.reset_acquisition()
                calls = []
                repos, _, _, _ = self._run_collect(method, queries, self.refused_then_quiet(calls))
                self.assertEqual(repos, [])
                self.assertEqual(calls, ["language:python stars:>50", "language:go stars:>50"])
                status = self.discover.acquisition_status()
                self.assertEqual(status["worst"], self.discover.ACQ_RATE_LIMITED)
                self.assertTrue(status["partial"], "a run with a refusal in it must not read as complete")

    def test_collect_daily_does_not_inherit_rate_limit_between_runs(self):
        """Rate-limit state is per-run: a completed collect must not stay latched."""
        queries = [{"q": "language:python stars:>50", "sort": "stars", "order": "desc"}]

        _, _, first_search, _ = self._run_collect("collect_daily", queries, lambda *a, **k: ([], -1))
        self.assertEqual(first_search.call_count, 1)

        def one_page_only(query, sort="stars", order="desc", per_page=100, page=1):
            if page == 1:
                return [repo_item("o/r")], 1
            return [], 1

        _, _, second_search, _ = self._run_collect("collect_daily", queries, one_page_only)
        # The second, independent run searches again rather than staying latched.
        self.assertEqual(second_search.call_count, 2)

    def test_collect_daily_pages_until_short_page(self):
        """Paging continues while items arrive and stops on an empty page."""
        pages = []

        def fake_search(query, sort="stars", order="desc", per_page=100, page=1):
            pages.append(page)
            if page == 1:
                return [repo_item("o/a"), repo_item("o/b")], 2
            return [], 2

        queries = [{"q": "language:python stars:>50", "sort": "stars", "order": "desc"}]
        repos, _, _, _ = self._run_collect("collect_daily", queries, fake_search)

        self.assertEqual([r["full_name"] for r in repos], ["o/a", "o/b"])
        self.assertEqual(pages, [1, 2])

    def test_collect_writes_no_state_outside_isolated_dir(self):
        """The collect path must not touch real checkout state."""
        self.assertNotEqual(
            os.path.abspath(self.discover.CACHE_FILE),
            os.path.abspath(self.discover._real_state_paths["CACHE_FILE"]),
        )
        queries = [{"q": "language:python stars:>50", "sort": "stars", "order": "desc"}]
        self._run_collect("collect_daily", queries, lambda *a, **k: ([], 0))
        self.assertFalse(os.path.exists(self.discover.CACHE_FILE))

    # Changed at S0-CP2 (merge rule: the production copy's version wins). The environment
    # token is now returned as given; the old version also stripped stray
    # whitespace around it. That one assertion is dropped on purpose; the
    # intent (the environment wins and `gh` is not run) is unchanged and is
    # now also checked for GH_TOKEN.
    def test_gh_auth_token_prefers_environment_token(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "env-token"}, clear=False), \
             mock.patch.object(subprocess, "run") as run:
            token = self.discover.gh_auth_token()

        self.assertEqual(token, "env-token")
        run.assert_not_called()

    def test_gh_auth_token_falls_back_to_the_other_environment_variable(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "other-token"}, clear=False), \
             mock.patch.object(subprocess, "run") as run:
            os.environ.pop("GITHUB_TOKEN", None)
            token = self.discover.gh_auth_token()

        self.assertEqual(token, "other-token")
        run.assert_not_called()

    # NOTE (Phase 1C): this previously asserted that a Trending-only record
    # — which carries no API metadata — is classified `dead_repo` and thrown
    # away. That discard WAS the defect: it made the primary source
    # contribute zero rows. The corrected contract is that missing metadata
    # is unknown, not empty, while a measured zero still counts as dead.
    def test_trending_skeleton_is_not_a_dead_repo_when_metadata_is_unknown(self):
        skeleton = {
            "full_name": "owner/repo",
            "description": "",
            "stars": None,
            "forks": None,
            "language": "",
            "topics": [],
            "created_at": "",
            "pushed_at": "",
            "open_issues": None,
            "license": "",
            "html_url": "https://github.com/owner/repo",
            "source": "trending",
            "metadata_status": "unknown",
        }

        self.assertFalse(self.discover.metadata_is_known(skeleton))
        self.assertEqual(
            self.discover.classify_noise(skeleton, self.discover.DEFAULT_THRESHOLDS),
            (False, ""),
        )

    def test_measured_zero_stars_is_still_a_dead_repo(self):
        repo = {
            "full_name": "owner/repo",
            "description": "",
            "stars": 0,
            "forks": 0,
            "language": "",
            "topics": [],
            "created_at": "",
            "pushed_at": "",
            "open_issues": 0,
            "license": "",
            "html_url": "https://github.com/owner/repo",
            "source": "api",
            "metadata_status": "complete",
        }

        self.assertEqual(
            self.discover.classify_noise(repo, self.discover.DEFAULT_THRESHOLDS),
            (True, "dead_repo"),
        )

    def test_spam_name_filter_catches_farmed_repos_not_legit_names(self):
        def repo(full_name):
            return {
                "full_name": full_name,
                "description": "a real description",
                "stars": 200,
                "forks": 0,
                "language": "Go",
                "topics": [],
                "created_at": "",
                "pushed_at": "",
                "open_issues": 0,
                "license": "",
                "html_url": f"https://github.com/{full_name}",
                "source": "api",
            }

        th = self.discover.DEFAULT_THRESHOLDS
        for spam in ("x/FL-Product-Version-26", "x/WorpGPT-Latest-2026-AllPrompts",
                     "x/DeepFake-AI-2026-RealTime", "x/photoshop-crack-keygen"):
            self.assertEqual(self.discover.classify_noise(repo(spam), th), (True, "spam_name"), spam)
        for legit in ("meta/llama-3", "openai/gpt-4", "vercel/next.js", "anthropics/claude-mcp"):
            _, reason = self.discover.classify_noise(repo(legit), th)
            self.assertNotEqual(reason, "spam_name", legit)


class GitRadarImportIsolationTests(unittest.TestCase):
    """Exercise the import-time argv hazard directly rather than assuming it."""

    def test_mode_flag_is_read_from_argv_at_import(self):
        module = load_module(
            "gitradar_discover_weekly",
            "scripts/gitradar-discover.py",
            argv=["probe", "--mode", "weekly"],
            testcase=self,
        )
        self.assertEqual(module.MODE, "weekly")

    def test_default_mode_is_daily_without_flag(self):
        module = load_module(
            "gitradar_discover_daily",
            "scripts/gitradar-discover.py",
            argv=["probe"],
            testcase=self,
        )
        self.assertEqual(module.MODE, "daily")

    def test_load_module_restores_runner_argv(self):
        before = list(sys.argv)
        load_module(
            "gitradar_discover_argv_restore",
            "scripts/gitradar-discover.py",
            argv=["probe", "--mode", "weekly"],
            testcase=self,
        )
        self.assertEqual(sys.argv, before)

    def test_load_module_restores_argv_when_import_raises(self):
        """argv must be restored when the imported module's body itself fails.

        A valid spec/loader is used so control genuinely reaches
        ``exec_module``. Failure is injected *inside* the module body, after
        the controlled argv has been installed, which is the only way to
        exercise ``_ArgvGuard.__exit__`` on the exception path. Returning
        ``None`` from ``spec_from_file_location`` (the previous version of
        this test) raises before the guard is entered, so it proved nothing.
        """
        before = list(sys.argv)
        controlled = ["probe", "--mode", "weekly"]
        observed = {}

        spec = importlib.util.spec_from_file_location(
            "gitradar_discover_raising", ROOT / "scripts/gitradar-discover.py"
        )
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        loader = spec.loader
        real_exec = loader.exec_module

        def exec_then_fail(module):
            # Body runs under the controlled argv; capture what it saw.
            real_exec(module)
            observed["argv_during_body"] = list(sys.argv)
            observed["mode_during_body"] = getattr(module, "MODE", None)
            raise RuntimeError("injected failure inside exec_module")

        with mock.patch.object(loader, "exec_module", side_effect=exec_then_fail):
            with mock.patch.object(importlib.util, "spec_from_file_location", return_value=spec):
                with self.assertRaises(RuntimeError):
                    load_module(
                        "gitradar_discover_raising",
                        "scripts/gitradar-discover.py",
                        argv=controlled,
                    )

        # The failure was reached, and it happened under the controlled argv.
        self.assertEqual(observed.get("argv_during_body"), controlled)
        self.assertEqual(observed.get("mode_during_body"), "weekly")
        # And the caller's argv survived that failure.
        self.assertEqual(sys.argv, before)


class GitRadarTrendingMetadataTests(unittest.TestCase):
    """A Trending row must survive the real collector and filter path."""

    def setUp(self):
        self.discover = load_module("gitradar_discover_trending", "scripts/gitradar-discover.py", testcase=self)

    def _collect(self, method, scraped):
        with mock.patch.object(self.discover, "load_cache_v2", return_value=(set(), {})), \
             mock.patch.object(self.discover, "save_cache_v2"), \
             mock.patch.object(self.discover, "scrape_all_trending", return_value=list(scraped)), \
             mock.patch.object(self.discover, "enrich_trending_metadata",
                               side_effect=lambda rows: list(rows)), \
             mock.patch.object(self.discover, "github_search", return_value=([], 0)):
            return getattr(self.discover, method)([
                {"q": "language:python stars:>25", "sort": "stars", "order": "desc"}
            ])

    def test_enriched_metadata_reaches_the_collected_row(self):
        scraped = [{
            "full_name": "acme/rich", "stars": 480, "description": "a real description",
            "forks": 54, "language": "TypeScript", "topics": ["llm"],
            "created_at": "2026-09-12T00:00:00Z", "pushed_at": "2026-11-20T00:00:00Z",
            "open_issues": 4, "license": "MIT", "html_url": "https://github.com/acme/rich",
            "source": "trending",
        }]
        repos, _ = self._collect("collect_daily", scraped)
        row = next(r for r in repos if r["full_name"] == "acme/rich")

        self.assertEqual(row["stars"], 480, "enriched stars were discarded")
        self.assertEqual(row["description"], "a real description")
        self.assertEqual(row["language"], "TypeScript")
        self.assertEqual(row["topics"], ["llm"])

    def test_unenriched_row_survives_filtering(self):
        """An unavailable-metadata row must not be deleted as a dead repo."""
        scraped = [{
            "full_name": "acme/unknown", "stars": None, "description": "",
            "source": "trending", "metadata_status": "unavailable",
        }]
        repos, _ = self._collect("collect_daily", scraped)

        row = next((r for r in repos if r["full_name"] == "acme/unknown"), None)
        self.assertIsNotNone(row, "Trending row dropped during collection")

        kept, reasons = self.discover.filter_repos(repos, self.discover.DEFAULT_THRESHOLDS)
        self.assertIn("acme/unknown", [r["full_name"] for r in kept],
                      f"Trending row filtered out: {reasons}")


class GitRadarScoringContractTests(unittest.TestCase):
    """The documented output contract must be produced by the real path."""

    def setUp(self):
        self.discover = load_module("gitradar_discover_scoring", "scripts/gitradar-discover.py", testcase=self)

    @staticmethod
    def repo(name, stars, description="agent tooling mcp server plugin"):
        return {
            "full_name": name, "description": description, "stars": stars, "forks": 1,
            "language": "Python", "topics": ["llm", "mcp"],
            "created_at": "2026-11-01T00:00:00Z", "pushed_at": "2026-11-20T00:00:00Z",
            "open_issues": 0, "license": "MIT",
            "html_url": f"https://github.com/{name}", "source": "api",
            "metadata_status": "complete",
        }

    def test_documented_fields_are_emitted(self):
        """README documents `classification` and `why`; nothing produced them."""
        rows = self.discover.score_all([self.repo("acme/alpha", 2000)])
        for row in rows:
            self.assertIn("score", row)
            self.assertIn("classification", row)
            self.assertIn("why", row)
            self.assertTrue(row["why"], "rationale must be non-empty")

    def test_classification_uses_the_configured_stack(self):
        """config/stack.json is the documented scoring source."""
        rows = self.discover.score_all([self.repo("acme/alpha", 2000)])
        self.assertEqual(rows[0]["score_source"], "config/stack.json")

    def test_scoring_agrees_with_the_scoring_script(self):
        """One scoring implementation, not two that disagree."""
        scoring = load_module(
            "gitradar_score_contract", "scripts/gitradar-score.py", testcase=self
        )
        stack = scoring.load_stack()
        rows = self.discover.score_all([
            self.repo("acme/huge", 90000),
            self.repo("acme/mid", 2000),
            self.repo("acme/low", 5, ""),
        ])
        for row in rows:
            self.assertEqual(
                row["classification"],
                scoring.classify_repo(scoring.compute_score(row, stack)),
                f"{row['full_name']} labelled differently by the two scorers",
            )

    def test_rows_are_sorted_by_score_descending(self):
        rows = self.discover.score_all([
            self.repo("acme/low", 5, ""),
            self.repo("acme/huge", 90000),
        ])
        self.assertEqual([r["full_name"] for r in rows], ["acme/huge", "acme/low"])

    def test_zero_star_repo_is_labelled_not_dropped(self):
        """A measured-zero repo still gets a documented label, not a crash."""
        rows = self.discover.score_all([self.repo("acme/dead", 0, "")])
        self.assertIn(rows[0]["classification"], {
            "ADOPT", "EXTRACT", "FORK/PRODUCT", "PLUGIN/SKILL", "INSPIRATION", "NOISE",
        })
        self.assertIn("score", rows[0])
        # The configured stack still weighs it; it is not silently discarded.
        self.assertEqual(len(rows), 1)


class GitRadarDurabilityTests(unittest.TestCase):
    """State must survive a crash and concurrent writers."""

    def setUp(self):
        self.discover = load_module("gitradar_discover_durable", "scripts/gitradar-discover.py", testcase=self)
        self.tmp = tempfile.mkdtemp(prefix="gitradar-durable-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        for attr in ("CACHE_FILE", "OUTPUT_FILE", "METRICS_FILE", "THRESHOLDS_FILE"):
            setattr(self.discover, attr, os.path.join(self.tmp, os.path.basename(getattr(self.discover, attr))))

    def test_write_is_atomic_and_leaves_no_temp_files(self):
        target = os.path.join(self.tmp, "artefact.txt")
        self.discover.atomic_write_text(target, "content")
        self.assertEqual(pathlib.Path(target).read_text(), "content")
        leftovers = [n for n in os.listdir(self.tmp) if n.startswith(".tmp-")]
        self.assertEqual(leftovers, [])

    def test_crash_mid_publish_keeps_previous_artefact(self):
        target = os.path.join(self.tmp, "discoveries.json")
        pathlib.Path(target).write_text('{"previous": "good run"}')

        def exploding_fsync(fd):
            raise OSError("simulated crash before publish")

        with mock.patch.object(self.discover.os, "fsync", side_effect=exploding_fsync):
            with self.assertRaises(OSError):
                self.discover.atomic_write_json(target, {"repos": list(range(100))})

        self.assertEqual(
            pathlib.Path(target).read_text(), '{"previous": "good run"}',
            "a failed publish destroyed the last good artefact",
        )

    def test_metrics_appends_are_not_lost_under_concurrency(self):
        import threading

        errors = []

        def worker(i):
            try:
                self.discover.append_metrics_entry({"run": i})
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        self.assertEqual(errors, [])
        written = json.loads(pathlib.Path(self.discover.METRICS_FILE).read_text())
        self.assertEqual(sorted(e["run"] for e in written), list(range(6)))

    def test_state_lock_is_exclusive(self):
        import threading

        acquired = threading.Event()
        with self.discover.StateLock():
            def contender():
                with self.discover.StateLock():
                    acquired.set()
            threading.Thread(target=contender, daemon=True).start()
            self.assertFalse(acquired.wait(timeout=0.5), "lock allowed a concurrent holder")
        self.assertTrue(acquired.wait(timeout=5.0))

    def test_cache_written_by_the_real_path_is_parseable(self):
        self.discover.save_cache_v2({"acme/alpha"}, {"acme/alpha": "2026-11-20T00:00:00Z"})
        written = json.loads(pathlib.Path(self.discover.CACHE_FILE).read_text())
        self.assertIn("acme/alpha", written["seen"])


class GitRadarScoreTests(unittest.TestCase):
    def setUp(self):
        self.score = load_module("gitradar_score", "scripts/gitradar-score.py", testcase=self)
        self.stack = self.score.load_stack()

    def test_language_score_handles_github_language_casing(self):
        self.assertEqual(self.score.language_score("Python", self.stack), 30.0)
        self.assertEqual(self.score.language_score("TypeScript", self.stack), 30.0)
        self.assertEqual(self.score.language_score("JavaScript", self.stack), 20.0)
        self.assertEqual(self.score.language_score("C++", self.stack), 10.0)

    def test_framework_score_uses_best_matching_framework_not_topic_order(self):
        self.assertEqual(
            self.score.framework_score(["nextjs", "expo", "react-native"], self.stack),
            35.0,
        )
        self.assertEqual(
            self.score.framework_score(["react", "expo", "nextjs"], self.stack),
            30.0,
        )
        self.assertEqual(
            self.score.framework_score(["django", "fastapi"], self.stack),
            20.0,
        )

    def test_framework_score_handles_topic_casing(self):
        self.assertEqual(
            self.score.framework_score(["React-Native", "Expo"], self.stack),
            35.0,
        )


if __name__ == "__main__":
    unittest.main()
