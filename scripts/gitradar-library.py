#!/usr/bin/env python3
"""GitRadar library clean-up tool (Stage 2).

One tool, one flow, for every change to the library of repo pages:

  plan     read a copy of the library, work out the changes, write a plan
           folder (the changes, a diff, a summary). Writes nothing else.
  approve  record who said yes to exactly that plan.
  apply    write the planned pages, under the library's own lock, with a
           backup, a check afterwards and one local commit.
  undo     put the backed-up pages back.

A change is a pure function of a page's text, so a second plan on a cleaned
library is empty. Nothing here makes a network call or a model call, and
nothing runs unless an operator runs it: the radar script is not changed.
"""

import argparse
import contextlib
import difflib
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

PLAN_SCHEMA = 1
# The librarian files new pages every morning. A page this young is never
# touched, so the tool and the librarian cannot meet on the same file.
MIN_AGE_DAYS = 2
# No plan holds more pages than this, whatever the operator asks for.
HARD_CEILING = 5000
# (clean pages needed to leave this step, batch size allowed in it): until 20 pages
# have gone in clean a batch holds at most 20; until 200 have, at most 200; then the rest.
RAMP_STEPS = ((20, 20), (200, 200))


class LibraryToolError(Exception):
    """A bad command, an unsafe plan, or a library that is not as planned.

    ``reason`` is a short typed word (not_approved, outside_window, busy,
    page_changed, validation_failed ...) so a caller can tell refusals apart.
    """

    def __init__(self, message, reason=""):
        super().__init__(message)
        self.reason = reason

# A header field whose closing "---" is stuck to the end of the line:
#   what_we_did: ---
GLUED_FIELD = re.compile(r"^([a-z_]+):[ \t]*(.*?)[ \t]*---[ \t]*$")


