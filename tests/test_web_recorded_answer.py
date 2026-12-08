"""The web lane on a real answer.

The fixture is one recorded MCP response: an SSE frame whose text block holds
escaped JSON with a `results` list. The lane reads it, keeps the repositories
and drops everything else - proved on those bytes, not on a hand-built dict.
"""

import importlib.util
import json
import os
import unittest

from test_gitradar import ROOT

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "slopsearx-github.json")


def load_web():
    spec = importlib.util.spec_from_file_location("web_real", os.path.join(ROOT, "scripts", "gitradar-web.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RecordedAnswerTests(unittest.TestCase):
    def setUp(self):
        self.web = load_web()
        with open(FIXTURE, encoding="utf-8") as handle:
            self.recorded = json.load(handle)

    def test_the_recorded_answer_is_the_shape_the_lane_expects(self):
        body = self.recorded["body"]
        self.assertIn("event: message", body)
        payload = self.web.WebSearch._payload(body)
        text = payload["result"]["content"][0]["text"]
        decoded = json.loads(text)
        self.assertIn("results", decoded)
        self.assertTrue(decoded["results"], "the recorded answer has no results")

    def test_repositories_come_out_of_the_recorded_answer(self):
        rows = self.web.rows_from_answer(self.recorded["body"])
        self.assertTrue(rows, "no rows came out of a real answer")
        for row in rows:
            self.assertRegex(row["full_name"], r"^[a-z0-9_.-]+/[a-z0-9_.-]+$")
            self.assertEqual(row["sources"], "web search")
        self.assertGreaterEqual(len(rows), 3)

    def test_the_same_repo_twice_is_one_row(self):
        payload = self.web.WebSearch._payload(self.recorded["body"])
        text = json.loads(payload["result"]["content"][0]["text"])
        first = text["results"][0]
        text["results"] = [first, dict(first), dict(first, url=first["url"] + "/issues/2")]
        body = "event: message\ndata: " + json.dumps(
            {"jsonrpc": "2.0", "id": 2,
             "result": {"content": [{"type": "text", "text": json.dumps(text)}]}}) + "\n\n"
        rows = self.web.rows_from_answer(body)
        self.assertEqual(len(rows), 1, rows)

    def test_a_failed_answer_is_not_read_as_an_empty_one(self):
        with self.assertRaises(self.web.WebUnavailable):
            self.web.rows_from_answer("event: message\ndata: {\"jsonrpc\":\"2.0\"}\n\n")


class QueryShapeTests(unittest.TestCase):
    """The engine wants a plain phrase; a site: filter makes it answer nothing."""

    def setUp(self):
        self.web = load_web()

    def test_the_lane_asks_the_github_engine_for_the_phrase_as_written(self):
        calls = []

        class Answer:
            status = 200
            headers = {"Mcp-Session-Id": "s1"}

            def __init__(self, body):
                self.body = body.encode()

            def read(self):
                return self.body

            def __enter__(self):
                return self

            def __exit__(self, *rest):
                return None

        def opener(request, timeout=None):
            body = json.loads(request.data.decode())
            calls.append(body)
            if body.get("method") == "initialize":
                return Answer('event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n')
            if body.get("method") == "notifications/initialized":
                return Answer("")
            return Answer('event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"content":'
                          '[{"type":"text","text":"{\\"results\\":[]}"}]}}\n\n')

        searcher = self.web.WebSearch("http://127.0.0.1:8088/mcp", token="invented",
                                      timeout=5, limit=10, opener=opener)
        searcher.search("local file manager agent")
        tool = [call for call in calls if call.get("method") == "tools/call"]
        self.assertTrue(tool, "no tools/call was made")
        name = tool[0]["params"]["name"]
        arguments = tool[0]["params"]["arguments"]
        self.assertEqual(name, "slopsearx_search_targeted", name)
        self.assertEqual(arguments.get("engines"), ["github"], arguments)
        self.assertNotIn("site:", arguments["query"])
        self.assertEqual(arguments["query"], "local file manager agent")


if __name__ == "__main__":
    unittest.main()
