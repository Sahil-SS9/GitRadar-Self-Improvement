"""The recorder must not keep unchecked files or answers it cannot inspect."""

import os
import selectors
import signal
import subprocess
import sys
import zlib

from test_replay_cli import HARNESS
from test_replay_fail_closed import ANSWERS, GH, Leaky
from unittest import mock


# Run the recorder in a real process, with a deterministic place to pause or
# a file write that fails after an unlearnt credential has reached the disk.
DRIVER = r'''
import errno
import importlib.util
import os
import signal
import sys

harness, mode, folder, script, base = sys.argv[1:]
spec = importlib.util.spec_from_file_location("replay", harness)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
write_events = m.write_events
dump = m.json.dump


def fail():
    raise OSError(errno.ENOSPC, "injected disk-full detail")


def pause():
    print("ready for signal", file=sys.stderr, flush=True)
    if sys.stdin.read(1) != "":
        raise AssertionError("the test should send a signal, not input")


if mode.startswith("events-"):
    def events_write(path, events):
        write_events(path, events[:1])
        assert os.path.getsize(path) > 0
        if mode == "events-full":
            print("events were written", flush=True)
            fail()
        pause()
    m.write_events = events_write
elif mode.startswith("meta-"):
    def meta_write(value, handle, **kwargs):
        assert os.path.getsize(os.path.join(folder, "events.jsonl")) > 0
        handle.write("{")
        handle.flush()
        print("metadata was partly written", flush=True)
        fail()
    m.json.dump = meta_write
else:
    m.scan_for_credentials = lambda *args: pause()

if mode == "meta-full-term-in-cleanup":
    discard = m.shutil.rmtree
    def discard_with_signal(path):
        os.kill(os.getpid(), signal.SIGTERM)
        discard(path)
    m.shutil.rmtree = discard_with_signal

sys.exit(m.main(["record", "--into", folder, "--", script, base, "/plain"]))
'''


class FinalWriteIsGuarded(Leaky):
    def driver_args(self, mode, base):
        return [sys.executable, "-c", DRIVER, HARNESS, mode, self.recording, self.probe, base]

    def assert_refusal(self, status, out, err, reason):
        self.assertIn("status 200", out, "the program must have received the answer")
        # Assert booleans so a regression log cannot print the invented value.
        self.assertFalse(GH in out or GH in err, "the refusal exposed the test value")
        self.assertEqual(status, 2)
        lines = err.splitlines()
        self.assertEqual(len(lines), 1, "expected one refusal, not a traceback")
        self.assertTrue(lines[0].startswith("RECORD: REFUSED:"))
        self.assertIn(reason, lines[0])
        self.assertNotIn("injected disk-full detail", lines[0])
        self.assertTrue(lines[0].endswith("the recording was removed"))
        self.assertFalse(os.path.lexists(self.recording), "unchecked files were left on disk")

    def disk_full(self, mode):
        with self.server() as base:
            done = subprocess.run(self.driver_args(mode, base), cwd=self.folder, env=self.env(with_gh=False),
                                  text=True, capture_output=True, timeout=20)
        marker = "events were written" if mode == "events-full" else "metadata was partly written"
        self.assertIn(marker, done.stdout, "the fault must happen after the write began")
        self.assert_refusal(done.returncode, done.stdout, done.stderr, "could not be written (OSError)")

    def test_disk_full_leaves_no_partly_written_events(self):
        self.disk_full("events-full")

    def test_failed_metadata_write_leaves_no_events_or_partial_metadata(self):
        self.disk_full("meta-full")

    def test_termination_does_not_interrupt_cleanup_after_a_write_error(self):
        self.disk_full("meta-full-term-in-cleanup")

    def stop_at(self, phase, signum):
        with self.server() as base, subprocess.Popen(self.driver_args(phase, base), cwd=self.folder,
                                                     env=self.env(with_gh=False), stdin=subprocess.PIPE,
                                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            try:
                assert proc.stderr is not None
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stderr.fileno(), selectors.EVENT_READ)
                    self.assertTrue(selector.select(10), "recorder did not reach the intended phase")
                self.assertEqual(proc.stderr.readline().strip(), "ready for signal")
                with open(os.path.join(self.recording, "events.jsonl"), encoding="utf-8") as handle:
                    self.assertTrue(GH in handle.read(), "the test answer must already be on disk")
                proc.send_signal(signum)
                # Do not close stdin before the handler runs: the fixture is paused reading it.
                proc.wait(timeout=10)
                out, err = proc.communicate(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=5)
        self.assert_refusal(proc.returncode, out, err, signum.name)

    def test_sigterm_during_the_credential_check_removes_the_recording(self):
        self.stop_at("check", signal.SIGTERM)

    def test_sighup_during_the_credential_check_removes_the_recording(self):
        self.stop_at("check", signal.SIGHUP)

    def test_sigterm_during_the_event_write_removes_the_partial_recording(self):
        self.stop_at("events-pause", signal.SIGTERM)


class OnlyTextAnswersAreKept(Leaky):
    def test_unlabelled_nontext_answers_are_refused_even_without_credential_hits(self):
        data = b"hello " + GH.encode()
        raw = zlib.compressobj(wbits=-15)
        bodies = {
            "zlib": zlib.compress(data),
            "raw-deflate": raw.compress(data) + raw.flush(),
            "binary": b"\xff\x00\xfe",
            "utf8-with-binary-controls": b"part1\x00part2",
        }
        for name, body in bodies.items():
            with self.subTest(name=name), mock.patch.dict(ANSWERS, {"/nontest": (body, [])}):
                # Distinct targets even when a regression leaves one behind.
                self.recording = os.path.join(self.folder, name)
                done = self.record_probe("/nontest")
                self.assertIn("status 200", done.stdout)
                self.assertFalse(GH in done.stdout or GH in done.stderr)
                self.assertEqual(done.returncode, 2)
                self.assertFalse(os.path.lexists(self.recording))
                self.assertEqual(len(done.stderr.splitlines()), 1)
                self.assertIn("non-text", done.stderr)

    def test_check_also_rejects_a_binary_answer_in_an_existing_recording(self):
        self.assertEqual(self.record_probe("/clean").returncode, 0)
        path = os.path.join(self.recording, "events.jsonl")
        events = self.m.read_events(path)
        events[0]["resp"].pop("body")
        events[0]["resp"].update(self.m.pack_body(b"\xff\x00\xfe"))
        self.m.write_events(path, events)
        done = self.run_harness("check", self.recording)
        self.assertEqual(done.returncode, 1)
        self.assertIn("non-text", done.stdout)
        self.assertTrue(os.path.isfile(path), "check is read-only")

    def test_utf8_text_whitespace_and_empty_answers_are_still_kept(self):
        for name, body in (("text", "naïve\ttext\r\n".encode()), ("empty", b"")):
            with self.subTest(name=name), mock.patch.dict(ANSWERS, {"/text": (body, [])}):
                self.recording = os.path.join(self.folder, name)
                done = self.record_probe("/text")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(self.run_harness("check", self.recording).returncode, 0)
