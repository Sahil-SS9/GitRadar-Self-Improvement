"""The replay harness, part 3: recording and replaying HTTP exchanges.

The two radar scripts call urllib.request.urlopen at four places and rely on:
a response that works as a context manager and has read(); HTTPError with
.code and .reason; URLError and TimeoutError. A replayed answer therefore has
to behave like the real one, and a recording must hold every exchange without
any credential in it. These tests use a fake "real" urlopen (so no network is
involved) and, for the objects the real library builds, a tiny local server on
the loopback address.
"""

import http.client
import io
import json
import socket
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from test_replay import START, TOKEN, load_replay

SEARCH = "https://api.github.com/search/repositories?q=ai&page=1"
CORE = "https://api.github.com/repos/acme/widget"


class FakeResponse(io.BytesIO):
    """What the real urlopen returns, as far as the scripts can tell."""

    def __init__(self, body=b"", status=200, reason="OK", headers=(), url=""):
        super().__init__(body)
        self.status, self.reason, self.url = status, reason, url
        self.headers = http.client.HTTPMessage()
        for name, value in headers:
            self.headers[name] = value


class FakeUrlopen:
    """A real urlopen that answers from a list: each answer is a response, or an exception to raise."""

    def __init__(self, *answers):
        self.queue = list(answers)
        self.calls = []

    def __call__(self, request, data=None, timeout=None, **kw):
        self.calls.append((request, data, timeout))
        answer = self.queue.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def fake_urlopen(*answers):
    return FakeUrlopen(*answers)


