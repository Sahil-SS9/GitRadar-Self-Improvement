#!/usr/bin/env python3
"""The registries lane: Hacker News, crates.io and npm, asked beside GitHub's own search.

Many small projects are shown on Hacker News or published to a package registry
long before GitHub's search ranks them, so a GitHub-only search cannot see them.
This lane asks those places with the same short terms the GitHub searches use and
keeps only the GitHub repositories they point at. It sends no credential: all
three answer anonymous, read-only searches. It names itself in a User-Agent, as
crates.io asks, and keeps crates.io to one request a second, which is that
service's published limit for automated clients.

Every call is short and bounded by the caller's clock. A service that fails is
reported by name; it never turns into an empty list that reads as "nothing exists".
"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

USER_AGENT = "gitradar-idea-check/1 (+https://github.com/Sahil-SS9/GitRadar-Self-Improvement)"
DEFAULT_TIMEOUT = 6.0

# What each service is called in a row's sources, and the address it is asked at.
LABELS = {"hackernews": "hacker news", "crates": "crates.io", "npm": "npm"}
KNOWN = tuple(LABELS)
# The least time between two calls to one service, in seconds. crates.io publishes
# one request a second for automated clients. npm publishes no number but still refused
# (HTTP 429) about one call in three at half a second apart, so it gets a second too:
# sixteen terms then take as long as crates.io's, inside the search window.
GAP = {"hackernews": 0.0, "crates": 1.0, "npm": 1.0}

GITHUB_REPO = re.compile(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", re.IGNORECASE)
NOT_AN_OWNER = frozenset("""
about apps collections contact discussions enterprise events explore features gists
issues join login marketplace new notifications orgs organizations pricing pulls search
security settings site sponsors topics trending users
""".split())


class RegistryFailed(Exception):
    """A service answered with something that is not a search result."""


def parse_sources(text):
    """'hackernews, crates' -> ['hackernews', 'crates']; an unknown name raises ValueError."""
    names = [part.strip().lower() for part in str(text or "").split(",") if part.strip()]
    unknown = [name for name in names if name not in LABELS]
    if unknown:
        raise ValueError(f"unknown registries: {', '.join(unknown)} (known: {', '.join(KNOWN)})")
    return list(dict.fromkeys(names))


def repo_of(url):
    """'git+https://github.com/Acme/Tool.git' -> 'acme/tool'; anything that is not a repo -> None.

    Only the repository itself counts: an issue, a pull request or a file view is a
    page about a repository, not a link to it, and a gist or a profile is not one.
    """
    text = url or ""
    match = GITHUB_REPO.search(text)
    if not match:
        return None
    before = text[:match.start()].lower()
    subdomain = re.split(r"//|@", before)[-1] if before else ""
    if subdomain not in ("", "www."):
        return None                                   # gist.github.com and friends
    rest = text[match.end():]
    if rest and not (rest[0] in "?#" or rest.strip("/") == "" or rest.startswith("/tree/")):
        return None
    owner, name = match.group(1).lower(), match.group(2).lower()
    if name.endswith(".git"):
        name = name[:-4]
    name = name.rstrip(".")
    if not owner or not name or owner in NOT_AN_OWNER:
        return None
    return f"{owner}/{name}"


def first_repo(text):
    """The first repository linked anywhere in a block of text (a story's own words)."""
    for token in re.findall(r"(?:https?://|git@)[^\s\"'<>)]+", text or ""):
        name = repo_of(token.rstrip(".,;"))
        if name:
            return name
    return None


def _loads(raw):
    try:
        return json.loads(raw)
    except (TypeError, ValueError) as error:
        raise RegistryFailed("the answer was not JSON") from error


def rows_from(source, raw):
    """GitHub repository rows out of one service's answer, in the service's own order."""
    payload = _loads(raw)
    if not isinstance(payload, dict):
        raise RegistryFailed("the answer was not a search result")
    found = []
    if source == "hackernews":
        hits = payload.get("hits")
        if not isinstance(hits, list):
            raise RegistryFailed("the answer had no hits list")
        for hit in hits:
            if isinstance(hit, dict):
                found.append((repo_of(hit.get("url") or "") or first_repo(hit.get("story_text") or ""),
                              hit.get("title") or ""))
    elif source == "crates":
        crates = payload.get("crates")
        if not isinstance(crates, list):
            raise RegistryFailed("the answer had no crates list")
        for crate in crates:
            if isinstance(crate, dict):
                found.append((repo_of(crate.get("repository") or "") or
                              repo_of(crate.get("homepage") or ""),
                              crate.get("description") or ""))
    elif source == "npm":
        objects = payload.get("objects")
        if not isinstance(objects, list):
            raise RegistryFailed("the answer had no objects list")
        for item in objects:
            package = (item or {}).get("package") if isinstance(item, dict) else None
            if isinstance(package, dict):
                links = package.get("links") or {}
                found.append((repo_of(links.get("repository") or "") or
                              repo_of(links.get("homepage") or ""),
                              package.get("description") or ""))
    else:
        raise RegistryFailed(f"unknown registry {source}")
    rows, seen = [], set()
    for name, description in found:
        if not name or name in seen:
            continue
        seen.add(name)
        rows.append({"full_name": name, "description": str(description)[:200],
                     "stars": None, "sources": LABELS[source]})
    return rows


def address(source, query, limit):
    quoted = urllib.parse.quote(query)
    if source == "hackernews":
        return f"https://hn.algolia.com/api/v1/search?tags=story&hitsPerPage={limit}&query={quoted}"
    if source == "crates":
        return f"https://crates.io/api/v1/crates?per_page={limit}&q={quoted}"
    return f"https://registry.npmjs.org/-/v1/search?size={limit}&text={quoted}"


class Registries:
    """One search asks every named service at once; crates.io keeps its own pace."""

    def __init__(self, sources, timeout=DEFAULT_TIMEOUT, limit=20, opener=None,
                 stopwatch=None, sleeper=None):
        self.sources = list(sources)
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self.limit = max(1, min(int(limit or 20), 50))
        self.opener = opener or urllib.request.urlopen
        self.stopwatch = stopwatch or time.monotonic
        self.sleeper = sleeper or time.sleep
        self._lock = threading.Lock()
        self._next = {source: 0.0 for source in self.sources}

    def _turn(self, source, budget):
        """Wait for this service's turn; False when the turn comes after the budget."""
        gap = GAP.get(source, 0.0)
        with self._lock:
            now = self.stopwatch()
            start = max(now, self._next.get(source, 0.0))
            wait = start - now
            if wait > budget:
                return False, 0.0
            self._next[source] = start + gap
        if wait > 0:
            self.sleeper(wait)
        return True, wait

    def _one(self, source, query, timeout):
        allowed, waited = self._turn(source, max(0.0, timeout - 0.5))
        if not allowed:
            return [], {"state": "stopped", "detail": "its turn came after the time budget"}
        request = urllib.request.Request(address(source, query, self.limit),
                                         headers={"User-Agent": USER_AGENT,
                                                  "Accept": "application/json"})
        try:
            with self.opener(request, timeout=max(0.5, min(self.timeout, timeout - waited))) as answer:
                raw = answer.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            state = "refused" if error.code in (401, 403, 429) else "failed"
            return [], {"state": state, "detail": f"HTTP {error.code}"}
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            return [], {"state": "failed", "detail": str(getattr(error, "reason", error))[:80]}
        try:
            return rows_from(source, raw), {"state": "ok", "detail": ""}
        except RegistryFailed as error:
            return [], {"state": "failed", "detail": str(error)}

    def search(self, query, timeout=None):
        """(rows, outcome) for one term across every service.

        ``outcome["sources"]`` holds each service's own state, so the lane can say
        which service failed rather than a total that hides it.
        """
        budget = self.timeout if timeout is None else float(timeout)
        results = {}
        with ThreadPoolExecutor(max_workers=max(1, len(self.sources))) as pool:
            futures = {source: pool.submit(self._one, source, query, budget)
                       for source in self.sources}
            for source in self.sources:
                try:
                    results[source] = futures[source].result()
                except Exception as error:                   # noqa: BLE001 - reported by name
                    results[source] = ([], {"state": "failed", "detail": type(error).__name__})
        rows = [row for source in self.sources for row in results[source][0]]
        states = {source: results[source][1] for source in self.sources}
        answered = [source for source in self.sources if states[source]["state"] == "ok"]
        state = ("ok" if len(answered) == len(self.sources)
                 else "partial" if answered else "failed")
        return rows, {"state": state, "sources": states,
                      "detail": "" if state == "ok" else ", ".join(
                          f"{LABELS[source]} {states[source]['state']}"
                          for source in self.sources if states[source]["state"] != "ok")}


def summarise(outcomes, sources):
    """(state, detail) for the lane from every search's outcome, named per service."""
    if not outcomes:
        return "unavailable", "no registry search was made"
    counts = {source: {"ok": 0, "asked": 0, "reasons": set()} for source in sources}
    for outcome in outcomes:
        for source, own in (outcome.get("sources") or {}).items():
            if source not in counts:
                continue
            if own.get("state") == "stopped":
                continue
            counts[source]["asked"] += 1
            if own.get("state") == "ok":
                counts[source]["ok"] += 1
            elif own.get("detail"):
                counts[source]["reasons"].add(own["detail"])
    parts, any_ok, all_ok = [], False, True
    for source in sources:
        own = counts[source]
        any_ok = any_ok or own["ok"] > 0
        if own["asked"] == 0 or own["ok"] < own["asked"]:
            all_ok = False
        text = f"{LABELS[source]} {own['ok']} of {own['asked']} answered"
        if own["reasons"]:
            text += f" ({'; '.join(sorted(own['reasons'])[:2])})"
        parts.append(text)
    state = "ok" if all_ok else ("partial" if any_ok else "failed")
    return state, "; ".join(parts)
