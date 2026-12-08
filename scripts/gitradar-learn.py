#!/usr/bin/env python3
"""Learning from Sahil's marks: bounded, versioned, reversible ranking nudges.

Off by default and inert. The idea check reads this file only when learning is
switched on or impressions are being recorded.

Sahil's rule (07/12): real marks only. A label is a mark Sahil made himself
(source "idea-check") in a useful or not-useful state. Nothing is seeded,
imported or inferred from pages, plugins, notes or stars, and this script has
no network code and no way to write a mark.
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# The judgement calls of the design, kept here in one place so a review sees them.
MARK_SOURCE = "idea-check"
LABELS = {"useful": 1, "irrelevant": 0}  # "irrelevant" is what the mark command stores for not-useful
BULK_COUNT = 10
BULK_SECONDS = 10


CANDIDATES = 20             # the most repos one impression keeps
IMPRESSION_LINES = 5000     # the most lines the impression file keeps
IMPRESSION_DAYS = 180       # older impressions are dropped on the next write
KNOWN_SOURCES = ("library", "radar_lists", "radar_state", "catalog")
STAR_BUCKETS = ((1000, "stars:1000+"), (100, "stars:100-999"), (10, "stars:10-99"), (1, "stars:1-9"))


class LearnError(Exception):
    """A refusal that is explained to the reader, never a crash."""


def parse_time(text):
    """An ISO time as the recorder writes it, as an aware UTC datetime (None if unreadable)."""
    try:
        value = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def real_marks(radar):
    """Sahil's own marks, oldest first: [{repo, label, at}]."""
    marks = []
    for event in radar.read_outcomes():
        if event.get("source") != MARK_SOURCE or event.get("state") not in LABELS:
            continue
        at = event.get("first_at")
        if parse_time(at) is None or not event.get("finding"):
            continue
        marks.append({"repo": event["finding"], "label": LABELS[event["state"]], "at": at})
    return sorted(marks, key=lambda mark: (parse_time(mark["at"]), mark["repo"]))


def looks_bulk_written(marks):
    """True when BULK_COUNT marks sit inside BULK_SECONDS: not something a hand does."""
    times = sorted(parse_time(mark["at"]) for mark in marks)
    for index in range(len(times) - BULK_COUNT + 1):
        if (times[index + BULK_COUNT - 1] - times[index]).total_seconds() <= BULK_SECONDS:
            return True
    return False


# ── Features: everything known at the moment a list was shown ───────────

def star_feature(stars):
    stars = stars if isinstance(stars, int) and not isinstance(stars, bool) else 0
    for floor, name in STAR_BUCKETS:
        if stars >= floor:
            return name
    return "stars:0"


def features_of(row, idea):
    """The names of the features that are on for one shown repo, sorted."""
    on = {star_feature(row.get("stars"))}
    held = {part for part in (row.get("sources") or "").split("; ") if part}
    on.update(f"source:{name}" for name in KNOWN_SOURCES if name in held)
    if not held & set(KNOWN_SOURCES):
        on.add("source:other")
    name = (row.get("full_name") or "").lower()
    if any(word in name for word in re.findall(r"[a-z0-9]{3,}", (idea or "").lower())):
        on.add("name_match")
    return sorted(on)


# ── Impressions: what an idea check showed, kept locally and privately ──

def learning_dir(radar):
    return os.path.join(os.path.dirname(radar.OUTCOMES_FILE), "learning")


def impressions_path(radar):
    return os.path.join(learning_dir(radar), "impressions.jsonl")


def _read_lines(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().splitlines()
    except FileNotFoundError:
        return []


def _kept(line, cutoff):
    """True for a readable impression no older than the cutoff."""
    try:
        at = parse_time(json.loads(line).get("at"))
    except (ValueError, AttributeError):
        return False
    return at is not None and at >= cutoff


def record_impression(radar, idea, rows, now):
    """Append what was shown, then drop what is old or over the bound, atomically."""
    shown = [row for row in rows if row.get("full_name")][:CANDIDATES]
    if not shown:
        return False
    entry = {"v": 1, "kind": "idea-check", "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "idea": idea,
             "candidates": [{"repo": row["full_name"].lower(), "pos": position, "f": features_of(row, idea)}
                            for position, row in enumerate(shown)]}
    path = impressions_path(radar)
    cutoff = now - timedelta(days=IMPRESSION_DAYS)
    with radar.StateLock():
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        lines = [line for line in _read_lines(path) if _kept(line, cutoff)]
        lines.append(json.dumps(entry, sort_keys=True))
        radar.atomic_write_text(path, "\n".join(lines[-IMPRESSION_LINES:]) + "\n")
    return True


def on_idea_check(radar, idea, answer, now):
    """Called by the idea check. Returns a note for the answer, or None."""
    settings = radar.SETTINGS
    if settings.get("learning.record_impressions"):
        try:
            record_impression(radar, idea, answer["parts"]["exists"], now)
        except Exception:
            pass  # recording is a side record: its failure never touches the answer
    return None


def main(argv):
    print(f"{SCRIPT_NAME}: nothing to do yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
