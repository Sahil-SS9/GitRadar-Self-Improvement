"""The replay harness, round 2 (R2-3): a replay is offline because the runner makes it so.

The Python hooks block the program's own sockets, but a child process the program starts has no hooks.
So `replay` now runs inside a network namespace of its own (`unshare --map-current-user --net`): the program
and everything it starts see no network at all. If such a namespace cannot be set up, the replay is refused
with one line and a non-zero exit; it never falls back to the hooks alone.

Not `unshare -r`: that makes the program "root" of the namespace, which changes how file permissions behave.
"""

import contextlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from test_replay import load_replay
from test_replay_cli import HARNESS, Workspace

# A program that starts a CHILD process (no hooks in it) and has it try to reach a server on this machine.
REACH_OUT = r'''
import os, subprocess, sys

host, port, marker = sys.argv[1], sys.argv[2], sys.argv[3]
open(marker, "w").close()
CHILD = """
import os, sys, urllib.request
try:
    with urllib.request.urlopen("http://%s:%s/from-the-child" % (sys.argv[1], sys.argv[2]), timeout=4) as r:
        print("REACHED", r.status)
except Exception as e:
    print("BLOCKED", type(e).__name__)
names = [l.split(":")[0].strip() for l in open("/proc/net/dev").read().splitlines()[2:]]
print("INTERFACES", ",".join(sorted(names)))
print("UID", os.getuid())
"""
out = subprocess.run([sys.executable, "-c", CHILD, host, port], capture_output=True, text=True, timeout=30)
sys.stdout.write(out.stdout)
sys.exit(0)
'''


class CountingHandler(BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):
        CountingHandler.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        pass


class Offline(Workspace):
    def setUp(self):
        super().setUp()
        self.reach = os.path.join(self.folder, "reach_out.py")
        with open(self.reach, "w") as handle:
            handle.write(REACH_OUT)
        self.marker = os.path.join(self.folder, "program-ran")
        CountingHandler.hits = []

    @contextlib.contextmanager
    def host_server(self):
        httpd = HTTPServer(("127.0.0.1", self.port), CountingHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)

    def args(self):
        return (self.reach, "127.0.0.1", str(self.port), self.marker)

    def make_recording(self):
        with self.host_server():
            done = self.run_harness("record", "--into", self.recording, "--", *self.args())
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        os.remove(self.marker)
        CountingHandler.hits = []

    def replay_reach(self, env=None):
        return self.run_harness("replay", "--from", self.recording, "--", *self.args(), env=env)

    def tool_folder(self, name, script):
        folder = os.path.join(self.folder, "tools-" + name)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "unshare")
        with open(path, "w") as handle:
            handle.write(script)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return folder

    def only(self, folder):
        """An environment whose PATH is just this folder: the harness is started by its full path."""
        return self.env(with_gh=False, PATH=folder)

    def skip_when_this_machine_is_already_offline(self, why):
        """A machine whose only network device is loopback is already offline: the harness sees that and never reaches
        the steps these tests are about. The same decisions are tested with made-up device lists further down."""
        names = self.m.network_interfaces()
        if names is None or set(names) <= {"lo"}:
            self.skipTest(f"this machine has no network device besides loopback, so {why}")


class ReplayHasNoNetwork(Offline):
    def test_a_child_process_cannot_reach_a_server_outside_the_namespace(self):
        self.skip_when_this_machine_is_already_offline("the program is offline already, and the test's own server on loopback is in the same namespace")
        self.make_recording()
        with self.host_server():
            done = self.replay_reach()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("BLOCKED", done.stdout)
        self.assertNotIn("REACHED", done.stdout)
        self.assertEqual(CountingHandler.hits, [], "the server on this machine must see no request from a replay")

    def test_inside_the_namespace_there_is_no_network_device_but_loopback(self):
        self.make_recording()
        done = self.replay_reach()
        interfaces = [line for line in done.stdout.splitlines() if line.startswith("INTERFACES")]
        self.assertEqual(interfaces, ["INTERFACES lo"], done.stdout + done.stderr)

    def test_the_program_runs_as_the_same_user_so_file_permissions_behave_normally(self):
        self.make_recording()
        done = self.replay_reach()
        self.assertIn(f"UID {os.getuid()}", done.stdout.splitlines(), done.stdout + done.stderr)
        self.assertNotIn("UID 0", done.stdout.splitlines())

    def test_the_replay_result_is_the_same_as_before(self):
        self.make_recording()
        done = self.replay_reach()
        self.assertEqual(done.returncode, 0)
        self.assertIn("REPLAYED:", done.stderr)

    def test_the_environment_the_program_sees_does_not_carry_the_runners_own_marks(self):
        self.make_recording()
        env_program = os.path.join(self.folder, "env_program.py")
        with open(env_program, "w") as handle:
            handle.write("import os, sys\nprint(sorted(k for k in os.environ if k.startswith('GITRADAR')))\n")
        done = self.run_harness("replay", "--from", self.recording, "--", env_program)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.strip(), "[]")

    def test_record_is_not_put_in_a_namespace_because_it_has_to_reach_the_real_network(self):
        with self.host_server():
            done = self.run_harness("record", "--into", self.recording, "--", *self.args())
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(CountingHandler.hits, ["/from-the-child"], "a recording run still reaches the server")


