#!/usr/bin/env python3
"""GitRadar idea-check index (Stage 3).

One local SQLite file holds every repo the radar family has seen -- library
pages, kept daily lists, radar state and the plugin catalogue -- merged into
one record per repo, keyed by the lower-cased owner/name, plus one record per
idea note. Repos and notes are searchable side by side through SQLite FTS5;
a repo whose name matches ranks above one that only mentions the words in
passing.

The index is built from local files only: no network calls and no model
calls. A build is a full rebuild -- the same inputs always give the same
records -- and it is written atomically: the new file is built beside the old
one and moved into place, so a failed build never destroys a good index.

Everything comes from the settings file, through the same --settings seam as
the radar script: this command line keeps --settings in sys.argv, imports the
radar script, and lets it do exactly what it does at import time -- read the
file, check every value, and stop with exit code 2 on a bad one. The index
then reads the checked values; no second copy of the settings rules lives
here.

  index.db_path         where the SQLite file goes. Unset, the index is off.
  index.library_dir     folder of library pages (optional).
  index.note_paths      files, folders or glob patterns of idea notes (optional).

Usage:
  gitradar-index.py build [--settings PATH]
  gitradar-index.py search <text> [-n N] [--settings PATH]

DRY_RUN=1 prints one line and stops, like the rest of the family.
"""

import collections
import contextlib
import fcntl
import glob
import hashlib
import html
import importlib.util
import inspect
import itertools
import threading
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_RADAR_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-discover.py")
_MEANING_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-meaning.py")
_WEB_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-web.py")
_REGISTRIES_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-registries.py")
_JUDGE_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-judge.py")


