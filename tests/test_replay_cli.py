"""The replay harness, part 4: the commands (record, replay, check) and the network guard.

The point of the harness is to run a program it did not write, unmodified, in
two ways: live once (recording every outside call) and then offline as often as
wanted. These tests run the real command as a subprocess against a small sample
program and a server on this machine's loopback address, and check what
matters: the program sees the same world each time, the recording holds no
credential, and a replay that does more or less than the recording is called
out instead of passing.
"""

import contextlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import HTTPServer
from unittest import mock

from test_gitradar import ROOT
from test_replay import load_replay
from test_replay_http import Handler

HARNESS = str(ROOT / "scripts" / "gitradar-replay.py")
LOGIN = "test-login-value-98765"
COOKIE = "SESSION-VALUE-12345"

SAMPLE = r'''
import datetime, json, os, socket, subprocess, sys, time, urllib.error, urllib.request, uuid

base, flags = sys.argv[1], sys.argv[2:]
stamp = lambda: datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def get(path):
    request = urllib.request.Request(base + path)
    request.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            return resp.status, resp.read().decode(), resp.headers.get("ETag")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers.get("Retry-After")


if "--set-order" in flags:
    print("set order:", ",".join({f"repo-{i}/name" for i in range(40)}))
if "--hashseed" in flags:
    print("hash seed in the environment:", os.environ.get("PYTHONHASHSEED"))
if "--argv" in flags:
    print("argv", [os.path.basename(sys.argv[0])] + sys.argv[1:], "name", __name__, "file", os.path.basename(__file__))
if "--boom" in flags:
    raise RuntimeError("the sample program failed")
if "--exit-message" in flags:
    sys.exit("stopping with a message")
print("env token present:", bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")))
login = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
token = login.stdout.strip()
print("login ok:", login.returncode == 0)
t0 = time.monotonic()
print("start", stamp(), "run id", uuid.uuid4())
print(get("/ok"))
time.sleep(0.3)
print("after sleep", stamp())
if "--fewer" not in flags:
    print(get("/limited"))
if "--extra" in flags:
    print(get("/never-recorded"))
if "--raw" in flags:
    try:
        socket.create_connection((base.split("//")[1].split(":")[0], int(base.rsplit(":", 1)[1])), timeout=2).close()
        print("raw connection: connected")
    except OSError as e:
        print("raw connection: blocked:", e)
if "--resolve" in flags:
    try:
        socket.getaddrinfo("localhost", 80)
        print("name lookup: resolved")
    except OSError as e:
        print("name lookup: blocked:", e)
print("end", stamp(), "monotonic moved", round(time.monotonic() - t0, 3))
sys.exit(3)
'''


