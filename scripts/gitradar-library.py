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

import difflib
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

PLAN_SCHEMA = 1
# The librarian files new pages every morning. A page this young is never
# touched, so the tool and the librarian cannot meet on the same file.
MIN_AGE_DAYS = 2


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

def _plan_id(base, transforms, entries):
    body = json.dumps({"base": base, "transforms": transforms, "entries": entries},
                      sort_keys=True, separators=(",", ":"))
    return _sha256(body.encode("utf-8"))


def plan_changes(wiki_dir, transforms, now, limit=None, min_age_days=MIN_AGE_DAYS):
    """Work out what the named transforms would change. Writes nothing."""
    unknown = [name for name in transforms if name not in TRANSFORMS]
    if unknown or not transforms:
        raise LibraryToolError(
            f"unknown transform {unknown or '(none given)'}; known: {sorted(TRANSFORMS)}")
    index = _index_module()
    youngest = (now - timedelta(days=min_age_days)).date()
    entries, after, skipped = [], {}, {"too_new": 0, "over_limit": 0}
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
        if changed == text:
            continue
        after_bytes = _bytes(changed)
        entries.append({"name": name, "action": "edit",
                        "before_sha256": _sha256(before_bytes),
                        "after_sha256": _sha256(after_bytes)})
        after[name] = after_bytes
    if limit is not None and len(entries) > limit:
        skipped["over_limit"] = len(entries) - limit
        entries = entries[:limit]
        after = {entry["name"]: after[entry["name"]] for entry in entries}
    base = _git_head(wiki_dir)
    return {"schema": PLAN_SCHEMA, "plan_id": _plan_id(base, list(transforms), entries),
            "base": base, "transforms": list(transforms), "entries": entries,
            "skipped": skipped, "_after": after}


def _diff_text(wiki_dir, plan):
    chunks = []
    for entry in plan["entries"]:
        name = entry["name"]
        before = _text(_read_bytes(os.path.join(wiki_dir, "repos", name))).splitlines(True)
        after = _text(plan["_after"][name]).splitlines(True)
        for lines in (before, after):
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n\\ No newline at end of file\n"
        chunks.extend(difflib.unified_diff(
            before, after, f"a/repos/{name}", f"b/repos/{name}"))
    return "".join(chunks)


def _summary_text(plan):
    skipped = plan["skipped"]
    lines = [
        f"Plan {plan['plan_id'][:12]}: {len(plan['entries'])} pages change "
        f"(transforms: {', '.join(plan['transforms'])}).",
        f"Left alone: {skipped['too_new']} pages under {MIN_AGE_DAYS} days old, "
        f"{skipped['over_limit']} over the limit.",
        f"Made from library commit {plan['base'] or '(not a git repo)'}.",
        "",
    ]
    lines.extend(f"  {entry['name']}" for entry in plan["entries"])
    return "\n".join(lines) + "\n"


def _inside(folder, parent):
    folder, parent = os.path.realpath(folder), os.path.realpath(parent)
    return folder == parent or folder.startswith(parent + os.sep)