def make_request(url, token=TOKEN, data=None, method=None):
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "Example/1")
    return req


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()
        self.clock = self.m.VirtualClock(START)
        self.redactor = self.m.Redactor()
        self.log = []

    def recorder(self, *answers, ticks=(0.25,)):
        beats = iter(ticks * 100)
        self.real = fake_urlopen(*answers)
        return self.m.Recorder(self.clock, self.redactor, self.real, self.log.append, real_monotonic=lambda: next(beats))

    def test_a_good_answer_reaches_the_caller_unchanged(self):
        rec = self.recorder(FakeResponse(b'{"items": []}', 200, "OK", [("Content-Type", "application/json")], SEARCH))
        with rec.urlopen(make_request(SEARCH), timeout=30) as resp:
            body = resp.read()
        self.assertEqual(body, b'{"items": []}')
        self.assertEqual((resp.status, resp.reason, resp.getcode()), (200, "OK", 200))
        self.assertEqual(resp.headers.get("content-type"), "application/json")

    def test_the_exchange_is_logged_with_the_request_the_answer_and_the_time_it_took(self):
        rec = self.recorder(FakeResponse(b'{"a": 1}', 200, "OK", [("ETag", "v")], SEARCH), ticks=(10.0, 10.25))
        with rec.urlopen(make_request(SEARCH), timeout=30) as resp:
            resp.read()
        (event,) = self.log
        self.assertEqual(event["t"], "http")
        self.assertEqual(event["n"], 1)
        self.assertEqual((event["method"], event["url"], event["timeout"]), ("GET", SEARCH, 30))
        self.assertEqual(event["key"], f"GET {SEARCH} -")
        self.assertEqual(event["req"]["headers"], {"authorization": "Bearer [REDACTED]", "accept": "application/vnd.github+json", "user-agent": "Example/1"})
        self.assertEqual(event["resp"], {"kind": "response", "status": 200, "reason": "OK", "headers": [["etag", "v"]], "body": '{"a": 1}'})
        self.assertEqual(event["dt"], 0.25)

    def test_the_clock_moves_by_the_time_the_call_took(self):
        rec = self.recorder(FakeResponse(b"{}", url=SEARCH), ticks=(5.0, 6.5))
        rec.urlopen(make_request(SEARCH), timeout=30).read()
        self.assertEqual(self.clock.elapsed, 1.5)

    def test_no_credential_is_in_what_is_logged(self):
        rec = self.recorder(FakeResponse(b"{}", url=SEARCH))
        rec.urlopen(make_request(SEARCH), timeout=30).read()
        self.assertNotIn(TOKEN, json.dumps(self.log))

    def test_a_credential_echoed_back_in_an_answer_is_masked_in_the_log_but_not_for_the_caller(self):
        rec = self.recorder(FakeResponse(f'{{"you": "{TOKEN}"}}'.encode(), url=SEARCH))
        got = rec.urlopen(make_request(SEARCH), timeout=30).read()
        self.assertIn(TOKEN.encode(), got)
        self.assertNotIn(TOKEN, json.dumps(self.log))
        self.assertIn("[REDACTED]", self.log[0]["resp"]["body"])

    def test_a_body_that_is_not_text_is_kept_exactly_as_base64(self):
        raw = b"\xff\xfe\x00\x80binary"
        rec = self.recorder(FakeResponse(raw, url=SEARCH))
        self.assertEqual(rec.urlopen(make_request(SEARCH), timeout=30).read(), raw)
        self.assertEqual(self.m.unpack_body(self.log[0]["resp"]), raw)

    def test_a_post_records_its_body_and_the_key_depends_on_it(self):
        rec = self.recorder(FakeResponse(b"{}", url=CORE), FakeResponse(b"{}", url=CORE))
        rec.urlopen(make_request(CORE, data=b'{"q": 1}'), timeout=90).read()
        rec.urlopen(make_request(CORE, data=b'{"q": 2}'), timeout=90).read()
        first, second = self.log
        self.assertEqual((first["method"], first["req"]["body"]), ("POST", '{"q": 1}'))
        self.assertNotEqual(first["key"], second["key"])

    def test_a_credential_in_the_address_is_masked_in_the_log_and_the_key(self):
        self.redactor.learn(TOKEN)
        url = f"https://api.github.com/repos/acme/widget?access_token={TOKEN}"
        rec = self.recorder(FakeResponse(b"{}", url=url))
        rec.urlopen(url, timeout=30).read()
        event = self.log[0]
        self.assertNotIn(TOKEN, json.dumps(self.log))
        self.assertEqual(event["url"], "https://api.github.com/repos/acme/widget?access_token=[REDACTED]")
        self.assertEqual(event["key"], "GET https://api.github.com/repos/acme/widget?access_token=[REDACTED] -")

    def test_a_credential_in_a_posted_body_is_masked_in_the_log_and_the_key(self):
        self.redactor.learn(TOKEN)
        rec = self.recorder(FakeResponse(b"{}", url=CORE))
        rec.urlopen(make_request(CORE, data=f'{{"key": "{TOKEN}"}}'.encode()), timeout=30).read()
        self.assertNotIn(TOKEN, json.dumps(self.log))
        self.assertEqual(self.log[0]["req"]["body"], '{"key": "[REDACTED]"}')
        masked = self.m.request_key("POST", CORE, b'{"key": "[REDACTED]"}')
        self.assertEqual(self.log[0]["key"], masked, "the key is made from the masked body, so a replay with a different login matches")

    def test_a_plain_string_address_works_like_a_request(self):
        rec = self.recorder(FakeResponse(b"{}", url=SEARCH))
        rec.urlopen(SEARCH, timeout=15).read()
        self.assertEqual((self.log[0]["method"], self.log[0]["url"], self.log[0]["req"]["headers"]), ("GET", SEARCH, {}))

    def test_a_refusal_is_logged_and_the_caller_gets_an_http_error_it_can_read(self):
        headers = http.client.HTTPMessage()
        headers["Retry-After"] = "60"
        refusal = urllib.error.HTTPError(SEARCH, 429, "rate limit exceeded", headers, io.BytesIO(b'{"message": "slow down"}'))
        rec = self.recorder(refusal)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            rec.urlopen(make_request(SEARCH), timeout=30)
        e = caught.exception
        self.assertEqual((e.code, e.reason, e.headers.get("retry-after")), (429, "rate limit exceeded", "60"))
        self.assertEqual(e.read(), b'{"message": "slow down"}')
        self.assertEqual(self.log[0]["resp"], {"kind": "http_error", "code": 429, "reason": "rate limit exceeded",
                                               "headers": [["retry-after", "60"]], "body": '{"message": "slow down"}'})

    def test_a_network_failure_is_logged_and_raised_as_the_same_kind_of_error(self):
        rec = self.recorder(urllib.error.URLError("[Errno -2] Name or service not known"))
        with self.assertRaises(urllib.error.URLError) as caught:
            rec.urlopen(make_request(SEARCH), timeout=30)
        self.assertEqual(str(caught.exception), "<urlopen error [Errno -2] Name or service not known>")
        self.assertEqual(self.log[0]["resp"], {"kind": "url_error", "reason": "[Errno -2] Name or service not known"})

    def test_a_timeout_is_logged_and_raised_as_a_timeout(self):
        rec = self.recorder(TimeoutError("timed out"))
        with self.assertRaises(TimeoutError):
            rec.urlopen(make_request(SEARCH), timeout=30)
        self.assertEqual(self.log[0]["resp"], {"kind": "exception", "type": "TimeoutError", "message": "timed out"})

    def test_a_failure_while_reading_the_answer_is_logged_and_raised(self):
        class Breaks(FakeResponse):
            def read(self, *a):
                raise http.client.IncompleteRead(b"par", 10)

        rec = self.recorder(Breaks(b"", url=SEARCH))
        with self.assertRaises(http.client.IncompleteRead):
            rec.urlopen(make_request(SEARCH), timeout=30)
        resp = self.log[0]["resp"]
        self.assertEqual((resp["kind"], resp["type"]), ("read_error", "http.client.IncompleteRead"))
        self.assertEqual((resp["status"], resp["reason"]), (200, "OK"), "what was known before the read broke is kept")

    def test_calls_are_numbered_in_order(self):
        rec = self.recorder(FakeResponse(b"1", url=CORE), FakeResponse(b"2", url=CORE))
        rec.urlopen(CORE, timeout=1).read()
        rec.urlopen(CORE, timeout=1).read()
        self.assertEqual([e["n"] for e in self.log], [1, 2])

    def test_the_real_function_gets_the_request_and_timeout_it_was_given(self):
        rec = self.recorder(FakeResponse(b"{}", url=SEARCH))
        req = make_request(SEARCH)
        rec.urlopen(req, timeout=30)
        self.assertEqual(self.real.calls, [(req, None, 30)])

    def test_a_request_that_sets_no_timeout_is_recorded_as_none(self):
        rec = self.recorder(FakeResponse(b"{}", url=SEARCH))
        rec.urlopen(make_request(SEARCH)).read()
        self.assertIsNone(self.log[0]["timeout"])


