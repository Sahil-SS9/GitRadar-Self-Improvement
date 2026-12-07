#!/usr/bin/env python3
"""Record a run's outside calls, then replay them: the same run, offline, as often as you like.

    gitradar-replay.py record --into FOLDER -- SCRIPT [ARGS...]
    gitradar-replay.py replay --from FOLDER -- SCRIPT [ARGS...]
    gitradar-replay.py check FOLDER

A recording holds every HTTP exchange of one run, the GitHub login lookup, and
every wait, as JSON lines. A recording is only kept after its safety checks:
the Authorization header and any token the run was given are masked as it is
written, only the few response headers a replay can need are kept, and before
a recording is kept everything in it is scanned again, in the forms a value can
hide in (JSON strings, JSON inside JSON, percent-encoding, base64 bodies). If
anything credential-shaped is found, the whole recording is removed, one line
says so without showing the value, and the command exits 2. The same happens if
writing or checking fails, or SIGTERM or SIGHUP arrives during those steps.
SIGKILL or a power cut cannot be cleaned up from inside the process; do not
use a recording left behind by such an interruption.
What the check does not open: base64 text inside a JSON field is not opened
(GitHub serves file contents that way; nothing the shipped scripts ask for comes
back like that). The recorder refuses non-text answers and any answer that
declares a non-identity encoding; it does not decompress them. An answer must
be UTF-8 text without ASCII control characters other than tabs and line breaks.
An absent or empty body is fine.
Replaying serves the recorded answers with no network, a clock that only moves
when the run waits, and run ids that repeat, so the same recording gives the
same output every time. Two programs fed the same recording can then be
compared file by file.

What it can and cannot see. The recorder only sees traffic that goes through
the Python calls it hooks: urllib, http.client and the login lookup (the gh
command). Another HTTP library, a raw socket or a child process that talks to
the network on its own is not recorded (and is not replayed). Because of that,
replay does not rely on its hooks to stay offline. Run as a command, `replay`
puts the program, and everything the program starts, in a network namespace of
its own (`unshare --map-current-user --net`): there is no network device in it
but loopback, so nothing can leave the machine. If that namespace cannot be
set up, replay is refused with one line and exit code 2; it never falls back to
the hooks alone. It needs the `unshare` tool and user namespaces. Unix-domain
sockets on disk are not network traffic and are not blocked. `record` is not
isolated, because it has to reach the real network.

The standard library only. Nothing here is specific to one installation.
"""

import base64
import datetime
import hashlib
import http.client
import importlib
import io
import json
import os
import re
import runpy
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import argparse
from urllib.parse import unquote, urlparse