def write_plan(plan_dir, wiki_dir, plan):
    """Write the plan folder: plan.json, diff.patch, summary.txt, after/<page>."""
    if _inside(plan_dir, wiki_dir):
        raise LibraryToolError("the plan folder must be outside the library")
    if os.path.exists(plan_dir):
        raise LibraryToolError(f"the plan folder already exists: {plan_dir}")
    os.makedirs(os.path.join(plan_dir, "after"))
    for name, data in plan["_after"].items():
        with open(os.path.join(plan_dir, "after", name), "wb") as handle:
            handle.write(data)
    document = {key: value for key, value in plan.items() if key != "_after"}
    with open(os.path.join(plan_dir, "plan.json"), "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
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
        expected = _plan_id(plan["base"], plan["transforms"], entries)
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise LibraryToolError(f"cannot read the plan in {plan_dir}: {err}") from err
    if plan.get("plan_id") != expected:
        raise LibraryToolError("the plan was changed after it was made (its id no longer matches)")
    after = {}
    for entry in entries:
        name = entry["name"]
        if name != os.path.basename(name) or not name.endswith(".md"):
            raise LibraryToolError(f"the plan names a page outside the library: {name!r}")
        try:
            data = _read_bytes(os.path.join(plan_dir, "after", name))
        except OSError as err:
            raise LibraryToolError(f"the plan is missing its new page {name}: {err}") from err
        if _sha256(data) != entry["after_sha256"]:
            raise LibraryToolError(f"the new page {name} was changed after the plan was made")
        after[name] = data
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


def _restore(wiki_dir, backup_dir, names):
    for name in names:
        _write_atomic(wiki_dir, os.path.join(wiki_dir, "repos", name),
                      _read_bytes(os.path.join(backup_dir, name)))


def _git_run(wiki_dir, *args):
    return subprocess.run(["git", "-C", wiki_dir, *args], capture_output=True, text=True)


def apply_plan(plan_dir, wiki_dir, backup_root, now):
    """Write an approved plan into the library. All of it, or none of it."""
    plan = load_plan(plan_dir)
    _require_approval(plan_dir, plan)
    plan_id = plan["plan_id"]
    run_dir = os.path.join(backup_root, plan_id)
    if os.path.exists(os.path.join(run_dir, "apply.json")):
        raise LibraryToolError("this plan was already applied", "already_applied")
    if not in_write_window(now):
        raise LibraryToolError(
            f"{_stamp(now)} is outside the quiet windows for writing the library", "outside_window")
    names = [entry["name"] for entry in plan["entries"]]
    with _LibraryLock(wiki_dir):
        for entry in plan["entries"]:
            path = os.path.join(wiki_dir, "repos", entry["name"])
            try:
                current = _sha256(_read_bytes(path))
            except OSError:
                current = None
            if current != entry["before_sha256"]:
                raise LibraryToolError(
                    f"{entry['name']} is not as it was when the plan was made", "page_changed")
        backup_dir = os.path.join(run_dir, "backup")
        os.makedirs(backup_dir, exist_ok=True)
        originals = {}
        for name in names:
            originals[name] = _read_bytes(os.path.join(wiki_dir, "repos", name))
            with open(os.path.join(backup_dir, name), "wb") as handle:
                handle.write(originals[name])
        with open(os.path.join(run_dir, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"plan_id": plan_id, "pages": {n: _sha256(d) for n, d in originals.items()}},
                      handle, indent=2, sort_keys=True)
        pages_before = len(library_pages(wiki_dir))
        try:
            for name in names:
                _write_atomic(wiki_dir, os.path.join(wiki_dir, "repos", name), plan["_after"][name])
            _validate(wiki_dir, plan, originals, pages_before)
        except BaseException:
            _restore(wiki_dir, backup_dir, names)
            raise
        paths = [f"repos/{name}" for name in names]
        added = _git_run(wiki_dir, "add", "--", *paths)
        done = _git_run(wiki_dir, "commit", "-q", "-m", f"library cleanup {plan_id[:12]}", "--", *paths) \
            if added.returncode == 0 else added
        if done.returncode != 0:
            _git_run(wiki_dir, "reset", "-q", "HEAD", "--", *paths)
            _restore(wiki_dir, backup_dir, names)
            raise LibraryToolError(f"git could not commit the change: {done.stderr.strip()}",
                                   "commit_failed")
        commit = _git_head(wiki_dir)
        with open(os.path.join(run_dir, "apply.json"), "w", encoding="utf-8") as handle:
            json.dump({"plan_id": plan_id, "commit": commit, "at": _stamp(now),
                       "pages": names, "transforms": plan["transforms"]}, handle, indent=2)
    return {"plan_id": plan_id, "commit": commit, "pages": len(names)}


def _validate(wiki_dir, plan, originals, pages_before):
    for entry in plan["entries"]:
        name = entry["name"]
        data = _read_bytes(os.path.join(wiki_dir, "repos", name))
        if _sha256(data) != entry["after_sha256"]:
            raise LibraryToolError(f"{name} does not read back as planned", "validation_failed")
        for transform in plan["transforms"]:
            if not INVARIANTS[transform](_text(originals[name]), _text(data)):
                raise LibraryToolError(
                    f"{name} failed the {transform} check after writing", "validation_failed")
    if len(library_pages(wiki_dir)) != pages_before:
        raise LibraryToolError("the number of pages changed", "validation_failed")
