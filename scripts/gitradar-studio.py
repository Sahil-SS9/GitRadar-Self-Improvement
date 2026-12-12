#!/usr/bin/env python3
"""GitRadar Studio: one local page for the daily finds, your ideas and the library.

    gitradar-studio.py serve [--port N] --settings PATH   serve the page on 127.0.0.1
    gitradar-studio.py data --settings PATH               print the page's data as JSON

Everything the page shows is read live from the files GitRadar already keeps: the daily radar
run, the run folders, the library pages, the idea briefs and the settings. Nothing is invented;
a value that is not there is sent as null and the page says "unknown".

What the page writes, and where:
  - a mark on a find goes through the radar's own outcome recorder (the file `mark` uses);
  - everything else the owner arranges (idea order and status, notes, collections, saved
    searches, read notifications, the page's own preferences) goes to one private studio file
    (`studio.state_path`, mode 600).

The server answers on the loopback address only. Every write needs the token the page was
served with, and every request must name this server as its host, so another web page open
in the same browser cannot write through it.
"""

import html
import importlib.util
import json
import os
import re
import secrets
import sys
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SCRIPT_NAME = os.path.basename(__file__)
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_RADAR_SCRIPT = os.path.join(_SCRIPT_DIR, "gitradar-discover.py")
WEB_DIR = os.path.normpath(os.path.join(_SCRIPT_DIR, "..", "studio", "web"))
ASSET_DIR = os.path.normpath(os.path.join(_SCRIPT_DIR, "..", "studio", "assets"))

FINDS_PER_DAY = 40
EARLIER_DAYS = 6
RUN_HISTORY_DAYS = 40
LIBRARY_LOADED = 600
STATE_MAX_BYTES = 4_000_000
BODY_MAX_BYTES = 4_000_000

# The page's four marks and the recorder's states they are written as.
MARK_TO_STATE = {"useful": "useful", "tried": "tried", "notforme": "irrelevant", "known": "already-known"}
STATE_TO_MARK = {state: mark for mark, state in MARK_TO_STATE.items()}

REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class StudioError(Exception):
    """A request the studio refuses, with the HTTP status to answer it with."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def load_radar_module():
    """Import the radar script with its settings checked (it reads --settings from sys.argv)."""
    spec = importlib.util.spec_from_file_location("gitradar_discover_for_studio", _RADAR_SCRIPT)
    if spec is None or spec.loader is None:
        raise SystemExit(f"{SCRIPT_NAME}: cannot load the radar script at {_RADAR_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def tidy(text):
    """The page's house style: no long dashes."""
    if not isinstance(text, str):
        return text
    return text.replace(" \u2014 ", ", ").replace("\u2014", ", ").replace("\u2013", "-")


# ── The daily radar ───────────────────────────────────────────────────────

RUN_HEAD = re.compile(r"\*\*GitHub Radar\*\* · (\d\d)/(\d\d)/(\d{4}) (\d\d:\d\d)")
RUN_COUNTS = re.compile(r"(\d+) repos · (?:(\d+) listed · )?(\d+) scored · (.*)")
RUN_CACHE = re.compile(r"\*\*Cache:\*\* (\d+) repos cached · (\d+) new API finds · (\d+) from trending")


def scan_head(lines):
    head = {}
    for line in lines:
        m = RUN_HEAD.match(line)
        if m:
            head["time"] = m.group(4)
        m = RUN_COUNTS.match(line)
        if m:
            head["repos"] = int(m.group(1))
            head["listed"] = int(m.group(2) or m.group(1))
            head["classes"] = {k: int(v) for v, k in re.findall(r"(\d+) ([A-Z/]+)", m.group(4))}
        m = RUN_CACHE.match(line)
        if m:
            head["cached"], head["newApi"], head["trending"] = map(int, m.groups())
    return head


def parse_repo_list(path, limit=None):
    """A run's repo list file: (header counts, rows in the order the run listed them)."""
    rows, current, head_lines = [], None, []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle):
            if number < 5:
                head_lines.append(line)
            if line.startswith("[REPO] "):
                if limit and len(rows) >= limit:
                    break
                parts = [p.strip() for p in line[7:].split(" | ")]
                fields = {}
                for part in parts[1:]:
                    if ":" in part:
                        key, value = part.split(":", 1)
                        fields[key] = value
                stars = fields.get("stars") or ""
                try:
                    score = float(fields["score"]) if fields.get("score") else None
                except ValueError:
                    score = None
                current = {"full_name": parts[0], "stars": int(stars) if stars.isdigit() else None,
                           "language": fields.get("lang") or None,
                           "classification": fields.get("classification"), "score": score,
                           "html_url": fields.get("url"), "description": "", "why": None}
                rows.append(current)
            elif current is not None and line.startswith("  Description:"):
                current["description"] = line.split(":", 1)[1].strip()
            elif current is not None and line.startswith("  Why it matters:"):
                current["why"] = line.split(":", 1)[1].strip()
    return scan_head(head_lines), rows


def run_list_file(folder):
    for name in ("github-radar-repos-daily.txt", "github-radar-repos.txt"):
        path = os.path.join(folder, name)
        if os.path.exists(path):
            return path
    return None


def todays_finds(data_dir):
    """The latest daily run's best finds, from the radar's own discoveries file."""
    doc = read_json(os.path.join(data_dir, "discoveries-daily.json"), {}) or {}
    repos = [r for r in doc.get("repos") or [] if isinstance(r, dict) and r.get("full_name")]
    day = (doc.get("collected_at") or "")[:10] or None
    repos.sort(key=lambda r: -(r.get("score") or 0))
    finds = []
    for r in repos[:FINDS_PER_DAY]:
        finds.append({
            "full_name": r["full_name"], "description": tidy(r.get("description") or ""),
            "stars": r.get("stars"), "forks": r.get("forks"), "language": r.get("language"),
            "topics": r.get("topics") or [], "created": (r.get("created_at") or "")[:10],
            "pushed": (r.get("pushed_at") or "")[:10], "issues": r.get("open_issues"),
            "license": r.get("license"), "html_url": r.get("html_url"),
            "classification": r.get("classification"), "score": r.get("score"),
            "why": tidy(r.get("why"))})
    return day, finds, len(repos)


def run_days(output_dir):
    try:
        return sorted(d for d in os.listdir(output_dir) if DAY.match(d))
    except OSError:
        return []


def run_record(output_dir, day):
    folder = os.path.join(output_dir, day)
    record = {"date": day, "state": "missing"}
    if not os.path.isdir(folder):
        return record
    listing = run_list_file(folder)
    started = None
    for name in sorted(os.listdir(folder)):
        m = re.search(r"github-radar-\d{4}-\d\d-\d\d-(\d\d)(\d\d)\.html$", name)
        if m:
            started = f"{m.group(1)}:{m.group(2)}"
    if listing:
        with open(listing, encoding="utf-8", errors="replace") as handle:
            head = scan_head([handle.readline() for _ in range(5)])
        record.update(state="ok", started=started, **head)
    else:
        record.update(state="no-list", started=started)
    manifest = read_json(os.path.join(folder, "github-radar-manifest-daily.json"))
    if isinstance(manifest, dict):
        budget = manifest.get("search_budget") or {}
        record.update(status=manifest.get("status"), partial=manifest.get("partial"),
                      finished=(manifest.get("collected_at") or "")[11:16] or None,
                      searchUsed=budget.get("used"), searchCap=budget.get("cap"))
        if manifest.get("partial"):
            record["state"] = "partial"
    return record


