#!/usr/bin/env python3
"""GitRadar demand sources (Stage 4a): the store, the budget and the bounds.

The radar answers "what exists". This answers "who is asking": for an idea, it
searches a source inside a window and records what people said with a dated
link, who said it, and how many distinct people there are. This half is the
part every source shares - the evidence store, the coverage record, the budget
and the bound on one answer; the connectors and the command line follow in the
next commit.

Every answer is typed. A source is ``ok`` when it answered and its rows were
read, ``partial`` when some rows could not be read, ``refused`` when the login
was not allowed or the quota was spent, and ``failed`` when the answer never
arrived or was not what it claimed to be. A refused or failed source never
looks like "nobody is asking": the coverage says which it was, and the last
good evidence stays in place, marked stale.

Rules this file keeps, from the design and the proposal's S01-S06:

* a request is counted before it is made, against a per-phrase, per-check and
  per-day budget held in the same SQLite file (one transaction, so two runs
  cannot both spend the last unit);
* https only, to ``api.github.com`` only, with a size bound and a timeout;
* source text is data: it is stored and printed, never interpreted;
* token-shaped text is redacted before anything is stored;
* one record per text: the same words from two sources keep one record and
  both links.

Everything is off until ``demand.db_path`` is set and a source is switched on.

Nothing here makes a request on its own: every fetch goes through
``request_body``, which checks the URL, the size and the clock first.
"""

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_RADAR_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-discover.py")

SOURCE_ISSUES = "github_issues"
SOURCE_DISCUSSIONS = "github_discussions"
SOURCE_ORDER = (SOURCE_ISSUES, SOURCE_DISCUSSIONS)

STATE_OK = "ok"
STATE_PARTIAL = "partial"
STATE_REFUSED = "refused"
STATE_FAILED = "failed"
STATES = (STATE_OK, STATE_PARTIAL, STATE_REFUSED, STATE_FAILED)

REASON_NONE = ""
REASON_NO_QUOTA = "rate_limited"
REASON_NOT_ALLOWED = "permission_denied"
REASON_NOT_PERMITTED = "not_permitted"
REASON_BAD_PAYLOAD = "bad_payload"
REASON_TOO_BIG = "too_big"
REASON_UNREACHABLE = "unreachable"
REASON_TOO_SLOW = "timeout"

API_HOSTS = frozenset({"api.github.com"})
SEARCH_URL = "https://api.github.com/search/issues"
GRAPHQL_URL = "https://api.github.com/graphql"

MAX_BYTES = 1_000_000
MAX_TEXT_CHARS = 8_000
TIMEOUT = 20
PER_PAGE = 20
MAX_PHRASES = 4
MAX_PHRASE_CHARS = 256

DISCUSSION_QUERY = """query($q: String!, $n: Int!) {
  search(query: $q, type: DISCUSSION, first: $n) {
    discussionCount
    nodes {
      ... on Discussion { title url createdAt body author { login } }
    }
  }
}"""

class DemandError(Exception):
    """A bad command line, a URL that may not be fetched, or a bound broken."""


# ── Text ──────────────────────────────────────────────────────────────────

_WHITESPACE = re.compile(r"\s+")

# A credential is a long unbroken run of letters, digits, dashes and
# underscores. The rule names no vendor prefix on purpose: a rule that lists the
# prefixes would itself put those prefixes in the repository, and the newest
# token format is always the one a list does not know yet. Prose does not have
# 32-character runs; a path or a URL is broken up by "/" and ":".
_LONG_RUN = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])")


def redact(text):
    """Replace anything shaped like a credential. The shape, never the value."""
    return _LONG_RUN.sub("[redacted]", text)


def normalise(text):
    """One line of printable text: no control characters, no runs of spaces."""
    kept = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else " " for ch in text)
    return _WHITESPACE.sub(" ", kept).strip()


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def phrases_from_idea(text):
    """The phrases to search for: quoted parts, else comma parts, else the idea."""
    raw = text.strip()
    quoted = re.findall(r"\"([^\"]+)\"|\u201c([^\u201d]+)\u201d", raw)
    if quoted:
        parts = [a or b for a, b in quoted]
    elif "," in raw:
        parts = raw.split(",")
    else:
        parts = [raw]
    phrases = []
    for part in parts:
        phrase = normalise(part)[:MAX_PHRASE_CHARS]
        if phrase and phrase not in phrases:
            phrases.append(phrase)
    return phrases[:MAX_PHRASES]


# ── Settings ──────────────────────────────────────────────────────────────

