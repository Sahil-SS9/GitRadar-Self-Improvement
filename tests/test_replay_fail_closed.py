"""The replay harness, round 2 (R2-2): a recording that could hold a credential is never kept.

The first version masked the values it had been told about, and only reported a leak of one it had
not learnt when someone ran `check` afterwards. These tests pin the stronger rule: before a recording
is kept, everything it holds is scanned, in the form it was written and in the forms a value can hide
in (JSON string escapes, JSON inside a JSON string, percent-encoding, base64 bodies). Anything shaped
like a credential removes the whole recording and ends the run with one line that never shows the
value. The recording also keeps only the response headers a replay can need.

Every token here is invented, built from pieces so this file holds none.
"""

import io
import json
import os
import re
import subprocess
import sys
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler

from test_replay import START, load_replay
from test_replay_cli import Workspace
from test_replay_http import SEARCH, FakeResponse, fake_urlopen, make_request

GH = "gh" + "p_" + "InventedTokenForTests" + "0123456789abcdef"
SK = "s" + "k-" + "InventedKeyForTests0123456789abcd"

PROBE = r'''
import sys, urllib.error, urllib.request
base, path = sys.argv[1], sys.argv[2]
try:
    with urllib.request.urlopen(base + path, timeout=10) as r:
        print("status", r.status, "bytes", len(r.read()))
except urllib.error.HTTPError as e:
    print("http error", e.code)
'''

# What the fake server answers for each path: (body bytes, extra headers).
ANSWERS = {
    "/plain": (b"hello " + GH.encode(), []),
    "/after-newline": (json.dumps({"note": "line\n" + GH}).encode(), []),
    "/after-tab": (json.dumps({"note": "col\t" + GH}).encode(), []),
    "/after-percent-3d": (b"next=https://x.test/?token%3D" + GH.encode(), []),
    "/after-digit": (b"id9" + GH.encode(), []),
    "/json-inside-json": (json.dumps({"inner": json.dumps({"k": GH})}).encode(), []),
    "/as-a-key": (json.dumps({GH: 1}).encode(), []),
    "/not-text": (b"\xff\xfe\x00" + GH.encode(), []),
    "/api-key-after-newline": (json.dumps({"note": "x\n" + SK}).encode(), []),
    "/api-key-after-percent": (b"a%3D" + SK.encode(), []),
    "/in-a-kept-header": (b"{}", [("Link", f"<https://x.test/?k={GH}>; rel=\"next\"")]),
    "/in-a-dropped-header": (b"{}", [("X-Custom-Thing", GH), ("X-Oauth-Client-Id", "client-1234567890")]),
    "/clean": (b'{"items": [{"name": "risk-management-for-trading-agents"}]}', [("Content-Type", "application/json")]),
}


class LeakHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        body, headers = ANSWERS.get(path, (b"missing", []))
        self.send_response(200 if path in ANSWERS else 404)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class Leaky(Workspace):
    def setUp(self):
        super().setUp()
        self.probe = os.path.join(self.folder, "probe_program.py")
        with open(self.probe, "w") as handle:
            handle.write(PROBE)

    def server(self):
        import contextlib
        import threading
        from http.server import HTTPServer

        @contextlib.contextmanager
        def running():
            httpd = HTTPServer(("127.0.0.1", self.port), LeakHandler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                yield self.base
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(5)

        return running()

    def record_probe(self, path):
        with self.server() as base:
            return self.run_harness("record", "--into", self.recording, "--", self.probe, base, path)

    def files_text(self):
        out = ""
        for here, _dirs, names in os.walk(self.recording):
            for name in names:
                with open(os.path.join(here, name), "rb") as handle:
                    out += handle.read().decode("utf-8", "replace")
        return out


class RecordRefusesWhatItDidNotLearn(Leaky):
    REFUSED = [p for p in ANSWERS if p not in ("/in-a-dropped-header", "/clean")]

    def test_an_unlearnt_credential_in_an_answer_stops_the_recording_in_every_form_it_can_take(self):
        for path in self.REFUSED:
            with self.subTest(path=path):
                done = self.record_probe(path)
                shown = done.stdout + done.stderr
                self.assertNotEqual(done.returncode, 0, shown)
                self.assertFalse(os.path.exists(self.recording), "no folder is left behind")
                self.assertNotIn(GH, shown)
                self.assertNotIn(SK, shown)
                refused = [line for line in done.stderr.splitlines() if "REFUSED" in line]
                self.assertEqual(len(refused), 1, shown)
                self.assertIn("removed", refused[0])

    def test_an_unlearnt_credential_in_the_request_address_stops_the_recording_too(self):
        done = self.record_probe(f"/clean?key=a%3D{GH}")
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertFalse(os.path.exists(self.recording))
        self.assertNotIn(GH, done.stdout + done.stderr)

    def test_a_clean_run_is_still_kept_and_ordinary_words_do_not_stop_it(self):
        done = self.record_probe("/clean")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("RECORDED:", done.stderr)
        self.assertTrue(os.path.isfile(os.path.join(self.recording, "events.jsonl")))
        self.assertEqual(self.run_harness("check", self.recording).returncode, 0)

    def test_a_header_replay_does_not_need_is_not_kept_so_it_cannot_leak(self):
        done = self.record_probe("/in-a-dropped-header")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        text = self.files_text()
        self.assertNotIn(GH, text)
        self.assertNotIn("client-1234567890", text)
        self.assertNotIn("x-custom-thing", text.lower())
        self.assertEqual(self.run_harness("check", self.recording).returncode, 0)

    def test_the_check_command_finds_the_same_values_in_a_recording_made_by_something_else(self):
        self.assertEqual(self.record_probe("/clean").returncode, 0)
        path = os.path.join(self.recording, "events.jsonl")
        for name, (body, _headers) in ANSWERS.items():
            if name in ("/clean", "/in-a-kept-header", "/in-a-dropped-header"):
                continue
            with self.subTest(path=name):
                events = self.m.read_events(path)
                events[0]["resp"].pop("body_b64", None)
                events[0]["resp"].update(self.m.pack_body(body))
                events[0]["key"] = events[0]["key"]  # the key covers the request, not the answer
                self.m.write_events(path, events)
                done = self.run_harness("check", self.recording)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("credential-shaped", done.stdout)
                self.assertNotIn(GH, done.stdout + done.stderr)
                self.assertNotIn(SK, done.stdout + done.stderr)


class ResponseHeadersKept(unittest.TestCase):
    """Replay answers a program from the recording; only headers a program could read are worth keeping."""

    def setUp(self):
        self.m = load_replay()
        self.log = []

    def recorder(self, *answers):
        self.real = fake_urlopen(*answers)
        return self.m.Recorder(self.m.VirtualClock(START), self.m.Redactor(), self.real, self.log.append, real_monotonic=lambda: 1.0)

    ALL = [("Content-Type", "application/json"), ("X-GitHub-Request-Id", "ABCD:1234"), ("X-Oauth-Client-Id", "client-1234567890"),
           ("Set-Cookie", "session=SESSION-VALUE-12345; Path=/"), ("Link", '<https://api.example/x?page=2>; rel="next"'),
           ("X-RateLimit-Remaining", "10"), ("Retry-After", "30"), ("ETag", 'W/"abc"')]
    KEPT = [["content-type", "application/json"], ["link", '<https://api.example/x?page=2>; rel="next"'],
            ["x-ratelimit-remaining", "10"], ["retry-after", "30"], ["etag", 'W/"abc"']]

    def test_only_the_headers_a_replay_can_need_are_in_the_recording(self):
        rec = self.recorder(FakeResponse(b"{}", 200, "OK", self.ALL, SEARCH))
        rec.urlopen(make_request(SEARCH), timeout=30).read()
        self.assertEqual(self.log[0]["resp"]["headers"], self.KEPT)

    def test_the_same_goes_for_a_refusal_and_for_an_answer_that_broke_while_being_read(self):
        error = urllib.error.HTTPError(SEARCH, 403, "forbidden", self.m._message(self.ALL), io.BytesIO(b"{}"))
        rec = self.recorder(error)
        with self.assertRaises(urllib.error.HTTPError):
            rec.urlopen(make_request(SEARCH), timeout=30)
        self.assertEqual(self.log[0]["resp"]["headers"], self.KEPT)

    def test_the_caller_sees_during_recording_what_the_replay_will_give_it(self):
        rec = self.recorder(FakeResponse(b"{}", 200, "OK", self.ALL, SEARCH))
        with rec.urlopen(make_request(SEARCH), timeout=30) as resp:
            self.assertEqual(resp.headers.get("Retry-After"), "30")
            self.assertIsNone(resp.headers.get("X-Oauth-Client-Id"))
            self.assertIsNone(resp.headers.get("Set-Cookie"))

    def test_a_learnt_value_in_a_kept_header_is_still_masked(self):
        rec = self.recorder(FakeResponse(b"{}", 200, "OK", [("Link", "<https://api.example/x?k=learnt-value-12345>")], SEARCH))
        rec.redactor.learn("learnt-value-12345")
        rec.urlopen(make_request(SEARCH), timeout=30).read()
        self.assertEqual(self.log[0]["resp"]["headers"], [["link", "<https://api.example/x?k=[REDACTED]>"]])


READS_HEADERS = re.compile(r"\.headers\b|getheaders?\(|\.info\(\)|get_content_charset|get_all\(")


class ShippedScriptsNeedNoResponseHeaders(unittest.TestCase):
    """The recording keeps a short list of response headers. That is only safe while the programs
    it records read none (they use the status and the body). If one ever does, this fails first."""

    def test_the_pattern_sees_every_way_of_reading_a_response_header(self):
        for line in ("resp.headers.get('X-A')", "e.headers['Retry-After']", "resp.getheader('x')", "resp.getheaders()",
                     "resp.info()", "resp.headers.get_content_charset()", "resp.headers.get_all('Set-Cookie')"):
            with self.subTest(line=line):
                self.assertTrue(READS_HEADERS.search(line))
        self.assertIsNone(READS_HEADERS.search("req.add_header('Accept', 'x'); status = resp.status; body = resp.read()"))

    def test_no_shipped_script_reads_a_response_header(self):
        from test_gitradar import ROOT

        scripts = [path for path in sorted((ROOT / "scripts").glob("*.py")) if path.name != "gitradar-replay.py"]
        self.assertGreaterEqual(len(scripts), 3)
        for path in scripts:
            with self.subTest(script=path.name):
                reads = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if READS_HEADERS.search(line)]
                self.assertEqual(reads, [], "a header read must be added to KEPT_RESPONSE_HEADERS in the harness first")


