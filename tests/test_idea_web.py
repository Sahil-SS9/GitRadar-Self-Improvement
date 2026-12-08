"""The web lane, through main(), with the MCP transport faked.

The fake speaks the real sequence (initialize, initialized, tools/call) and
returns real-shaped SSE, so what is tested is our side of the wire: the session
header, the site:github.com prefix, repository-only rows, typed outcomes, and
that a lane which is off writes nothing.
"""

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from test_gitradar import ROOT, load_module
from test_idea_check_live import FakeGitHub, item

INDEX = "scripts/gitradar-index.py"
TOKEN_NAME = "GITRADAR_TEST_WEB_TOKEN"


class FakeMCP:
    """A SlopSearX stand-in: same handshake, same envelope, controlled answers."""

    def __init__(self, results=None, status=200, fail_initialize=False):
        self.results = results if results is not None else []
        self.status = status
        self.fail_initialize = fail_initialize
        self.calls = []
        self.headers = []

    class Answer:
        def __init__(self, status, headers, body):
            self.status = status
            self.headers = headers
            self.body = body.encode()

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *rest):
            return None

    def __call__(self, request, timeout=None):
        import urllib.error
        url = request.full_url if hasattr(request, "full_url") else str(request)
        headers = dict(request.headers)
        body = json.loads(request.data.decode()) if request.data else {}
        self.headers.append((body.get("method"), headers))
        if self.status != 200:
            raise urllib.error.HTTPError(url, self.status, "no", {}, None)
        method = body.get("method")
        if method == "initialize":
            if self.fail_initialize:
                return self.Answer(200, {}, "event: message\ndata: {\"jsonrpc\":\"2.0\"}\n\n")
            return self.Answer(200, {"Mcp-Session-Id": "session-1"},
                               'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":'
                               '{"protocolVersion":"2025-06-18","serverInfo":{"name":"fake"}}}\n\n')
        if method == "notifications/initialized":
            return self.Answer(202, {}, "")
        if method == "tools/call":
            self.calls.append(body["params"]["arguments"])
            payload = {"query": body["params"]["arguments"]["query"], "results": self.results}
            return self.Answer(200, {}, "event: message\ndata: " + json.dumps(
                {"jsonrpc": "2.0", "id": 2,
                 "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}) + "\n\n")
        return self.Answer(400, {}, "")


class WebCase(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.folder = tempfile.mkdtemp(prefix="gitradar-web-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.settings = os.path.join(self.folder, "settings.json")
        with open(ROOT / "config" / "settings.example.json", encoding="utf-8") as handle:
            settings = json.load(handle)
        settings["paths"] = {"data_dir": os.path.join(self.folder, "data"),
                             "output_dir": os.path.join(self.folder, "out")}
        settings["index"] = {"db_path": os.path.join(self.folder, "index.sqlite")}
        settings["meaning"] = {"enabled": False}
        settings["phrases"] = {"enabled": False}
        settings["meaning"] = {"enabled": False}
        settings["web"] = {"enabled": True, "url": "http://127.0.0.1:8088/mcp",
                           "token_env": TOKEN_NAME, "timeout": 5, "max_searches": 5, "limit": 10}
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        os.makedirs(os.path.join(self.folder, "data"), exist_ok=True)
        env = mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                           TOKEN_NAME: "invented-web-token"})
        env.start()
        self.addCleanup(env.stop)
        self.module = load_module("web_probe", INDEX, argv=["probe", "--settings", self.settings])
        self.module.write_index(os.path.join(self.folder, "index.sqlite"), {}, [], embedder=None)

    def run_main(self, mcp, github=None, idea="a filesystem for local notes"):
        github = github or FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        out, err = io.StringIO(), io.StringIO()

        def opener(request, timeout=None):
            url = request.full_url if hasattr(request, "full_url") else str(request)
            if "8088" in url:
                return mcp(request, timeout=timeout)
            return github(request, timeout=timeout)

        with mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out), redirect_stderr(err):
            code = self.module.main([str(ROOT / INDEX), "idea-check", idea, "--json",
                                     "--settings", self.settings])
        self.assertEqual(code, 0, err.getvalue())
        return json.loads(out.getvalue()), github


def result(url, title="A repo"):
    return {"title": title, "url": url, "snippet": "does the thing"}


class WebLaneTests(WebCase):
    def test_only_repositories_become_rows(self):
        mcp = FakeMCP(results=[result("https://github.com/Acme/Tool"),
                               result("https://github.com/acme/tool/issues/4"),
                               result("https://gist.github.com/acme/abc123"),
                               result("https://github.com/topics/filesystem"),
                               result("https://github.com/Someone/Else/tree/main/src"),
                               result("https://example.com/acme/tool")])
        answer, _ = self.run_main(mcp)
        names = [row["full_name"] for row in answer["parts"]["exists"]]
        self.assertEqual(names, ["acme/tool"])
        self.assertIn("web search", answer["parts"]["exists"][0]["sources"])

    def test_each_phrase_is_searched_as_written_on_the_github_engine(self):
        mcp = FakeMCP(results=[])
        self.run_main(mcp, idea="local files, semantic view")
        self.assertTrue(mcp.calls)
        for call in mcp.calls:
            self.assertNotIn("site:", call["query"], call["query"])
            self.assertEqual(call.get("engines"), ["github"], call)
        self.assertLessEqual(len(mcp.calls), 5)

    def test_the_session_header_is_sent_after_initialize(self):
        mcp = FakeMCP(results=[])
        self.run_main(mcp, idea="local files, semantic view")
        # Every tools/call carries the session id initialize handed out.
        calls = [(method, headers) for method, headers in mcp.headers if method == "tools/call"]
        self.assertTrue(calls)
        for _method, headers in calls:
            named = {name.lower(): value for name, value in headers.items()}
            self.assertEqual(named.get("mcp-session-id"), "session-1", headers)

    def test_a_refusal_is_reported_as_a_refusal(self):
        mcp = FakeMCP(status=401)
        answer, _ = self.run_main(mcp)
        self.assertEqual(answer["web"]["state"], "refused")
        self.assertNotEqual(answer["web"]["state"], "ok")

    def test_no_token_is_unavailable_and_makes_no_call(self):
        mcp = FakeMCP(results=[])
        with mock.patch.dict(os.environ, {TOKEN_NAME: ""}):
            answer, _ = self.run_main(mcp)
        self.assertEqual(answer["web"]["state"], "unavailable")
        self.assertEqual(mcp.calls, [])

    def test_an_unreachable_server_is_unavailable_not_empty(self):
        class Down:
            def __call__(self, request, timeout=None):
                import urllib.error
                raise urllib.error.URLError("connection refused")
        answer, _ = self.run_main(Down())
        self.assertEqual(answer["web"]["state"], "unavailable")

    def test_with_the_lane_off_there_is_no_web_key_at_all(self):
        settings = json.load(open(self.settings, encoding="utf-8"))
        settings["web"]["enabled"] = False
        json.dump(settings, open(self.settings, "w", encoding="utf-8"))
        mcp = FakeMCP(results=[result("https://github.com/acme/tool")])
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "invented-test-value",
                                          TOKEN_NAME: "invented-web-token"}):
            module = load_module("web_probe_off", INDEX,
                                 argv=["probe", "--settings", self.settings])
        github = FakeGitHub(search=(200, {"items": [], "total_count": 0}))
        out = io.StringIO()

        def opener(request, timeout=None):
            return github(request, timeout=timeout)

        with mock.patch("urllib.request.urlopen", opener), \
             mock.patch.object(sys, "argv", [str(ROOT / INDEX), "--settings", self.settings]), \
             redirect_stdout(out):
            code = module.main([str(ROOT / INDEX), "idea-check", "anything at all", "--json",
                                "--settings", self.settings])
        self.assertEqual(code, 0)
        answer = json.loads(out.getvalue())
        self.assertNotIn("web", answer)
        self.assertEqual(mcp.calls, [])


class RepoFromUrlTests(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "web_module", os.path.join(ROOT, "scripts", "gitradar-web.py"))
        self.web = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.web)

    def test_repository_pages_are_rows(self):
        self.assertEqual(self.web.repo_from_url("https://github.com/Acme/Tool/"), "acme/tool")
        self.assertEqual(self.web.repo_from_url("https://www.github.com/acme/tool"), "acme/tool")

    def test_files_issues_gists_and_topics_are_not_rows(self):
        for url in ("https://github.com/acme/tool/blob/main/x.py",
                    "https://github.com/acme/tool/issues",
                    "https://gist.github.com/acme/1234",
                    "https://github.com/topics/filesystem",
                    "https://github.com/acme",
                    "https://example.com/acme/tool"):
            self.assertIsNone(self.web.repo_from_url(url), url)


if __name__ == "__main__":
    unittest.main()
