"""Shared scratch-wiki helpers for the library tool tests. Invented pages only."""

import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


def glued_page(repo, created="2026-08-16", body="Body line.\n"):
    return (
        "---\n"
        f"title: {repo}\n"
        f"created: {created}\n"
        "type: repo\n"
        "adoption_status: evaluated\n"
        "what_we_did: ---\n"
        f"# {repo}\n"
        "\n"
        f"{body}"
    ).encode()


def clean_page(repo, created="2026-08-16"):
    return (
        "---\n"
        f"title: {repo}\n"
        f"created: {created}\n"
        "what_we_did: \"\"\n"
        "---\n"
        "\n"
        f"# {repo}\n"
    ).encode()


def git(folder, *args):
    return subprocess.run(
        ["git", "-C", folder, "-c", "user.name=Test", "-c", "user.email=t@example.invalid", *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def make_wiki(testcase, pages):
    """A scratch git repo with repos/<name> for each (name, bytes). Returns its path."""
    folder = tempfile.mkdtemp(prefix="gitradar-library-test-")
    testcase.addCleanup(shutil.rmtree, folder, True)
    os.makedirs(os.path.join(folder, "repos"))
    for name, data in pages.items():
        with open(os.path.join(folder, "repos", name), "wb") as handle:
            handle.write(data)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "t@example.invalid")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "start")
    return folder


def scratch_folder(testcase, prefix="gitradar-library-scratch-"):
    folder = tempfile.mkdtemp(prefix=prefix)
    testcase.addCleanup(shutil.rmtree, folder, True)
    return folder


def snapshot(folder):
    """Every file under folder (outside .git) as {relative path: bytes}."""
    found = {}
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != ".git"]
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder)] = handle.read()
    return found


def make_wiki_files(testcase, files):
    """A scratch git repo with the given {relative path: bytes}. Returns its path."""
    folder = tempfile.mkdtemp(prefix="gitradar-library-test-")
    testcase.addCleanup(shutil.rmtree, folder, True)
    for rel, data in files.items():
        path = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "t@example.invalid")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "start")
    return folder


def repo_page(title, created="2026-08-01", updated=None, stars=10, classification="ADOPT",
              what="", adoption="evaluated", desc="A small tool.", extra="", why="Stock reason.",
              glued=False):
    """An invented library page in the radar's usual shape, as bytes."""
    what_line = f"what_we_did: {what}" if what else 'what_we_did: ""'
    head = [
        "---",
        f"title: {title}",
        f"created: {created}",
        f"updated: {updated or created}",
        "type: repo",
        "tags: [gitradar, tools]",
        f"stars: {stars}",
        "language: Go",
        f"classification: {classification}",
        f"adoption_status: {adoption}",
        f"upstream_url: https://github.com/{title}",
        f"why_it_matters: {why}",
    ]
    if glued:
        head.append("what_we_did: ---")
    else:
        head += [what_line, "---"]
    body = ["", f"# {title}", "", f"**Classification:** {classification} | **Score:** 50.0", "",
            desc, "", f"**Why it matters:** {why}", ""]
    if extra:
        body += [extra, ""]
    return "\n".join(head + body).encode()