def repair_header(text):
    """Put a glued closing "---" on its own line; change nothing else.

    A page whose last header field carries the closing marker on the same
    line (``what_we_did: ---``) never closes its header for a strict reader.
    The marker moves to its own line and an empty value becomes ``""``, the
    way every other page writes it. A page with no header, a header that
    already closes, or no glued field comes back unchanged, byte for byte.
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return text
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---" or line.startswith("#"):
            return text
        match = GLUED_FIELD.match(line)
        if match:
            value = match.group(2).strip() or '""'
            lines[index:index + 1] = [f"{match.group(1)}: {value}", "---"]
            return "\n".join(lines)
    return text


TRANSFORMS = {"headers": repair_header}


# ── Reading the library ───────────────────────────────────────────────────

_INDEX_MODULE = None


def _index_module():
    """The Stage 3 index script, imported once: its page reader is the only one."""
    global _INDEX_MODULE
    if _INDEX_MODULE is None:
        path = os.path.join(_SCRIPT_DIR, "gitradar-index.py")
        spec = importlib.util.spec_from_file_location("gitradar_index_for_library", path)
        if spec is None or spec.loader is None:
            raise LibraryToolError(f"cannot load the index script at {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _INDEX_MODULE = module
    return _INDEX_MODULE


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _text(data):
    # Bytes that are not valid text round-trip untouched, so a page is never
    # rewritten in a way the transform did not ask for.
    return data.decode("utf-8", "surrogateescape")


def _bytes(text):
    return text.encode("utf-8", "surrogateescape")


def _read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def _git_head(folder):
    done = subprocess.run(["git", "-C", folder, "rev-parse", "HEAD"],
                          capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else None


def library_pages(wiki_dir):
    """Top-level page names in repos/, sorted. Sub-folders are not the library."""
    folder = os.path.join(wiki_dir, "repos")
    try:
        names = os.listdir(folder)
    except OSError as err:
        raise LibraryToolError(f"cannot read the library folder {folder}: {err}") from err
    return sorted(n for n in names
                  if n.endswith(".md") and os.path.isfile(os.path.join(folder, n)))


# ── Planning ──────────────────────────────────────────────────────────────

def _plan_id(base, transforms, entries, units, groups=None):
    document = {"base": base, "transforms": transforms, "entries": entries, "units": units}
    if groups is not None:
        document["groups"] = groups
    body = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return _sha256(body.encode("utf-8"))


def _check_path(path):
    """A library path: relative, inside the folder, a .md page, never under .git."""
    parts = path.split("/") if isinstance(path, str) else []
    if (not parts or path.startswith("/") or "\\" in path or not path.endswith(".md")
            or any(part in ("", ".", "..") for part in parts) or parts[0].startswith(".")):
        raise LibraryToolError(f"not a library page path: {path!r}", "bad_path")
    return path


def _read_if_there(wiki_dir, path):
    try:
        return _read_bytes(os.path.join(wiki_dir, path))
    except OSError:
        return None


def _entry(path, action, before, after):
    return {"path": path, "name": os.path.basename(path), "action": action,
            "before_sha256": _sha256(before),
            "after_sha256": None if after is None else _sha256(after)}


def make_plan(wiki_dir, transforms, changes, skipped, units=None, groups=None):
    """A plan from a set of changes: {library path: new bytes, or None to delete}.

    Paths are relative to the library root (repos/x.md, repos/index.md,
    concepts/y.md). A change that leaves a file as it is is left out. ``units``
    is what the ramp counts (a merge counts one per repeated repo, however many
    files it touches); it defaults to the number of entries. Writes nothing.
    """
    entries, after = [], {}
    for path in sorted(changes):
        _check_path(path)
        before = _read_if_there(wiki_dir, path)
        if before is None:
            raise LibraryToolError(f"the plan changes a page that is not there: {path}", "bad_path")
        new = changes[path]
        if new is None:
            entries.append(_entry(path, "delete", before, None))
        elif new != before:
            entries.append(_entry(path, "edit", before, new))
            after[path] = new
    units = len(entries) if units is None else units
    base = _git_head(wiki_dir)
    plan = {"schema": PLAN_SCHEMA, "plan_id": _plan_id(base, list(transforms), entries, units, groups),
            "base": base, "transforms": list(transforms), "entries": entries, "units": units,
            "skipped": skipped, "_after": after}
    if groups is not None:
        plan["groups"] = groups
    return plan


def plan_changes(wiki_dir, transforms, now, limit=None, min_age_days=MIN_AGE_DAYS):
    """Work out what the named page-level transforms would change. Writes nothing."""
    unknown = [name for name in transforms if name not in TRANSFORMS]
    if unknown or not transforms:
        raise LibraryToolError(
            f"unknown transform {unknown or '(none given)'}; known: {sorted(TRANSFORMS)}")
    if limit is not None and limit > HARD_CEILING:
        raise LibraryToolError(f"a plan may not hold more than {HARD_CEILING} pages")
    limit = HARD_CEILING if limit is None else min(limit, HARD_CEILING)
    index = _index_module()
    youngest = (now - timedelta(days=min_age_days)).date()
    changes, skipped = {}, {"too_new": 0, "over_limit": 0}
    for name in library_pages(wiki_dir):
        before_bytes = _read_bytes(os.path.join(wiki_dir, "repos", name))
        text = _text(before_bytes)
        fields, _closed = index.front_matter(text)
        try:
            created = datetime.strptime(fields.get("created", ""), "%Y-%m-%d").date()
        except ValueError:
            created = None
        if created is not None and created >= youngest:
            skipped["too_new"] += 1
            continue
        changed = text
        for transform in transforms:
            changed = TRANSFORMS[transform](changed)
        if changed != text:
            changes[f"repos/{name}"] = _bytes(changed)
    if len(changes) > limit:
        keep = sorted(changes)[:limit]
        skipped["over_limit"] = len(changes) - limit
        changes = {path: changes[path] for path in keep}
    return make_plan(wiki_dir, transforms, changes, skipped)


def _diff_text(wiki_dir, plan):
    chunks = []
    for entry in plan["entries"]:
        path = entry["path"]
        before = _text(_read_bytes(os.path.join(wiki_dir, path))).splitlines(True)
        deleting = entry["action"] == "delete"
        after = [] if deleting else _text(plan["_after"][path]).splitlines(True)
        for lines in (before, after):
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n\\ No newline at end of file\n"
        chunks.extend(difflib.unified_diff(
            before, after, f"a/{path}", "/dev/null" if deleting else f"b/{path}"))
    return "".join(chunks)


def _summary_text(plan):
    skipped = plan["skipped"]
    deletes = sum(1 for e in plan["entries"] if e["action"] == "delete")
    if "groups" in plan:
        stats = plan.get("stats", {})
        return (f"Plan {plan['plan_id'][:12]}: {len(plan['groups'])} groups merge "
                f"({deletes} pages removed, {len(plan['entries']) - deletes} files edited, "
                f"{stats.get('links_rewritten', 0)} links rewritten).\n"
                f"{len(plan.get('review', []))} groups need review (listed in review.json); "
                f"left alone: {skipped['too_new']} groups with a page under {MIN_AGE_DAYS} days old, "
                f"{skipped['over_limit']} over the limit.\n"
                f"Made from library commit {plan['base'] or '(not a git repo)'}.\n\n"
                + "".join(f"  {e['action']} {e['path']}\n" for e in plan["entries"]))
    lines = [
        f"Plan {plan['plan_id'][:12]}: {len(plan['entries'])} pages change "
        f"({deletes} removed; {plan['units']} units; transforms: {', '.join(plan['transforms'])}).",
        f"Left alone: {skipped['too_new']} pages under {MIN_AGE_DAYS} days old, "
        f"{skipped['over_limit']} over the limit.",
        f"Made from library commit {plan['base'] or '(not a git repo)'}.",
        "",
    ]
    lines.extend(f"  {'remove ' if e['action'] == 'delete' else ''}{e['path']}" for e in plan["entries"])
    return "\n".join(lines) + "\n"


def _inside(folder, parent):
    folder, parent = os.path.realpath(folder), os.path.realpath(parent)
    return folder == parent or folder.startswith(parent + os.sep)


def write_plan(plan_dir, wiki_dir, plan):
    """Write the plan folder: plan.json, diff.patch, summary.txt, after/<library path>."""
    if _inside(plan_dir, wiki_dir):
        raise LibraryToolError("the plan folder must be outside the library")
    if os.path.exists(plan_dir):
        raise LibraryToolError(f"the plan folder already exists: {plan_dir}")
    os.makedirs(os.path.join(plan_dir, "after"))
    for path, data in plan["_after"].items():
        target = os.path.join(plan_dir, "after", path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as handle:
            handle.write(data)
    document = {key: value for key, value in plan.items() if key != "_after"}
    with open(os.path.join(plan_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
    if "review" in plan:
        with open(os.path.join(plan_dir, "review.json"), "w", encoding="utf-8") as handle:
            json.dump(plan["review"], handle, indent=2, sort_keys=True)
    with open(os.path.join(plan_dir, "diff.patch"), "wb") as handle:
        handle.write(_bytes(_diff_text(wiki_dir, plan)))
    with open(os.path.join(plan_dir, "summary.txt"), "w", encoding="utf-8") as handle:
        handle.write(_summary_text(plan))


def load_plan(plan_dir):
    """Read a plan folder back, and refuse one that is not what was written."""
    try:
        with open(os.path.join(plan_dir, "plan.json"), encoding="utf-8") as handle:
            plan = json.load(handle)
        entries = plan["entries"]
        expected = _plan_id(plan["base"], plan["transforms"], entries, plan["units"], plan.get("groups"))
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise LibraryToolError(f"cannot read the plan in {plan_dir}: {err}") from err
    if plan.get("plan_id") != expected:
        raise LibraryToolError("the plan was changed after it was made (its id no longer matches)")
    after = {}
    for entry in entries:
        path = _check_path(entry.get("path"))
        if entry.get("action") not in ("edit", "delete"):
            raise LibraryToolError(f"the plan has an unknown action for {path}", "bad_path")
        if entry["action"] == "delete":
            continue
        try:
            data = _read_bytes(os.path.join(plan_dir, "after", path))
        except OSError as err:
            raise LibraryToolError(f"the plan is missing its new page {path}: {err}") from err
        if _sha256(data) != entry["after_sha256"]:
            raise LibraryToolError(f"the new page {path} was changed after the plan was made")
        after[path] = data
    plan["_after"] = after
    return plan


# ── Checks that a change did what it said ─────────────────────────────────

def _body_start(text):
    """Index of the first body line: after the closing line, glued or not."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return 0
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---" or GLUED_FIELD.match(line):
            return index + 1
        if line.startswith("#"):
            return 0
    return 0


