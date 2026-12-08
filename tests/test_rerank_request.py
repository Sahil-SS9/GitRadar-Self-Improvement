"""The rerank request has to fit in what the service will accept.

It drops anything over 256 KB - a broken pipe, not an answer - and a hundred repos
with long descriptions are enough to reach that. So each text is trimmed to a
fixed length and batches are cut by bytes as well as by count.
"""

import importlib.util
import json
import os
import shutil
import socket
import tempfile
import threading
import unittest

from test_gitradar import ROOT

CAP = 256 * 1024


def load_meaning():
    spec = importlib.util.spec_from_file_location(
        "meaning_bytes", os.path.join(ROOT, "scripts", "gitradar-meaning.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Service:
    """A Unix socket that answers like the service, and drops what it would drop."""

    def __init__(self, path):
        self.path = path
        self.sizes, self.texts, self.dropped = [], [], 0
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                buffer = b""
                while b"\n" not in buffer:
                    chunk = conn.recv(1 << 16)
                    if not chunk:
                        break
                    buffer += chunk
                if not buffer:
                    continue
                self.sizes.append(len(buffer))
                if len(buffer) > CAP:
                    self.dropped += 1
                    conn.close()
                    continue
                payload = json.loads(buffer.split(b"\n", 1)[0])
                self.texts.extend(payload["texts"])
                reply = {"ok": True, "scores": [float(len(text)) for text in payload["texts"]]}
                conn.sendall((json.dumps(reply) + "\n").encode())

    def close(self):
        self.sock.close()


class RequestSizeTests(unittest.TestCase):
    def setUp(self):
        self.meaning = load_meaning()
        self.folder = tempfile.mkdtemp(prefix="gitradar-bytes-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.service = Service(os.path.join(self.folder, "embed.sock"))
        self.addCleanup(self.service.close)

    def oversized(self, count=60, size=20000):
        return [f"acme/tool-{number:03d}: " + "a long description " * (size // 19)
                for number in range(count)]

    def test_hundreds_of_long_texts_are_sent_in_requests_the_service_accepts(self):
        texts = self.oversized(count=600)
        # Count is not the limit here: with a thousand allowed per request, only
        # the byte cap can keep these inside what the service takes.
        reranker = self.meaning.Reranker(self.service.path, timeout=10, max_texts=1000)
        scores = reranker.rerank("a filesystem for local notes", texts)
        self.assertEqual(len(scores), len(texts))
        self.assertEqual(self.service.dropped, 0, self.service.sizes)
        self.assertGreater(len(self.service.sizes), 1, "one 300 KB request is what broke it")
        self.assertLessEqual(max(self.service.sizes), CAP, self.service.sizes)

    def test_each_text_is_trimmed_to_a_fixed_length(self):
        texts = self.oversized(count=10)
        reranker = self.meaning.Reranker(self.service.path, timeout=10)
        reranker.rerank("a filesystem for local notes", texts)
        self.assertTrue(self.service.texts)
        self.assertLessEqual(max(len(text) for text in self.service.texts),
                             self.meaning.MAX_TEXT_CHARS)

    def test_a_single_text_longer_than_a_request_is_trimmed_not_dropped(self):
        reranker = self.meaning.Reranker(self.service.path, timeout=10)
        scores = reranker.rerank("query", ["x" * (400 * 1024)])
        self.assertEqual(len(scores), 1)
        self.assertEqual(self.service.dropped, 0)

    def test_the_count_cap_still_holds(self):
        texts = [f"acme/tool-{number}: a short description" for number in range(250)]
        reranker = self.meaning.Reranker(self.service.path, timeout=10, max_texts=100)
        scores = reranker.rerank("query", texts)
        self.assertEqual(len(scores), 250)
        self.assertEqual(len(self.service.sizes), 3, self.service.sizes)


if __name__ == "__main__":
    unittest.main()