def _load_meaning():
    spec = importlib.util.spec_from_file_location("gitradar_meaning", _MEANING_SCRIPT)
    if spec is None or spec.loader is None:
        raise IndexToolError(f"cannot load the meaning module at {_MEANING_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The embedding and phrase adapters live in their own small file so a different
# model is a settings change, not a code change. Their error types are re-raised
# from here so callers have one import.
MEANING = _load_meaning()
MeaningUnavailable = MEANING.MeaningUnavailable
MeaningStale = MEANING.MeaningStale
Embedder = MEANING.Embedder
Phrases = MEANING.Phrases
fuse = MEANING.fuse
cosine = MEANING.cosine
pack_vector = MEANING.pack_vector
unpack_vector = MEANING.unpack_vector
cosine = MEANING.cosine
fuse = MEANING.fuse


def _load_web():
    spec = importlib.util.spec_from_file_location("gitradar_web", _WEB_SCRIPT)
    if spec is None or spec.loader is None:
        raise IndexToolError(f"cannot load the web module at {_WEB_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


WEB = _load_web()


def _load_registries():
    spec = importlib.util.spec_from_file_location("gitradar_registries", _REGISTRIES_SCRIPT)
    if spec is None or spec.loader is None:
        raise IndexToolError(f"cannot load the registries module at {_REGISTRIES_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REGISTRIES = _load_registries()


def _load_judge():
    spec = importlib.util.spec_from_file_location("gitradar_judge", _JUDGE_SCRIPT)
    if spec is None or spec.loader is None:
        raise IndexToolError(f"cannot load the judge module at {_JUDGE_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


JUDGE = _load_judge()
WebSearch = WEB.WebSearch
repo_from_url = WEB.repo_from_url
web_token = WEB.token_from
web_rows_from_answer = WEB.rows_from_answer
WebUnavailable = WEB.WebUnavailable
WebRefused = WEB.WebRefused

SOURCE_LIBRARY = "library"
SOURCE_RADAR_LISTS = "radar_lists"
SOURCE_RADAR_STATE = "radar_state"
SOURCE_CATALOG = "catalog"
SOURCE_ORDER = (SOURCE_LIBRARY, SOURCE_RADAR_LISTS, SOURCE_RADAR_STATE, SOURCE_CATALOG)

USAGE = f"""Usage: {SCRIPT_NAME} build [--settings PATH]
       {SCRIPT_NAME} search <text> [-n N] [--settings PATH]
       {SCRIPT_NAME} mark <owner/name> useful|not-useful|tried [--note TEXT] [--settings PATH]
       {SCRIPT_NAME} marks [--state STATE] [--json] [--settings PATH]

Commands:
  build          Rebuild the whole index from the configured sources.
  search <text>  Search repos and idea notes; -n N limits the results (10).
  mark           Record what a repo was worth: useful, not-useful or tried.
  marks          List the recorded marks, newest first, with a summary.

Options:
  --settings PATH   The settings file; the same one the radar script takes.
  -h, --help        This text.

The index is off until index.db_path is set in the settings file.
DRY_RUN=1 prints one line and stops, like the rest of the family.
"""


class IndexToolError(Exception):
    """A bad command line, or an index that is not there to search."""


def load_radar_module():
    """Import the radar script once and return it, with its settings loaded.

    The radar script reads --settings from sys.argv at import time and refuses
    a bad file with exit code 2 before anything else runs. The index command
    line keeps --settings in sys.argv, so importing the script here is the
    whole settings check: by the time this returns, SETTINGS is valid.
    """
    spec = importlib.util.spec_from_file_location("gitradar_discover_for_index", _RADAR_SCRIPT)
    if spec is None or spec.loader is None:
        raise IndexToolError(f"cannot load the radar script at {_RADAR_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── Shapes ────────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE repos (
    full_name TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    topics TEXT NOT NULL DEFAULT '',
    stars INTEGER,
    language TEXT NOT NULL DEFAULT '',
    first_seen TEXT NOT NULL DEFAULT '',
    last_seen TEXT NOT NULL DEFAULT '',
    sources TEXT NOT NULL,
    library_pages TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE notes (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL
);
CREATE VIRTUAL TABLE items_fts USING fts5(kind UNINDEXED, key UNINDEXED, name, body);
CREATE TABLE repo_vectors (
    key TEXT PRIMARY KEY,
    vector BLOB NOT NULL
);
CREATE TABLE repo_hashes (
    key TEXT PRIMARY KEY,
    hash TEXT NOT NULL
);
CREATE TABLE meta (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# The name column carries four times the weight of the body: a repo whose name
# holds the words must outrank one that only mentions them in passing.
RANK_SQL = (
    "SELECT kind, key, name, "
    "snippet(items_fts, 3, '>>>', '<<<', ' ... ', 24) AS snippet, "
    "bm25(items_fts, 1.0, 1.0, 4.0, 1.0) AS rank "
    "FROM items_fts WHERE items_fts MATCH ? ORDER BY rank LIMIT ?"
)

REPO_SHAPE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DATE_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def new_repo_record():
    return {
        "display_name": "",
        "description": "",
        "descriptions": [],
        "library_descriptions": [],
        "topics": "",
        "stars": None,
        "language": "",
        "first_seen": "",
        "last_seen": "",
        "sources": set(),
        "library_pages": [],
        "page_text": "",
    }


def note_observation(record, source, day="", **fields):
    """Fold one source's view of a repo into the merged record.

    Sources run in a fixed order, so first-wins for the display fields is
    deterministic. Dates are observations: the earliest becomes first_seen,
    the latest last_seen. An empty value never overwrites one already set, and
    an unknown star count never overwrites a known one. Every distinct
    description a source gives is kept for search, in source order, even when
    another source's description is the one shown.
    """
    record["sources"].add(source)
    if day:
        if not record["first_seen"] or day < record["first_seen"]:
            record["first_seen"] = day
        if day > record["last_seen"]:
            record["last_seen"] = day
    for key, value in fields.items():
        if key == "stars":
            if record["stars"] is None and isinstance(value, int):
                record["stars"] = value
        elif key == "description":
            if value:
                if source == SOURCE_LIBRARY:
                    # R4-1/R4-2: the library's own prose is never the shown
                    # description and is not searchable while another source
                    # has one. Routed aside so finalize_descriptions can use it
                    # only to fill a gap.
                    if value not in record["library_descriptions"]:
                        record["library_descriptions"].append(value)
                else:
                    if value not in record["descriptions"]:
                        record["descriptions"].append(value)
                    if not record[key]:
                        record[key] = value
        elif value and not record[key]:
            record[key] = value


def repo_key(full_name):
    """The index key: a lower-cased owner/name. None when the shape is wrong."""
    name = full_name.strip().removesuffix(".git")
    if not REPO_SHAPE.match(name):
        return None
    return name.lower()


def parse_day(value):
    """The YYYY-MM-DD part of a date or timestamp, or "" when unparseable."""
    if not isinstance(value, str):
        return ""
    day = value.strip()[:10]
    return day if DATE_SHAPE.match(day) else ""


def fts_escape(query):
    """Quote each word and join with spaces: a list of required tokens."""
    words = [word for word in query.split() if word]
    return " ".join('"' + word.replace('"', "") + '"' for word in words)


# ── Library pages ─────────────────────────────────────────────────────────
#
# Header reading follows checks/library_health.py: the same field pattern, the
# same repo resolution order (title, then repo_full_name, then the github.com
# slug of upstream_url or repo_url), and the same tolerance for a closing
# "---" glued onto the last field.


FIELD = re.compile(r"^([a-z_]+):[ \t]*(.*)$")
SLUG = re.compile(r"github\.com/([^/\s]+/[^/\s#?]+)")


def front_matter(text):
    """Return (fields, closed) for a library page header."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, False
    fields = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields, True
        if line.startswith("#"):
            break
        if m := FIELD.match(line):
            key, value = m[1], m[2].strip()
            if value.endswith("---"):
                # R4-5: a glued closing --- is a known end, so the header is
                # closed and rule (d) may read the first body paragraph.
                fields[key] = value[:-3].rstrip().strip("\"'")
                return fields, True
            fields[key] = value.strip("\"'")
    return fields, False


def parse_tags(value):
    """The tags field as space-joined topics: [a, b] or a, b."""
    parts = [part.strip().strip("\"'") for part in value.strip().strip("[]").split(",")]
    return " ".join(part for part in parts if part)


def _body_start(lines):
    """Index of the first body line: after the header, a glued closing included."""
    if not lines or lines[0].strip() != "---":
        return 0
    for index, line in enumerate(lines[1:], start=1):
        stripped = line.strip()
        if stripped == "---" or stripped.endswith("---"):
            return index + 1
    return 0


def first_paragraph(text):
    """The first body paragraph of a page: after the header, up to a blank line."""
    lines = text.splitlines()
    start = _body_start(lines)
    paragraph = []
    for line in lines[start:]:
        stripped = line.strip()
        if not paragraph:
            if not stripped or stripped.startswith("#"):
                continue
        elif not stripped:
            break
        paragraph.append(stripped)
    return " ".join(paragraph)


WHAT_IT_IS_HEADING = re.compile(r"^##\s+(what it is|description)\s*$", re.IGNORECASE)
DESC_LABEL = re.compile(r"\*\*Description:\*\*\s*(.*)$")
TEMPLATE_PAGE_THRESHOLD = 20


def normalize_template_text(text):
    """Whitespace-collapsed, quote-stripped text, for template comparison."""
    return " ".join(text.split()).strip().strip("\"'")


def cross_repo_norm(text):
    """Lower-cased, space-collapsed, quote- and full-stop-stripped text.

    The R4-3 comparison: two texts that differ only in case, spacing,
    surrounding quotes or a full stop are the same text, so a library
    description equal to one other repo's is provably that repo's.
    """
    return " ".join(text.split()).strip().strip("\"'").strip(".").lower()


def _paragraph_after_heading(lines, index):
    """The first paragraph after lines[index] (a heading), stopping at the next one."""
    paragraph = []
    for line in lines[index + 1:]:
        stripped = line.strip()
        if not paragraph and not stripped:
            continue
        if stripped.startswith("#"):
            break
        if paragraph and not stripped:
            break
        paragraph.append(stripped)
    return " ".join(paragraph)


def _is_junk_description(value, fields):
    """R4-4: true when a library description candidate is junk.

    Three kinds, whichever rule found the text: a placeholder wholly
    wrapped in one pair of brackets or parentheses; a plain-text label
    naming one of the page's own header fields (the field name with
    underscores read as spaces, any case, with or without bold, followed
    by a colon); a bare label ending with a colon and five words or
    fewer. A bracket prefix such as "[BETA] A tool ..." is kept: it is
    prose, not wholly wrapped.
    """
    text = value.strip()
    if not text:
        return False
    if len(text) >= 3:
        opening, closing = text[0], text[-1]
        if {"(": ")", "[": "]"}.get(opening) == closing:
            inner = text[1:-1]
            if opening not in inner and closing not in inner:
                return True
    stripped = text[2:].strip() if text.startswith("**") else text
    for name in fields:
        label = name.replace("_", " ").lower()
        if stripped.lower().startswith(label):
            rest = stripped[len(label):].lstrip()
            if rest.startswith("**"):
                rest = rest[2:].lstrip()
            if rest.startswith(":"):
                return True
    return text.endswith(":") and len(text.split()) <= 5


def library_description(text, fields, closed):
    """The description a library page gives, or "" when it gives none.

    R4-4: a candidate that is junk is never the description, whichever
    rule found it.
    """
    value = _description_by_rules(text, fields, closed)
    if value and _is_junk_description(value, fields):
        return ""
    return value


def _description_by_rules(text, fields, closed):
    """The description a library page gives, or "" when it gives none.

    The first rule that applies wins:
    (a) a non-empty description: header field;
    (b) the first paragraph under a ## What it is or ## Description heading,
        in any letter case;
    (c) the text after a **Description:** label, on the line or the next, when
        that text is not itself a heading or another label line;
    (d) the first body paragraph, only when it is plain prose: not a heading,
        not starting with ** or - **, and the page header is properly closed;
    (e) otherwise nothing: the page gives no description, so the next source's
        description is shown. A label line is never a description.
    """
    value = fields.get("description", "").strip()
    if value:
        return value
    lines = text.splitlines()
    body = lines[_body_start(lines):]
    for index, line in enumerate(body):
        if WHAT_IT_IS_HEADING.match(line.strip()):
            value = _paragraph_after_heading(body, index)
            if value:
                return value
    for index, line in enumerate(body):
        if m := DESC_LABEL.search(line):
            value = m.group(1).strip()
            if value:
                return value
            for follow in body[index + 1:]:
                stripped = follow.strip()
                if not stripped:
                    continue
                if stripped.startswith("#") or stripped.startswith("**") or stripped.startswith("- **"):
                    return ""
                return stripped
    if not closed:
        return ""
    value = first_paragraph(text)
    if value and not value.startswith("**") and not value.startswith("- **"):
        return value
    return ""


def template_texts(parsed_pages):
    """The normalized texts one build repeats on TEMPLATE_PAGE_THRESHOLD or more pages.

    A page counts a text once, whether it arrives as a description or as a
    why_it_matters. The point is template strings shared by the page family,
    not rare real notes; what_we_did is never filtered.
    """
    counts = {}
    for _key, fields, _page, _days in parsed_pages:
        seen = set()
        for value in (fields.get("description", ""), fields.get("why_it_matters", "")):
            normalized = normalize_template_text(value)
            if normalized and normalized not in seen:
                seen.add(normalized)
                counts[normalized] = counts.get(normalized, 0) + 1
    return {text for text, count in counts.items() if count >= TEMPLATE_PAGE_THRESHOLD}


def library_page(name, text):
    """One library page as (key, fields, page name, days seen), or None.

    None when the page names no GitHub repo: an "unknown/" title keeps the
    page in the library, but the index is keyed by owner/name and such a page
    has no owner to key on.
    """
    fields, closed = front_matter(text)
    repo = fields.get("title", "").strip()
    if repo.count("/") != 1:
        repo = fields.get("repo_full_name", "").strip()
    if not repo and (m := SLUG.search(fields.get("upstream_url", "") or fields.get("repo_url", ""))):
        repo = m[1].removesuffix(".git")
    if repo.lower().startswith("unknown/"):
        return None
    key = repo_key(repo)
    if key is None:
        return None
    stars_raw = fields.get("stars", "")
    days = [parse_day(fields.get(field, "")) for field in ("created", "updated", "upstream_last_checked")]
    return (
        key,
        {
            "display_name": repo,
            "stars": int(stars_raw) if stars_raw.isdigit() else None,
            "language": fields.get("language", ""),
            "description": library_description(text, fields, closed),
            "topics": parse_tags(fields.get("tags", "")),
            "why_it_matters": fields.get("why_it_matters", "").strip(),
            "what_we_did": fields.get("what_we_did", "").strip(),
        },
        name,
        [day for day in days if day],
    )


def read_source_files(folder, warning_sink, what):
    """Yield (file name, text) for each markdown file in folder, sorted.

    A folder that is not there is a warning, not a failure: the other sources
    still build. A file that cannot be read is a warning too, and is skipped.
    """
    if not os.path.isdir(folder):
        warning_sink(f"{what} does not exist; skipped")
        return
    for path in sorted(glob.glob(os.path.join(folder, "*.md"))):
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                yield os.path.basename(path), handle.read()
        except OSError as exc:
            warning_sink(f"cannot read {path}: {exc.strerror or exc}")


# ── Build ─────────────────────────────────────────────────────────────────


def repo_body(record):
    """The searchable body of a repo record: every description it got, topics, language, page notes.

    Every source's description is in the body, not just the shown one: a
    library label line never hides the radar's real description from search.
    The shown description is always the first one collected, so it needs no
    separate slot here.
    """
    return " ".join(
        part
        for part in (
            " ".join(record.get("descriptions", [])),
            record["topics"],
            record["language"],
            record["page_text"],
        )
        if part
    )


def build_from_library(repos, library_dir, warnings, stats):
    if not library_dir:
        return
    parsed_pages = []
    for name, text in read_source_files(library_dir, warnings.append, "index.library_dir"):
        stats["pages_read"] += 1
        parsed = library_page(name, text)
        if parsed is None:
            stats["pages_skipped"] += 1
            continue
        parsed_pages.append(parsed)
    # A text repeated across TEMPLATE_PAGE_THRESHOLD or more pages is a page
    # template, not a description: the family shares it, no repo owns it.
    templates = template_texts(parsed_pages)
    for key, fields, page, days in parsed_pages:
        record = repos.setdefault(key, new_repo_record())
        for day in days:
            note_observation(record, SOURCE_LIBRARY, day)
        if normalize_template_text(fields.get("description", "")) in templates:
            fields["description"] = ""
        why = fields.pop("why_it_matters", "")
        did = fields.pop("what_we_did", "")
        if normalize_template_text(why) in templates:
            why = ""
        fields["page_text"] = " ".join(part for part in (why, did) if part)
        note_observation(record, SOURCE_LIBRARY, **fields)
        record["library_pages"].append(page)


# ── Radar kept lists ──────────────────────────────────────────────────────
#
# One dated folder per run, one <prefix>-repos*.txt per folder, the prefix
# coming from output.file_prefix exactly as the radar script itself names its
# files. The line shape follows checks/radar_catalog_coverage.py and the kept
# lists themselves: "[REPO] owner/name | stars:N | lang:X | ...", with
# indented "Description:" lines under each block. The radar may put tags in
# front of [REPO], as in "[NEW FIND] [REPO] ..." or "[NEW ACTIVITY] [REPO] ...".
# A tagged line starts an entry exactly as a plain one does. The folder name
# is the observation day.


REPO_LINE = re.compile(r"^(?:\[[A-Z][A-Z ]*\] )*\[REPO\] (\S+) \|(.*)$")


def parse_kept_line(rest):
    """The fields of one [REPO] line: stars and language."""
    fields = {"description": "", "stars": None, "language": ""}
    for part in rest.split("|"):
        part = part.strip()
        if part.startswith("stars:"):
            digits = part[len("stars:"):].strip()
            if digits.isdigit():
                fields["stars"] = int(digits)
        elif part.startswith("lang:"):
            fields["language"] = part[len("lang:"):].strip()
    return fields


def kept_list_blocks(text):
    """Split a kept list into (key, fields) blocks, descriptions included.

    A Description line belongs only to the entry directly above it. Any other
    line that starts with "[" ends the current entry, and so does a [REPO]
    line whose name cannot be read. So a line this reader does not know can
    never move a description onto another repo.
    """
    blocks = []
    current = None
    for line in text.splitlines():
        m = REPO_LINE.match(line)
        if m:
            key = repo_key(m.group(1))
            current = (key, parse_kept_line(m.group(2))) if key is not None else None
            if current is not None:
                blocks.append(current)
            continue
        if line.startswith("["):
            current = None
            continue
        stripped = line.strip()
        if current is not None and stripped.startswith("Description:"):
            current[1]["description"] = stripped[len("Description:"):].strip()
    return blocks


def build_from_radar_lists(repos, lists_dir, warnings, stats, prefix):
    if not lists_dir:
        return
    if not os.path.isdir(lists_dir):
        warnings.append("index.radar_lists_dir does not exist; skipped")
        return
    pattern = os.path.join(lists_dir, "*", f"{prefix}-repos*.txt")
    for list_path in sorted(glob.glob(pattern)):
        day = parse_day(os.path.basename(os.path.dirname(list_path)))
        try:
            with open(list_path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError as exc:
            warnings.append(f"cannot read {list_path}: {exc.strerror or exc}")
            continue
        stats["lists_read"] += 1
        for key, fields in kept_list_blocks(text):
            record = repos.setdefault(key, new_repo_record())
            note_observation(record, SOURCE_RADAR_LISTS, day, **fields)


# ── Radar state ───────────────────────────────────────────────────────────
#
# discoveries.json carries the rich fields (description, topics, stars,
# language, dates); cache.json carries every repo the radar has ever seen,
# with its first and last dates. Both files are optional; a missing or broken
# one is a warning, not a failure.


def read_json_file(path, warnings):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return json.load(handle)
    except OSError as exc:
        warnings.append(f"cannot read {path}: {exc.strerror or exc}")
        return None
    except json.JSONDecodeError as exc:
        warnings.append(f"{path} is not valid JSON: {exc}")
        return None


def build_from_radar_state(repos, state_dir, warnings, stats):
    if not state_dir:
        return
    if not os.path.isdir(state_dir):
        warnings.append("index.radar_state_dir does not exist; skipped")
        return
    discoveries_path = os.path.join(state_dir, "discoveries.json")
    if os.path.isfile(discoveries_path):
        _index_discoveries(repos, discoveries_path, warnings, stats)
    else:
        warnings.append(f"{discoveries_path} not found; skipped")
    cache_path = os.path.join(state_dir, "cache.json")
    if os.path.isfile(cache_path):
        _index_cache(repos, cache_path, warnings, stats)
    else:
        warnings.append(f"{cache_path} not found; skipped")


def _index_discoveries(repos, path, warnings, stats):
    """One discoveries.json: wrong shapes warn and skip, never crash."""
    data = read_json_file(path, warnings)
    if data is None:
        return
    if not isinstance(data, dict):
        warnings.append(f"{path} is not a JSON object; skipped")
        return
    items = data.get("repos", [])
    if not isinstance(items, list):
        warnings.append(f"{path}: repos is not a list; skipped")
        return
    bad_items = 0
    bad_fields = {"description": 0, "language": 0, "topics": 0}
    for item in items:
        if not isinstance(item, dict):
            bad_items += 1
            continue
        full_name = item.get("full_name", "")
        if not isinstance(full_name, str):
            bad_items += 1
            continue
        key = repo_key(full_name)
        if key is None:
            continue
        record = repos.setdefault(key, new_repo_record())
        for field in ("created_at", "pushed_at"):
            note_observation(record, SOURCE_RADAR_STATE, parse_day(item.get(field, "")))
        description = _text_field(item, "description", path, warnings, bad_fields)
        language = _text_field(item, "language", path, warnings, bad_fields)
        topics = item.get("topics")
        if not isinstance(topics, list):
            if topics is not None:
                bad_fields["topics"] += 1
            topics = []
        stars = item.get("stars")
        note_observation(
            record,
            SOURCE_RADAR_STATE,
            description=description,
            stars=stars if isinstance(stars, int) else None,
            language=language,
            topics=" ".join(str(topic) for topic in topics),
        )
    if bad_items:
        warnings.append(f"{path}: {bad_items} repos entries are not objects; skipped")
    for field, count in bad_fields.items():
        if count:
            warnings.append(f"{path}: {count} {field} values are not the expected type; ignored")
    stats["state_files_read"] += 1


def _text_field(item, field, path, warnings, bad_fields):
    value = item.get(field)
    if value is None:
        return ""
    if not isinstance(value, str):
        bad_fields[field] += 1
        return ""
    return value


def _index_cache(repos, path, warnings, stats):
    """One cache.json: wrong shapes warn and skip, never crash."""
    data = read_json_file(path, warnings)
    if data is None:
        return
    if not isinstance(data, dict):
        warnings.append(f"{path} is not a JSON object; skipped")
        return
    seen = data.get("seen")
    if not isinstance(seen, dict):
        warnings.append(f"{path}: seen is not an object; skipped")
        return
    bad = 0
    for name in sorted(seen):
        key = repo_key(name) if isinstance(name, str) else None
        if key is None:
            continue
        record = repos.setdefault(key, new_repo_record())
        info = seen[name]
        if not isinstance(info, dict):
            bad += 1
            note_observation(record, SOURCE_RADAR_STATE)
            continue
        for field in ("first_seen", "last_checked", "last_pushed"):
            note_observation(record, SOURCE_RADAR_STATE, parse_day(info.get(field, "")))
    if bad:
        warnings.append(f"{path}: {bad} seen entries are not objects; values skipped")
    stats["state_files_read"] += 1


# ── Catalogue ─────────────────────────────────────────────────────────────
#
# The plugin catalogue names its repos in the repo field and, less often,
# inside docs and description text. The description belongs to the entry's
# own repo only; other github.com links in the entry are recorded without
# one. Only github.com and www.github.com hosts count, and GitHub's own
# dashboard paths (sponsors, orgs, user-attachments, ...) are not repos.


CAT_LINK = re.compile(r"(?<![A-Za-z0-9.-])(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")

# First segments that are GitHub's own pages, not repository owners. Real
# owners are never dropped, so org-shaped tabs and real org names (actions,
# github, ...) stay out of this list.
CAT_NON_REPO_OWNERS = frozenset({
    "about", "account", "admin", "apps", "collections", "codereview",
    "customer-stories", "enterprise", "events", "features", "home", "join",
    "login", "marketplace", "new", "notifications", "orgs", "organizations",
    "pricing", "settings", "signup", "solutions", "sponsors", "topics",
    "user-attachments",
})


def catalogue_key(owner, name):
    """One catalogue link as a repo key, under the index's one key rule.

    A link at the end of a sentence carries its full stop: the trailing
    dots are punctuation, not part of the name, so they are dropped. A
    leading dot is part of the name (owner/.github) and is kept.
    """
    return repo_key(f"{owner}/{name.rstrip('.')}")


def catalogue_links(text):
    """Repo keys in one piece of catalogue text, dashboard paths dropped."""
    keys = set()
    for owner, name in CAT_LINK.findall(text):
        if owner.lower() in CAT_NON_REPO_OWNERS:
            continue
        key = catalogue_key(owner, name)
        if key is not None:
            keys.add(key)
    return keys


def build_from_catalogue(repos, catalog_path, warnings, stats):
    if not catalog_path:
        return
    if not os.path.isfile(catalog_path):
        stats["catalogue_state"] = "absent"
        warnings.append("index.catalog_path does not exist; skipped")
        return
    data = read_json_file(catalog_path, warnings)
    if data is None:
        stats["catalogue_state"] = "unreadable"
        return
    if not isinstance(data, dict):
        stats["catalogue_state"] = "unreadable"
        warnings.append(f"{catalog_path} is not a JSON object; skipped")
        return
    entries = data.get("entries")
    if not isinstance(entries, list):
        stats["catalogue_state"] = "unreadable"
        warnings.append(f"{catalog_path} has no entries list; skipped")
        return
    # Set after the shape checks, so "loaded" always means the entries were read.
    stats["catalogue_state"] = "loaded"
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        description = entry.get("description")
        description = description.strip() if isinstance(description, str) else ""
        repo_field = entry.get("repo", "")
        own_keys = catalogue_links(repo_field) if isinstance(repo_field, str) else set()
        other_keys = set()
        for value in entry.values():
            text = value if isinstance(value, str) else json.dumps(value, default=str)
            other_keys |= catalogue_links(text)
        for key in sorted(own_keys):
            record = repos.setdefault(key, new_repo_record())
            note_observation(record, SOURCE_CATALOG, description=description)
        for key in sorted(other_keys - own_keys):
            record = repos.setdefault(key, new_repo_record())
            note_observation(record, SOURCE_CATALOG)
        stats["catalogue_entries"] += 1


# ── Notes ─────────────────────────────────────────────────────────────────
#
# Idea notes are the free-form half of the index: markdown briefs, review
# HTML and mashup logs. Each file becomes one note record; the title comes
# from the first markdown heading or the HTML <title>, else the file name.
# A configured path may be a file, a folder (expanded to *.md, *.html and
# *.htm) or a glob; the same file matched twice is indexed once. A path
# that matches nothing is warned about and skipped, never fatal.

HTML_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
MD_TITLE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
HTML_BLOCK = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
HTML_TAG = re.compile(r"<[^>]+>")
NOTE_SUFFIXES = (".md", ".html", ".htm")


def note_title(path, text):
    if path.lower().endswith((".html", ".htm")):
        match = HTML_TITLE.search(text)
        if match:
            return " ".join(match.group(1).split())
    else:
        match = MD_TITLE.search(text)
        if match:
            return match.group(1).strip()
    return os.path.splitext(os.path.basename(path))[0]


def note_body(path, text):
    if path.lower().endswith((".html", ".htm")):
        text = html.unescape(HTML_TAG.sub(" ", HTML_BLOCK.sub(" ", text)))
    return " ".join(text.split())


def expand_note_path(pattern, warnings):
    """The files one configured path names: a file, a folder or a glob."""
    if any(ch in pattern for ch in "*?["):
        matches = sorted(glob.glob(pattern, recursive=True))
        if not matches:
            warnings.append(f"no files matched {pattern}; skipped")
        return matches
    if os.path.isdir(pattern):
        found = []
        for suffix in NOTE_SUFFIXES:
            found.extend(glob.glob(os.path.join(pattern, f"*{suffix}")))
        return sorted(found)
    if os.path.isfile(pattern):
        return [pattern]
    warnings.append(f"{pattern} does not exist; skipped")
    return []


def resolve_note_path(pattern, settings_dir):
    """One configured note path: expand ~ and resolve from the settings folder.

    Every other path setting follows the settings file's folder; note paths
    must not depend on the folder the build happens to run in.
    """
    pattern = os.path.expanduser(pattern)
    if not os.path.isabs(pattern):
        pattern = os.path.normpath(os.path.join(settings_dir, pattern))
    return pattern


def build_from_notes(notes, note_paths, warnings):
    seen = set()
    for pattern in note_paths:
        for path in expand_note_path(pattern, warnings):
            real = os.path.abspath(path)
            if real in seen:
                continue
            seen.add(real)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError as exc:
                warnings.append(f"cannot read {path}: {exc.strerror or exc}")
                continue
            notes.append({"source": real, "title": note_title(path, text), "text": note_body(path, text)})
    notes.sort(key=lambda note: note["source"])


def open_embedder(settings):
    """The embedding service from the settings, or None when meaning search is off."""
    if not settings["meaning.enabled"]:
        return None
    return Embedder(settings["meaning.socket"], model=settings["meaning.model"] or "",
                    revision=settings["meaning.revision"] or "",
                    timeout=settings["meaning.timeout"])


def open_web(settings, environ=None):
    """The web lane from the settings, or None when it is off.

    The settings name the environment variable that holds the token; the token
    itself is read here, at use, and never written anywhere.
    """
    if not settings["web.enabled"]:
        return None
    return WebSearch(settings["web.url"], token=web_token(settings, environ),
                     timeout=settings["web.timeout"], limit=settings["web.limit"])


def open_registries(settings):
    """The registries lane from the settings, or None when it is off.

    An unknown service name is a settings mistake, refused here rather than
    quietly skipped, so a typo cannot read as a service that found nothing.
    """
    if not settings["registries.enabled"]:
        return None
    try:
        sources = REGISTRIES.parse_sources(settings["registries.sources"])
    except ValueError as error:
        raise IndexToolError(f"registries.sources: {error}") from error
    if not sources:
        return None
    return REGISTRIES.Registries(sources, timeout=settings["registries.timeout"],
                                 limit=settings["registries.limit"])


def open_judge(settings, environ=None):
    """The judge from the settings, or None when it is off.

    The settings name the environment variable that holds the token; it is read here, at use, and
    never written anywhere. Without one the judge is still returned, and reads unavailable.
    """
    if not settings["judge.enabled"]:
        return None
    token = (environ or os.environ).get(settings["judge.token_env"] or "", "") or ""
    return JUDGE.Judge(settings["judge.url"], settings["judge.model"], token=token,
                       timeout=settings["judge.timeout"], workers=settings["judge.workers"],
                       batch=settings["judge.batch"], opener=JUDGE._default_opener())


def open_phrases(settings):
    """The phrase maker from the settings, or None when it is off."""
    if not settings["phrases.enabled"]:
        return None
    return Phrases(settings["phrases.endpoint"], model=settings["phrases.model"],
                   timeout=settings["phrases.timeout"])


def repo_text(record, key):
    """What a repo is, in the words the embedder sees: name, description, topics, library."""
    parts = [record.get("display_name") or key]
    if record.get("description"):
        parts.append(record["description"])
    if record.get("topics"):
        parts.append(record["topics"])
    for library in record.get("library_descriptions") or []:
        parts.append(library)
        break
    return ". ".join(part for part in parts if part)


def write_vectors(conn, vectors, describe):
    """Store one vector per repo key, and record the model that made them.

    The record describes every vector the index holds, not just this call's:
    a refresh embeds only what changed (often nothing), so the count and the
    dimension are read back from the table. The adapter learns its dimension
    only once it has encoded something, so it is used only when the table is
    empty (a build with nothing to embed still records what the model gives).
    """
    for key, vector in vectors.items():
        conn.execute("INSERT OR REPLACE INTO repo_vectors (key, vector) VALUES (?, ?)",
                     (key, pack_vector(vector)))
    count, shortest, longest = conn.execute(
        "SELECT COUNT(*), MIN(length(vector)), MAX(length(vector)) FROM repo_vectors").fetchone()
    if shortest != longest:
        raise IndexToolError("mixed vector dimensions; last good index kept")
    sample = conn.execute("SELECT vector FROM repo_vectors LIMIT 1").fetchone()
    dim = len(unpack_vector(sample[0])) if sample else (describe.get("dim") or 0)
    meta = {"embed_model": describe.get("model", ""), "embed_revision": describe.get("revision", ""),
            "embed_dim": str(dim), "embed_count": str(count)}
    for name, value in meta.items():
        conn.execute("INSERT OR REPLACE INTO meta (name, value) VALUES (?, ?)", (name, value))


def write_index(db_path, repos, notes, embedder=None):
    """Write the rebuilt index atomically: a unique temp file beside, then replace.

    The temp name is unique per build, so two builds never share or delete
    each other's file, and a failed write removes its own temp instead of
    leaving it behind.
    """
    folder = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(folder, exist_ok=True)
    handle_fd, tmp_path = tempfile.mkstemp(prefix=os.path.basename(db_path) + ".rebuild-tmp.", dir=folder)
    os.close(handle_fd)
    try:
        conn = sqlite3.connect(tmp_path)
        try:
            conn.executescript(SCHEMA)
            for key in sorted(repos):
                record = repos[key]
                display = record["display_name"] or key
                conn.execute(
                    "INSERT INTO repos VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        display,
                        record["description"],
                        record["topics"],
                        record["stars"],
                        record["language"],
                        record["first_seen"],
                        record["last_seen"],
                        json.dumps(sorted(record["sources"])),
                        json.dumps(sorted(record["library_pages"])),
                    ),
                )
                conn.execute(
                    "INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                    (key, display, repo_body(record)),
                )
                conn.execute("INSERT INTO repo_hashes (key, hash) VALUES (?, ?)",
                             (key, repo_hash(record, key)))
            if embedder is not None:
                vectors = {}
                for key in sorted(repos):
                    try:
                        vectors[key] = embedder.encode(repo_text(repos[key], key))
                    except MeaningUnavailable:
                        raise
                write_vectors(conn, vectors, embedder.describe())
            else:
                conn.execute("INSERT OR REPLACE INTO meta (name, value) VALUES "
                             "('embed_model', ''), ('embed_revision', ''), "
                             "('embed_dim', '0'), ('embed_count', '0')")
            for note_id, note in enumerate(notes, start=1):
                conn.execute("INSERT INTO notes VALUES (?, ?, ?, ?)", (note_id, note["source"], note["title"], note["text"]))
                conn.execute(
                    "INSERT INTO items_fts (kind, key, name, body) VALUES ('note', ?, ?, ?)",
                    (note["source"], note["title"], note["text"]),
                )
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, db_path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class IndexLocked(IndexToolError):
    """Another build or refresh holds the index lock."""


@contextlib.contextmanager
def index_lock(db_path):
    """One writer at a time: a build and a refresh never run together."""
    lock_path = os.path.abspath(db_path) + ".lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise IndexLocked(f"another build or refresh is running ({lock_path})") from error
        yield
    finally:
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            handle.close()


def repo_hash(record, key):
    """What a row is made of, so an unchanged row can be left alone."""
    stars = record.get("stars")
    material = "\x1f".join([
        repo_text(record, key),
        str(record.get("topics") or ""),
        "" if stars is None else str(stars),
        ",".join(sorted(record.get("sources") or [])),
        ",".join(sorted(record.get("library_pages") or [])),
        str(record.get("description") or ""),
    ])
    return hashlib.sha1(material.encode("utf-8")).hexdigest()


def _insert_repo(conn, key, record):
    display = record["display_name"] or key
    conn.execute(
        "INSERT INTO repos VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (key, display, record["description"], record["topics"], record["stars"], record["language"],
         record["first_seen"], record["last_seen"], json.dumps(sorted(record["sources"])),
         json.dumps(sorted(record["library_pages"]))))
    conn.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('repo', ?, ?, ?)",
                 (key, display, repo_body(record)))


def _drop_repo(conn, key):
    conn.execute("DELETE FROM repos WHERE full_name = ?", (key,))
    conn.execute("DELETE FROM items_fts WHERE kind = 'repo' AND key = ?", (key,))
    conn.execute("DELETE FROM repo_vectors WHERE key = ?", (key,))
    conn.execute("DELETE FROM repo_hashes WHERE key = ?", (key,))


def finalize_descriptions(repos):
    """R4-1/R4-2/R4-3: the library's description only fills a gap, and a gap
    the library cannot honestly fill is left empty.

    During the build the library's own prose was routed to library_descriptions
    (note_observation), so a record whose description is already set has a
    GitHub or catalogue source: the library's is neither shown nor searchable.
    When no other source gave a description, the first library candidate that
    is not provably another repo's is shown and made searchable. R4-3: a text
    equal to the non-library description of exactly one other repo belongs to
    that repo, so it is dropped; a text shared by several repos, as forks are,
    is kept.
    """
    text_to_repos = {}
    for key, record in repos.items():
        for description in record["descriptions"]:
            normalized = cross_repo_norm(description)
            if normalized:
                text_to_repos.setdefault(normalized, set()).add(key)
    for key, record in repos.items():
        if record["description"]:
            continue
        for candidate in record["library_descriptions"]:
            owners = {owner for owner in text_to_repos.get(cross_repo_norm(candidate), ()) if owner != key}
            if len(owners) == 1:
                continue
            record["description"] = candidate
            record["descriptions"] = [candidate]
            break


def collect_sources(settings, settings_dir):
    """Every source, read into records and notes. Used by build and by refresh."""
    warnings = []
    stats = {"pages_read": 0, "pages_skipped": 0, "lists_read": 0, "state_files_read": 0,
             "catalogue_entries": 0, "catalogue_state": "off"}
    repos = {}
    notes = []
    build_from_library(repos, settings["index.library_dir"], warnings, stats)
    build_from_radar_lists(repos, settings["index.radar_lists_dir"], warnings, stats, settings["output.file_prefix"])
    build_from_radar_state(repos, settings["index.radar_state_dir"], warnings, stats)
    build_from_catalogue(repos, settings["index.catalog_path"], warnings, stats)
    finalize_descriptions(repos)
    note_paths = [resolve_note_path(pattern, settings_dir) for pattern in settings["index.note_paths"]]
    build_from_notes(notes, note_paths, warnings)
    return repos, notes, stats, warnings


# A refresh runs unattended. Removing more than this share of the index (and
# at least SHRINK_FLOOR rows) in one go is far more likely a source that went
# missing than a real change, so it is refused unless asked for.
SHRINK_SHARE = 0.05
SHRINK_FLOOR = 50
# The plugin catalogue is an enrichment, not a source of record: hermes update
# deletes the cache it is read from on purpose (plugin_catalog.invalidate_live_cache_for_home),
# so its absence must not refuse an otherwise complete refresh. It is named in
# the summary as skipped instead.
REQUIRED_SOURCES = ("index.library_dir", "index.radar_lists_dir", "index.radar_state_dir")


def run_refresh(settings, settings_dir, allow_shrink=False):
    """Bring an existing index up to date, atomically, without re-embedding what did not change.

    The build is always a full rebuild; this is the cheap daily step. It reads
    every source as the build does, compares each row's fingerprint with the one
    stored in the index, and touches only the rows that differ. The work happens
    in a copy beside the index, which replaces it only when everything has
    succeeded, so a failure leaves the last good index exactly as it was.
    """
    db_path = settings["index.db_path"]
    if not os.path.exists(db_path):
        raise IndexToolError(f"no index at {db_path}; run the build command first")
    with index_lock(db_path):
        repos, notes, stats, warnings = collect_sources(settings, settings_dir)
        missing = [name for name in REQUIRED_SOURCES
                   if settings.get(name) and f"{name} does not exist; skipped" in warnings]
        if missing:
            raise IndexToolError(f"refresh refused, last good index kept: {', '.join(missing)} "
                                 "is set but does not exist")
        embedder = None
        if settings["meaning.enabled"]:
            embedder = open_embedder(settings)

        conn = sqlite3.connect(db_path)
        try:
            stored = dict(conn.execute("SELECT key, hash FROM repo_hashes").fetchall()) \
                if _has_table(conn, "repo_hashes") else {}
            meta = dict(conn.execute("SELECT name, value FROM meta").fetchall())
            known = {row[0] for row in conn.execute("SELECT full_name FROM repos")}
        finally:
            conn.close()

        model_changed = False
        if embedder is not None:
            # No warm-up call: the model is named by the settings, and the
            # recorded name is compared with that name. The dimension follows
            # the vectors themselves, and write_vectors refuses a mixed set.
            describe = embedder.describe()
            recorded_model = meta.get("embed_model", "")
            recorded_revision = meta.get("embed_revision", "")
            if (recorded_model and describe.get("model") and recorded_model != describe["model"]) or \
                    (recorded_revision and describe.get("revision") and
                     recorded_revision != describe["revision"]):
                model_changed = True

        current = {key: repo_hash(record, key) for key, record in repos.items()}
        added = sorted(key for key in repos if key not in known)
        changed = sorted(key for key in repos if key in known and stored.get(key) != current[key])
        removed = sorted(key for key in known if key not in repos)
        kept = len(repos) - len(added) - len(changed)
        if not allow_shrink and len(removed) > max(SHRINK_FLOOR, SHRINK_SHARE * len(known)):
            raise IndexToolError(
                f"refresh refused, last good index kept: it would remove {len(removed)} of {len(known)} "
                "repos at once, which looks like a missing source; check the sources, or run again "
                "with --allow-shrink if the removal is real")
        if embedder is None:
            to_embed = []
        else:
            to_embed = sorted(repos) if model_changed else sorted(set(added) | set(changed))

        folder = os.path.dirname(os.path.abspath(db_path))
        handle_fd, tmp_path = tempfile.mkstemp(prefix=os.path.basename(db_path) + ".refresh-tmp.", dir=folder)
        os.close(handle_fd)
        try:
            shutil.copy2(db_path, tmp_path)
            work = sqlite3.connect(tmp_path)
            try:
                # An index built before fingerprints existed has no such table.
                work.execute("CREATE TABLE IF NOT EXISTS repo_hashes (key TEXT PRIMARY KEY, hash TEXT NOT NULL)")
                for key in removed:
                    _drop_repo(work, key)
                for key in sorted(set(added) | set(changed)):
                    _drop_repo(work, key)
                    _insert_repo(work, key, repos[key])
                    work.execute("INSERT OR REPLACE INTO repo_hashes (key, hash) VALUES (?, ?)",
                                 (key, current[key]))
                if embedder is not None:
                    vectors = {}
                    for key in to_embed:
                        vectors[key] = embedder.encode(repo_text(repos[key], key))
                    if model_changed:
                        work.execute("DELETE FROM repo_vectors")
                    write_vectors(work, vectors, embedder.describe())
                else:
                    for key in removed + sorted(set(added) | set(changed)):
                        work.execute("DELETE FROM repo_vectors WHERE key = ?", (key,))
                work.execute("DELETE FROM notes")
                work.execute("DELETE FROM items_fts WHERE kind = 'note'")
                for note_id, note in enumerate(notes, start=1):
                    work.execute("INSERT INTO notes VALUES (?, ?, ?, ?)",
                                 (note_id, note["source"], note["title"], note["text"]))
                    work.execute("INSERT INTO items_fts (kind, key, name, body) VALUES ('note', ?, ?, ?)",
                                 (note["source"], note["title"], note["text"]))
                work.execute("INSERT OR REPLACE INTO meta (name, value) VALUES ('refreshed_at', ?)",
                             (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),))
                work.execute("INSERT OR REPLACE INTO meta (name, value) VALUES ('repo_count', ?)",
                             (str(len(repos)),))
                broken = work.execute("PRAGMA integrity_check").fetchone()[0]
                if broken != "ok":
                    raise IndexToolError(f"the refreshed index did not pass its own check: {broken}")
                work.commit()
            finally:
                work.close()
            os.replace(tmp_path, db_path)
        except BaseException as error:
            try:
                os.unlink(tmp_path)
            finally:
                if isinstance(error, (IndexToolError, MeaningUnavailable, MeaningStale)):
                    raise
                raise IndexToolError(f"refresh failed, last good index kept: {error}") from error
    return {
        "added": len(added), "changed": len(changed), "removed": len(removed), "kept": kept,
        "embedded": len(to_embed), "model_changed": model_changed, "repos": len(repos),
        "notes": len(notes), "warnings": warnings, "pages_read": stats["pages_read"],
        "catalogue_entries": stats["catalogue_entries"], "catalogue_state": stats["catalogue_state"],
    }


def _has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def run_build(settings, settings_dir):
    """Rebuild everything. Returns a summary dict; never writes a partial index."""
    repos, notes, stats, warnings = collect_sources(settings, settings_dir)

    embedder = None
    if settings["meaning.enabled"]:
        # The vectors take a while and need a live service; if it is not there,
        # the build still produces a word-searchable index and says so, rather
        # than failing with nothing usable.
        try:
            warm = open_embedder(settings)
            assert warm is not None
            warm.encode("warm-up")
            embedder = warm
        except MeaningUnavailable as error:
            warnings.append(f"meaning search is on but the service is unavailable ({error});"
                            " this build has no vectors")
            embedder = None

    write_index(settings["index.db_path"], repos, notes, embedder=embedder)

    per_source = {source: sum(1 for record in repos.values() if source in record["sources"]) for source in SOURCE_ORDER}
    return {
        "repos": len(repos),
        "notes": len(notes),
        "per_source": per_source,
        "pages_read": stats["pages_read"],
        "pages_skipped": stats["pages_skipped"],
        "lists_read": stats["lists_read"],
        "state_files_read": stats["state_files_read"],
        "catalogue_entries": stats["catalogue_entries"],
        "warnings": warnings,
    }


def print_build_summary(summary, db_path, elapsed, settings):
    print(f"index built in {elapsed:.2f}s -> {db_path}")
    parts = [f"repos: {summary['repos']}"]
    if settings["index.library_dir"]:
        parts.append(f"{SOURCE_LIBRARY}: {summary['per_source'][SOURCE_LIBRARY]}")
    if settings["index.radar_lists_dir"]:
        parts.append(f"{SOURCE_RADAR_LISTS}: {summary['per_source'][SOURCE_RADAR_LISTS]}")
    if settings["index.radar_state_dir"]:
        parts.append(f"{SOURCE_RADAR_STATE}: {summary['per_source'][SOURCE_RADAR_STATE]}")
    if settings["index.catalog_path"]:
        parts.append(f"{SOURCE_CATALOG}: {summary['per_source'][SOURCE_CATALOG]}")
    parts.append(f"notes: {summary['notes']}")
    print(" | ".join(parts))
    if settings["index.library_dir"]:
        print(f"pages read: {summary['pages_read']} | pages without a GitHub repo: {summary['pages_skipped']}")
    if settings["index.radar_lists_dir"]:
        print(f"kept lists read: {summary['lists_read']} | state files read: {summary['state_files_read']}")
    if settings["index.catalog_path"]:
        print(f"catalogue entries read: {summary['catalogue_entries']}")
    if settings["index.note_paths"]:
        print(f"notes read: {summary['notes']}")
    for warning in summary["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)


# ── Search ────────────────────────────────────────────────────────────────


def run_search(db_path, query, limit):
    if not os.path.exists(db_path):
        raise IndexToolError(f"no index at {db_path}; run the build command first")
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(RANK_SQL, (fts_escape(query), limit)).fetchall()
    finally:
        conn.close()


def print_search_results(rows):
    if not rows:
        print("no matches")
        return
    for number, (kind, key, _name, snippet, _rank) in enumerate(rows, start=1):
        print(f"{number}. [{kind}] {key}: {snippet}")


# ── Idea check ────────────────────────────────────────────────────────────

# The radar's own quiet windows, in UTC minutes: a live search would compete
# with a scheduled run, so it is skipped inside them and the answer says so.
BUSY_WINDOWS = ((4 * 60 + 25, 5 * 60 + 45), (6 * 60 + 10, 6 * 60 + 45), (9 * 60 + 35, 9 * 60 + 50))
LIVE_SEARCH_CAP = 8          # the word-pair fallback's own cap
LIVE_ROWS_PER_SEARCH = 100
MAX_QUERIES = 12            # eight queries (or the older eight keywords and four phrases), deduped
# Every lane's rows go into one pool, and the pool has a ceiling the meaning pass
# can still rank inside the answer's clock.
RANK_POOL = 300
PHRASES_SYSTEM = Phrases.SYSTEM
QUIET_DAYS = 90
NOTE_KIND = "note"
REPO_KIND = "repo"


STOPWORDS = frozenset(
    "a an and are as at be been by for from has have how in into is it its of on or our "
    "that the their them then there these they this to use used using was we were what when "
    "where which who why will with your you".split())


def scoped_terms(queries, count, max_stars, months, now):
    """The first ``count`` terms again, each limited to small repos pushed within ``months``.

    GitHub ranks a plain best-match search so that a two-star repo that is exactly the idea
    sits below a hundred popular repos sharing its words; the same words with
    ``stars:0..N pushed:>DATE`` bring that population to the top. The date is a window back
    from today, never a fixed day, so the search does not age.
    """
    if count <= 0 or not queries:
        return []
    since = (now - timedelta(days=round(30.44 * max(1, months)))).strftime("%Y-%m-%d")
    return [f"{term} stars:0..{max(0, max_stars)} pushed:>{since}" for term in list(queries)[:count]]


def deterministic_phrases(idea, cap=LIVE_SEARCH_CAP):
    """Short phrases from the idea's own words, when no model will make them.

    Neighbouring content words two at a time, in the order they were written,
    with the plain connectors dropped. Nothing clever: the point is to send
    GitHub words rather than a sentence, and to say that this is what happened.
    """
    words = [word.lower() for word in re.findall(r"[A-Za-z0-9-]+", idea)]
    content = [word for word in words if len(word) > 2 and word not in STOPWORDS]
    phrases = []
    for first, second in zip(content, content[1:]):
        phrase = f"{first} {second}"
        if phrase not in phrases:
            phrases.append(phrase)
        if len(phrases) == cap:
            break
    if not phrases and content:
        phrases = [content[0]]
    return phrases


def busy_window(now):
    """(start, end) of the quiet window ``now`` falls in, or None."""
    minutes = now.hour * 60 + now.minute
    for start, end in BUSY_WINDOWS:
        if start <= minutes < end:
            day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            return (day + timedelta(minutes=start), day + timedelta(minutes=end))
    return None


def live_queries(idea, cap=LIVE_SEARCH_CAP):
    """The searches a check may make: quoted parts, else comma parts, else the idea."""
    raw = (idea or "").strip()
    quoted = re.findall(r"\"([^\"]+)\"|\u201c([^\u201d]+)\u201d", raw)
    if quoted:
        parts = [a or b for a, b in quoted]
    elif "," in raw:
        parts = raw.split(",")
    else:
        parts = [raw]
    queries = []
    for part in parts:
        query = " ".join(part.split())
        if query and query not in queries:
            queries.append(query)
    return queries[:cap]


def _parse_instant(text):
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _labeller(token):
    """The row check for one run, bounded by the clock when the checker takes a timeout."""
    def check(name, at, timeout=None):
        if timeout is not None and takes_timeout(label_one):
            return label_one(name, at, token, timeout=timeout)
        return label_one(name, at, token)
    return check


def label_one(full_name, now, token, fetch=None, timeout=None):
    """One core call: what this repo is doing now. Never guesses 'active'."""
    fetch = fetch or _fetch_repo
    answer = (fetch(full_name, token, timeout=timeout) if timeout is not None
              else fetch(full_name, token))
    if answer.get("state") in ("gone", "unchecked"):
        return answer
    # A repo that has moved is judged on the repo it is now: the same answer
    # says whether the new name is archived, quiet or active. The old name is
    # detail, never the state - otherwise every rename looks like a death.
    moved = answer.get("full_name") or ""
    renamed = ""
    if moved and moved.lower() != full_name.lower():
        renamed = f"renamed from {full_name} to {moved}"
    if answer.get("archived"):
        return {"state": "archived", "detail": renamed or "archived on GitHub"}
    pushed = _parse_instant(answer.get("pushed_at"))
    if pushed is None:
        return {"state": "unchecked", "detail": renamed or "no push date in the answer"}
    days = (now - pushed).days
    state = f"quiet {days} days" if days >= QUIET_DAYS else "active"
    return {"state": state,
            "detail": "; ".join(part for part in (renamed, f"last push {pushed.date().isoformat()}") if part)}


def _fetch_repo(full_name, token, timeout=10):
    url = f"https://api.github.com/repos/{full_name}"
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "GitRadar/1.0"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            payload = json.loads(answer.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code in (404, 451):
            return {"state": "gone", "detail": f"GitHub says {error.code}"}
        return {"state": "unchecked", "detail": f"GitHub says {error.code}"}
    except Exception as error:  # a lookup that did not happen is not a live repo
        return {"state": "unchecked", "detail": type(error).__name__}
    if not isinstance(payload, dict):
        return {"state": "unchecked", "detail": "the answer was not an object"}
    payload["state"] = "ok"
    return payload


def search_token(settings):
    """The search-only token the settings name, read from the environment.

    The settings carry the variable's NAME. The value is read here and sent on
    repository searches and nothing else, so a token that can only search is
    all this needs - and it is never written back or printed.
    """
    name = (settings.get("github.search_token_env") or "").strip()
    return (os.environ.get(name) or "").strip() or None if name else None


def github_rows(items):
    """Search results as the answer's rows: name, description, topics, stars."""
    rows, seen = [], set()
    for item in items or []:
        name = item.get("full_name") or item.get("fullName") or ""
        if name and name.lower() not in seen:
            seen.add(name.lower())
            rows.append({"full_name": name, "description": item.get("description") or "",
                         "topics": " ".join(item.get("topics") or []),
                         "sources": "live search",
                         "stars": item.get("stargazers_count")})
    return rows


SEARCH_WORKERS = 8          # searches in flight at once; a setting, not a constant
SEARCH_CALL_CAP = 30.0      # one call may not hold the pool longer than this


def run_searches(searcher, queries, workers, stopwatch, deadline, cap=SEARCH_CALL_CAP,
                 floor=0.5):
    """Ask the searches at the same time: (results, skipped), in the order asked.

    One search costs about four seconds, none of it ours to shorten, so asking them
    one after another spends the minute on eight of them. The pool asks ``workers`` at
    a time; the answers are collected in the order the terms were written, because the
    votes must read the same whether the fastest call was the first or the last.

    ``deadline`` is the seconds left, not a moment on the clock. A call gets only what
    is left of it as its own timeout, so a search that never answers cannot hold the
    answer past the wall; a term that cannot start before the wall is not sent at all
    and is counted as skipped.
    """
    results, skipped = [], 0
    opened = stopwatch()

    def one(query):
        left = deadline - (stopwatch() - opened)
        if left <= floor:
            return query, [], {"state": "stopped", "detail": "the search window closed"}
        give = max(floor, min(cap, left - 0.1))
        takes = "timeout" in inspect.signature(searcher).parameters
        rows, outcome = searcher(query, timeout=give) if takes else searcher(query)
        return query, rows or [], outcome

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = [pool.submit(one, query) for query in queries]
        for future in futures:
            try:
                results.append(future.result())
            except Exception as error:                       # a searcher that raised
                results.append(("", [], {"state": "failed",
                                         "detail": type(error).__name__}))
    skipped = sum(1 for _, _, outcome in results if outcome.get("state") == "stopped")
    return results, skipped


def read_limit(headers):
    """What GitHub says is left: {remaining: int|None, reset: epoch seconds|None}.

    Every reply carries it, refusals too - which is the point, since the reply that
    says "no" is the one that knows how long the answer's searches must go without.
    """
    def one(name, cast):
        try:
            value = headers.get(name) if headers is not None else None
            return cast(value) if value is not None else None
        except (AttributeError, TypeError, ValueError):
            return None
    return {"remaining": one("X-RateLimit-Remaining", int),
            "reset": one("X-RateLimit-Reset", float)}


def search_github(radar, query, per_page=LIVE_ROWS_PER_SEARCH, token=None,
                  timeout=30):
    """One plain GitHub search for an idea: (rows, outcome).

    The radar's own github_search appends its discovery window (pushed since
    last week, created in the last 90 days). What "already exists" means is the
    opposite - most of it is older than that - so this asks the same API
    without a date filter and returns what happened, not only its results.

    Best match, not most stars: a star sort hands back the popular repos that
    share the words, and the small or new repo that is the actual answer never
    gets read. No field qualifier either: GitHub searches names and descriptions
    by default, which is what a person sees, and the READMEs were measured to be
    mostly noise at twenty times the volume.
    """
    params = urllib.parse.urlencode({"q": query, "per_page": per_page})
    request = urllib.request.Request(f"https://api.github.com/search/repositories?{params}",
                                     headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "GitRadar/1.0"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            payload = json.loads(answer.read().decode("utf-8"))
            limit = read_limit(getattr(answer, "headers", None))
    except urllib.error.HTTPError as error:
        limit = read_limit(getattr(error, "headers", None))
        if error.code in (403, 429):
            # Reuse the radar's own reading of a refusal: a 403 that says it is
            # a limit is a rate limit; any other refusal is not.
            why = radar._refusal_outcome(error)
            return [], {"state": "refused", "detail": f"HTTP {error.code}: {why}", **limit}
        return [], {"state": "failed", "detail": f"HTTP {error.code}: {error.reason}", **limit}
    except Exception as error:
        return [], {"state": "failed", "detail": type(error).__name__}
    if not isinstance(payload, dict):
        return [], {"state": "failed", "detail": "the answer was not an object", **limit}
    return github_rows(payload.get("items")), {"state": "ok", "detail": "", **limit}


class Search:
    """The searches of one answer: a hundred rows a call, as many at once as allowed.

    GitHub allows thirty search calls a minute to a token and ten to anyone else, so
    the answer's searches are asked together rather than queued: the limit is counted
    from the reply's own headers (see ``plan``), not enforced by sleeping between
    calls, which would spend the minute on the queue rather than on the work.
    """

    def __init__(self, radar, token=None, per_page=LIVE_ROWS_PER_SEARCH,
                 clock=time.monotonic, sleep=time.sleep, deadline=None):
        self.radar, self.token, self.per_page = radar, token, per_page
        self.clock, self.sleep, self.deadline = clock, sleep, deadline
        self.made = 0
        self.remaining = None       # what GitHub said was left, from its last reply
        self.reset = None           # when that number goes back up
        self.dropped = ""           # why some of the planned searches were not sent
        self._lock = threading.Lock()

    @property
    def reduced(self):
        return not self.token

    def plan(self, queries):
        """The terms that may be sent, and the reason if the limit cuts them short.

        The count comes from GitHub's own reply, so a limit with five left is five
        searches and a sentence saying so, not sixteen calls of which eleven are
        refused. Nothing is waited for: a reset an hour away cannot be spent inside a
        minute, and sleeping for it would be the answer breaking its own promise.
        """
        queries = list(queries)
        if self.remaining is None or self.remaining >= len(queries):
            return queries, ""
        allowed = max(0, int(self.remaining))
        self.dropped = (f"the rate limit had {allowed} of {len(queries)} repository "
                        "searches left")
        return queries[:allowed], self.dropped

    def lane(self):
        """The lane this session's searches can honestly claim."""
        if self.dropped:
            return {"state": "reduced", "detail": f"{self.dropped}; {self.made} searches made"}
        if self.token:
            return {"state": "ok", "detail": f"{self.made} searches, thirty a minute"}
        return {"state": "reduced",
                "detail": "no search token (set GITRADAR_GITHUB_TOKEN); anonymous search, "
                          f"10 calls a minute, {self.made} searches made"}

    def __call__(self, query, timeout=None):
        if self.deadline is not None and self.clock() >= self.deadline():
            return [], {"state": "stopped", "detail": "the search window closed"}
        with self._lock:
            if self.remaining is not None and self.remaining <= 0:
                return [], {"state": "stopped", "detail": "the rate limit had none left"}
            if self.remaining is not None:
                self.remaining -= 1
        self.made += 1
        rows, outcome = search_github(self.radar, query, per_page=self.per_page,
                                      token=self.token, timeout=timeout or 30)
        with self._lock:
            if outcome.get("remaining") is not None:
                self.remaining = outcome["remaining"]
            if outcome.get("reset") is not None:
                self.reset = outcome["reset"]
        return rows, outcome


def summarise_web(outcomes):
    """One line for the web lane: ok, partial, refused, failed or unavailable."""
    if not outcomes:
        return "unavailable", "no web search was made"
    states = [outcome.get("state", "failed") for outcome in outcomes]
    reasons = [outcome.get("detail", "") for outcome in outcomes if outcome.get("detail")]
    for state in ("unavailable", "refused", "failed"):
        if state in states:
            count = states.count(state)
            return state, f"{count} of {len(states)} web searches {state}" + \
                (f" ({'; '.join(sorted(set(reasons))[:3])})" if reasons else "")
    if "ok" in states and states.count("ok") != len(states):
        return "partial", f"{states.count('ok')} of {len(states)} web searches answered"
    return "ok", f"{len(states)} web searches answered"


def summarise_live(outcomes):
    """(state, detail) for the live half: ok, reduced, partial, refused or failed.

    An outage is not evidence for a gap, so nothing here may read as ok unless
    every search that was made came back with a real answer. A search that was
    never made because the window closed is a limit of the answer, not a refusal.
    """
    if not outcomes:
        return "ok", ""
    closed = [outcome for outcome in outcomes if outcome["state"] == "stopped"]
    if closed and len(closed) == len(outcomes):
        return "reduced", f"the search window closed before any of {len(outcomes)} searches"
    bad = [outcome for outcome in outcomes if outcome["state"] not in ("ok", "stopped")]
    if not bad:
        return "ok", ""
    counts = {}
    for outcome in bad:
        counts[outcome["state"]] = counts.get(outcome["state"], 0) + 1
    tally = ", ".join(f"{count} {state}" for state, count in sorted(counts.items()))
    why = "; ".join(outcome["detail"] for outcome in bad if outcome.get("detail"))
    if len(bad) < len(outcomes) or counts.get("partial"):
        # A phrase is two search shapes, so one of them answering is still a
        # partial answer for that phrase - and the phrase's own summary says so.
        return "partial", f"{len(outcomes) - len(bad)} of {len(outcomes)} searches answered; {tally}: {why}"
    state = "refused" if counts.get("refused", 0) == len(bad) else "failed"
    return state, f"{tally}: {why}"


def lane_state(state, rows):
    """A lane that answered and added nothing is empty, not ok - and not reduced either."""
    if state in ("ok", "reduced") and not rows:
        return "empty"
    return state


def assemble(idea, repos, notes, labels, searched, live_state, live_detail="",
             meaning=None, phrases=None, phrase_method="sentence", budget=None, ranking=None,
             phrases_lane=None, meaning_keys=None, web=None, registries=None, judge=None):
    """The four parts, every row linked to its source."""
    meaning = dict(meaning or {"state": "off", "detail": ""})
    if meaning_keys is not None and meaning["state"] == "ok":
        # Rows in the answer that the meaning half found and the words did not:
        # the pool it searched is not the answer, so counting the pool would read
        # as a hundred rows added when the reader sees twenty.
        added = len({row["full_name"].lower() for row in repos} & set(meaning_keys))
        meaning["rows"] = added
        meaning["detail"] = f"{added} rows from meaning alone"
    exists, dead, unchecked, ours = [], [], [], []
    for repo in repos:
        name = repo["full_name"]
        label = labels.get(name) or {"state": "unchecked", "detail": "not looked up"}
        row = {
            "full_name": name,
            "link": f"https://github.com/{name}",
            "description": repo.get("description") or "",
            "sources": repo.get("sources") or "",
            "stars": repo.get("stars"),
            "state": label["state"],
            "detail": label.get("detail", ""),
        }
        if label["state"] == "active":
            exists.append(row)
        elif label["state"] == "unchecked":
            # Not looked at is not the same as gone: it earns its own list and
            # stays out of both counts.
            unchecked.append(row)
        else:
            dead.append(row)
        if "library" in row["sources"]:
            ours.append({"full_name": name, "link": row["link"], "sources": row["sources"]})
    note_rows = [{"kind": note.get("kind", "note"), "key": note.get("key", ""),
                  "name": note.get("name", "")} for note in notes]
    return {
        "idea": idea,
        "live": {"state": live_state, "detail": live_detail,
                 "phrases": list(phrases or []), "phrase_method": phrase_method},
        "meaning": dict(meaning or {"state": "off", "detail": ""}),
        "budget": dict(budget or {"seconds": int(ANSWER_SECONDS), "elapsed": 0.0,
                                  "searches_cut_short": 0, "rows_left_unchecked": 0}),
        "ranking": dict(ranking or {"state": "off", "detail": "", "candidates": 0, "lifted": 0}),
        "lanes": [
            {"lane": "index", "state": "ok" if searched.get("index") else "empty",
             "detail": f"{searched.get('index', 0)} rows from the index",
             "searches": 0, "rows": searched.get("index", 0)},
            {"lane": "meaning",
             "state": lane_state((meaning or {"state": "off"})["state"], (meaning or {}).get("rows", 0)),
             "detail": (meaning or {}).get("detail") or "",
             "searches": (meaning or {}).get("searches", 0), "rows": (meaning or {}).get("rows", 0)},
            {"lane": "ranking", "state": lane_state((ranking or {"state": "off"})["state"],
                                                    (ranking or {}).get("lifted", 0)),
             "detail": (ranking or {}).get("detail") or (
                 f"{len(repos)} rows ranked on meaning" if (ranking or {}).get("state") == "ok" else ""),
             "searches": (ranking or {}).get("candidates", 0),
             "rows": (ranking or {}).get("lifted", 0)},
            {"lane": "phrases", "state": (phrases_lane or {"state": "off"})["state"],
             "detail": (phrases_lane or {}).get("detail") or "",
             "searches": 0, "rows": (phrases_lane or {}).get("rows", 0)},
            {"lane": "github", "state": lane_state(live_state, searched.get("live", 0)),
             "detail": live_detail, "searches": searched.get("live_searches", 0),
             "rows": searched.get("live", 0)},
            {"lane": "web", "state": lane_state((web or {}).get("state", "off"), (web or {}).get("rows", 0)),
             "detail": (web or {}).get("detail") or "",
             "searches": (web or {}).get("searches", 0), "rows": (web or {}).get("rows", 0)},
            {"lane": "registries",
             "state": lane_state((registries or {}).get("state", "off"), (registries or {}).get("rows", 0)),
             "detail": (registries or {}).get("detail") or "",
             "searches": (registries or {}).get("searches", 0),
             "rows": (registries or {}).get("rows", 0)},
            {"lane": "judge",
             "state": lane_state((judge or {}).get("state", "off"), (judge or {}).get("judged", 0)),
             "detail": (judge or {}).get("detail") or "",
             "searches": (judge or {}).get("asked", 0), "rows": (judge or {}).get("judged", 0)},
        ],
        **({"web": dict(web)} if web is not None else {}),
        "parts": {
            "exists": exists,
            "dead": dead,
            "unchecked": unchecked,
            "already_ours": {"repos": ours, "notes": note_rows},
            "gap": {"searched": searched, "live_search": live_state,
                    "detail": live_detail,
                    "found": {"exists": len(exists), "dead": len(dead),
                              "unchecked": len(unchecked)}},
        },
    }


def _sources_with(row, extra):
    """A row's sources plus one more, never the same one twice."""
    parts = [part for part in (row.get("sources") or "").split("; ") if part]
    if extra not in parts:
        parts.append(extra)
    return "; ".join(parts)


# Lanes that name themselves on their rows; anything else found live is "live search".
SIDE_SOURCES = ("web search", *REGISTRIES.LABELS.values())


def merge_live(index_rows, live_rows, lookup=None):
    """Index rows plus live rows, one row per repo, keyed the way the index keys.

    The index's key is the recorder's lower-case identity, so a live hit that is
    already held is the same repo, not a second one: it keeps the index's
    description and stars, gains "live search" beside its sources, and is looked
    up once. A live hit we hold but the index's own search missed is still ours.
    """
    merged, seen = [], {}
    for row in index_rows:
        key = row["full_name"].lower()
        seen[key] = row
        merged.append(row)
    for row in live_rows:
        key = row["full_name"].lower()
        held = seen.get(key) or (lookup(key) if lookup else None)
        own = (row.get("sources") or "").split("; ")[0]
        source = own if own in SIDE_SOURCES else "live search"
        if key in seen:
            seen[key]["sources"] = _sources_with(seen[key], source)
            continue
        if held:
            row = {"full_name": held["full_name"], "description": held.get("description") or "",
                   "stars": held.get("stars"), "sources": held.get("sources") or ""}
        row["sources"] = _sources_with(row, source)
        seen[key] = row
        merged.append(row)
    return merged


# One minute is the bar; these are the latest moments a slow thing may start, so that
# the worst case - every call hanging to its own timeout - still lands inside it.
# Searches go first and go together, so they cost about what the slowest single call
# costs rather than the sum of them; the web lane comes next, the twenty checks last.
# A row that cannot be checked in time is reported unchecked rather than guessed.
ANSWER_SECONDS = 55.0
WEB_SECONDS = 8.0
REGISTRY_DEADLINE = 40.0   # the registries are asked beside the GitHub searches, not after
SEARCH_DEADLINE = 44.0
WEB_DEADLINE = 44.0
LOOKUP_DEADLINE = 54.0     # the searches finish in about ten seconds; the checks get the rest
RANK_DEADLINE = 50.0
JUDGE_DEADLINE = 46.0      # the judge must leave the shown rows' checks their eight seconds
LOOKUP_SECONDS = 2.0        # a lookup that cannot finish inside the deadline must not start

# The measured ranking: what the idea means decides, what the searches agree on
# breaks the near-ties. Equal weights would let a popular-but-irrelevant repo tie
# with the right one and win on its vote position.
MEANING_WEIGHT = 0.7
VOTES_WEIGHT = 0.3


def takes_timeout(callable_):
    """Whether a searcher accepts a timeout: the built-in ones do, a test's may not."""
    try:
        return "timeout" in inspect.signature(callable_).parameters
    except (TypeError, ValueError):
        return False


def vote_order(rank_lists, limit):
    """The pool's order from the searches' own lists: best place first.

    A repo that one narrow search puts first is an answer; a repo that sixteen
    broad searches put eightieth is not. Summing the reciprocal ranks - the usual
    fusion - rewards being mentioned a lot, so a broad term that appears in every
    list outranks the narrow term that actually found the thing. The best place a
    repo reached leads; how many lists mentioned it only breaks the ties.
    """
    best, mentioned = {}, {}
    for keys in rank_lists:
        for place, key in enumerate(keys):
            best[key] = min(best.get(key, len(keys) + 1), place)
            mentioned[key] = mentioned.get(key, 0.0) + 1.0 / (60 + place)
    return sorted(best, key=lambda key: (-(1.0 / (60 + best[key]) + 0.1 * mentioned[key]),
                                        key))[:limit]


class RankingRanOut(Exception):
    """The ranking window closed with rows still to embed."""


def _left(deadline, spent):
    """The seconds a call may take: what is left of its window, never less than half."""
    return max(0.5, deadline - spent())


def _within(call, text, timeout):
    """Ask a caller for its answer, giving it the time left if it takes one.

    Every outbound call is bounded by the answer's clock; an object that does not take
    a timeout is somebody's stand-in (the tests' fakes), not the socket.
    """
    return call(text, timeout=timeout) if takes_timeout(call) else call(text)


def _scaled(values):
    """A list of numbers as 0 to 1 across the list; all equal reads as zero."""
    low, high = min(values), max(values)
    if high <= low:
        return [0.0 for _ in values]
    return [(value - low) / (high - low) for value in values]


def run_idea_check(idea, now, wait, index_rows, note_rows, searcher, labeller, sleeper=None,
                   lookup=None, clock=None, meaning=None, phrases=None, queries=None,
                   phrases_lane=None, meaning_keys=None,
                   phrase_method="sentence", limit=None, embedder=None, pool=RANK_POOL,
                   web_searcher=None, web_queries=None, web_max=5,
                   stopwatch=None, workers=SEARCH_WORKERS,
                   registry_searcher=None, registry_max=16, registry_workers=4,
                   registry_sources=(), judge=None, judge_top=80, opened=None,
                   scoped_searches=0, scoped_max_stars=200, scoped_months=18):
    """Search the index and, when the clock allows, GitHub; label every row.

    Durations are wall time (``stopwatch``, monotonic seconds), not dates: the answer
    promises a minute of waiting, and a date that a busy-window sleep moves forwards
    is not the same thing as a second spent.
    """
    sleeper = sleeper or time.sleep
    stopwatch = stopwatch or time.monotonic
    # Every deadline counts from when the command started, not from when this function was
    # reached: the index read and the phrase model come first, and their seconds are part of
    # the same minute. ``opened`` is that moment on the same stopwatch.
    opened = stopwatch() if opened is None else opened

    def spent():
        return max(0.0, stopwatch() - opened)
    phases = {}
    live_state, live_detail, live_rows, live_lists = "ok", "", [], []
    live_searches = 0
    window = busy_window(now)
    queries = list(queries) if queries else live_queries(idea)
    cut_short = 0
    if window is not None:
        if not wait:
            live_state = "skipped"
            live_detail = (f"busy window {window[0].strftime('%H:%M')}-{window[1].strftime('%H:%M')} UTC;"
                           " no live search was made")
        else:
            waited = max(1, int((window[1] - now).total_seconds()))
            sleeper(waited)
            # The labels must be judged at the time the search runs, not at the
            # time the command was typed, or a repo pushed during the wait is
            # measured against a clock that stopped.
            now = clock() if clock else now + timedelta(seconds=waited)
    # The registries are other services, so they are asked at the same time as the
    # GitHub searches rather than after them: their seconds then cost the answer
    # nothing it was not already spending. They are joined after the web lane.
    registry_job, registry_pool, registry_started = None, None, spent()
    if registry_searcher is not None:
        registry_pool = ThreadPoolExecutor(max_workers=1)
        registry_job = registry_pool.submit(
            run_searches, registry_searcher, queries[:max(0, int(registry_max))],
            registry_workers, stopwatch, REGISTRY_DEADLINE - registry_started)
    if live_state == "ok":
        # All of the terms at once. Sixteen searches at four seconds each are eight
        # rounds of waiting one after another and two rounds eight at a time, and the
        # minute only holds the second. Each call is given what is left of the search
        # window as its own timeout, so one that never answers cannot hold the answer.
        search_started = spent()
        # The plain terms first, then the first few again scoped to small recent repos;
        # only GitHub sees the scoped ones - the other lanes cannot read its qualifiers.
        planned = queries + scoped_terms(queries, scoped_searches, scoped_max_stars,
                                         scoped_months, now)
        plan = getattr(searcher, "plan", None)
        if callable(plan):
            planned, _ = plan(planned)
        results, cut_short = run_searches(searcher, planned, workers, stopwatch,
                                          SEARCH_DEADLINE - search_started)
        outcomes = [outcome for _, _, outcome in results]
        for _, rows, _ in results:
            live_rows.extend(rows)
            live_lists.append([row["full_name"].lower() for row in rows])
        live_searches = len(outcomes) - cut_short
        phases["searches"] = round(spent() - search_started, 1)
        live_state, live_detail = summarise_live(outcomes)
        if cut_short:
            live_detail = (live_detail + "; " if live_detail else "") + (
                f"stopped after {live_searches} of {len(planned)} searches to stay inside"
                f" the {int(ANSWER_SECONDS)}-second time budget")
            if live_state == "ok":
                live_state = "partial"
        lane_of = getattr(searcher, "lane", None)
        if callable(lane_of) and live_state == "ok":
            # What the credential bought: a token session reads ok, an anonymous
            # one reads reduced with its reason, never ok. Counted after the
            # searches, so the lane names how many were actually made.
            live_state, live_detail = lane_of()["state"], lane_of()["detail"]
    web = None
    if web_searcher is not None:
        web_outcomes, web_rows, web_searches, web_cut = [], [], 0, False
        web_time_out = takes_timeout(web_searcher)
        web_started = spent()
        for query in (web_queries or queries)[:web_max]:
            if spent() - web_started > WEB_SECONDS or spent() > WEB_DEADLINE:
                web_cut = True
                break
            left = max(1.0, min(WEB_SECONDS, WEB_DEADLINE - spent()))
            rows, outcome = (web_searcher(query, timeout=left) if web_time_out
                             else web_searcher(query))
            web_outcomes.append(outcome)
            web_rows.extend(rows or [])
            web_searches += 1
        phases["web"] = round(spent() - web_started, 1)
        web_state, web_detail = summarise_web(web_outcomes)
        if web_cut:
            web_detail = (web_detail + "; " if web_detail else "") + "stopped early on the time budget"
            if web_state == "ok":
                web_state = "partial"
        web = {"state": web_state, "detail": web_detail, "searches": web_searches,
               "rows": len(web_rows)}
        if web_rows:
            live_lists.append([row["full_name"].lower() for row in web_rows])
        live_rows.extend(web_rows)
    registries = None
    if registry_job is not None:
        try:
            registry_results, _ = registry_job.result()
        finally:
            if registry_pool is not None:
                registry_pool.shutdown(wait=False)
        registry_outcomes = [outcome for _, _, outcome in registry_results]
        registry_rows = []
        for _, rows, _ in registry_results:
            # Each service's list votes on its own: three services agreeing on a repo
            # is three votes, not one list that happens to be long.
            for label in dict.fromkeys(row["sources"] for row in rows):
                own = [row for row in rows if row["sources"] == label]
                live_lists.append([row["full_name"].lower() for row in own])
            registry_rows.extend(rows)
        phases["registries"] = round(spent() - registry_started, 1)
        state, detail = REGISTRIES.summarise(registry_outcomes, list(registry_sources))
        asked = sum(1 for outcome in registry_outcomes
                    for own in (outcome.get("sources") or {}).values()
                    if own.get("state") != "stopped")
        registries = {"state": state, "detail": detail, "searches": asked,
                      "rows": len({row["full_name"] for row in registry_rows})}
        live_rows.extend(registry_rows)
    # Every list votes. Each search's own order is one, and the index's own
    # candidates are another, so a repo three searches agree on beats one that only
    # one of them found. The pool is the union of all of them, three hundred rows at
    # most: the index's hundred no longer own it, which is what the last exam found.
    rank_started = spent()
    merged = merge_live(index_rows, live_rows, lookup)
    by_key = {row["full_name"].lower(): row for row in merged}
    vote_lists = [[row["full_name"].lower() for row in index_rows]] + live_lists
    vote_keys = vote_order([keys for keys in vote_lists if keys], pool)
    candidates = [by_key[key] for key in vote_keys if key in by_key][:pool]
    # Then meaning: the top of the pool is embedded as name, description and topics
    # together, and its order is fused with the votes. Neither order can bury the
    # other, and a repo whose description is vague but whose topics are the thing
    # itself is judged on both.
    if embedder is not None and candidates and spent() < RANK_DEADLINE:
        try:
            # Each socket call is given what is left of the ranking window, so a slow
            # service costs the ranking lane and not the answer's minute.
            idea_vector = _within(embedder.encode_query, idea, _left(RANK_DEADLINE, spent))
            vectors = []
            for row in candidates:
                if spent() >= RANK_DEADLINE:
                    raise RankingRanOut()
                vectors.append(_within(embedder.encode, rank_text(row),
                                       _left(RANK_DEADLINE, spent)))
        except RankingRanOut:
            ranking = {"state": "unavailable",
                       "detail": "no time left to finish ranking on meaning",
                       "candidates": len(candidates), "lifted": 0}
            merged = candidates + [row for row in merged
                                   if row["full_name"].lower() not in set(vote_keys)]
            phases["ranking"] = round(spent() - rank_started, 1)
            candidates = []
        except MeaningUnavailable as error:
            ranking = {"state": "unavailable", "detail": f"ranking unavailable: {error}",
                       "candidates": len(candidates), "lifted": 0}
        except MeaningStale as error:
            ranking = {"state": "stale", "detail": f"{error}; rebuild the index",
                       "candidates": len(candidates), "lifted": 0}
        else:
            scores = [cosine(idea_vector, vector) for vector in vectors]
            meaning_keys = [candidates[place]["full_name"].lower() for place in
                            sorted(range(len(candidates)),
                                   key=lambda place: (-scores[place], place))]
            voted = {key: place for place, key in enumerate(vote_keys)}
            lifted = sum(1 for place, key in enumerate(meaning_keys)
                         if voted.get(key, len(voted)) > place)
            # Meaning leads, the votes decide the near-ties: the measurement had
            # meaning ranking right on everything it was shown, and the votes are
            # what several searches agreeing is worth. A plain reciprocal-rank
            # fusion of two full orders cannot reorder them at all - any swap scores
            # the same - so the two are weighted, not fused blindly.
            keys = [row["full_name"].lower() for row in candidates]
            by_meaning = _scaled(scores)
            by_votes = _scaled([1.0 / (60 + rank) for rank in range(len(keys))])
            combined = {key: MEANING_WEIGHT * by_meaning[place] + VOTES_WEIGHT * by_votes[place]
                        for place, key in enumerate(keys)}
            order = sorted(combined, key=lambda key: (-combined[key], voted.get(key, 0)))
            merged = [by_key[key] for key in order if key in by_key] + \
                     [row for row in merged if row["full_name"].lower() not in set(order)]
            ranking = {"state": "ok", "detail": "", "candidates": len(candidates),
                       "lifted": lifted}
    elif embedder is not None and candidates:
        ranking = {"state": "unavailable", "detail": "no time left to rank on meaning",
                   "candidates": len(candidates), "lifted": 0}
        merged = candidates + [row for row in merged
                               if row["full_name"].lower() not in set(vote_keys)]
    else:
        merged = candidates + [row for row in merged
                               if row["full_name"].lower() not in set(vote_keys)]
        ranking = {"state": "off", "detail": "", "candidates": len(candidates), "lifted": 0}
    phases["ranking"] = round(spent() - rank_started, 1)
    judged = None
    if judge is not None:
        # The judge reorders only the top of the ranked list, inside what is left of its
        # window; rows below the top keep their place, and a row it could not answer sits
        # in the middle rather than being buried or lifted on no evidence.
        judge_started = spent()
        head = merged[:max(0, int(judge_top))]
        left = JUDGE_DEADLINE - spent()
        if left > 1.0 and head:
            scores, judged = judge.judge(idea, head, left, stopwatch=stopwatch)
            if scores:
                merged = JUDGE.reorder(head, scores) + merged[len(head):]
        else:
            judged = {"state": "skipped", "detail": "no time left to judge the top rows",
                      "judged": 0, "asked": 0}
        phases["judge"] = round(spent() - judge_started, 1)
    if limit:
        # The answer is -n rows, and only those rows are worth a core call: a
        # check that looks up fifty repos to show ten is both slower than the
        # bar and an API question nobody reads.
        merged = merged[:limit]
    lookups_started = spent()
    labels, late = {}, 0
    # The shown rows, not every row the searches returned: a check on a row nobody
    # sees spends the window the shown ones need.
    for row in merged[:limit]:
        if spent() >= LOOKUP_DEADLINE - LOOKUP_SECONDS:
            # No time left: say so, rather than guess or spend more.
            labels[row["full_name"]] = {"state": "unchecked",
                                        "detail": "no time left to check this one"}
            late += 1
        elif takes_timeout(labeller):
            labels[row["full_name"]] = labeller(row["full_name"], now,
                                                timeout=_left(LOOKUP_DEADLINE, spent))
        else:
            labels[row["full_name"]] = labeller(row["full_name"], now)
    phases["lookups"] = round(spent() - lookups_started, 1)
    budget = {"seconds": int(ANSWER_SECONDS), "elapsed": round(spent(), 1),
              "phases": phases,
              "searches_cut_short": cut_short, "rows_left_unchecked": late,
              "search_deadline": int(SEARCH_DEADLINE), "lookup_deadline": int(LOOKUP_DEADLINE)}
    return assemble(idea, merged, note_rows, labels,
                    {"index": len(index_rows), "live": len(live_rows),
                     "live_searches": live_searches}, live_state, live_detail,
                    meaning=meaning, phrases=queries, phrase_method=phrase_method,
                    phrases_lane=phrases_lane, meaning_keys=meaning_keys,
                    budget=budget, ranking=ranking, web=web, registries=registries,
                    judge=judged)


def render_json(answer):
    return json.dumps(answer, indent=2, sort_keys=True)


def _row_line(row):
    text = f"- [{row['full_name']}]({row['link']}) - {row['state']}"
    if row.get("description"):
        text += f" - {row['description']}"
    return text


def render_markdown(answer):
    parts = answer["parts"]
    lines = [f"# Idea check: {answer['idea']}", ""]

    def section(title, rows, empty="nothing"):
        lines.append(f"## {title}")
        lines.extend([_row_line(row) for row in rows] or [f"- {empty}"])
        lines.append("")

    section("Exists", parts["exists"], "no live repo already does this")
    section("Dead", parts["dead"], "no dead repo found")
    section("Not checked", parts["unchecked"], "every repo was looked at")
    ours = parts["already_ours"]
    lines.append("## Already ours")
    lines.extend([f"- [{row['full_name']}]({row['link']}) - library page" for row in ours["repos"]]
                 or ["- no library page covers this"])
    lines.extend([f"- note: {note['name'] or note['key']}" for note in ours["notes"]]
                 or ["- no idea note covers this"])
    lines.append("")
    gap = parts["gap"]
    lines.append("## Evidence for the gap")
    lines.append("## Lanes")
    for lane in answer.get("lanes") or []:
        detail = lane.get("detail") or ""
        if lane["lane"] == "meaning" and lane["state"] == "unavailable":
            lines.append("- meaning: meaning search unavailable" + (f" ({detail})" if detail else ""))
        elif lane["lane"] == "ranking" and lane["state"] == "unavailable":
            lines.append("- ranking: meaning ranking unavailable" + (f" ({detail})" if detail else ""))
        else:
            counts = ""
            if lane.get("searches") or lane.get("rows"):
                counts = f" - {lane.get('searches', 0)} searches, {lane.get('rows', 0)} rows"
            lines.append(f"- {lane['lane']}: {lane['state']}" + (f" ({detail})" if detail else "") + counts)
    lines.append(f"- index rows searched: {gap['searched']['index']}")
    live = answer.get("live") or {}
    if live.get("phrase_method") in ("model", "words"):
        label = "model" if live["phrase_method"] == "model" else "own words (no model answer)"
        lines.append(f"- live phrases ({label}): " + "; ".join(live.get("phrases") or []) )

    if gap.get("detail"):
        lines.append(f"  - {gap['detail']}")
    lines.append(f"- live rows found: {gap['searched']['live']}")
    lines.append(f"- found: exists {gap['found']['exists']}, dead {gap['found']['dead']},"
                 f" not checked {gap['found']['unchecked']}")
    lines.append("")
    return "\n".join(lines)


# ── Command line ──────────────────────────────────────────────────────────


# The three words a person types, and the recorder's own states they mean.
# Everything else about a mark - one event per (finding, state), the count, the
# timestamps, the file - is the existing recorder's, not a second store.
MARK_TO_STATE = {"useful": "useful", "not-useful": "irrelevant", "tried": "tried"}
MARK_WORDS = ", ".join(MARK_TO_STATE)
MARK_STATES = ("useful", "irrelevant", "investigate", "tried", "already-known")


def _take(args, flag):
    """(the value after ``flag`` or None, the arguments without the pair)."""
    if flag not in args:
        return None, args
    index = args.index(flag)
    if index + 1 >= len(args) or args[index + 1].startswith("--"):
        raise IndexToolError(f"{flag} needs a value")
    return args[index + 1], args[:index] + args[index + 2:]


def parse_args(args):
    """(command, options, settings_path). Raises IndexToolError on a bad line."""
    settings_path, args = _take(args, "--settings")
    note, args = _take(args, "--note")
    state, args = _take(args, "--state")
    raw_limit, args = _take(args, "-n")
    as_json = "--json" in args
    if as_json:
        args = [arg for arg in args if arg != "--json"]
    allow_shrink = "--allow-shrink" in args
    if allow_shrink:
        args = [arg for arg in args if arg != "--allow-shrink"]
    # Twenty rows by default: the ranking pass can only earn its keep if the
    # rows it puts first are actually shown.
    limit = 20
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
        except ValueError:
            raise IndexToolError(f"-n needs a number, got {raw_limit!r}") from None
        if limit < 1:
            raise IndexToolError("-n must be 1 or more")
    positional = [arg for arg in args if not arg.startswith("-")]
    if not positional:
        raise IndexToolError("no command given; run with --help")
    command, rest = positional[0], positional[1:]

    if command == "build":
        if rest:
            raise IndexToolError(f"build takes no arguments, got {rest[0]!r}")
        return "build", {}, settings_path
    if command == "refresh":
        if rest:
            raise IndexToolError(f"refresh takes no arguments, got {rest[0]!r}")
        return "refresh", {"allow_shrink": allow_shrink}, settings_path
    if command == "search":
        if not rest:
            raise IndexToolError("search needs text to look for")
        return "search", {"query": " ".join(rest), "limit": limit}, settings_path
    if command == "mark":
        if len(rest) != 2:
            raise IndexToolError("mark needs a repo as owner/name and one of " + MARK_WORDS)
        name, mark = rest
        if REPO_SHAPE.match(name) is None:
            raise IndexToolError(f"mark needs a repo as owner/name, got {name!r}")
        if mark not in MARK_TO_STATE:
            raise IndexToolError(f"unknown mark {mark!r}; expected one of {MARK_WORDS}")
        return "mark", {"name": name, "mark": mark, "note": note or ""}, settings_path
    if command == "marks":
        if rest:
            raise IndexToolError(f"marks takes no arguments, got {rest[0]!r}")
        if state is not None and state not in MARK_STATES:
            raise IndexToolError(f"unknown state {state!r}; expected one of {', '.join(MARK_STATES)}")
        return "marks", {"state": state, "json": as_json}, settings_path
    if command == "idea-check":
        if not rest:
            raise IndexToolError("idea-check needs the idea, in words")
        return "idea-check", {"idea": " ".join(rest), "limit": limit, "json": as_json,
                              "wait": "--wait" in args}, settings_path
    raise IndexToolError(f"unknown command {command!r}; run with --help")


def meaning_rank(conn, query_vector, describe, limit):
    """The repos whose stored vectors are nearest the idea, nearest first."""
    meta = dict(conn.execute("SELECT name, value FROM meta").fetchall())
    stored = (meta.get("embed_model", ""), meta.get("embed_revision", ""), meta.get("embed_dim", "0"))
    wanted = (describe.get("model", ""), describe.get("revision", ""), str(len(query_vector)))
    if stored[0] != wanted[0] or stored[1] != wanted[1] or stored[2] != wanted[2]:
        raise MeaningStale(
            f"the index holds vectors from {stored[0] or 'no model'} ({stored[1] or 'no revision'}, "
            f"{stored[2]} dimensions) and the query came from {wanted[0]} ({wanted[1]}, "
            f"{wanted[2]} dimensions); rebuild the index")
    if stored[2] == "0":
        return []
    scored = []
    for key, blob in conn.execute("SELECT key, vector FROM repo_vectors"):
        scored.append((cosine(query_vector, unpack_vector(blob)), key))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [key for score, key in scored[:limit] if score > 0]


def idea_rows(db_path, query, limit, embedder=None, report=None):
    """The index rows for an idea: word search, meaning search, fused.

    The word search keeps its every-word rule - it is precise when the words are
    right - and the meaning search reaches the repos whose words never matched.
    Reciprocal-rank fusion puts a repo both halves agree on above one only a
    single half found. Notes stay word-only: there are few of them, and a note
    is a pointer, not a subject.
    """
    if not os.path.exists(db_path):
        raise IndexToolError(f"no index at {db_path}; run the build command first")
    report = {} if report is None else report
    report.update({"word": 0, "meaning": 0, "meaning_keys": set()})
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        hits = conn.execute(RANK_SQL, (fts_escape(query), limit)).fetchall()
        word_repos, notes = [], []
        for kind, key, name, _snippet, _rank in hits:
            if kind == REPO_KIND:
                word_repos.append(key)
            else:
                notes.append({"kind": kind, "key": key, "name": name})
        keys = list(word_repos)
        report["word"] = len(word_repos)
        if embedder is not None:
            query_vector = embedder.encode_query(query)
            nearby = meaning_rank(conn, query_vector, embedder.describe(), max(limit, 100))
            report["meaning"], report["meaning_keys"] = len(nearby), set(nearby)
            keys = fuse([word_repos, nearby], limit)
        repos = []
        for key in keys[:limit]:
            row = conn.execute("SELECT * FROM repos WHERE full_name = ?", (key,)).fetchone()
            if row is None:
                continue
            repos.append({"full_name": row["full_name"], "description": row["description"],
                          "topics": row["topics"] or "", "sources": row["sources"],
                          "stars": row["stars"]})
        return repos, notes
    finally:
        conn.close()


def rank_text(row):
    """What a repo is, in one line: its name, its description, its topics - and no stars.

    A star count in the text is a popularity prior dressed up as relevance, and the
    measured fault was small or new repos sinking for having few of them.
    """
    tail = [part for part in (row.get("description") or "",
                              f"topics: {row['topics']}" if row.get("topics") else "") if part]
    name = row.get("full_name") or ""
    return f"{name}: {', '.join(tail)}" if tail else name


def repo_row(db_path, key):
    """The index's own row for one repo key (lower-case), or None."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM repos WHERE full_name = ?", (key.lower(),)).fetchone()
    except sqlite3.OperationalError:
        # An index file that was never built has no tables. The live half does
        # not need one, so a missing table means "we hold nothing", not a crash.
        return None
    finally:
        conn.close()
    if row is None:
        return None
    return {"full_name": row["full_name"], "description": row["description"],
            "topics": row["topics"] or "", "sources": row["sources"], "stars": row["stars"]}


_DEMAND_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-demand.py")


def whos_asking_hook(radar, idea, now, wait):
    """The idea check's one call into the demand script, and its markdown.

    Returns (answer part or None, markdown lines). With no demand source on the
    script is never loaded and both are empty, so the answer is what it was.
    """
    settings = radar.SETTINGS
    if not settings.get("demand.db_path") or not any(
            value for key, value in settings.items() if key.startswith("demand.sources.")):
        return None, []
    spec = importlib.util.spec_from_file_location("gitradar_demand_for_index", _DEMAND_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    asking = module.whos_asking(radar, idea, now, wait)
    return asking, (module.render_whos_asking(asking) if asking is not None else [])


_LEARN_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-learn.py")


def learning_hook(radar, idea, answer, now):
    """The idea check's one call into the learning script, and its markdown.

    Returns (note or None, markdown lines). With learning off and nothing being
    recorded the script is never read, so the answer is what it was. A failure
    in the script never changes what was found: it leaves the text ranking and,
    only when learning is switched on, says why.
    """
    settings = radar.SETTINGS
    wanted, recording = settings.get("learning.enabled"), settings.get("learning.record_impressions")
    if not (wanted or recording):
        return None, []
    try:
        spec = importlib.util.spec_from_file_location("gitradar_learn_for_index", _LEARN_SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        note = module.on_idea_check(radar, idea, answer, now)
    except Exception as exc:
        note = {"state": "unavailable", "reason": f"{type(exc).__name__}: {exc}"} if wanted else None
    if note is None:
        return None, []
    return note, [f"", f"Ranking: {note['state']}" + (f" ({note['reason']})" if note.get("reason") else "")]


def run_mark(radar, name, mark, note):
    """Record one mark through the existing outcome recorder."""
    event = radar.record_outcome(name, MARK_TO_STATE[mark], note=note, source="idea-check")
    print(f"marked {event['finding']} {mark} (x{event['count']})")
    if event.get("note"):
        print(f"  note: {event['note']}")
    return 0


def run_marks(radar, state, as_json):
    """List the recorded marks, newest first, with the recorder's summary."""
    rows = list(reversed(radar.read_outcomes(state=state)))
    summary = radar.outcome_summary()
    if as_json:
        print(json.dumps({"events": rows, "summary": summary}, indent=2))
        return 0
    if not rows:
        print("no marks recorded")
    for row in rows:
        line = f"{row['finding']:32} {row['state']:12} x{row.get('count', 0):<3} {row.get('last_at', '')}"
        if row.get("note"):
            line += f"  {row['note']}"
        print(line)
    print("summary: " + ", ".join(f"{name} {summary[name]}" for name in MARK_STATES))
    return 0


def main(argv):
    # DRY_RUN comes before everything else, including --help and the settings
    # file: it must stop the script before any read or write. Same boundary as
    # the radar script.
    if os.environ.get("DRY_RUN") == "1":
        print(f"[DRY_RUN] {SCRIPT_NAME}")
        return 0
    if "--help" in argv or "-h" in argv:
        print(USAGE)
        return 0
    try:
        command, options, settings_path = parse_args(argv[1:])
    except IndexToolError as exc:
        print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
        return 2

    try:
        radar = load_radar_module()  # reads --settings from sys.argv; exits 2 on a bad file
    except IndexToolError as exc:
        print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
        return 2

    # Marks are the recorder's, not the index's: they work before any build.
    if command == "mark":
        return run_mark(radar, options["name"], options["mark"], options["note"])
    if command == "marks":
        return run_marks(radar, options["state"], options["json"])

    settings = radar.SETTINGS
    db_path = settings["index.db_path"]
    if not db_path:
        print(f"{SCRIPT_NAME}: index.db_path is not set; the index is off until the settings file sets it", file=sys.stderr)
        return 2
    settings_dir = os.path.dirname(os.path.abspath(settings_path)) if settings_path else os.getcwd()

    if command == "refresh":
        started = time.monotonic()
        try:
            summary = run_refresh(settings, settings_dir, allow_shrink=options.get("allow_shrink", False))
        except IndexLocked as error:
            print(f"gitradar-index.py: {error}", file=sys.stderr)
            return 3
        except (IndexToolError, MeaningUnavailable, MeaningStale) as error:
            print(f"gitradar-index.py: {error}", file=sys.stderr)
            return 2
        seconds = time.monotonic() - started
        # A skipped catalogue has to be visible in the one line the daily job
        # posts: a bare count cannot tell "cache gone" from "empty cache", and
        # hermes update deletes that cache on purpose.
        catalogue = {
            "loaded": f", catalogue {summary['catalogue_entries']} entries",
            "absent": ", catalogue skipped, cache absent",
            "unreadable": ", catalogue skipped, file unreadable",
        }.get(summary["catalogue_state"], "")
        print(f"refresh: {summary['added']} new, {summary['changed']} changed, "
              f"{summary['removed']} gone, {summary['kept']} kept, {summary['embedded']} embedded"
              + (", model changed so everything was re-embedded" if summary["model_changed"] else "")
              + catalogue)
        for warning in summary["warnings"]:
            print(f"  warning: {warning}", file=sys.stderr)
        print(f"index: {db_path} ({summary['repos']} repos, {summary['notes']} notes, "
              f"{seconds:.1f}s)")
        return 0
    if command == "build":
        started = time.monotonic()
        summary = run_build(settings, settings_dir)
        print_build_summary(summary, db_path, time.monotonic() - started, settings)
        return 0
    if command == "idea-check":
        meaning = {"state": "off", "detail": ""}
        embedder = None
        if settings["meaning.enabled"]:
            embedder = open_embedder(settings)
            meaning = {"state": "ok", "detail": "", "model": settings["meaning.model"]}
        # The ranking pass can only reorder what it is given, so the index search
        # fetches the pool, not just the rows that will be shown. It is a fixed
        # number of candidates, not the number of rows asked for: -n 300 must not
        # turn the pool into three hundred index rows and squeeze every live row out.
        pool = settings["ranking.pool"] if settings["meaning.enabled"] else options["limit"]
        phases = {}
        # One reading of the wall for the whole answer: the search window, the phases
        # and the report must all be the same seconds, or a call is judged against a
        # clock that started somewhere else.
        stopwatch = time.monotonic
        clock_started = stopwatch()

        def since(started):
            return round(stopwatch() - started, 1)

        report = {}
        reading = stopwatch()
        try:
            repos, notes = idea_rows(db_path, options["idea"], pool, embedder, report)
        except MeaningUnavailable as error:
            meaning = {"state": "unavailable",
                       "detail": f"meaning search unavailable: {error}"}
            repos, notes = idea_rows(db_path, options["idea"], pool, report=report)
        except MeaningStale as error:
            meaning = {"state": "stale", "detail": f"{error}; rebuild the index"}
            repos, notes = idea_rows(db_path, options["idea"], pool, report=report)
        except IndexToolError as exc:
            print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
            return 2
        phases["index"] = since(reading)
        now = datetime.now(timezone.utc)
        token = radar.gh_auth_token()

        # GitHub needs a handful of words, not a paragraph: with phrases on,
        # the idea goes through the local chat model first; if that cannot
        # answer, the idea's own neighbouring words are used and the answer
        # says which of the two happened.
        queries, phrase_method = None, "sentence"
        phrases_lane = {"state": "off", "detail": ""}
        asked = stopwatch()
        if settings["phrases.enabled"]:
            maker = open_phrases(settings)
            if maker is None:
                terms = {"keywords": [], "phrases": []}
            elif takes_timeout(maker.ask):
                # The model's own setting is a ceiling; the answer's clock is the wall.
                terms = maker.ask(options["idea"],
                                  timeout=max(1.0, ANSWER_SECONDS - since(clock_started)))
            else:
                terms = maker.ask(options["idea"])
            keywords, phrases = terms.get("keywords") or [], terms.get("phrases") or []
            # Alternate the two kinds: the broad keywords and the narrow phrases
            # each get their turn before the clock closes, instead of the phrases
            # queueing behind eight keywords that may never finish.
            queries = [term for pair in itertools.zip_longest(keywords, phrases) for term in pair
                       if term][:MAX_QUERIES] or None
            if queries:
                phrase_method = "model"
                phrases_lane = {"state": "ok",
                                "detail": f"{len(keywords)} keywords and {len(phrases)} phrases"
                                          " from the local model"}
            else:
                phrase_method = "words"
                reason = getattr(maker, "error", "") or "no answer"
                queries = deterministic_phrases(options["idea"])
                phrases_lane = {"state": "unavailable",
                                "detail": f"phrase model unavailable: {reason}"}
        phases["phrases"] = since(asked)

        # A hundred rows a call, GitHub's own best-match order, default fields, and
        # a pace the credential can afford: two seconds a call with a search token,
        # six without. The window closes at SEARCH_DEADLINE rather than overrun.
        searcher = Search(radar, token=search_token(settings), clock=stopwatch,
                          deadline=lambda: clock_started + SEARCH_DEADLINE)

        ranker = embedder if settings["meaning.enabled"] else None
        web = open_web(settings)
        try:
            registries = open_registries(settings)
        except IndexToolError as exc:
            print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
            return 2
        answer = run_idea_check(options["idea"], now, options["wait"], repos, notes, searcher,
                                _labeller(token),
                                lookup=lambda key: repo_row(db_path, key),
                                clock=lambda: datetime.now(timezone.utc),
                                meaning=meaning, queries=queries, phrase_method=phrase_method,
                                phrases_lane=phrases_lane,
                                meaning_keys=report.get("meaning_keys"),
                                limit=options["limit"], embedder=ranker,
                                pool=settings["ranking.pool"],
                                web_searcher=(lambda query: web.search(query))
                                if web is not None else None,
                                web_queries=queries, web_max=settings["web.max_searches"],
                                stopwatch=stopwatch, opened=clock_started,
                                workers=settings["github.search_workers"],
                                registry_searcher=(lambda query, timeout=None:
                                                   registries.search(query, timeout=timeout))
                                if registries is not None else None,
                                registry_max=settings["registries.max_searches"],
                                registry_workers=settings["registries.workers"],
                                registry_sources=registries.sources if registries else (),
                                judge=open_judge(settings), judge_top=settings["judge.top"],
                                scoped_searches=settings["github.scoped_searches"],
                                scoped_max_stars=settings["github.scoped_max_stars"],
                                scoped_months=settings["github.scoped_months"])
        learned, learned_lines = learning_hook(radar, options["idea"], answer, now)
        if learned is not None:
            answer["learning"] = learned
        asking, asking_lines = whos_asking_hook(radar, options["idea"], datetime.now(timezone.utc), options["wait"])
        if asking is not None:
            answer["whos_asking"] = asking
        answer["budget"]["phases"].update(phases)
        answer["budget"]["phases"]["total"] = since(clock_started)
        extra_lines = [*learned_lines, *asking_lines]
        print(render_json(answer) if options["json"] else "\n".join([render_markdown(answer), *extra_lines]).rstrip("\n")
              if extra_lines else render_markdown(answer))
        return 0
    try:
        rows = run_search(db_path, options["query"], options["limit"])
    except IndexToolError as exc:
        print(f"{SCRIPT_NAME}: {exc}", file=sys.stderr)
        return 2
    print_search_results(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))