# ── The weekly score ──────────────────────────────────────────────────────

EXAM_LINE = re.compile(r"^IDEAS \S+: (\d+)/(\d+) .*\(bar (\d+)\)", re.M)


def read_score(path):
    """The weekly exam's score and its history.

    ``path`` is either a JSON file (``found``, ``out_of``, ``bar``, optional ``source`` and ``history``)
    or the folder the weekly exam writes ``exam-YYYYMMDD.log`` into; each log's IDEAS line is one week.
    """
    unknown = {"latest": None, "outOf": None, "pass_": None, "history": [],
               "source": "No exam result is set (studio.score_path)."}
    if not path:
        return unknown
    if os.path.isdir(path):
        history = []
        for name in sorted(os.listdir(path)):
            m = re.match(r"^exam-(\d{4})(\d\d)(\d\d)\.log$", name)
            if not m:
                continue
            try:
                found = EXAM_LINE.search(read_text(os.path.join(path, name)))
            except OSError:
                continue
            if found:
                history.append({"date": f"{m.group(1)}-{m.group(2)}-{m.group(3)}", "found": int(found.group(1)),
                                "out_of": int(found.group(2)), "bar": int(found.group(3))})
        if not history:
            return dict(unknown, source="The weekly exam has not written a result yet.")
        last = history[-1]
        return {"latest": last["found"], "outOf": last["out_of"], "pass_": last["bar"], "history": history,
                "source": f"The weekly exam of {last['date']}"}
    doc = read_json(path)
    if isinstance(doc, dict) and all(isinstance(doc.get(k), int) for k in ("found", "out_of", "bar")):
        return {"latest": doc["found"], "outOf": doc["out_of"], "pass_": doc["bar"],
                "history": [h for h in doc.get("history") or [] if isinstance(h, dict)],
                "source": doc.get("source") or "The exam result file"}
    return dict(unknown, source="The exam result could not be read.")


# ── The library ───────────────────────────────────────────────────────────

FRONT = re.compile(r"---\n(.*?)\n---\n(.*)", re.S)


def parse_page(library_dir, filename):
    text = read_text(os.path.join(library_dir, filename))
    fields, body = {}, text
    m = FRONT.match(text)
    if m:
        body = m.group(2)
        for line in m.group(1).split("\n"):
            mm = re.match(r"^([a-z_]+):\s*(.*)$", line)
            if not mm:
                continue
            key, value = mm.group(1), mm.group(2).strip()
            if value.startswith("[") and value.endswith("]"):
                value = [x.strip().strip("\"'") for x in value[1:-1].split(",") if x.strip()]
            else:
                value = value.strip('"')
            fields[key] = value
    desc = ""
    for para in re.split(r"\n\s*\n", body):
        p = para.strip()
        if not p or p.startswith(("#", "**Classification", "|", ">", "**Why it matters")):
            continue
        desc = re.sub(r"\s+", " ", re.sub(r"\[\[([^\]|]+)\|?([^\]]*)\]\]",
                                          lambda x: x.group(2) or x.group(1), p))
        break
    why = fields.get("why_it_matters") or ""
    mw = re.search(r"\*\*Why it matters:\*\*\s*(.+)", body)
    if not why and mw:
        why = mw.group(1).strip()
    score = re.search(r"\*\*Score:\*\*\s*([\d.]+)", body)
    try:
        stars = int(str(fields.get("stars")).replace(",", ""))
    except ValueError:
        stars = None
    merged = fields.get("merged_from")
    return {"file": filename, "slug": filename[:-3], "title": tidy(fields.get("title") or filename[:-3]),
            "created": fields.get("created"), "updated": fields.get("updated"),
            "tags": fields["tags"] if isinstance(fields.get("tags"), list) else [],
            "stars": stars, "language": fields.get("language") or None,
            "classification": (fields.get("classification") or "").upper() or None,
            "status": fields.get("adoption_status") or None, "url": fields.get("upstream_url") or None,
            "why": tidy(why), "desc": tidy(desc[:420]),
            "score": float(score.group(1)) if score else None,
            "merged_from": merged if isinstance(merged, list) else [], "lines": text.count("\n")}


def page_updated(library_dir, filename):
    try:
        with open(os.path.join(library_dir, filename), encoding="utf-8", errors="replace") as handle:
            head = handle.read(600)
    except OSError:
        return ""
    m = re.search(r"^updated:\s*(\S+)", head, re.M)
    return m.group(1) if m else ""


