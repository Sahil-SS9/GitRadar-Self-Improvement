#!/usr/bin/env python3
"""GitRadar demand sources (Stage 4a): who is asking for this.

The radar answers "what exists". This answers "who is asking": for an idea, it
searches GitHub issues and GitHub discussions inside a window, and records what
people said with a dated link, who said it, and how many distinct people there
are.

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

Usage:
  gitradar-demand.py check --idea TEXT [--settings PATH]
  gitradar-demand.py check --idea-file PATH [--settings PATH]

DRY_RUN=1 prints one line and stops, like the rest of the family.
"""

import hashlib
import http.client
import calendar
import collections
import html
import importlib.util
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_RADAR_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-discover.py")
_INDEX_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-index.py")

SOURCE_ISSUES = "github_issues"
SOURCE_DISCUSSIONS = "github_discussions"
SOURCE_HN = "hacker_news"
SOURCE_ORDER = (SOURCE_ISSUES, SOURCE_DISCUSSIONS, SOURCE_HN)
POOL_OF = {SOURCE_ISSUES: "github", SOURCE_DISCUSSIONS: "github", SOURCE_HN: "hacker_news"}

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
REASON_NO_LOGIN = "unauthorized"
REASON_SERVER = "server_error"
REASON_REDIRECT = "redirect_refused"
REASON_HTTP = "http_error"
REASON_INCOMPLETE = "incomplete_results"
REASON_SOME_FAILED = "some_phrases_failed"
REASON_BUDGET = "budget_spent"
REASON_SOME_SKIPPED = "some_phrases_skipped"

API_HOSTS = frozenset({"api.github.com", "hn.algolia.com"})
GITHUB_HOST = "api.github.com"
HN_URL = "https://hn.algolia.com/api/v1/search_by_date"
HN_ITEM = "https://news.ycombinator.com/item?id="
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

USAGE = f"""Usage: {SCRIPT_NAME} check --idea TEXT [--settings PATH]
       {SCRIPT_NAME} check --idea-file PATH [--settings PATH]

Commands:
  check          Search the enabled sources for an idea and print who is asking.

Options:
  --idea TEXT       The idea, as one line.
  --idea-file PATH  A file holding the idea.
  --settings PATH   The settings file; the same one the radar script takes.
  report [--days N] [--json] [--settings PATH]
                    T1: does each source earn its place. Reads only.
  --wait            Inside a radar quiet window, sleep until it ends, then search.
  -h, --help        This text.

Off until demand.db_path is set and a source is switched on.
Inside the radar's quiet windows (04:25-05:45, 06:10-06:45, 09:35-09:50 UTC)
nothing is searched and the exit code is 4, unless --wait is given.
DRY_RUN=1 prints one line and stops, like the rest of the family.
"""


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


def search_terms(phrase):
    """The phrase as plain words, safe to put in a GitHub search.

    A search qualifier is ``word:value``. Left in, whoever typed the idea could
    write ``created:<2019`` or ``repo:x`` into it and overrule the one fixed
    window, so every colon becomes a space, a leading minus (a negation) is
    dropped, and quotes go. The words stay searchable; the qualifiers cannot work.
    """
    words = normalise(phrase.replace(":", " ").replace('"', " ")).split(" ")
    return " ".join(word.lstrip("-") for word in words if word.lstrip("-"))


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


_index_module = None


