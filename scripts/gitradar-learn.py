#!/usr/bin/env python3
"""Learning from Sahil's marks: bounded, versioned, reversible ranking nudges.

Off by default and inert. The idea check reads this file only when learning is
switched on or impressions are being recorded.

Sahil's rule (07/12): real marks only. A label is a mark Sahil made himself
(source "idea-check") in a useful or not-useful state. Nothing is seeded,
imported or inferred from pages, plugins, notes or stars, and this script has
no network code and no way to write a mark.
"""

import os
import sys
from datetime import datetime, timezone

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# The judgement calls of the design, kept here in one place so a review sees them.
MARK_SOURCE = "idea-check"
LABELS = {"useful": 1, "irrelevant": 0}  # "irrelevant" is what the mark command stores for not-useful
BULK_COUNT = 10
BULK_SECONDS = 10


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


def on_idea_check(radar, idea, answer, now):
    """Called by the idea check. Returns a note for the answer, or None."""
    return None


def main(argv):
    print(f"{SCRIPT_NAME}: nothing to do yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