def fake_gh(folder, value=LOGIN):
    path = os.path.join(folder, "gh")
    with open(path, "w") as handle:
        handle.write(f'#!/bin/sh\nif [ "$1" = "auth" ] && [ "$2" = "token" ]; then echo "{value}"; exit 0; fi\nexit 1\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


class Workspace(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()
        self.folder = tempfile.mkdtemp(prefix="replay-cli-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.sample = os.path.join(self.folder, "sample_program.py")
        with open(self.sample, "w") as handle:
            handle.write(SAMPLE)
        fake_gh(self.folder)
        self.recording = os.path.join(self.folder, "recording")
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.base = f"http://127.0.0.1:{self.port}"  # the same address when recording and replaying: a recording is keyed by it

    @contextlib.contextmanager
    def server(self):
        httpd = HTTPServer(("127.0.0.1", self.port), Handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield self.base
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)

    def env(self, with_gh=True, **extra):
        env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN")}
        env["no_proxy"] = env["NO_PROXY"] = "127.0.0.1,localhost"
        if with_gh:
            env["PATH"] = self.folder + os.pathsep + env.get("PATH", "")
        env.update(extra)
        return env

    def run_harness(self, *args, env=None):
        return subprocess.run([sys.executable, HARNESS, *args], capture_output=True, text=True, env=env or self.env(), timeout=60, cwd=self.folder)

    def record(self, base, *flags, folder=None):
        return self.run_harness("record", "--into", folder or self.recording, "--", self.sample, base, *flags)

    def replay(self, *flags, source=None, into=None, env=None):
        args = ["replay", "--from", source or self.recording] + (["--into", into] if into else [])
        return self.run_harness(*args, "--", self.sample, self.base, *flags, env=env)

    def read_events(self, folder=None):
        return self.m.read_events(os.path.join(folder or self.recording, "events.jsonl"))

    def read_json(self, name, folder=None):
        with open(os.path.join(folder or self.recording, name)) as handle:
            return json.load(handle)


class RecordTests(Workspace):
    def test_record_runs_the_program_and_passes_its_exit_code_on(self):
        with self.server() as base:
            done = self.record(base)
        self.assertEqual(done.returncode, 3, done.stderr)
        self.assertIn("login ok: True", done.stdout)
        self.assertIn("(200, '{\"real\": true}', 'a')", done.stdout)
        self.assertIn("(429, '{\"message\": \"slow\"}', '30')", done.stdout)

    def test_the_recording_holds_the_calls_in_the_order_they_happened(self):
        with self.server() as base:
            self.record(base)
        events = self.read_events()
        self.assertEqual([e["t"] for e in events], ["login", "http", "sleep", "http"])
        self.assertEqual([e["url"].rsplit("/", 1)[1] for e in events if e["t"] == "http"], ["ok", "limited"])
        self.assertEqual([e["resp"].get("status") or e["resp"].get("code") for e in events if e["t"] == "http"], [200, 429])
        self.assertEqual([e["s"] for e in events if e["t"] == "sleep"], [0.3])

    def test_the_manifest_says_when_it_started_what_it_ran_and_what_it_cost(self):
        with self.server() as base:
            self.record(base)
        meta = self.read_json("meta.json")
        self.assertEqual(meta["format"], 1)
        self.assertEqual(meta["program"], "sample_program.py")
        self.assertEqual(meta["exit_code"], 3)
        self.assertEqual(meta["calls"], {"search": 0, "core": 0, "trending": 0, "other": 2, "total": 2})
        self.assertFalse(meta["env_token_present"])
        self.assertGreater(meta["masked"], 0)
        self.assertEqual(meta["python"], sys.version.split()[0])
        self.assertTrue(meta["clock_start"].endswith("+00:00"))

    def test_no_credential_is_in_any_file_of_the_recording(self):
        with self.server() as base:
            self.record(base)
        for name in os.listdir(self.recording):
            with self.subTest(file=name):
                text = open(os.path.join(self.recording, name)).read()
                self.assertNotIn(LOGIN, text)
                self.assertNotIn(COOKIE, text)

    def test_a_token_taken_from_the_environment_is_masked_too(self):
        with self.server() as base:
            done = self.run_harness("record", "--into", self.recording, "--", self.sample, base, env=self.env(GITHUB_TOKEN="env-token-value-55555"))
        self.assertEqual(done.returncode, 3, done.stderr)
        for name in os.listdir(self.recording):
            self.assertNotIn("env-token-value-55555", open(os.path.join(self.recording, name)).read())
        self.assertTrue(self.read_json("meta.json")["env_token_present"])

    def test_it_refuses_a_folder_that_already_has_things_in_it_and_changes_nothing(self):
        os.makedirs(self.recording)
        keep = os.path.join(self.recording, "keep.txt")
        open(keep, "w").write("precious")
        with self.server() as base:
            done = self.record(base)
        self.assertEqual(done.returncode, 2)
        self.assertIn("not empty", done.stderr)
        self.assertEqual(os.listdir(self.recording), ["keep.txt"])
        self.assertEqual(open(keep).read(), "precious")

    def test_a_program_that_crashes_still_leaves_its_recording_and_a_failure_code(self):
        with self.server() as base:
            done = self.record(base, "--boom")
        self.assertEqual(done.returncode, 1)
        self.assertIn("RuntimeError: the sample program failed", done.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.recording, "events.jsonl")))
        self.assertEqual(self.read_json("meta.json")["exit_code"], 1)

    def test_a_program_that_exits_with_a_message_prints_it_and_exits_1(self):
        with self.server() as base:
            done = self.record(base, "--exit-message")
        self.assertEqual(done.returncode, 1)
        self.assertIn("stopping with a message", done.stderr)

    def test_the_program_is_run_as_main_with_its_own_arguments_and_file_name(self):
        with self.server() as base:
            done = self.record(base, "--argv", "--fewer")
        self.assertIn(f"argv ['sample_program.py', '{base}', '--argv', '--fewer'] name __main__ file sample_program.py", done.stdout)

    def test_a_summary_goes_to_stderr_with_the_call_counts_and_the_folder(self):
        with self.server() as base:
            done = self.record(base)
        self.assertIn("RECORDED:", done.stderr)
        self.assertIn("2 calls", done.stderr)
        self.assertIn("exit code 3", done.stderr)
        self.assertNotIn(LOGIN, done.stderr)

    def test_it_refuses_to_keep_a_recording_that_has_a_credential_in_it(self):
        """If a credential ever got through, the whole recording is removed rather than kept."""
        leaky = lambda path, events: open(path, "w").write(json.dumps(events) + f"\nleak {LOGIN}\n")
        with self.server() as base, mock.patch.object(self.m, "write_events", leaky), \
                mock.patch.dict(os.environ, self.env(), clear=True), mock.patch.object(sys, "stderr", new_callable=__import__("io").StringIO) as err, \
                mock.patch.object(sys, "stdout", new_callable=__import__("io").StringIO):
            code = self.m.main(["record", "--into", self.recording, "--", self.sample, base])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.recording), "the unsafe recording was removed")
        self.assertIn("credential", err.getvalue())
        self.assertNotIn(LOGIN, err.getvalue())


