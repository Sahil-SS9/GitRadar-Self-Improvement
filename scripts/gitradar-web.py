#!/usr/bin/env python3
"""The web lane: a search through the local SlopSearX MCP server.

The server speaks MCP over streamable HTTP: initialize, one
notifications/initialized carrying the session id it answered with, then
tools/call slopsearx_search. Every connection is short and read-only; the token
is sent as a bearer header and is never written down here - the settings carry
the *name* of the environment variable that holds it.

What comes back is search-engine results. Only GitHub *repositories* are rows
for us: an issue, a gist, a topic page or a profile is not a project.
"""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_TIMEOUT = 15.0
# The engine is asked for directly. A "site:github.com" prefix makes SlopSearX's
# github engine answer nothing at all (measured 08/12/2026: 0 results with the
# prefix, 5 without), so the phrase goes as written and the engine does the work.
TOOL = "slopsearx_search_targeted"
ENGINE = "github"

# github.com paths whose first segment is not an owner.
NOT_AN_OWNER = frozenset("""
about apps collections contact discussions enterprise events explore features gists
issues join login marketplace new notifications orgs organizations pricing pulls search
security settings site sponsors topics trending users
""".split())


class WebUnavailable(Exception):
    """The server cannot be reached, or there is no token to reach it with."""


class WebRefused(Exception):
    """The server answered, and said no."""


def repo_from_url(url):
    """'https://github.com/Owner/Name/tree/x' -> 'owner/name', or None.

    Only a repository is a row: anything with a third path segment, and any
    page whose first segment is a site area rather than a person or org, is
    dropped rather than guessed at.
    """
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) != 2:
        return None
    owner, name = segments[0].lower(), segments[1].lower()
    if owner in NOT_AN_OWNER or not owner or not name:
        return None
    if name.endswith(".git"):
        name = name[:-4]
    if "." in name or name in ("", "."):
        # github.com/owner/repo.md is a file view, not a repository page.
        return None
    return f"{owner}/{name}"


class WebSearch:
    """One MCP session per search; short, sequential, and never retried blindly."""

    def __init__(self, url, token="", timeout=DEFAULT_TIMEOUT, limit=10, opener=None):
        self.url = url
        self.token = token
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.limit = int(limit or 10)
        self.opener = opener or urllib.request.urlopen
        self.session = ""

    def _post(self, body, extra=None, timeout=None):
        """The open answer, or a typed refusal; the caller reads what it needs."""
        request = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST")
        request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json, text/event-stream")
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        for name, value in (extra or {}).items():
            request.add_header(name, value)
        try:
            return self.opener(request, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as error:
            if error.code in (401, 403, 429):
                raise WebRefused(f"HTTP {error.code}") from error
            raise WebUnavailable(f"HTTP {error.code}") from error
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            raise WebUnavailable(str(error)) from error

    @staticmethod
    def _payload(raw):
        if not raw.strip():
            return {}
        if raw.lstrip().startswith("{"):
            try:
                return json.loads(raw)
            except ValueError:
                return {}
        data = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        for chunk in reversed(data):
            try:
                return json.loads(chunk)
            except ValueError:
                continue
        return {}

    def _open_session(self, timeout=None):
        with self._post({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "gitradar", "version": "1"}}},
                timeout=timeout) as answer:
            # The one header this program reads: the session id the server hands
            # out, needed to address the same session on the next request.
            lowered = {name.lower(): value for name, value in dict(answer.headers).items()}
            self.session = lowered.get("mcp-session-id", "")
            body = self._payload(answer.read().decode("utf-8", "replace"))
        if "result" not in body:
            raise WebUnavailable(f"initialize answered without a result: {str(body)[:120]}")
        if self.session:
            with self._post({"jsonrpc": "2.0", "method": "notifications/initialized"},
                            {"Mcp-Session-Id": self.session}, timeout=timeout):
                pass

    def search(self, query, timeout=None):
        """(rows, outcome) for one query; never an empty list dressed as success.

        ``timeout`` is what is left of the answer's clock, so a call that would
        overrun it is cut at the window rather than after it.
        """
        if not self.token:
            return [], {"state": "unavailable", "detail": "no token in the environment"}
        try:
            self._open_session(timeout)
            with self._post({
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": TOOL, "arguments": {"query": query, "engines": [ENGINE],
                                                           "limit": self.limit}}},
                    {"Mcp-Session-Id": self.session} if self.session else None,
                    timeout=timeout) as answer:
                raw = answer.read().decode("utf-8", "replace")
        except WebUnavailable as error:
            return [], {"state": "unavailable", "detail": str(error)}
        except WebRefused as error:
            return [], {"state": "refused", "detail": str(error)}
        body = self._payload(raw)
        if body.get("error"):
            return [], {"state": "failed", "detail": str(body["error"])[:160]}
        try:
            rows = rows_from_answer(raw)
        except WebUnavailable as error:
            return [], {"state": "failed", "detail": str(error)}
        return rows, {"state": "ok", "detail": f"{len(rows)} repositories"}


def rows_from_answer(raw):
    """Repository rows out of one recorded MCP answer.

    The text block holds JSON as a *string* - escaped quotes and \n inside it -
    so it is parsed a second time rather than scraped. An answer with no result
    content is an error: it says nothing about the search, and an empty list
    would read as "the web has nothing".
    """
    body = WebSearch._payload(raw)
    if body.get("error"):
        raise WebUnavailable(str(body["error"])[:160])
    try:
        text = body["result"]["content"][0]["text"]
    except (KeyError, IndexError, TypeError):
        raise WebUnavailable("the answer had no content block")
    try:
        payload = json.loads(text)
    except (TypeError, ValueError) as error:
        raise WebUnavailable("the content block was not JSON") from error
    results = payload.get("results")
    if not isinstance(results, list):
        raise WebUnavailable("the answer had no results list")
    rows, seen = [], set()
    for result in results:
        if not isinstance(result, dict):
            continue
        name = repo_from_url(result.get("url") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        rows.append({"full_name": name,
                     "description": (result.get("snippet") or "")[:200],
                     "stars": None, "sources": "web search"})
    return rows


def token_from(settings, environ=None):
    """The token from the environment variable the settings name, or ''."""
    name = settings.get("web.token_env") or ""
    if not name:
        return ""
    return (environ or os.environ).get(name, "") or ""
