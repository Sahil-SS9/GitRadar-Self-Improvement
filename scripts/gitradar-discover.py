#!/usr/bin/env python3
"""
GitHub Radar — Automated Repo Discovery Pipeline (v4.1.0, Community Edition)
Dual-mode: daily (lightweight new finds) + weekly (full re-evaluation).

Daily mode (default, `--mode daily`):
- Queries GitHub Search API for repos pushed in last 7 days
- Deduplicates against cache (14-day TTL)
- Scrapes GitHub Trending (daily + weekly pages) as a primary source
- Outputs: clean text summary to stdout + discoveries.json

Weekly mode (`--mode weekly`):
- Full re-scan without cache dedup
- Compares each found repo's pushed_at against cached last_pushed
- Flags repos with new activity since last weekly check
- Refreshes cache with updated pushed_at timestamps
- Outputs: clean text summary + discoveries.json

v4.1.0 — Dual-mode, pushed_at tracking, trending as primary source.
"""

import collections
import copy
import difflib
import hashlib
import html as _html
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import uuid
import time
import fcntl
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone, timedelta

# Disabled / dry-run boundary. DRY_RUN=1 must stop the script before any
# collection, tuning, state write or delivery, so it comes before everything
# else, including --help and the settings file.
DRY_RUN = os.environ.get("DRY_RUN") == "1"

if DRY_RUN:
    print(f"[DRY_RUN] {os.path.basename(__file__)}")
    sys.exit(0)

# ── Mode ─────────────────────────────────────────────────────────────

MODE = "daily"  # default, overridden by --mode weekly
if "--mode" in sys.argv:
    idx = sys.argv.index("--mode")
    if idx + 1 < len(sys.argv):
        MODE = sys.argv[idx + 1]
if "--help" in sys.argv or "-h" in sys.argv:
    print(f"Usage: {sys.argv[0]} [--mode daily|weekly] [--settings PATH]")
    print()
    print("  --mode daily   (default) Lightweight new-find scan with cache dedup")
    print("  --mode weekly  Full re-evaluation: re-scans cached repos and flags new activity")
    print("  --settings PATH  JSON file of operator settings (see config/settings.example.json)")
    print()
    print("Outputs:")
    print("  - Clean human-readable summary to stdout")
    print("  - discoveries.json (full structured results), cache and history, in the data folder:")
    print("    data/ beside scripts/, unless paths.data_dir is set in the settings file")
    print("  - HTML report, repos list and run records, in <output folder>/<date>/:")
    print("    output/ beside scripts/, unless paths.output_dir is set in the settings file")
    sys.exit(0)

# ── Settings ─────────────────────────────────────────────────────────
#
# Everything an operator may change lives in one JSON file, given with
# ``--settings PATH``. The file is read and checked here, before any path is
# created, request made or subprocess started: an unknown key or a bad value
# stops the run with a message and exit code 2. Without the flag every
# setting has the default below.


class SettingsError(Exception):
    """The settings file is unreadable, or holds an unknown key or bad value."""


def _is_text(value):
    return isinstance(value, str) and value.strip() != ""


def _is_file_prefix(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._-]+", value) is not None


def _is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_demand_window(value):
    # Fixed by the approved design, not tuned: the one window is 365 days.
    return value == 365 and isinstance(value, int) and not isinstance(value, bool)


