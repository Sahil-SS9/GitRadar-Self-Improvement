"""Settings for Trending metadata and the optional one-line "why" from a hosted model.

The hosted-model step is off unless an operator configures it, because it
sends repo names and descriptions (text written by strangers) to a third
party together with an API key. These tests pin that it stays off by
default, that a half-set configuration is refused rather than ignored, that
the key never reaches a log line, and that a failure keeps the plain rows.

No request is ever made here: urlopen is replaced in every test that could
reach it.
"""

import contextlib
import io
import json
import os
import unittest
import urllib.request
from unittest import mock

from test_settings import SettingsCase

KEY_ENV = "EXAMPLE_ENRICH_KEY"
SECRET = "example-secret-value-1234567890"
ENRICH = {
    "base_url": "https://llm.example.invalid/v1",
    "model": "example-model",
    "api_key_env": KEY_ENV,
}


def picks():
    return [
        {"full_name": "acme/widget", "stars": 120, "language": "Python", "description": "A widget toolkit"},
        {"full_name": "acme/gadget", "stars": None, "language": "Go", "description": ""},
    ]


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def model_reply(mapping):
    return FakeResponse({"choices": [{"message": {"content": json.dumps(mapping)}}]})


class EnrichSettingRefusalTests(SettingsCase):
    def refused_enrich(self, **overrides):
        return self.refused(self.write_settings({"enrich": {**ENRICH, **overrides}}))

    def test_a_full_configuration_loads(self):
        module = self.load("--settings", self.write_settings({"enrich": ENRICH}))
        self.assertEqual(module.ENRICH_BASE_URL, ENRICH["base_url"])
        self.assertEqual(module.ENRICH_MODEL, "example-model")
        self.assertEqual(module.ENRICH_KEY_ENV, KEY_ENV)

    def test_nothing_is_configured_by_default(self):
        module = self.load()
        self.assertIsNone(module.ENRICH_BASE_URL)
        self.assertIsNone(module.ENRICH_MODEL)
        self.assertIsNone(module.ENRICH_KEY_ENV)

    def test_plain_http_is_refused(self):
        code, message = self.refused_enrich(base_url="http://llm.example.invalid/v1")
        self.assertNotEqual(code, 0)
        self.assertIn("enrich.base_url", message)
        self.assertIn("https", message)

    def test_credentials_in_the_url_are_refused(self):
        code, message = self.refused_enrich(base_url="https://user:pass@llm.example.invalid/v1")
        self.assertNotEqual(code, 0)
        self.assertIn("enrich.base_url", message)
        self.assertNotIn("pass@", message, "the refusal must not echo the credentials back")

    def test_other_schemes_and_blanks_are_refused(self):
        for bad in ("file:///etc/passwd", "ftp://llm.example.invalid", "llm.example.invalid/v1", "https://", ""):
            with self.subTest(base_url=bad):
                code, _ = self.refused_enrich(base_url=bad)
                self.assertNotEqual(code, 0)

    def test_the_key_setting_names_a_variable_and_is_not_a_key(self):
        for bad in ("two words", "has-dash", "1STARTS_WITH_DIGIT", "x=y", "sk-live-abcdef"):
            with self.subTest(api_key_env=bad):
                code, message = self.refused_enrich(api_key_env=bad)
                self.assertNotEqual(code, 0)
                self.assertIn("enrich.api_key_env", message)
                self.assertNotIn(bad, message, "a pasted secret must not be echoed in the refusal")

    def test_a_partial_configuration_is_refused_not_ignored(self):
        for missing in ("base_url", "model", "api_key_env"):
            with self.subTest(missing=missing):
                partial = {k: v for k, v in ENRICH.items() if k != missing}
                code, message = self.refused(self.write_settings({"enrich": partial}))
                self.assertNotEqual(code, 0)
                self.assertIn(missing, message)
                self.assertIn("together", message)

    def test_audience_must_be_text(self):
        code, message = self.refused(self.write_settings({"enrich": {"audience": 7}}))
        self.assertNotEqual(code, 0)
        self.assertIn("enrich.audience", message)


