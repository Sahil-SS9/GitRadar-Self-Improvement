#!/usr/bin/env python3
"""Record a run's outside calls, then replay them: the same run, offline, as often as you like.

    gitradar-replay.py record --into FOLDER -- SCRIPT [ARGS...]
    gitradar-replay.py replay --from FOLDER -- SCRIPT [ARGS...]
    gitradar-replay.py check FOLDER

A recording holds every HTTP exchange of one run, the GitHub login lookup, and
every wait, as JSON lines. It never holds a credential: the Authorization
header and any token the run was given are masked before anything is written.
Replaying serves the recorded answers with no network, a clock that only moves
when the run waits, and run ids that repeat, so the same recording gives the
same output every time. Two programs fed the same recording can then be
compared file by file.

The standard library only. Nothing here is specific to one installation.
"""

import base64
import hashlib
import json
import os
import re
from urllib.parse import urlparse

FORMAT = 1
MASK = "[REDACTED]"
# Headers that carry a credential, whatever the scheme.
SECRET_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "x-auth-token"})
SECRET_NAME = re.compile(r"(?i)(token|secret|password|api[_-]?key|credential)")
MIN_SECRET_LENGTH = 8  # shorter values are not learned: they would mask ordinary words


class Redactor:
    """Masks credentials in anything that is about to be written to a recording."""

    def __init__(self):
        self.secrets = set()
        self.count = 0  # how many times something was masked

    def learn(self, value):
        if isinstance(value, str) and len(value.strip()) >= MIN_SECRET_LENGTH:
            self.secrets.add(value.strip())

    def learn_environment(self, environ):
        for name, value in environ.items():
            if SECRET_NAME.search(name):
                self.learn(value)

    def text(self, text):
        for secret in sorted(self.secrets, key=len, reverse=True):
            hits = text.count(secret)
            if hits:
                text = text.replace(secret, MASK)
                self.count += hits
        return text

    def headers(self, headers):
        """Lowercase the names, and mask the value of every credential header (keeping its scheme)."""
        out = {}
        for name, value in headers.items():
            lower = name.lower()
            value = str(value)
            if lower in SECRET_HEADERS:
                scheme, _, rest = value.partition(" ")
                if rest and scheme.lower() in ("bearer", "token", "basic"):
                    self.learn(rest)
                    out[lower] = f"{scheme} {MASK}"
                else:
                    self.learn(value)
                    out[lower] = MASK
                self.count += 1
            else:
                out[lower] = self.text(value)
        return out


def find_secrets(text, secrets):
    """How many of the given credential values still appear in text (for the check command)."""
    return sum(text.count(s) for s in secrets if s)


def request_key(method, url, body):
    """What makes two requests the same: method, address and a fingerprint of the body. Not headers."""
    fingerprint = hashlib.sha256(body).hexdigest()[:16] if body else "-"
    return f"{method} {url} {fingerprint}"


def classify_url(url):
    """The kind of call a URL is, for counting against the GitHub allowances."""
    parsed = urlparse(url)
    if parsed.hostname == "api.github.com":
        return "search" if parsed.path.startswith("/search/") else "core"
    if parsed.hostname == "github.com" and parsed.path.startswith("/trending"):
        return "trending"
    return "other"


def count_calls(events):
    counts = {"search": 0, "core": 0, "trending": 0, "other": 0}
    for event in events:
        if event.get("t") == "http":
            counts[classify_url(event.get("url", ""))] += 1
    counts["total"] = sum(counts.values())
    return counts


def write_events(path, events):
    """One JSON object per line, plain ASCII, so any tool can read or diff the file."""
    with open(path, "w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True) + "\n")


def read_events(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def pack_body(raw):
    """A body as text when it is text, base64 when it is not: nothing is lost either way."""
    if raw is None:
        return {"body": None}
    try:
        return {"body": raw.decode("utf-8")}
    except UnicodeDecodeError:
        return {"body_b64": base64.b64encode(raw).decode("ascii")}


def unpack_body(fields):
    if "body_b64" in fields:
        return base64.b64decode(fields["body_b64"])
    body = fields.get("body")
    return None if body is None else body.encode("utf-8")
