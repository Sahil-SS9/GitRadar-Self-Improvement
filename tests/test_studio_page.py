"""GitRadar Studio's pages, opened in a real headless browser.

The server tests prove the data; these prove the page draws it. Each test serves the Studio from the same
throwaway install the server tests use, opens a page in headless Chrome, and reads the text it drew. A page
that throws is drawn as "This page could not be shown", so that sentence is the failure these look for.

Chrome is driven over its DevTools pipe (--remote-debugging-pipe: JSON messages ending in a NUL byte, on
file descriptors 3 and 4), so nothing beyond the standard library is needed. The page keeps a connection
open, so Chrome's own --dump-dom never returns; reading the drawn text through the pipe does.

A browser is needed: CHROME names one, otherwise the usual names are looked for on the PATH. With none,
the tests are skipped and say why (GitHub's Ubuntu runners have Chrome, so CI runs them).
"""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from test_studio import StudioCase

BROKEN = "This page could not be shown"


def find_chrome():
    named = os.environ.get("CHROME")
    if named:
        return named
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        path = shutil.which(name)
        if path:
            return path
    return None


CHROME = find_chrome()


class Browser:
    """One headless Chrome, driven over the DevTools pipe."""

    def __init__(self, chrome):
        self.profile = tempfile.mkdtemp(prefix="gitradar-chrome-")
        to_chrome_r, self.to_chrome = os.pipe()
        self.from_chrome, from_chrome_w = os.pipe()
        # The child must see the pipe ends as file descriptors 3 (it reads) and 4 (it writes). Copy both out
        # of the way first, since either may already sit on 3 or 4, and keep 3 and 4 open past exec.
        def wire():
            reads, writes = os.dup(to_chrome_r), os.dup(from_chrome_w)
            os.dup2(reads, 3)
            os.dup2(writes, 4)
            os.close(reads)
            os.close(writes)
        self.proc = subprocess.Popen(
            [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
             # A framed page stays in its parent's process, so its frame can be read through the parent.
             "--disable-site-isolation-trials", "--disable-features=IsolateOrigins,site-per-process",
             "--remote-debugging-pipe", f"--user-data-dir={self.profile}", "about:blank"],
            pass_fds=tuple(sorted({3, 4, to_chrome_r, from_chrome_w})), preexec_fn=wire,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(to_chrome_r)
        os.close(from_chrome_w)
        self.buffer = b""
        self.next_id = 0

    def send(self, method, params=None, session=None):
        self.next_id += 1
        message = {"id": self.next_id, "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        os.write(self.to_chrome, json.dumps(message).encode() + b"\0")
        while True:
            while b"\0" not in self.buffer:
                chunk = os.read(self.from_chrome, 65536)
                if not chunk:
                    raise RuntimeError("Chrome closed the DevTools pipe")
                self.buffer += chunk
            raw, self.buffer = self.buffer.split(b"\0", 1)
            reply = json.loads(raw)
            if reply.get("id") == self.next_id:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error']}")
                return reply.get("result", {})

    def open(self, url):
        """A tab on url; returns the session that drives it."""
        target = self.send("Target.createTarget", {"url": url})["targetId"]
        return self.send("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]

    def evaluate(self, session, expression, context=None):
        params = {"expression": expression, "returnByValue": True, "awaitPromise": True}
        if context is not None:
            params["contextId"] = context
        result = self.send("Runtime.evaluate", params, session)
        if "exceptionDetails" in result:
            raise RuntimeError(f"{expression[:60]}: {result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def frame_context(self, session, wait=20):
        """A script context inside the tab's first child frame, once that frame exists."""
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            children = self.send("Page.getFrameTree", {}, session)["frameTree"].get("childFrames") or []
            # Wait for the frame's own page: a world made on its first blank document dies on navigation.
            if children and children[0]["frame"].get("url", "").startswith("http"):
                time.sleep(0.5)
                frame = children[0]["frame"]["id"]
                return self.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": "test"},
                                 session)["executionContextId"]
            time.sleep(0.25)
        raise AssertionError("the frame never appeared")

    def drawn(self, session, context=None, wait=20):
        """The text drawn into the main area, once there is some (and the first render has settled)."""
        deadline = time.monotonic() + wait
        text = ""
        while time.monotonic() < deadline:
            text = self.evaluate(session, "(document.querySelector('main') || {}).innerText || ''", context) or ""
            if text.strip():
                time.sleep(0.5)
                return self.evaluate(session, "document.querySelector('main').innerText", context) or text
            time.sleep(0.25)
        return text

    def text_of(self, url, wait=20):
        """The text the page at url has drawn into its main area, once it has drawn some."""
        return self.drawn(self.open(url), wait=wait)

    def close(self):
        try:
            self.send("Browser.close")
        except (OSError, RuntimeError):
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        os.close(self.to_chrome)
        os.close(self.from_chrome)
        shutil.rmtree(self.profile, True)


@unittest.skipUnless(CHROME, "no Chrome or Chromium found; set CHROME to run the page tests")
class PageTests(StudioCase):
    def setUp(self):
        super().setUp()
        self.server = self.module.make_server(self.studio, 0, token="tok")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.browser = Browser(CHROME)
        self.addCleanup(self.browser.close)

    def page(self, route):
        text = self.browser.text_of(f"http://127.0.0.1:{self.port}/#/{route}")
        self.assertTrue(text.strip(), f"#/{route}: the Studio drew nothing")
        return text

    def test_home_draws_with_a_library_refresh(self):
        text = self.page("home")
        self.assertNotIn(BROKEN, text)
        self.assertIn("3 repos added this morning", text)

    def test_home_draws_before_the_library_has_ever_been_refreshed(self):
        # A new install: the radar has run, but the library has no log of any refresh yet.
        os.remove(os.path.join(self.root, "wiki", "log.md"))
        text = self.page("home")
        self.assertNotIn(BROKEN, text)
        self.assertIn("No library refresh yet", text)

    def test_every_page_draws_before_the_library_has_ever_been_refreshed(self):
        os.remove(os.path.join(self.root, "wiki", "log.md"))
        for route in ("today", "ideas", "library", "search", "collections", "interests", "activity", "settings"):
            with self.subTest(route=route):
                self.assertNotIn(BROKEN, self.page(route))


@unittest.skipUnless(CHROME, "no Chrome or Chromium found; set CHROME to run the page tests")
class SandboxedFrameTests(StudioCase):
    """The studio inside a sandboxed frame, as Hermes Desktop shows it (the SDK's SandboxedFrame gives
    the page an opaque origin and allows scripts and forms only)."""

    def setUp(self):
        super().setUp()
        self.server = self.module.make_server(self.studio, 0, token="tok")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.browser = Browser(CHROME)
        self.addCleanup(self.browser.close)
        # The page around the frame is served from this machine too, as the desktop app is local: Chrome
        # refuses to let a page that is not local (a data: URL, a website) frame a loopback address.
        parent = ("<!doctype html><body style=margin:0><script>window.asked=[];"
                  "addEventListener('message', e => asked.push(e.data))</script>"
                  f"<iframe sandbox='allow-scripts allow-forms' style='width:1280px;height:800px;border:0' "
                  f"src='http://127.0.0.1:{self.port}/#/today'></iframe>").encode()

        class Parent(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(parent)))
                self.end_headers()
                self.wfile.write(parent)

            def log_message(self, format, *args):  # noqa: A002 - quiet
                pass

        around = ThreadingHTTPServer(("127.0.0.1", 0), Parent)
        threading.Thread(target=around.serve_forever, daemon=True).start()
        self.addCleanup(around.server_close)
        self.addCleanup(around.shutdown)
        self.tab = self.browser.open(f"http://127.0.0.1:{around.server_address[1]}/")
        self.frame = self.browser.frame_context(self.tab)

    def test_the_studio_draws_inside_the_sandbox(self):
        text = self.browser.drawn(self.tab, self.frame)
        self.assertNotIn(BROKEN, text)
        self.assertIn("owner/repo1", text)

    def test_a_mark_made_inside_the_sandbox_reaches_the_server(self):
        self.browser.drawn(self.tab, self.frame)
        self.browser.evaluate(self.tab, "[...document.querySelectorAll('button.markbtn')]"
                                        ".find(b => /Useful/.test(b.innerText)).click()", self.frame)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not self.studio.marks():
            time.sleep(0.25)
        self.assertEqual(self.studio.marks().get("owner/repo1", {}).get("m"), "useful")

    def test_a_new_tab_link_asks_the_page_around_it_to_open_it(self):
        self.browser.drawn(self.tab, self.frame)
        url = self.browser.evaluate(self.tab, "(() => { const a = document.querySelector('a[target=\"_blank\"]');"
                                              " a.click(); return a.href })()", self.frame)
        self.assertTrue(url.startswith("https://"), url)
        deadline = time.monotonic() + 5
        asked = []
        while time.monotonic() < deadline and not asked:
            asked = self.browser.evaluate(self.tab, "window.asked") or []
            time.sleep(0.1)
        self.assertEqual(asked, [{"type": "gitradar-studio:open", "url": url}])


if __name__ == "__main__":
    unittest.main()