class EnrichWhyTests(SettingsCase):
    def configured(self, **extra):
        return self.load("--settings", self.write_settings({"enrich": {**ENRICH, **extra}}))

    def run_why(self, module, rows, reply=None, env=None, urlopen=None):
        """Run enrich_why with urlopen stubbed; return (requests, stderr)."""
        sent = []

        def fake_urlopen(request, *args, **kwargs):
            sent.append((request, kwargs))
            if reply is None:
                raise AssertionError("a request was made but none was expected")
            if isinstance(reply, Exception):
                raise reply
            return reply

        err = io.StringIO()
        environment = {KEY_ENV: SECRET} if env is None else env
        with mock.patch.object(urllib.request, "urlopen", urlopen or fake_urlopen), mock.patch.dict(
            os.environ, environment
        ), contextlib.redirect_stderr(err):
            if env == {}:
                os.environ.pop(KEY_ENV, None)
            module.enrich_why(rows)
        return sent, err.getvalue()

    def test_off_by_default_even_when_a_key_is_in_the_environment(self):
        module = self.load()
        rows = picks()
        sent, _ = self.run_why(module, rows, env={KEY_ENV: SECRET, "SOME_OTHER_API_KEY": SECRET})
        self.assertEqual(sent, [])
        self.assertNotIn("why_enriched", rows[0])

    def test_no_request_when_the_key_variable_is_empty(self):
        module = self.configured()
        sent, _ = self.run_why(module, picks(), env={KEY_ENV: ""})
        self.assertEqual(sent, [])

    def test_no_request_when_the_key_variable_is_unset(self):
        module = self.configured()
        sent, _ = self.run_why(module, picks(), env={})
        self.assertEqual(sent, [])

    def test_no_request_without_picks(self):
        module = self.configured()
        sent, _ = self.run_why(module, [])
        self.assertEqual(sent, [])

    def test_a_configured_run_asks_the_configured_model_and_applies_the_answer(self):
        module = self.configured()
        rows = picks()
        reply = model_reply({"acme/widget": " Handy for small tools. ", "acme/gadget": ""})
        sent, err = self.run_why(module, rows, reply=reply)
        self.assertEqual(len(sent), 1)
        request, kwargs = sent[0]
        self.assertEqual(request.full_url, ENRICH["base_url"] + "/chat/completions")
        body = json.loads(request.data.decode())
        self.assertEqual(body["model"], "example-model")
        self.assertEqual(request.get_header("Authorization"), f"Bearer {SECRET}")
        self.assertEqual(rows[0]["why"], "Handy for small tools.")
        self.assertTrue(rows[0]["why_enriched"])
        self.assertNotIn("why", rows[1], "an empty answer must not overwrite the plain text")
        self.assertIn("1/2 top picks enriched", err)

    def test_the_audience_setting_is_what_the_prompt_addresses(self):
        module = self.configured(audience="a documentation maintainer")
        sent, _ = self.run_why(module, picks(), reply=model_reply({}))
        prompt = json.loads(sent[0][0].data.decode())["messages"][0]["content"]
        self.assertIn("for a documentation maintainer", prompt)

    def test_the_default_audience_is_generic(self):
        module = self.configured()
        sent, _ = self.run_why(module, picks(), reply=model_reply({}))
        prompt = json.loads(sent[0][0].data.decode())["messages"][0]["content"]
        self.assertIn("for a software developer", prompt)

    def test_only_the_top_ten_picks_are_sent(self):
        module = self.configured()
        many = [{"full_name": f"acme/r{i}", "stars": i, "language": "", "description": ""} for i in range(15)]
        sent, _ = self.run_why(module, many, reply=model_reply({}))
        prompt = json.loads(sent[0][0].data.decode())["messages"][0]["content"]
        self.assertIn("acme/r9", prompt)
        self.assertNotIn("acme/r10", prompt)

    def test_a_failed_request_keeps_the_plain_rows_and_never_prints_the_key(self):
        module = self.configured()
        rows = picks()
        sent, err = self.run_why(module, rows, reply=RuntimeError(f"upstream said no to {SECRET}"))
        self.assertEqual(len(sent), 1)
        self.assertNotIn("why", rows[0])
        self.assertIn("keeping deterministic text", err)
        self.assertNotIn(SECRET, err, "an error that echoes the key must not reach the log")

    def test_an_answer_that_is_not_json_keeps_the_plain_rows(self):
        module = self.configured()
        rows = picks()
        reply = FakeResponse({"choices": [{"message": {"content": "sorry, no"}}]})
        self.run_why(module, rows, reply=reply)
        self.assertNotIn("why", rows[0])

    def test_answers_for_repos_that_were_not_asked_about_are_ignored(self):
        module = self.configured()
        rows = picks()
        self.run_why(module, rows, reply=model_reply({"someone/else": "injected", "acme/widget": "fine"}))
        self.assertEqual(rows[0]["why"], "fine")
        self.assertNotIn("injected", json.dumps(rows))

    def test_the_key_is_not_printed_on_success_either(self):
        module = self.configured()
        _, err = self.run_why(module, picks(), reply=model_reply({"acme/widget": "ok"}))
        self.assertNotIn(SECRET, err)


class EnrichExampleTests(SettingsCase):
    def test_the_example_file_lists_the_new_settings(self):
        from test_settings import EXAMPLE

        text = EXAMPLE.read_text(encoding="utf-8")
        for key in ("enrich_limit", "base_url", "api_key_env", "audience"):
            self.assertIn(key, text)


if __name__ == "__main__":
    unittest.main()