def _headers_invariant(before_text, after_text):
    """Same fields, a header that now closes, and a byte-identical body."""
    index = _index_module()
    before_fields, _ = index.front_matter(before_text)
    after_fields, after_closed = index.front_matter(after_text)
    before_body = "\n".join(before_text.split("\n")[_body_start(before_text):])
    after_body = "\n".join(after_text.split("\n")[_body_start(after_text):])
    return before_fields == after_fields and after_closed and before_body == after_body


INVARIANTS = {"headers": _headers_invariant}


def _headers_plan_check(plan, wiki_dir, originals):
    for entry in plan["entries"]:
        path = entry["path"]
        if not INVARIANTS["headers"](_text(originals[path]),
                                     _text(_read_bytes(os.path.join(wiki_dir, path)))):
            raise LibraryToolError(f"{path} failed the headers check after writing", "validation_failed")


# transform name -> check(plan, wiki_dir, originals) run after writing; raises on a bad result
PLAN_CHECKS = {"headers": _headers_plan_check}


# ── Approval ──────────────────────────────────────────────────────────────

def _stamp(now):
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def approve_plan(plan_dir, approver, now, note=""):
    """Record that a named person said yes to exactly this plan."""
    approver = (approver or "").strip()
    if not approver:
        raise LibraryToolError("an approval needs the approver's name", "no_approver")
    plan = load_plan(plan_dir)
    with open(os.path.join(plan_dir, "approval.json"), "w", encoding="utf-8") as handle:
        json.dump({"plan_id": plan["plan_id"], "approver": approver,
                   "note": note, "at": _stamp(now)}, handle, indent=2)
    return plan["plan_id"]


def _require_approval(plan_dir, plan):
    try:
        with open(os.path.join(plan_dir, "approval.json"), encoding="utf-8") as handle:
            approval = json.load(handle)
        ok = approval["plan_id"] == plan["plan_id"] and str(approval["approver"]).strip()
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise LibraryToolError("this plan has no approval for its current id", "not_approved")
    return approval


# ── When the library may be written ───────────────────────────────────────

# UTC minutes [start, end). The library's other writers run at 03:38 (Mondays),
# 04:35, 04:45, 05:30, 05:45, 09:45, 13:45 and 17:45; these windows keep clear
# of each by at least 10 minutes, and clear of the GitHub quiet windows too.
WRITE_WINDOWS = ((6 * 60 + 45, 9 * 60 + 30), (10 * 60, 13 * 60 + 30))


def in_write_window(now):
    minute = now.hour * 60 + now.minute
    return any(start <= minute < end for start, end in WRITE_WINDOWS)


# ── Writing safely ────────────────────────────────────────────────────────

LOCK_NAME = "wiki-daily-sync.lock"


class _LibraryLock:
    """The lock the library's own sync job takes, held without waiting."""

    def __init__(self, wiki_dir):
        git_dir = os.path.join(wiki_dir, ".git")
        if not os.path.isdir(git_dir):
            raise LibraryToolError("the library is not a git checkout", "no_git")
        self._path = os.path.join(git_dir, LOCK_NAME)
        self._handle = None

    def __enter__(self):
        self._handle = open(self._path, "a+")
        try:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            self._handle.close()
            raise LibraryToolError(
                "the library is busy: its sync job holds the lock; try later", "busy") from err
        return self

    def __exit__(self, *exc):
        fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        self._handle.close()


