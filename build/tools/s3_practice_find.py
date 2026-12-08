#!/usr/bin/env python3
"""Find, myself, the repos that already do each practice idea.

The practice set is not an exam and nothing is scored against a bar: its job is to
say whether the idea check finds repos that exist, for ideas nobody has shown the
code before. Twenty ideas, each with a query or two written from the idea's own
subject, and the top handful of GitHub's best-match answer kept with the query
that found it - so every expected repo can be traced back to a search a person
could have typed. Star counts are kept with each answer: half the set is meant to
be small repositories, the ones a star sort would have buried.

Writes build/s3/practice/ideas.json. Read-only apart from that file.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "s3", "practice", "ideas.json")
USER_AGENT = "GitRadarPractice/1.0"

IDEAS = [
    ("markdown-to-pdf",
     "a command line tool that turns a folder of markdown files into one pdf with a table of contents",
     ["markdown pdf converter command line"]),
    ("podcast-sync",
     "a tool that downloads my podcast subscriptions and copies them onto a portable player",
     ["podcast sync player", "podcast downloader"]),
    ("k8s-log-tui",
     "a terminal program that shows the logs of all my kubernetes pods next to each other",
     ["kubernetes logs terminal ui"]),
    ("subtitle-timing",
     "an editor that shifts and retimes subtitles so they line up with the video",
     ["subtitle timing shift retime"]),
    ("photo-gallery-site",
     "a static site generator that builds a gallery from a folder of photos",
     ["static photo gallery generator"]),
    ("chess-engine",
     "a chess engine written in rust that speaks the uci protocol",
     ["chess engine uci rust"]),
    ("text-to-diagram",
     "a tool that draws architecture diagrams from a plain text description",
     ["diagram from text architecture"]),
    ("http-load-test",
     "a command line tool that sends many concurrent requests and reports latency percentiles",
     ["http load testing command line"]),
    ("image-compress",
     "a cli that losslessly compresses images in a directory and keeps the originals",
     ["image compression command line lossless"]),
    ("json-schema-check",
     "a library that validates http api responses against a json schema and reports the first error",
     ["json schema validation library"]),
    ("rss-to-email",
     "a program that watches rss feeds and emails me the new posts",
     ["rss feed email digest"]),
    ("git-standup",
     "a command that shows what I committed yesterday across all my repositories",
     ["git standup report tool"]),
    ("csv-to-sqlite",
     "a script that loads a folder of csv files into a sqlite database",
     ["csv to sqlite import"]),
    ("ssh-tunnel-manager",
     "a tool that keeps my ssh tunnels open and restarts them when they drop",
     ["ssh tunnel manager"]),
    ("yaml-lint",
     "a command line linter for kubernetes yaml that explains what is wrong",
     ["kubernetes yaml lint"]),
    ("dotfiles-installer",
     "a bootstrap script that installs my dotfiles on a new machine",
     ["dotfiles installer bootstrap"]),
    ("markdown-table-format",
     "a formatter that aligns the columns of markdown tables",
     ["markdown table formatter"]),
    ("pdf-merge",
     "a command line tool that merges pdf files and adds bookmarks",
     ["pdf merge command line"]),
    ("screenshot-ocr",
     "a tool that reads the text out of a screenshot and copies it to the clipboard",
     ["screenshot ocr text"]),
    ("task-timer",
     "a terminal timer that logs how long I spend on each task",
     ["terminal time tracking task"]),
]

TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
if not TOKEN:
    TOKEN = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True).stdout.strip()


def search(query, per_page=10):
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": query, "per_page": per_page})
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": USER_AGENT})
    request.add_header("Authorization", f"Bearer {TOKEN}")
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.loads(answer.read().decode("utf-8")).get("items", [])
    except urllib.error.HTTPError as error:
        print(f"  search failed: HTTP {error.code}", file=sys.stderr)
        return []


def main():
    if not TOKEN:
        print("no GitHub token", file=sys.stderr)
        return 2
    ideas = []
    for name, sentence, queries in IDEAS:
        kept, seen = [], set()
        for query in queries:
            for item in search(query):
                full = item.get("full_name") or ""
                if not full or full.lower() in seen:
                    continue
                # Keep only what actually looks like the idea: the words of the
                # query in its name, description or topics, and not a fork.
                haystack = " ".join([full, item.get("description") or "",
                                     " ".join(item.get("topics") or [])]).lower()
                words = [word for word in query.split() if len(word) > 3]
                if item.get("fork") or sum(word in haystack for word in words) < 2:
                    continue
                seen.add(full.lower())
                kept.append({"repo": full, "description": (item.get("description") or "")[:200],
                             "stars": item.get("stargazers_count"),
                             "found_by": query})
                if len(kept) == 3:
                    break
            time.sleep(2)          # thirty searches a minute
            if len(kept) == 3:
                break
        kept.sort(key=lambda entry: entry.get("stars") if entry.get("stars") is not None else 10**9)
        kept = kept[:3]
        print(f"{name}: {[(entry['repo'], entry.get('stars')) for entry in kept]}")
        ideas.append({"id": name, "idea": sentence, "answers": kept})
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as handle:
        json.dump({"source": "found by the builder with GitHub's best-match search",
                   "ideas": ideas}, handle, indent=2)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