class ReplayTests(Workspace):
    def made(self, *flags):
        """Record once, with the server up, then return the recording run's own output."""
        with self.server() as base:
            return self.record(base, *flags)

    def test_a_replay_prints_exactly_what_the_recorded_run_printed_with_no_server_and_no_login(self):
        live = self.made()
        again = self.replay(env=self.env(with_gh=False))
        self.assertEqual(again.stdout, live.stdout)
        self.assertEqual(again.stderr.split("REPLAYED:")[0], live.stderr.split("RECORDED:")[0], "the program's own stderr is the same")
        self.assertIn("REPLAYED: 2 calls, program exit code 3, nothing missing and nothing unused", again.stderr)
        self.assertEqual(again.returncode, 3, again.stderr)
        self.assertIn("login ok: True", again.stdout)

    def test_two_replays_are_identical_to_each_other(self):
        self.made()
        first, second = self.replay(), self.replay()
        self.assertEqual((first.stdout, first.stderr, first.returncode), (second.stdout, second.stderr, second.returncode))
        self.assertTrue(first.stdout)

    def test_the_clock_the_program_sees_is_the_recorded_one_to_the_microsecond(self):
        live = self.made()
        again = self.replay()
        start = lambda out: [l for l in out.split("\n") if l.startswith("start ")][0].split(" run id")[0]
        self.assertEqual(start(again.stdout), start(live.stdout))
        self.assertEqual([l for l in again.stdout.split("\n") if l.startswith("end ")], [l for l in live.stdout.split("\n") if l.startswith("end ")])

    def test_a_replay_does_not_depend_on_the_machines_own_login_or_zone(self):
        self.made()
        plain = self.replay()
        odd = self.replay(env=self.env(GITHUB_TOKEN="a-different-machines-token-1", GH_TOKEN="another-token-value-22", TZ="Asia/Tokyo"))
        self.assertEqual((plain.returncode, odd.returncode), (3, 3), plain.stderr + odd.stderr)
        self.assertIn("login ok: True", plain.stdout)
        self.assertEqual(plain.stdout, odd.stdout)

    def test_a_replay_that_recorded_an_environment_token_gives_the_program_one(self):
        with self.server() as base:
            live = self.run_harness("record", "--into", self.recording, "--", self.sample, base, env=self.env(GITHUB_TOKEN="env-token-value-55555"))
        done = self.replay(env=self.env(with_gh=False))
        self.assertIn("env token present: True", live.stdout)
        self.assertEqual(done.stdout, live.stdout)
        self.assertEqual(done.returncode, 3, done.stderr)

    def test_a_replay_of_a_run_that_had_no_environment_token_removes_the_machines_own(self):
        live = self.made()
        done = self.replay(env=self.env(GITHUB_TOKEN="a-different-machines-token-1"))
        self.assertIn("env token present: False", live.stdout)
        self.assertEqual(done.stdout, live.stdout)

    def test_a_login_that_failed_when_recording_fails_again_in_the_replay(self):
        with open(os.path.join(self.folder, "gh"), "w") as handle:
            handle.write("#!/bin/sh\nexit 4\n")  # not logged in
        with self.server() as base:
            live = self.record(base)
        self.assertIn("login ok: False", live.stdout)
        self.assertEqual([e["returncode"] for e in self.read_events() if e["t"] == "login"], [4])
        again = self.replay(env=self.env(with_gh=False))
        self.assertEqual(again.stdout, live.stdout)
        self.assertEqual(again.returncode, 3, again.stderr)

    def test_the_result_file_says_the_replay_was_faithful(self):
        self.made()
        out = os.path.join(self.folder, "replayed")
        done = self.replay(into=out)
        self.assertEqual(done.returncode, 3)
        result = self.read_json("replay-result.json", out)
        self.assertEqual((result["program_exit"], result["misses"], result["unused"]), (3, [], []))
        self.assertEqual(result["recording"], os.path.abspath(self.recording))
        replayed = self.m.read_events(os.path.join(out, "events.jsonl"))
        self.assertEqual(self.m.comparable(replayed), self.m.comparable(self.read_events()), "the replayed run did exactly the recorded calls")
        self.assertTrue(all("resp" not in e for e in replayed), "a replay has no answers of its own to log")

    def test_a_request_the_recording_does_not_have_fails_the_replay_with_code_97(self):
        self.made()
        out = os.path.join(self.folder, "replayed")
        done = self.replay("--extra", into=out)
        self.assertEqual(done.returncode, 97, done.stderr)
        self.assertIn("never-recorded", done.stderr)
        result = self.read_json("replay-result.json", out)
        self.assertEqual(len(result["misses"]), 1)
        self.assertEqual(result["program_exit"], 1, "this sample does not catch a network failure, so it crashes: its own code is kept in the result")
        self.assertIn("no recorded answer", done.stderr)

    def test_a_recorded_answer_the_program_never_asked_for_fails_the_replay_with_code_98(self):
        self.made()
        out = os.path.join(self.folder, "replayed")
        done = self.replay("--fewer", into=out)
        self.assertEqual(done.returncode, 98, done.stderr)
        self.assertIn("limited", done.stderr)
        self.assertEqual(len(self.read_json("replay-result.json", out)["unused"]), 1)

    def test_the_network_is_blocked_during_a_replay_even_if_a_server_is_up(self):
        self.made()
        with self.server() as base:  # a server really is listening at the recorded address
            done = self.run_harness("replay", "--from", self.recording, "--", self.sample, base, "--raw")
        self.assertIn("raw connection: blocked", done.stdout)
        self.assertIn("replay", done.stdout)

    def test_the_replay_of_a_missing_or_unreadable_recording_stops_with_a_clear_message(self):
        done = self.run_harness("replay", "--from", os.path.join(self.folder, "nothing-here"), "--", self.sample, "x")
        self.assertEqual(done.returncode, 2)
        self.assertIn("no recording", done.stderr)

    def test_the_program_crashing_in_a_replay_is_the_same_failure_as_when_recording(self):
        self.made("--boom")
        done = self.replay("--boom")
        self.assertEqual(done.returncode, 1)
        self.assertIn("RuntimeError: the sample program failed", done.stderr)

    def test_a_replay_never_resolves_a_name_even_one_the_recording_resolved(self):
        """Name lookups are blocked in a replay by the guard itself, not only by the offline namespace."""
        with self.server() as base:
            live = self.record(base, "--resolve")
        self.assertIn("name lookup: resolved", live.stdout, "the recorded run must have looked the name up for real")
        again = self.replay("--resolve")
        self.assertEqual(again.returncode, 3, again.stderr)
        self.assertIn("name lookup: blocked: replay: network access is blocked while replaying", again.stdout)
        self.assertNotIn("name lookup: resolved", again.stdout)

    def test_a_replay_leaves_the_environment_it_found_untouched(self):
        self.made()
        before = dict(os.environ)
        with mock.patch.dict(os.environ, self.env(GITHUB_TOKEN="x-token-value-1234"), clear=True), \
                mock.patch.object(sys, "stdout", new_callable=__import__("io").StringIO), mock.patch.object(sys, "stderr", new_callable=__import__("io").StringIO):
            snapshot = dict(os.environ)
            with mock.patch.object(self.m, "network_interfaces", return_value=["lo"]):  # this call is in-process: say it is isolated
                self.m.main(["replay", "--from", self.recording, "--", self.sample, self.base])
            self.assertEqual(dict(os.environ), snapshot)
        self.assertEqual(dict(os.environ), before)