def settings_path_from(argv):
    """The --settings value, if the command line carries one."""
    if "--settings" not in argv:
        return None
    index = argv.index("--settings")
    if index + 1 >= len(argv) or argv[index + 1].startswith("--"):
        raise DemandError("--settings needs a path to a JSON file")
    return argv[index + 1]


def load_radar_module(settings_path=None):
    """Import the radar script, which reads --settings and refuses a bad file."""
    spec = importlib.util.spec_from_file_location("gitradar_discover_for_demand", _RADAR_SCRIPT)
    if spec is None or spec.loader is None:
        raise DemandError(f"cannot load the radar script at {_RADAR_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    if settings_path is None:
        spec.loader.exec_module(module)
        return module
    # The radar reads --settings from sys.argv at import time: show it the path
    # the caller named, whatever this process's own command line was.
    real_argv = sys.argv
    try:
        sys.argv = [SCRIPT_NAME, "--settings", settings_path]
        spec.loader.exec_module(module)
    finally:
        sys.argv = real_argv
    return module


def settings_from(radar, settings_path=None):
    """The demand settings, as the radar script has already checked them."""
    settings = radar.SETTINGS
    return {
        "db_path": settings["demand.db_path"],
        "window_days": settings["demand.window_days"],
        "per_phrase": settings["demand.requests.per_phrase"],
        "per_check": settings["demand.requests.per_check"],
        "per_day": settings["demand.requests.per_day"],
        "sources": {
            SOURCE_ISSUES: settings["demand.sources.github_issues"],
            SOURCE_DISCUSSIONS: settings["demand.sources.github_discussions"],
        },
    }


def enabled_sources(settings):
    if not settings.get("db_path"):
        return []
    return [name for name in SOURCE_ORDER if settings["sources"].get(name)]


def _record(author, link, published_at, text, phrase):
    raw = redact(text)
    truncated = len(raw) > MAX_TEXT_CHARS
    if truncated:
        raw = raw[:MAX_TEXT_CHARS]
    return {
        "phrase": phrase,
        "link": link,
        "published_at": published_at or "",
        "author_key": f"gh:{author}" if author else "unknown",
        "text": normalise(raw),
        "raw": raw,
        "truncated": truncated,
    }


# ── Store ─────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence (
    raw_sha256 TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    phrase TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    author_key TEXT NOT NULL DEFAULT 'unknown',
    raw_text TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    links TEXT NOT NULL DEFAULT '[]',
    truncated INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL DEFAULT '',
    last_seen TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS coverage (
    source TEXT NOT NULL,
    phrase TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    state TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    requests INTEGER NOT NULL DEFAULT 0,
    rows INTEGER NOT NULL DEFAULT 0,
    people INTEGER NOT NULL DEFAULT 0,
    fetched_at TEXT NOT NULL DEFAULT '',
    attempted_at TEXT NOT NULL DEFAULT '',
    stale INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, phrase, window_start, window_end)
);
CREATE TABLE IF NOT EXISTS budget (
    day TEXT PRIMARY KEY,
    used INTEGER NOT NULL DEFAULT 0
);
"""


def open_store(path):
    """Open (or create) the evidence file. One writer at a time, by SQLite."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None  # explicit transactions, so a reservation is one step
    conn.executescript(SCHEMA)
    return conn


