"""Stage 4a: a redirect is refused, so the login never follows it to another host (S05).

Python's own ``urlopen`` follows a redirect and keeps the Authorization header,
so a redirect to another host would hand over the login. The demand module
fetches through one opener that refuses every redirect. Two checks: the real
opener against two local servers (the second must receive nothing), and the
command path, where a redirect is a typed failure and never an ok answer.
"""

import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from demand_harness import CommandCase, refusal
from test_gitradar import load_module


class _Recorder(BaseHTTPRequestHandler):
    seen = None

    def do_GET(self):
        type(self).seen.append((self.path, self.headers.get("Authorization")))
        if self.path.startswith("/start"):
            self.send_response(302)
            self.send_header("Location", self.server.target)
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


def _serve(seen, target=None):
    handler = type("Handler", (_Recorder,), {"seen": seen})
    server = HTTPServer(("127.0.0.1", 0), handler)
    server.target = target
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class RealOpenerTests(CommandCase):
    def test_the_opener_does_not_follow_a_redirect_or_send_the_login_on(self):
        first_seen, second_seen = [], []
        second = _serve(second_seen)
        first = _serve(first_seen, f"http://127.0.0.1:{second.server_port}/landed")
        self.addCleanup(first.shutdown)
        self.addCleanup(second.shutdown)
        request = urllib.request.Request(f"http://127.0.0.1:{first.server_port}/start",
                                         headers={"Authorization": "Bearer secret"})
        # The module's own refusing handler, with no proxy: a proxy variable (the offline
        # guard sets one) would otherwise route 127.0.0.1 away from the local servers.
        local = urllib.request.build_opener(urllib.request.ProxyHandler({}), self.module._NoRedirect)
        with mock.patch.object(self.module, "OPENER", local), \
                self.assertRaises(urllib.error.HTTPError) as caught:
            self.module._open(request, 5)
        caught.exception.close()
        self.assertEqual(caught.exception.code, 302)
        self.assertEqual(len(first_seen), 1)
        self.assertEqual(second_seen, [], "the redirect was followed")


class CommandPathTests(CommandCase):
    def test_a_redirect_is_a_typed_failure_never_ok(self):
        redirect = urllib.error.HTTPError("https://api.github.com/x", 302, "Found",
                                          {"Location": "https://evil.example/"}, None)
        code, out, _, requests = self.command([redirect])
        line = [l for l in out.splitlines() if l.startswith("github_issues:")][0]
        self.assertIn("failed (redirect_refused)", line)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.db_rows("coverage")[0]["reason"], "redirect_refused")
        self.assertEqual(len(requests), 1, "a refused redirect must not be retried or followed")

    def test_the_command_never_reaches_urlopen_directly(self):
        # urlopen follows redirects; only the module's own opener may be used.
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("urlopen was used")):
            module = load_module("demand_redirect_probe", "scripts/gitradar-demand.py", argv=["probe"], testcase=self)
            with mock.patch.object(module.OPENER, "open", side_effect=urllib.error.URLError("stop")) as opener:
                with self.assertRaises(module._Refused):
                    module.request_body("https://api.github.com/search/issues?q=x", "t")
            opener.assert_called_once()


if __name__ == "__main__":
    unittest.main()
