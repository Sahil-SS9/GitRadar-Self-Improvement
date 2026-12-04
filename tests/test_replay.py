"""The replay harness, part 1: what a recording holds, and what it must never hold.

A recording is a folder of JSON lines describing every outside call a run made.
It is only safe to keep, share and replay if no credential can be in it, so
these tests pin the redaction first: by header name, by the exact value of any
token the run was given, and in anything the harness writes down.
"""

import importlib.util
import json
import unittest

from test_gitradar import ROOT


def load_replay():
    spec = importlib.util.spec_from_file_location("gitradar_replay_under_test", ROOT / "scripts" / "gitradar-replay.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TOKEN = "tok-0123456789-abcdef"


class RedactionTests(unittest.TestCase):
    def setUp(self):
        self.r = load_replay().Redactor()

    def test_an_authorization_header_keeps_its_scheme_and_loses_its_value(self):
        out = self.r.headers({"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(out, {"authorization": "Bearer [REDACTED]"})

    def test_a_credential_header_with_no_scheme_is_masked_whole(self):
        for name in ("X-Api-Key", "Cookie", "Proxy-Authorization", "x-auth-token"):
            with self.subTest(header=name):
                self.assertEqual(self.r.headers({name: "abcdefgh12345"}), {name.lower(): "[REDACTED]"})

    def test_other_headers_pass_through_with_lowercase_names(self):
        out = self.r.headers({"User-Agent": "Example/1", "Accept": "application/json"})
        self.assertEqual(out, {"user-agent": "Example/1", "accept": "application/json"})

    def test_a_value_learned_from_a_header_is_masked_everywhere_after(self):
        self.r.headers({"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(self.r.text(f"url?access={TOKEN}&x=1"), "url?access=[REDACTED]&x=1")

    def test_a_token_a_run_is_given_is_masked_even_if_never_sent_in_a_header(self):
        self.r.learn(TOKEN)
        self.assertEqual(self.r.text(f"echoed {TOKEN} back"), "echoed [REDACTED] back")

    def test_short_values_are_not_learned_so_ordinary_words_survive(self):
        self.r.learn("abc")
        self.r.learn("")
        self.r.learn(None)
        self.assertEqual(self.r.text("abc def"), "abc def")

    def test_environment_values_with_secret_looking_names_are_learned(self):
        self.r.learn_environment({"GITHUB_TOKEN": TOKEN, "HOME": "/somewhere/long/enough", "MY_API_KEY": "key-value-12345"})
        self.assertEqual(self.r.text(f"{TOKEN} key-value-12345 /somewhere/long/enough"), "[REDACTED] [REDACTED] /somewhere/long/enough")

    def test_the_longest_secret_is_masked_first_so_no_fragment_is_left(self):
        self.r.learn("secret-value-1")
        self.r.learn("secret-value-12345")
        self.assertEqual(self.r.text("x secret-value-12345 y"), "x [REDACTED] y")

    def test_the_count_of_masked_values_is_kept_for_the_recording_summary(self):
        self.r.learn(TOKEN)
        self.r.text(f"{TOKEN} and {TOKEN}")
        self.r.headers({"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(self.r.count, 3)

    def test_the_check_finds_a_credential_left_in_a_recording(self):
        m = load_replay()
        self.r.learn(TOKEN)
        self.assertEqual(m.find_secrets(f'{{"a": "{TOKEN}"}}\n', [TOKEN]), 1)
        self.assertEqual(m.find_secrets("clean\n", [TOKEN]), 0)


class RequestKeyTests(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()

    def test_the_key_is_method_url_and_a_fingerprint_of_the_body(self):
        self.assertEqual(self.m.request_key("GET", "https://example.test/a?b=1", None), "GET https://example.test/a?b=1 -")
        a = self.m.request_key("POST", "https://example.test/x", b'{"a": 1}')
        b = self.m.request_key("POST", "https://example.test/x", b'{"a": 2}')
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith("POST https://example.test/x "))

    def test_the_same_request_always_has_the_same_key(self):
        self.assertEqual(self.m.request_key("POST", "u", b"body"), self.m.request_key("POST", "u", b"body"))

    def test_the_key_ignores_headers_so_a_different_login_still_matches(self):
        self.assertEqual(self.m.request_key("GET", "u", None), self.m.request_key("GET", "u", b""))


class ClassifyTests(unittest.TestCase):
    """The checkpoint asks for search and core calls to be counted and reported."""

    def setUp(self):
        self.m = load_replay()

    def test_each_kind_of_call_is_told_apart(self):
        c = self.m.classify_url
        self.assertEqual(c("https://api.github.com/search/repositories?q=x"), "search")
        self.assertEqual(c("https://api.github.com/repos/acme/x"), "core")
        self.assertEqual(c("https://api.github.com/rate_limit"), "core")
        self.assertEqual(c("https://github.com/trending?since=daily"), "trending")
        self.assertEqual(c("https://model-service.example/api/v1/chat/completions"), "other")
        self.assertEqual(c("not a url"), "other")

    def test_counts_are_summed_by_kind(self):
        events = [{"t": "http", "url": "https://api.github.com/search/repositories?q=a"},
                  {"t": "http", "url": "https://api.github.com/search/repositories?q=b"},
                  {"t": "http", "url": "https://api.github.com/repos/a/b"},
                  {"t": "sleep", "s": 1.0}]
        self.assertEqual(self.m.count_calls(events), {"search": 2, "core": 1, "trending": 0, "other": 0, "total": 3})


class EventFileTests(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()

    def test_events_round_trip_through_a_file_one_per_line(self):
        import os, tempfile
        folder = tempfile.mkdtemp(prefix="replay-events-")
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        path = os.path.join(folder, "events.jsonl")
        events = [{"t": "http", "n": 1, "url": "https://x.test/é", "body": "ünï\n"}, {"t": "sleep", "s": 0.5}]
        self.m.write_events(path, events)
        raw = open(path, encoding="utf-8").read()
        self.assertEqual(raw.count("\n"), 2)
        self.assertTrue(raw.isascii(), "stored as plain ASCII so any tool can read it")
        self.assertEqual(self.m.read_events(path), events)

    def test_a_response_body_is_stored_as_text_when_it_is_text_and_as_base64_when_it_is_not(self):
        m = self.m
        self.assertEqual(m.pack_body(b'{"a": 1}'), {"body": '{"a": 1}'})
        packed = m.pack_body(b"\xff\xfe\x00")
        self.assertEqual(set(packed), {"body_b64"})
        self.assertEqual(m.unpack_body(packed), b"\xff\xfe\x00")
        self.assertEqual(m.unpack_body(m.pack_body("héllo".encode())), "héllo".encode())
        self.assertEqual(m.pack_body(b""), {"body": ""})
        self.assertEqual(m.pack_body(None), {"body": None})
        self.assertIsNone(m.unpack_body({"body": None}))


# ---- part 2: the clock, run ids and the login lookup -------------------------------------------------

import datetime as _dt
import os
import subprocess
import sys
import time
import uuid

START = _dt.datetime(2026, 12, 4, 4, 31, 7, 250000, tzinfo=_dt.timezone.utc)


class ClockHookTests(unittest.TestCase):
    """Time moves only when the run waits: so a recorded run and its replays agree to the second."""

    def setUp(self):
        self.m = load_replay()
        self.clock = self.m.VirtualClock(START)

    def hooks(self, **kw):
        return self.m.Hooks(self.clock, seed="s", **kw)

    def test_the_clock_starts_at_the_recorded_moment_and_does_not_run_by_itself(self):
        with self.hooks():
            a = _dt.datetime.now(_dt.timezone.utc)
            time.sleep(0)  # no wait, no movement
            b = _dt.datetime.now(_dt.timezone.utc)
        self.assertEqual(a, START)
        self.assertEqual(b, START)

    def test_a_sleep_does_not_wait_but_moves_the_clock_by_exactly_that_much(self):
        real = time.monotonic
        began = real()
        with self.hooks():
            time.sleep(3600.5)
            moved = _dt.datetime.now(_dt.timezone.utc)
        self.assertLess(real() - began, 2.0, "it really waited")
        self.assertEqual(moved, START + _dt.timedelta(seconds=3600.5))

    def test_a_negative_sleep_is_an_error_as_in_the_real_function(self):
        with self.hooks():
            with self.assertRaises(ValueError):
                time.sleep(-1)

    def test_every_way_of_reading_the_time_agrees(self):
        with self.hooks():
            time.sleep(10)
            expected = START + _dt.timedelta(seconds=10)
            self.assertEqual(time.time(), expected.timestamp())
            self.assertEqual(time.time_ns(), int(expected.timestamp()) * 10**9 + expected.microsecond * 1000)
            self.assertEqual(_dt.datetime.utcnow(), expected.replace(tzinfo=None))
            self.assertEqual(_dt.datetime.now(), expected.replace(tzinfo=None))
            self.assertEqual(_dt.datetime.today(), expected.replace(tzinfo=None))
            self.assertEqual(_dt.date.today(), expected.date())
            self.assertEqual(time.strftime("%Y-%m-%d %H%M%S"), "2026-12-04 043117")
            self.assertEqual(time.localtime().tm_min, 31)
            self.assertEqual(time.gmtime().tm_sec, 17)
            self.assertEqual(time.ctime(), "Fri Dec  4 04:31:17 2026")

    def test_a_given_time_is_still_formatted_as_given(self):
        with self.hooks():
            self.assertEqual(time.strftime("%Y", time.gmtime(0)), "1970")
            self.assertEqual(time.gmtime(86400).tm_mday, 2)

    def test_a_timezone_is_honoured(self):
        tokyo = _dt.timezone(_dt.timedelta(hours=9))
        with self.hooks():
            self.assertEqual(_dt.datetime.now(tokyo), START)
            self.assertEqual(_dt.datetime.now(tokyo).hour, 13)

    def test_dates_read_back_from_text_work_and_do_arithmetic_with_the_clock(self):
        with self.hooks():
            then = _dt.datetime.fromisoformat("2026-11-20T00:00:00+00:00")
            self.assertEqual((_dt.datetime.now(_dt.timezone.utc) - then).days, 14)
            self.assertTrue(then < _dt.datetime.now(_dt.timezone.utc))
            self.assertEqual((_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=14)).strftime("%Y-%m-%d"), "2026-11-20")

    def test_the_local_zone_is_forced_to_utc_whatever_the_machine_uses(self):
        before = os.environ.get("TZ")
        os.environ["TZ"] = "Asia/Tokyo"
        time.tzset()
        try:
            with self.hooks():
                self.assertEqual(_dt.datetime.now().hour, 4)
                self.assertEqual(time.localtime().tm_hour, 4)
                self.assertEqual(os.environ["TZ"], "UTC")
            self.assertEqual(os.environ["TZ"], "Asia/Tokyo", "the zone is put back")
        finally:
            if before is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = before
            time.tzset()

    def test_monotonic_time_moves_with_the_clock_and_never_starts_at_zero(self):
        with self.hooks():
            a = time.monotonic()
            time.sleep(5)
            b = time.perf_counter()
            self.assertGreater(a, 0)
            self.assertAlmostEqual(time.monotonic() - a, 5.0)
            self.assertGreater(b, a)

    def test_everything_is_put_back_on_exit_even_after_an_error(self):
        real = (time.sleep, time.time, _dt.datetime, _dt.date, uuid.uuid4, subprocess.run)
        with self.assertRaises(RuntimeError):
            with self.hooks():
                self.assertIsNot(time.sleep, real[0])
                raise RuntimeError("boom")
        self.assertEqual((time.sleep, time.time, _dt.datetime, _dt.date, uuid.uuid4, subprocess.run), real)

    def test_hooks_cannot_be_nested_because_the_second_would_save_the_first_as_real(self):
        with self.hooks():
            with self.assertRaises(RuntimeError):
                with self.hooks():
                    pass

    def test_sleeps_are_logged_in_order_with_their_length(self):
        log = []
        with self.hooks(log=log.append):
            time.sleep(1.5)
            time.sleep(0)
            time.sleep(60.5)
        self.assertEqual(log, [{"t": "sleep", "s": 1.5}, {"t": "sleep", "s": 0.0}, {"t": "sleep", "s": 60.5}])

    def test_a_recording_run_really_waits_as_well_as_moving_the_clock(self):
        waited = []
        with self.hooks(real_sleep=waited.append):
            time.sleep(2.0)
            moved = _dt.datetime.now(_dt.timezone.utc)
        self.assertEqual(waited, [2.0])
        self.assertEqual(moved, START + _dt.timedelta(seconds=2))

    def test_the_scripts_own_search_throttle_runs_on_this_clock(self):
        """31 searches in a minute: the 31st waits for the first to age out, on the virtual clock."""
        from test_gitradar import load_module
        real = time.monotonic
        began = real()
        with self.hooks():
            module = load_module("throttle_probe", "scripts/gitradar-discover.py")
            self.assertEqual(module.DATE_STR, "2026-12-04", "the date the script reads at import is the recorded one")
            for _ in range(31):
                module.wait_for_rate_limit()
        self.assertLess(real() - began, 5.0)
        self.assertEqual(self.clock.elapsed, 60.5)


class RunIdTests(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()

    def ids(self, seed, count=3):
        with self.m.Hooks(self.m.VirtualClock(START), seed=seed):
            return [uuid.uuid4() for _ in range(count)]

    def test_the_same_seed_gives_the_same_ids_in_the_same_order(self):
        self.assertEqual(self.ids("a"), self.ids("a"))

    def test_different_seeds_and_different_positions_give_different_ids(self):
        a = self.ids("a")
        self.assertNotEqual(a, self.ids("b"))
        self.assertEqual(len(set(a)), 3)

    def test_ids_are_real_version_4_uuids_so_code_that_checks_them_still_works(self):
        for value in self.ids("a"):
            self.assertIsInstance(value, uuid.UUID)
            self.assertEqual(value.version, 4)
            self.assertEqual(len(value.hex), 32)


class LoginHookTests(unittest.TestCase):
    """The scripts take their token from `gh auth token`. A recording must not hold it; a replay must not need it."""

    def setUp(self):
        self.m = load_replay()
        self.clock = self.m.VirtualClock(START)

    def fail_if_real(self, *a, **k):
        raise AssertionError("a real subprocess was started")

    def test_replay_answers_the_login_lookup_with_a_stand_in_and_starts_nothing(self):
        with self.m.Hooks(self.clock, seed="s", real_run=self.fail_if_real):
            done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (0, self.m.STAND_IN_TOKEN, ""))
        self.assertFalse(self.m.STAND_IN_TOKEN.startswith(("gh", "github")), "must not look like a real token")
        self.assertGreaterEqual(len(self.m.STAND_IN_TOKEN), self.m.MIN_SECRET_LENGTH, "long enough to be masked if it ever leaks")

    def test_replay_gives_bytes_when_the_caller_asked_for_bytes(self):
        with self.m.Hooks(self.clock, seed="s", real_run=self.fail_if_real):
            done = subprocess.run(("gh", "auth", "token"), capture_output=True)
        self.assertEqual(done.stdout, self.m.STAND_IN_TOKEN.encode() + b"\n")

    def test_replay_repeats_a_login_that_had_failed(self):
        with self.m.Hooks(self.clock, seed="s", real_run=self.fail_if_real, login_returncode=1):
            done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (1, ""))

    def test_any_other_command_is_passed_through_untouched(self):
        with self.m.Hooks(self.clock, seed="s", real_run=lambda *a, **k: subprocess.CompletedProcess(a[0], 7, "x", "")):
            done = subprocess.run(["not-gh", "auth", "token"])
        self.assertEqual(done.returncode, 7)

    def test_recording_runs_the_real_lookup_keeps_no_token_and_learns_it_to_mask_it(self):
        token = "tok-from-a-real-login-9876"
        redactor = self.m.Redactor()
        log = []
        real = lambda args, **kw: subprocess.CompletedProcess(args, 0, token + "\n", "")
        with self.m.Hooks(self.clock, seed="s", real_run=real, record_login=redactor, log=log.append):
            done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), token, "the run itself still gets its token")
        self.assertEqual(log, [{"t": "login", "returncode": 0}])
        self.assertEqual(redactor.text(f"x {token} y"), "x [REDACTED] y")
        self.assertNotIn(token, json.dumps(log))

    def test_recording_keeps_a_failed_lookup_as_it_was(self):
        log = []
        real = lambda args, **kw: subprocess.CompletedProcess(args, 4, "", "not logged in")
        with self.m.Hooks(self.clock, seed="s", real_run=real, record_login=self.m.Redactor(), log=log.append):
            done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 4)
        self.assertEqual(log, [{"t": "login", "returncode": 4}])


class RealSubprocessTests(unittest.TestCase):
    """The standard library's subprocess waits by calling time.sleep in a loop. That is the library
    waiting for a child, not the program under test sleeping, and it takes a different number of turns
    each time. If the hooks saw it, a recording would hold a different list of sleeps every run and a
    replay (which starts no child) could never match it."""

    def setUp(self):
        self.m = load_replay()
        self.clock = self.m.VirtualClock(START)

    def test_the_waiting_a_real_child_causes_is_not_logged_and_does_not_move_the_clock(self):
        log = []
        with self.m.Hooks(self.clock, seed="s", log=log.append):
            done = subprocess.run(["sh", "-c", "sleep 0.4"], timeout=20)
        self.assertEqual(done.returncode, 0)
        self.assertEqual(log, [], "the library's own polling was taken for the program sleeping")
        self.assertEqual(self.clock.elapsed, 0.0)

    def test_the_real_login_lookup_while_recording_adds_nothing_to_the_log_but_the_login(self):
        import shutil as _shutil, stat as _stat, tempfile as _tempfile
        folder = _tempfile.mkdtemp(prefix="replay-gh-")
        self.addCleanup(_shutil.rmtree, folder, True)
        script = os.path.join(folder, "gh")
        with open(script, "w") as handle:
            handle.write('#!/bin/sh\nsleep 0.3\necho "a-real-login-value-123"\n')
        os.chmod(script, os.stat(script).st_mode | _stat.S_IEXEC)
        log = []
        redactor = self.m.Redactor()
        real_run = subprocess.run
        with self.m.Hooks(self.clock, seed="s", log=log.append, record_login=redactor,
                          real_run=lambda args, **kw: real_run([script, *args[1:]], **kw)):
            done = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=20)
        self.assertEqual(done.stdout.strip(), "a-real-login-value-123")
        self.assertEqual(log, [{"t": "login", "returncode": 0}])

    def test_the_program_sleeping_while_a_child_runs_elsewhere_is_still_logged(self):
        log = []
        with self.m.Hooks(self.clock, seed="s", log=log.append):
            subprocess.run(["sh", "-c", "true"], timeout=20)
            time.sleep(2.5)
        self.assertEqual(log, [{"t": "sleep", "s": 2.5}])

    def test_the_library_waiting_for_a_child_really_waits_so_it_does_not_spin_the_processor(self):
        waits, real = [], time.sleep

        def counting_sleep(seconds):
            waits.append(seconds)
            real(seconds)

        time.sleep = counting_sleep  # what the hooks will find and keep as the real one
        try:
            with self.m.Hooks(self.clock, seed="s"):
                subprocess.run(["sh", "-c", "sleep 0.4"], timeout=20)
        finally:
            time.sleep = real
        self.assertTrue(waits, "the library's polling never reached the real sleep")
        self.assertTrue(all(w > 0 for w in waits))

    def test_the_hooked_sleep_is_back_after_the_child_finishes_even_if_it_fails(self):
        hooked = None
        with self.m.Hooks(self.clock, seed="s"):
            hooked = time.sleep
            with self.assertRaises(subprocess.TimeoutExpired):
                subprocess.run(["sh", "-c", "sleep 5"], timeout=0.2)
            self.assertIs(time.sleep, hooked)


class LoginSequenceTests(unittest.TestCase):
    """A program may ask for its login more than once; a replay gives each lookup the recorded outcome in turn."""

    def test_each_lookup_gets_its_own_recorded_return_code_and_the_last_one_repeats(self):
        m = load_replay()
        log = []
        with m.Hooks(m.VirtualClock(START), seed="s", log=log.append, real_run=lambda *a, **k: self.fail("a real process was started"),
                     login_returncode=[0, 1, 4]):
            codes = [subprocess.run(["gh", "auth", "token"], capture_output=True, text=True).returncode for _ in range(5)]
        self.assertEqual(codes, [0, 1, 4, 4, 4])
        self.assertEqual([e["returncode"] for e in log], [0, 1, 4, 4, 4])

    def test_a_single_code_still_works_for_every_lookup(self):
        m = load_replay()
        with m.Hooks(m.VirtualClock(START), seed="s", real_run=lambda *a, **k: self.fail("a real process was started"), login_returncode=1):
            codes = [subprocess.run(["gh", "auth", "token"], capture_output=True, text=True).returncode for _ in range(3)]
        self.assertEqual(codes, [1, 1, 1])


if __name__ == "__main__":
    unittest.main()
