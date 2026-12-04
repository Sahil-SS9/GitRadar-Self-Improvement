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
import datetime
import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from urllib.parse import urlparse

FORMAT = 1
MASK = "[REDACTED]"
# Headers that carry a credential, whatever the scheme.
SECRET_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "x-auth-token"})
SECRET_NAME = re.compile(r"(?i)(token|secret|password|api[_-]?key|credential)")
MIN_SECRET_LENGTH = 8  # shorter values are not learned: they would mask ordinary words
# What a replay hands to a program that asks the GitHub CLI for a login. Not a credential, and long
# enough that the redactor would mask it if it ever leaked into a file.
STAND_IN_TOKEN = "replay-stand-in-login-value"
MONOTONIC_BASE = 100000.0  # monotonic clocks have an arbitrary start; this one never reads as zero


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


class VirtualClock:
    """A clock that stands still until the run waits.

    Time moves only by what the program sleeps, plus the time each outside call took (added by the
    recorder, and by the replayer from the recording). The same recording therefore always produces
    the same readings, down to the file names that carry HHMM.
    """

    def __init__(self, start):
        if start.tzinfo is None:
            raise ValueError("the start of a recording must carry a timezone")
        self.start = start.astimezone(datetime.timezone.utc)
        self.elapsed = 0.0

    def advance(self, seconds):
        self.elapsed += seconds

    def now(self):
        return self.start + datetime.timedelta(microseconds=round(self.elapsed * 1e6))

    def now_us(self):
        """Microseconds since the epoch, as an exact integer."""
        return int(self.start.timestamp()) * 10**6 + self.start.microsecond + round(self.elapsed * 1e6)

    def time(self):
        return self.now_us() / 1e6

    def monotonic(self):
        return MONOTONIC_BASE + self.elapsed


def _frozen_classes(clock):
    """Subclasses of datetime and date whose idea of now is the virtual clock."""
    real_datetime, real_date = datetime.datetime, datetime.date

    class FrozenDatetime(real_datetime):
        @classmethod
        def _from(cls, moment):
            return cls(moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second,
                       moment.microsecond, moment.tzinfo)

        @classmethod
        def now(cls, tz=None):
            moment = clock.now()
            # The local zone is forced to UTC while hooked, so naive local time is naive UTC.
            return cls._from(moment.replace(tzinfo=None) if tz is None else moment.astimezone(tz))

        @classmethod
        def utcnow(cls):
            return cls._from(clock.now().replace(tzinfo=None))

        @classmethod
        def today(cls):
            return cls.now()

    class FrozenDate(real_date):
        @classmethod
        def today(cls):
            moment = clock.now()
            return cls(moment.year, moment.month, moment.day)

    return FrozenDatetime, FrozenDate


class Hooks:
    """Replace the clock, waiting, run ids and the GitHub login lookup for as long as the block runs.

    Everything is put back on exit, even after an error. `real_sleep` is given only when recording
    (the run must really wait there); `record_login` is given only when recording (the real login
    lookup runs and its token is learned so it can be masked); otherwise the lookup is answered with
    a stand-in and nothing is started.
    """

    _active = False

    def __init__(self, clock, seed, log=None, real_sleep=None, real_run=None, record_login=None, login_returncode=0):
        self.clock = clock
        self.seed = seed
        self.log = log or (lambda event: None)
        self.real_sleep = real_sleep
        self.real_run = real_run or subprocess.run
        self.record_login = record_login
        self.login_returncode = login_returncode
        self._uuid_count = 0
        self._saved = None

    # -- the replacements -------------------------------------------------------------------
    def _sleep(self, seconds):
        seconds = float(seconds)
        if seconds < 0:
            raise ValueError("sleep length must be non-negative")
        if self.real_sleep is not None:
            self.real_sleep(seconds)
        self.clock.advance(seconds)
        self.log({"t": "sleep", "s": seconds})

    def _uuid4(self):
        self._uuid_count += 1
        digest = hashlib.sha256(f"{self.seed}:{self._uuid_count}".encode()).digest()
        return uuid.UUID(bytes=digest[:16], version=4)

    def _run(self, args, *more, **kwargs):
        if not (isinstance(args, (list, tuple)) and list(args) == ["gh", "auth", "token"]):
            return self.real_run(args, *more, **kwargs)
        if self.record_login is not None:
            done = self.real_run(args, *more, **kwargs)
            if done.returncode == 0:
                out = done.stdout.decode() if isinstance(done.stdout, bytes) else (done.stdout or "")
                self.record_login.learn(out.strip())
            self.log({"t": "login", "returncode": done.returncode})
            return done
        returncode = self.login_returncode
        self.log({"t": "login", "returncode": returncode})
        text = kwargs.get("text") or kwargs.get("universal_newlines") or kwargs.get("encoding") or kwargs.get("errors")
        out = (STAND_IN_TOKEN + "\n") if returncode == 0 else ""
        out, err = (out, "") if text else (out.encode(), b"")
        captured = kwargs.get("capture_output") or kwargs.get("stdout") == subprocess.PIPE
        return subprocess.CompletedProcess(args, returncode, out if captured else None, err if captured else None)

    # -- install and remove ----------------------------------------------------------------
    def __enter__(self):
        if Hooks._active:
            raise RuntimeError("replay hooks are already installed; they cannot be nested")
        Hooks._active = True
        clock = self.clock
        real_localtime, real_gmtime = time.localtime, time.gmtime
        real_strftime, real_ctime, real_asctime = time.strftime, time.ctime, time.asctime
        frozen_datetime, frozen_date = _frozen_classes(clock)
        self._saved = {
            (time, name): getattr(time, name)
            for name in ("sleep", "time", "time_ns", "monotonic", "monotonic_ns", "perf_counter", "perf_counter_ns",
                         "localtime", "gmtime", "strftime", "ctime", "asctime")
        }
        self._saved[(datetime, "datetime")] = datetime.datetime
        self._saved[(datetime, "date")] = datetime.date
        self._saved[(uuid, "uuid4")] = uuid.uuid4
        self._saved[(subprocess, "run")] = subprocess.run
        self._tz = os.environ.get("TZ")
        replacements = {
            (time, "sleep"): self._sleep,
            (time, "time"): clock.time,
            (time, "time_ns"): lambda: clock.now_us() * 1000,
            (time, "monotonic"): clock.monotonic,
            (time, "monotonic_ns"): lambda: round(clock.monotonic() * 1e9),
            (time, "perf_counter"): clock.monotonic,
            (time, "perf_counter_ns"): lambda: round(clock.monotonic() * 1e9),
            (time, "localtime"): lambda secs=None: real_localtime(clock.time() if secs is None else secs),
            (time, "gmtime"): lambda secs=None: real_gmtime(clock.time() if secs is None else secs),
            (time, "strftime"): lambda fmt, t=None: real_strftime(fmt, real_localtime(clock.time()) if t is None else t),
            (time, "ctime"): lambda secs=None: real_ctime(clock.time() if secs is None else secs),
            (time, "asctime"): lambda t=None: real_asctime(real_localtime(clock.time()) if t is None else t),
            (datetime, "datetime"): frozen_datetime,
            (datetime, "date"): frozen_date,
            (uuid, "uuid4"): self._uuid4,
            (subprocess, "run"): self._run,
        }
        try:
            for (module, name), value in replacements.items():
                setattr(module, name, value)
            os.environ["TZ"] = "UTC"
            time.tzset()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        if self._saved is not None:
            for (module, name), value in self._saved.items():
                setattr(module, name, value)
            self._saved = None
            if self._tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = self._tz
            time.tzset()
        Hooks._active = False
        return False