class ComparableTests(unittest.TestCase):
    def test_only_what_the_program_did_is_kept_not_what_it_was_answered(self):
        m = load_replay()
        http = {"t": "http", "n": 1, "method": "GET", "url": "u", "timeout": 5, "key": "k", "req": {"headers": {}, "body": None},
                "resp": {"kind": "response"}, "dt": 0.5}
        self.assertEqual(m.comparable([http, {"t": "sleep", "s": 1.0}, {"t": "login", "returncode": 0}]),
                         [{"t": "http", "n": 1, "method": "GET", "url": "u", "timeout": 5, "key": "k", "req": {"headers": {}, "body": None}},
                          {"t": "sleep", "s": 1.0}, {"t": "login", "returncode": 0}])


class HashSeedTests(Workspace):
    """A program that writes a set in iteration order writes it differently on each run, because Python
    randomises string hashing. The production radar does exactly that with its cache file. A replay that
    changed with the caller's seed could never be repeated, so record and replay both pin the seed."""

    def with_seed(self, seed):
        return self.env(PYTHONHASHSEED=str(seed))

    def order_line(self, out):
        return [line for line in out.split("\n") if line.startswith("set order:")][0]

    def test_the_seed_is_pinned_to_zero_for_the_program_in_both_commands(self):
        with self.server() as base:
            live = self.run_harness("record", "--into", self.recording, "--", self.sample, base, "--hashseed", env=self.with_seed(321))
        again = self.run_harness("replay", "--from", self.recording, "--", self.sample, self.base, "--hashseed", env=self.with_seed(654))
        self.assertIn("hash seed in the environment: 0", live.stdout)
        self.assertIn("hash seed in the environment: 0", again.stdout)

    def test_the_order_a_set_comes_out_in_is_the_same_live_and_in_every_replay_whatever_the_callers_seed(self):
        with self.server() as base:
            live = self.run_harness("record", "--into", self.recording, "--", self.sample, base, "--set-order", env=self.with_seed(111))
        first = self.run_harness("replay", "--from", self.recording, "--", self.sample, self.base, "--set-order", env=self.with_seed(222))
        second = self.run_harness("replay", "--from", self.recording, "--", self.sample, self.base, "--set-order", env=self.with_seed(333))
        self.assertEqual(self.order_line(first.stdout), self.order_line(second.stdout))
        self.assertEqual(self.order_line(live.stdout), self.order_line(first.stdout))

    def test_check_does_not_restart_itself_and_main_can_still_be_called_from_other_code(self):
        self.record_one()
        env = {k: v for k, v in os.environ.items() if k != "PYTHONHASHSEED"}
        # the situation that matters: the process was started as a record or replay command, with no seed set
        with mock.patch.object(sys, "argv", ["gitradar-replay.py", "replay", "--from", "x"]), mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(os, "execv", side_effect=AssertionError("restarted")), \
                mock.patch.object(sys, "stdout", new_callable=__import__("io").StringIO):
            self.assertEqual(self.m.main(["check", self.recording]), 0)
            self.assertNotIn("PYTHONHASHSEED", os.environ)

    def test_the_restart_happens_once_and_only_for_a_command_run_as_a_script(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONHASHSEED"}
        calls = []
        with mock.patch.object(os, "execv", lambda exe, args: calls.append((exe, args))), mock.patch.dict(os.environ, env, clear=True):
            for argv, expected in ((["x", "record"], 1), (["x", "replay"], 1), (["x", "check"], 0), (["x"], 0)):
                calls.clear()
                with mock.patch.object(sys, "argv", argv):
                    self.m.pin_hash_seed()
                self.assertEqual(len(calls), expected, argv)
                if expected:
                    self.assertEqual(os.environ.get("PYTHONHASHSEED"), "0", "the restart must set the seed it checks for, or it restarts forever")
                    self.assertEqual(calls[0][1][-len(argv):], argv, "the restart repeats the same command line")
                os.environ.pop("PYTHONHASHSEED", None)
            os.environ["PYTHONHASHSEED"] = "0"
            calls.clear()
            with mock.patch.object(sys, "argv", ["x", "record"]):
                self.m.pin_hash_seed()
            self.assertEqual(calls, [], "already pinned: no second restart, so no loop")

    def record_one(self):
        with self.server() as base:
            self.record(base)


class NetworkGuardTests(unittest.TestCase):
    """The guard blocks every way out with one message. The names used here resolve when the guard is
    absent: an unresolvable name would raise OSError either way and could not tell the guard from DNS."""

    def setUp(self):
        self.m = load_replay()

    def test_connections_and_name_lookups_are_refused_while_it_is_on(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        client = socket.socket()
        self.addCleanup(client.close)
        with self.m.NetworkGuard():
            for call in (lambda: socket.create_connection(("127.0.0.1", port), timeout=1),
                         lambda: socket.getaddrinfo("localhost", 80),
                         lambda: client.connect(("127.0.0.1", port)),
                         lambda: client.connect_ex(("127.0.0.1", port))):
                with self.assertRaises(OSError) as raised:
                    call()
                self.assertIn("network access is blocked while replaying", str(raised.exception))

    def test_each_of_the_four_ways_out_is_replaced_while_the_guard_is_on(self):
        """create_connection calls getaddrinfo itself, so it stays blocked even without its own hook;
        a behaviour test cannot tell the difference. The guard's rule is stronger than that: each of
        the four ways out is replaced, so the removal of any one of them is visible here."""
        saved = (socket.getaddrinfo, socket.create_connection, socket.socket.connect, socket.socket.connect_ex)
        with self.m.NetworkGuard():
            current = (socket.getaddrinfo, socket.create_connection, socket.socket.connect, socket.socket.connect_ex)
            for name, before, now in zip(("getaddrinfo", "create_connection", "connect", "connect_ex"), saved, current):
                self.assertIsNot(now, before, f"the guard left {name} as it found it")

    def test_everything_works_again_afterwards_even_after_an_error(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        with self.assertRaises(RuntimeError):
            with self.m.NetworkGuard():
                raise RuntimeError("boom")
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


class ScanForGivenValuesTests(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()
        self.folder = tempfile.mkdtemp(prefix="replay-clean-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_it_finds_a_value_in_any_file_including_nested_ones(self):
        os.makedirs(os.path.join(self.folder, "deep", "er"))
        open(os.path.join(self.folder, "a.json"), "w").write("clean")
        open(os.path.join(self.folder, "deep", "er", "b.txt"), "w").write(f"x {LOGIN} y {LOGIN}")
        self.assertEqual(self.m.scan_for_credentials(self.folder, [LOGIN]), [(os.path.join("deep", "er", "b.txt"), self.m.GIVEN_LABEL, 2)])

    def test_it_finds_a_value_in_a_file_that_is_not_text(self):
        open(os.path.join(self.folder, "blob"), "wb").write(b"\xff\xfe" + LOGIN.encode() + b"\x00")
        self.assertEqual(self.m.scan_for_credentials(self.folder, [LOGIN]), [("blob", self.m.GIVEN_LABEL, 1)])

    def test_a_clean_folder_and_empty_secrets_report_nothing(self):
        open(os.path.join(self.folder, "a.json"), "w").write("clean")
        self.assertEqual(self.m.scan_for_credentials(self.folder, [LOGIN]), [])
        self.assertEqual(self.m.scan_for_credentials(self.folder, []), [])
        self.assertEqual(self.m.scan_for_credentials(self.folder, [""]), [])


class CheckTests(Workspace):
    def made(self):
        with self.server() as base:
            self.record(base)

    def check(self, **env):
        return self.run_harness("check", self.recording, env=self.env(**env))

    def edit_events(self, change):
        path = os.path.join(self.recording, "events.jsonl")
        events = self.m.read_events(path)
        change(events)
        self.m.write_events(path, events)

    def test_a_good_recording_passes_and_says_what_it_holds(self):
        self.made()
        done = self.check()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("OK", done.stdout)
        self.assertIn("2 http", done.stdout)

    def test_a_missing_manifest_or_events_file_is_reported(self):
        self.made()
        os.remove(os.path.join(self.recording, "meta.json"))
        done = self.check()
        self.assertEqual(done.returncode, 1)
        self.assertIn("meta.json", done.stdout)

    def test_a_key_that_does_not_match_its_request_is_reported(self):
        self.made()
        self.edit_events(lambda events: events[1].__setitem__("key", "GET https://elsewhere.test/ -"))
        done = self.check()
        self.assertEqual(done.returncode, 1)
        self.assertIn("key", done.stdout)

    def test_calls_that_are_out_of_order_or_missing_are_reported(self):
        self.made()
        self.edit_events(lambda events: events.pop(1))  # the first http call: the second now stands where the first should
        done = self.check()
        self.assertEqual(done.returncode, 1)
        self.assertIn("numbering", done.stdout)

    def test_a_credential_shaped_value_left_in_the_recording_is_reported_without_printing_it(self):
        self.made()
        leaked = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
        self.edit_events(lambda events: events[1]["req"]["headers"].__setitem__("x-note", f"see {leaked}"))
        done = self.check()
        self.assertEqual(done.returncode, 1)
        self.assertIn("credential-shaped", done.stdout)
        self.assertNotIn(leaked, done.stdout + done.stderr)

    def test_ordinary_words_that_end_in_sk_are_not_mistaken_for_a_key(self):
        """Repository names and descriptions are full of 'risk-', 'task-' and 'kiosk-' followed by more words."""
        self.made()
        words = "risk-management-for-trading-agents kiosk-display-manager-for-retail-stores task-orchestrator-for-agents-and-tools"
        self.edit_events(lambda events: events[1]["resp"].__setitem__("body", json.dumps({"items": [{"name": words}]})))
        done = self.check()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_stand_alone_value_shaped_like_an_api_key_is_still_reported(self):
        self.made()
        shapes = {
            "an API key": "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0K1l2",
            "a GitHub token": "gh" + "o_" + "A1b2C3d4E5f6G7h8I9j0K1l2",
            "a chat token": "xo" + "xb-" + "1234567890-abcdefghij",
        }
        for label, value in shapes.items():
            with self.subTest(shape=label):
                for where in ('"%s"', "key=%s&x=1", "Authorization: %s"):
                    self.edit_events(lambda events, w=where, v=value: events[1]["resp"].__setitem__("body", w % v))
                    done = self.check()
                    self.assertEqual(done.returncode, 1, (where, done.stdout))
                    self.assertIn(label, done.stdout)
                    self.assertNotIn(value, done.stdout + done.stderr)

    def test_an_unmasked_authorization_header_is_reported(self):
        self.made()
        self.edit_events(lambda events: events[1]["req"]["headers"].__setitem__("authorization", "Bearer " + "abcdefghij" + "klmnopqrstu"))
        done = self.check()
        self.assertEqual(done.returncode, 1)
        self.assertIn("authorization", done.stdout.lower())

    def test_a_value_from_this_machines_environment_found_in_the_recording_is_reported_by_name_only(self):
        self.made()
        self.edit_events(lambda events: events[1]["req"]["headers"].__setitem__("x-note", "my-private-value-31337"))
        done = self.check(MY_SERVICE_TOKEN="my-private-value-31337")
        self.assertEqual(done.returncode, 1)
        self.assertIn("MY_SERVICE_TOKEN", done.stdout)
        self.assertNotIn("my-private-value-31337", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