def busy_window(now):
    """The radar's quiet window ``now`` falls in, as (start, end), or None.

    The windows are the idea check's own: one definition, read from the index
    script, so the two commands can never disagree about when to keep out.
    """
    global _index_module
    if _index_module is None:
        spec = importlib.util.spec_from_file_location("gitradar_index_for_demand", _INDEX_SCRIPT)
        if spec is None or spec.loader is None:
            raise DemandError(f"cannot load the index script at {_INDEX_SCRIPT}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _index_module = module
    return _index_module.busy_window(now)


def settings_from(radar, settings_path=None):
    """The demand settings, as the radar script has already checked them."""
    settings = radar.SETTINGS
    return {
        "db_path": settings["demand.db_path"],
        "window_days": settings["demand.window_days"],
        "per_phrase": settings["demand.requests.per_phrase"],
        "per_check": settings["demand.requests.per_check"],
        "per_day": settings["demand.requests.per_day"],
        "hn_per_day": settings["demand.requests.hn_per_day"],
        "share_with_radar": settings["demand.radar_shares_budget"],
        "sources": {
            SOURCE_ISSUES: settings["demand.sources.github_issues"],
            SOURCE_DISCUSSIONS: settings["demand.sources.github_discussions"],
            SOURCE_HN: settings["demand.sources.hacker_news"],
        },
    }


def enabled_sources(settings):
    if not settings.get("db_path"):
        return []
    return [name for name in SOURCE_ORDER if settings["sources"].get(name)]


def _record(author, link, published_at, text, phrase, prefix="gh"):
    raw = redact(text)
    truncated = len(raw) > MAX_TEXT_CHARS
    if truncated:
        raw = raw[:MAX_TEXT_CHARS]
    return {
        "phrase": phrase,
        "link": link,
        "published_at": published_at or "",
        "author_key": f"{prefix}:{author}" if author else "unknown",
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
CREATE TABLE IF NOT EXISTS found (
    raw_sha256 TEXT NOT NULL,
    source TEXT NOT NULL,
    phrase TEXT NOT NULL,
    withdrawn INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (raw_sha256, source, phrase)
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
    day TEXT NOT NULL,
    pool TEXT NOT NULL DEFAULT 'github',
    used INTEGER NOT NULL DEFAULT 0,
    radar_used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, pool)
);
"""


POOL_GITHUB = "github"
POOL_HN = "hacker_news"


def _migrate_budget(path):
    """A file written before pools existed: its one count becomes the GitHub pool."""
    if not os.path.exists(path):
        return
    raw = sqlite3.connect(path, timeout=30)
    try:
        columns = {row[1] for row in raw.execute("PRAGMA table_info(budget)")}
        if columns and "pool" not in columns:
            raw.executescript(
                "BEGIN;"
                "ALTER TABLE budget RENAME TO budget_before_pools;"
                "CREATE TABLE budget (day TEXT NOT NULL, pool TEXT NOT NULL DEFAULT 'github',"
                " used INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, pool));"
                "INSERT INTO budget (day, pool, used) SELECT day, 'github', used FROM budget_before_pools;"
                "DROP TABLE budget_before_pools;"
                "COMMIT;")
    finally:
        raw.close()


def open_store(path):
    """Open (or create) the evidence file. One writer at a time, by SQLite."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None  # explicit transactions, so a reservation is one step
    _migrate_budget(path)
    conn.executescript(SCHEMA)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(found)")}
    if "radar_used" not in {row["name"] for row in conn.execute("PRAGMA table_info(budget)")}:
        conn.execute("ALTER TABLE budget ADD COLUMN radar_used INTEGER NOT NULL DEFAULT 0")
    if "withdrawn" not in columns:  # a file written before withdrawal existed
        conn.execute("ALTER TABLE found ADD COLUMN withdrawn INTEGER NOT NULL DEFAULT 0")
    return conn


def write_evidence(conn, source, records, now):
    """Record each answer once, keyed by the hash of its text."""
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    written = 0
    for record in records:
        key = digest(record["raw"])
        link = {"source": source, "link": record["link"],
                "author_key": record["author_key"], "published_at": record["published_at"]}
        # Which phrase found it, so one idea's counts never include another's.
        conn.execute("INSERT INTO found (raw_sha256, source, phrase) VALUES (?, ?, ?)"
                     " ON CONFLICT(raw_sha256, source, phrase) DO UPDATE SET withdrawn = 0",
                     (key, source, record.get("phrase", "")))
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


def withdraw_missing(conn, source, phrase, window, present):
    """Mark what this phrase found inside the window but a complete answer no longer holds.

    ``present`` is the set of hashes the complete answer returned. Returns how
    many posts were newly withdrawn.
    """
    newly = 0
    rows = conn.execute(
        "SELECT f.raw_sha256 FROM found f JOIN evidence e ON e.raw_sha256 = f.raw_sha256"
        " WHERE f.source = ? AND f.phrase = ? AND f.withdrawn = 0 AND substr(e.published_at, 1, 10) >= ?",
        (source, phrase, window["start"])).fetchall()
    for row in rows:
        if row["raw_sha256"] not in present:
            conn.execute("UPDATE found SET withdrawn = 1 WHERE raw_sha256 = ? AND source = ? AND phrase = ?",
                         (row["raw_sha256"], source, phrase))
            newly += 1
    return newly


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


def reserve(conn, day, count, per_day, pool=POOL_GITHUB, shared=False):
    """Take ``count`` from the day's budget in ``pool``, or say no. One transaction, no race.

    With ``shared`` the searches the radar noted for the day count against the
    same cap (the radar itself is never refused).
    """
    if per_day <= 0:  # 0 means no cap
        return True
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT used, radar_used FROM budget WHERE day = ? AND pool = ?", (day, pool)).fetchone()
        used = (row["used"] + (row["radar_used"] if shared else 0)) if row else 0
        if used + count > per_day:
            conn.execute("COMMIT")
            return False
        conn.execute(
            "INSERT INTO budget (day, pool, used) VALUES (?, ?, ?)"
            " ON CONFLICT(day, pool) DO UPDATE SET used = used + excluded.used", (day, pool, count)
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise


def note_radar_search(path, now=None):
    """Called by the radar for each search it makes, when sharing is on.

    Counts it in the day's github pool and never refuses: the radar is not
    held back, the checks are. Any failure is swallowed by the caller.
    """
    now = now or datetime.now(timezone.utc)
    conn = open_store(path)
    try:
        conn.execute("INSERT INTO budget (day, pool, used, radar_used) VALUES (?, ?, 0, 1)"
                     " ON CONFLICT(day, pool) DO UPDATE SET radar_used = radar_used + 1",
                     (now.strftime("%Y-%m-%d"), POOL_GITHUB))
    finally:
        conn.close()


RETENTION_GRACE_DAYS = 30


def prune(conn, now, window_days):
    """Drop what is older than the window plus 30 days, all or nothing.

    Evidence is judged by its post's date (the day it was first seen, when the
    post carries none), with its found rows; coverage by the day its window
    ended; budget by its day. Returns how many posts were removed.
    """
    cutoff = (now - timedelta(days=window_days + RETENTION_GRACE_DAYS)).strftime("%Y-%m-%d")
    conn.execute("BEGIN IMMEDIATE")
    try:
        old = "(CASE WHEN published_at = '' THEN first_seen ELSE published_at END)"
        gone = [row["raw_sha256"] for row in conn.execute(
            f"SELECT raw_sha256 FROM evidence WHERE substr({old}, 1, 10) < ?", (cutoff,))]
        for key in gone:
            conn.execute("DELETE FROM found WHERE raw_sha256 = ?", (key,))
            conn.execute("DELETE FROM evidence WHERE raw_sha256 = ?", (key,))
        conn.execute("DELETE FROM coverage WHERE window_end < ?", (cutoff,))
        conn.execute("DELETE FROM budget WHERE day < ?", (cutoff,))
        conn.execute("COMMIT")
        return len(gone)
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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect.

    ``urlopen`` follows a redirect to any host and keeps the Authorization
    header, so a redirect would hand the login to whoever it points at.
    Returning None makes urllib raise the redirect itself as an HTTPError.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def _open(request, timeout):
    """The one place this module opens a connection. Tests fake exactly this."""
    return OPENER.open(request, timeout=timeout)


class _Refused(Exception):
    def __init__(self, state, reason):
        super().__init__(reason)
        self.state = state
        self.reason = reason


def _classify(error, source):
    """What an HTTP error means, as (state, reason).

    Refused: the login was not allowed or the quota is spent (401, 403, 429).
    Failed: the server broke or the request was wrong (5xx, anything else).
    """
    code = getattr(error, "code", None)
    if isinstance(code, int) and 300 <= code < 400:
        return STATE_FAILED, REASON_REDIRECT
    if isinstance(code, int) and code >= 500:
        return STATE_FAILED, REASON_SERVER
    if code == 401:
        return STATE_REFUSED, REASON_NO_LOGIN
    if code not in (403, 429):
        return STATE_FAILED, REASON_HTTP
    headers = getattr(error, "headers", None) or {}
    if code == 429:
        return STATE_REFUSED, REASON_NO_QUOTA
    if str(headers.get("X-RateLimit-Remaining", "")).strip() == "0":
        return STATE_REFUSED, REASON_NO_QUOTA
    if str(headers.get("Retry-After", "")).strip():
        return STATE_REFUSED, REASON_NO_QUOTA
    body = ""
    try:
        body = error.read().decode("utf-8", "replace")
    except Exception:
        body = ""
    if "secondary rate limit" in body.lower():
        return STATE_REFUSED, REASON_NO_QUOTA
    if source == SOURCE_DISCUSSIONS:
        return STATE_REFUSED, REASON_NOT_PERMITTED
    return STATE_REFUSED, REASON_NOT_ALLOWED


def _reason_for(error, source):
    """Just the reason half of ``_classify``."""
    return _classify(error, source)[1]


def request_body(url, token, payload=None):
    """Fetch one bounded answer. Raises _Refused for a refusal, DemandError otherwise."""
    check_url(url)
    if urllib.parse.urlsplit(url).hostname == GITHUB_HOST:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "GitRadar/1.0"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
    else:
        # Hacker News gets no login, ever: the GitHub token never leaves GitHub.
        headers = {"Accept": "application/json", "User-Agent": "GitRadar/1.0"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with _open(request, TIMEOUT) as handle:
            # The declared length is not trusted or even read: we ask for one
            # byte more than the bound and refuse anything longer, so the
            # answer can never weigh more than the bound in memory.
            body = handle.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        try:
            state, reason = _classify(error, _source_of(url))
        finally:
            error.close()
        raise _Refused(state, reason) from error
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", "")
        timed_out = isinstance(reason, TimeoutError) or "timed out" in str(reason).lower()
        raise _Refused(STATE_FAILED, REASON_TOO_SLOW if timed_out else REASON_UNREACHABLE) from error
    except TimeoutError:
        raise _Refused(STATE_FAILED, REASON_TOO_SLOW) from None
    except (OSError, http.client.HTTPException):
        # A dropped connection or a cut-short answer: the answer never arrived.
        raise _Refused(STATE_FAILED, REASON_UNREACHABLE) from None
    if len(body) > MAX_BYTES:
        raise _Refused(STATE_FAILED, REASON_TOO_BIG)
    return body


def _source_of(url):
    if urllib.parse.urlsplit(url).hostname != GITHUB_HOST:
        return SOURCE_HN
    return SOURCE_DISCUSSIONS if url == GRAPHQL_URL else SOURCE_ISSUES


def _decode(body):
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _Refused(STATE_FAILED, REASON_BAD_PAYLOAD) from error


# ── Sources ───────────────────────────────────────────────────────────────

def _graphql_refusal(errors):
    """GraphQL reports a spent quota or a missing permission inside a 200 answer."""
    kinds = {str(e.get("type", "")).upper() for e in errors if isinstance(e, dict)} \
        if isinstance(errors, list) else set()
    if "RATE_LIMITED" in kinds:
        return _Refused(STATE_REFUSED, REASON_NO_QUOTA)
    if kinds & {"FORBIDDEN", "INSUFFICIENT_SCOPES"}:
        return _Refused(STATE_REFUSED, REASON_NOT_PERMITTED)
    return _Refused(STATE_FAILED, REASON_BAD_PAYLOAD)


Fetched = collections.namedtuple("Fetched", "records unreadable note matched")
NOTHING_FETCHED = Fetched([], 0, REASON_NONE, None)


def fetch_issues(phrase, window, token):
    """One search of GitHub issues. Returns a Fetched (records, unreadable rows, note, matches)."""
    query = f"{search_terms(phrase)} in:title,body is:issue created:>{window['start']}"
    url = (SEARCH_URL + "?q=" + urllib.parse.quote(query, safe="")
           + f"&per_page={PER_PAGE}&sort=comments&order=desc")
    payload = _decode(request_body(url, token))
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise _Refused(STATE_FAILED, REASON_BAD_PAYLOAD)
    records, unreadable = [], 0
    # GitHub says so itself when a search ran out of time and the page is only
    # part of the answer. That is not "nothing found".
    note = REASON_INCOMPLETE if payload.get("incomplete_results") is True else REASON_NONE
    for item in items:
        if not isinstance(item, dict) or not item.get("html_url") or not item.get("created_at"):
            unreadable += 1
            continue
        author = (item.get("user") or {}).get("login") if isinstance(item.get("user"), dict) else None
        records.append(_record(author, item["html_url"], item["created_at"],
                               f"{item.get('title') or ''}\n{item.get('body') or ''}", phrase))
    matched = payload.get("total_count")
    return Fetched(records, unreadable, note, matched if isinstance(matched, int) else None)


def fetch_discussions(phrase, window, token):
    """One GraphQL search of GitHub discussions. Returns a Fetched."""
    query = f"{search_terms(phrase)} created:>{window['start']}"
    payload = _decode(request_body(GRAPHQL_URL, token, {"query": DISCUSSION_QUERY, "variables": {"q": query, "n": PER_PAGE}}))
    if isinstance(payload, dict) and payload.get("errors") and not payload.get("data"):
        raise _graphql_refusal(payload["errors"])
    search = (payload.get("data") or {}).get("search") if isinstance(payload, dict) else None
    nodes = search.get("nodes") if isinstance(search, dict) else None
    if nodes is None:
        raise _Refused(STATE_FAILED, REASON_BAD_PAYLOAD)
    records, unreadable = [], 0
    for node in nodes:
        if not isinstance(node, dict) or not node.get("url") or not node.get("createdAt"):
            unreadable += 1
            continue
        author = (node.get("author") or {}).get("login") if isinstance(node.get("author"), dict) else None
        records.append(_record(author, node["url"], node["createdAt"],
                               f"{node.get('title') or ''}\n{node.get('body') or ''}", phrase))
    matched = search.get("discussionCount")
    return Fetched(records, unreadable, REASON_NONE, matched if isinstance(matched, int) else None)


_SCRIPTS = re.compile(r"<(script|style)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_TAGS = re.compile(r"<[^>]*>")


def _plain(markup):
    """Hacker News sends HTML. Keep the words: no tags, no scripts, entities decoded."""
    if not isinstance(markup, str):
        return ""
    return html.unescape(_TAGS.sub(" ", _SCRIPTS.sub(" ", markup)))


def fetch_hn(phrase, window, token):
    """One Algolia search of Hacker News stories and comments. No login is sent."""
    start = calendar.timegm(datetime.strptime(window["start"], "%Y-%m-%d").timetuple())
    url = (HN_URL + "?query=" + urllib.parse.quote(search_terms(phrase), safe="")
           + "&tags=" + urllib.parse.quote("(story,comment)", safe="")
           + "&numericFilters=" + urllib.parse.quote(f"created_at_i>{start}", safe="")
           + f"&hitsPerPage={PER_PAGE}")
    payload = _decode(request_body(url, None))
    hits = payload.get("hits") if isinstance(payload, dict) else None
    if not isinstance(hits, list):
        raise _Refused(STATE_FAILED, REASON_BAD_PAYLOAD)
    records, unreadable = [], 0
    for hit in hits:
        if not isinstance(hit, dict) or not hit.get("objectID") or not hit.get("created_at"):
            unreadable += 1
            continue
        author = hit.get("author") if isinstance(hit.get("author"), str) else None
        text = "\n".join(_plain(hit.get(key)) for key in ("title", "story_text", "comment_text"))
        records.append(_record(author, HN_ITEM + str(hit["objectID"]), hit["created_at"], text, phrase, "hn"))
    matched = payload.get("nbHits")
    return Fetched(records, unreadable, REASON_NONE, matched if isinstance(matched, int) else None)


FETCHERS = {SOURCE_ISSUES: fetch_issues, SOURCE_DISCUSSIONS: fetch_discussions, SOURCE_HN: fetch_hn}


def _in_window(record, window):
    return record["published_at"][:10] >= window["start"]


# ── The check ─────────────────────────────────────────────────────────────

def _complete(fetched):
    """True when the answer holds every match: nothing cut by the page, nothing unreadable."""
    return (fetched.matched is not None and not fetched.unreadable and not fetched.note
            and fetched.matched <= len(fetched.records))


def _fetch_one(source, phrase, window, token, per_phrase, spend, throttle=None):
    """Fetch one phrase, trying again once when the answer never arrived.

    ``spend()`` reserves one request against the per-check and per-day budgets
    and returns "" when it was granted. A retry is a request like any other, so
    it asks too; when the budget says no, the retry is not made.
    """
    attempts = 1
    while True:
        if throttle is not None and source == SOURCE_ISSUES:
            throttle()  # the radar's own 30-a-minute search limit, retries included
        try:
            fetched = FETCHERS[source](phrase, window, token)
            state = STATE_PARTIAL if fetched.unreadable or fetched.note else STATE_OK
            reason = fetched.note or ("some_rows_unreadable" if fetched.unreadable else REASON_NONE)
            return fetched, state, reason, attempts
        except DemandError as broken:
            # A bound was broken (too big, wrong host): a failure, never a crash.
            return NOTHING_FETCHED, STATE_FAILED, str(broken), attempts
        except _Refused as refusal:
            retryable = refusal.state == STATE_FAILED and refusal.reason in (REASON_UNREACHABLE, REASON_TOO_SLOW)
            if retryable and attempts < per_phrase and not spend():
                attempts += 1
                continue
            return NOTHING_FETCHED, refusal.state, refusal.reason, attempts


def _settle(info, good, bad, skipped):
    """One honest state for a source from what each of its phrases did.

    Every phrase answered: ok, or partial if a row or the page was cut short.
    No phrase answered: refused if a login or quota said no (or our own budget
    did), else failed. Some answered and some did not: partial, and the failed
    phrases are named, so one good phrase never hides a bad one and one bad
    phrase never hides a good one.
    """
    info["bad"] = [{"phrase": p, "state": st, "reason": r} for p, st, r in bad]
    info["skipped_phrases"] = skipped
    if good == 0 and bad:
        refused = [item for item in bad if item[1] == STATE_REFUSED]
        _, info["state"], info["reason"] = (refused or bad)[0]
    elif good == 0 and skipped:
        info["state"], info["reason"] = STATE_REFUSED, REASON_BUDGET
    elif bad:
        info["state"], info["reason"] = STATE_PARTIAL, REASON_SOME_FAILED
    elif skipped:
        info["state"] = STATE_PARTIAL
        info["reason"] = REASON_SOME_SKIPPED


def run_check(settings, phrases, now, conn, token, throttle=None):
    """Search every enabled source for every phrase, inside the budgets."""
    summary = {"sources": {}, "skipped": [], "requests": 0, "window": {}}
    enabled = enabled_sources(settings)
    if not enabled:
        return summary
    day = now.strftime("%Y-%m-%d")
    window = {"start": (now - timedelta(days=settings["window_days"])).strftime("%Y-%m-%d"), "end": day}
    summary["window"] = window
    for source in enabled:
        info = {"state": STATE_OK, "reason": REASON_NONE, "rows": 0, "people": 0,
                "requests": 0, "skipped_window": 0, "stale": 0, "capped": 0, "withdrawn": 0, "phrases": {}}

        def spend(info=info):
            """Reserve one request for this source, or say which budget is spent."""
            if settings["per_check"] and info["requests"] >= settings["per_check"]:
                return "per_check"
            pool = POOL_OF[source]
            if not reserve(conn, day, 1, settings["hn_per_day"] if source == SOURCE_HN else settings["per_day"],
                           pool=pool, shared=settings.get("share_with_radar", False) and pool == POOL_GITHUB):
                return "per_day"
            info["requests"] += 1
            summary["requests"] += 1
            return ""

        bad, good, skipped = [], 0, 0
        stopped = False
        for phrase in phrases:
            if stopped:
                # The quota is spent: another request only burns budget. Nothing is reserved.
                skipped += 1
                summary["skipped"].append({"source": source, "phrase": phrase, "why": REASON_NO_QUOTA})
                continue
            refused_by = spend()
            if refused_by:
                skipped += 1
                summary["skipped"].append({"source": source, "phrase": phrase, "why": refused_by})
                continue
            fetched, state, reason, attempts = _fetch_one(
                source, phrase, window, token, max(1, settings["per_phrase"]), spend, throttle
            )
            records, unreadable = fetched.records, fetched.unreadable
            inside = [record for record in records if _in_window(record, window)]
            dropped = len(records) - len(inside)
            if fetched.matched is not None:
                info["capped"] += max(0, fetched.matched - len(records) - unreadable)
            if state in (STATE_OK, STATE_PARTIAL):
                write_evidence(conn, source, inside, now)
            if state == STATE_OK and _complete(fetched):
                info["withdrawn"] += withdraw_missing(conn, source, phrase, window,
                                                      {digest(record["raw"]) for record in records})
            info["skipped_window"] += dropped
            row_count, people = _counts(conn, source, window, [phrase])
            stale = 1 if state in (STATE_REFUSED, STATE_FAILED) and row_count else 0
            record_coverage(conn, source, phrase, window, state, reason, attempts,
                            row_count, people, now, stale)
            info["phrases"][phrase] = {"state": state, "reason": reason, "rows": len(inside),
                                       "unreadable": unreadable, "dropped": dropped}
            if state in (STATE_REFUSED, STATE_FAILED):
                bad.append((phrase, state, reason))
                stopped = reason == REASON_NO_QUOTA
            else:
                good += 1
                if state == STATE_PARTIAL and info["state"] == STATE_OK:
                    info["state"], info["reason"] = STATE_PARTIAL, reason
        _settle(info, good, bad, skipped)
        info["rows"], info["people"] = _counts(conn, source, window, phrases)
        info["stale"] = 1 if info["state"] in (STATE_REFUSED, STATE_FAILED) and info["rows"] else 0
        summary["sources"][source] = info
    summary["pruned"] = prune(conn, now, settings["window_days"])
    return summary


def _counts(conn, source, window, phrases):
    """Rows and distinct people this source holds for ``phrases`` inside the window.

    Only evidence that one of these phrases found is counted, so a check never
    reports the people another idea's check stored (defect register P12).
    """
    phrases = list(phrases)
    if not phrases:
        return 0, 0
    marks = ",".join("?" for _ in phrases)
    rows, people = 0, set()
    seen = conn.execute(
        "SELECT DISTINCT e.raw_sha256, e.published_at, e.links FROM evidence e"
        " JOIN found f ON f.raw_sha256 = e.raw_sha256"
        f" WHERE f.source = ? AND f.withdrawn = 0 AND f.phrase IN ({marks})", [source, *phrases])
    for row in seen:
        if row["published_at"][:10] < window["start"]:
            continue
        links = [link for link in json.loads(row["links"]) if link.get("source") == source]
        if not links:
            continue
        rows += 1
        for link in links:
            if link.get("author_key") and link["author_key"] != "unknown":
                people.add(link["author_key"])
    return rows, len(people)


# ── Printing ──────────────────────────────────────────────────────────────

def source_lines(name, info):
    """The lines that say what one source found, or why it did not. One wording, two printers."""
    lines = []
    state = info["state"]
    if state == STATE_OK and info["rows"] == 0:
        lines.append(f"{name}: ok - no matches in the window")
    elif state == STATE_OK:
        lines.append(f"{name}: ok - {info['rows']} posts, {info['people']} people")
    elif state == STATE_PARTIAL:
        lines.append(f"{name}: partial ({info['reason']}) - {info['rows']} posts, {info['people']} people")
        for item in info.get("bad", []):
            lines.append(f"  '{item['phrase']}': {item['state']} ({item['reason']})")
    elif info["reason"] == REASON_NOT_PERMITTED:
        lines.append(f"{name}: not permitted - this login cannot search discussions; nothing was read")
    elif state == STATE_REFUSED:
        lines.append(f"{name}: refused ({info['reason']}) - nothing was read")
    else:
        lines.append(f"{name}: failed ({info['reason']}) - nothing was read")
    if info.get("stale"):
        lines.append(f"  showing last good evidence: {info['rows']} posts, {info['people']} people")
    if info.get("withdrawn"):
        lines.append(f"  {info['withdrawn']} withdrawn since the last check (gone from a complete answer; not counted)")
    if info.get("capped"):
        lines.append(f"  {info['capped']} more matched and were not read (first page of {PER_PAGE} per phrase)")
    if info.get("skipped_window"):
        lines.append(f"  {info['skipped_window']} posts were outside the window and not counted")
    return lines


def skip_lines(summary):
    lines = []
    for skip in summary["skipped"]:
        if skip["why"] == REASON_NO_QUOTA:
            lines.append(f"{skip['source']}: skipped '{skip['phrase']}' - stopped after a rate limit")
        else:
            lines.append(f"{skip['source']}: skipped '{skip['phrase']}' - the {skip['why']} budget is spent")
    return lines


def print_summary(summary):
    window = summary.get("window") or {}
    if window:
        print(f"Window: {window['start']} to {window['end']}")
    if not summary["sources"]:
        print("No source is switched on.")
    for name, info in summary["sources"].items():
        for line in source_lines(name, info):
            print(line)
    for line in skip_lines(summary):
        print(line)
    if summary.get("pruned"):
        print(f"Pruned {summary['pruned']} stored post{'s' if summary['pruned'] != 1 else ''}"
              " older than the window plus 30 days")
    print(f"Requests made: {summary['requests']}")


# ── Who's asking, inside the idea check ───────────────────────────────────

SHOWN_ROWS = 10
SNIPPET_CHARS = 160


def _evidence(conn, source, window, phrases):
    """What this source holds for ``phrases`` inside the window, newest first. Withdrawn posts are not here."""
    phrases = list(phrases)
    if not phrases:
        return []
    marks = ",".join("?" for _ in phrases)
    rows = conn.execute(
        "SELECT DISTINCT e.raw_sha256, e.published_at, e.text, e.links FROM evidence e"
        " JOIN found f ON f.raw_sha256 = e.raw_sha256"
        f" WHERE f.source = ? AND f.withdrawn = 0 AND f.phrase IN ({marks})", [source, *phrases])
    found = []
    for row in rows:
        if row["published_at"][:10] < window["start"]:
            continue
        for link in json.loads(row["links"]):
            if link.get("source") == source:
                found.append({"link": link["link"], "published_at": link.get("published_at") or row["published_at"],
                              "author_key": link.get("author_key") or "unknown",
                              "snippet": row["text"][:SNIPPET_CHARS]})
    found.sort(key=lambda item: (item["published_at"], item["link"]), reverse=True)
    return found


def whos_asking(radar, idea, now, wait=False, sleeper=None):
    """The idea check's one call into this script. None when no source is switched on.

    Asks every switched-on source for the idea's phrases inside the budgets,
    then reports, per source, its honest state and the dated, linked posts it
    holds, plus the distinct people across sources (source-qualified, so the
    same name on two sources is two people). A failure here is reported in the
    answer and never raised: it cannot change what the idea check found.
    """
    settings = settings_from(radar)
    phrases = phrases_from_idea(idea)
    if not settings["db_path"] or not enabled_sources(settings) or not phrases:
        return None
    quiet = busy_window(now)
    if quiet is not None:
        ends = quiet[1].strftime("%H:%M")
        if not wait:
            return {"state": "skipped",
                    "reason": f"busy window until {ends} UTC; the radar is running and nothing was asked"}
        (sleeper or time.sleep)(max(1, int((quiet[1] - now).total_seconds())))
        now = quiet[1]
    try:
        token = radar.gh_auth_token() if hasattr(radar, "gh_auth_token") else os.environ.get("GITHUB_TOKEN", "")
        conn = open_store(settings["db_path"])
        try:
            summary = run_check(settings, phrases, now, conn, token, getattr(radar, "wait_for_rate_limit", None))
            window = summary["window"]
            people = set()
            sources = {}
            for name, info in summary["sources"].items():
                items = _evidence(conn, name, window, phrases)
                people.update(item["author_key"] for item in items if item["author_key"] != "unknown")
                info["items"] = items[:SHOWN_ROWS]
                info["hidden"] = max(0, len(items) - SHOWN_ROWS)
                sources[name] = info
        finally:
            conn.close()
    except (DemandError, sqlite3.Error, OSError) as exc:
        return {"state": "unavailable", "reason": f"{type(exc).__name__}: {exc}"}
    return {"state": "answered", "window": window, "people": len(people), "requests": summary["requests"],
            "sources": sources, "skipped": summary["skipped"], "pruned": summary.get("pruned", 0)}


def _quoted(text):
    """Source text as one quoted line: nothing in it can open a link, a tag, a heading or code."""
    cleaned = "".join(" " if ch in "[]<>`|\\" else ch for ch in text).replace('"', "'")
    return '"' + _WHITESPACE.sub(" ", cleaned).strip() + '"'


def render_whos_asking(asking):
    """Markdown lines for the idea check's answer. Quoted text is data and stays one line."""
    lines = ["", "## Who's asking"]
    if asking["state"] == "skipped":
        lines.append(f"- skipped: {asking['reason']}")
        return lines
    if asking["state"] == "unavailable":
        lines.append(f"- who's asking is unavailable: {asking['reason']}")
        return lines
    window = asking["window"]
    lines.append(f"Window {window['start']} to {window['end']} UTC; {asking['people']} distinct people across sources.")
    for name, info in asking["sources"].items():
        lines.extend(f"- {line}" if not line.startswith("  ") else line for line in source_lines(name, info))
        for item in info["items"]:
            lines.append(f"  - {item['published_at'][:10]} {item['author_key']} [{item['link']}] {_quoted(item['snippet'])}")
        if info["hidden"]:
            lines.append(f"  - {info['hidden']} more not shown")
    for line in skip_lines({"skipped": asking["skipped"]}):
        lines.append(f"- {line}")
    return lines


# ── The T1 report ─────────────────────────────────────────────────────────
#
# T1 (approved design): a source earns its place only if, over the period, it
# produced a useful find that no other source produced and the radar did not
# already know. "Useful" is Sahil's own mark (source idea-check, state useful)
# and "produced" means the source's stored posts name the repo. Nothing is
# judged on too little: the bar is stated, and a source that was not answering
# is never switched off for its silence. The report only reads.

REPORT_DAYS = 28
MIN_SEARCHES = 5
MIN_USEFUL_MARKS = 3
MARK_SOURCE = "idea-check"
RADAR_SOURCES = ("library", "radar_lists", "radar_state")  # the catalogue alone is not "the radar knew"


def _when(text):
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def useful_marks(radar, since):
    """The repos Sahil marked useful himself, inside the period. Seeded or imported marks never count."""
    names = []
    for event in radar.read_outcomes(state="useful"):
        moment = _when(event.get("last_at"))
        if event.get("source") == MARK_SOURCE and moment is not None and moment >= since:
            names.append(str(event["finding"]).lower())
    return sorted(set(names))


def radar_knew(index_path, names):
    """{name: True/False} from the idea index, or None when there is no index to ask."""
    if not index_path or not os.path.exists(index_path):
        return None
    try:
        conn = sqlite3.connect(f"file:{index_path}?mode=ro", uri=True, timeout=30)
    except sqlite3.Error:
        return None
    try:
        known = {}
        for name in names:
            row = conn.execute("SELECT sources FROM repos WHERE full_name = ?", (name,)).fetchone()
            sources = []
            if row:
                try:
                    sources = json.loads(row[0])
                except (TypeError, json.JSONDecodeError):
                    sources = str(row[0]).split("; ")
            known[name] = any(source in RADAR_SOURCES for source in sources)
        return known
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _names_in(text, names):
    """The marked repos this text names: owner/name on its own, or inside a github.com link."""
    lowered = text.lower()
    return {name for name in names
            if re.search(r"(?<![a-z0-9_.-])" + re.escape(name) + r"(?![a-z0-9_.-])", lowered)}


def report(radar, settings, now, days=REPORT_DAYS):
    """What each source found, against Sahil's useful marks, and what T1 says about it."""
    since = now - timedelta(days=days)
    window = {"start": (now - timedelta(days=settings["window_days"])).strftime("%Y-%m-%d"),
              "end": now.strftime("%Y-%m-%d")}
    marks = useful_marks(radar, since)
    knew = radar_knew(radar.SETTINGS.get("index.db_path"), marks)
    sources = [name for name in SOURCE_ORDER if settings["sources"].get(name)]
    counts, stored = {}, {}
    if settings["db_path"] and os.path.exists(settings["db_path"]):
        conn = sqlite3.connect(f"file:{settings['db_path']}?mode=ro", uri=True, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            for name in SOURCE_ORDER:
                rows = conn.execute("SELECT state FROM coverage WHERE source = ? AND attempted_at >= ?",
                                    (name, since.strftime("%Y-%m-%dT%H:%M:%SZ"))).fetchall()
                counts[name] = rows
                if rows and name not in sources:
                    sources.append(name)
            for name in sources:
                evidence = conn.execute(
                    "SELECT DISTINCT e.raw_sha256, e.link, e.text, e.links FROM evidence e"
                    " JOIN found f ON f.raw_sha256 = e.raw_sha256"
                    " WHERE f.source = ? AND f.withdrawn = 0 AND substr(e.published_at, 1, 10) >= ?",
                    (name, window["start"])).fetchall()
                stored[name] = evidence
        finally:
            conn.close()
    sources.sort(key=SOURCE_ORDER.index)
    result = {"days": days, "window": window, "searches_needed": MIN_SEARCHES, "marks_needed": MIN_USEFUL_MARKS,
              "useful_marks": len(marks), "index_available": knew is not None, "sources": {}, "note": ""}
    found = {}
    for name in sources:
        posts, people, names = 0, set(), set()
        for row in stored.get(name, []):
            posts += 1
            for link in json.loads(row["links"]):
                if link.get("source") == name and link.get("author_key", "unknown") != "unknown":
                    people.add(link["author_key"])
            names |= _names_in(f"{row['link']} {row['text']}", marks)
        found[name] = names
        states = [row["state"] for row in counts.get(name, [])]
        result["sources"][name] = {
            "searches_answered": sum(1 for state in states if state in (STATE_OK, STATE_PARTIAL)),
            "searches_unanswered": sum(1 for state in states if state in (STATE_REFUSED, STATE_FAILED)),
            "posts": posts, "people": len(people), "useful_found": sorted(names),
        }
    for name, info in result["sources"].items():
        others = set().union(*[found[other] for other in found if other != name]) if len(found) > 1 else set()
        info["radar_knew"] = sorted(n for n in info["useful_found"] if knew and knew.get(n))
        info["unique_useful_missed"] = sorted(
            n for n in info["useful_found"] if n not in others and knew is not None and not knew.get(n))
        info["verdict"] = _verdict(info, len(marks), knew is not None)
    verdicts = [info["verdict"] for info in result["sources"].values()]
    if len(verdicts) > 1 and all(v.startswith("switch off") for v in verdicts) \
            and all(info["useful_found"] for info in result["sources"].values()):
        result["note"] = ("every source overlaps the others on every useful find: keep at least one."
                          " Which one is a decision, not a default.")
    return result


def _verdict(info, marks, index_available):
    answered, unanswered = info["searches_answered"], info["searches_unanswered"]
    if unanswered and unanswered >= answered:
        return (f"no verdict: not answering ({unanswered} searches refused or failed,"
                f" {answered} answered); a silent source is not a useless one")
    if not index_available:
        return "no verdict: the index is not built, so what the radar already knew cannot be judged"
    short = []
    if answered < MIN_SEARCHES:
        short.append(f"{MIN_SEARCHES - answered} more searches")
    if marks < MIN_USEFUL_MARKS:
        short.append(f"{MIN_USEFUL_MARKS - marks} more useful marks")
    if short:
        return "no verdict yet: needs " + " and ".join(short)
    if info["unique_useful_missed"]:
        return "earns its place"
    return ("switch off: no useful find that no other source made and the radar did not already know"
            f" in {answered} searches")


def report_lines(data):
    lines = [f"T1: does each source earn its place (last {data['days']} days, window {data['window']['start']}"
             f" to {data['window']['end']})",
             f"Bar: at least {data['searches_needed']} searches per source and at least {data['marks_needed']}"
             " useful marks before any source is judged.",
             f"Marks considered: {data['useful_marks']} useful marks (your own, source {MARK_SOURCE})."]
    if not data["index_available"]:
        lines.append("The idea index is not built: the radar's own knowledge cannot be judged yet.")
    for name, info in data["sources"].items():
        lines.append(f"{name}: {info['verdict']}")
        lines.append(f"  {info['searches_answered']} searches answered, {info['searches_unanswered']} not;"
                     f" {info['posts']} posts, {info['people']} people")
        for repo in info["useful_found"]:
            tags = []
            if repo in info["unique_useful_missed"]:
                tags.append("only this source; the radar did not know it")
            if repo in info["radar_knew"]:
                tags.append("the radar already knew it")
            lines.append(f"  useful find: {repo}" + (f" ({'; '.join(tags)})" if tags else " (also found elsewhere)"))
    if data["note"]:
        lines.append(f"Note: {data['note']}")
    if not data["sources"]:
        lines.append("No source is switched on and none has answered a search yet.")
    return lines


def run_report(argv):
    days = REPORT_DAYS
    if "--days" in argv:
        index = argv.index("--days")
        try:
            days = int(argv[index + 1])
            if days < 1:
                raise ValueError
        except (IndexError, ValueError):
            raise DemandError("--days needs a whole number of days, 1 or more") from None
    radar = load_radar_module(settings_path_from(argv))
    settings = settings_from(radar)
    if not settings["db_path"]:
        raise DemandError("demand.db_path is not set; there is nothing to report on")
    data = report(radar, settings, datetime.now(timezone.utc), days)
    if "--json" in argv:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print("\n".join(report_lines(data)))
    return 0


def _idea_from(argv):
    if "--idea-file" in argv:
        index = argv.index("--idea-file")
        if index + 1 >= len(argv):
            raise DemandError("--idea-file needs a path")
        with open(argv[index + 1], encoding="utf-8") as handle:
            return handle.read()
    if "--idea" in argv:
        index = argv.index("--idea")
        if index + 1 >= len(argv):
            raise DemandError("--idea needs the idea")
        return argv[index + 1]
    raise DemandError("check needs --idea or --idea-file")


def main(argv):
    if os.environ.get("DRY_RUN") == "1":
        print(f"[DRY_RUN] {SCRIPT_NAME}")
        return 0
    if "--help" in argv or "-h" in argv:
        print(USAGE)
        return 0
    if argv and argv[0] == "report":
        try:
            return run_report(argv)
        except DemandError as exc:
            print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
            return 2
    try:
        if not argv or argv[0] != "check":
            raise DemandError("the only commands are 'check' and 'report'")
        idea = _idea_from(argv)
        phrases = phrases_from_idea(idea)
        if not phrases:
            raise DemandError("the idea is empty")
    except DemandError as exc:
        print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
        return 2
    try:
        settings_path = settings_path_from(argv)
        radar = load_radar_module(settings_path)
    except DemandError as exc:
        print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
        return 2
    settings = settings_from(radar)
    if not settings["db_path"]:
        print(f"{SCRIPT_NAME}: demand.db_path is not set; the sources are off until the settings file sets it",
              file=sys.stderr)
        return 2
    if not enabled_sources(settings):
        print(f"{SCRIPT_NAME}: no demand source is switched on", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    quiet = busy_window(now)
    if quiet is not None:
        ends = quiet[1].strftime("%H:%M")
        if "--wait" not in argv:
            print(f"Skipped: inside the radar's quiet window until {ends} UTC; no search was made."
                  " Run again later, or with --wait to sleep until it ends.")
            return 4
        time.sleep(max(1, int((quiet[1] - now).total_seconds())))
        now = datetime.now(timezone.utc)
    token = radar.gh_auth_token() if hasattr(radar, "gh_auth_token") else os.environ.get("GITHUB_TOKEN", "")
    conn = open_store(settings["db_path"])
    try:
        summary = run_check(settings, phrases, now, conn, token, getattr(radar, "wait_for_rate_limit", None))
    finally:
        conn.close()
    print_summary(summary)
    if any(info["state"] in (STATE_REFUSED, STATE_FAILED) or info.get("bad")
           for info in summary["sources"].values()):
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