def recorded(m, *exchanges):
    """A list of http events as the recorder writes them, built by hand: (key-ish url, resp, extras)."""
    events = []
    for n, (url, resp, extra) in enumerate(exchanges, 1):
        body = None if extra.get("data") is None else extra["data"]
        events.append({"t": "http", "n": n, "method": "POST" if body else "GET", "url": url, "timeout": extra.get("timeout", 30),
                       "key": m.request_key("POST" if body else "GET", url, body), "dt": extra.get("dt", 0.0),
                       "req": {"headers": {}, **m.pack_body(body)}, "resp": resp})
    return events


GOOD = {"kind": "response", "status": 200, "reason": "OK", "headers": [["content-type", "application/json"]], "body": '{"items": [1]}'}


class ReplayerTests(unittest.TestCase):
    def setUp(self):
        self.m = load_replay()
        self.clock = self.m.VirtualClock(START)
        self.log = []

    def replayer(self, *exchanges):
        return self.m.Replayer(self.clock, recorded(self.m, *exchanges), self.log.append)

    def test_a_recorded_answer_is_served_with_the_same_status_headers_and_body(self):
        rp = self.replayer((SEARCH, GOOD, {}))
        with rp.urlopen(make_request(SEARCH), timeout=30) as resp:
            body = resp.read()
        self.assertEqual(body, b'{"items": [1]}')
        self.assertEqual((resp.status, resp.reason, resp.getcode(), resp.geturl()), (200, "OK", 200, SEARCH))
        self.assertEqual(resp.headers.get("Content-Type"), "application/json")
        self.assertEqual(resp.info().get("content-type"), "application/json")

    def test_a_request_carrying_the_stand_in_login_matches_one_recorded_with_a_real_login(self):
        """A recording made with a real token in the address must still match a replay that has only the stand-in."""
        real_url = "https://api.github.com/repos/acme/widget?access_token=real-login-value-123"
        redactor = self.m.Redactor()
        redactor.learn("real-login-value-123")
        masked = redactor.text(real_url)
        events = recorded(self.m, (masked, GOOD, {}))
        rp = self.m.Replayer(self.clock, events, self.log.append)
        stand_in = f"https://api.github.com/repos/acme/widget?access_token={self.m.STAND_IN_TOKEN}"
        rp.urlopen(stand_in, timeout=30).read()
        self.assertEqual(rp.misses, [])
        self.assertNotIn(self.m.STAND_IN_TOKEN, json.dumps(self.log))

    def test_the_login_the_caller_sends_does_not_matter(self):
        rp = self.replayer((SEARCH, GOOD, {}))
        rp.urlopen(make_request(SEARCH, token="a-different-login-value"), timeout=30).read()
        self.assertEqual(rp.misses, [])

    def test_the_same_address_asked_twice_is_answered_in_the_order_recorded(self):
        other = dict(GOOD, body='{"items": [2]}')
        rp = self.replayer((SEARCH, GOOD, {}), (SEARCH, other, {}))
        self.assertEqual(rp.urlopen(SEARCH, timeout=30).read(), b'{"items": [1]}')
        self.assertEqual(rp.urlopen(SEARCH, timeout=30).read(), b'{"items": [2]}')

    def test_a_request_that_was_never_recorded_is_a_network_error_and_is_listed_as_a_miss(self):
        rp = self.replayer((SEARCH, GOOD, {}))
        with self.assertRaises(urllib.error.URLError) as caught:
            rp.urlopen(CORE, timeout=30)
        self.assertIsInstance(caught.exception, self.m.ReplayMiss)
        self.assertEqual(rp.misses, [f"GET {CORE} -"])

    def test_asking_for_more_than_was_recorded_is_a_miss_too(self):
        rp = self.replayer((SEARCH, GOOD, {}))
        rp.urlopen(SEARCH, timeout=30).read()
        with self.assertRaises(self.m.ReplayMiss):
            rp.urlopen(SEARCH, timeout=30)
        self.assertEqual(len(rp.misses), 1)

    def test_recorded_answers_that_were_never_asked_for_are_reported(self):
        rp = self.replayer((SEARCH, GOOD, {}), (CORE, GOOD, {}))
        rp.urlopen(SEARCH, timeout=30).read()
        self.assertEqual(rp.unused(), [f"GET {CORE} -"])

    def test_a_refusal_is_served_as_an_http_error_with_its_code_reason_headers_and_body(self):
        refusal = {"kind": "http_error", "code": 403, "reason": "rate limit exceeded", "headers": [["retry-after", "60"]], "body": '{"message": "x"}'}
        rp = self.replayer((SEARCH, refusal, {}))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            rp.urlopen(SEARCH, timeout=30)
        e = caught.exception
        self.assertEqual((e.code, e.reason, e.headers.get("Retry-After"), e.read()), (403, "rate limit exceeded", "60", b'{"message": "x"}'))
        self.assertEqual(str(e), "HTTP Error 403: rate limit exceeded")

    def test_a_network_failure_and_a_timeout_come_back_as_the_same_errors(self):
        rp = self.replayer((SEARCH, {"kind": "url_error", "reason": "[Errno 111] Connection refused"}, {}),
                           (CORE, {"kind": "exception", "type": "TimeoutError", "message": "timed out"}, {}))
        with self.assertRaises(urllib.error.URLError) as caught:
            rp.urlopen(SEARCH, timeout=30)
        self.assertEqual(str(caught.exception), "<urlopen error [Errno 111] Connection refused>")
        with self.assertRaises(TimeoutError) as caught2:
            rp.urlopen(CORE, timeout=30)
        self.assertEqual(str(caught2.exception), "timed out")

    def test_other_recorded_exceptions_are_rebuilt_by_name(self):
        for name, cls in (("http.client.IncompleteRead", http.client.IncompleteRead), ("ConnectionResetError", ConnectionResetError),
                          ("socket.timeout", TimeoutError), ("ssl.SSLError", __import__("ssl").SSLError)):
            with self.subTest(type=name):
                rp = self.replayer((SEARCH, {"kind": "exception", "type": name, "message": "m"}, {}))
                with self.assertRaises(cls):
                    rp.urlopen(SEARCH, timeout=30)

    def test_an_exception_it_cannot_rebuild_is_a_miss_not_a_guess(self):
        rp = self.replayer((SEARCH, {"kind": "exception", "type": "some.unknown.Failure", "message": "m"}, {}))
        with self.assertRaises(self.m.ReplayMiss):
            rp.urlopen(SEARCH, timeout=30)
        self.assertIn("cannot rebuild", rp.misses[0])

    def test_the_clock_moves_by_the_recorded_time_the_call_took(self):
        rp = self.replayer((SEARCH, GOOD, {"dt": 1.25}))
        rp.urlopen(SEARCH, timeout=30).read()
        self.assertEqual(self.clock.elapsed, 1.25)

    def test_the_replay_logs_the_request_side_in_the_recorded_shape_with_no_credential(self):
        rp = self.replayer((SEARCH, GOOD, {"timeout": 30}))
        rp.urlopen(make_request(SEARCH), timeout=30).read()
        (event,) = self.log
        self.assertEqual((event["t"], event["n"], event["method"], event["url"], event["timeout"]), ("http", 1, "GET", SEARCH, 30))
        self.assertEqual(event["key"], f"GET {SEARCH} -")
        self.assertEqual(event["req"]["headers"]["authorization"], "Bearer [REDACTED]")
        self.assertNotIn(TOKEN, json.dumps(self.log))
        self.assertNotIn("resp", event)

    def test_a_replay_reads_the_answer_once_like_the_real_thing(self):
        rp = self.replayer((SEARCH, GOOD, {}))
        resp = rp.urlopen(SEARCH, timeout=30)
        self.assertEqual(resp.read(), b'{"items": [1]}')
        self.assertEqual(resp.read(), b"")

    def test_a_recorded_failure_while_reading_is_replayed_at_the_read(self):
        rp = self.replayer((SEARCH, {"kind": "read_error", "status": 200, "reason": "OK", "headers": [],
                                     "type": "http.client.IncompleteRead", "message": "m"}, {}))
        resp = rp.urlopen(SEARCH, timeout=30)
        with self.assertRaises(http.client.IncompleteRead):
            resp.read()


