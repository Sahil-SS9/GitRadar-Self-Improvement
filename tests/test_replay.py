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


if __name__ == "__main__":
    unittest.main()
