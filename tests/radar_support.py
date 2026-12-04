"""Shared support for the ported radar contract tests (``test_radar_*.py``).

The contracts in those files were written for pytest. This repo's suite is
standard library only, so this module supplies the few pytest features they
use, built on ``unittest``:

    fixture, mark.parametrize, raises, skip     (the ``pytest`` object below)
    monkeypatch, tmp_path                       (built-in fixtures)
    suite(globals())                            (turn ``test_*`` functions into cases)

A ported file therefore reads like the original: plain functions that take
fixtures by name. It ends with::

    def load_tests(loader, tests, pattern):
        return pytest.suite(globals())

Not supported, because nothing here needs it: yield fixtures, fixture scopes
other than "fresh per test", and indirect parametrisation.

Everything in this file is generic: no real project, path or account.
"""

import atexit
import contextlib
import inspect
import io
import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

from test_gitradar import ROOT, STATE_PATH_NAMES, load_module

REPO_ROOT = ROOT
SCRIPT = ROOT / "scripts" / "gitradar-discover.py"
STATE_PATH_ATTRS = STATE_PATH_NAMES

# Real paths captured on first load, so tests can prove they were not used.
_REAL_PATHS = {}

# Settings every ported test runs under. They give the contracts a generic
# install; real installs choose their own.
RADAR_SETTINGS = {}

_CURRENT = []  # the test case now running, innermost last
_KEEP = []


def _current():
    return _CURRENT[-1] if _CURRENT else None


def _remove_kept():
    for folder in _KEEP:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(_remove_kept)


def _scratch(prefix):
    """A temp folder removed when the running test ends (or at exit)."""
    folder = tempfile.mkdtemp(prefix=prefix)
    case = _current()
    if case is not None:
        case.addCleanup(shutil.rmtree, folder, True)
    else:
        _KEEP.append(folder)
    return folder


def _settings_file():
    path = os.path.join(_scratch("gitradar-radar-settings-"), "settings.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(RADAR_SETTINGS, handle)
    return path


def load_radar(name="radar_under_test", argv=None):
    """Load the script with controlled argv, generic settings and isolated state."""
    argv = list(argv) if argv is not None else [str(SCRIPT)]
    if "--settings" not in argv:
        argv += ["--settings", _settings_file()]
    module = load_module(name, "scripts/gitradar-discover.py", argv=argv, testcase=_current())
    for attr, real in module._real_state_paths.items():
        _REAL_PATHS.setdefault(attr, real)
    module._isolated_root = module._isolated_data_dir
    return module


def api_item(full_name, **overrides):
    """Minimal GitHub search-result item, API-shaped."""
    item = {
        "full_name": full_name,
        "description": "agent tooling for LLM workflows",
        "stargazers_count": 1200,
        "forks_count": 40,
        "language": "Python",
        "topics": ["llm", "mcp"],
        "created_at": "2026-06-01T00:00:00Z",
        "pushed_at": "2026-11-20T00:00:00Z",
        "open_issues_count": 3,
        "license": {"spdx_id": "MIT"},
        "html_url": f"https://github.com/{full_name}",
    }
    item.update(overrides)
    return item


# ── pytest stand-ins ────────────────────────────────────────────────


class MonkeyPatch:
    """The part of pytest's ``monkeypatch`` the contracts use, undone at cleanup."""

    _MISSING = object()

    def __init__(self, testcase=None):
        self._undo = []
        if testcase is not None:
            testcase.addCleanup(self.undo)

    @classmethod
    @contextlib.contextmanager
    def context(cls):
        """``pytest.MonkeyPatch.context()``: patches last until the ``with`` block ends."""
        patch = cls()
        try:
            yield patch
        finally:
            patch.undo()

    def setattr(self, target, name, value, raising=True):
        old = getattr(target, name) if raising else getattr(target, name, self._MISSING)
        self._undo.append(("attr", target, name, old))
        setattr(target, name, value)

    def setenv(self, name, value):
        self._undo.append(("env", name, os.environ.get(name, self._MISSING), None))
        os.environ[name] = str(value)

    def delenv(self, name, raising=True):
        if name not in os.environ:
            if raising:
                raise KeyError(name)
            return
        self._undo.append(("env", name, os.environ[name], None))
        del os.environ[name]

    def undo(self):
        while self._undo:
            kind, a, b, c = self._undo.pop()
            if kind == "attr":
                if c is self._MISSING:
                    delattr(a, b)
                else:
                    setattr(a, b, c)
            elif b is self._MISSING:
                os.environ.pop(a, None)
            else:
                os.environ[a] = b


class raises:
    """``pytest.raises`` as a context manager; ``.value`` holds the exception."""

    def __init__(self, expected, match=None):
        self.expected, self.match, self.value = expected, match, None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"did not raise {self.expected!r}")
        if not issubclass(exc_type, self.expected):
            return False
        if self.match is not None and not re.search(self.match, str(exc)):
            raise AssertionError(f"{exc!r} does not match {self.match!r}")
        self.value = exc
        return True