class ScanTests(unittest.TestCase):
    """The scan that both `record` and `check` use, on a folder, without printing anything it finds."""

    def setUp(self):
        import shutil
        import tempfile

        self.m = load_replay()
        self.folder = tempfile.mkdtemp(prefix="replay-scan-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def folder_with(self, event):
        with open(os.path.join(self.folder, "events.jsonl"), "w") as handle:
            handle.write(json.dumps(event) + "\n")
        return self.folder

    def folder_with_line(self, text):
        """A file whose one line is exactly this text: for JSON a person wrote by hand, escapes and all."""
        with open(os.path.join(self.folder, "events.jsonl"), "w") as handle:
            handle.write(text + "\n")
        return self.folder

    def labels_of_line(self, text):
        return sorted({label for _path, label, _n in self.m.scan_for_credentials(self.folder_with_line(text))})

    def labels(self, event, **kw):
        return sorted({label for _path, label, _n in self.m.scan_for_credentials(self.folder_with(event), **kw)})

    def test_a_credential_is_found_whatever_character_comes_before_it(self):
        for before in ("", " ", '"', "=", "-", "_", "\n", "\t", "9", "z", "%3D", "\\n"):
            with self.subTest(before=repr(before)):
                self.assertEqual(self.labels({"t": "http", "resp": {"body": f"x{before}{GH}"}}), ["a GitHub token"])

    def test_an_api_key_is_found_after_any_separator_but_not_inside_a_longer_word(self):
        for before in ("", " ", '"', "=", "-", "_", "\n", "9", "%3D", "\\n", "\\t"):  # the last two: a backslash and a letter, as text
            with self.subTest(before=repr(before)):
                text = SK if before == "" else f"x{before}{SK}"  # "" means: the key starts the text
                self.assertEqual(self.labels({"t": "http", "resp": {"body": text}}), ["an API key"])
        self.assertEqual(self.labels({"t": "http", "resp": {"body": "risk-management-for-trading-agents-and-more"}}), [])

    def test_it_looks_inside_json_text_percent_encoding_and_base64(self):
        import base64

        wrapped = json.dumps({"a": json.dumps({"b": json.dumps({"c": GH})})})
        for name, event in {
            "json inside json": {"resp": {"body": wrapped}},
            "percent-encoded": {"url": "https://x.test/?q=" + "".join(f"%{ord(c):02X}" for c in GH)},
            "base64 body": {"resp": {"body_b64": base64.b64encode(b"\xff" + GH.encode()).decode()}},
            "a key": {GH: 1},
        }.items():
            with self.subTest(case=name):
                self.assertEqual(self.labels(dict(event, t="http")), ["a GitHub token"])

    ESCAPED = "\\u0067hp_" + "InventedTokenForTests0123456789abcdef"  # the file holds backslash-u-0067: JSON for "g"

    def test_a_token_written_with_unicode_escapes_is_found_after_the_json_is_read(self):
        self.assertNotIn("ghp_", self.ESCAPED)
        self.assertEqual(self.labels_of_line('{"k": "%s"}' % self.ESCAPED), ["a GitHub token"])

    def test_it_opens_json_held_in_a_string_as_many_levels_down_as_a_real_file_goes(self):
        line = '{"k": "%s"}' % self.ESCAPED
        for levels in range(1, 7):
            line = json.dumps({"inner": line})
            with self.subTest(levels=levels):
                self.assertEqual(self.labels_of_line(line), ["a GitHub token"])

    def test_a_token_that_is_the_name_of_a_field_is_found(self):
        self.assertEqual(self.labels_of_line('{"%s": 1}' % self.ESCAPED), ["a GitHub token"])

    def test_percent_encoding_is_undone_more_than_once(self):
        for layers, prefix in ((1, "%3D"), (2, "%253D"), (3, "%25253D")):
            with self.subTest(layers=layers):
                self.assertEqual(self.labels({"t": "http", "url": f"https://x.test/?a={prefix}{SK}"}), ["an API key"])

    def test_a_chat_token_is_found_after_a_letter_or_a_digit(self):
        chat = "xo" + "xb-" + "1234567890-abcdefghij"
        for before in ("z", "9", "_", " ", "="):
            with self.subTest(before=before):
                self.assertEqual(self.labels({"t": "http", "resp": {"body": f"{before}{chat}"}}), ["a chat token"])

    def test_the_count_is_of_different_values_not_of_places_it_was_seen(self):
        other = GH[:-1] + ("0" if GH[-1] != "0" else "1")
        found = self.m.scan_for_credentials(self.folder_with({"t": "http", "resp": {"body": f"{GH} {GH} {other}"}}))
        self.assertEqual(found, [("events.jsonl", "a GitHub token", 2)])

    def test_nothing_is_reported_for_ordinary_text_and_nothing_printed(self):
        self.assertEqual(self.labels({"t": "http", "resp": {"body": json.dumps({"description": "A kiosk-display-manager for task-orchestrators"})}}), [])

    def test_a_given_value_that_the_file_writes_in_escaped_form_is_still_found(self):
        given = "my-given-valu\u00e9-98765"  # json.dumps writes the accent as \\u00e9, so the plain bytes are not in the file
        found = self.m.scan_for_credentials(self.folder_with({"t": "http", "resp": {"body": f"a {given} b"}}), secrets=[given])
        self.assertEqual([(p, label) for p, label, _n in found], [("events.jsonl", "a value this run was given")])
        with open(os.path.join(self.folder, "events.jsonl"), "rb") as handle:
            self.assertNotIn(given.encode("utf-8"), handle.read())

    def test_a_value_the_run_was_given_is_found_in_any_form(self):
        given = "my-given-value-98765"
        found = self.m.scan_for_credentials(self.folder_with({"t": "http", "resp": {"body": json.dumps({"x": "a\n" + given})}}), secrets=[given])
        self.assertEqual([(p, label) for p, label, _n in found], [("events.jsonl", "a value this run was given")])


if __name__ == "__main__":
    unittest.main()