def _write_atomic(wiki_dir, path, data):
    """Write through a temp file beside the page's own folder and rename it in.

    The temp file lives inside .git, so no other job's ``git add -A`` can pick
    up a half-written page; the rename is one step.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=os.path.join(wiki_dir, ".git"), prefix="library-tool-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        if os.path.exists(path):
            shutil.copymode(path, temp)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.remove(temp)
        raise


def _restore(wiki_dir, backup_dir, paths):
    for path in paths:
        _write_atomic(wiki_dir, os.path.join(wiki_dir, path),
                      _read_bytes(os.path.join(backup_dir, path)))


def _git_run(wiki_dir, *args):
    return subprocess.run(["git", "-C", wiki_dir, *args], capture_output=True, text=True)


def _count_pages(wiki_dir):
    return len(library_pages(wiki_dir))


def apply_plan(plan_dir, wiki_dir, backup_root, now):
    """Write an approved plan into the library. All of it, or none of it."""
    plan = load_plan(plan_dir)
    _require_approval(plan_dir, plan)
    plan_id = plan["plan_id"]
    run_dir = os.path.join(backup_root, plan_id)
    if os.path.exists(os.path.join(run_dir, "apply.json")):
        raise LibraryToolError("this plan was already applied", "already_applied")
    _check_ramp(backup_root, plan)
    if not in_write_window(now):
        raise LibraryToolError(
            f"{_stamp(now)} is outside the quiet windows for writing the library", "outside_window")
    paths = [entry["path"] for entry in plan["entries"]]
    with _LibraryLock(wiki_dir):
        dirty = _git_run(wiki_dir, "status", "--porcelain", "--", *paths).stdout.splitlines()
        if dirty:
            raise LibraryToolError(
                "these planned files have changes nobody has committed yet (another writer's work, "
                "left for the next sync): " + ", ".join(line[3:] for line in dirty[:5]), "page_dirty")
        for entry in plan["entries"]:
            current = _read_if_there(wiki_dir, entry["path"])
            if current is None or _sha256(current) != entry["before_sha256"]:
                raise LibraryToolError(
                    f"{entry['path']} is not as it was when the plan was made", "page_changed")
        backup_dir = os.path.join(run_dir, "backup")
        os.makedirs(backup_dir, exist_ok=True)
        originals = {}
        for path in paths:
            originals[path] = _read_bytes(os.path.join(wiki_dir, path))
            target = os.path.join(backup_dir, path)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(originals[path])
        with open(os.path.join(run_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"plan_id": plan_id, "pages": {p: _sha256(d) for p, d in originals.items()}},
                      handle, indent=2, sort_keys=True)
        pages_before = _count_pages(wiki_dir)
        try:
            for entry in plan["entries"]:
                target = os.path.join(wiki_dir, entry["path"])
                if entry["action"] == "delete":
                    os.remove(target)
                else:
                    _write_atomic(wiki_dir, target, plan["_after"][entry["path"]])
            _validate(wiki_dir, plan, originals, pages_before)
        except BaseException:
            _restore(wiki_dir, backup_dir, paths)
            raise
        added = _git_run(wiki_dir, "add", "-A", "--", *paths)
        done = _git_run(wiki_dir, "commit", "-q", "-m", f"library cleanup {plan_id[:12]}", "--", *paths) \
            if added.returncode == 0 else added
        if done.returncode != 0:
            _git_run(wiki_dir, "reset", "-q", "HEAD", "--", *paths)
            _restore(wiki_dir, backup_dir, paths)
            raise LibraryToolError(f"git could not commit the change: {done.stderr.strip()}",
                                   "commit_failed")
        commit = _git_head(wiki_dir)
        with open(os.path.join(run_dir, "apply.json"), "w", encoding="utf-8") as handle:
            json.dump({"plan_id": plan_id, "commit": commit, "at": _stamp(now),
                       "pages": paths, "transforms": plan["transforms"], "units": plan["units"],
                       "after": {e["path"]: e["after_sha256"] for e in plan["entries"]}},
                      handle, indent=2, sort_keys=True)
        _ramp_record(backup_root, plan, plan["units"])
    return {"plan_id": plan_id, "commit": commit, "pages": len(paths)}


def _validate(wiki_dir, plan, originals, pages_before):
    for entry in plan["entries"]:
        path = entry["path"]
        data = _read_if_there(wiki_dir, path)
        if entry["action"] == "delete":
            if data is not None:
                raise LibraryToolError(f"{path} is still there after removal", "validation_failed")
        elif data is None or _sha256(data) != entry["after_sha256"]:
            raise LibraryToolError(f"{path} does not read back as planned", "validation_failed")
    for transform in plan["transforms"]:
        PLAN_CHECKS[transform](plan, wiki_dir, originals)
    removed = sum(1 for entry in plan["entries"]
                  if entry["action"] == "delete" and entry["path"].startswith("repos/")
                  and entry["path"].count("/") == 1)
    if _count_pages(wiki_dir) != pages_before - removed:
        raise LibraryToolError("the number of pages is not what the plan says", "validation_failed")


# ── The 20 / 200 / all ramp ───────────────────────────────────────────────

def _ramp_path(backup_root):
    return os.path.join(backup_root, "ramp.json")


def _ramp_load(backup_root):
    try:
        with open(_ramp_path(backup_root), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _ramp_save(backup_root, data):
    os.makedirs(backup_root, exist_ok=True)
    with open(_ramp_path(backup_root), "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)


def _ramp_key(plan):
    return ",".join(plan["transforms"])


def _check_ramp(backup_root, plan):
    """A batch may only be as big as the clean batches before it have earned."""
    proven = max(_ramp_load(backup_root).get(_ramp_key(plan), {}).values(), default=0)
    allowed = HARD_CEILING
    for needed, size in RAMP_STEPS:
        if proven < needed:
            allowed = size
            break
    count = plan["units"]
    if count > allowed:
        raise LibraryToolError(
            f"this batch has {count} pages but only {allowed} are allowed until a clean "
            f"batch of {allowed} has gone in (proven so far: {proven})", "over_ramp")


def _ramp_record(backup_root, plan, count):
    data = _ramp_load(backup_root)
    data.setdefault(_ramp_key(plan), {})[plan["plan_id"]] = count
    _ramp_save(backup_root, data)


def _ramp_forget(backup_root, transforms, plan_id):
    data = _ramp_load(backup_root)
    data.get(",".join(transforms), {}).pop(plan_id, None)
    _ramp_save(backup_root, data)


# ── Undo ──────────────────────────────────────────────────────────────────

def _undo_sets(wiki_dir, apply_record, manifest):
    restore, diverged = [], []
    for name in apply_record["pages"]:
        data = _read_if_there(wiki_dir, name)
        current = None if data is None else _sha256(data)
        (restore if current == apply_record["after"][name] else diverged).append(name)
    return sorted(restore), sorted(diverged)


def undo_plan(plan_id, wiki_dir, backup_root, now, dry_run=True):
    """Put the backed-up pages back. A page changed since is listed, not touched."""
    run_dir = os.path.join(backup_root, plan_id)
    try:
        with open(os.path.join(run_dir, "apply.json"), encoding="utf-8") as handle:
            record = json.load(handle)
        with open(os.path.join(run_dir, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as err:
        raise LibraryToolError(f"plan {plan_id[:12]} was never applied here: {err}",
                               "not_applied") from err
    if os.path.exists(os.path.join(run_dir, "undo.json")):
        raise LibraryToolError("this plan was already undone", "already_undone")
    restore, diverged = _undo_sets(wiki_dir, record, manifest)
    if dry_run:
        return {"plan_id": plan_id, "restore": restore, "diverged": diverged, "dry_run": True}
    if not in_write_window(now):
        raise LibraryToolError(
            f"{_stamp(now)} is outside the quiet windows for writing the library", "outside_window")
    with _LibraryLock(wiki_dir):
        restore, diverged = _undo_sets(wiki_dir, record, manifest)
        if not restore:
            raise LibraryToolError("no page can be put back: all have changed since", "nothing_to_undo")
        backup_dir = os.path.join(run_dir, "backup")
        current = {name: _read_if_there(wiki_dir, name) for name in restore}
        _restore(wiki_dir, backup_dir, restore)
        paths = list(restore)
        bad = [n for n in restore
               if _sha256(_read_bytes(os.path.join(wiki_dir, n))) != manifest["pages"][n]]
        added = _git_run(wiki_dir, "add", "-A", "--", *paths)
        done = _git_run(wiki_dir, "commit", "-q", "-m", f"library undo {plan_id[:12]}", "--", *paths) \
            if added.returncode == 0 and not bad else added
        if bad or done.returncode != 0:
            _git_run(wiki_dir, "reset", "-q", "HEAD", "--", *paths)
            for name, data in current.items():
                if data is None:
                    if os.path.exists(os.path.join(wiki_dir, name)):
                        os.remove(os.path.join(wiki_dir, name))
                else:
                    _write_atomic(wiki_dir, os.path.join(wiki_dir, name), data)
            raise LibraryToolError("the undo could not be completed and was rolled back",
                                   "commit_failed")
        with open(os.path.join(run_dir, "undo.json"), "w", encoding="utf-8") as handle:
            json.dump({"plan_id": plan_id, "commit": _git_head(wiki_dir), "at": _stamp(now),
                       "restored": restore, "diverged": diverged}, handle, indent=2)
        _ramp_forget(backup_root, record["transforms"], plan_id)
    return {"plan_id": plan_id, "restore": restore, "diverged": diverged, "dry_run": False}


# ── Merging duplicate pages (item 1) ──────────────────────────────────────

DEFAULTS = {"what_we_did": ("", "---"), "adoption_status": ("", "evaluated")}
LINK = re.compile(r"\[\[([^\]\|#\n]+?)([|#][^\]\n]*)?\]\]")
TOTAL = re.compile(r"(Total repository briefs:[ \t]*)[\d,]+")
INDEX_FILES = ("repos/index.md", "_meta/repo-index.md")
_LABEL = re.compile(r"^\*\*[^*\n]{1,40}:?\*\*:?")
_HEAD = re.compile(r"^(# |## (Summary|What it is|Why it matters|Classification rationale|Links|Description)$)")
_TEMPLATE = re.compile(r"^(Why it matters|Classification|Description|Source|Score|Upstream|Index)\b"
                       r"|^- (Upstream|Index):|^\(Description truncated|^\*\*(ADOPT|EXTRACT|INSPIRATION|FORK/PRODUCT|PLUGIN/SKILL)")


def _header_span(text):
    """(first, closing) line indexes of a closed header, or None."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return 0, index
    return None