def write_evidence(conn, source, records, now):
    """Record each answer once, keyed by the hash of its text."""
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    written = 0
    for record in records:
        key = digest(record["raw"])
        link = {"source": source, "link": record["link"],
                "author_key": record["author_key"], "published_at": record["published_at"]}
        row = conn.execute("SELECT links FROM evidence WHERE raw_sha256 = ?", (key,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO evidence (raw_sha256, source, phrase, link, published_at, author_key,"
                " raw_text, text, links, truncated, first_seen, last_seen)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, source, record.get("phrase", ""), record["link"], record["published_at"],
                 record["author_key"], record["raw"], record["text"],
                 json.dumps([link]), 1 if record.get("truncated") else 0, stamp, stamp),
            )
            written += 1
        else:
            links = json.loads(row["links"])
            if link not in links:
                links.append(link)
            conn.execute(
                "UPDATE evidence SET links = ?, last_seen = ? WHERE raw_sha256 = ?",
                (json.dumps(links), stamp, key),
            )
    return written


def people_count(conn):
    """Distinct people across the stored evidence. An unknown author is not one."""
    people = set()
    for row in conn.execute("SELECT links FROM evidence"):
        for link in json.loads(row["links"]):
            key = link.get("author_key") or "unknown"
            if key and key != "unknown":
                people.add(key)
    return len(people)


def record_coverage(conn, source, phrase, window, state, reason, requests, rows, people, now, stale):
    key = (source, phrase, window["start"], window["end"])
    previous = conn.execute(
        "SELECT fetched_at, rows, people FROM coverage WHERE source = ? AND phrase = ?"
        " AND window_start = ? AND window_end = ?", key
    ).fetchone()
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if state == STATE_OK or state == STATE_PARTIAL:
        fetched_at, kept_rows, kept_people = stamp, rows, people
    else:
        fetched_at = previous["fetched_at"] if previous else ""
        kept_rows = previous["rows"] if previous else 0
        kept_people = previous["people"] if previous else 0
    conn.execute(
        "INSERT INTO coverage (source, phrase, window_start, window_end, state, reason, requests,"
        " rows, people, fetched_at, attempted_at, stale) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(source, phrase, window_start, window_end) DO UPDATE SET"
        " state = excluded.state, reason = excluded.reason, requests = excluded.requests,"
        " rows = excluded.rows, people = excluded.people, fetched_at = excluded.fetched_at,"
        " attempted_at = excluded.attempted_at, stale = excluded.stale",
        (source, phrase, window["start"], window["end"], state, reason, requests,
         kept_rows, kept_people, fetched_at, stamp, stale),
    )


def reserve(conn, day, count, per_day):
    """Take ``count`` from the day's budget, or say no. One transaction, no race."""
    if per_day <= 0:  # 0 means no cap
        return True
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT used FROM budget WHERE day = ?", (day,)).fetchone()
        used = row["used"] if row else 0
        if used + count > per_day:
            conn.execute("COMMIT")
            return False
        conn.execute(
            "INSERT INTO budget (day, used) VALUES (?, ?)"
            " ON CONFLICT(day) DO UPDATE SET used = used + excluded.used", (day, count)
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise


# ── Requests ──────────────────────────────────────────────────────────────

def check_url(url):
    """Only https, only the API host, never a URL carrying its own credentials."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise DemandError(f"refusing a non-https request: {parts.scheme or 'no scheme'}")
    if "@" in parts.netloc:
        raise DemandError("refusing a URL that carries credentials")
    if parts.hostname not in API_HOSTS:
        raise DemandError(f"refusing a request to {parts.hostname or 'no host'}")
    return url


class _Refused(Exception):
    def __init__(self, state, reason):
        super().__init__(reason)
        self.state = state
        self.reason = reason


def _reason_for(error, source):
    """What a refusal means: a spent quota, a missing permission, or something else."""
    headers = getattr(error, "headers", None) or {}
    if getattr(error, "code", None) == 429:
        return REASON_NO_QUOTA
    if str(headers.get("X-RateLimit-Remaining", "")).strip() == "0":
        return REASON_NO_QUOTA
    if str(headers.get("Retry-After", "")).strip():
        return REASON_NO_QUOTA
    body = ""
    try:
        body = error.read().decode("utf-8", "replace")
    except Exception:
        body = ""
    if "secondary rate limit" in body.lower():
        return REASON_NO_QUOTA
    if source == SOURCE_DISCUSSIONS:
        return REASON_NOT_PERMITTED
    return REASON_NOT_ALLOWED


def request_body(url, token, payload=None):
    """Fetch one bounded answer. Raises _Refused for a refusal, DemandError otherwise."""
    check_url(url)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "GitRadar/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as handle:
            # The declared length is not trusted or even read: we ask for one
            # byte more than the bound and refuse anything longer, so the
            # answer can never weigh more than the bound in memory.
            body = handle.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        raise _Refused(STATE_REFUSED, _reason_for(error, _source_of(url))) from error
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", "")
        state_reason = REASON_TOO_SLOW if "timed out" in str(reason).lower() else REASON_UNREACHABLE
        raise _Refused(STATE_FAILED, state_reason) from error
    except TimeoutError:
        raise _Refused(STATE_FAILED, REASON_TOO_SLOW) from None
    if len(body) > MAX_BYTES:
        raise _Refused(STATE_FAILED, REASON_TOO_BIG)
    return body


def _source_of(url):
    return SOURCE_DISCUSSIONS if url == GRAPHQL_URL else SOURCE_ISSUES


def _decode(body):
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _Refused(STATE_FAILED, REASON_BAD_PAYLOAD) from error
