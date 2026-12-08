#!/usr/bin/env python3
"""Learning from Sahil's marks: bounded, versioned, reversible ranking nudges.

Off by default and inert. The idea check reads this file only when learning is
switched on or impressions are being recorded.

Sahil's rule (07/12): real marks only. A label is a mark Sahil made himself
(source "idea-check") in a useful or not-useful state. Nothing is seeded,
imported or inferred from pages, plugins, notes or stars, and this script has
no network code and no way to write a mark.
"""

import importlib.util
import json
import math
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
TRAIN_SHARE = 0.7          # the oldest share of the usable marks tunes; the rest is held back to test
MIN_EACH_CLASS = 25         # useful and not useful marks needed, each
MIN_TEST_MARKS = 20         # marks the held-back slice must hold
WEIGHT_BOUND = 0.10         # no single weight may leave this
TOTAL_BOUND = 0.25          # no repo's total adjustment may leave this
SUPPORT = 5                 # training marks a feature needs before its weight may move off zero
FIT_STEPS, FIT_RATE, FIT_SHRINK = 300, 0.5, 0.1   # fixed: same marks in, same weights out
JOIN_DAYS = 30             # a mark joins a list shown no more than this long before it
DAILY_CANDIDATES = 50       # the top lines of a saved daily list that count as shown
IMPRESSION_DAYS = 180       # older impressions are dropped on the next write
KNOWN_SOURCES = ("library", "radar_lists", "radar_state", "catalog")
FEATURES = tuple(sorted(["name_match", "stars:0", "stars:1-9", "stars:10-99", "stars:100-999", "stars:1000+",
                         "source:other", *(f"source:{name}" for name in KNOWN_SOURCES)]))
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


# ── Joining a mark to the list it came from ───────────────────────────