class LibraryCache:
    """The library pages, re-read only when the folder changes (15,000 pages take seconds)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key = None
        self.value = None

    def get(self, library_dir, wanted_names):
        try:
            stamp = os.stat(library_dir).st_mtime_ns
        except (OSError, TypeError):
            return {"pages": [], "total": 0, "duplicates": [], "index": {}}
        key = (library_dir, stamp, tuple(sorted(wanted_names)))
        with self.lock:
            if self.key == key:
                return self.value
            files = sorted(f for f in os.listdir(library_dir) if f.endswith(".md") and f != "index.md")
            by_lower = {}
            for f in files:
                by_lower.setdefault(f.lower(), []).append(f)
            duplicates = [sorted(group) for group in by_lower.values() if len(group) > 1]
            chosen = [f for group in duplicates for f in group]
            for name in wanted_names:
                for f in by_lower.get((name.replace("/", "-") + ".md").lower(), []):
                    chosen.append(f)
            recent = sorted(((page_updated(library_dir, f), f) for f in files), reverse=True)
            chosen += [f for _, f in recent[:LIBRARY_LOADED]]
            seen, pages = set(), []
            for f in chosen:
                if f in seen:
                    continue
                seen.add(f)
                try:
                    pages.append(parse_page(library_dir, f))
                except OSError:
                    continue
            index = {f.lower()[:-3]: f[:-3] for f in files}
            self.key = key
            self.value = {"pages": pages, "total": len(files),
                          "duplicates": [[f[:-3] for f in group] for group in duplicates], "index": index}
            return self.value


def library_refreshes(library_dir, since):
    log_path = os.path.join(os.path.dirname(library_dir), "log.md")
    try:
        log = read_text(log_path)
    except OSError:
        return []
    out = []
    for m in re.finditer(r"^## \[(\d{4}-\d\d-\d\d)\] ingest \| (.+)$", log, re.M):
        title = m.group(2).strip()
        if "radar" not in title.lower() or m.group(1) < since:
            continue
        body = log[m.end(): m.end() + 6000]
        following = re.search(r"^## \[", body, re.M)
        body = body[: following.start()] if following else body
        added = re.search(r"(\d+) new repos", title)
        stamp = re.search(r"stamp (\d\d/\d\d/\d{4} \d\d:\d\d)", body)
        skipped = "skipped" in title.lower()
        first = re.search(r"^- (.+)$", body, re.M)
        out.append({"date": m.group(1), "added": int(added.group(1)) if added else 0,
                    "state": "skipped" if skipped else "ok", "title": tidy(re.sub(r"\s+", " ", title)),
                    "stamp": stamp.group(1) if stamp else None,
                    "note": re.sub(r"[`*]", "", first.group(1))[:260] if (first and skipped) else None})
    return out


# ── Idea briefs ───────────────────────────────────────────────────────────

def inline_md(text):
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![*\w])\*([^*\n]+)\*(?!\w)", r"<em>\1</em>", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                  lambda m: f'<a href="{m.group(2)}" target="_blank" rel="noopener">{m.group(1)}</a>', text)
    return text


def markdown_to_html(md):
    """The subset briefs use: headings, paragraphs, lists, tables, emphasis, code, links."""
    out, lines, i = [], md.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.startswith("```"):
            block = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            out.append("<pre><code>" + html.escape("\n".join(block)) + "</code></pre>")
            i += 1
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline_md(heading.group(2).strip())}</h{level}>")
            i += 1
            continue
        if line.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            body = [r for r in rows if not all(re.match(r"^:?-{2,}:?$", c) for c in r if c)]
            if body:
                head, rest = body[0], body[1:]
                out.append("<table><thead><tr>" + "".join(f"<th>{inline_md(c)}</th>" for c in head)
                           + "</tr></thead><tbody>" + "".join(
                               "<tr>" + "".join(f"<td>{inline_md(c)}</td>" for c in r) + "</tr>" for r in rest)
                           + "</tbody></table>")
            continue
        listed = re.match(r"^\s*([-*]|\d+\.)\s+", line)
        if listed:
            ordered = listed.group(1)[0].isdigit()
            items = []
            while i < len(lines) and re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]):
                items.append(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i]))
                i += 1
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(f"<li>{inline_md(x)}</li>" for x in items) + f"</{tag}>")
            continue
        para = []
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,6}\s|\s*([-*]|\d+\.)\s|\s*\||```)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + inline_md(" ".join(para)) + "</p>")
    return "\n".join(out)


def grab(pattern, text):
    m = re.search(pattern, text, re.S)
    return tidy(re.sub(r"\s+", " ", m.group(1)).strip()) if m else None


def parse_brief(path, rank):
    md = read_text(path)
    filename = os.path.basename(path)
    title_line = re.search(r"^#\s+(.+)$", md, re.M)
    title = tidy(re.split(r"\s+[\u2014-]\s+", title_line.group(1).strip())[0]) if title_line else filename[:-3]
    slug = re.sub(r"^\d+-", "", filename[:-3])
    slug = re.sub(r"-idea$", "", slug)
    ident = slug.split("-", 1)[1] if slug.startswith("hermes-") else slug
    short = title.split(" ", 1)[1] if title.lower().startswith("hermes ") and " " in title else title
    concept = grab(r"## 1\. [^\n]*\n\n(.+?)\n\n", md)
    pitch = None
    if concept:
        first = re.match(r"(.+?\.)(\s|$)", concept)
        pitch = first.group(1) if first else concept
    rec = {
        "id": ident, "rank": rank, "short": short, "title": title,
        "direction": grab(r"\*\*Product direction:\*\*\s*(.+?)\s*\n", md),
        "pitch": pitch, "prepared": grab(r"\*\*Prepared:\*\*\s*(.+?)\n", md),
        "briefStatus": grab(r"\*\*Status:\*\*\s*(.+?)\n", md),
        "problem": grab(r"\*\*Problem:\*\*\s*(.+?)\n\n", md),
        "positioning": grab(r"\*\*Positioning:\*\*\s*(.+?)\n\n", md),
        "concept": concept, "mvp": grab(r"\*\*MVP:\*\*\s*(.+?)\n\n", md) or grab(r"\*\*MVP fallback:\*\*\s*(.+?)\n\n", md),
        "competition": grab(r"## 9\. [^\n]*\n\n(.+?)\n\n", md),
        "risk": grab(r"## 9\. [^\n]*\n\n.+?\n\n(.+?)\n\n", md),
        "effortText": grab(r"\*\*Effort:\*\*\s*(.+?)\s\*\*(?:Go/no-go|Decision)", md),
        "gonogo": grab(r"\*\*(?:Go/no-go|Decision):\*\*\s*(.+?)\n", md),
        "acceptance": grab(r"\nAcceptance:\s*(.+?)\n", md),
        "milestones": [{"when": tidy(a), "what": tidy(b.strip())} for a, b in
                       re.findall(r"^- (Week [^:]+|Spike \d[^:]*|Phase [^:]+|Days? [^:]+):\s*(.+)$", md, re.M)],
        "status": "exploring", "file": filename, "source": filename, "shares": [], "checked": False,
        "evidence": [],
    }
    effort = re.search(r"(\d+\s*(?:to|-)\s*\d+\s*weeks?[^.;\n]*)", rec["effortText"] or "")
    rec["effort"] = tidy(effort.group(1)) if effort else rec["effortText"]
    if not rec["problem"]:
        rec["problem"] = grab(r"## 1\. [^\n]*\n\n.+?\n\n(.+?)\n\n", md)
    body = md.split("## Shared Hermes integration contract")[0]
    body = re.sub(r"```mermaid.*?```", "", body, flags=re.S)
    rec["briefHtml"] = tidy(markdown_to_html(body))
    return rec


def read_ideas(ideas_dir):
    if not ideas_dir:
        return []
    try:
        files = sorted(f for f in os.listdir(ideas_dir) if f.endswith(".md"))
    except OSError:
        return []
    ideas = []
    for rank, filename in enumerate(files, 1):
        try:
            ideas.append(parse_brief(os.path.join(ideas_dir, filename), rank))
        except OSError:
            continue
    ids = {i["id"] for i in ideas}
    for idea in ideas:
        text = " ".join(filter(None, [idea["positioning"], idea["competition"]])).lower()
        idea["shares"] = sorted(other for other in ids if other != idea["id"]
                                and re.search(r"\b" + re.escape(other) + r"\b", text))
    return ideas


# ── The studio file ───────────────────────────────────────────────────────

def atomic_write(path, text):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".studio-", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


class Studio:
    """The data, the studio file and the writes, for one settings file."""

    def __init__(self, radar, today=None):
        self.radar = radar
        self.settings = radar.SETTINGS
        self.data_dir = radar.DATA_DIR
        self.output_dir = radar.OUTPUT_DIR
        self.library_dir = self.settings.get("index.library_dir")
        self.ideas_dir = self.settings.get("studio.ideas_dir")
        self.state_path = self.settings.get("studio.state_path") or os.path.join(self.data_dir, "studio-state.json")
        self.score_path = self.settings.get("studio.score_path")
        self.today = today
        self.library = LibraryCache()
        self.state_lock = threading.Lock()

    # -- reading
    def marks(self):
        """The current mark per repo: the newest recorded state wins."""
        current = {}
        for event in self.radar.read_outcomes():
            mark = STATE_TO_MARK.get(event.get("state"))
            if not mark:
                continue
            name = event.get("finding")
            if name and (name not in current or event.get("last_at", "") >= current[name]["at"]):
                current[name] = {"m": mark, "at": event.get("last_at", ""), "name": name}
        return current

    def mark_summary(self):
        summary = self.radar.outcome_summary()
        return {"count": sum(v for k, v in summary.items() if isinstance(v, int)),
                "note": "Counted from GitRadar's marks file just now."}

    def data(self):
        settings = self.settings
        radar_settings = self.radar_settings() or settings
        day, finds_today, listed = todays_finds(self.data_dir)
        today = self.today or day or date.today().isoformat()
        finds = {today: finds_today}
        days = run_days(self.output_dir)
        for d in [d for d in days if d < today][-EARLIER_DAYS:]:
            listing = run_list_file(os.path.join(self.output_dir, d))
            if listing:
                finds[d] = parse_repo_list(listing, limit=FINDS_PER_DAY)[1]
        start = date.fromisoformat(today) - timedelta(days=RUN_HISTORY_DAYS - 1)
        runs = [run_record(self.output_dir, (start + timedelta(days=n)).isoformat())
                for n in range(RUN_HISTORY_DAYS)]
        library = self.library.get(self.library_dir, [f["full_name"] for f in finds_today])
        ideas = read_ideas(self.ideas_dir)
        texts = [(f["full_name"], (f["full_name"] + " " + f["description"] + " "
                                   + " ".join(f["topics"])).lower()) for f in finds_today]
        listed_texts = []
        today_list = run_list_file(os.path.join(self.output_dir, today))
        if today_list:
            listed_texts = [(r["full_name"], (r["full_name"] + " " + r["description"]).lower())
                            for r in parse_repo_list(today_list)[1]]

        def mentions(word, rows):
            pattern = re.compile(r"(?<![a-z0-9])" + re.escape(word.lower()) + r"(?![a-z0-9])")
            return [name for name, text in rows if pattern.search(text)]

        interests = []
        for level, key, weight_key in (("strong", "scoring.relevance_words.high", "scoring.weights.high"),
                                       ("light", "scoring.relevance_words.generic", "scoring.weights.generic")):
            for word in radar_settings.get(key) or []:
                interests.append({"word": word, "level": level, "weight": radar_settings.get(weight_key),
                                  "todayListed": len(mentions(word, listed_texts)),
                                  "finds": mentions(word, texts)})
        sources = [
            {"id": "search", "name": "GitHub search",
             "detail": f"Up to {radar_settings.get('search.cap_per_run')} searches each run", "on": True},
            {"id": "trending", "name": "GitHub trending",
             "detail": f"Adds trending repos; the top {radar_settings.get('trending.enrich_limit')} get a written summary",
             "on": True},
            {"id": "catalogue", "name": "Hermes plugin catalogue", "detail": "Checks the Hermes plugin catalogue file",
             "on": bool(radar_settings.get("lanes.catalogue.enabled"))},
            {"id": "match", "name": "Repos that mention Hermes",
             "detail": f"Name or description mentions \"{', '.join(radar_settings.get('lanes.match.terms') or [])}\", "
                       f"at least {radar_settings.get('lanes.match.star_floor')} stars",
             "on": bool(radar_settings.get("lanes.match.enabled"))},
            {"id": "small_new", "name": "Small new repos",
             "detail": f"Created in the last {radar_settings.get('lanes.small_new.created_days')} days on topics "
                       f"{', '.join(radar_settings.get('lanes.small_new.topics') or [])}",
             "on": bool(radar_settings.get("lanes.small_new.enabled"))},
        ]
        names = {"github_issues": "GitHub issues", "github_discussions": "GitHub discussions",
                 "hacker_news": "Hacker News"}
        demand = [{"id": k, "name": v, "on": bool(settings.get(f"demand.sources.{k}"))} for k, v in names.items()]
        config = {"sources": sources, "demandSources": demand,
                  "judge": {"model": radar_settings.get("enrich.model"), "audience": radar_settings.get("enrich.audience"),
                            "engine": radar_settings.get("scoring.engine")},
                  "meaningModel": settings.get("meaning.model"), "phraseModel": settings.get("phrases.model"),
                  "learning": {"enabled": settings.get("learning.enabled"),
                               "record_impressions": settings.get("learning.record_impressions"),
                               "min_marks": settings.get("learning.min_marks")},
                  "demandWindow": settings.get("demand.window_days"),
                  "perDay": settings.get("demand.requests.per_day"),
                  "perCheck": settings.get("demand.requests.per_check"),
                  "reasons": {}, "bands": {"high": radar_settings.get("scoring.bands.high"),
                                            "extract": radar_settings.get("scoring.bands.extract")}}
        score = read_score(self.score_path)
        state = self.state()
        check = state.get("lastCheck") if isinstance(state.get("lastCheck"), dict) else None
        evidence = state.get("evidence") if isinstance(state.get("evidence"), dict) else {}
        for idea in ideas:
            rows = evidence.get(idea["id"])
            if isinstance(rows, list):
                idea["evidence"] = rows
                idea["checked"] = any(r.get("origin") == "check" for r in rows if isinstance(r, dict))
        return {"today": today, "now": date.today().isoformat(), "finds": finds, "runs": runs,
                "refreshes": library_refreshes(self.library_dir, start.isoformat()) if self.library_dir else [],
                "library": library["pages"], "libraryTotal": library["total"],
                "duplicates": library["duplicates"], "ideas": ideas, "check": check,
                "interests": interests, "settings": config, "score": score, "todayListed": len(listed_texts) or listed,
                "realMarks": self.mark_summary(), "marks": self.marks(),
                "hideWords": list(settings.get("studio.hide_words") or []),
                "editable": {"radar": bool(self.settings.get("studio.radar_settings_path")) and self.radar_settings() is not None,
                             "own": bool(self.radar.SETTINGS_PATH)},
                "web": {"enabled": bool(settings.get("web.enabled")) if "web.enabled" in settings else False},
                "agent": Agent(settings).status(), "live": True}

    # -- the studio file
    def state(self):
        doc = read_json(self.state_path, {})
        return doc if isinstance(doc, dict) else {}

    def save_state(self, arrangement):
        """Replace the page's own arrangement; the evidence and check results beside it stay."""
        if not isinstance(arrangement, dict):
            raise StudioError(400, "the arrangement is one JSON object")
        arrangement.pop("marks", None)  # marks live in the radar's marks file, never here
        with self.state_lock:
            doc = self.state()
            doc["studio"] = arrangement
            text = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
            if len(text.encode("utf-8")) > STATE_MAX_BYTES:
                raise StudioError(413, "the studio file would be too large")
            atomic_write(self.state_path, text)
        return {"saved": True, "bytes": len(text)}

    def save_check(self, record):
        """Keep the latest check, and give the idea it was run for its evidence rows."""
        with self.state_lock:
            doc = self.state()
            doc["lastCheck"] = {k: v for k, v in record.items() if k != "evidence"}
            if record.get("ideaId"):
                evidence = doc.setdefault("evidence", {})
                kept = [r for r in evidence.get(record["ideaId"], []) if r.get("origin") != "check"]
                evidence[record["ideaId"]] = kept + record["evidence"]
            history = doc.setdefault("checks", [])
            history.insert(0, {"idea": record["idea"], "ideaId": record.get("ideaId"), "date": record["date"],
                               "found": record["found"], "elapsed": record.get("elapsed")})
            del history[50:]
            atomic_write(self.state_path, json.dumps(doc, ensure_ascii=False, separators=(",", ":")))

    # -- settings
    def radar_settings(self):
        """The daily radar's settings, read fresh (they can change outside the studio)."""
        path = self.settings.get("studio.radar_settings_path")
        if not path:
            return None
        try:
            return self.radar.load_settings(path)
        except self.radar.SettingsError:
            return None

    def edit_settings(self, changes):
        if not isinstance(changes, list) or not changes:
            raise StudioError(400, "send a list of changes")
        by_file = {"radar": [], "own": []}
        for change in changes:
            if not isinstance(change, dict) or change.get("key") not in EDITABLE:
                raise StudioError(400, f"that setting is not changed from here: {change!r}"[:200])
            where, kind = EDITABLE[change["key"]]
            if not _valid_value(kind, change.get("value")):
                raise StudioError(400, f"{change['key']} must be {'true or false' if kind == 'flag' else 'a list of distinct lowercase words'}")
            by_file[where].append((change["key"], change["value"]))
        backups = []
        with self.state_lock:
            if by_file["radar"]:
                path = self.settings.get("studio.radar_settings_path")
                if not path:
                    raise StudioError(409, "the daily radar's settings file is not named (studio.radar_settings_path)")
                backups.append(edit_settings_file(self.radar, path, by_file["radar"], may_add=False))
            if by_file["own"]:
                path = self.radar.SETTINGS_PATH
                if not path:
                    raise StudioError(409, "the studio is running without a settings file")
                backups.append(edit_settings_file(self.radar, path, by_file["own"], may_add=True))
                fresh = self.radar.load_settings(path)
                self.settings.clear()
                self.settings.update(fresh)
        return {"saved": True, "backups": [os.path.basename(b) for b in backups]}

    # -- ideas
    def create_idea(self, title, pitch, problem):
        if not self.ideas_dir:
            raise StudioError(409, "no ideas folder is set (studio.ideas_dir)")
        for name, value, most in (("name", title, 80), ("one sentence", pitch, 600), ("problem", problem, 1200)):
            if value is not None and (not isinstance(value, str) or len(value) > most):
                raise StudioError(400, f"the {name} must be text, {most} characters at most")
        title = (title or "").strip()
        if not title:
            raise StudioError(400, "give the idea a name")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50] or "idea"
        os.makedirs(self.ideas_dir, exist_ok=True)
        existing = [f for f in os.listdir(self.ideas_dir) if f.endswith(".md")]
        if any(re.sub(r"^\d+-", "", f[:-3]) in (slug, slug + "-idea") for f in existing):
            raise StudioError(409, "an idea with that name already exists")
        number = 1 + max([int(m.group(1)) for m in (re.match(r"^(\d+)-", f) for f in existing) if m] or [0])
        filename = f"{number:02d}-{slug}-idea.md"
        path = os.path.join(self.ideas_dir, filename)
        text = new_brief_text(title, (pitch or "").strip(), (problem or "").strip(), date.today().strftime("%-d %B %Y"))
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(text)
        with self.state_lock:
            doc = self.state()
            doc.setdefault("createdIdeas", []).append(filename)
            atomic_write(self.state_path, json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        idea = parse_brief(path, len(existing) + 1)
        idea["mine"] = True
        return idea

    def remove_idea(self, idea_id):
        """Take back an idea the studio created: its brief moves to the folder's .removed/, never deleted."""
        with self.state_lock:
            doc = self.state()
            created = doc.get("createdIdeas") or []
            match = [f for f in created if parse_brief(os.path.join(self.ideas_dir, f), 0)["id"] == idea_id
                     and os.path.exists(os.path.join(self.ideas_dir, f))] if self.ideas_dir else []
            if not match:
                raise StudioError(409, "only an idea created here can be taken back here")
            aside = os.path.join(self.ideas_dir, ".removed")
            os.makedirs(aside, exist_ok=True)
            os.replace(os.path.join(self.ideas_dir, match[0]), os.path.join(aside, match[0]))
            doc["createdIdeas"] = [f for f in created if f != match[0]]
            atomic_write(self.state_path, json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
        return {"removed": idea_id}

    # -- library
    def library_search(self, query, limit=60):
        """Every library page, not just the loaded ones: names first, then words in the page."""
        words = [w for w in re.findall(r"[a-z0-9][a-z0-9.+_-]*", (query or "").lower()) if len(w) > 1][:8]
        if not words or not self.library_dir:
            return []
        try:
            files = [f for f in os.listdir(self.library_dir) if f.endswith(".md") and f != "index.md"]
        except OSError:
            return []
        scored = []
        for f in files:
            name = f[:-3].lower()
            name_hits = sum(1 for w in words if w in name)
            try:
                with open(os.path.join(self.library_dir, f), encoding="utf-8", errors="replace") as handle:
                    head = handle.read(3000).lower()
            except OSError:
                continue
            if not all(w in head or w in name for w in words):
                continue
            scored.append((-(name_hits * 10 + sum(head.count(w) for w in words)), f))
        scored.sort()
        return [parse_page(self.library_dir, f) for _, f in scored[:limit]]

    def _library_tool(self, *args):
        import subprocess
        argv = [sys.executable, os.path.join(_SCRIPT_DIR, "gitradar-library.py"), *args]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            said = (done.stderr or done.stdout or "").strip().splitlines()
            raise StudioError(409, (said[-1] if said else f"the library tool stopped (exit {done.returncode})")[:400])
        return done.stdout

    def merge_pages(self, keep):
        """Merge a duplicate pair, keeping the page the owner chose, through the library tool's own flow."""
        if not self.library_dir:
            raise StudioError(409, "no library folder is set (index.library_dir)")
        if not isinstance(keep, str) or not re.match(r"^[A-Za-z0-9_.-]+$", keep):
            raise StudioError(400, "name the page to keep")
        wiki = os.path.dirname(os.path.abspath(self.library_dir))
        work = os.path.join(self.data_dir, "studio-library")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        plan_dir = os.path.join(work, "plans", stamp)
        self._library_tool("plan", "--wiki", wiki, "--out", plan_dir, "--transforms", "merge", "--keep", keep + ".md")
        with open(os.path.join(plan_dir, "plan.json"), encoding="utf-8") as handle:
            plan = json.load(handle)
        if not plan.get("groups"):
            reasons = [r.get("reason") for r in plan.get("review", [])]
            raise StudioError(409, "the library tool would not merge these pages"
                              + (f" ({', '.join(reasons)})" if reasons else ""))
        self._library_tool("approve", plan_dir, "--by", "the owner, in GitRadar Studio")
        said = self._library_tool("apply", plan_dir, "--wiki", wiki, "--backups", os.path.join(work, "backups"))
        group = plan["groups"][0]
        return {"kept": keep, "removed": [os.path.basename(p)[:-3] for p in group["removed"]],
                "plan": plan["plan_id"], "said": said.strip()}

    def undo_merge(self, plan_id):
        if not isinstance(plan_id, str) or not re.match(r"^[0-9a-f]{12,128}$", plan_id):
            raise StudioError(400, "name the merge to undo")
        wiki = os.path.dirname(os.path.abspath(self.library_dir))
        said = self._library_tool("undo", plan_id, "--wiki", wiki, "--backups",
                                  os.path.join(self.data_dir, "studio-library", "backups"), "--yes")
        return {"undone": plan_id, "said": said.strip()}

    # -- marks
    def mark(self, name, mark, undo_of=None):
        if not isinstance(name, str) or not REPO_NAME.match(name):
            raise StudioError(400, "a mark needs a repo name like owner/name")
        if undo_of is not None:
            if undo_of not in MARK_TO_STATE:
                raise StudioError(400, f"unknown mark {undo_of!r}")
            self.radar.withdraw_outcome(name, MARK_TO_STATE[undo_of])
        if mark is not None:
            if mark not in MARK_TO_STATE:
                raise StudioError(400, f"unknown mark {mark!r}")
            self.radar.record_outcome(name, MARK_TO_STATE[mark], source="studio")
        current = self.marks().get(self.radar.finding_identity(name))
        return {"name": name, "mark": current["m"] if current else None, "marks": self.mark_summary()}


# ── Settings the page may change ──────────────────────────────────────────

# key -> (which file, what it must be). "radar" is the daily radar's own settings file
# (studio.radar_settings_path); "own" is the settings file this studio runs with.
EDITABLE = {
    "scoring.relevance_words.high": ("radar", "words"),
    "scoring.relevance_words.generic": ("radar", "words"),
    "lanes.catalogue.enabled": ("radar", "flag"),
    "lanes.match.enabled": ("radar", "flag"),
    "lanes.small_new.enabled": ("radar", "flag"),
    "demand.sources.github_issues": ("own", "flag"),
    "demand.sources.github_discussions": ("own", "flag"),
    "demand.sources.hacker_news": ("own", "flag"),
    "learning.record_impressions": ("own", "flag"),
}
BACKUPS_KEPT = 10


def _valid_value(kind, value):
    if kind == "flag":
        return isinstance(value, bool)
    return (isinstance(value, list) and len(value) <= 200 and len(set(value)) == len(value)
            and all(isinstance(w, str) and 0 < len(w.strip()) <= 60 and w == w.strip().lower() for w in value))


def _dig(doc, dotted, create):
    node = doc
    parts = dotted.split(".")
    for part in parts[:-1]:
        if part not in node:
            if not create:
                return None, parts[-1]
            node[part] = {}
        node = node[part]
        if not isinstance(node, dict):
            return None, parts[-1]
    return node, parts[-1]


def edit_settings_file(radar, path, changes, may_add):
    """Apply changes to one settings file: checked by the settings loader first, a backup kept, then written.

    A key the file does not already hold is refused unless ``may_add``: the daily radar's file is read
    by its own pinned code, which must never meet a key it does not know.
    """
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    for dotted, value in changes:
        node, leaf = _dig(doc, dotted, may_add)
        if node is None or (leaf not in node and not may_add):
            raise StudioError(409, f"{dotted} is not in that settings file, so it is not changed from here")
        node[leaf] = value
    text = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    folder = os.path.dirname(os.path.abspath(path))
    fd, probe = tempfile.mkstemp(prefix=".studio-check-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        try:
            radar.load_settings(probe)
        except radar.SettingsError as error:
            raise StudioError(400, f"the settings would not load: {error}")
    finally:
        os.unlink(probe)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = f"{path}.studio-bak-{stamp}"
    with open(path, "rb") as source, open(backup, "wb") as target:
        target.write(source.read())
    os.chmod(backup, 0o600)
    old = sorted(f for f in os.listdir(folder) if f.startswith(os.path.basename(path) + ".studio-bak-"))
    for name in old[:-BACKUPS_KEPT]:
        os.unlink(os.path.join(folder, name))
    mode = stat_mode(path)
    atomic_write(path, text)
    os.chmod(path, mode)
    return backup


def stat_mode(path):
    import stat
    return stat.S_IMODE(os.stat(path).st_mode)


# ── Ask agent ─────────────────────────────────────────────────────────────

AGENT_SYSTEM = (
    "You are answering a question asked inside GitRadar Studio, the owner's page for repos found by "
    "GitRadar, his idea briefs and his library. Answer from the context given; say plainly when the "
    "context does not hold the answer. Be short and concrete, British English, no long dashes. "
    "Do not take actions, run tools or change anything unless the question asks you to.")


def is_loopback_url(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (parts.scheme in ("http", "https") and parts.hostname in ("127.0.0.1", "localhost", "::1")
            and not parts.username and not parts.password)


class Agent:
    """The owner's own Hermes agent, through its local OpenAI-style API. Never a remote address."""

    def __init__(self, settings, environ=None):
        self.url = settings.get("studio.agent_url")
        self.model = settings.get("studio.agent_model") or "hermes-agent"
        self.timeout = settings.get("studio.agent_timeout") or 150
        key_env = settings.get("studio.agent_key_env")
        self.key = (environ if environ is not None else os.environ).get(key_env, "") if key_env else ""

    def status(self):
        if not self.url:
            return {"ready": False, "why": "Ask agent is not set up: studio.agent_url names no address."}
        if not is_loopback_url(self.url):
            return {"ready": False, "why": "Ask agent only talks to an agent on this machine (127.0.0.1)."}
        return {"ready": True, "why": ""}

    def ask(self, question, scope, context, opener=None):
        state = self.status()
        if not state["ready"]:
            raise StudioError(503, state["why"])
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            raise StudioError(400, "ask a question (4,000 characters at most)")
        context_text = json.dumps(context, ensure_ascii=False)[:60_000] if context is not None else "{}"
        body = {"model": self.model, "messages": [
            {"role": "system", "content": AGENT_SYSTEM},
            {"role": "user", "content": f"Asking about: {scope}\n\nContext (JSON):\n{context_text}\n\nQuestion: {question.strip()}"}]}
        import urllib.error
        import urllib.request
        request = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json",
                                                  **({"Authorization": f"Bearer {self.key}"} if self.key else {})})
        # The agent is on this machine: never send its question through a proxy named in the environment.
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        try:
            with (opener or direct)(request, timeout=self.timeout) as answer:
                reply = json.loads(answer.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise StudioError(502, f"the agent refused the question (HTTP {error.code})")
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise StudioError(502, f"the agent did not answer ({getattr(error, 'reason', error)})")
        except ValueError:
            raise StudioError(502, "the agent's answer was not JSON")
        try:
            text = reply["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise StudioError(502, "the agent's answer had no text")
        return {"answer": tidy(text or ""), "html": tidy(markdown_to_html(text or ""))}

    def file_build(self, idea, steps, opener=None):
        """Ask the agent to file one build task on the owner's Kanban board; return its id."""
        brief = (f"File exactly one Kanban task now, assigned to orchestrator, in triage, titled "
                 f"\"Build: {idea['title']}\". Body: the idea brief file {idea.get('file') or '(none)'}; "
                 f"in one line: {idea.get('pitch') or ''}; MVP: {idea.get('mvp') or 'not written'}; "
                 f"open steps: {'; '.join(steps) or 'none'}. Source: GitRadar Studio, sent by the owner. "
                 "Reply with the task id only.")
        answer = self.ask(brief, f"Idea: {idea['title']}", None, opener=opener)["answer"]
        found = re.search(r"\bt_[0-9a-f]{6,}\b", answer)
        if not found:
            raise StudioError(502, f"the agent did not file a task (it said: {answer[:200]})")
        return found.group(0)


# ── New ideas ─────────────────────────────────────────────────────────────

def new_brief_text(title, pitch, problem, day):
    lines = [f"# {title} - Idea brief", "", "**Product direction:** " + (pitch or "Not written yet") + "  ",
             "**Status:** New idea, created in GitRadar Studio  ", f"**Prepared:** {day}", "",
             "## 1. Product concept", "", pitch or "Not written yet.", ""]
    if problem:
        lines += [f"**Problem:** {problem}", ""]
    return "\n".join(lines) + "\n"


# ── Idea checks ───────────────────────────────────────────────────────────

LANE_WORDS = {
    "index": ("Your library index", "Looked through the repos GitRadar already knows"),
    "meaning": ("Search by meaning", "Found repos that mean the same thing in other words"),
    "ranking": ("Ordering by closeness", "Put the closest matches first"),
    "phrases": ("Phrase search", "Searched for the different ways people describe this"),
    "github": ("Live GitHub search", "Searched GitHub for the idea right now"),
    "web": ("Web search", "Searched the open web"),
    "registries": ("Package registries", "Searched package registries"),
    "judge": ("Decision model", "Checked whether each top result already builds the idea"),
}
LANE_CONSEQUENCE = {
    "ranking": "Results are not ordered by how close they are to your idea.",
    "phrases": "Posts and repos that describe this in different words may be missing.",
    "web": "Products that are not on GitHub were not looked for.",
    "github": "Repos GitRadar has never seen were not looked for.",
    "meaning": "Repos that use other words for the same thing may be missing.",
}
PHASE_OF_LANE = {"github": "searches", "index": "index", "ranking": "ranking", "phrases": "phrases",
                 "meaning": "lookups"}
CHECK_TIMEOUT = 180


def check_record(answer, idea_text, idea_id, day):
    """The idea check's JSON answer, in the shape the page draws (lanes, counts, evidence rows)."""
    budget = answer.get("budget") or {}
    phases = budget.get("phases") or {}
    lanes = []
    for lane in answer.get("lanes") or []:
        name, did = LANE_WORDS.get(lane.get("lane"), (lane.get("lane", "").title(), ""))
        state = lane.get("state")
        lanes.append({"lane": lane.get("lane"), "name": name, "did": did, "state": state,
                      "detail": tidy(lane.get("detail") or ""), "rows": lane.get("rows"),
                      "searches": lane.get("searches"),
                      "consequence": LANE_CONSEQUENCE.get(lane.get("lane")) if state != "ok" else None,
                      "seconds": phases.get(PHASE_OF_LANE.get(lane.get("lane"), ""))})
    parts = answer.get("parts") or {}
    gap = parts.get("gap") or {}
    asking = answer.get("whos_asking") or {}
    evidence, order = [], 0
    stamp = f"Idea check, {day}"

    def add(rel, kind, name, why, link=None, stars=None, in_library=False, detail=None):
        nonlocal order
        evidence.append({"id": f"chk-{order}", "rel": rel, "name": name, "kind": kind, "stars": stars,
                         "pushed": None, "state": detail, "inLibrary": in_library, "why": tidy(why or ""),
                         "source": stamp, "origin": "check", "link": link, "order": order})
        order += 1

    ours = {r.get("full_name", "").lower() for r in (parts.get("already_ours") or {}).get("repos") or []}
    for row in parts.get("exists") or []:
        add("exists", "repo", row.get("full_name"), row.get("description"), row.get("link"), row.get("stars"),
            row.get("full_name", "").lower() in ours, row.get("detail"))
    for row in (parts.get("already_ours") or {}).get("repos") or []:
        if not any(e["name"] == row.get("full_name") for e in evidence):
            add("build", "repo", row.get("full_name"), "Already in your library.", row.get("link"), None, True)
    for row in parts.get("dead") or []:
        add("notes", "repo", row.get("full_name"), row.get("description"), row.get("link"), row.get("stars"),
            row.get("full_name", "").lower() in ours, row.get("detail") or "gone quiet")
    for source in (asking.get("sources") or {}).values():
        for item in source.get("items") or []:
            add("asking", "post", (item.get("snippet") or "")[:80] or item.get("link"), item.get("snippet"),
                item.get("link"))
    found = gap.get("found") or {}
    return {"idea": idea_text, "ideaId": idea_id, "date": day, "elapsed": budget.get("elapsed"),
            "budget": budget, "lanes": lanes,
            "found": {"exists": found.get("exists", 0), "dead": found.get("dead", 0),
                      "unchecked": found.get("unchecked", 0)},
            "searched": gap.get("searched") or {},
            "asking": {"people": asking.get("people", 0), "requests": asking.get("requests", 0),
                       "window": asking.get("window"),
                       "sources": {k: {"state": v.get("state"), "rows": v.get("rows")}
                                   for k, v in (asking.get("sources") or {}).items()}},
            "alreadyOurs": [r.get("full_name") for r in (parts.get("already_ours") or {}).get("repos") or []],
            "evidence": evidence}


class CheckRunner:
    """One idea check at a time, run as the real command in the background."""

    def __init__(self, studio, settings_path, command=None):
        self.studio = studio
        self.settings_path = settings_path
        self.command = command or [sys.executable, os.path.join(_SCRIPT_DIR, "gitradar-index.py")]
        self.lock = threading.Lock()
        self.jobs = {}
        self.running = None

    def start(self, text, idea_id):
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise StudioError(400, "describe the idea in a sentence (2,000 characters at most)")
        if idea_id is not None and not isinstance(idea_id, str):
            raise StudioError(400, "the idea id must be text")
        with self.lock:
            if self.running and self.jobs[self.running]["state"] == "running":
                raise StudioError(409, "a check is already running; wait for it to finish")
            job_id = secrets.token_hex(6)
            job = {"id": job_id, "state": "running", "idea": text.strip(), "ideaId": idea_id,
                   "started": datetime.now(timezone.utc).isoformat(), "error": None, "check": None}
            self.jobs[job_id] = job
            self.running = job_id
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return dict(job)

    def _run(self, job):
        import subprocess
        argv = self.command + ["idea-check", job["idea"], "--json"]
        if self.settings_path:
            argv += ["--settings", self.settings_path]
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=CHECK_TIMEOUT,
                                  stdin=subprocess.DEVNULL)
            if done.returncode != 0:
                tail = (done.stderr or done.stdout or "").strip().splitlines()[-1:] or ["no output"]
                raise RuntimeError(f"the check stopped (exit {done.returncode}): {tail[0][:300]}")
            answer = json.loads(done.stdout)
            record = check_record(answer, job["idea"], job["ideaId"], date.today().isoformat())
            self.studio.save_check(record)
            job.update(state="done", check=record)
        except subprocess.TimeoutExpired:
            job.update(state="failed", error=f"the check took longer than {CHECK_TIMEOUT} seconds and was stopped")
        except (ValueError, RuntimeError, OSError) as error:
            job.update(state="failed", error=str(error))

    def status(self, job_id):
        job = self.jobs.get(job_id)
        if job is None:
            raise StudioError(404, "no such check")
        return dict(job)


# ── The page ──────────────────────────────────────────────────────────────

FONTS = (("Geist", "geist-sans-latin-400-normal.woff2", 400), ("Geist", "geist-sans-latin-500-normal.woff2", 500),
         ("Geist", "geist-sans-latin-600-normal.woff2", 600), ("Geist Mono", "geist-mono-latin-400-normal.woff2", 400))
LOOK = "ember"


def font_face(face, filename, weight):
    import base64
    with open(os.path.join(ASSET_DIR, "fonts", filename), "rb") as handle:
        encoded = base64.b64encode(handle.read()).decode()
    return (f"@font-face{{font-family:'{face}';font-style:normal;font-weight:{weight};font-display:block;"
            f"src:url(data:font/woff2;base64,{encoded}) format('woff2')}}")


def build_page(data, state, token):
    """One self-contained page: fonts, icons, the live data and the owner's studio file inline."""
    css = read_text(os.path.join(WEB_DIR, "styles.css"))
    css += "\n" + read_text(os.path.join(WEB_DIR, "_fx.css")) + "\n" + read_text(os.path.join(WEB_DIR, LOOK + ".css"))
    js_dir = os.path.join(WEB_DIR, "js")
    js = "\n".join(f"// ---- {name}\n" + read_text(os.path.join(js_dir, name))
                   for name in sorted(os.listdir(js_dir)) if name.endswith(".js"))
    js += "\n" + read_text(os.path.join(WEB_DIR, "_fx.js")) + "\n" + read_text(os.path.join(WEB_DIR, LOOK + ".js"))
    icons = read_text(os.path.join(ASSET_DIR, "icons", "icons.json"))

    def inline(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    boot = (f"window.GR_DATA={inline(data)};window.GR_ICONS={icons};"
            f"window.GR_STATE={inline(state)};window.GR_API={inline({'token': token})};")
    template = read_text(os.path.join(WEB_DIR, "template.html"))
    return (template.replace("/*FONTS*/", "\n".join(font_face(*f) for f in FONTS))
            .replace("/*CSS*/", css).replace("/*DATA*/", boot).replace("/*JS*/", js))


# ── The server ────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "GitRadarStudio/1"
    studio = None
    checks = None
    agent = None
    token = None
    port = None

    def log_message(self, format, *args):  # noqa: A002 - quiet; errors are printed where they happen
        pass

    def _header(self, name):
        """A header of the request this server received (the studio makes no outbound call)."""
        return self.headers.get(name)

    def _sandboxed_api(self, path):
        """A request from the studio page shown in a sandboxed frame (Hermes Desktop's SandboxedFrame).

        A sandboxed page has an opaque origin, so its calls back to this server are cross-origin and
        carry `Origin: null`. Only the /api/ answers are opened to that origin; the page itself never
        is, so the per-page token stays where it was: a sandboxed page anywhere else can reach /api/,
        but every read of private data and every write still needs that token, which it cannot learn."""
        return path.startswith("/api/") and self._header("Origin") == "null"

    def _host_ok(self):
        host = (self._header("Host") or "").lower()
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    def _send(self, status, body, kind="application/json; charset=utf-8"):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "_cors", False):
            self.send_header("Access-Control-Allow-Origin", "null")
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, status, value):
        self._send(status, json.dumps(value, ensure_ascii=False))

    def _body(self):
        length = int(self._header("Content-Length") or 0)
        if length > BODY_MAX_BYTES:
            raise StudioError(413, "request too large")
        try:
            return json.loads(self.rfile.read(length).decode("utf-8") or "null")
        except ValueError:
            raise StudioError(400, "the request body is not JSON")

    def _guard_write(self):
        if self._header("X-GitRadar-Studio") != self.token:
            raise StudioError(403, "this write did not come from the studio page")
        if (self._header("Content-Type") or "").split(";")[0].strip() != "application/json":
            raise StudioError(415, "send JSON")

    def _handle(self, method):
        if not self._host_ok():
            return self._json(421, {"error": "wrong host"})
        path = urlsplit(self.path).path
        self._cors = self._sandboxed_api(path)
        try:
            if method == "GET" and path in ("/", "/index.html"):
                page = build_page(self.studio.data(), self.studio.state(), self.token)
                return self._send(200, page, "text/html; charset=utf-8")
            if method == "GET" and path == "/api/health":
                return self._json(200, {"ok": True})
            if path.startswith("/api/") and method == "GET":
                if self._header("X-GitRadar-Studio") != self.token:
                    raise StudioError(403, "this read did not come from the studio page")
                if path == "/api/data":
                    return self._json(200, self.studio.data())
                if path == "/api/state":
                    return self._json(200, self.studio.state())
                if path.startswith("/api/check/"):
                    return self._json(200, self.checks.status(path.rsplit("/", 1)[1]))
                if path == "/api/library":
                    query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
                    return self._json(200, {"pages": self.studio.library_search(query)})
                if path == "/api/marks":
                    return self._json(200, {"marks": self.studio.marks(), "summary": self.studio.mark_summary()})
            if method in ("PUT", "POST") and path.startswith("/api/"):
                self._guard_write()
                body = self._body()
                if method == "PUT" and path == "/api/state":
                    return self._json(200, self.studio.save_state(body))
                if method == "POST" and path == "/api/check":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(202, self.checks.start(body.get("text"), body.get("ideaId")))
                if method == "PUT" and path == "/api/settings":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(200, self.studio.edit_settings(body.get("changes")))
                if method == "POST" and path == "/api/idea":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(201, self.studio.create_idea(body.get("title"), body.get("pitch"),
                                                                   body.get("problem")))
                if method == "POST" and path == "/api/idea/remove":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(200, self.studio.remove_idea(body.get("id")))
                if method == "POST" and path == "/api/agent":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(200, self.agent.ask(body.get("question"), str(body.get("scope") or "")[:300],
                                                          body.get("context")))
                if method == "POST" and path == "/api/build":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    idea = next((i for i in read_ideas(self.studio.ideas_dir) if i["id"] == body.get("ideaId")), None)
                    if idea is None:
                        raise StudioError(404, "no such idea")
                    steps = [str(x)[:300] for x in (body.get("steps") or [])][:30]
                    return self._json(200, {"task": self.agent.file_build(idea, steps)})
                if method == "POST" and path == "/api/library/merge":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(200, self.studio.merge_pages(body.get("keep")))
                if method == "POST" and path == "/api/library/unmerge":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(200, self.studio.undo_merge(body.get("plan")))
                if method == "POST" and path == "/api/mark":
                    if not isinstance(body, dict):
                        raise StudioError(400, "send an object")
                    return self._json(200, self.studio.mark(body.get("name"), body.get("mark"), body.get("undo")))
            return self._json(404, {"error": "not found"})
        except StudioError as error:
            return self._json(error.status, {"error": str(error)})
        except Exception as error:  # a broken file must not take the server down
            print(f"{SCRIPT_NAME}: {method} {path}: {type(error).__name__}: {error}", file=sys.stderr)
            return self._json(500, {"error": f"{type(error).__name__}"})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_OPTIONS(self):
        """The pre-flight a sandboxed studio page sends before a call that carries the token."""
        path = urlsplit(self.path).path
        if not self._host_ok():
            return self._json(421, {"error": "wrong host"})
        if not self._sandboxed_api(path):
            return self._json(404, {"error": "not found"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "null")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-GitRadar-Studio")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()


def make_server(studio, port, token=None, checks=None, agent=None):
    handler = type("StudioHandler", (Handler,), {"studio": studio, "checks": checks,
                                                 "agent": agent or Agent(studio.settings),
                                                 "token": token or secrets.token_urlsafe(24)})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    handler.port = server.server_address[1]
    return server


def parse_args(argv):
    args = argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return None
    command, options = args[0], {"port": None}
    if command not in ("serve", "data"):
        raise SystemExit(f"{SCRIPT_NAME}: unknown command {command!r} (serve or data)")
    rest = args[1:]
    while rest:
        flag = rest.pop(0)
        if flag == "--port" and rest:
            try:
                options["port"] = int(rest.pop(0))
            except ValueError:
                raise SystemExit(f"{SCRIPT_NAME}: --port needs a number")
        elif flag == "--settings" and rest:
            rest.pop(0)  # the radar module reads it from sys.argv
        else:
            raise SystemExit(f"{SCRIPT_NAME}: unexpected {flag!r}")
    return command, options


def main(argv):
    parsed = parse_args(argv)
    if parsed is None:
        return 0
    command, options = parsed
    radar = load_radar_module()
    studio = Studio(radar)
    if command == "data":
        print(json.dumps(studio.data(), ensure_ascii=False))
        return 0
    port = options["port"] if options["port"] is not None else radar.SETTINGS["studio.port"]
    settings_path = radar.SETTINGS_PATH and os.path.abspath(radar.SETTINGS_PATH)
    server = make_server(studio, port, checks=CheckRunner(studio, settings_path))
    print(f"GitRadar Studio: http://127.0.0.1:{server.server_address[1]}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
