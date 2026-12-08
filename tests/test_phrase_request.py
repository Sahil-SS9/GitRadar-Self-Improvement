"""The phrase request must not leave the model thinking.

A thinking model spends its answer inside the timeout: the 27B reasoned for about
twenty-three seconds over a request that allows no token cap, and every answer fell
back to word pairs. The request now caps the answer and asks the server to leave
thinking off, and this test proves it against a server that only answers in time when
both are there. The bodies are read on the client side, so a test that leaks a patched
urlopen elsewhere cannot hide the request.
"""

import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_gitradar import load_module

MEANING = "scripts/gitradar-meaning.py"
THINKING_SECONDS = 0.4             # longer than the client's timeout below
TIMEOUT = 0.15


class Thinker(BaseHTTPRequestHandler):
    """Answers at once with thinking off, too late with thinking on or uncapped."""

    def do_POST(self):                                    # noqa: N802 - named by the base class
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        off = (body.get("chat_template_kwargs") or {}).get("enable_thinking") is False
        capped = isinstance(body.get("max_tokens"), int) and 0 < body["max_tokens"] <= 400
        if not (off and capped):
            time.sleep(THINKING_SECONDS)
        payload = json.dumps({"choices": [{"message": {"content": json.dumps(
            ["notes index", "full text search", "local notes search"])}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format, *args):                 # keep the test output quiet
        return


class Recorder:
    """A real opener that keeps the body it sent, and never consults a proxy."""

    def __init__(self):
        self.bodies = []
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __call__(self, request, timeout=None):
        self.bodies.append(json.loads(request.data))
        return self.opener.open(request, timeout=timeout)


class PhraseRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Thinker)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_port}/v1/chat/completions"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.module = load_module("phrase_request", MEANING, argv=["probe"])

    def test_the_request_turns_thinking_off_and_caps_the_answer(self):
        recorder = Recorder()
        maker = self.module.Phrases(self.endpoint, model="auto", timeout=TIMEOUT, opener=recorder)
        answer = maker.ask("a command line tool that indexes my notes")
        self.assertEqual(recorder.bodies[0].get("chat_template_kwargs"), {"enable_thinking": False})
        self.assertLessEqual(recorder.bodies[0].get("max_tokens"), 400)
        self.assertTrue(answer, maker.error)

    def test_the_same_request_without_the_flags_is_too_slow_to_answer(self):
        """The control: with thinking left on, this server is slower than the lane may wait."""
        recorder = Recorder()
        maker = self.module.Phrases(self.endpoint, model="auto", timeout=TIMEOUT, opener=recorder)
        body = json.dumps({"model": "auto", "temperature": 0,
                           "messages": [{"role": "user", "content": "a tool"}]}).encode()
        started = time.monotonic()
        with self.assertRaises(Exception):
            recorder(urllib.request.Request(self.endpoint, data=body,
                                            headers={"Content-Type": "application/json"}),
                     timeout=TIMEOUT)
        self.assertLess(time.monotonic() - started, THINKING_SECONDS + 0.5)
        self.assertTrue(maker.ask("a tool"), "the fixed request must still answer")


if __name__ == "__main__":
    unittest.main()