def _is_score(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100


def _is_word_list(value):
    # Words are matched against lower-cased text, so a capital letter could never
    # match, and a word listed twice would count double: refuse both.
    return (
        isinstance(value, list)
        and all(isinstance(w, str) and w != "" and w == w.strip().lower() for w in value)
        and len(set(value)) == len(value)
    )


def _is_min_marks(value):
    """The marks bar for learning: a whole number, 50 or more, never lowered below that."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 50


def _is_flag(value):
    """A switch is true or false, never the string "true" or the number 1."""
    return isinstance(value, bool)


SCORING_ENGINES = ("stack", "keywords")


def _is_scoring_engine(value):
    return isinstance(value, str) and value in SCORING_ENGINES


def _is_attach_tag(value):
    # Goes straight in front of a file path on one line: no spaces or line breaks, and short.
    return isinstance(value, str) and len(value) <= 32 and re.fullmatch(r"\S*", value) is not None


STDOUT_FORMATS = ("text", "chat")


def _is_stdout_format(value):
    return isinstance(value, str) and value in STDOUT_FORMATS


def _is_env_name(value):
    # A variable NAME, never a value: a pasted key fails this and is not echoed.
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value) is not None


def _is_https_base_url(value):
    if not isinstance(value, str):
        return False
    parts = urllib.parse.urlsplit(value)
    return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc


def _is_path_list(value):
    # A list of paths: files, folders or glob patterns. Blanks and non-strings are refused.
    return isinstance(value, list) and all(isinstance(p, str) and p.strip() != "" for p in value)


Setting = collections.namedtuple("Setting", "check default wanted is_path", defaults=(False,))

# dotted key -> Setting(check, default, what the value must be, is_path)
# A path may be absolute, start with ~, or be relative to the settings file.
SETTING_SPECS = {
    "http.user_agent": Setting(_is_text, "GitRadar/1.0", "a non-empty string"),
    "paths.data_dir": Setting(_is_text, None, "a folder path", True),
    "paths.output_dir": Setting(_is_text, None, "a folder path", True),
    "output.file_prefix": Setting(
        _is_file_prefix, "gitradar", "letters, digits, dot, dash or underscore only"
    ),
    "trending.enrich_limit": Setting(_is_count, 5, "a whole number, 0 or more"),
    # Some chat tools attach a file when the "Full detail" line carries their own tag before the path.
    # What a run prints to stdout: "text" is the plain report; "chat" is the short post for a chat tool.
    "output.stdout_format": Setting(_is_stdout_format, "text", 'one of "text" or "chat"'),
    "output.attach_tag": Setting(_is_attach_tag, "", "up to 32 characters with no spaces or line breaks (may be empty)"),
    # The hosted-model "why" line is off unless all three of these are set.
    "enrich.base_url": Setting(_is_https_base_url, None, "an https URL without credentials"),
    "enrich.model": Setting(_is_text, None, "a non-empty string"),
    "enrich.api_key_env": Setting(
        _is_env_name, None, "the NAME of an environment variable (letters, digits, underscore), not the key itself"
    ),
    "enrich.audience": Setting(_is_text, "a software developer", "a non-empty string"),
    # The keyword scorer. Defaults are generic; an operator's own words go in the settings file.
    "scoring.relevance_words.high": Setting(
        _is_word_list,
        ["mcp server", "mcp", "agent", "agentic", "llm", "orchestration", "rag", "memory", "skill", "plugin"],
        "a list of distinct lowercase words (no blanks)",
    ),
    "scoring.relevance_words.generic": Setting(
        _is_word_list,
        ["python", "typescript", "rust", "cli", "tui", "terminal", "proxy", "filter", "automation"],
        "a list of distinct lowercase words (no blanks)",
    ),
    # Which scorer ranks the repos: "stack" reads config/stack.json (falling back to the
    # keyword rules if it cannot load); "keywords" always uses the keyword rules below.
    "scoring.engine": Setting(_is_scoring_engine, "stack", 'one of "stack" or "keywords"'),
    "scoring.weights.high": Setting(_is_score, 20, "a whole number from 0 to 100"),
    "scoring.weights.generic": Setting(_is_score, 5, "a whole number from 0 to 100"),
    "scoring.weights.signal_floor": Setting(_is_score, 20, "a whole number from 0 to 100"),
    "scoring.bands.high": Setting(_is_score, 70, "a whole number from 0 to 100"),
    "scoring.bands.extract": Setting(_is_score, 60, "a whole number from 0 to 100"),
    "scoring.bands.relevance_floor": Setting(_is_score, 10, "a whole number from 0 to 100"),
    "scoring.class_words.tooling": Setting(_is_word_list, ["mcp server", "mcp", "plugin", "skill"], "a list of distinct lowercase words (no blanks)"),
    "scoring.class_words.product": Setting(_is_word_list, ["product", "saas", "platform", "app"], "a list of distinct lowercase words (no blanks)"),
    "scoring.class_words.tool": Setting(_is_word_list, ["proxy", "filter", "terminal", "cli", "tui"], "a list of distinct lowercase words (no blanks)"),
    "scoring.reasons.tooling": Setting(_is_text, "Useful tooling or extension point worth trialling.", "a non-empty string"),
    "scoring.reasons.product": Setting(_is_text, "Could become a standalone product or fork.", "a non-empty string"),
    "scoring.reasons.tool": Setting(
        _is_text, "High-score repo: evaluate for adoption before installing.", "a non-empty string"
    ),
    # ── Stage 1: the four lanes, the search cap and the two run rules ──
    # Every switch here is neutral by default: a Stage 0 settings file says
    # nothing about them and therefore keeps its exact behaviour.
    "lanes.catalogue.enabled": Setting(_is_flag, False, "true or false"),
    "lanes.catalogue.url": Setting(
        _is_https_base_url,
        "https://hermes-agent.nousresearch.com/docs/api/plugin-catalog.json",
        "an https URL without credentials",
    ),
    # An operator that already caches the catalogue can point at the file
    # instead; it is read like a download and never written.
    "lanes.catalogue.file": Setting(_is_text, None, "a file path", True),
    "lanes.catalogue.max_bytes": Setting(_is_count, 8_000_000, "a whole number, 0 or more"),
    "lanes.catalogue.timeout": Setting(_is_count, 20, "a whole number, 0 or more"),
    "lanes.match.enabled": Setting(_is_flag, False, "true or false"),
    "lanes.match.terms": Setting(
        _is_word_list, [], "a list of distinct lowercase words (no blanks)"
    ),
    "lanes.match.star_floor": Setting(_is_count, 5, "a whole number, 0 or more"),
    "lanes.small_new.enabled": Setting(_is_flag, False, "true or false"),
    "lanes.small_new.topics": Setting(
        _is_word_list, [], "a list of distinct lowercase words (no blanks)"
    ),
    "lanes.small_new.star_floor": Setting(_is_count, 5, "a whole number, 0 or more"),
    "lanes.small_new.max_searches": Setting(_is_count, 2, "a whole number, 0 or more"),
    "lanes.small_new.created_days": Setting(_is_count, 30, "a whole number, 0 or more"),
    # 0 means no cap. A number is the most searches one run may spend.
    "search.cap_per_run": Setting(_is_count, 0, "a whole number, 0 or more"),
    # Off: every search floor rises with the tuned threshold, topic searches
    # included. On: a topic search keeps its own lower floor.
    "search.topic_star_floors": Setting(_is_flag, False, "true or false"),
    # Off: every search starts its own `gh auth token` lookup, as today.
    "search.cache_token": Setting(_is_flag, False, "true or false"),
    # Off: a refused search still leaves an ordinary-looking post and exit 0.
    "runs.honest_partial": Setting(_is_flag, False, "true or false"),
    # On, as the public tool behaved before Stage 0.
    "runs.stop_after_refusal": Setting(_is_flag, True, "true or false"),
    # Stage 3: idea check
    "index.db_path": Setting(_is_text, None, "a file path", True),
    "index.library_dir": Setting(_is_text, None, "a folder path", True),
    "index.radar_lists_dir": Setting(_is_text, None, "a folder path", True),
    "index.radar_state_dir": Setting(_is_text, None, "a folder path", True),
    "index.catalog_path": Setting(_is_text, None, "a JSON file path", True),
    "index.note_paths": Setting(_is_path_list, [], "a list of file, folder or glob paths (no blanks)"),
    # Stage 3: meaning search and phrase making. Both off by default; with them
    # off the idea check behaves exactly as before.
    "meaning.enabled": Setting(_is_flag, False, "true or false"),
    "meaning.socket": Setting(_is_text, None, "a socket path", True),
    # A model name and a revision are names, not paths: they must not be
    # resolved against the settings folder the way a directory is.
    "meaning.model": Setting(_is_text, None, "a model name"),
    "meaning.revision": Setting(_is_text, None, "a revision"),
    "meaning.timeout": Setting(_is_count, 5, "a whole number, 0 or more"),
    "github.search_workers": Setting(_is_count, 8, "a whole number, 1 or more"),
    # Stage 3G: repository searches use a search-only token, named here and read
    # at use. Without it the searches still run, anonymously and slower.
    "github.search_token_env": Setting(_is_text, "GITRADAR_GITHUB_TOKEN",
                                       "an environment variable name"),
    # Scoped searches: the first terms asked again for small, recently pushed repos only. On a
    # plain best-match search a two-star repo that is exactly the idea sits under a hundred
    # popular ones that share its words; this brings that population to the surface.
    "github.scoped_searches": Setting(_is_count, 0, "a whole number, 0 or more"),
    "github.scoped_max_stars": Setting(_is_count, 200, "a whole number, 0 or more"),
    "github.scoped_months": Setting(_is_count, 18, "a whole number, 0 or more"),
    "phrases.enabled": Setting(_is_flag, False, "true or false"),
    "phrases.endpoint": Setting(_is_text, "http://127.0.0.1:8091/v1/chat/completions", "an http(s) address"),
    "phrases.model": Setting(_is_text, "auto", "a model name"),
    "phrases.timeout": Setting(_is_count, 20, "a whole number, 0 or more"),
    # Stage 3G: the pool the meaning pass ranks, after the searches have voted.
    "ranking.pool": Setting(_is_count, 300, "a whole number, 0 or more"),
    # Stage 3C: the web lane. The settings carry the environment variable's
    # NAME; the token is read at use and never written here or anywhere else.
    "web.enabled": Setting(_is_flag, False, "true or false"),
    "web.url": Setting(_is_text, "http://127.0.0.1:8088/mcp", "an http(s) address"),
    "web.token_env": Setting(_is_text, "GITRADAR_WEB_TOKEN", "an environment variable name"),
    "web.timeout": Setting(_is_count, 8, "a whole number, 0 or more"),
    "web.max_searches": Setting(_is_count, 5, "a whole number, 0 or more"),
    "web.limit": Setting(_is_count, 10, "a whole number, 0 or more"),
    # The registries lane: Hacker News, crates.io and npm, asked with the same terms
    # as the GitHub searches. Off by default; no credential is sent to any of them.
    "registries.enabled": Setting(_is_flag, False, "true or false"),
    "registries.sources": Setting(_is_text, "hackernews, crates",
                                  "a comma-separated list of hackernews, crates, npm"),
    "registries.max_searches": Setting(_is_count, 16, "a whole number, 0 or more"),
    "registries.timeout": Setting(_is_count, 6, "a whole number, 0 or more"),
    "registries.limit": Setting(_is_count, 30, "a whole number, 0 or more"),
    "registries.workers": Setting(_is_count, 4, "a whole number, 0 or more"),
    # The judge: a decision model reorders the top rows by "does this already build the idea?".
    # Off by default. When on, the idea's text leaves the machine for the judge's host.
    "judge.enabled": Setting(_is_flag, False, "true or false"),
    "judge.url": Setting(_is_text, "https://ollama.com/v1/systemone", "an http(s) address"),
    "judge.model": Setting(_is_text, "clef:27b", "a model name"),
    "judge.token_env": Setting(_is_text, "GITRADAR_JUDGE_TOKEN", "an environment variable name"),
    "judge.top": Setting(_is_count, 80, "a whole number, 0 or more"),
    "judge.workers": Setting(_is_count, 8, "a whole number, 0 or more"),
    "judge.batch": Setting(_is_count, 5, "a whole number, 0 or more"),
    "judge.timeout": Setting(_is_count, 10, "a whole number, 0 or more"),
    # GitRadar Studio, the local page for working through finds, ideas and the library.
    "studio.ideas_dir": Setting(_is_text, None, "a folder path", True),
    "studio.state_path": Setting(_is_text, None, "a file path", True),
    "studio.score_path": Setting(_is_text, None, "a file path", True),
    "studio.port": Setting(_is_count, 8823, "a whole number, 0 or more"),
    "studio.hide_words": Setting(_is_word_list, [], "a list of words"),
    "studio.radar_settings_path": Setting(_is_text, None, "a file path", True),
    "studio.agent_url": Setting(_is_text, None, "an http(s) address"),
    "studio.agent_key_env": Setting(_is_text, None, "an environment variable name"),
    "studio.agent_model": Setting(_is_text, "hermes-agent", "a model name"),
    "studio.agent_timeout": Setting(_is_count, 150, "a whole number, 0 or more"),
    # ── Stage 4b: learning from marks ──
    # Off, and inert: nothing is read, written or reordered until a version is activated.
    "learning.enabled": Setting(_is_flag, False, "true or false"),
    "learning.record_impressions": Setting(_is_flag, False, "true or false"),
    "learning.min_marks": Setting(_is_min_marks, 100, "a whole number, 50 or more"),
    # ── Stage 4a: who is asking ──
    # Off, and inert, until demand.db_path is set and a source is switched on.
    "demand.db_path": Setting(_is_text, None, "a file path", True),
    "demand.window_days": Setting(_is_demand_window, 365, "365 (the window is fixed, not tuned)"),
    # Requests are counted before they are made: per phrase, per check, per day.
    "demand.requests.per_phrase": Setting(_is_count, 2, "a whole number, 0 or more"),
    "demand.requests.per_check": Setting(_is_count, 6, "a whole number, 0 or more"),
    "demand.requests.per_day": Setting(_is_count, 40, "a whole number, 0 or more"),
    # Hacker News has its own daily pool, so a busy GitHub day cannot use it up.
    "demand.requests.hn_per_day": Setting(_is_count, 40, "a whole number, 0 or more"),
    # Off: the radar writes nothing to the demand file. On: it notes each search it
    # makes there, and the demand check counts them against the same day's cap.
    "demand.radar_shares_budget": Setting(_is_flag, False, "true or false"),
    "demand.sources.github_issues": Setting(_is_flag, False, "true or false"),
    "demand.sources.github_discussions": Setting(_is_flag, False, "true or false"),
    "demand.sources.hacker_news": Setting(_is_flag, False, "true or false"),
}

# A value here may be a pasted secret or hold credentials, so it is never echoed back.
SECRET_SHAPED = {"enrich.api_key_env", "enrich.base_url"}

# Settings that only make sense as a set: all of them or none.
SETTING_GROUPS = (("enrich.base_url", "enrich.model", "enrich.api_key_env"),)

# Checks between settings: (keys, test on the values, message). A rule is skipped
# when one of its keys already has a problem, so one mistake is reported once.
SETTING_RULES = (
    (
        ("scoring.bands.high", "scoring.bands.extract"),
        lambda v: v["scoring.bands.high"] >= v["scoring.bands.extract"],
        "scoring.bands.high must not be lower than scoring.bands.extract, or the top class could never apply",
    ),
)

_SETTING_SECTIONS = {
    ".".join(key.split(".")[:depth])
    for key in SETTING_SPECS
    for depth in range(1, len(key.split(".")))
}


def _walk_settings(node, prefix=""):
    """Yield (dotted key, value, is_known) for every entry of a settings object."""
    for key, value in node.items():
        dotted = prefix + str(key)
        if dotted in SETTING_SPECS:
            yield dotted, value, True
        elif dotted in _SETTING_SECTIONS and isinstance(value, dict):
            yield from _walk_settings(value, dotted + ".")
        else:
            yield dotted, value, False


def load_settings(path):
    """Return every setting (defaults filled in) from ``path``, or the defaults.

    Raises SettingsError listing every problem found, not just the first.
    """
    values = {key: spec.default for key, spec in SETTING_SPECS.items()}
    if path is None:
        return values
    try:
        with open(path, encoding="utf-8") as handle:
            document = json.load(handle)
    except OSError as exc:
        raise SettingsError(f"cannot read {path}: {exc.strerror or exc}")
    except ValueError as exc:
        raise SettingsError(f"{path} is not valid JSON: {exc}")
    if not isinstance(document, dict):
        raise SettingsError(f"{path} must hold one JSON object at the top level")

    problems = []
    bad_keys = set()
    for dotted, value, known in _walk_settings(document):
        if not known:
            hint = difflib.get_close_matches(dotted, list(SETTING_SPECS), n=1)
            suffix = f' (did you mean "{hint[0]}"?)' if hint else ""
            problems.append(f'unknown setting "{dotted}"{suffix}')
            continue
        spec = SETTING_SPECS[dotted]
        if not spec.check(value):
            bad_keys.add(dotted)
            shown = "(not shown)" if dotted in SECRET_SHAPED else json.dumps(value)
            problems.append(f'"{dotted}" must be {spec.wanted}, got {shown}')
        elif spec.is_path:
            here = os.path.dirname(os.path.abspath(path))
            values[dotted] = os.path.normpath(os.path.join(here, os.path.expanduser(value)))
        else:
            values[dotted] = value
    for group in SETTING_GROUPS:
        given = [key for key in group if values[key] is not None]
        if given and len(given) != len(group):
            absent = ", ".join(key for key in group if values[key] is None)
            problems.append(f"{', '.join(group)} must be set together; missing: {absent}")
    for keys, holds, message in SETTING_RULES:
        if not bad_keys.intersection(keys) and not holds(values):
            problems.append(message)
    if problems:
        raise SettingsError(
            f"{path} has {len(problems)} problem(s):\n" + "\n".join(f"  - {line}" for line in problems)
        )
    return values


def _settings_path_from_argv():
    if "--settings" not in sys.argv:
        return None
    index = sys.argv.index("--settings")
    if index + 1 >= len(sys.argv) or sys.argv[index + 1].startswith("--"):
        raise SettingsError("--settings needs a path to a JSON file")
    return sys.argv[index + 1]


try:
    SETTINGS_PATH = _settings_path_from_argv()
    SETTINGS = load_settings(SETTINGS_PATH)
except SettingsError as _settings_error:
    print(f"{os.path.basename(__file__)}: settings error: {_settings_error}", file=sys.stderr)
    sys.exit(2)

USER_AGENT = SETTINGS["http.user_agent"]
TRENDING_ENRICH_LIMIT = SETTINGS["trending.enrich_limit"]  # bounded: at most this many lookups per run
ENRICH_BASE_URL = SETTINGS["enrich.base_url"]
ENRICH_MODEL = SETTINGS["enrich.model"]
ENRICH_KEY_ENV = SETTINGS["enrich.api_key_env"]
ENRICH_AUDIENCE = SETTINGS["enrich.audience"]
ATTACH_TAG = SETTINGS["output.attach_tag"]
STDOUT_FORMAT = SETTINGS["output.stdout_format"]
SCORING_ENGINE = SETTINGS["scoring.engine"]
RELEVANCE_HIGH = list(SETTINGS["scoring.relevance_words.high"])
RELEVANCE_GENERIC = list(SETTINGS["scoring.relevance_words.generic"])
RELEVANCE_HIGH_WEIGHT = SETTINGS["scoring.weights.high"]
RELEVANCE_GENERIC_WEIGHT = SETTINGS["scoring.weights.generic"]
RELEVANCE_SIGNAL_FLOOR = SETTINGS["scoring.weights.signal_floor"]
CLASSIFY_HIGH = SETTINGS["scoring.bands.high"]
CLASSIFY_EXTRACT = SETTINGS["scoring.bands.extract"]
RELEVANCE_FLOOR = SETTINGS["scoring.bands.relevance_floor"]
CLASSIFY_TOOLING_WORDS = list(SETTINGS["scoring.class_words.tooling"])
CLASSIFY_PRODUCT_WORDS = list(SETTINGS["scoring.class_words.product"])
CLASSIFY_TOOL_WORDS = list(SETTINGS["scoring.class_words.tool"])
CLASSIFY_REASON_TOOLING = SETTINGS["scoring.reasons.tooling"]
CLASSIFY_REASON_PRODUCT = SETTINGS["scoring.reasons.product"]
CLASSIFY_REASON_TOOL = SETTINGS["scoring.reasons.tool"]

# Stage 1 lanes and run rules. Nothing here acts unless its switch is on.
SEARCH_CAP = SETTINGS["search.cap_per_run"]
TOPIC_STAR_FLOORS = SETTINGS["search.topic_star_floors"]
CACHE_TOKEN = SETTINGS["search.cache_token"]
CATALOGUE_ENABLED = SETTINGS["lanes.catalogue.enabled"]
CATALOGUE_URL = SETTINGS["lanes.catalogue.url"]
CATALOGUE_FILE = SETTINGS["lanes.catalogue.file"]
CATALOGUE_MAX_BYTES = SETTINGS["lanes.catalogue.max_bytes"]
CATALOGUE_TIMEOUT = SETTINGS["lanes.catalogue.timeout"]
MATCH_ENABLED = SETTINGS["lanes.match.enabled"]
MATCH_TERMS = list(SETTINGS["lanes.match.terms"])
MATCH_STAR_FLOOR = SETTINGS["lanes.match.star_floor"]
SMALL_NEW_ENABLED = SETTINGS["lanes.small_new.enabled"]
SMALL_NEW_TOPICS = list(SETTINGS["lanes.small_new.topics"])
SMALL_NEW_STAR_FLOOR = SETTINGS["lanes.small_new.star_floor"]
SMALL_NEW_MAX_SEARCHES = SETTINGS["lanes.small_new.max_searches"]
SMALL_NEW_CREATED_DAYS = SETTINGS["lanes.small_new.created_days"]
HONEST_PARTIAL = SETTINGS["runs.honest_partial"]
STOP_AFTER_REFUSAL = SETTINGS["runs.stop_after_refusal"]

# ── Data Paths ──────────────────────────────────────────────────────

# State lives in DATA_DIR; each day's reports, manifests and commit pointers
# live in a folder named for the day under OUTPUT_DIR. Both default to
# folders beside scripts/ and can be moved with the settings file.
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = SETTINGS["paths.data_dir"] or os.path.join(_SCRIPT_DIR, "..", "data")
CACHE_FILE = os.path.join(DATA_DIR, "cache.json")
OUTPUT_FILE = os.path.join(DATA_DIR, "discoveries.json")
METRICS_FILE = os.path.join(DATA_DIR, "metrics.json")
THRESHOLDS_FILE = os.path.join(DATA_DIR, "thresholds.json")
CACHE_STATS_FILE = os.path.join(DATA_DIR, "cache-stats.json")
# Stage 1's catalogue lane keeps two small files of its own: the last good
# copy of the catalogue (so a failed download is not a lost lane), and the
# names it has already recorded as known (so a run lists only new entries).
CATALOGUE_CACHE_FILE = os.path.join(DATA_DIR, "catalogue-cache.json")
CATALOGUE_KNOWN_FILE = os.path.join(DATA_DIR, "catalogue-known.json")

DATE_STR = datetime.now(timezone.utc).strftime("%Y-%m-%d")
TIME_STR = datetime.now(timezone.utc).strftime("%H%M")
DAY_LABEL = datetime.now(timezone.utc).strftime("%d/%m/%Y")
TODAY_ISO = datetime.now(timezone.utc).strftime("%Y-%m-%d")

_PREFIX = SETTINGS["output.file_prefix"]
OUTPUT_DIR = SETTINGS["paths.output_dir"] or os.path.join(_SCRIPT_DIR, "..", "output")
OUTPUT_TODAY = os.path.join(OUTPUT_DIR, DATE_STR)
HTML_FILE = os.path.join(OUTPUT_TODAY, f"{_PREFIX}-{DATE_STR}-{TIME_STR}.html")
REPOS_TXT_FILE = os.path.join(OUTPUT_TODAY, f"{_PREFIX}-repos.txt")
# Per-mode artefacts: daily and weekly run on the same day, so each mode owns
# its files and neither replaces the other's. The shared name above carries no
# mode and is written only while it is still absent.
REPOS_TXT_MODE_FILE = os.path.join(OUTPUT_TODAY, f"{_PREFIX}-repos-{MODE}.txt")
DISCOVERIES_MODE_FILE = os.path.join(DATA_DIR, f"discoveries-{MODE}.json")
MANIFEST_FILE = os.path.join(OUTPUT_TODAY, f"{_PREFIX}-manifest-{MODE}.json")
COMMIT_FILE = os.path.join(OUTPUT_TODAY, f"{_PREFIX}-commit-{MODE}.json")
ATTEMPT_FILE = os.path.join(OUTPUT_TODAY, f"{_PREFIX}-attempt-{MODE}.json")

# ── Durable publication ─────────────────────────────────────────────
#
# Every state file here is read-modify-written, and daily and weekly runs
# can overlap. A plain open(path, "w") truncates before writing, so a crash
# or a competing writer could leave a half-written document that still looked
# like a completed run. Publish through a temp file in the same directory and
# os.replace() so a reader only ever sees a complete document.

_STATE_LOCK_NAME = ".state.lock"


_LOCK_STATE = threading.local()


class StateLock:
    """Reentrant exclusive advisory lock for a shared read-modify-write cycle.

    Atomic replacement stops torn files. It does not stop two writers each
    loading, modifying and saving, where the second silently discards the
    first's update.

    Reentrant within a thread: flock() is per open-file description, so a
    transaction that re-enters the lock through a helper would block on
    itself. Depth is tracked per thread; only the outermost acquisition
    touches the file lock.
    """

    def __init__(self, directory=None):
        self._dir = directory or DATA_DIR

    def __enter__(self):
        depth = getattr(_LOCK_STATE, "depth", 0)
        if depth == 0:
            os.makedirs(self._dir, exist_ok=True)
            fh = open(os.path.join(self._dir, _STATE_LOCK_NAME), "a+")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            _LOCK_STATE.fh = fh
        _LOCK_STATE.depth = depth + 1
        return self

    def __exit__(self, *exc_info):
        depth = getattr(_LOCK_STATE, "depth", 1) - 1
        _LOCK_STATE.depth = depth
        if depth <= 0:
            fh = getattr(_LOCK_STATE, "fh", None)
            if fh is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                finally:
                    fh.close()
                    _LOCK_STATE.fh = None
            _LOCK_STATE.depth = 0
        return False


def atomic_write_text(path, text):
    """Publish text atomically: temp file, fsync, replace."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path, data, indent=2):
    """Serialise and validate first, then publish atomically."""
    text = json.dumps(data, indent=indent, default=str)
    json.loads(text)
    return atomic_write_text(path, text)


# ── Committed generation ────────────────────────────────────────────
#
# A published discoveries.json is only trustworthy if it can be tied to the
# exact bytes and manifest that were committed together. The commit pointer
# is written last; a reader that finds no valid pointer must treat the file
# as uncommitted rather than assume it is current.



def new_generation_id(mode=None, when=None):
    """Unique-per-run identity. Content is bound separately by digest."""
    when = when or datetime.now(timezone.utc)
    return f"{when.strftime('%Y%m%dT%H%M%S%fZ')}-{mode or MODE}-{uuid.uuid4().hex[:8]}"


COMMIT_REQUIRED_FIELDS = (
    "generation", "mode", "date", "status",
    "discoveries_file", "discoveries_sha256",
    "manifest_file", "manifest_sha256",
)


def _read_bytes(path):
    """Read a file once and close it. Callers hash and parse the same buffer."""
    with open(path, "rb") as f:
        return f.read()


def _is_binding_text(value):
    """A binding field must be a non-empty, safe filename/identifier string.

    Metadata is parsed from JSON on disk, so its types are attacker- or
    corruption-controlled. Callers must not hand a list or dict to
    os.path.basename, path joins or int().
    """
    if not isinstance(value, str) or not value.strip():
        return False
    if "\x00" in value:
        return False
    # Safe filename: no directory components, no traversal.
    if os.path.sep in value or (os.path.altsep and os.path.altsep in value):
        return False
    return value not in (".", "..")


def _is_count(value, *, allow_none=True):
    """Counts must be real non-negative integers, never bools or strings."""
    if value is None:
        return allow_none
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _commit_schema_ok(commit):
    """Validate the commit container before any field is consumed."""
    if not isinstance(commit, dict):
        return False
    for field in COMMIT_REQUIRED_FIELDS:
        if field == "status":
            if commit.get(field) not in ("complete", "partial"):
                return False
            continue
        if field == "mode":
            if commit.get(field) not in ("daily", "weekly"):
                return False
            continue
        if field == "date":
            if not isinstance(commit.get(field), str) or not commit.get(field).strip():
                return False
            continue
        if field in ("discoveries_file", "manifest_file"):
            if not _is_binding_text(commit.get(field)):
                return False
            continue
        if not isinstance(commit.get(field), str) or not commit.get(field).strip():
            return False
    # Optional counts, when present, must be sane.
    for optional in ("repos_listed", "repos_found"):
        if optional in commit and not _is_count(commit.get(optional)):
            return False
    return True


def _manifest_schema_ok(manifest, commit):
    if not isinstance(manifest, dict):
        return False
    if manifest.get("generation") != commit["generation"]:
        return False
    if manifest.get("mode") != commit["mode"]:
        return False
    if manifest.get("discoveries_sha256") != commit["discoveries_sha256"]:
        return False
    for optional in ("repos_listed", "repos_found"):
        if optional in manifest and not _is_count(manifest.get(optional)):
            return False
    return True


def read_committed_discoveries(path=None):
    """Return (payload, commit) for a committed generation, else None.

    Fails closed. Required binding metadata is not optional: a pointer that
    omits a checksum is invalid, not "unverified but acceptable". Every
    artefact the commit promises is checked — the discoveries bytes and the
    manifest bytes — and the generation must agree across all three.
    """
    try:
        commit = json.loads(_read_bytes(COMMIT_FILE).decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    # Reject malformed metadata as "uncommitted", never as an exception.
    if not _commit_schema_ok(commit):
        return None
    if commit["status"] != "complete":
        return None
    if path is None:
        # Follow the pointer: it names the file whose bytes it binds. That is the per-mode
        # file, not the shared discoveries.json kept for older readers. As with the manifest
        # below, a configured path whose name matches wins, so a relocated data folder stays
        # self-consistent.
        for known in (OUTPUT_FILE, DISCOVERIES_MODE_FILE):
            if os.path.basename(known) == commit["discoveries_file"]:
                path = known
                break
        else:
            path = os.path.join(DATA_DIR, commit["discoveries_file"])
    pathlib_path = path
    if os.path.basename(pathlib_path) != commit["discoveries_file"]:
        return None

    # Discoveries: hash and parse the SAME bytes.
    try:
        raw = _read_bytes(pathlib_path)
    except OSError:
        return None
    if hashlib.sha256(raw).hexdigest() != commit["discoveries_sha256"]:
        return None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None

    # Manifest: present, byte-identical, and describing this generation.
    # Resolve against the configured manifest path first so an isolated or
    # relocated data root stays self-consistent.
    manifest_path = (MANIFEST_FILE
                     if os.path.basename(MANIFEST_FILE) == commit["manifest_file"]
                     else os.path.join(DATA_DIR, commit["manifest_file"]))
    try:
        mraw = _read_bytes(manifest_path)
    except OSError:
        return None
    if hashlib.sha256(mraw).hexdigest() != commit["manifest_sha256"]:
        return None
    try:
        manifest = json.loads(mraw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not _manifest_schema_ok(manifest, commit):
        return None

    return payload, commit


# ── Static Config ───────────────────────────────────────────────────

RECENCY_DAYS = 7
CREATED_RECENCY_DAYS = 90
MAX_RESULTS_PER_QUERY = 100
MAX_PAGES = 10  # GitHub caps search results at 1000
WEEKLY_PAGES = 5  # weekly uses fewer pages to stay within rate limits

# Trending: now scrapes BOTH daily and weekly as primary sources
TRENDING_URLS = [
    ("daily", "https://github.com/trending?since=daily"),
    ("weekly", "https://github.com/trending?since=weekly"),
]

# Base query templates — {stars} placeholder filled at runtime
QUERY_TEMPLATES = [
    # Primary: high-signal repos
    {"q": "stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 100},
    # Language expanders
    {"q": "language:python stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 50},
    {"q": "language:typescript stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 50},
    {"q": "language:go stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 50},
    {"q": "language:rust stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 50},
    # Topic targets (lower threshold by design)
    {"q": "topic:mcp stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 10},
    {"q": "topic:agent-framework stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 10},
    {"q": "topic:developer-tools stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 20},
    {"q": "topic:hermes-plugin stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 5},
    # v4.1: stack-specific queries
    {"q": "topic:react-native stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 20},
    {"q": "topic:flutter stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 20},
    {"q": "topic:voice-assistant stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 10},
    {"q": "topic:sports-prediction stars:>{stars}", "sort": "stars", "order": "desc", "star_base": 5},
]

# ── Default thresholds ──────────────────────────────────────────────

DEFAULT_THRESHOLDS = {
    # v4.1: tuned down from 100 — broader net with strong noise filtering
    "star_threshold": 75,
    "min_star_threshold": 25,
    "max_star_threshold": 500,
    "noise_keywords": ["awesome", "curated list", "awesome list", "learn", "tutorial", "list", "resource", "cheatsheet"],
    "language_filters": ["HTML", "CSS", "Markdown"],
    # High-precision spam patterns for star-farmed repos (date-suffixed names,
    # cracked-software bait). Conservative: must not catch llama-3 / gpt-4.
    "spam_name_patterns": [
        r"-(19|20)\d\d(-|$)",
        r"(?i)(crack|keygen|nulled|allprompts|free-?download|activation-?key|license-?key|-latest-|version-\d)",
    ],
    "dead_repo_forks_ratio": 3.0,
    "dead_repo_min_stars": 10,
    "consecutive_noise_high_days": 3,
    "consecutive_signal_good_days": 3,
    "consecutive_signal_low_days": 5,
    "noise_high_threshold_pct": 40.0,
    "noise_low_threshold_pct": 20.0,
    "signal_high_threshold_pct": 60.0,
    "signal_low_threshold_pct": 10.0,
    "star_adjust_step": 25,
    "history": [],
    "last_tuned": None,
}


# ── Thresholds ──────────────────────────────────────────────────────

def load_thresholds():
    """Load thresholds.json, falling back to defaults with a fresh history entry."""
    if not os.path.exists(THRESHOLDS_FILE):
        save_thresholds(DEFAULT_THRESHOLDS)
        return dict(DEFAULT_THRESHOLDS)
    try:
        with open(THRESHOLDS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        # Merge with defaults so new keys propagate
        merged = dict(DEFAULT_THRESHOLDS)
        merged.update(data)
        return merged
    except (json.JSONDecodeError, OSError):
        return dict(DEFAULT_THRESHOLDS)


def save_thresholds(thresholds):
    """Persist thresholds to disk, raising if the commit did not happen.

    Swallowing the failure let a caller announce a threshold that was never
    written.
    """
    atomic_write_json(THRESHOLDS_FILE, thresholds)


def tune_and_publish(noise_rate_pct, signal_rate_pct, acquisition_outcome=None):
    """Load, decide and publish thresholds as ONE transaction.

    The previous sequence loaded thresholds, tuned, then saved. Two
    overlapping runs could both load 100, one apply 100 -> 75, and the other
    publish its stale 100 decision — erasing the adjustment and one history
    event. Re-reading inside the lock means the decision is always made
    against the current settings.
    """
    with StateLock():
        current = load_thresholds()
        # self_tune mutates the dict it is handed, including the NESTED
        # history list, so a shallow copy would still share it and a failed
        # commit would report a history event that never reached disk.
        committed_before = copy.deepcopy(current)
        updated, actions = self_tune(
            current, noise_rate_pct, signal_rate_pct, acquisition_outcome
        )
        try:
            save_thresholds(updated)
        except Exception as e:
            return committed_before, list(actions) + [
                f"COMMIT FAILED: thresholds not written ({e}); "
                f"star_threshold remains {committed_before['star_threshold']}"
            ], False
        on_disk = load_thresholds()
        if on_disk.get("star_threshold") != updated.get("star_threshold"):
            return dict(on_disk), list(actions) + [
                f"COMMIT FAILED: read-back found star_threshold "
                f"{on_disk.get('star_threshold')}, not {updated.get('star_threshold')}"
            ], False
        return updated, actions, True


def build_queries(thresholds):
    base_threshold = thresholds["star_threshold"]
    queries = []
    for tpl in QUERY_TEMPLATES:
        if TOPIC_STAR_FLOORS and tpl["q"].startswith("topic:"):
            # A topic search exists to find small ecosystem repos. Raising its
            # floor with the general threshold hides exactly those repos, so
            # with the switch on it keeps the floor its template names.
            star_eff = tpl["star_base"]
        else:
            star_eff = max(tpl["star_base"], int(base_threshold * 0.75))
        q = tpl["q"].replace("{stars}", str(star_eff))
        queries.append({"q": q, "sort": tpl["sort"], "order": tpl["order"]})
    return queries


# ── Self-Tuning ─────────────────────────────────────────────────────

METRICS_LOOKBACK_DAYS = 7


def load_metrics():
    """Load metrics history from disk."""
    if not os.path.exists(METRICS_FILE):
        return []
    try:
        with open(METRICS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def append_metrics_entry(entry):
    """Append a metrics entry, prune to 365 max."""
    # Load -> append -> publish must be one critical section, or two overlapping
    # runs each read the same history and one run's entry is lost.
    try:
        with StateLock():
            metrics = load_metrics()
            metrics.append(entry)
            # Prune to 365 entries
            if len(metrics) > 365:
                metrics = metrics[-365:]
            atomic_write_json(METRICS_FILE, metrics)
    except (OSError, ValueError, TypeError) as e:
        print(f"WARN: Failed to write metrics: {e}", file=sys.stderr)


def self_tune(thresholds, noise_rate_pct, signal_rate_pct, acquisition_outcome=None):
    """Adjust the star threshold from signal quality.

    A run whose acquisition failed is not an observation: an outage that
    yields zero repos produced signal_rate 0% and used to steer the tuner
    as if the query policy had genuinely gone bad. Such runs are recorded
    as SKIP and leave the threshold untouched.
    """
    actions = []
    if acquisition_outcome not in (None, ACQ_OK):
        actions.append(
            f"SKIP: acquisition {acquisition_outcome} — not tuning from an "
            f"incomplete scan (star_threshold stays at "
            f"{thresholds['star_threshold']})"
        )
        return thresholds, actions
    metrics = load_metrics()
    today = {
        "noise_rate_pct": noise_rate_pct,
        "signal_rate_pct": signal_rate_pct,
        "observation_eligible": acquisition_outcome in (None, ACQ_OK),
        "acquisition_outcome": acquisition_outcome,
    }
    # Only genuine observations may inform the controller. Rows explicitly
    # marked ineligible (failed/partial acquisition) are excluded so a bad
    # run cannot shift a later decision. Legacy rows predate the marker and
    # have no recorded status; they are treated as eligible, which is the
    # documented interpretation and is never written back or rewritten.
    eligible = [m for m in metrics if m.get("observation_eligible", True) is not False]
    recent = eligible[-METRICS_LOOKBACK_DAYS:] if len(eligible) >= METRICS_LOOKBACK_DAYS else eligible
    window = list(recent) + [today]
    if len(window) < 2:
        return thresholds, ["Not enough data to tune (need 2+ runs)"]
    high_noise_consecutive = 0
    good_signal_consecutive = 0
    low_signal_consecutive = 0
    low_noise_consecutive = 0
    for entry in window:
        nr = entry.get("noise_rate_pct", 0)
        sr = entry.get("signal_rate_pct", 0)
        if nr >= thresholds["noise_high_threshold_pct"]:
            high_noise_consecutive += 1
        else:
            high_noise_consecutive = 0
        if sr >= thresholds["signal_high_threshold_pct"]:
            good_signal_consecutive += 1
        else:
            good_signal_consecutive = 0
        if sr < thresholds["signal_low_threshold_pct"]:
            low_signal_consecutive += 1
        else:
            low_signal_consecutive = 0
        if nr < thresholds["noise_low_threshold_pct"]:
            low_noise_consecutive += 1
        else:
            low_noise_consecutive = 0

    adj = thresholds["star_adjust_step"]
    limit_high = thresholds["max_star_threshold"]
    limit_low = thresholds["min_star_threshold"]
    st = thresholds["star_threshold"]

    # Decide a target, then report what actually happened. A bound that is
    # already at its limit must not claim to have moved: the previous code
    # logged "LOWER ... → 25" on every run while the setting stayed at 25,
    # which made a saturated tuner look like it was still adapting.
    st_before = st
    desired = st
    direction = None
    reason = None
    if high_noise_consecutive >= thresholds["consecutive_noise_high_days"]:
        desired = min(st + adj, limit_high)
        direction, reason = "RAISE", f"noise {noise_rate_pct}% for {high_noise_consecutive}d"
    elif low_signal_consecutive >= thresholds["consecutive_signal_low_days"]:
        desired = min(st + adj, limit_high)
        direction, reason = "RAISE", f"signal {signal_rate_pct}% for {low_signal_consecutive}d"
    elif good_signal_consecutive >= thresholds["consecutive_signal_good_days"]:
        desired = max(st - adj, limit_low)
        direction, reason = "LOWER", f"signal {signal_rate_pct}% for {good_signal_consecutive}d"
    elif low_noise_consecutive >= thresholds["consecutive_noise_high_days"]:
        desired = max(st - adj, limit_low)
        direction, reason = "LOWER", f"noise {noise_rate_pct}% for {low_noise_consecutive}d"

    if direction is None:
        actions.append(
            f"HOLD: noise {noise_rate_pct}%, signal {signal_rate_pct}% — "
            f"star_threshold stays at {st_before}"
        )
    elif desired == st_before:
        # The bound is already reached: report that, rather than announcing a
        # move that did not happen.
        bound = limit_high if direction == "RAISE" else limit_low
        actions.append(
            f"AT LIMIT: wanted to {direction.lower()} on {reason} — "
            f"star_threshold unchanged at {st_before} (bound {bound})"
        )
    else:
        st = desired
        actions.append(f"{direction}: {reason} — star_threshold {st_before} → {st}")

    thresholds["star_threshold"] = st
    hist = thresholds.get("history", [])
    hist.append({
        "tuned_at": datetime.now(timezone.utc).isoformat(),
        "noise_rate_pct": noise_rate_pct,
        "signal_rate_pct": signal_rate_pct,
        "star_threshold": st,
        "star_threshold_before": st_before,
        "star_threshold_after": st,
        "changed": st != st_before,
        "actions": list(actions),
    })
    thresholds["history"] = hist[-30:]
    thresholds["last_tuned"] = datetime.now(timezone.utc).isoformat()
    return thresholds, actions


# ── GitHub API ──────────────────────────────────────────────────────

SEARCH_RATE_LIMIT = 30  # GitHub Search API: 30 requests per minute
_search_call_timestamps = []  # track call times for rate limiting


def wait_for_rate_limit():
    """Ensure we don't exceed GitHub Search API rate limit (30 req/min)."""
    global _search_call_timestamps
    now = time.time()
    # Prune timestamps older than 60s
    _search_call_timestamps = [t for t in _search_call_timestamps if now - t < 60]
    if len(_search_call_timestamps) >= SEARCH_RATE_LIMIT:
        # Need to wait until oldest timestamp expires (60s after it was recorded)
        wait = _search_call_timestamps[0] + 60 - now
        if wait > 0:
            time.sleep(wait + 0.5)  # add buffer
        # Prune again after waiting
        _search_call_timestamps = [t for t in _search_call_timestamps if time.time() - t < 60]
    _search_call_timestamps.append(time.time())


def get_date_filters():
    pushed_cutoff = datetime.now(timezone.utc) - timedelta(days=RECENCY_DAYS)
    created_cutoff = datetime.now(timezone.utc) - timedelta(days=CREATED_RECENCY_DAYS)
    return pushed_cutoff.strftime("%Y-%m-%d"), created_cutoff.strftime("%Y-%m-%d")


# One lookup per process, only when search.cache_token is on. The lookup is a
# subprocess, and every search makes one; the resolved value (including "no
# token at all") is what gets kept, so a missing login is not retried either.
_token_cache = {}


def gh_auth_token():
    if CACHE_TOKEN and _token_cache:
        return _token_cache.get("token")
    token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
    if not token:
        try:
            r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10)
            if r.returncode == 0:
                token = r.stdout.strip()
        except FileNotFoundError:
            pass
    if CACHE_TOKEN:
        _token_cache["token"] = token
    return token


# Acquisition outcomes. Every failure used to collapse to ([], 0), which is
# indistinguishable from a genuinely empty search — so an outage looked like
# a clean scan and the tuner treated it as a real observation.
ACQ_OK = "ok"                  # a real answer, possibly empty
ACQ_NO_AUTH = "unauthenticated"
ACQ_FORBIDDEN = "permission_denied"
ACQ_RATE_LIMITED = "rate_limited"
ACQ_TIMEOUT = "timeout"
ACQ_ERROR = "error"

# Severity ordering: the WORST outcome of a run governs whether that run's
# result is usable as a tuning observation. A late success must not erase an
# earlier failure, so outcomes are aggregated rather than overwritten.
_ACQ_SEVERITY = {
    ACQ_OK: 0,
    ACQ_RATE_LIMITED: 1,
    ACQ_TIMEOUT: 2,
    ACQ_ERROR: 3,
    ACQ_FORBIDDEN: 4,
    ACQ_NO_AUTH: 5,
}

_acquisition = {"calls": 0, "counts": {}, "detail": ""}


def reset_acquisition():
    """Start a fresh per-run acquisition record."""
    _acquisition["calls"] = 0
    _acquisition["counts"] = {}
    _acquisition["detail"] = ""
    reset_search_budget()


def record_acquisition(outcome, detail=""):
    """Record one request/source/page outcome for this run."""
    _acquisition["calls"] += 1
    _acquisition["counts"][outcome] = _acquisition["counts"].get(outcome, 0) + 1
    if detail:
        _acquisition["detail"] = detail


def acquisition_status():
    """Aggregate outcome for the whole run.

    `worst` is the most severe class seen; `partial` is true when any call
    failed, even if others succeeded. A run with no calls at all is `ok`
    only when it genuinely performed no acquisition attempts.
    """
    counts = dict(_acquisition["counts"])
    worst = ACQ_OK
    for outcome in counts:
        if _ACQ_SEVERITY.get(outcome, 3) > _ACQ_SEVERITY.get(worst, 0):
            worst = outcome
    return {
        "calls": _acquisition["calls"],
        "counts": counts,
        "worst": worst,
        "partial": any(o != ACQ_OK for o in counts),
        "detail": _acquisition["detail"],
    }

def last_search_outcome():
    """Outcome of the most recent github_search call."""
    return {"outcome": _last_outcome[0], "detail": _last_outcome[1]}


_last_outcome = [None, ""]


def _set_outcome(outcome, detail=""):
    _last_outcome[0] = outcome
    _last_outcome[1] = detail
    record_acquisition(outcome, detail)


# One run's searches. The cap is a budget, not a rate limit: when it is spent
# the run stops searching on purpose, keeps what it found and says so. The
# counter is reset by reset_acquisition, which every run calls first.
_search_uses = {"used": 0}


def reset_search_budget():
    _search_uses["used"] = 0


def search_budget_reached():
    return bool(SEARCH_CAP) and _search_uses["used"] >= SEARCH_CAP


def search_budget():
    """What the run may report: the cap, what it spent, and whether it hit it."""
    used = _search_uses["used"]
    return {"cap": SEARCH_CAP, "used": used, "reached": bool(SEARCH_CAP) and used >= SEARCH_CAP}


def _refusal_outcome(error):
    """A 403 that says it is a limit is a rate limit; any other refusal is not.

    GitHub answers both "you have spent your quota" and "you may not do this"
    with 403, so the code alone cannot tell them apart. The remaining quota
    header, a retry hint, or the secondary-limit wording can.
    """
    if error.code == 429:
        return ACQ_RATE_LIMITED
    headers = {}
    try:
        headers = {str(k).lower(): str(v) for k, v in (error.headers or {}).items()}
    except Exception:
        headers = {}
    if headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers:
        return ACQ_RATE_LIMITED
    body = ""
    try:
        body = error.read().decode("utf-8", errors="replace").lower()
    except Exception:
        body = ""
    if "secondary rate limit" in body or "rate limit" in body:
        return ACQ_RATE_LIMITED
    return ACQ_FORBIDDEN


_demand_module = None


def note_demand_search():
    """Tell the demand file one radar search was made, when sharing is on. Never raises."""
    global _demand_module
    if not (SETTINGS.get("demand.radar_shares_budget") and SETTINGS.get("demand.db_path")):
        return
    try:
        if _demand_module is None:
            import importlib.util
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gitradar-demand.py")
            spec = importlib.util.spec_from_file_location("gitradar_demand_for_radar", path)
            _demand_module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(_demand_module)
        _demand_module.note_radar_search(SETTINGS["demand.db_path"])
    except Exception:
        pass  # a broken demand file must never break or slow a radar run


def github_search(query, sort="stars", order="desc", per_page=100, page=1):
    if search_budget_reached():
        print(f"SEARCH BUDGET: cap of {SEARCH_CAP} searches reached; not searching: {query}",
              file=sys.stderr)
        return [], 0
    _search_uses["used"] += 1
    token = gh_auth_token()
    if not token:
        _set_outcome(ACQ_NO_AUTH, "no GitHub token")
        return [], 0
    pushed_q, created_q = get_date_filters()
    full_q = f"{query} pushed:>{pushed_q} created:>{created_q}"
    params = urllib.parse.urlencode({
        "q": full_q, "sort": sort, "order": order,
        "per_page": per_page, "page": page
    })
    url = f"https://api.github.com/search/repositories?{params}"
    note_demand_search()
    wait_for_rate_limit()  # throttle to 30 req/min
    req = urllib.request.Request(url)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", USER_AGENT)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
            _set_outcome(ACQ_OK)
            return data.get("items", []), data.get("total_count", 0)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            outcome = _refusal_outcome(e)
        else:
            outcome = ACQ_ERROR
        _set_outcome(outcome, f"HTTP {e.code}: {e.reason}")
        print(f"WARN: GitHub API error {e.code} for query '{query[:60]}': {e.reason}", file=sys.stderr)
        # A refusal is the sentinel the collectors stop on - when the operator
        # wants that. With stop-after-refusal off it is invisible, as it is now.
        if outcome in (ACQ_RATE_LIMITED, ACQ_FORBIDDEN) and STOP_AFTER_REFUSAL:
            return [], -1
        return [], 0
    except (TimeoutError, urllib.error.URLError) as e:
        _set_outcome(ACQ_TIMEOUT, str(e))
        print(f"WARN: GitHub API timeout: {e}", file=sys.stderr)
        return [], 0
    except Exception as e:
        _set_outcome(ACQ_ERROR, str(e))
        print(f"WARN: GitHub API exception: {e}", file=sys.stderr)
        return [], 0


# ── GitHub Trending (PRIMARY SOURCE) ────────────────────────────────


# Enhanced trending scrape: extracts stars and description from the trending page
def scrape_trending(url, label):
    """Scrape one trending page. Returns list of dicts with full_name, stars, description."""
    results = []
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": "text/html",
        })
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")

        # Extract owner/name from all repo cards
        for match in re.finditer(
            r'<h2[^>]*class="[^"]*h3[^"]*"[^>]*>.*?<a[^>]*href="/([^/"]+)/([^/"]+)"',
            html, re.DOTALL
        ):
            owner, repo = match.group(1), match.group(2)
            if owner and repo:
                results.append({
                    "full_name": f"{owner}/{repo}",
                    "source": f"trending-{label}",
                    # The scrape yields names only. Record the absence
                    # explicitly instead of claiming 0 stars, which made
                    # every Trending row look like a dead repository.
                    "stars": None,
                    "description": "",
                    "metadata_status": "unknown",
                })
    except Exception as e:
        print(f"WARN: Trending scrape failed ({label}): {e}", file=sys.stderr)
    return results


def scrape_all_trending():
    """Scrape all trending pages (daily + weekly). Returns deduped list."""
    seen = set()
    all_results = []
    for label, url in TRENDING_URLS:
        repos = scrape_trending(url, label)
        for r in repos:
            if r["full_name"] not in seen:
                seen.add(r["full_name"])
                all_results.append(r)
    print(f"TRENDING: {len(all_results)} unique repos from trending pages", file=sys.stderr)
    return all_results


def display_stars(repo):
    """Star count for display: unknown when metadata was never fetched.

    A missing measurement must not render as "0", which would read as a
    measured zero and invite the dead-repo conclusion.
    """
    stars = repo.get("stars")
    return "unknown" if stars is None else stars

def github_repo_metadata(full_name, timeout=10):
    """Fetch one repo's real metadata. Returns None when unavailable."""
    token = gh_auth_token()
    url = f"https://api.github.com/repos/{full_name}"
    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", USER_AGENT)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        print(f"WARN: metadata fetch failed for {full_name}: {e}", file=sys.stderr)
        return None

def enrich_trending_metadata(repos, limit=None):
    """Resolve real metadata for Trending-only rows, on a bounded budget.

    Rows that cannot be resolved keep an explicit status so filtering can
    defer them rather than silently deleting them as dead repositories.
    """
    cap = TRENDING_ENRICH_LIMIT if limit is None else limit
    pending = [r for r in repos if not metadata_is_known(r)]
    for repo in pending[:cap]:
        data = github_repo_metadata(repo["full_name"])
        if not data:
            repo["metadata_status"] = "unavailable"
            record_acquisition(ACQ_ERROR, f"metadata lookup failed for {repo['full_name']}")
            continue
        repo["description"] = data.get("description") or repo.get("description", "")
        repo["stars"] = data.get("stargazers_count")
        repo["forks"] = data.get("forks_count")
        repo["language"] = data.get("language") or ""
        repo["topics"] = data.get("topics") or []
        repo["created_at"] = data.get("created_at", "")
        repo["pushed_at"] = data.get("pushed_at", "")
        repo["open_issues"] = data.get("open_issues_count")
        licence = data.get("license")
        repo["license"] = (licence or {}).get("spdx_id", "") if licence else ""
        repo["metadata_status"] = "complete"
    for repo in pending[cap:]:
        repo["metadata_status"] = "deferred"
    return repos

def enrich_why(picks):
    if not picks:
        return
    api_key = os.getenv(ENRICH_KEY_ENV) if ENRICH_KEY_ENV and ENRICH_BASE_URL and ENRICH_MODEL else None
    if not api_key:
        return
    listing = "\n".join(
        f"- {r['full_name']} ★{display_stars(r)} {r.get('language','')}: {r.get('description','')[:120]}"
        for r in picks[:10]
    )
    prompt = (
        f"You triage new GitHub repos for {ENRICH_AUDIENCE}. For each repo below, "
        "write ONE concrete sentence (max 22 words) on why it matters or what is worth "
        "taking from it. Be specific to the repo, not generic. No marketing fluff.\n\n"
        f"{listing}\n\n"
        'Reply with ONLY a JSON object mapping each repo full_name to its sentence, '
        'e.g. {"owner/repo": "..."}.'
    )
    payload = json.dumps({
        "model": ENRICH_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "stream": False,
    }).encode()
    req = urllib.request.Request(f"{ENRICH_BASE_URL}/chat/completions", data=payload)
    req.add_header("Authorization", f"Bearer {api_key}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode())
        content = data["choices"][0]["message"]["content"]
        match = re.search(r"\{.*\}", content, re.DOTALL)
        mapping = json.loads(match.group(0) if match else content)
    except Exception as e:
        print(f"ENRICH: failed, keeping deterministic text ({str(e).replace(api_key, '***')})", file=sys.stderr)
        return
    enriched = 0
    for r in picks:
        line = mapping.get(r["full_name"])
        if isinstance(line, str) and line.strip():
            r["why"] = line.strip()
            r["why_enriched"] = True
            enriched += 1
    print(f"ENRICH: {enriched}/{len(picks)} top picks enriched", file=sys.stderr)

# ── Repo Data ───────────────────────────────────────────────────────


def parse_star_count(item):
    """Safely parse star count from GitHub item (API key or our normalised key)."""
    val = item.get("stargazers_count") or item.get("stars") or 0
    return int(val)


def extract_repo(item):
    """Normalise a GitHub API item into our standard dict."""
    return {
        "full_name": item.get("full_name", ""),
        "description": (item.get("description") or "").strip(),
        "stars": parse_star_count(item),
        "forks": item.get("forks_count", 0) or 0,
        "language": item.get("language") or "",
        "topics": item.get("topics", []) or [],
        "created_at": item.get("created_at", ""),
        "pushed_at": item.get("pushed_at", ""),
        "open_issues": item.get("open_issues_count", 0) or 0,
        "license": item.get("license", {}).get("spdx_id", "") if item.get("license") else "",
        "html_url": item.get("html_url", ""),
        "source": "api",
    }


# ── Pre-Filtering ──────────────────────────────────────────────────


def build_noise_patterns(thresholds):
    """Build NOISE_PATTERNS dict from tuned thresholds."""
    keywords = thresholds.get("noise_keywords", DEFAULT_THRESHOLDS["noise_keywords"])
    lang_filters = thresholds.get("language_filters", DEFAULT_THRESHOLDS["language_filters"])
    fork_ratio = thresholds.get("dead_repo_forks_ratio", 3.0)
    dead_min = thresholds.get("dead_repo_min_stars", 10)
    spam_patterns = thresholds.get("spam_name_patterns", DEFAULT_THRESHOLDS["spam_name_patterns"])

    return {
        "awesome_list": lambda r: any(
            kw in (r.get("description", "") + " " + " ".join(r.get("topics", []))).lower()
            for kw in ["awesome", "curated list", "awesome list"]
        ),
        "tutorial_content": lambda r: any(
            r["full_name"].lower().startswith(prefix)
            for prefix in ["learn-", "awesome-", "tutorial-"]
        ),
        # Only a measured star count can prove a repo is dead. Rows whose
        # metadata could not be fetched are unknown, not empty: filtering
        # them here was what deleted every Trending repo.
        "dead_repo": lambda r: metadata_is_known(r) and (
            parse_star_count(r) < dead_min
            or (r.get("forks", 0) or 0) > parse_star_count(r) * fork_ratio
        ),
        "non_code": lambda r: r.get("language", "") in lang_filters,
        "name_noise": lambda r: any(
            kw in r["full_name"].lower().split("/")[1]
            for kw in keywords
        ),
        "spam_name": lambda r: any(
            re.search(p, r["full_name"].split("/")[-1])
            for p in spam_patterns
        ),
    }


METADATA_UNKNOWN_STATES = ("unknown", "unavailable", "deferred")


def metadata_is_known(repo):
    """True only when the star count is a real measurement, not a placeholder."""
    if repo.get("metadata_status") in METADATA_UNKNOWN_STATES:
        return False
    return repo.get("stars") is not None


NOISE_ORDER = ["awesome_list", "non_code", "name_noise", "spam_name", "tutorial_content", "dead_repo"]


def classify_noise(repo, thresholds):
    """Returns (is_noise: bool, reason: str). Uses tuned thresholds."""
    patterns = build_noise_patterns(thresholds)
    for rule in NOISE_ORDER:
        if patterns[rule](repo):
            return True, rule
    return False, ""


def deduplicate(repos):
    """Deduplicate by full_name, keeping highest-star entry."""
    seen = {}
    for r in repos:
        name = r["full_name"]
        if name not in seen or parse_star_count(r) > parse_star_count(seen[name]):
            seen[name] = r
    return list(seen.values())


# ── Cache v2 (pushed_at tracking) ────────────────────────────────────

CACHE_TTL_DAYS = 14  # repos expire from cache after 14 days, allowing re-discovery


def _json_kind(value):
    """What a parsed JSON value is, in words (used in warnings, never the value itself)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "a list"
    return "an object"


def _cache_damage(document):
    """Why a parsed cache document cannot be used, or None when it can.

    One rule for the loader, the saver and the stats, so they cannot disagree.
    The old list-of-names format is not damage: it is migrated, with its own message.
    """
    if not isinstance(document, dict):
        return f"expected a JSON object, found {_json_kind(document)}"
    seen = document.get("seen", {})
    if isinstance(seen, (dict, list)):
        return None
    return f'"seen" should be an object of repos, found {_json_kind(seen)}'


def _cache_damaged(why):
    """Report a cache file that cannot be used and start with an empty cache.

    The cache only stops the same repos being listed every day, so a bad file
    costs a day of repeats; it must not stop the run, and it must not be silent.
    The warning says what was wrong and never repeats the file's content.
    """
    print(f"CACHE: {os.path.basename(CACHE_FILE)} is damaged ({why}); starting with an empty cache", file=sys.stderr)
    return set(), {}


def load_cache_v2():
    """
    Load cache with pushed_at tracking.
    Returns (active_set: set of repo names, pushed_map: {name: pushed_at}).
    A cache file that is damaged in any way is reported on stderr and read as empty.
    """
    if not os.path.exists(CACHE_FILE):
        return set(), {}
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except ValueError:  # not JSON, or not text at all
        return _cache_damaged("not valid JSON")
    reason = _cache_damage(data)
    if reason:
        return _cache_damaged(reason)
    try:
        seen_data = data.get("seen", {})
        if isinstance(seen_data, list):
            # Old format: list of names — clear it (migrate to v2)
            print(f"CACHE: old list format ({len(seen_data)} entries), migrating to v2", file=sys.stderr)
            return set(), {}
        if isinstance(seen_data, dict):
            now = datetime.now(timezone.utc)
            active = set()
            pushed_map = {}
            expired = 0
            for repo, entry in seen_data.items():
                # Support both new {name: {first_seen, last_pushed}} and old {name: timestamp_str}
                if isinstance(entry, str):
                    date_str = entry
                    pushed = ""
                elif isinstance(entry, dict):
                    date_str = entry.get("first_seen", "")
                    pushed = entry.get("last_pushed", "")
                else:
                    date_str = ""
                    pushed = ""
                try:
                    seen_date = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                    if (now - seen_date).days < CACHE_TTL_DAYS:
                        active.add(repo)
                        if pushed:
                            pushed_map[repo] = pushed
                    else:
                        expired += 1
                except (ValueError, TypeError):
                    expired += 1
            if expired > 0:
                print(f"CACHE: pruned {expired} expired entries (TTL={CACHE_TTL_DAYS}d), {len(active)} active", file=sys.stderr)
            return active, pushed_map
    except KeyError:
        pass
    return set(), {}


def cache_entry_is_active(entry, now=None):
    """True when a stored cache entry is still inside the TTL window."""
    now = now or datetime.now(timezone.utc)
    first_seen = entry if isinstance(entry, str) else (
        entry.get("first_seen", "") if isinstance(entry, dict) else ""
    )
    try:
        seen_date = datetime.fromisoformat(first_seen.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return False
    return (now - seen_date).days < CACHE_TTL_DAYS


def save_cache_v2(seen_set, pushed_map=None, checked_set=None):
    """
    Save cache preserving first-seen timestamps + updating last_pushed.
    seen_set: set of repo full_names to keep in cache
    pushed_map: optional {name: pushed_at_str} to update timestamps

    The read-modify-write below runs under the state lock so two overlapping
    runs cannot each read the pre-run cache and have one overwrite the other's
    first_seen/last_pushed updates.

    The cache file is the authoritative generation. Its stats companion is
    advisory and is derived from it, so it is written BEFORE the cache: a
    failure between the two leaves stats ahead of the cache, which is
    harmless for any reader that uses cache_stats(), and never leaves a new
    cache described by stale stats. Neither file claims to be a committed
    pair.
    """
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with StateLock():
            now_dt = datetime.now(timezone.utc)
            now_str = now_dt.isoformat().replace("+00:00", "Z")
            # Load existing data to preserve first_seen
            old_entries = {}
            if os.path.exists(CACHE_FILE):
                try:
                    with open(CACHE_FILE, encoding="utf-8") as f:
                        old_data = json.load(f)
                    damage = _cache_damage(old_data)
                except ValueError:  # not JSON, or not text at all
                    old_data, damage = {}, "not valid JSON"
                if damage:
                    # Nothing in a damaged file can be kept; say so and write a fresh one over it,
                    # so one bad file does not stop every later save.
                    print(f"CACHE: {os.path.basename(CACHE_FILE)} is damaged ({damage}); replacing it", file=sys.stderr)
                    old_data = {}
                old_seen = old_data.get("seen", {})
                if isinstance(old_seen, dict):
                    for repo, entry in old_seen.items():
                        if isinstance(entry, str):
                            old_entries[repo] = {"first_seen": entry, "last_pushed": ""}
                        elif isinstance(entry, dict):
                            old_entries[repo] = entry
            # Merge against the store as it stands NOW, not the snapshot this
            # run loaded before collecting. Another run may have added names
            # while we collected; rewriting only our stale set deleted theirs.
            # Expired entries are still dropped, so this is a bounded merge
            # under the documented TTL, not an unbounded union.
            new_entries = {}
            for repo, stored in old_entries.items():
                if cache_entry_is_active(stored, now_dt):
                    new_entries[repo] = dict(stored) if isinstance(stored, dict) else {
                        "first_seen": stored, "last_pushed": "", "last_checked": ""
                    }
            preserved = 0
            new_count = 0
            for repo in seen_set:
                if repo in new_entries:
                    entry = dict(new_entries[repo])
                    # Keep whichever last_pushed is newer.
                    incoming = (pushed_map or {}).get(repo)
                    current = entry.get("last_pushed", "")
                    if incoming and (not current or incoming > current):
                        entry["last_pushed"] = incoming
                    # Only claim a check when this run actually looked at the
                    # repo. A tracked entry nobody re-verified keeps its
                    # previous last_checked rather than being refreshed free.
                    if checked_set is None or repo in checked_set:
                        entry["last_checked"] = now_str
                    new_entries[repo] = entry
                    preserved += 1
                else:
                    # A new tracked entry is not "checked" unless this run
                    # actually returned it.
                    was_checked = checked_set is None or repo in checked_set
                    entry = {
                        "first_seen": now_str,
                        "last_pushed": (pushed_map or {}).get(repo, ""),
                        "last_checked": now_str if was_checked else "",
                    }
                    new_entries[repo] = entry
                    new_count += 1
            if new_count > 0 or preserved > 0:
                print(f"CACHE: {preserved} preserved, {new_count} new entries", file=sys.stderr)
            # Advisory companion first, derived from the same data; the
            # authoritative cache is published last.
            stats = {
                "total": len(new_entries),
                "preserved": preserved,
                "new": new_count,
                "pushed_tracked": sum(1 for e in new_entries.values() if e.get("last_pushed")),
                "updated_at": now_str,
                "authoritative": False,
            }
            try:
                atomic_write_json(CACHE_STATS_FILE, stats)
            except Exception as e:
                print(f"WARN: advisory cache stats not written: {e}", file=sys.stderr)
            atomic_write_json(CACHE_FILE, {"seen": new_entries})
        return True
    except Exception as e:
        print(f"WARN: Failed to write cache: {e}", file=sys.stderr)
        return False

def cache_stats():
    """Authoritative cache statistics, derived from the cache file itself.

    Readers should prefer this over the advisory companion file, which can
    lag a failed write.
    """
    entries = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data.get("seen"), dict):
                entries = data["seen"]
        except (ValueError, OSError, AttributeError):  # ValueError: not JSON, or not text at all
            entries = {}
    return {
        "total": len(entries),
        "pushed_tracked": sum(
            1 for e in entries.values()
            if isinstance(e, dict) and e.get("last_pushed")
        ),
    }


# ── Bounded per-identity rechecks ────────────────────────────────────
#
# A repo discovery no longer returns has still not been checked. The
# per-run cap is an operator/API-budget decision, so this stays disabled
# with a truthful reason until that budget is configured; no quota is
# invented here.

RECHECK_BUDGET_ENV = "GITHUB_RADAR_RECHECK_BUDGET"
RECHECK_QUEUE_FILE = os.path.join(DATA_DIR, "recheck-queue.json")


def recheck_budget(explicit=None):
    """Operator-supplied per-run recheck cap, or None when unset/invalid."""
    if explicit is not None:
        try:
            return int(explicit) if int(explicit) > 0 else None
        except (TypeError, ValueError):
            return None
    raw = (os.environ.get(RECHECK_BUDGET_ENV) or "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def load_recheck_queue():
    if not os.path.exists(RECHECK_QUEUE_FILE):
        return {"pending": [], "checked_through": None}
    try:
        with open(RECHECK_QUEUE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"pending": [], "checked_through": None}
        return {
            "pending": [str(x) for x in data.get("pending", [])],
            "checked_through": data.get("checked_through"),
        }
    except (json.JSONDecodeError, OSError):
        return {"pending": [], "checked_through": None}


def save_recheck_queue(queue):
    with StateLock():
        atomic_write_json(RECHECK_QUEUE_FILE, {
            "pending": list(queue.get("pending", [])),
            "checked_through": queue.get("checked_through"),
        })


def plan_rechecks(tracked_ids, budget, queue=None):
    """Choose at most `budget` identities to recheck, with a durable backlog.

    Already-queued work comes first so a budget-limited run resumes rather
    than restarting. Newly tracked identities join the back of the queue and
    are reported as deferred, not silently dropped.
    """
    queue = queue if queue is not None else load_recheck_queue()
    pending = list(queue.get("pending", []))
    seen = set(pending)
    for ident in tracked_ids:
        if ident not in seen:
            pending.append(ident)
            seen.add(ident)
    batch = pending[:budget]
    remaining = pending[budget:]
    return batch, remaining


def run_rechecks(identities, fetch=None, budget=None):
    """Recheck identities in a bounded batch and checkpoint the backlog.

    Returns counters that keep not-queried separate from queried-and-
    unavailable, per the coverage contract.
    """
    fetch = fetch or github_repo_metadata
    counters = {
        "mode": "recheck",
        "attempted": 0, "checked": 0, "changed": 0, "unchanged": 0,
        "unavailable": 0, "failed": 0, "deferred": 0,
    }
    observations = {}
    active_cache, pushed_map = load_cache_v2()
    for ident in identities:
        counters["attempted"] += 1
        try:
            data = fetch(ident)
        except Exception as e:
            counters["failed"] += 1
            record_acquisition(ACQ_ERROR, f"recheck failed for {ident}: {e}")
            continue
        if not data:
            counters["unavailable"] += 1
            record_acquisition(ACQ_ERROR, f"recheck unavailable for {ident}")
            continue
        counters["checked"] += 1
        new_pushed = data.get("pushed_at", "")
        old_pushed = pushed_map.get(ident, "")
        if new_pushed:
            observations[ident] = new_pushed
        if new_pushed and old_pushed and new_pushed > old_pushed:
            counters["changed"] += 1
        else:
            counters["unchanged"] += 1
    counters["budget"] = budget
    counters["observations"] = observations
    return counters


def recheck_tracked(budget=None, fetch=None, identities=None):
    """Operator-gated identity rechecks; off until a budget is configured."""
    resolved = recheck_budget(budget)
    if not resolved:
        return {
            "enabled": False,
            "reason": (
                f"no per-run recheck budget configured "
                f"(set {RECHECK_BUDGET_ENV}); identities were not rechecked"
            ),
            "attempted": 0, "checked": 0, "deferred": 0, "not_queried": 0,
            "observations": {},
        }
    queue = load_recheck_queue()
    if identities is None:
        active_cache, _ = load_cache_v2()
        identities = sorted(active_cache)
    batch, remaining = plan_rechecks(sorted(identities), resolved, queue)
    counters = run_rechecks(batch, fetch=fetch, budget=resolved)

    observations = counters.pop("observations", {})
    if observations:
        active_after, _ = load_cache_v2()
        save_cache_v2(set(active_after) | set(observations), observations,
                      checked_set=set(observations))

    counters["not_queried"] = len(remaining)
    counters["deferred"] = len(remaining)
    counters["enabled"] = True
    save_recheck_queue({"pending": remaining, "checked_through": batch[-1] if batch else None})
    return counters


# ── Outcome recording (minimal, local) ───────────────────────────────

OUTCOMES_FILE = os.path.join(DATA_DIR, "outcomes.json")
OUTCOME_STATES = ("irrelevant", "already-known", "investigate", "tried", "useful")

METRIC_LABEL_NOTE = (
    "filter_accepted counts findings that passed filtering; it is not a "
    "measure of usefulness or adoption"
)


def finding_identity(repo_or_name):
    """Stable identity for a finding, independent of run or casing."""
    name = repo_or_name if isinstance(repo_or_name, str) else repo_or_name.get("full_name", "")
    return str(name).strip().lower()


def load_outcomes():
    if not os.path.exists(OUTCOMES_FILE):
        return {"schema": 1, "events": {}}
    try:
        with open(OUTCOMES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or "events" not in data:
            return {"schema": 1, "events": {}}
        return data
    except (json.JSONDecodeError, OSError):
        return {"schema": 1, "events": {}}


def record_outcome(finding, state, note=None, source="local"):
    """Record one outcome per (finding, state), deduplicated."""
    if state not in OUTCOME_STATES:
        raise ValueError(f"unknown outcome state {state!r}; expected one of {OUTCOME_STATES}")
    ident = finding_identity(finding)
    if not ident:
        raise ValueError("finding identity must be non-empty")
    key = f"{ident}|{state}"
    with StateLock():
        data = load_outcomes()
        events = data.setdefault("events", {})
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        event = events.get(key)
        if event is None:
            events[key] = {
                "finding": ident, "state": state, "count": 1,
                "first_at": now, "last_at": now, "source": source,
                "note": note or "",
            }
        else:
            event["count"] = int(event.get("count", 1)) + 1
            event["last_at"] = now
            if note:
                event["note"] = note
        atomic_write_json(OUTCOMES_FILE, data)
        return dict(events[key])


def withdraw_outcome(finding, state):
    """Take back the most recent record of (finding, state): an undo, not an edit of history.

    The count drops by one and the event goes when it reaches nothing. Returns the event as it
    now stands, or None when nothing was left (or nothing was there to take back).
    """
    if state not in OUTCOME_STATES:
        raise ValueError(f"unknown outcome state {state!r}; expected one of {OUTCOME_STATES}")
    ident = finding_identity(finding)
    if not ident:
        raise ValueError("finding identity must be non-empty")
    key = f"{ident}|{state}"
    with StateLock():
        data = load_outcomes()
        events = data.setdefault("events", {})
        event = events.get(key)
        if event is None:
            return None
        count = int(event.get("count", 1)) - 1
        if count <= 0:
            del events[key]
            result = None
        else:
            event["count"] = count
            result = dict(event)
        atomic_write_json(OUTCOMES_FILE, data)
        return result


def read_outcomes(ident=None, state=None):
    data = load_outcomes()
    rows = list(data.get("events", {}).values())
    if ident is not None:
        key = finding_identity(ident)
        rows = [r for r in rows if r.get("finding") == key]
    if state is not None:
        rows = [r for r in rows if r.get("state") == state]
    return sorted(rows, key=lambda r: r.get("last_at", ""))


def outcome_summary():
    data = load_outcomes()
    counts = {state: 0 for state in OUTCOME_STATES}
    for event in data.get("events", {}).values():
        state = event.get("state")
        if state in counts:
            counts[state] += int(event.get("count", 0))
    counts["no_outcome_recorded"] = None
    return counts


def score_repo(repo):
    stars = parse_star_count(repo)
    star_score = min(100.0, 20 + 80 * math.log10(stars + 1) / math.log10(2000))
    text_blob = f"{repo.get('description', '')} {' '.join(repo.get('topics', []))} {repo.get('language', '')}".lower()
    high_hits = sum(1 for kw in RELEVANCE_HIGH if kw in text_blob)
    generic_hits = sum(1 for kw in RELEVANCE_GENERIC if kw in text_blob)
    relevance_score = min(100, high_hits * RELEVANCE_HIGH_WEIGHT + generic_hits * RELEVANCE_GENERIC_WEIGHT)
    try:
        pushed = datetime.fromisoformat(repo.get("pushed_at", "").replace("Z", "+00:00"))
        days_since_push = (datetime.now(timezone.utc) - pushed).days
        freshness_score = max(0, 100 - days_since_push * 10)
    except (ValueError, TypeError):
        freshness_score = 50
    try:
        created = datetime.fromisoformat(repo.get("created_at", "").replace("Z", "+00:00"))
        age_days = (datetime.now(timezone.utc) - created).days
        active_score = 100 if age_days < 30 else (80 if age_days < 90 else 50)
    except (ValueError, TypeError):
        active_score = 50
    score = round(star_score * 0.4 + relevance_score * 0.3 + freshness_score * 0.2 + active_score * 0.1, 1)
    on_mission = bool(repo.get("description", "").strip()) and relevance_score >= RELEVANCE_SIGNAL_FLOOR
    classification, why = "INSPIRATION", "Moderate signal: worth noting for future reference."
    if score >= CLASSIFY_HIGH:
        if any(kw in text_blob for kw in CLASSIFY_TOOLING_WORDS):
            classification, why = "PLUGIN/SKILL", CLASSIFY_REASON_TOOLING
        elif any(kw in text_blob for kw in CLASSIFY_PRODUCT_WORDS):
            classification, why = "FORK/PRODUCT", CLASSIFY_REASON_PRODUCT
        elif any(kw in text_blob for kw in CLASSIFY_TOOL_WORDS):
            classification, why = "ADOPT", CLASSIFY_REASON_TOOL
        elif on_mission:
            classification, why = "EXTRACT", "On-mission high-signal repo: extract concept or pattern."
        else:
            classification, why = "INSPIRATION", "High score but off-mission: worth noting for future reference."
    elif score >= CLASSIFY_EXTRACT:
        if any(kw in text_blob for kw in CLASSIFY_TOOLING_WORDS):
            classification, why = "PLUGIN/SKILL", CLASSIFY_REASON_TOOLING
        elif on_mission:
            classification, why = "EXTRACT", "On-mission repo: worth extracting concepts or patterns."
        else:
            classification, why = "INSPIRATION", "Mid-score but off-mission: file for reference."
    elif relevance_score >= RELEVANCE_FLOOR:
        classification, why = "INSPIRATION", "Low score but relevant: file for reference."
    if relevance_score < RELEVANCE_FLOOR and classification != "NOISE":
        classification, why = "INSPIRATION", "High-star but off-mission: demoted from higher classification."
    return score, classification, why

def classify_all(repos):
    for r in repos:
        score, classification, why = score_repo(r)
        r["score"] = score
        r["classification"] = classification
        r["why"] = why
    return sorted(repos, key=lambda x: x.get("score", 0), reverse=True)


# ── Scoring ─────────────────────────────────────────────────────────
#
# README: "Define your technology stack for scoring in config/stack.json".
# This script is the one that actually writes discoveries.json, but it used
# its own hardcoded keyword scorer and never consulted stack.json — so the
# configured preferences had no effect on the published output, and the
# documented `classification` field was emitted by nothing at all
# (gitradar-score.py computes it but is not on this path).
#
# Load the config-driven scorer from the sibling script so there is exactly
# one scoring implementation, and emit the documented fields from here.

_SCORE_MODULE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gitradar-score.py")
_score_module = None


def _load_score_module():
    """Import the sibling scoring script; None when unavailable."""
    global _score_module
    if _score_module is not None:
        return _score_module
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("gitradar_score", _SCORE_MODULE_PATH)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _score_module = module
        return module
    except Exception as e:
        print(f"WARN: config-driven scorer unavailable ({e}); using fallback", file=sys.stderr)
        return None


CLASSIFICATION_REASONS = {
    "ADOPT": "High-score repo: evaluate for adoption before installing.",
    "EXTRACT": "Strong match: worth extracting concepts or patterns.",
    "FORK/PRODUCT": "Could become a standalone product or fork.",
    "PLUGIN/SKILL": "Useful tooling or extension point worth trialling.",
    "INSPIRATION": "Moderate signal: file for future reference.",
    "NOISE": "Low signal against the configured stack.",
}


def score_all(repos):
    """Score, classify and explain every repo, then sort by score descending.

    Uses the documented config/stack.json preferences through
    gitradar-score.py so the configured stack actually shapes the output,
    unless the settings choose the keyword scorer (scoring.engine).
    The rationale is deterministic — it states the score and label — and is
    kept separate from any optional prose so rewriting wording cannot erase
    why a label was assigned.
    """
    if SCORING_ENGINE == "keywords":
        # Chosen in the settings: the keyword rules only, and the stack scorer is never loaded.
        return classify_all(repos)

    module = _load_score_module()
    stack = None
    if module is not None:
        try:
            stack = module.load_stack()
        except Exception as e:
            print(f"WARN: could not load stack preferences ({e})", file=sys.stderr)
            module = None

    scored = []
    for r in repos:
        if module is not None:
            score = round(module.compute_score(r, stack), 2)
            label = module.classify_repo(score)
            reason = CLASSIFICATION_REASONS.get(label, "")
        else:
            score, label, reason = score_repo(r)
        r["score"] = score
        r["classification"] = label
        r["why"] = f"{reason} (score {score}, {label})"
        r["score_source"] = "config/stack.json" if module is not None else "builtin-keywords"
        scored.append(r)

    if module is not None:
        print(f"SCORE: using config/stack.json via gitradar-score.py", file=sys.stderr)
    else:
        print("SCORE: config-driven scorer unavailable; builtin keywords only", file=sys.stderr)
    return sorted(scored, key=lambda x: x.get("score", 0), reverse=True)


# ── Collection ──────────────────────────────────────────────────────


# ── Catalogue lane ──────────────────────────────────────────────────
#
# A published JSON list of repositories. It is read from a local file when one
# is configured, otherwise downloaded with a size limit and a timeout. The last
# good copy is kept and used when a read fails, so a bad day for the list is
# not a lost lane. The first run records every entry as known without listing
# it; later runs list only entries new since the previous run.


def _github_name_from_url(url):
    """owner/name from a GitHub repository URL, or None for anything else."""
    if not isinstance(url, str) or not url.strip():
        return None
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ("github.com", "www.github.com"):
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return None
    owner, name = parts[0], parts[1]
    if name.endswith(".git"):
        name = name[:-4]
    if not owner or not name or " " in owner or " " in name:
        return None
    return f"{owner}/{name}"


def _catalogue_document(text):
    """Parse the catalogue; None when it is not the document this lane reads."""
    try:
        document = json.loads(text)
    except ValueError:
        return None
    if not isinstance(document, dict) or not isinstance(document.get("entries"), list):
        return None
    return document


def _last_good_catalogue():
    try:
        with open(CATALOGUE_CACHE_FILE, encoding="utf-8") as handle:
            return _catalogue_document(handle.read(CATALOGUE_MAX_BYTES))
    except OSError:
        return None


def read_catalogue_document():
    """Return (document, info). Never raises; info says what happened."""
    info = {"state": "ok", "source": "", "entries": 0, "ignored": 0, "detail": ""}
    text = None

    def refuse(detail, source=""):
        info["state"] = "refused"
        info["detail"] = detail
        if source:
            info["source"] = source
        return None, info

    if CATALOGUE_FILE:
        info["source"] = "file"
        try:
            size = os.path.getsize(CATALOGUE_FILE)
            if size > CATALOGUE_MAX_BYTES:
                return refuse(f"file is {size} bytes, larger than the limit of {CATALOGUE_MAX_BYTES}")
            with open(CATALOGUE_FILE, encoding="utf-8") as handle:
                text = handle.read(CATALOGUE_MAX_BYTES + 1)
        except OSError as exc:
            return refuse(f"file could not be read: {exc.strerror or exc}")
    else:
        info["source"] = "url"
        try:
            request = urllib.request.Request(CATALOGUE_URL, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=CATALOGUE_TIMEOUT) as response:
                raw = response.read(CATALOGUE_MAX_BYTES + 1)
            if len(raw) > CATALOGUE_MAX_BYTES:
                return refuse(f"download is larger than the limit of {CATALOGUE_MAX_BYTES} bytes")
            text = raw.decode("utf-8", errors="replace")
        except Exception as exc:  # any failure to reach or read it
            kept = _last_good_catalogue()
            if kept is None:
                return refuse(f"download failed and there is no previous copy: {exc}")
            info["source"] = "last good copy"
            info["detail"] = f"download failed, used the previous copy: {exc}"
            document = kept
            info["entries"] = len(document["entries"])
            return document, info

    document = _catalogue_document(text)
    if document is None:
        return refuse("answer is not a JSON document with a list of entries")
    if not CATALOGUE_FILE:
        atomic_write_json(CATALOGUE_CACHE_FILE, document)
    info["entries"] = len(document["entries"])
    return document, info


def read_catalogue():
    """The catalogue's repository names, in the order it lists them."""
    document, info = read_catalogue_document()
    names = []
    for entry in (document or {}).get("entries", []):
        name = _github_name_from_url(entry.get("repo") if isinstance(entry, dict) else None)
        if name is None:
            info["ignored"] = info.get("ignored", 0) + 1
            continue
        if name not in names:
            names.append(name)
    if info["state"] == "ok":
        info["entries"] = len(names)
    return names, info


def _known_catalogue_names():
    """Names recorded by a previous run, as (spellings, case-folded set)."""
    try:
        with open(CATALOGUE_KNOWN_FILE, encoding="utf-8") as handle:
            document = json.load(handle)
        names = [n for n in document.get("names", []) if isinstance(n, str) and n]
    except (OSError, ValueError, AttributeError):
        names = []
    return names, {n.casefold() for n in names}


def _record_catalogue_names(names):
    atomic_write_json(CATALOGUE_KNOWN_FILE, {
        "names": names,
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    })


def _catalogue_row(name, description):
    return {
        "full_name": name,
        "description": (description or "").strip(),
        "stars": None,
        "forks": 0,
        "language": "",
        "topics": [],
        "created_at": "",
        "pushed_at": "",
        "open_issues": 0,
        "license": "",
        "html_url": f"https://github.com/{name}",
        "source": "catalogue",
        # The list names repositories; it does not measure them. Saying so
        # keeps the dead-repo filter from judging a repo it never looked at.
        "metadata_status": "unknown",
    }


def collect_catalogue(seen):
    """Run the catalogue lane. Returns (rows to list, what happened)."""
    if not CATALOGUE_ENABLED:
        return [], {"enabled": False}

    document, info = read_catalogue_document()
    info["enabled"] = True
    info.setdefault("listed", 0)
    info.setdefault("new", 0)
    info.setdefault("recorded", 0)
    if document is None:
        return [], info

    entries = [e for e in document["entries"] if isinstance(e, dict)]
    by_name = {}
    for entry in entries:
        name = _github_name_from_url(entry.get("repo"))
        if name and name not in by_name:
            by_name[name] = entry

    known_spellings, known = _known_catalogue_names()
    first_run = not known_spellings
    new_names = [n for n in by_name if n.casefold() not in known]

    # Either way, these are known now: the cache must not offer them again as
    # new finds, and the next run must not call them new.
    seen.update(by_name)
    merged = list(known_spellings) + [n for n in by_name if n.casefold() not in known]
    _record_catalogue_names(merged)

    info["entries"] = len(by_name)
    if first_run:
        info["recorded"] = len(by_name)
        return [], info

    info["new"] = len(new_names)
    rows = [_catalogue_row(n, by_name[n].get("description")) for n in new_names]
    info["listed"] = len(rows)
    return rows, info


# ── Matching lane ───────────────────────────────────────────────────
#
# Plugin and skill repositories are found by what their name, description and
# topics say, not only by one topic tag. Every configured word costs one
# search at the lane's own low floor. A search engine's idea of a match is
# wider than ours, so each result is checked against the word before it is
# listed.

def _carries_word(item, term):
    """True when the name, description or a topic carries ``term`` as a word."""
    pattern = re.compile(r"\b" + re.escape(term) + r"\b")
    haystacks = [
        item.get("full_name", "") or "",
        item.get("description", "") or "",
        " ".join(item.get("topics") or []),
    ]
    return any(pattern.search(text.lower()) for text in haystacks)


def collect_matching(seen, discovered):
    """Run the matching lane. Returns (rows to list, what happened)."""
    if not MATCH_ENABLED:
        return [], {"enabled": False}
    info = {"enabled": True, "terms": len(MATCH_TERMS), "searches": 0,
            "found": 0, "listed": 0, "dropped": 0, "duplicates": 0}
    rows = []
    for term in MATCH_TERMS:
        if search_budget_reached():
            break
        query = f"{term} in:name,description stars:>{MATCH_STAR_FLOOR}"
        info["searches"] += 1
        items, _total = github_search(query)
        for item in items:
            name = item.get("full_name", "")
            if not name:
                continue
            info["found"] += 1
            if not _carries_word(item, term):
                info["dropped"] += 1
                continue
            if name in discovered:
                info["duplicates"] += 1
                continue
            row = extract_repo(item)
            row["source"] = "match"
            row["matched_term"] = term
            discovered.add(name)
            seen.add(name)
            rows.append(row)
    info["listed"] = len(rows)
    return rows, info


# ── Small new repo lane ─────────────────────────────────────────────
#
# Recent repositories on configured topics, below the normal star floor. The
# lane is capped by search count, not by result count, because a search is the
# scarce thing: the wider lanes must never be crowded out by this one.

def collect_small_new(seen, discovered):
    """Run the small new repo lane. Returns (rows to list, what happened)."""
    if not SMALL_NEW_ENABLED:
        return [], {"enabled": False}
    info = {"enabled": True, "topics": len(SMALL_NEW_TOPICS), "searches": 0,
            "found": 0, "listed": 0, "skipped": 0, "duplicates": 0}
    cutoff = (datetime.now(timezone.utc)
              - timedelta(days=SMALL_NEW_CREATED_DAYS)).strftime("%Y-%m-%d")
    info["cutoff"] = cutoff
    rows = []
    for topic in SMALL_NEW_TOPICS:
        if info["searches"] >= SMALL_NEW_MAX_SEARCHES or search_budget_reached():
            break
        query = f"topic:{topic} created:>{cutoff} stars:>{SMALL_NEW_STAR_FLOOR}"
        info["searches"] += 1
        items, _total = github_search(query)
        for item in items:
            name = item.get("full_name", "")
            if not name:
                continue
            info["found"] += 1
            created = (item.get("created_at") or "")[:10]
            if not created or created < cutoff:
                # The search engine will answer a stale row; the lane will not
                # list one. A repo with no creation date cannot be shown to be new.
                info["skipped"] += 1
                continue
            if name in discovered:
                info["duplicates"] += 1
                continue
            row = extract_repo(item)
            row["source"] = "small_new"
            row["matched_topic"] = topic
            discovered.add(name)
            seen.add(name)
            rows.append(row)
    info["listed"] = len(rows)
    return rows, info


def collect_daily(queries):
    """
    Daily mode: dedup against cache. Trending is a primary source.
    Returns (repos, cache_stats) where cache_stats = {total, new, refreshed}.
    """
    active_cache, pushed_map = load_cache_v2()
    seen = set(active_cache)
    discovered = set()  # repos this run actually returned
    all_repos = []
    rate_limited = False

    # Phase 1: GitHub Search API (dedup'd against cache)
    for query_def in queries:
        if rate_limited or search_budget_reached():
            break
        q = query_def["q"]
        sort = query_def.get("sort", "stars")
        order = query_def.get("order", "desc")
        page = 1
        while page <= MAX_PAGES and not rate_limited:
            items, total = github_search(q, sort, order, 100, page)
            if total == -1:
                rate_limited = True
                break
            if not items:
                break
            for item in items:
                fn = item.get("full_name", "")
                if fn and fn not in discovered:
                    discovered.add(fn)
                    seen.add(fn)
                    all_repos.append(extract_repo(item))
            page += 1
            if page <= MAX_PAGES:
                pass  # rate limiting handled by wait_for_rate_limit() in github_search

    # Phase 2: Trending (PRIMARY source — scrape daily AND weekly)
    # Resolve real metadata where we can, and keep whatever the scrape
    # actually found. Rebuilding these rows with stars=0 threw the metadata
    # away and made every one of them un-filterable as a dead repo.
    trending = enrich_trending_metadata(scrape_all_trending())
    trending_new = 0
    for t in trending:
        name = t["full_name"]
        if name not in discovered:
            discovered.add(name)
            seen.add(name)
            all_repos.append({
                "full_name": name,
                "description": t.get("description", ""),
                "stars": t.get("stars"),
                "forks": t.get("forks"),
                "language": t.get("language", ""),
                "topics": list(t.get("topics") or []),
                "created_at": t.get("created_at", ""),
                "pushed_at": t.get("pushed_at", ""),
                "open_issues": t.get("open_issues"),
                "license": t.get("license", ""),
                "html_url": t.get("html_url") or f"https://github.com/{name}",
                "source": t.get("source", "trending"),
                "metadata_status": t.get("metadata_status", "unknown"),
            })
            trending_new += 1

    # Phase 3: the lanes that search or read a list run after the original
    # lanes, so a search budget spent on those can never starve them.
    match_rows, match_info = collect_matching(seen, discovered)
    all_repos.extend(match_rows)
    small_new_rows, small_new_info = collect_small_new(seen, discovered)
    all_repos.extend(small_new_rows)
    catalogue_rows, catalogue_info = collect_catalogue(seen)
    all_repos.extend(catalogue_rows)

    # Build pushed_map from collected repos (update last_pushed in cache)
    collected_pushed = {}
    for r in all_repos:
        if r.get("pushed_at"):
            collected_pushed[r["full_name"]] = r["pushed_at"]

    cache_committed = save_cache_v2(seen, collected_pushed, checked_set=discovered)

    cache_stats = {
        "total": len(seen),
        "new_api": (len(all_repos) - trending_new - len(match_rows)
                    - len(small_new_rows) - len(catalogue_rows)),
        "new_trending": trending_new,
        "refreshed": trending_new,
    }
    # A switch that is off leaves the output exactly as it was: no empty lane
    # records appear, so a run today and a run before the lanes existed are
    # the same bytes.
    if MATCH_ENABLED:
        cache_stats["new_match"] = len(match_rows)
        cache_stats["match"] = match_info
    if SMALL_NEW_ENABLED:
        cache_stats["new_small_new"] = len(small_new_rows)
        cache_stats["small_new"] = small_new_info
    if CATALOGUE_ENABLED:
        cache_stats["new_catalogue"] = len(catalogue_rows)
        cache_stats["catalogue"] = catalogue_info
    lane_parts = [f"{trending_new} trending"]
    if MATCH_ENABLED:
        lane_parts.append(f"{len(match_rows)} matched")
    if SMALL_NEW_ENABLED:
        lane_parts.append(f"{len(small_new_rows)} small new")
    if CATALOGUE_ENABLED:
        lane_parts.append(f"{len(catalogue_rows)} catalogue")
    api_count = len(all_repos) - trending_new - len(match_rows) - len(small_new_rows) - len(catalogue_rows)
    print(f"DAILY: {len(all_repos)} total ({api_count} API, {', '.join(lane_parts)}), "
          f"{len(active_cache)} cached", file=sys.stderr)
    return all_repos, cache_stats


def collect_weekly(queries):
    """
    Weekly mode: full re-scan without cache dedup.
    Uses fewer pages (WEEKLY_PAGES=5) to stay within GitHub's 30 req/min search API limit.
    Compares pushed_at against cached last_pushed to find repos with new activity.
    Returns (repos, re_eval_stats) where re_eval_stats = {total, with_new_activity, new_finds}.
    """
    active_cache, pushed_map = load_cache_v2()
    all_repos = []
    # `seen` doubles as the set written back to the cache, so it must START
    # from the tracked cache. It previously began empty, which meant every
    # weekly run replaced the whole watchlist with whatever this single scan
    # returned — a temporarily unreachable repo simply disappeared.
    seen = set(active_cache)
    discovered = set()  # repos this run actually returned
    rate_limited = False

    # Phase 1: Full API scan — find ALL matching repos, including cached ones
    for query_def in queries:
        if rate_limited or search_budget_reached():
            break
        q = query_def["q"]
        sort = query_def.get("sort", "stars")
        order = query_def.get("order", "desc")
        page = 1
        while page <= WEEKLY_PAGES and not rate_limited:
            items, total = github_search(q, sort, order, 100, page)
            if total == -1:
                rate_limited = True
                break
            if not items:
                break
            for item in items:
                fn = item.get("full_name", "")
                if fn and fn not in discovered:
                    discovered.add(fn)
                    seen.add(fn)
                    all_repos.append(extract_repo(item))
            page += 1
            if page <= WEEKLY_PAGES:
                pass  # rate limiting handled by wait_for_rate_limit() in github_search

    # Phase 2: Trending — same metadata preservation as the daily path.
    trending = enrich_trending_metadata(scrape_all_trending())
    for t in trending:
        name = t["full_name"]
        if name not in discovered:
            discovered.add(name)
            seen.add(name)
            all_repos.append({
                "full_name": name,
                "description": t.get("description", ""),
                "stars": t.get("stars"),
                "forks": t.get("forks"),
                "language": t.get("language", ""),
                "topics": list(t.get("topics") or []),
                "created_at": t.get("created_at", ""),
                "pushed_at": t.get("pushed_at", ""),
                "open_issues": t.get("open_issues"),
                "license": t.get("license", ""),
                "html_url": t.get("html_url") or f"https://github.com/{name}",
                "source": t.get("source", "trending"),
                "metadata_status": t.get("metadata_status", "unknown"),
            })

    # Phase 3: Compare against cached pushed_at
    checked = discovered & active_cache          # tracked AND seen again
    unavailable = active_cache - discovered      # tracked, not returned
    re_evaluated = len(checked)
    with_new_activity = 0
    new_finds = 0
    for repo in all_repos:
        name = repo["full_name"]
        cached_pushed = pushed_map.get(name, "")
        current_pushed = repo.get("pushed_at", "")
        if name in active_cache:
            if current_pushed and cached_pushed and current_pushed > cached_pushed:
                with_new_activity += 1
                repo["new_activity"] = True
                repo["old_pushed"] = cached_pushed
        else:
            new_finds += 1
            repo["new_find"] = True

    # The lanes that search or read a list run after the original lanes, so a
    # budget spent on those can never starve them.
    match_rows, match_info = collect_matching(seen, discovered)
    all_repos.extend(match_rows)
    small_new_rows, small_new_info = collect_small_new(seen, discovered)
    all_repos.extend(small_new_rows)
    catalogue_rows, catalogue_info = collect_catalogue(seen)
    all_repos.extend(catalogue_rows)

    # Update cache with all findings (including pushed_at)
    updated_pushed = {}
    for r in all_repos:
        if r.get("pushed_at"):
            updated_pushed[r["full_name"]] = r["pushed_at"]

    cache_committed = save_cache_v2(seen, updated_pushed, checked_set=discovered)

    # Identity rechecks for tracked repos discovery did not return. This is
    # the caller the helper was built for. It stays disabled with a truthful
    # reason until an operator configures a budget; no quota is invented.
    recheck = recheck_tracked(identities=sorted(unavailable))

    recheck_attempted = recheck.get("attempted", 0) if recheck.get("enabled") else 0
    not_queried = max(0, len(unavailable) - recheck_attempted)

    stats = {
        "re_evaluated": len(checked) + (recheck.get("checked", 0) if recheck.get("enabled") else 0),
        "with_new_activity": with_new_activity,
        "new_finds": new_finds,
        "total_in_scope": len(seen),
        # Coverage, stated honestly. Cache size is inventory, not checks.
        "cache_size": len(active_cache),
        "attempted": len(discovered) + recheck_attempted,
        "checked": len(checked) + (recheck.get("checked", 0) if recheck.get("enabled") else 0),
        # Not returned by discovery is NOT unavailable — it simply was not
        # queried unless the bounded recheck actually attempted it.
        "not_queried": not_queried,
        "recheck_unavailable": recheck.get("unavailable", 0) if recheck.get("enabled") else 0,
        "deferred": recheck.get("deferred", 0) if recheck.get("enabled") else 0,
        "recheck": {
            "enabled": bool(recheck.get("enabled")),
            "reason": recheck.get("reason", ""),
            "budget": recheck.get("budget"),
            "attempted": recheck_attempted,
            "checked": recheck.get("checked", 0),
            "changed": recheck.get("changed", 0),
            "unchanged": recheck.get("unchanged", 0),
            "unavailable": recheck.get("unavailable", 0),
            "failed": recheck.get("failed", 0),
            "deferred": recheck.get("deferred", 0),
        },
        "cache_committed": cache_committed,
    }
    # Off switches leave no trace in the output, as in the daily path.
    if MATCH_ENABLED:
        stats["new_match"] = len(match_rows)
        stats["match"] = match_info
    if SMALL_NEW_ENABLED:
        stats["new_small_new"] = len(small_new_rows)
        stats["small_new"] = small_new_info
    if CATALOGUE_ENABLED:
        stats["new_catalogue"] = len(catalogue_rows)
        stats["catalogue"] = catalogue_info
    print(
        f"WEEKLY: {len(checked)} of {len(active_cache)} tracked repos checked, "
        f"{len(unavailable)} unavailable this run, "
        f"{with_new_activity} with new activity, {new_finds} new finds",
        file=sys.stderr,
    )
    return all_repos, stats


# ── Filtering ──────────────────────────────────────────────────────


def filter_repos(repos, thresholds):
    keep = []
    filtered = defaultdict(list)
    for repo in repos:
        is_noise, reason = classify_noise(repo, thresholds)
        if is_noise:
            filtered[reason].append(repo["full_name"])
        else:
            keep.append(repo)
    print(f"FILTER: {len(keep)} kept, {len(repos)-len(keep)} filtered", file=sys.stderr)
    for reason, names in sorted(filtered.items()):
        print(f"  {reason}: {len(names)}", file=sys.stderr)
    return keep, dict(filtered)


def deduplicate_repos(repos):
    result = deduplicate(repos)
    print(f"DEDUP: {len(result)} unique ({len(repos)-len(result)} removed)", file=sys.stderr)
    return result


# ── Text Summary (clean, human-readable) ───────────────────────────


def _h(value):
    """Text from GitHub, made safe to place inside a page: only & < > change."""
    return _html.escape("" if value is None else str(value), quote=False)


def _ha(value):
    """The same for a value inside a double-quoted attribute: quotes change too."""
    return _html.escape("" if value is None else str(value), quote=True)


DARK_CSS = """
:root { color-scheme: dark; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background: #0f0e0d; color: #e0dcd6; margin: 0; padding: 20px; line-height: 1.5; }
.container { max-width: 900px; margin: 0 auto; }
h1 { color: #fbbf24; border-bottom: 2px solid #fbbf24; padding-bottom: 8px; margin-bottom: 16px; }
h2 { color: #fbbf24; margin-top: 28px; font-size: 1.1em; text-transform: uppercase; letter-spacing: 0.03em; }
.stats { display: grid; grid-template-columns: repeat(auto-fit,minmax(140px,1fr)); gap: 8px; margin: 12px 0 20px; }
.stat { background: #1b1a18; border: 1px solid #211f1d; border-radius: 6px; padding: 10px 12px; }
.stat-label { font-size: 0.75em; color: #b3aca4; text-transform: uppercase; }
.stat-value { font-size: 1.25em; font-weight: 600;
color: #fbbf24; }
.repo { background: #1b1a18; border: 1px solid #211f1d; border-radius: 8px; padding: 14px; margin-bottom: 10px; }
.repo-header { display: flex; align-items: baseline; gap: 8px; margin-bottom: 6px; flex-wrap: wrap; }
.repo-name { font-weight: 600; color: #fbbf24; font-size: 1.05em; }
.repo-stars { color: #b3aca4; font-size: 0.85em; }
.repo-lang { color: #b3aca4; font-size: 0.85em; }
.repo-meta { margin-bottom: 6px; }
.repo-score { font-size: 0.85em; color: #b3aca4; }
.repo-desc { color: #e0dcd6; margin-bottom: 6px; }
.repo-why { color: #d6d3d1; font-style: italic; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 0.75em; font-weight: 600; margin-right: 6px; }
.badge-green { background: #3f6212; color: #bef264; }
.badge-yellow { background: #713f12; color: #fde047; }
.badge-red { background: #7f1d1d; color: #fca5a5; }
.badge-blue { background: #1e3a5f; color: #93c5fd; }
.badge-grey { background: #3d3d3d; color: #d4d4d4; }
.footer { margin-top: 20px; color: #78716c; font-size: 0.8em; border-top: 1px solid #211f1d; padding-top: 10px; }
a { color: #60a5fa; text-decoration: none; }
a:hover { text-decoration: underline; }
"""


def badge_class(label):
    return {
        "ADOPT": "badge-green",
        "EXTRACT": "badge-blue",
        "PLUGIN/SKILL": "badge-yellow",
        "FORK/PRODUCT": "badge-red",
        "INSPIRATION": "badge-grey",
    }.get(label, "badge-grey")


def build_html(repos, stats, extra_stats=None):
    rows = []
    rows.append("<!DOCTYPE html><html><head><meta charset='utf-8'><title>GitHub Radar</title>")
    rows.append(f"<style>{DARK_CSS}</style></head><body><div class='container'>")
    rows.append(f"<h1>GitHub Radar · {DAY_LABEL} ({MODE.upper()})</h1>")

    # Mode-aware stats header
    if MODE == "weekly" and extra_stats:
        rows.append("<div class='stats'>")
        for label, value in [
            ("Re-evaluated", extra_stats.get("re_evaluated", 0)),
            ("New activity", extra_stats.get("with_new_activity", 0)),
            ("New finds", extra_stats.get("new_finds", 0)),
            ("In scope", extra_stats.get("total_in_scope", 0)),
        ]:
            rows.append(f'<div class="stat"><div class="stat-label">{label}</div><div class="stat-value">{value}</div></div>')
        rows.append("</div>")

    rows.append("<div class='stats'>")
    for label, value in [
        ("Repos", stats["after_dedup"]),
        ("Scored", stats["scored"]),
        ("ADOPT", len([r for r in repos if r["classification"] == "ADOPT"])),
        ("EXTRACT", len([r for r in repos if r["classification"] == "EXTRACT"])),
        ("PLUGIN/SKILL", len([r for r in repos if r["classification"] == "PLUGIN/SKILL"])),
        ("FORK/PRODUCT", len([r for r in repos if r["classification"] == "FORK/PRODUCT"])),
        ("INSPIRATION", len([r for r in repos if r["classification"] == "INSPIRATION"])),
        ("NOISE", stats["noise"]),
    ]:
        rows.append(f'<div class="stat"><div class="stat-label">{label}</div><div class="stat-value">{value}</div></div>')
    rows.append("</div>")

    # Weekly re-evaluation section
    if MODE == "weekly":
        new_activity = [r for r in repos if r.get("new_activity")]
        if new_activity:
            rows.append("<h2>Repos With New Activity</h2>")
            for r in new_activity[:20]:
                bc = badge_class(r.get("classification", ""))
                rows.append(f'<div class="repo">')
                rows.append(f'<div class="repo-header">')
                rows.append(f'<span class="repo-name"><a href="{_ha(r["html_url"])}" target="_blank">{_h(r["full_name"])}</a></span>')
                rows.append(f'<span class="repo-stars">★ {display_stars(r)}</span>')
                rows.append(f'<span class="repo-lang">{_h(r.get("language") or "Unknown")}</span>')
                rows.append(f'<span class="badge {bc}">{r.get("classification", "UNSORTED")}</span>')
                rows.append(f'<span class="repo-score">Score: {r.get("score", 0)}</span>')
                rows.append(f'</div>')
                if r.get("description"):
                    rows.append(f'<div class="repo-desc">{_h(r["description"])}</div>')
                if r.get("old_pushed"):
                    rows.append(f'<div class="repo-why">→ Last checked pushed: {_h(r["old_pushed"][:10])}, now: {_h(r.get("pushed_at","?")[:10])}</div>')
                rows.append(f'</div>')

    # Top repos
    top_repos = [r for r in repos if r.get("classification") not in ("NOISE", None)][:15]
    if top_repos:
        rows.append(f"<h2>Top {len(top_repos)} Scored Repos</h2>")
    for r in top_repos:
        bc = badge_class(r["classification"])
        prefix = "🔄 " if r.get("new_activity") else "🆕 " if r.get("new_find") else ""
        rows.append(f'<div class="repo">')
        rows.append(f'<div class="repo-header">')
        rows.append(f'<span class="repo-name"><a href="{_ha(r["html_url"])}" target="_blank">{prefix}{_h(r["full_name"])}</a></span>')
        rows.append(f'<span class="repo-stars">★ {display_stars(r)}</span>')
        rows.append(f'<span class="repo-lang">{_h(r["language"] or "Unknown")}</span>')
        rows.append(f'<span class="badge {bc}">{r["classification"]}</span>')
        rows.append(f'<span class="repo-score">Score: {r["score"]}</span>')
        rows.append(f'</div>')
        if r.get("description"):
            rows.append(f'<div class="repo-desc">{_h(r["description"])}</div>')
        rows.append(f'<div class="repo-why">→ {_h(r["why"])}</div>')
        rows.append(f'</div>')

    if len(repos) > len(top_repos):
        noise_count = len([r for r in repos if r.get("classification") == "NOISE"])
        rows.append(f"<div class='footer'>+ {noise_count} noise-repos filtered. Full data in {_h(OUTPUT_FILE)}.</div>")

    rows.append("</div></body></html>")
    return "\n".join(rows)


def build_repos_text(repos, stats, extra_stats=None):
    emitted = len([r for r in repos if r.get("classification") != "NOISE"])
    lines = [
        f"**GitHub Radar** · {DAY_LABEL} {datetime.now(timezone.utc).strftime('%H:%M')} ({MODE.upper()})",
        (
            # NOISE rows are not listed, so declaring only the total made the
            # consumer treat a complete report as truncated. State what was
            # emitted as well as what the run found.
            f"{stats['after_dedup']} repos · {emitted} listed · {stats['scored']} scored · "
            f"{len([r for r in repos if r['classification']=='ADOPT'])} ADOPT · "
            f"{len([r for r in repos if r['classification']=='EXTRACT'])} EXTRACT · "
            f"{len([r for r in repos if r['classification']=='PLUGIN/SKILL'])} PLUGIN/SKILL · "
            f"{len([r for r in repos if r['classification']=='FORK/PRODUCT'])} FORK/PRODUCT · "
            f"{len([r for r in repos if r['classification']=='INSPIRATION'])} INSPIRATION"
        ),
        "",
    ]
    if extra_stats:
        if MODE == "daily":
            lines.append(f"**Cache:** {extra_stats.get('total',0)} repos cached · "
                        f"{extra_stats.get('new_api',0)} new API finds · "
                        f"{extra_stats.get('new_trending',0)} from trending")
            lines.append("")
        elif MODE == "weekly":
            lines.append(f"**Weekly re-evaluation:** {extra_stats.get('re_evaluated',0)} repos checked · "
                        f"{extra_stats.get('with_new_activity',0)} with new activity · "
                        f"{extra_stats.get('new_finds',0)} new finds")
            lines.append("")

    lines.append("---REPOS---")
    for r in repos:
        if r.get("classification") == "NOISE":
            continue
        prefix = "[NEW ACTIVITY] " if r.get("new_activity") else "[NEW FIND] " if r.get("new_find") else ""
        repo_line = (
            f"{prefix}[REPO] {r['full_name']}"
            f" | stars:{display_stars(r)} | lang:{r.get('language','')}"
            f" | classification:{r['classification']}"
            f" | score:{r['score']} | url:{r['html_url']}"
        )
        lines.append(repo_line)
        lines.append(f"  Description: {r.get('description', 'No description')}")
        lines.append(f"  Why it matters: {r['why']}")
    lines.append("---END REPOS---")
    lines.append("")

    lines.append("Top 3 this batch:")
    shown = 0
    for r in repos:
        if r.get("classification") == "NOISE":
            continue
        shown += 1
        if shown > 3:
            break
        prefix = "🔄 " if r.get("new_activity") else "🆕 " if r.get("new_find") else ""
        lines.append(f"{shown}. {prefix}{r['full_name']} — {r['why']}")

    lines.append("")
    lines.append("Tuning:")
    for action in stats.get("tuning_actions", []):
        lines.append(f"  • {action}")

    return "\n".join(lines)

def build_discord_summary(repos, stats, extra_stats=None):
    """Concise summary for a chat post — 3-6 lines, mode-aware."""
    top = [r for r in repos if r.get("classification") not in ("NOISE", None)][:3]
    lines = [
        f"**GitHub Radar** · {DAY_LABEL} {datetime.now(timezone.utc).strftime('%H:%M')} ({MODE.upper()})",
        "",
    ]
    if MODE == "daily" and extra_stats and stats.get("after_dedup", 0) == 0:
        lines.append(f"`{stats['after_dedup']} repos · {stats['scored']} scored` — "
                    f"`{extra_stats.get('total',0)} cached`")
        if extra_stats.get("new_trending", 0) > 0:
            lines.append(f"`{extra_stats['new_trending']} new from trending`")
    elif MODE == "weekly" and extra_stats:
        lines.append(f"`{extra_stats.get('re_evaluated',0)} re-evaluated · "
                    f"{extra_stats.get('with_new_activity',0)} with new activity · "
                    f"{extra_stats.get('new_finds',0)} new finds`")
    else:
        lines.append(f"`{stats['after_dedup']} repos · {stats['scored']} scored`")

    if top:
        lines.append("")
        lines.append("**Top picks**")
        for r in top:
            prefix = "🔄 " if r.get("new_activity") else "🆕 " if r.get("new_find") else ""
            lines.append(f"• {prefix}`{r['classification']}` [{r['full_name']}]({r['html_url']}) — ★ {display_stars(r)}, score {r['score']}")

    lines.append("")
    adopt = len([r for r in repos if r['classification']=='ADOPT'])
    extract = len([r for r in repos if r['classification']=='EXTRACT'])
    plugin = len([r for r in repos if r['classification']=='PLUGIN/SKILL'])
    forkp = len([r for r in repos if r['classification']=='FORK/PRODUCT'])
    insp = len([r for r in repos if r['classification']=='INSPIRATION'])
    lines.append(f"**Summary:** `ADOPT:{adopt} EXTRACT:{extract} PLUGIN/SKILL:{plugin} FORK/PRODUCT:{forkp} INSPIRATION:{insp}`")

    if extra_stats and MODE == "daily":
        lines.append(f"`{extra_stats.get('total',0)} cached · {extra_stats.get('new_trending',0)} trending`")

    budget = stats.get("search_budget") or {}
    if budget.get("reached"):
        lines.append(f"`search budget reached: {budget['used']} of {budget['cap']} searches`")
    if HONEST_PARTIAL and stats.get("partial"):
        lines.append(f"**partial run** — `{_acquisition_counts_text(stats)}`")

    lines.append("")
    lines.append(f"**Full detail:** {ATTACH_TAG}{HTML_FILE}")
    return "\n".join(lines)


def _truncate(text, n):
    if not text:
        return ""
    return text if len(text) <= n else text[: n - 1] + "…"


def _acquisition_counts_text(stats):
    """The refusal counts behind a partial run, as one line of key:count."""
    counts = stats.get("acquisition_counts") or {}
    parts = [f"{name}:{count}" for name, count in sorted(counts.items())]
    return ", ".join(parts) or (stats.get("acquisition_outcome") or "refused")


def build_text_summary(repos, stats, extra_stats, filter_reasons=None):
    """Build a clean, human-readable text summary (not Discord markdown).

    filter_reasons maps each reason a repo was filtered out to a count. A run hands it
    in because it is kept at the top level of the discoveries file, not in stats; for
    callers that still carry it in stats, that is the fallback."""
    lines = [
        f"=== GitHub Radar · {DATE_STR} {TIME_STR[:2]}:{TIME_STR[2:]} ({MODE.upper()}) ===",
        "",
        "Configuration",
        f"  Mode: {MODE}",
        f"  Star threshold: {stats['active_threshold']}",
        f"  Queries: {stats['collection_queries']}",
    ]
    budget = stats.get("search_budget") or {}
    if budget.get("reached"):
        # A short list must never read as a quiet day: this line says the run
        # stopped itself on purpose, and names the budget that stopped it.
        lines.append(f"  Search budget reached: {budget['used']} of {budget['cap']} searches")
    if HONEST_PARTIAL and stats.get("partial"):
        lines.append(f"  PARTIAL RUN: {_acquisition_counts_text(stats)}")
    lines.append("")

    # Mode-aware collection section
    if MODE == "weekly" and extra_stats:
        lines.extend([
            "Re-evaluation",
            f"  Repos re-evaluated: {extra_stats.get('re_evaluated', 0)}",
            f"  With new activity: {extra_stats.get('with_new_activity', 0)} (pushed_at advanced since last check)",
            f"  New finds: {extra_stats.get('new_finds', 0)}",
            f"  In scope: {extra_stats.get('total_in_scope', 0)}",
            "",
        ])
    else:
        lines.extend([
            "Collection",
            f"  Total new finds: {stats['total_collected']}",
            f"    From API: {extra_stats.get('new_api', 0)}",
            f"    From trending: {extra_stats.get('new_trending', 0)}",
            *[f"    From {label}: {extra_stats.get(key, 0)}"
              for label, key, on in (("catalogue", "new_catalogue", CATALOGUE_ENABLED),
                                     ("matching", "new_match", MATCH_ENABLED),
                                     ("small new repos", "new_small_new", SMALL_NEW_ENABLED))
              if on],
            f"  Tracked in cache: {cache_stats()['total']} (TTL={CACHE_TTL_DAYS}d)",
            "",
        ])

    # Filtering
    lines.append("Filtering")
    lines.append(f"  Kept: {stats['after_dedup']}")
    lines.append(f"  Noise: {stats['noise']}")
    reasons = stats.get("filter_reasons", {}) if filter_reasons is None else filter_reasons
    for reason, count in sorted(reasons.items()):
        lines.append(f"    {reason}: {count}")
    lines.append("")

    # Tuning
    lines.append("Tuning")
    for action in stats.get("tuning_actions", []):
        lines.append(f"  • {action}")
    lines.append("")

    # Top repos
    top_n = 5
    top = repos[:top_n]
    if top:
        lines.append(f"Top {len(top)} by score")
        for i, r in enumerate(top, 1):
            prefix = ""
            if r.get("new_activity"):
                prefix = "[NEW ACTIVITY] "
            elif r.get("new_find"):
                prefix = "[NEW FIND] "
            score = r.get("score", 0)
            # Unknown metadata must read as unknown, never as a measured 0.
            stars = r.get("stars")
            stars = "unknown" if stars is None else stars
            lang = r.get("language") or "—"
            desc = _truncate(r.get("description", ""), 70)
            lines.append(
                f"  {i}. {prefix}{r['full_name']}  ★{stars}  score {score}  ({lang})"
            )
            if desc:
                lines.append(f"     {desc}")
        lines.append("")

    lines.append(
        f"Full results: {os.path.normpath(OUTPUT_FILE)} ({stats['after_dedup']} repos)"
    )
    return "\n".join(lines)


# ── Main ───────────────────────────────────────────────────────────


def main():
    reset_acquisition()
    thresholds = load_thresholds()
    queries = build_queries(thresholds)
    print(f"CONFIG: mode={MODE}, star_threshold={thresholds['star_threshold']}, queries={len(queries)}", file=sys.stderr)

    # Stage 1: Collection (mode-dependent)
    if MODE == "weekly":
        all_repos, extra_stats = collect_weekly(queries)
    else:
        all_repos, extra_stats = collect_daily(queries)

    # Stage 2: Filter + dedup
    filtered, filter_reasons = filter_repos(all_repos, thresholds)
    final = deduplicate_repos(filtered)

    # Score + classify
    scored = score_all(final)

    # Enrich top picks
    enrich_why(scored)

    # Stats
    total = len(all_repos)
    noise_count = total - len(filtered)
    signal_count = len(final)
    noise_rate_pct = round(noise_count / total * 100, 1) if total > 0 else 0.0
    signal_rate_pct = round(signal_count / total * 100, 1) if total > 0 else 0.0

    # Self-tune. Only a run whose WHOLE acquisition was clean may inform the
    # threshold: the aggregate is used, so a late success cannot erase an
    # earlier failure within the same run.
    acquisition = acquisition_status()
    acquisition_outcome = acquisition["worst"]
    thresholds, tuning_actions, tuning_committed = tune_and_publish(
        noise_rate_pct, signal_rate_pct, acquisition_outcome
    )

    print("TUNING:", file=sys.stderr)
    for a in tuning_actions:
        print(f"  {a}", file=sys.stderr)

    stats = {
        "total_collected": total,
        "after_filter": len(filtered),
        "after_dedup": len(final),
        "scored": len(scored),
        "noise": noise_count,
        "signal_rate_pct": signal_rate_pct,
        "noise_rate_pct": noise_rate_pct,
        "active_threshold": thresholds["star_threshold"],
        "tuning_actions": tuning_actions,
        "collection_queries": len(queries),
        "acquisition_outcome": acquisition_outcome,
        "acquisition_detail": acquisition["detail"],
        "acquisition_calls": acquisition["calls"],
        "acquisition_counts": acquisition["counts"],
        "partial": acquisition["partial"],
        "tuning_committed": tuning_committed,
        "cache_committed": extra_stats.get("cache_committed"),
    }
    if SEARCH_CAP:
        stats["search_budget"] = search_budget()

    # Write JSON output
    output = {
        "collected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "mode": MODE,
        "stats": stats,
        "filter_reasons": {k: len(v) for k, v in filter_reasons.items()},
        "tuning": {"actions": tuning_actions, "thresholds": {k: thresholds[k] for k in ["star_threshold", "noise_keywords", "language_filters"]}},
        "repos": scored,
        "extra_stats": extra_stats,
    }
    # Publish the run's artefacts atomically. Each file replaces its
    # predecessor only once it is fully written, so a crash mid-run cannot
    # expose a truncated discoveries.json as if the run had succeeded, and
    # the previous run's output survives.
    os.makedirs(DATA_DIR, exist_ok=True)
    # NOTE: the shared compatibility discoveries.json is published in the
    # complete branch only. Writing it here unconditionally let a failed
    # timeout run overwrite the last good shared JSON even though the mode
    # artefacts and commit marker were correctly protected.

    # Write HTML report + structured repos text
    os.makedirs(OUTPUT_TODAY, exist_ok=True)

    html = build_html(scored, stats, extra_stats)
    atomic_write_text(HTML_FILE, html)

    repos_txt = build_repos_text(scored, stats, extra_stats)

    # Mode-owned copies first: these are the ones a consumer can select
    # without guessing which mode produced them.
    # ── Committed generation ────────────────────────────────────────
    # Publication order is text -> JSON -> manifest -> legacy -> COMMIT.
    # The commit pointer is written last and binds the exact bytes of every
    # artefact, so a reader can never accept a half-published or mixed
    # generation — a block count alone cannot tell two generations apart.
    listed = len([r for r in scored if r.get("classification") != "NOISE"])
    generation = new_generation_id()
    status = "partial" if acquisition["partial"] else "complete"

    json_text = json.dumps(output, indent=2, default=str)
    text_sha = hashlib.sha256(repos_txt.encode("utf-8")).hexdigest()
    json_sha = hashlib.sha256(json_text.encode("utf-8")).hexdigest()

    if acquisition["partial"]:
        # A failed attempt never touches the committed generation. Its
        # diagnostics are written beside it, so the last good cohort and its
        # completion marker survive intact.
        atomic_write_json(ATTEMPT_FILE, {
            "schema": 1,
            "generation": generation,
            "mode": MODE,
            "date": DATE_STR,
            "collected_at": output["collected_at"],
            "status": "partial",
            "acquisition_outcome": acquisition_outcome,
            "acquisition_counts": acquisition["counts"],
            "repos_found": len(scored),
            "repos_listed": listed,
            "note": "partial attempt; committed generation left untouched",
        })
        print(f"PUBLISH: partial attempt {generation[:26]}… — committed generation kept",
              file=sys.stderr)
    else:
        atomic_write_text(REPOS_TXT_MODE_FILE, repos_txt)
        atomic_write_text(DISCOVERIES_MODE_FILE, json_text)
        # Shared compatibility JSON, published only by a complete generation.
        atomic_write_text(OUTPUT_FILE, json_text)

        manifest = {
            "schema": 3,
            "generation": generation,
            "mode": MODE,
            "date": DATE_STR,
            "run_id": generation,
            "collected_at": output["collected_at"],
            "status": status,
            "acquisition_outcome": acquisition_outcome,
            "acquisition_counts": acquisition["counts"],
            "partial": acquisition["partial"],
            "tuning_eligible": acquisition["worst"] == ACQ_OK,
            "report_html": os.path.basename(HTML_FILE),
            "repos_text": os.path.basename(REPOS_TXT_MODE_FILE),
            "discoveries": os.path.basename(DISCOVERIES_MODE_FILE),
            "repos_found": len(scored),
            "repos_listed": listed,
            "repos_text_blocks": repos_txt.count("[REPO]"),
            "repos_text_sha256": text_sha,
            "discoveries_sha256": json_sha,
        }
        if SEARCH_CAP:
            manifest["search_budget"] = search_budget()
        atomic_write_json(MANIFEST_FILE, manifest)
        manifest_sha = hashlib.sha256(
            json.dumps(manifest, indent=2, default=str).encode("utf-8")
        ).hexdigest()

        # Backward-compatible shared filename: only for a complete run and
        # only when this day has none, so it cannot displace a better report.
        if not os.path.exists(REPOS_TXT_FILE):
            atomic_write_text(REPOS_TXT_FILE, repos_txt)

        atomic_write_json(COMMIT_FILE, {
            "schema": 1,
            "generation": generation,
            "mode": MODE,
            "date": DATE_STR,
            "status": status,
            "text_file": os.path.basename(REPOS_TXT_MODE_FILE),
            "text_sha256": text_sha,
            "manifest_file": os.path.basename(MANIFEST_FILE),
            "manifest_sha256": manifest_sha,
            "discoveries_file": os.path.basename(DISCOVERIES_MODE_FILE),
            "discoveries_sha256": json_sha,
            "repos_listed": listed,
            "repos_text_blocks": repos_txt.count("[REPO]"),
        })

    # What goes to stdout: the plain report, or the short chat post (setting output.stdout_format)
    if STDOUT_FORMAT == "chat":
        print(build_discord_summary(scored, stats, extra_stats))
    else:
        print(build_text_summary(scored, stats, extra_stats, {k: len(v) for k, v in filter_reasons.items()}))

    # Metrics
    metrics_entry = {
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "mode": MODE,
        "total_repos": total,
        # Kept for compatibility with existing readers, but it means
        # "passed filtering", not "proved useful".
        "actionable": signal_count,
        "filter_accepted": signal_count,
        "metric_label_note": METRIC_LABEL_NOTE,
        "noise": noise_count,
        "signal_rate_pct": signal_rate_pct,
        "noise_rate_pct": noise_rate_pct,
        "star_threshold": thresholds["star_threshold"],
        # Provenance: a failed/partial run is history, not evidence.
        "observation_eligible": acquisition["worst"] == ACQ_OK and not acquisition["partial"],
        "acquisition_outcome": acquisition["worst"],
        "acquisition_counts": acquisition["counts"],
        "partial": acquisition["partial"],
        "status": "partial" if acquisition["partial"] else "complete",
    }
    if MODE == "weekly" and extra_stats:
        metrics_entry["re_evaluated"] = extra_stats.get("re_evaluated", 0)
        metrics_entry["with_new_activity"] = extra_stats.get("with_new_activity", 0)
        metrics_entry["new_finds"] = extra_stats.get("new_finds", 0)
    elif extra_stats:
        metrics_entry["cached_total"] = extra_stats.get("total", 0)
    append_metrics_entry(metrics_entry)

    # A partial run that the operator asked to be told about is not a success:
    # the scheduler that started this must see it. 3 is this program's own
    # "ran, but the answer is short" code (2 is a refused settings file).
    if HONEST_PARTIAL and acquisition["partial"]:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