def _raw_field(text, key):
    span = _header_span(text)
    if span is None:
        return None
    for line in text.split("\n")[span[0] + 1:span[1]]:
        if line.startswith(f"{key}:"):
            return line
    return None


def _field_value(text, key):
    line = _raw_field(text, key)
    if line is None:
        return ""
    return line.split(":", 1)[1].strip().strip("\"'")


def _set_field(text, key, new_line):
    """Replace the header line for key, or add it just before the closing marker."""
    lines = text.split("\n")
    span = _header_span(text)
    for index in range(span[0] + 1, span[1]):
        if lines[index].startswith(f"{key}:"):
            lines[index] = new_line
            return "\n".join(lines)
    lines.insert(span[1], new_line)
    return "\n".join(lines)


def _body_lines(text):
    lines = text.split("\n")
    span = _header_span(text)
    return lines[span[1] + 1:] if span else lines


def _generated(lines):
    """Stripped body lines that the radar or librarian template writes, so losing one loses nothing."""
    out, prev_generated, seen_prose = set(), False, False
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if _HEAD.match(s) or _LABEL.match(s) or _TEMPLATE.match(s):
            out.add(s)
            prev_generated = True
            continue
        if prev_generated and not s.startswith(("- ", "[[", "#")):
            out.add(s)  # the one value line after a generated label or heading
        elif not seen_prose and not s.startswith(("- ", "[[")):
            out.add(s)  # the description paragraph: a field, kept as the newest version
        seen_prose = seen_prose or not s.startswith(("- ", "[["))
        prev_generated = False
    return out


def _lost_raw(survivor_text, dropped_text):
    """The dropped page's own lines (as written) that the survivor lacks and no template writes."""
    have = {l.strip() for l in _body_lines(survivor_text) if l.strip()}
    skip = _generated(_body_lines(dropped_text))
    return [l.rstrip() for l in _body_lines(dropped_text)
            if l.strip() and l.strip() not in have and l.strip() not in skip]


def _lost_lines(survivor_text, dropped_text):
    return [l.strip() for l in _lost_raw(survivor_text, dropped_text)]


EARLIER_TEXT = "Earlier text of this page"


def _join_extra(survivor, dropped, removed):
    """Append each dropped page's extra lines under "## Merged from <removed page>". Returns (text, headings).

    Lines from a removed page go under "Merged from <that page>". Lines from the surviving file's own
    earlier text (it lost to a newer page) go under "Earlier text of this page", never under a page name.
    """
    joined = []
    for name, text in dropped:
        label = name if name in removed else EARLIER_TEXT
        extra, seen = [], set()
        for line in _lost_raw(survivor, text):
            if line.strip() not in seen:
                seen.add(line.strip())
                extra.append(line)
        if extra:
            survivor = survivor.rstrip("\n") + f"\n\n## {label if label == EARLIER_TEXT else 'Merged from ' + label}\n\n" + "\n".join(extra) + "\n"
            joined.append(label)
    return survivor, joined


def _stem(path):
    return os.path.splitext(os.path.basename(path))[0]