FORMAT = 1
MASK = "[REDACTED]"
# Headers that carry a credential, whatever the scheme.
SECRET_HEADERS = frozenset({"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "x-auth-token"})
# The only response headers a recording keeps. A replay answers a program from the recording, and a program
# can only act on what it reads: the status, the body and a few plain headers. Anything else (cookies, ids,
# scopes, account details) is dropped before it is written, so it cannot leak. The caller sees the same set
# while recording as it will on every replay.
# `x-ratelimit-remaining` is kept because the search reads it to tell a spent
# quota (a rate limit) from a refusal to act (a permission problem); without it
# a replayed refusal would carry a different label than the real one did.
KEPT_RESPONSE_HEADERS = frozenset({"content-type", "content-encoding", "link", "etag",
                                   "last-modified", "retry-after", "x-ratelimit-remaining"})
KEPT_RESPONSE_HEADER_PREFIXES = ("x-ratelimit-",)
SECRET_NAME = re.compile(r"(?i)(token|secret|password|api[_-]?key|credential)")
MIN_SECRET_LENGTH = 8  # shorter values are not learned: they would mask ordinary words
# What a replay hands to a program that asks the GitHub CLI for a login. Not a credential, and long
# enough that the redactor would mask it if it ever leaked into a file.
STAND_IN_TOKEN = "replay-stand-in-login-value"
MONOTONIC_BASE = 100000.0  # monotonic clocks have an arbitrary start; this one never reads as zero
_REAL_MONOTONIC = time.monotonic  # read when this file loads, before any hook can replace it
_NO_TIMEOUT = object()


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

    def pairs(self, items):
        """Header (name, value) pairs as [lowercase name, value] lists, in order, credentials masked.

        A real answer can carry the same header twice (Set-Cookie), which a dict would lose.
        """
        out = []
        for name, value in items:
            (masked,) = self.headers({name: value}).items()
            out.append([masked[0], masked[1]])
        return out


def keep_response_headers(items):
    """The (name, value) pairs of a real answer that a replay can need, in their order."""
    return [(name, value) for name, value in items
            if name.lower() in KEPT_RESPONSE_HEADERS or name.lower().startswith(KEPT_RESPONSE_HEADER_PREFIXES)]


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

    def __init__(self, clock, seed, log=None, real_sleep=None, real_run=None, record_login=None, login_returncode=0, urlopen=None):
        self.urlopen = urlopen
        self.clock = clock
        self.seed = seed
        self.log = log or (lambda event: None)
        self.real_sleep = real_sleep
        self.real_run = real_run or subprocess.run
        self.record_login = record_login
        # one code, or the codes of each lookup in the order they happened (the last repeats)
        self.login_codes = list(login_returncode) if isinstance(login_returncode, (list, tuple)) else [login_returncode]
        self._uuid_count = 0
        self._saved = None
        self._children = 0  # how many real child processes are being waited for right now

    # -- the replacements -------------------------------------------------------------------
    def _sleep(self, seconds):
        seconds = float(seconds)
        if seconds < 0:
            raise ValueError("sleep length must be non-negative")
        if self._children:
            # subprocess waits for a child by calling time.sleep in a loop. That is the library waiting,
            # not the program under test sleeping, and it takes a different number of turns every time:
            # logging it would give every recording a different list of sleeps, and a replay (which starts
            # no child) could never match. So it really sleeps, unlogged, and the virtual clock stays put.
            self._saved[(time, "sleep")](seconds)
            return
        if self.real_sleep is not None:
            self.real_sleep(seconds)
        self.clock.advance(seconds)
        self.log({"t": "sleep", "s": seconds})

    def _uuid4(self):
        self._uuid_count += 1
        digest = hashlib.sha256(f"{self.seed}:{self._uuid_count}".encode()).digest()
        return uuid.UUID(bytes=digest[:16], version=4)

    def _real_child(self, args, *more, **kwargs):
        """Run a real child process; the library's own waiting inside it is not the program's."""
        self._children += 1
        try:
            return self.real_run(args, *more, **kwargs)
        finally:
            self._children -= 1

    def _run(self, args, *more, **kwargs):
        if not (isinstance(args, (list, tuple)) and list(args) == ["gh", "auth", "token"]):
            return self._real_child(args, *more, **kwargs)
        if self.record_login is not None:
            done = self._real_child(args, *more, **kwargs)
            if done.returncode == 0:
                out = done.stdout.decode() if isinstance(done.stdout, bytes) else (done.stdout or "")
                self.record_login.learn(out.strip())
            self.log({"t": "login", "returncode": done.returncode})
            return done
        returncode = self.login_codes.pop(0) if len(self.login_codes) > 1 else self.login_codes[0]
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
        if self.urlopen is not None:
            self._saved[(urllib.request, "urlopen")] = urllib.request.urlopen
            replacements[(urllib.request, "urlopen")] = self.urlopen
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


# ---- outside HTTP calls ----------------------------------------------------------------------------


class ReplayMiss(urllib.error.URLError):
    """A request the recording has no answer for. It looks like a network failure to the program under
    test (which is how a program must already cope with the network), and is listed so a run that
    asked for something new is never mistaken for a faithful replay."""

    def __init__(self, what):
        super().__init__(f"replay: {what}")
        self.what = what


class ReplayResponse(io.BytesIO):
    """The part of an HTTP response the scripts use: read(), status, reason, headers, as a context manager."""

    def __init__(self, url, status, reason, header_pairs, body, read_error=None):
        super().__init__(body)
        self.url, self.status, self.code, self.reason = url, status, status, reason
        self.headers = _message(header_pairs)
        self._read_error = read_error

    def read(self, *args):
        if self._read_error is not None:
            raise self._read_error
        return super().read(*args)

    def getcode(self):
        return self.status

    def geturl(self):
        return self.url

    def info(self):
        return self.headers

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def getheaders(self):
        return list(self.headers.items())


def _message(header_pairs):
    message = http.client.HTTPMessage()
    for name, value in header_pairs:
        message[name] = value
    return message


def _request_parts(request, data):
    """(method, url, header items, body bytes or None) for whatever urlopen was given."""
    if isinstance(request, str):
        body = data
        return ("GET" if body is None else "POST"), request, [], body
    body = request.data if data is None else data
    if isinstance(body, str):
        body = body.encode("utf-8")
    if body is not None and not isinstance(body, (bytes, bytearray)):
        raise TypeError("the replay harness records bytes bodies only")
    return request.get_method(), request.full_url, list(request.header_items()), None if body is None else bytes(body)


def _qualified(exc):
    kind = type(exc)
    return kind.__name__ if kind.__module__ == "builtins" else f"{kind.__module__}.{kind.__name__}"


def _text_or_none(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


# Exceptions a replay can rebuild from their recorded name. Anything else is refused, never guessed.
REBUILDABLE = {
    "TimeoutError": TimeoutError, "socket.timeout": TimeoutError, "ConnectionError": ConnectionError,
    "ConnectionResetError": ConnectionResetError, "ConnectionRefusedError": ConnectionRefusedError,
    "ConnectionAbortedError": ConnectionAbortedError, "BrokenPipeError": BrokenPipeError, "OSError": OSError,
    "EOFError": EOFError, "ssl.SSLError": ssl.SSLError, "ssl.SSLEOFError": ssl.SSLEOFError,
    "http.client.RemoteDisconnected": http.client.RemoteDisconnected, "http.client.BadStatusLine": http.client.BadStatusLine,
    "http.client.IncompleteRead": lambda message: http.client.IncompleteRead(b"", None),
    "http.client.HTTPException": http.client.HTTPException,
}


def _rebuild(type_name, message):
    maker = REBUILDABLE.get(type_name)
    return None if maker is None else maker(message)


class Recorder:
    """Stands in for urllib.request.urlopen while recording: asks the real one, logs the exchange, and
    gives the caller an answer that behaves exactly as a replay's will."""

    def __init__(self, clock, redactor, real_urlopen, log, real_monotonic=None):
        self.clock, self.redactor, self.real_urlopen, self.log = clock, redactor, real_urlopen, log
        self.real_monotonic = real_monotonic or _REAL_MONOTONIC
        self.count = 0

    def urlopen(self, request, data=None, timeout=_NO_TIMEOUT, **kwargs):
        method, url, header_items, body = _request_parts(request, data)
        self.count += 1
        event = _request_event(self.redactor, self.count, method, url, header_items, body, None if timeout is _NO_TIMEOUT else timeout)
        extra = {} if timeout is _NO_TIMEOUT else {"timeout": timeout}
        started = self.real_monotonic()
        raised = None
        try:
            real = self.real_urlopen(request, data, **extra, **kwargs)
            try:
                with real:
                    # one step at a time: if read() fails, the status and headers are already known
                    status = getattr(real, "status", None) or real.getcode()
                    reason = getattr(real, "reason", "")
                    pairs = keep_response_headers(real.headers.items())
                    raw = real.read()
            except urllib.error.HTTPError:
                raise
            except Exception as exc:  # the answer broke while being read
                event["resp"] = {"kind": "read_error", "status": status, "reason": reason, "headers": self.redactor.pairs(pairs),
                                 "type": _qualified(exc), "message": self.redactor.text(str(exc))}
                raised = exc
            else:
                event["resp"] = {"kind": "response", "status": status, "reason": reason, "headers": self.redactor.pairs(pairs),
                                 **_body_fields(self.redactor, raw)}
                answer = ReplayResponse(url, status, reason, pairs, raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read() if exc.fp is not None else b""
            pairs = keep_response_headers(exc.headers.items()) if exc.headers is not None else []
            event["resp"] = {"kind": "http_error", "code": exc.code, "reason": exc.reason, "headers": self.redactor.pairs(pairs),
                             **_body_fields(self.redactor, raw)}
            raised = urllib.error.HTTPError(exc.url or url, exc.code, exc.reason, _message(pairs), io.BytesIO(raw))
        except urllib.error.URLError as exc:
            event["resp"] = {"kind": "url_error", "reason": self.redactor.text(str(exc.reason))}
            raised = exc
        except Exception as exc:
            event["resp"] = {"kind": "exception", "type": _qualified(exc), "message": self.redactor.text(str(exc))}
            raised = exc
        spent = max(0.0, round(self.real_monotonic() - started, 3))
        event["dt"] = spent
        self.clock.advance(spent)
        self.log(event)
        if raised is not None:
            raise raised
        return answer


class Replayer:
    """Stands in for urllib.request.urlopen while replaying: answers from the recording, never the network."""

    def __init__(self, clock, events, log):
        self.clock, self.log = clock, log
        self.redactor = Redactor()
        self.redactor.learn(STAND_IN_TOKEN)
        self.queues = {}
        for event in events:
            if event.get("t") == "http":
                self.queues.setdefault(event["key"], []).append(event)
        self.misses = []
        self.count = 0

    def unused(self):
        """Keys of recorded answers nobody asked for, one entry per unused answer."""
        return [key for key, queue in self.queues.items() for _ in queue]

    def urlopen(self, request, data=None, timeout=_NO_TIMEOUT, **kwargs):
        method, url, header_items, body = _request_parts(request, data)
        self.count += 1
        shown = None if timeout is _NO_TIMEOUT else timeout
        event = _request_event(self.redactor, self.count, method, url, header_items, body, shown)
        self.log(event)
        queue = self.queues.get(event["key"])
        if not queue:
            return self._miss(event["key"], f"no recorded answer for {event['key']}")
        recorded = queue.pop(0)
        self.clock.advance(recorded.get("dt", 0.0))
        resp = recorded["resp"]
        kind = resp["kind"]
        if kind == "response":
            return ReplayResponse(url, resp["status"], resp["reason"], resp["headers"], unpack_body(resp) or b"")
        if kind == "http_error":
            raise urllib.error.HTTPError(url, resp["code"], resp["reason"], _message(resp["headers"]), io.BytesIO(unpack_body(resp) or b""))
        if kind == "url_error":
            raise urllib.error.URLError(resp["reason"])
        if kind == "exception":
            rebuilt = _rebuild(resp["type"], resp["message"])
            if rebuilt is None:
                return self._miss(event["key"], f"cannot rebuild the recorded {resp['type']} for {event['key']}")
            raise rebuilt
        if kind == "read_error":
            rebuilt = _rebuild(resp["type"], resp["message"])
            if rebuilt is None:
                return self._miss(event["key"], f"cannot rebuild the recorded {resp['type']} for {event['key']}")
            return ReplayResponse(url, resp["status"], resp["reason"], resp["headers"], b"", read_error=rebuilt)
        return self._miss(event["key"], f"unknown recorded answer kind {kind!r}")

    def _miss(self, key, what):
        self.misses.append(what if what.startswith("cannot") else key)
        raise ReplayMiss(what)


def _body_fields(redactor, raw):
    """A body for the log: masked if it is text, exact base64 if it is not."""
    text = _text_or_none(raw)
    return pack_body(raw) if text is None else {"body": redactor.text(text)}


def _request_event(redactor, number, method, url, header_items, body, timeout):
    """The request half of an event, identical in a recording and in a replay so the two can be compared."""
    shown_url = redactor.text(url)
    text = None if body is None else _text_or_none(body)
    masked_body = body if text is None else redactor.text(text).encode("utf-8")
    body_fields = {"body": None} if body is None else _body_fields(redactor, body)
    return {
        "t": "http", "n": number, "method": method, "url": shown_url, "timeout": timeout,
        "key": request_key(method, shown_url, masked_body),
        "req": {"headers": redactor.headers(dict(header_items)), **body_fields},
    }


# ---- the commands --------------------------------------------------------------------------------------


class NetworkGuard:
    """While on, any attempt to reach the network fails with a clear message, so a replay cannot go live
    by accident (a program that opens its own sockets, or a stray import that does)."""

    NAMES = (("create_connection", socket), ("getaddrinfo", socket), ("connect", socket.socket), ("connect_ex", socket.socket))

    def __enter__(self):
        def refuse(*args, **kwargs):
            raise OSError("replay: network access is blocked while replaying")

        self._saved = [(owner, name, getattr(owner, name)) for name, owner in self.NAMES]
        for owner, name, _ in self._saved:
            setattr(owner, name, refuse)
        return self

    def __exit__(self, *exc):
        for owner, name, original in self._saved:
            setattr(owner, name, original)
        return False


def comparable(events):
    """What the program did, without what it was answered: the part of two runs that must be equal."""
    keep = {"http": ("t", "n", "method", "url", "timeout", "key", "req"), "sleep": ("t", "s"), "login": ("t", "returncode")}
    return [{field: event[field] for field in keep.get(event["t"], tuple(event)) if field in event} for event in events]


def run_program(script, args):
    """Run a script exactly as `python script args` would, in this process (so the hooks apply to it).

    Returns the exit code the interpreter would have ended with. The script is not edited, copied or wrapped.
    """
    script = os.path.abspath(script)
    saved_argv, saved_path = sys.argv, list(sys.path)
    sys.argv = [script, *args]
    sys.path.insert(0, os.path.dirname(script))
    try:
        runpy.run_path(script, run_name="__main__")
        return 0
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        print(exc.code, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BaseException:
        traceback.print_exc()
        return 1
    finally:
        sys.argv = saved_argv
        sys.path[:] = saved_path
        sys.stdout.flush()
        sys.stderr.flush()


def _fail(message):
    print(message, file=sys.stderr)
    return 2


# ---- offline by namespace ---------------------------------------------------------------------------------

UNSHARE_OPTIONS = ["--map-current-user", "--net"]  # not "-r": a namespace root bypasses file permission checks
REEXEC_MARK = "GITRADAR_REPLAY_REEXEC"  # stops a loop; it never counts as proof of isolation


def network_interfaces():
    """The network devices this process can see (a namespace of its own has only loopback), or None if unreadable."""
    try:
        with open("/proc/net/dev", encoding="utf-8") as handle:
            lines = handle.read().splitlines()[2:]
    except OSError:
        return None
    return sorted(line.split(":", 1)[0].strip() for line in lines if ":" in line)


def in_offline_namespace():
    names = network_interfaces()
    return names is not None and set(names) <= {"lo"}


def _no_namespace(why):
    return _fail(f"REPLAY: REFUSED: {why}; nothing was run (a replay never runs without a network namespace of its own)")


def _split_program(rest):
    if "--" not in rest:
        return None, None
    at = rest.index("--")
    return rest[:at], rest[at + 1:]


def _parser(command):
    parser = argparse.ArgumentParser(prog=f"gitradar-replay.py {command}", add_help=True)
    if command == "record":
        parser.add_argument("--into", required=True, help="a new or empty folder to write the recording to")
        parser.add_argument("--seed", help="seed for run ids (default: derived from the start time and program name)")
    else:
        parser.add_argument("--from", dest="source", required=True, help="the recording to replay")
        parser.add_argument("--into", help="a folder to write what the replayed run did, and the replay result, to")
    return parser


def _discard(folder):
    """Remove a recording that must not be kept, and say truthfully whether it is gone."""
    try:
        shutil.rmtree(folder)
    except OSError:
        pass
    return "the recording was removed" if not os.path.lexists(folder) else f"the recording could NOT be removed: delete {folder} yourself"


class _RecordingStopped(Exception):
    """A stop signal received while the recording is being written or checked."""


def _finish_recording(folder, events, meta, secrets):
    """Write and check under one cleanup guard; return an error status or None."""
    previous = {}
    closing = kept = False
    phase = "written"

    def stop(signum, _frame):
        nonlocal closing
        if not closing and not kept:
            closing = True  # a second signal must not interrupt disposal
            raise _RecordingStopped(signal.Signals(signum).name)

    try:
        try:
            # Signal handlers are process-wide and only the main thread can set them.
            if threading.current_thread() is threading.main_thread():
                for signum in (signal.SIGTERM, signal.SIGHUP):
                    previous[signum] = signal.signal(signum, stop)
            write_events(os.path.join(folder, "events.jsonl"), events)
            with open(os.path.join(folder, "meta.json"), "w", encoding="utf-8") as handle:
                json.dump(meta, handle, indent=2, sort_keys=True)
                handle.write("\n")
            phase = "checked"
            leaks = scan_for_credentials(folder, sorted(secrets))
            if not leaks:
                kept = True
                return None
            where = ", ".join(f"{name}: {label} x{count}" for name, label, count in leaks)
            problem = f"something credential-shaped, or something the check cannot open, was found in the recording ({where})"
        except _RecordingStopped as stop_error:
            problem = f"writing or checking was interrupted ({stop_error})"
        except Exception as error:
            closing = True
            problem = f"the recording could not be {phase} ({type(error).__name__})"
        finally:
            closing = True
            disposal = "" if kept else _discard(folder)
        return _fail(f"RECORD: REFUSED: {problem}; {disposal}")
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def cmd_record(options, program):
    ns = _parser("record").parse_args(options)
    script, args = program[0], program[1:]
    if not os.path.isfile(script):
        return _fail(f"RECORD: no such program: {script}")
    if os.path.exists(ns.into) and os.listdir(ns.into):
        return _fail(f"RECORD: {ns.into} is not empty; record into a new or empty folder so nothing is overwritten")
    os.makedirs(ns.into, exist_ok=True)

    redactor = Redactor()
    redactor.learn_environment(os.environ)
    env_token = bool(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    start = datetime.datetime.now(datetime.timezone.utc)
    seed = ns.seed or f"{start.isoformat()}:{os.path.basename(script)}"
    clock, events = VirtualClock(start), []
    recorder = Recorder(clock, redactor, urllib.request.urlopen, events.append)
    hooks = Hooks(clock, seed, log=events.append, real_sleep=time.sleep, record_login=redactor, urlopen=recorder.urlopen)
    with hooks:
        code = run_program(script, args)

    sleeps = [e["s"] for e in events if e["t"] == "sleep"]
    meta = {
        "format": FORMAT, "program": os.path.basename(script), "arg_count": len(args), "exit_code": code,
        "clock_start": clock.start.isoformat(), "seed": seed, "calls": count_calls(events),
        "sleeps": {"count": len(sleeps), "seconds": round(sum(sleeps), 3)}, "env_token_present": env_token,
        "masked": redactor.count, "python": sys.version.split()[0],
    }
    refusal = _finish_recording(ns.into, events, meta, redactor.secrets)
    if refusal is not None:
        return refusal
    calls = meta["calls"]
    print(f"RECORDED: {calls['total']} calls ({calls['search']} search, {calls['core']} core, {calls['trending']} trending, "
          f"{calls['other']} other), {len(sleeps)} waits ({meta['sleeps']['seconds']}s), {redactor.count} values masked, "
          f"exit code {code}, into {ns.into}", file=sys.stderr)
    return code


def cmd_replay(options, program):
    if not in_offline_namespace():
        return _no_namespace("this process is not in a network namespace of its own")
    os.environ.pop(REEXEC_MARK, None)
    ns = _parser("replay").parse_args(options)
    script, args = program[0], program[1:]
    meta_path, events_path = os.path.join(ns.source, "meta.json"), os.path.join(ns.source, "events.jsonl")
    if not (os.path.isfile(meta_path) and os.path.isfile(events_path)):
        return _fail(f"REPLAY: no recording at {ns.source} (meta.json and events.jsonl are needed)")
    with open(meta_path, encoding="utf-8") as handle:
        meta = json.load(handle)
    if meta.get("format") != FORMAT:
        return _fail(f"REPLAY: {ns.source} is format {meta.get('format')!r}; this tool reads format {FORMAT}")
    if not os.path.isfile(script):
        return _fail(f"REPLAY: no such program: {script}")
    recorded = read_events(events_path)

    clock, seen = VirtualClock(datetime.datetime.fromisoformat(meta["clock_start"])), []
    replayer = Replayer(clock, recorded, seen.append)
    codes = [e["returncode"] for e in recorded if e["t"] == "login"] or [0]
    hooks = Hooks(clock, meta["seed"], log=seen.append, login_returncode=codes, urlopen=replayer.urlopen)

    # The run must not depend on whose machine it is: tokens come from the recording, not from here.
    names = ("GITHUB_TOKEN", "GH_TOKEN")
    saved = {name: os.environ.get(name) for name in names}
    for name in names:
        os.environ.pop(name, None)
    if meta.get("env_token_present"):
        os.environ["GITHUB_TOKEN"] = STAND_IN_TOKEN
    try:
        with NetworkGuard(), hooks:
            code = run_program(script, args)
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    misses, unused = replayer.misses, replayer.unused()
    result = {"recording": os.path.abspath(ns.source), "program": os.path.basename(script), "program_exit": code,
              "misses": misses, "unused": unused, "calls": count_calls(seen)}
    if ns.into:
        os.makedirs(ns.into, exist_ok=True)
        write_events(os.path.join(ns.into, "events.jsonl"), seen)
        with open(os.path.join(ns.into, "replay-result.json"), "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2, sort_keys=True)
            handle.write("\n")
    if misses:
        print(f"REPLAY: {len(misses)} request(s) had no recording (the program asked for something the recording does not have):", file=sys.stderr)
        for key in misses:
            print(f"REPLAY:   {key}", file=sys.stderr)
    if unused:
        print(f"REPLAY: {len(unused)} recorded answer(s) were never asked for (the program did less than the recording):", file=sys.stderr)
        for key in unused:
            print(f"REPLAY:   {key}", file=sys.stderr)
    if misses:
        return 97
    if unused:
        return 98
    print(f"REPLAYED: {result['calls']['total']} calls, program exit code {code}, nothing missing and nothing unused", file=sys.stderr)
    return code


# Text shaped like a credential. Built from pieces so this file never contains one, and so a scan of this
# public file for credential prefixes finds nothing.
# The prefix "sk-" ends many ordinary words ("risk-", "task-", "kiosk-"), so a repository name such as
# "risk-management-for-trading-agents" looks like an API key (the first live recording had 180 such false
# alarms). A real key is not the tail of a longer word, so a letter in front rules it out. A digit or a
# separator in front does not: "id9sk-..." is still a key. The other prefixes are specific enough to need no rule.
NOT_A_WORD_TAIL = r"(?<![A-Za-z])"
CREDENTIAL_SHAPES = [
    ("a GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("a GitHub fine-grained token", re.compile("github" + r"_pat_[A-Za-z0-9_]{20,}")),
    ("an API key", re.compile(NOT_A_WORD_TAIL + r"sk-[A-Za-z0-9_-]{20,}")),
    ("a chat token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("a key block", re.compile("-----BEGIN [A-Z ]*" + "PRIVATE" + " KEY-----")),
    ("a bearer value", re.compile(r"(?i)\bbearer\s+(?!\[REDACTED\])[A-Za-z0-9._~+/=-]{16,}")),
]
GIVEN_LABEL = "a value this run was given"
UNOPENED_LABEL = "an answer this check cannot open (non-text body or a non-identity encoding)"
NON_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAX_NESTING = 12  # JSON inside JSON inside JSON...; deeper than this is still scanned, as plain text


def _forms(text):
    """The ways one piece of text can be read, so a credential cannot hide in an encoding: as written,
    with escape sequences (backslash-n and the like) read as spaces, and percent-decoded, up to four layers deep."""
    layers, current = [text], text
    for _ in range(4):
        decoded = unquote(current)
        if decoded == current:
            break
        layers.append(decoded)
        current = decoded
    out = []
    for layer in layers:
        out.append(layer)
        flat = re.sub(r"\\[ntrbf]", " ", layer)
        if flat != layer:
            out.append(flat)
    return out


def _strings(value, depth=0):
    """Every string in a JSON value, keys included; a string that is itself JSON is opened too; a base64 body is decoded."""
    if isinstance(value, str):
        yield value
        if depth < MAX_NESTING and value[:1] in ("{", "[", '"'):
            try:
                inner = json.loads(value)
            except ValueError:
                return
            yield from _strings(inner, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(key, depth)
            if key == "body_b64" and isinstance(item, str):
                try:
                    yield base64.b64decode(item).decode("utf-8", errors="replace")
                except ValueError:
                    pass
            yield from _strings(item, depth)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, depth)


def _folder_texts(folder):
    """(path relative to folder, [every form of every text in that file]) for each file, nothing printed."""
    for here, _dirs, files in os.walk(folder):
        for name in sorted(files):
            path = os.path.join(here, name)
            with open(path, "rb") as handle:
                text = handle.read().decode("utf-8", errors="replace")
            texts = [text]  # always the file as written, whatever it is
            if name.endswith((".json", ".jsonl")):
                for part in (text.splitlines() if name.endswith(".jsonl") else [text]):
                    try:
                        texts.extend(_strings(json.loads(part)))
                    except ValueError:
                        pass  # not JSON: the plain-text pass above already covered it
            forms = []
            for one in texts:
                forms.extend(_forms(one))
            yield os.path.relpath(path, folder), forms


def _answers_not_opened(folder):
    """Count answers with a non-identity encoding or a non-text body. Never decompress."""
    path = os.path.join(folder, "events.jsonl")
    if not os.path.isfile(path):
        return 0
    try:
        events = read_events(path)
    except ValueError:
        return 0  # not events at all: the plain-text pass already looked at it
    count = 0
    for event in events:
        answer = event.get("resp") if isinstance(event, dict) else None
        if not isinstance(answer, dict):
            continue
        said = any(isinstance(pair, (list, tuple)) and len(pair) == 2 and str(pair[0]).lower() == "content-encoding"
                   and str(pair[1]).strip().lower() not in ("", "identity") for pair in answer.get("headers") or [])
        body = answer.get("body")
        # pack_body uses the base64 field when raw bytes are not valid UTF-8.
        # Some binary payloads still decode as UTF-8; reject their control characters too.
        non_text = "body_b64" in answer or (body is not None and (not isinstance(body, str) or NON_TEXT.search(body) is not None))
        count += said or non_text
    return count


def _shape_hits(forms):
    """{label: number of distinct credential-shaped strings} over all forms of one file."""
    found = {}
    for label, shape in CREDENTIAL_SHAPES:
        matches = {m.group(0) for form in forms for m in shape.finditer(form)}
        if matches:
            found[label] = len(matches)
    return found


def scan_for_credentials(folder, secrets=()):
    """[(path, label, count)] for anything in the folder that is, or hides, a credential. Never returns the value.

    It looks at every file as written and at every string inside the JSON files, opening JSON held in a string,
    percent-encoding and base64 bodies. Any given value (a token this run was handed) is looked for in every form.
    """
    wanted = [s for s in secrets if s]
    found = []
    for path, forms in _folder_texts(folder):
        for label, count in _shape_hits(forms).items():
            found.append((path, label, count))
        given = max((form.count(w) for w in wanted for form in forms), default=0)
        if given:
            found.append((path, GIVEN_LABEL, given))
    unopened = _answers_not_opened(folder)
    if unopened:
        found.append(("events.jsonl", UNOPENED_LABEL, unopened))
    return sorted(found)


def check_recording(folder, environ=None):
    """(problems, summary). Looks for a broken recording and for any credential left in it, never printing one."""
    environ = os.environ if environ is None else environ
    problems = []
    meta_path, events_path = os.path.join(folder, "meta.json"), os.path.join(folder, "events.jsonl")
    for path in (meta_path, events_path):
        if not os.path.isfile(path):
            problems.append(f"{os.path.basename(path)} is missing")
    events = []
    if os.path.isfile(events_path):
        try:
            events = read_events(events_path)
        except ValueError:
            problems.append("events.jsonl is not one JSON object per line")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as handle:
                if json.load(handle).get("format") != FORMAT:
                    problems.append(f"meta.json is not format {FORMAT}")
        except ValueError:
            problems.append("meta.json is not valid JSON")

    http = [e for e in events if e.get("t") == "http"]
    if [e.get("n") for e in http] != list(range(1, len(http) + 1)):
        problems.append(f"numbering: the http calls are numbered {[e.get('n') for e in http]}, not 1 to {len(http)}")
    for event in http:
        shown = f"call {event.get('n')}"
        body = unpack_body(event.get("req", {}))
        if event.get("key") != request_key(event.get("method"), event.get("url"), body):
            problems.append(f"key: {shown} has a key that does not match its method, address and body")
        for name, value in event.get("req", {}).get("headers", {}).items():
            if name in SECRET_HEADERS and not (value == MASK or value.endswith(" " + MASK)):
                problems.append(f"authorization: {shown} has an unmasked {name} header")
        for name, value in event.get("resp", {}).get("headers", []):
            if name in SECRET_HEADERS and value != MASK:
                problems.append(f"authorization: {shown} has an unmasked {name} header in its answer")

    secrets = {name: value for name, value in environ.items() if SECRET_NAME.search(name) and len(value.strip()) >= MIN_SECRET_LENGTH}
    try:
        for shown_path, forms in _folder_texts(folder):
            for label, matches in _shape_hits(forms).items():
                problems.append(f"credential-shaped text: {matches} match(es) for {label} in {shown_path}")
            for var, value in secrets.items():
                if any(value.strip() in form for form in forms):
                    problems.append(f"credential: the value of the environment variable {var} is in {shown_path}")
        unopened = _answers_not_opened(folder)
    except Exception as error:  # a recording the check cannot read is not a clean one
        problems.append(f"the recording could not be checked ({type(error).__name__}), so it cannot be called free of credentials")
        unopened = 0
    if unopened:
        problems.append(f"{UNOPENED_LABEL}: {unopened} in events.jsonl")
    summary = {"http": len(http), "sleep": sum(1 for e in events if e.get("t") == "sleep"), "login": sum(1 for e in events if e.get("t") == "login")}
    return problems, summary


def cmd_check(rest):
    if len(rest) != 1:
        return _fail("usage: gitradar-replay.py check FOLDER")
    problems, summary = check_recording(rest[0])
    if problems:
        print(f"PROBLEMS in {rest[0]}:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"OK: {summary['http']} http, {summary['sleep']} sleep, {summary['login']} login events; keys match, numbering is complete, no credential found")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    command, rest = argv[0], argv[1:]
    if command == "check":
        return cmd_check(rest)
    if command in ("record", "replay"):
        options, program = _split_program(rest)
        if not program:
            return _fail(f"usage: gitradar-replay.py {command} {'--into' if command == 'record' else '--from'} FOLDER -- PROGRAM [ARGS...]")
        return (cmd_record if command == "record" else cmd_replay)(options, program)
    return _fail(f"unknown command {command!r}; use record, replay or check")


def enter_offline_namespace():
    """Called first when this file is run as a command. For `replay` it restarts the process once inside a network
    namespace of its own, or refuses: nothing the program (or anything it starts) does can then leave the machine.
    It is never skipped because a tool is missing; it never falls back to the Python hooks alone. Code that calls
    main() itself is not restarted, but cmd_replay checks the namespace again and refuses if it is not in one."""
    if len(sys.argv) < 2 or sys.argv[1] != "replay" or in_offline_namespace():
        return
    if os.environ.get(REEXEC_MARK):
        sys.exit(_no_namespace("the network namespace did not take effect"))
    unshare = shutil.which("unshare")
    if not unshare:
        sys.exit(_no_namespace("the unshare tool was not found"))
    probe = subprocess.run([unshare, *UNSHARE_OPTIONS, sys.executable, "-c", "pass"], capture_output=True)
    if probe.returncode != 0:
        sys.exit(_no_namespace("a network namespace could not be set up (user namespaces may be switched off)"))
    env = dict(os.environ)
    env[REEXEC_MARK] = "1"
    os.execve(unshare, [unshare, *UNSHARE_OPTIONS, sys.executable, *sys.argv], env)


def pin_hash_seed():
    """Restart this process once with PYTHONHASHSEED=0 if it is not already, so a set of strings comes out in
    the same order every time. Python randomises string hashing per process; a program that writes a set in
    iteration order (the production radar does, with its cache file) would otherwise write a different file on
    every run, and a replay could never repeat a recording. Only record and replay need it, and only when run
    as a command: code that calls main() itself is never restarted."""
    if len(sys.argv) > 1 and sys.argv[1] in ("record", "replay") and os.environ.get("PYTHONHASHSEED") != "0":
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable, *sys.argv])


if __name__ == "__main__":
    enter_offline_namespace()
    pin_hash_seed()
    sys.exit(main())