class ReplayRefusesWithoutIsolation(Offline):
    REFUSED_LINE = "REPLAY: REFUSED"

    def assert_refused(self, done, reason=None):
        """One line, exit 2, nothing run. The reason is the part an operator acts on, so it is pinned too."""
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        lines = [line for line in done.stderr.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, f"one line, not a trace: {done.stderr!r}")
        self.assertTrue(lines[0].startswith(self.REFUSED_LINE), lines[0])
        if reason:
            self.assertIn(reason, lines[0])
        self.assertFalse(os.path.exists(self.marker), "the program must never have started")
        self.assertEqual(done.stdout, "")

    def test_without_the_unshare_tool_it_is_refused(self):
        self.skip_when_this_machine_is_already_offline("a replay never looks for the unshare tool")
        self.make_recording()
        empty = os.path.join(self.folder, "empty-path")
        os.makedirs(empty)
        self.assert_refused(self.replay_reach(env=self.only(empty)), "the unshare tool was not found")

    def test_when_unshare_cannot_set_the_namespace_up_it_is_refused(self):
        self.skip_when_this_machine_is_already_offline("a replay never tries to set a namespace up")
        self.make_recording()
        folder = self.tool_folder("fails", '#!/bin/sh\necho "unshare: unshare failed: Operation not permitted" >&2\nexit 1\n')
        self.assert_refused(self.replay_reach(env=self.only(folder)), "could not be set up")

    def test_the_restart_mark_is_never_taken_as_proof_that_the_restart_worked(self):
        """If the process was restarted once and is still not isolated, it stops; it does not restart again or run anyway."""
        if self.m.network_interfaces() in (None, ["lo"]):
            self.skipTest("this machine has no network device besides loopback")
        self.make_recording()
        env = self.env(with_gh=False)
        env["GITRADAR_REPLAY_REEXEC"] = "1"
        self.assert_refused(self.replay_reach(env=env), "did not take effect")

    def test_when_unshare_runs_but_the_namespace_is_not_there_it_is_refused(self):
        if self.m.network_interfaces() in (None, ["lo"]):
            self.skipTest("this machine has no network device besides loopback, so a stand-in that does nothing is still offline here")
        self.make_recording()
        # a stand-in that "succeeds" and just runs the command: the probe passes, nothing is isolated
        folder = self.tool_folder("passes", '#!/bin/sh\nwhile [ "${1#--}" != "$1" ]; do shift; done\nexec "$@"\n')
        self.assert_refused(self.replay_reach(env=self.only(folder)), "did not take effect")

    def test_a_replay_started_inside_this_process_is_refused_too_when_the_machine_is_not_isolated(self):
        self.make_recording()
        with mock.patch.object(self.m, "network_interfaces", return_value=["lo", "eth0"]), \
                mock.patch.object(sys, "stderr", new_callable=__import__("io").StringIO) as err:
            code = self.m.main(["replay", "--from", self.recording, "--", *self.args()])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith(self.REFUSED_LINE), err.getvalue())
        self.assertFalse(os.path.exists(self.marker))

    def test_an_unreadable_device_list_is_not_taken_as_isolated(self):
        self.make_recording()
        with mock.patch.object(self.m, "network_interfaces", return_value=None), \
                mock.patch.object(sys, "stderr", new_callable=__import__("io").StringIO):
            code = self.m.main(["replay", "--from", self.recording, "--", *self.args()])
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.marker))

    def test_inside_a_namespace_that_has_only_loopback_it_just_runs(self):
        self.make_recording()
        with mock.patch.object(self.m, "network_interfaces", return_value=["lo"]), \
                mock.patch.object(sys, "stdout", new_callable=__import__("io").StringIO), \
                mock.patch.object(sys, "stderr", new_callable=__import__("io").StringIO):
            code = self.m.main(["replay", "--from", self.recording, "--", *self.args()])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(self.marker))