class RoundTripTests(unittest.TestCase):
    """What was recorded, replayed, behaves the same: the property the whole harness depends on."""

    def setUp(self):
        self.m = load_replay()

    def record_then_replay(self, answers, calls):
        clock = self.m.VirtualClock(START)
        redactor = self.m.Redactor()
        events = []
        recorder = self.m.Recorder(clock, redactor, fake_urlopen(*answers), events.append, real_monotonic=lambda: 0.0)
        seen_live = [calls(recorder.urlopen)]
        # the file on disk is what a replay really reads
        import os, tempfile, shutil
        folder = tempfile.mkdtemp(prefix="replay-rt-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "events.jsonl")
        self.m.write_events(path, events)
        replayer = self.m.Replayer(self.m.VirtualClock(START), self.m.read_events(path), lambda e: None)
        seen_replayed = calls(replayer.urlopen)
        return seen_live[0], seen_replayed, replayer

    def run_calls(self, urlopen):
        out = []
        for url in (SEARCH, CORE, SEARCH):
            try:
                with urlopen(make_request(url), timeout=30) as resp:
                    out.append(("ok", resp.status, resp.read()))
            except urllib.error.HTTPError as e:
                out.append(("http", e.code, e.reason, e.read()))
            except TimeoutError as e:
                out.append(("timeout", str(e)))
        return out

    def test_a_mixed_run_gives_the_caller_the_same_results_live_and_replayed(self):
        headers = http.client.HTTPMessage()
        answers = [FakeResponse(b'{"n": 1}', url=SEARCH), urllib.error.HTTPError(CORE, 404, "Not Found", headers, io.BytesIO(b'{"m": 1}')), TimeoutError("timed out")]
        live, replayed, replayer = self.record_then_replay(answers, self.run_calls)
        self.assertEqual(live, replayed)
        self.assertEqual([x[0] for x in live], ["ok", "http", "timeout"])
        self.assertEqual((replayer.misses, replayer.unused()), ([], []))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/ok"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("ETag", "a")
            self.send_header("Set-Cookie", "session=SESSION-VALUE-12345; Path=/")
            body = b'{"real": true}'
        elif self.path.startswith("/limited"):
            self.send_response(429, "Too Many Requests")
            self.send_header("Retry-After", "30")
            body = b'{"message": "slow"}'
        else:
            self.send_response(404, "Not Found")
            body = b"missing"
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # keep the test output quiet
        pass


class RealLibraryTests(unittest.TestCase):
    """The objects the standard library really builds, from a server on this machine only."""

    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(5)

    def setUp(self):
        self.m = load_replay()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback only, no proxy

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def recording(self, paths):
        clock, redactor, log = self.m.VirtualClock(START), self.m.Redactor(), []
        rec = self.m.Recorder(clock, redactor, lambda req, data=None, timeout=None, **kw: self.opener.open(req, data, timeout), log.append)
        results = []
        for path in paths:
            try:
                with rec.urlopen(make_request(self.url(path)), timeout=10) as resp:
                    results.append(("ok", resp.status, resp.reason, resp.headers.get("ETag"), resp.read()))
            except urllib.error.HTTPError as e:
                results.append(("http", e.code, e.reason, e.headers.get("Retry-After"), e.read()))
        return results, log

    def test_a_real_response_a_429_and_a_404_are_recorded_and_replayed_alike(self):
        paths = ["/ok", "/limited", "/other"]
        live, log = self.recording(paths)
        self.assertEqual([r[:3] for r in live], [("ok", 200, "OK"), ("http", 429, "Too Many Requests"), ("http", 404, "Not Found")])
        self.assertEqual(live[1][3], "30")
        replayer = self.m.Replayer(self.m.VirtualClock(START), log, lambda e: None)
        replayed = []
        for path in paths:
            try:
                with replayer.urlopen(make_request(self.url(path)), timeout=10) as resp:
                    replayed.append(("ok", resp.status, resp.reason, resp.headers.get("ETag"), resp.read()))
            except urllib.error.HTTPError as e:
                replayed.append(("http", e.code, e.reason, e.headers.get("Retry-After"), e.read()))
        self.assertEqual(replayed, live)

    def test_a_cookie_the_server_sets_never_reaches_the_recording(self):
        """Round 2: a replay has no use for a cookie, so neither its value nor its name is kept."""
        _, log = self.recording(["/ok"])
        text = json.dumps(log)
        self.assertNotIn("SESSION-VALUE-12345", text)
        self.assertNotIn("set-cookie", text.lower())
        self.assertIn(["etag", "a"], log[0]["resp"]["headers"], "the headers a replay can need are kept")

    def test_a_refused_connection_is_recorded_and_replayed_as_a_network_error(self):
        dead = socket.socket()
        dead.bind(("127.0.0.1", 0))
        port = dead.getsockname()[1]
        dead.close()  # nothing listens here now
        clock, log = self.m.VirtualClock(START), []
        rec = self.m.Recorder(clock, self.m.Redactor(), lambda req, data=None, timeout=None, **kw: self.opener.open(req, data, timeout), log.append)
        with self.assertRaises(urllib.error.URLError) as live:
            rec.urlopen(make_request(f"http://127.0.0.1:{port}/x"), timeout=5)
        replayer = self.m.Replayer(self.m.VirtualClock(START), log, lambda e: None)
        with self.assertRaises(urllib.error.URLError) as again:
            replayer.urlopen(make_request(f"http://127.0.0.1:{port}/x"), timeout=5)
        self.assertEqual(str(again.exception), str(live.exception))


if __name__ == "__main__":
    unittest.main()