_DAILY_REPO = re.compile(r"^\[REPO\]\s+([A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9._-]+)\s*\|(.*)$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def read_impressions(radar):
    """Every readable impression, oldest first. A damaged line is skipped."""
    entries = []
    for line in _read_lines(impressions_path(radar)):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        at = parse_time(entry.get("at")) if isinstance(entry, dict) else None
        if at is not None and isinstance(entry.get("candidates"), list):
            entries.append((at, dict(entry, kind="idea-check")))
    return sorted(entries, key=lambda pair: pair[0])


def daily_list(lists_dir, prefix, day):
    """One saved daily radar list as an impression: its first lines, in file order."""
    for name in (f"{prefix}-repos-daily.txt", f"{prefix}-repos.txt"):
        path = os.path.join(lists_dir, day, name)
        if os.path.isfile(path):
            break
    else:
        return None
    candidates = []
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                found = _DAILY_REPO.match(line.rstrip("\n"))
                if not found:
                    continue
                stars = re.search(r"\bstars:(\d+)", found.group(2))
                row = {"full_name": found.group(1), "sources": "radar_lists",
                       "stars": int(stars.group(1)) if stars else 0}
                candidates.append({"repo": found.group(1).lower(), "pos": len(candidates),
                                   "f": features_of(row, "")})
                if len(candidates) >= DAILY_CANDIDATES:
                    break
    except OSError:
        return None
    return {"kind": "daily-list", "day": day, "candidates": candidates}


def daily_days(lists_dir):
    """(time, day name) for each dated folder in the lists folder."""
    if not lists_dir or not os.path.isdir(lists_dir):
        return []
    days = []
    for name in os.listdir(lists_dir):
        if _DAY.match(name) and parse_time(name + "T00:00:00Z"):
            days.append((parse_time(name + "T00:00:00Z"), name))
    return sorted(days)


def join_marks(radar, settings, marks):
    """Join each mark to the most recent list that showed its repo, before it and within JOIN_DAYS.

    Returns (joined, lost): joined marks carry {repo, label, at, position, list},
    lost counts the marks with no list to join, which cannot be tested.
    """
    checks = read_impressions(radar)
    days = daily_days(settings.get("index.radar_lists_dir"))
    prefix = settings["output.file_prefix"]
    cache, joined, lost = {}, [], 0
    for mark in marks:
        at = parse_time(mark["at"])
        floor = at - timedelta(days=JOIN_DAYS)
        options = [(when, 1, entry) for when, entry in checks if floor <= when <= at]
        for when, day in days:
            if floor <= when <= at:
                options.append((when, 0, day))
        best = None
        for when, rank, source in sorted(options, key=lambda option: (option[0], option[1]), reverse=True):
            if rank == 0:
                if source not in cache:
                    cache[source] = daily_list(settings.get("index.radar_lists_dir"), prefix, source)
                entry = cache[source]
            else:
                entry = source
            positions = {c["repo"]: c["pos"] for c in (entry or {}).get("candidates", [])}
            if mark["repo"] in positions:
                best = (entry, positions[mark["repo"]])
                break
        if best is None:
            lost += 1
            continue
        joined.append(dict(mark, position=best[1], list=best[0]))
    return joined, lost


# ── The trainer and the nudge ────────────────────────────────────────

def _vector(names):
    return [1.0 if feature in names else 0.0 for feature in FEATURES]


def _centred(mark):
    """The marked repo's features minus the mean of the list it was shown in."""
    candidates = mark["list"]["candidates"]
    rows = [_vector(set(c["f"])) for c in candidates]
    own = next(c for c in candidates if c["repo"] == mark["repo"])
    mean = [sum(column) / len(rows) for column in zip(*rows)]
    return [a - b for a, b in zip(_vector(set(own["f"])), mean)], own["f"]


def fit(rows):
    """The raw fit: a plain logistic fit pulled towards zero, a fixed number of steps in a fixed order."""
    weights = [0.0] * len(FEATURES)
    for _ in range(FIT_STEPS):
        gradient = [FIT_SHRINK * w for w in weights]
        for x, _names, label in rows:
            z = max(-30.0, min(30.0, sum(w * v for w, v in zip(weights, x))))
            error = 1.0 / (1.0 + math.exp(-z)) - label
            for index, value in enumerate(x):
                gradient[index] += error * value / len(rows)
        weights = [w - FIT_RATE * g for w, g in zip(weights, gradient)]
    return weights


def fit_rows(marks):
    return [(*_centred(mark), mark["label"]) for mark in sorted(marks, key=lambda m: (m["at"], m["repo"]))]


def train_weights(marks):
    """Fit one weight per feature on the marks given, and nothing else.

    The label is fitted on the marked repo's features measured against its own
    list. A feature with fewer than SUPPORT marks behind it stays at zero.
    Every weight is then held inside WEIGHT_BOUND.
    """
    rows = [(*_centred(mark), mark["label"]) for mark in sorted(marks, key=lambda m: (m["at"], m["repo"]))]
    weights = fit(rows)
    support = {feature: sum(1 for _x, names, _l in rows if feature in names) for feature in FEATURES}
    return {feature: round(max(-WEIGHT_BOUND, min(WEIGHT_BOUND, w if support[feature] >= SUPPORT else 0.0)), 6) + 0.0
            for feature, w in zip(FEATURES, weights)}


def adjustment(row, weights):
    """The nudge for one shown repo: its features' weights, summed, held inside TOTAL_BOUND."""
    total = sum(weights.get(feature, 0.0) for feature in row["f"] if feature in FEATURES)
    return max(-TOTAL_BOUND, min(TOTAL_BOUND, total))


def rerank(candidates, weights):
    """The same repos in the learned order: text relevance (by rank) plus the nudge; ties keep their place."""
    count = max(len(candidates), 1)
    scored = [(-((1.0 - row["pos"] / count) + adjustment(row, weights)), row["pos"], row) for row in candidates]
    return [row for _score, _pos, row in sorted(scored, key=lambda item: item[:2])]


# ── The marks bar ──────────────────────────────────────────────────────

def split(joined):
    """(train, test): the oldest TRAIN_SHARE of the marks, and the newest rest, never overlapping."""
    ordered = sorted(joined, key=lambda mark: (parse_time(mark["at"]), mark["repo"]))
    cut = int(len(ordered) * TRAIN_SHARE)
    return ordered[:cut], ordered[cut:]


def assess(real, joined, lost, min_marks):
    """Whether there is enough to learn from, and if not exactly what is short."""
    train, test = split(joined)
    useful = sum(1 for mark in joined if mark["label"] == 1)
    report = {"real": len(real), "usable": len(joined), "lost": lost, "useful": useful,
              "not_useful": len(joined) - useful, "train": len(train), "test": len(test),
              "min_marks": min_marks, "bulk": looks_bulk_written(real), "reasons": []}
    if len(joined) < min_marks:
        report["reasons"].append("marks")
    if min(report["useful"], report["not_useful"]) < MIN_EACH_CLASS:
        report["reasons"].append("classes")
    if len(test) < MIN_TEST_MARKS:
        report["reasons"].append("slice")
    if report["bulk"]:
        report["reasons"].append("bulk")
    report["ready"] = not report["reasons"]
    message = []
    if not report["ready"]:
        message.append(f"Not enough to learn: {len(joined)} usable real marks ({len(real)} marks, {lost} without a "
                       f"recorded list); need {min_marks}. Useful {report['useful']} / not useful "
                       f"{report['not_useful']} (need {MIN_EACH_CLASS} of each). The unseen slice would hold "
                       f"{len(test)} (need {MIN_TEST_MARKS}).")
        if report["bulk"]:
            message.append(f"Refusing: {BULK_COUNT} or more marks were made within {BULK_SECONDS} seconds of each "
                           "other, which looks like a bulk write, not marking by hand.")
        message.append("Nothing was changed.")
    report["message"] = " ".join(message)
    return report


def gather(radar):
    """Every mark and the lists they join: (real, joined, lost)."""
    real = real_marks(radar)
    joined, lost = join_marks(radar, radar.SETTINGS, real)
    return real, joined, lost


def status_lines(report):
    return [f"Real marks: {report['real']}",
            f"Usable (made from a list that was recorded or saved): {report['usable']}",
            f"Without a recorded list: {report['lost']}",
            f"Useful {report['useful']} / not useful {report['not_useful']}",
            f"Unseen test slice: {report['test']} marks (the newest {round((1 - TRAIN_SHARE) * 100)}%)",
            f"Ready to train: {'yes' if report['ready'] else 'no'}",
            *([report["message"]] if report["message"] else [])]


# ── The command line ───────────────────────────────────────────────────

_RADAR_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-discover.py")


def load_radar(settings_path):
    """Import the radar script, which reads --settings and refuses a bad file."""
    spec = importlib.util.spec_from_file_location("gitradar_discover_for_learn", _RADAR_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    real_argv = sys.argv
    try:
        sys.argv = [SCRIPT_NAME, *(["--settings", settings_path] if settings_path else [])]
        spec.loader.exec_module(module)
    finally:
        sys.argv = real_argv
    return module


def on_idea_check(radar, idea, answer, now):
    """Called by the idea check. Returns a note for the answer, or None."""
    settings = radar.SETTINGS
    if settings.get("learning.record_impressions"):
        try:
            record_impression(radar, idea, answer["parts"]["exists"], now)
        except Exception:
            pass  # recording is a side record: its failure never touches the answer
    return None


COMMANDS = ("status",)


def parse(argv):
    args, settings, as_json, index = [], None, False, 0
    rest = list(argv[1:])
    while index < len(rest):
        word = rest[index]
        if word == "--settings" and index + 1 < len(rest):
            settings, index = rest[index + 1], index + 1
        elif word == "--json":
            as_json = True
        else:
            args.append(word)
        index += 1
    return args, settings, as_json


def main(argv):
    args, settings_path, as_json = parse(argv)
    command = args[0] if args else ""
    if command not in COMMANDS:
        print(f"{SCRIPT_NAME}: unknown command {command!r}; the commands are {', '.join(COMMANDS)}", file=sys.stderr)
        return 2
    radar = load_radar(settings_path)
    if command == "status":
        real, joined, lost = gather(radar)
        report = assess(real, joined, lost, radar.SETTINGS["learning.min_marks"])
        print(json.dumps(report, indent=2, sort_keys=True) if as_json else "\n".join(status_lines(report)))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