class TheRestartDecisionNeedsNoRealNetworkDevice(unittest.TestCase):
    """What enter_offline_namespace() decides, given a made-up list of network devices, a made-up unshare tool and a
    made-up environment. These run the same on a machine with several devices and on one with only loopback."""

    ARGV = ["gitradar-replay.py", "replay", "--from", "somewhere", "--", "program.py"]

    def setUp(self):
        self.m = load_replay()
        self.folder = tempfile.mkdtemp(prefix="replay-restart-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def path_with(self, name, script=None):
        """A PATH made of one folder: empty, or holding an `unshare` that is this script."""
        folder = os.path.join(self.folder, name)
        os.makedirs(folder)
        if script is not None:
            tool = os.path.join(folder, "unshare")
            with open(tool, "w") as handle:
                handle.write(script)
            os.chmod(tool, os.stat(tool).st_mode | stat.S_IXUSR)
        return folder

    def decide(self, devices, path, argv=None, mark=False):
        """(what it exited with or None, what it wrote to stderr, the os.execve calls it made)."""
        restarts, err, code = [], io.StringIO(), None
        with mock.patch.dict(os.environ, {"PATH": path}), mock.patch.object(sys, "argv", argv or self.ARGV), \
                mock.patch.object(self.m, "network_interfaces", return_value=devices), \
                mock.patch.object(self.m.os, "execve", side_effect=lambda *a: restarts.append(a)), \
                contextlib.redirect_stderr(err):
            os.environ.pop(self.m.REEXEC_MARK, None)
            if mark:
                os.environ[self.m.REEXEC_MARK] = "1"
            try:
                self.m.enter_offline_namespace()
            except SystemExit as stop:
                code = stop.code
        return code, err.getvalue(), restarts

    def assert_refused(self, outcome, reason):
        code, err, restarts = outcome
        self.assertEqual(code, 2, outcome)
        lines = [line for line in err.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, f"one line, not a trace: {err!r}")
        self.assertTrue(lines[0].startswith("REPLAY: REFUSED"), lines[0])
        self.assertIn(reason, lines[0])
        self.assertEqual(restarts, [], "a refused replay is never restarted")

    def test_without_the_unshare_tool_it_is_refused(self):
        self.assert_refused(self.decide(["eth0", "lo"], self.path_with("none")), "the unshare tool was not found")

    def test_when_unshare_cannot_set_the_namespace_up_it_is_refused(self):
        tool = self.path_with("fails", '#!/bin/sh\necho "unshare: unshare failed: Operation not permitted" >&2\nexit 1\n')
        self.assert_refused(self.decide(["eth0", "lo"], tool), "could not be set up")

    def test_a_restart_that_left_the_network_in_place_is_refused_and_not_restarted_again(self):
        tool = self.path_with("works", "#!/bin/sh\nexit 0\n")
        self.assert_refused(self.decide(["eth0", "lo"], tool, mark=True), "did not take effect")

    def test_an_unreadable_device_list_is_not_taken_as_offline(self):
        self.assert_refused(self.decide(None, self.path_with("none")), "the unshare tool was not found")

    def test_when_unshare_works_the_process_is_restarted_inside_it_once(self):
        tool = self.path_with("works", "#!/bin/sh\nexit 0\n")
        code, err, restarts = self.decide(["eth0", "lo"], tool)
        self.assertIsNone(code)
        self.assertEqual(err, "")
        self.assertEqual(len(restarts), 1)
        path, argv, env = restarts[0]
        self.assertEqual(path, os.path.join(tool, "unshare"))
        self.assertEqual(argv, [path, "--map-current-user", "--net", sys.executable, *self.ARGV])
        self.assertEqual(env[self.m.REEXEC_MARK], "1")

    def test_a_machine_that_is_offline_already_is_not_restarted_and_no_tool_is_needed(self):
        for devices in (["lo"], []):
            with self.subTest(devices=devices):
                code, err, restarts = self.decide(devices, self.path_with("none-" + str(len(devices))))
                self.assertEqual((code, err, restarts), (None, "", []))

    def test_only_a_replay_is_looked_at(self):
        for command in ("record", "check"):
            with self.subTest(command=command):
                outcome = self.decide(["eth0", "lo"], self.path_with("none-" + command), argv=["gitradar-replay.py", command, "x"])
                self.assertEqual(outcome, (None, "", []))


# Runs the real harness file as a command, but in a process that sees a made-up list of network devices. A
# machine with several devices and a machine with only loopback then behave the same in these tests.
DRIVER = r'''
import builtins, io, runpy, sys

harness, devices = sys.argv[1], sys.argv[2].split(",")
real_open = builtins.open


def fake_open(path, *args, **kwargs):
    if path == "/proc/net/dev":
        return io.StringIO("Inter-|   Receive\n face |bytes\n" + "".join(f"{name}: 0 0\n" for name in devices))
    return real_open(path, *args, **kwargs)


builtins.open = fake_open
sys.argv = [harness, *sys.argv[3:]]
runpy.run_path(harness, run_name="__main__")
'''

# An unshare that only writes down how it was called (and whether the restart mark was set), then succeeds.
LOGGING_UNSHARE = '#!/bin/sh\necho "mark=${GITRADAR_REPLAY_REEXEC:-unset} $*" >> "$UNSHARE_LOG"\n'
NOISY_FAILING_UNSHARE = '#!/bin/sh\necho "noise-on-stdout"\necho "noise-on-stderr" >&2\nexit 1\n'


class TheCommandActsTheSameOnAnyMachine(Offline):
    """N4: the file run as a command, the way a person runs it, with the device list made up. These are what a
    machine that is already offline (loopback only) cannot show for itself."""

    def setUp(self):
        super().setUp()
        self.driver = os.path.join(self.folder, "driver.py")
        with open(self.driver, "w") as handle:
            handle.write(DRIVER)
        self.log = os.path.join(self.folder, "unshare.log")

    def as_a_command(self, devices, tool, *args, mark=False):
        env = self.env(with_gh=False, PATH=self.tool_folder("fake", tool), PYTHONHASHSEED="0", UNSHARE_LOG=self.log)
        env.pop(self.m.REEXEC_MARK, None)
        if mark:
            env[self.m.REEXEC_MARK] = "1"
        return subprocess.run([sys.executable, self.driver, HARNESS, ",".join(devices), *args], capture_output=True, text=True, env=env,
                              timeout=60, cwd=self.folder)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as handle:
            return handle.read().splitlines()

    def test_a_replay_on_a_machine_with_a_network_device_is_probed_then_restarted_inside_unshare(self):
        done = self.as_a_command(["eth0", "lo"], LOGGING_UNSHARE + "exit 0\n", "replay")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.calls(), [
            f"mark=unset --map-current-user --net {sys.executable} -c pass",
            f"mark=1 --map-current-user --net {sys.executable} {HARNESS} replay",
        ])

    def test_a_machine_with_only_loopback_is_not_restarted_and_needs_no_tool(self):
        done = self.as_a_command(["lo"], LOGGING_UNSHARE + "exit 0\n", "replay")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)  # no program given: the usage line, not a refusal
        self.assertNotIn("REFUSED", done.stderr)
        self.assertEqual(self.calls(), [])

    def test_only_a_replay_is_ever_restarted(self):
        for command in (["record"], ["check", os.path.join(self.folder, "nothing-here")], ["unknown-command"]):
            with self.subTest(command=command):
                self.as_a_command(["eth0", "lo"], LOGGING_UNSHARE + "exit 0\n", *command)
                self.assertEqual(self.calls(), [])

    def test_when_unshare_fails_only_the_one_refusal_line_is_shown(self):
        done = self.as_a_command(["eth0", "lo"], NOISY_FAILING_UNSHARE, "replay")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(done.stdout, "")
        lines = [line for line in done.stderr.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, done.stderr)
        self.assertTrue(lines[0].startswith("REPLAY: REFUSED"), lines[0])
        self.assertNotIn("noise", done.stdout + done.stderr, "what the failing tool printed is not shown")

    def test_the_restart_mark_is_gone_before_the_program_runs_even_when_the_machine_is_already_offline(self):
        self.make_recording()
        env_program = os.path.join(self.folder, "env_program.py")
        with open(env_program, "w") as handle:
            handle.write("import os\nprint(sorted(k for k in os.environ if k.startswith('GITRADAR')))\n")
        done = self.as_a_command(["lo"], LOGGING_UNSHARE + "exit 0\n", "replay", "--from", self.recording, "--", env_program, mark=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.strip(), "[]")
        self.assertEqual(self.calls(), [])


class TheLimitIsWrittenDown(unittest.TestCase):
    def test_the_harness_says_what_a_recording_can_and_cannot_see(self):
        with open(HARNESS, encoding="utf-8") as handle:
            text = handle.read()
        for needle in ("only sees", "network namespace", "never falls back"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