def _wiki_pages(wiki_dir):
    """Every .md file in the library repo outside .git, as relative paths with forward slashes."""
    found = []
    for root, dirs, files in os.walk(wiki_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            if name.endswith(".md"):
                found.append(os.path.relpath(os.path.join(root, name), wiki_dir).replace(os.sep, "/"))
    return found


def _repo_link_stem(target):
    """The page stem a link names, or None when its folder prefix says it is not a repos/ page."""
    prefix, _, base = target.strip().rpartition("/")
    if prefix and prefix.lower() != "repos":
        return None
    return (base[:-3] if base.lower().endswith(".md") else base).lower()


# A Markdown link to a .md page: [text](path.md) or [text](path.md#part). Websites never match.
MD_LINK = re.compile(r"(\]\()([^()\s#:]+?\.md)(#[^()\s]*)?(\))", re.I)


def _md_link_parts(target):
    """(kept prefix, stem) for a Markdown link to a repos/ page, or None. ./ and ../ lead-ins are kept."""
    stripped = re.sub(r"^(?:\.\.?/)+", "", target)
    lead = target[:len(target) - len(stripped)]
    prefix, _, base = stripped.rpartition("/")
    if prefix and prefix.lower() != "repos":
        return None
    return lead + (prefix + "/" if prefix else ""), base[:-3]


def _markdown_lines(text):
    """Yield (line, is_prose), preserving standalone fenced code blocks verbatim."""
    fence = ""
    for line in text.split("\n"):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            yield line, False
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            fence = marker[1]
            yield line, False
        else:
            yield line, True


def _rewrite_links(text, targets):
    """Point [[removed]] and [text](removed.md) links at the survivor.
    targets: {lower stem: survivor stem}. Returns (text, count)."""
    count = [0]

    def swap(match):
        target = match.group(1).strip()
        prefix, _, base = target.rpartition("/")
        if prefix and prefix.lower() != "repos":
            return match.group(0)
        suffix = ".md" if base.lower().endswith(".md") else ""
        stem = base[:-3] if suffix else base
        new = targets.get(stem.lower())
        if new is None or new == stem:
            return match.group(0)
        count[0] += 1
        return f"[[{prefix + '/' if prefix else ''}{new}{suffix}{match.group(2) or ''}]]"

    def swap_md(match):
        parts = _md_link_parts(match.group(2))
        if parts is None:
            return match.group(0)
        lead, stem = parts
        new = targets.get(stem.lower())
        if new is None or new == stem:
            return match.group(0)
        count[0] += 1
        return f"{match.group(1)}{lead}{new}.md{match.group(3) or ''}{match.group(4)}"

    result = "\n".join(MD_LINK.sub(swap_md, LINK.sub(swap, line)) if prose else line
                       for line, prose in _markdown_lines(text))
    return result, count[0]


def _index_line_stem(line):
    """The page an index row (| ... [[x]]) or list line (- [t](x.md)) is for, as written, or None."""
    if line.startswith("|"):
        match = re.search(r"\[\[([^\]\|#\n]+?)(?:[|#][^\]\n]*)?\]\]", line)
        return match.group(1).strip().rpartition("/")[2].removesuffix(".md") if match else None
    if line.lstrip().startswith(("- ", "* ")):
        match = MD_LINK.search(line)
        parts = _md_link_parts(match.group(2)) if match else None
        return parts[1] if parts else None
    return None


def _fix_index_rows(text, targets):
    """Drop a row or list line for a removed page when the survivor has one; else point it at the survivor.
    Stems compare as written, so a case-variant page's row goes only when the survivor's own row exists."""
    lines = list(_markdown_lines(text))
    have = {_index_line_stem(line) for line, prose in lines if prose} - {None}
    out = []
    for line, prose in lines:
        stem = _index_line_stem(line) if prose else None
        new = targets.get(stem.lower()) if stem else None
        if new is not None and new != stem and new in have:
            continue
        out.append(line)
    return "\n".join(out)


def plan_merge(wiki_dir, now, limit=None, min_age_days=MIN_AGE_DAYS, keep=None):
    """Plan the merge of duplicate pages. Writes nothing.

    ``keep`` names one page: only its group is planned, that page survives under its own name, and
    where the pages disagree (status, what was done) the kept page's values win - a person chose it.
    """
    if limit is not None and limit > HARD_CEILING:
        raise LibraryToolError(f"a plan may not hold more than {HARD_CEILING} pages")
    index = _index_module()
    youngest = (now - timedelta(days=min_age_days)).date()
    names = library_pages(wiki_dir)
    texts = {n: _text(_read_bytes(os.path.join(wiki_dir, "repos", n))) for n in names}
    by_key = {}
    for name in names:
        record = index.library_page(name, texts[name])
        if record is not None:
            by_key.setdefault(record[0], []).append(name)
    skipped, review, plans = {"too_new": 0, "over_limit": 0}, [], {}
    if keep is not None and keep not in names:
        raise LibraryToolError(f"no library page is called {keep}", "no_page")
    for key in sorted(k for k, v in by_key.items() if len(v) > 1):
        pages = sorted(by_key[key])
        if keep is not None and keep not in pages:
            continue
        fixed = {n: repair_header(texts[n]) for n in pages}
        fields = {n: index.front_matter(fixed[n])[0] for n in pages}
        days = [fields[n].get("created", "")[:10] for n in pages]
        if any(d >= youngest.isoformat() for d in days if d):
            skipped["too_new"] += 1
            continue
        slug = key.replace("/", "-") + ".md"
        if keep is not None:
            canonical = keep
        elif slug in pages:
            canonical = slug
        else:
            variants = sorted((n for n in pages if n.lower() == slug),
                              key=lambda n: (fields[n].get("created", ""), n))
            if not variants:
                review.append({"key": key, "pages": pages, "reason": "no_canonical"})
                continue
            canonical = variants[0]
        source = keep if keep is not None else max(
            pages, key=lambda n: (fields[n].get("updated", ""), fields[n].get("created", ""), n == canonical))
        survivor = fixed[source]
        reason = None
        for field in ("what_we_did", "adoption_status"):
            values = {_field_value(fixed[n], field) for n in pages} - set(DEFAULTS[field])
            if len(values) > 1 and keep is None:
                reason = f"conflict_{field}"
                break
            if values and _field_value(survivor, field) in DEFAULTS[field]:
                donor = next(n for n in pages if _field_value(fixed[n], field) in values)
                survivor = _set_field(survivor, field, _raw_field(fixed[donor], field))
        joined = []
        if reason is None:
            survivor, joined = _join_extra(survivor, [(n, fixed[n]) for n in sorted(pages) if n != source],
                                           [n for n in pages if n != canonical])
        if reason:
            review.append({"key": key, "pages": pages, "reason": reason})
            continue
        removed = [n for n in pages if n != canonical]
        survivor = _set_field(survivor, "created", f"created: {min(d for d in days if d) if any(days) else ''}"
                              if any(days) else _raw_field(survivor, "created") or "created: ")
        survivor = _set_field(survivor, "merged_from", f"merged_from: [{', '.join(removed)}]")
        plans[key] = {"key": key, "survivor": f"repos/{canonical}", "source": f"repos/{source}",
                      "removed": [f"repos/{n}" for n in removed], "joined": joined, "text": survivor}
    keys = sorted(plans)
    if limit is not None and len(keys) > limit:
        skipped["over_limit"] = len(keys) - limit
        keys = keys[:limit]
    # Checked on the batch actually chosen: a page whose own group falls outside the limit stays.
    # A removed stem that some page staying in the library also answers to would change what its links mean,
    # and two groups removing pages that answer to the same name would fight over one link.
    while True:
        removed_paths = {p for k in keys for p in plans[k]["removed"]}
        staying = {_stem(p).lower() for p in _wiki_pages(wiki_dir) if p not in removed_paths}
        owners = {}
        for k in keys:
            for p in plans[k]["removed"]:
                owners.setdefault(_stem(p).lower(), set()).add(k)
        clash = [k for k in keys if any((_stem(p).lower() in staying
                                         and _stem(p).lower() != _stem(plans[k]["survivor"]).lower())
                                        or len(owners[_stem(p).lower()]) > 1
                                        for p in plans[k]["removed"])]
        if not clash:
            break
        for k in clash:
            review.append({"key": k, "pages": sorted(os.path.basename(p) for p in
                                                       plans[k]["removed"] + [plans[k]["survivor"]]),
                           "reason": "link_collision"})
        keys = [k for k in keys if k not in clash]
    targets = {_stem(p).lower(): _stem(plans[k]["survivor"]) for k in keys for p in plans[k]["removed"]}
    removed_paths = {p for k in keys for p in plans[k]["removed"]}
    changes = {p: None for p in removed_paths}
    for k in keys:
        changes[plans[k]["survivor"]] = plans[k]["text"]
    total = len(names) - len(removed_paths)
    links = 0
    if keys:
        for path in _wiki_pages(wiki_dir):
            if path in removed_paths:
                continue
            text = changes.get(path) if changes.get(path) is not None else _text(_read_bytes(os.path.join(wiki_dir, path)))
            new = text
            if path in INDEX_FILES:
                new = TOTAL.sub(lambda m: f"{m.group(1)}{total:,}", _fix_index_rows(new, targets))
            new, count = _rewrite_links(new, targets)
            links += count
            if new != text or path in changes:
                changes[path] = _bytes(new) if isinstance(new, str) else new
    changes = {p: (_bytes(v) if isinstance(v, str) else v) for p, v in changes.items()}
    groups = [{"key": k, "survivor": plans[k]["survivor"], "removed": sorted(plans[k]["removed"]),
               "source": plans[k]["source"], "joined": plans[k]["joined"],
               **({"kept_by_person": True} if keep is not None else {})} for k in keys]
    plan = make_plan(wiki_dir, ["merge"], changes, skipped, units=len(keys), groups=groups)
    plan["review"] = sorted(review, key=lambda r: (r["reason"], r["key"]))
    plan["stats"] = {"groups": len(keys), "removed": len(removed_paths), "links_rewritten": links}
    return plan


def _merge_plan_check(plan, wiki_dir, originals):
    """After writing: one page per merged repo, links and totals follow, nothing from a group lost."""
    index = _index_module()

    def bad(message):
        raise LibraryToolError(message, "validation_failed")

    removed_stems = {}
    link_map = {_stem(p).lower(): _stem(g["survivor"]) for g in plan.get("groups", []) for p in g["removed"]}
    for group in plan.get("groups", []):
        survivor = _text(_read_bytes(os.path.join(wiki_dir, group["survivor"])))
        fields, closed = index.front_matter(survivor)
        if not closed:
            bad(f"{group['survivor']} does not close its header")
        names = sorted(os.path.basename(p) for p in group["removed"])
        if _field_value(survivor, "merged_from") != "[" + ", ".join(names) + "]":
            bad(f"{group['survivor']} does not name the pages it came from")
        own = os.path.basename(group["survivor"])
        for label in re.findall(r"^## (?:Merged from (.*)|(Earlier text of this page.*))$", survivor, re.M):
            merged, earlier = label
            if earlier:
                if earlier != EARLIER_TEXT:
                    bad(f"{group['survivor']} has an unknown heading: {earlier}")
            elif merged not in {os.path.basename(r) for r in group["removed"]} or merged == own:
                bad(f"{group['survivor']} has a heading that does not name one removed page: {merged}")
        olds = [_text(originals[p]) for p in group["removed"] + [group["survivor"]]]
        olds = [repair_header(t) for t in olds]
        for old_text in olds:
            for line in _lost_raw(survivor, old_text):
                if _rewrite_links(line, link_map)[0].strip() not in {l.strip() for l in _body_lines(survivor)}:
                    bad(f"{group['survivor']} lost this line from a merged page: {line.strip()[:80]}")
        created = [_field_value(t, "created") for t in olds if _field_value(t, "created")]
        if created and fields.get("created", "") != min(created):
            bad(f"{group['survivor']} did not keep the earliest created date")
        for field in ("what_we_did", "adoption_status"):
            kept = _field_value(survivor, field)
            if group.get("kept_by_person") and kept not in DEFAULTS[field]:
                # A person chose this page: its own value stands, and it must be one the group had.
                if kept not in {_field_value(old, field) for old in olds}:
                    bad(f"{group['survivor']} has a {field} none of its pages had")
                continue
            for old in olds:
                value = _field_value(old, field)
                if value not in DEFAULTS[field] and kept != value:
                    bad(f"{group['survivor']} lost its {field}")
        for path in group["removed"]:
            removed_stems[_stem(path).lower()] = _stem(group["survivor"])
    count = len(library_pages(wiki_dir))
    for path in _wiki_pages(wiki_dir):
        text = _text(_read_bytes(os.path.join(wiki_dir, path)))
        link_text = "\n".join(line for line, prose in _markdown_lines(text) if prose)
        for match in LINK.finditer(link_text):
            stem = _repo_link_stem(match.group(1))
            wanted = removed_stems.get(stem)
            if wanted is not None and match.group(1).strip().rpartition("/")[2].removesuffix(".md") != wanted:
                bad(f"{path} still links to a removed page: [[{match.group(1).strip()}]]")
        for match in MD_LINK.finditer(link_text):
            parts = _md_link_parts(match.group(2))
            if parts is None:
                continue
            wanted = removed_stems.get(parts[1].lower())
            if wanted is not None and parts[1] != wanted:
                bad(f"{path} still links to a removed page: ({match.group(2)})")
        if path in INDEX_FILES:
            for found in TOTAL.finditer(text):
                if found.group(0).split(":")[1].strip() != f"{count:,}":
                    bad(f"{path} says {found.group(0)!r} but the library holds {count:,} pages")


PLAN_CHECKS["merge"] = _merge_plan_check


# ── Finding a page by repo name (the contract the approval handler follows) ─

def find_page(repos_dir, full_name):
    """The one page for owner/name: its canonical owner-name stem or its title, no substring match.

    Returns None when nothing matches and raises ``ambiguous`` when two pages do.
    """
    index = _index_module()
    wanted = full_name.strip().lower()
    stem = wanted.replace("/", "-")
    hits = []
    for name in sorted(os.listdir(repos_dir)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(repos_dir, name)
        record = index.library_page(name, _text(_read_bytes(path)))
        if name[:-3].lower() == stem or (record is not None and record[0] == wanted):
            hits.append(path)
    if len(hits) > 1:
        raise LibraryToolError(f"{full_name} matches {len(hits)} pages: {[os.path.basename(h) for h in hits]}",
                               "ambiguous")
    return hits[0] if hits else None


# ── Reading a day's kept list ─────────────────────────────────────────────

def kept_entries(text):
    """The kept list's entries as dicts, read the tag-safe way.

    Names, stars, language and each description come from the index script's
    ``kept_list_blocks``: a description belongs only to the entry directly above
    it, and a tag such as [NEW FIND] can never move one onto another repo. The
    rest of each entry line (name as written, classification, score, url) is
    read here from the same lines, in the same order.
    """
    index = _index_module()
    blocks = index.kept_list_blocks(text)
    lines = []
    for line in text.splitlines():
        match = index.REPO_LINE.match(line)
        if match and index.repo_key(match.group(1)) is not None:
            lines.append(match)
    if len(lines) != len(blocks):
        raise LibraryToolError("the kept list reader and the entry reader disagree", "reader_mismatch")
    out = []
    for match, (key, fields) in zip(lines, blocks):
        extra = {}
        for part in match.group(2).split("|"):
            name, _, value = part.strip().partition(":")
            extra[name.strip()] = value.strip()
        try:
            score = float(extra.get("score", ""))
        except ValueError:
            score = None
        out.append({"name": match.group(1).strip(), "key": key, "stars": fields["stars"],
                    "language": fields["language"], "classification": extra.get("classification", ""),
                    "score": score, "url": extra.get("url", ""), "description": fields["description"]})
    return out


# ── Command line ──────────────────────────────────────────────────────────

USAGE = f"""Usage: {SCRIPT_NAME} plan --wiki DIR --out PLANDIR --transforms NAME[,NAME] [--limit N] [--keep PAGE.md]
       {SCRIPT_NAME} approve PLANDIR --by NAME [--note TEXT]
       {SCRIPT_NAME} apply PLANDIR --wiki DIR --backups DIR
       {SCRIPT_NAME} entries LISTFILE
       {SCRIPT_NAME} undo PLAN_ID --wiki DIR --backups DIR [--yes]

Commands:
  plan      Work out the changes and write a plan folder. Changes nothing else.
  approve   Record who said yes to exactly that plan.
  apply     Write an approved plan into the library, under its lock.
  entries   Print a day's kept list as JSON, descriptions on the right repos.
  undo      Put a plan's pages back. A dry run unless --yes is given.

Transforms: {", ".join(sorted(TRANSFORMS))}; merge (duplicate pages, on its own).
Writing happens only in the quiet windows, one batch at a time: 20 pages,
then up to 200, then the rest. DRY_RUN=1 prints one line and stops.
"""


def _parse(args):
    parser = argparse.ArgumentParser(prog=SCRIPT_NAME, add_help=False)
    sub = parser.add_subparsers(dest="command")
    plan = sub.add_parser("plan", add_help=False)
    plan.add_argument("--wiki", required=True)
    plan.add_argument("--out", required=True)
    plan.add_argument("--transforms", required=True)
    plan.add_argument("--limit", type=int)
    plan.add_argument("--keep")
    approve = sub.add_parser("approve", add_help=False)
    approve.add_argument("plan_dir")
    approve.add_argument("--by", required=True)
    approve.add_argument("--note", default="")
    apply_ = sub.add_parser("apply", add_help=False)
    apply_.add_argument("plan_dir")
    apply_.add_argument("--wiki", required=True)
    apply_.add_argument("--backups", required=True)
    entries = sub.add_parser("entries", add_help=False)
    entries.add_argument("list_file")
    undo = sub.add_parser("undo", add_help=False)
    undo.add_argument("plan_id")
    undo.add_argument("--wiki", required=True)
    undo.add_argument("--backups", required=True)
    undo.add_argument("--yes", action="store_true")
    return parser.parse_args(args)


def main(argv=None, now=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            parsed = _parse(args)
    except SystemExit:
        print(USAGE, file=sys.stderr)
        return 2
    if parsed.command is None:
        print(USAGE, file=sys.stderr)
        return 2
    if parsed.command == "entries":
        try:
            with open(parsed.list_file, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            print(json.dumps(kept_entries(text), indent=2, ensure_ascii=False))
        except OSError as err:
            print(f"cannot read {parsed.list_file}: {err.strerror or err}", file=sys.stderr)
            return 2
        except LibraryToolError as err:
            print(f"refused ({err.reason}): {err}", file=sys.stderr)
            return 3
        return 0
    if os.environ.get("DRY_RUN") == "1":
        print(f"{SCRIPT_NAME}: DRY_RUN=1, nothing done")
        return 0
    now = now or datetime.now(timezone.utc)
    try:
        if parsed.command == "plan":
            names = [n.strip() for n in parsed.transforms.split(",") if n.strip()]
            if "merge" in names and names != ["merge"]:
                raise LibraryToolError("merge is its own plan: name no other transform with it", "bad_command")
            if parsed.keep is not None and names != ["merge"]:
                raise LibraryToolError("--keep goes with the merge plan only", "bad_command")
            plan = (plan_merge(parsed.wiki, now=now, limit=parsed.limit, keep=parsed.keep) if names == ["merge"]
                    else plan_changes(parsed.wiki, names, now=now, limit=parsed.limit))
            write_plan(parsed.out, parsed.wiki, plan)
            print(_summary_text(plan), end="")
            print(f"plan folder: {parsed.out}")
        elif parsed.command == "approve":
            plan_id = approve_plan(parsed.plan_dir, parsed.by, now=now, note=parsed.note)
            print(f"approved plan {plan_id[:12]} by {parsed.by}")
        elif parsed.command == "apply":
            result = apply_plan(parsed.plan_dir, parsed.wiki, parsed.backups, now=now)
            print(f"applied {result['pages']} pages as commit {result['commit'][:12]} "
                  f"(undo: {SCRIPT_NAME} undo {result['plan_id']} ...)")
        else:
            report = undo_plan(parsed.plan_id, parsed.wiki, parsed.backups, now=now,
                               dry_run=not parsed.yes)
            if report["dry_run"]:
                print(f"dry run: would restore {len(report['restore'])} pages, "
                      f"{len(report['diverged'])} changed since and left alone; add --yes")
            else:
                print(f"restored {len(report['restore'])} pages, "
                      f"{len(report['diverged'])} left alone")
            for name in report["restore"]:
                print(f"  restore {name}")
            for name in report["diverged"]:
                print(f"  changed since, left alone: {name}")
    except LibraryToolError as err:
        print(f"refused ({err.reason or 'error'}): {err}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