def skip(reason=""):
    raise unittest.SkipTest(reason)


def fixture(*args, **kwargs):
    """``@pytest.fixture()``: register a function that supplies a named value."""

    def mark(fn):
        if inspect.isgeneratorfunction(fn):
            raise TypeError(f"{fn.__name__}: yield fixtures are not supported here")
        fn._is_fixture = True
        return fn

    return mark(args[0]) if args and callable(args[0]) else mark


class _Mark:
    @staticmethod
    def parametrize(argnames, values):
        names = [n.strip() for n in argnames.split(",")] if isinstance(argnames, str) else list(argnames)

        def decorate(fn):
            fn._parametrize = getattr(fn, "_parametrize", []) + [(names, list(values))]
            return fn

        return decorate


class _FunctionCase(unittest.TestCase):
    """One ``test_*`` function, run as a unittest case with fixtures resolved by name."""

    def __init__(self, module_name, fn, fixtures, kwargs, label):
        super().__init__("runTest")
        self._module_name, self._fn, self._fixtures = module_name, fn, fixtures
        self._kwargs, self._label = kwargs, label

    def id(self):
        return f"{self._module_name}.{self._fn.__name__}{self._label}"

    def __str__(self):
        return self.id()

    def shortDescription(self):
        return None

    def _value(self, name, cache):
        if name in cache:
            return cache[name]
        if name in self._kwargs:
            value = self._kwargs[name]
        elif name in self._fixtures:
            fn = self._fixtures[name]
            value = fn(**{p: self._value(p, cache) for p in inspect.signature(fn).parameters})
        elif name == "monkeypatch":
            value = MonkeyPatch(self)
        elif name == "tmp_path":
            value = Path(_scratch("gitradar-tmp-path-"))
        else:
            raise LookupError(f"{self._fn.__name__}: no fixture named {name!r}")
        cache[name] = value
        return value

    def runTest(self):
        """Run the function, hiding what it prints unless it fails (as pytest does)."""
        out, err = io.StringIO(), io.StringIO()
        cache = {}
        _CURRENT.append(self)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                args = {p: self._value(p, cache) for p in inspect.signature(self._fn).parameters}
                self._fn(**args)
        except BaseException:
            for label, text in (("stdout", out.getvalue()), ("stderr", err.getvalue())):
                if text:
                    sys.stderr.write(f"--- captured {label} of {self.id()} ---\n{text}")
            raise
        finally:
            _CURRENT.pop()


def _expand(fn):
    """Yield (label, kwargs) for each parameter combination of ``fn``."""
    combos = [({}, "")]
    for names, values in getattr(fn, "_parametrize", []):
        grown = []
        for done, label in combos:
            for value in values:
                row = value if len(names) > 1 else (value,)
                grown.append(({**done, **dict(zip(names, row))}, f"{label}[{'-'.join(map(str, row))}]"))
        combos = grown
    return [(label, kwargs) for kwargs, label in combos]


def suite(namespace):
    """Build a TestSuite from every ``test_*`` function in ``namespace``."""
    fixtures = {n: o for n, o in namespace.items() if getattr(o, "_is_fixture", False)}
    module_name = namespace["__name__"]
    result = unittest.TestSuite()
    for name, obj in list(namespace.items()):
        if name.startswith("test_") and isinstance(obj, types.FunctionType):
            for label, kwargs in _expand(obj):
                result.addTest(_FunctionCase(module_name, obj, fixtures, kwargs, label))
    return result


pytest = types.SimpleNamespace(
    fixture=fixture, mark=_Mark(), raises=raises, skip=skip, suite=suite, MonkeyPatch=MonkeyPatch
)
