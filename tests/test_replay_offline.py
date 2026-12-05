"""The replay harness, round 2 (R2-3): a replay is offline because the runner makes it so.

The Python hooks block the program's own sockets, but a child process the program starts has no hooks.
So `replay` now runs inside a network namespace of its own (`unshare --map-current-user --net`): the program
and everything it starts see no network at all. If such a namespace cannot be set up, the replay is refused
with one line and a non-zero exit; it never falls back to the hooks alone.

Not `unshare -r`: that makes the program "root" of the namespace, which changes how file permissions behave.
"""

import contextlib
import os
import stat
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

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


class ReplayHasNoNetwork(Offline):
    def test_a_child_process_cannot_reach_a_server_outside_the_namespace(self):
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
        self.make_recording()
        empty = os.path.join(self.folder, "empty-path")
        os.makedirs(empty)
        self.assert_refused(self.replay_reach(env=self.only(empty)), "the unshare tool was not found")

    def test_when_unshare_cannot_set_the_namespace_up_it_is_refused(self):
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


class TheLimitIsWrittenDown(unittest.TestCase):
    def test_the_harness_says_what_a_recording_can_and_cannot_see(self):
        with open(HARNESS, encoding="utf-8") as handle:
            text = handle.read()
        for needle in ("only sees", "network namespace", "never falls back"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
