"""A damaged cache file never stops a run: it is reported and the run starts empty.

The cache is a convenience (it stops the same repos being listed every day),
so the worst honest outcome of a bad cache file is a day of repeated finds, not
a crash and not a silent wrong answer. These tests give ``load_cache_v2`` every
kind of damaged file it could meet and check three things each time: it does
not raise, it returns an empty result of the right type, and it says so on
stderr, naming what was wrong and never repeating the file's content.
"""

import contextlib
import io
import json
import os
import unittest

from test_settings import SettingsCase

MARKER = "SECRET-MARKER-12345"

# (label, what the file holds, the words the warning must contain)
WRONG_SHAPES = [
    ("the whole file is a list", [1, 2], "a list"),
    ("the whole file is text", MARKER, "text"),
    ("the whole file is a number", 7, "a number"),
    ("the whole file is a decimal", 7.5, "a number"),
    ("the whole file is true", True, "true/false"),
    ("the whole file is null", None, "null"),
    ('"seen" is text', {"seen": MARKER}, "text"),
    ('"seen" is a number', {"seen": 5}, "a number"),
    ('"seen" is true', {"seen": True}, "true/false"),
    ('"seen" is null', {"seen": None}, "null"),
]


class CacheShapeCase(SettingsCase):
    def setUp(self):
        self.m = self.load()
        os.makedirs(self.m.DATA_DIR, exist_ok=True)

    def put(self, content):
        """Bytes are written as they are; anything else is written as JSON."""
        raw = content if isinstance(content, bytes) else json.dumps(content).encode("utf-8")
        with open(self.m.CACHE_FILE, "wb") as handle:
            handle.write(raw)

    def load_cache(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = self.m.load_cache_v2()
        return result, err.getvalue()


class WrongShapeTests(CacheShapeCase):
    def test_every_wrong_shape_returns_an_empty_result_and_does_not_raise(self):
        for label, content, _ in WRONG_SHAPES:
            with self.subTest(shape=label):
                self.put(content)
                result, _ = self.load_cache()
                self.assertEqual(result, (set(), {}))

    def test_every_wrong_shape_is_reported_on_stderr_with_what_was_found(self):
        for label, content, found in WRONG_SHAPES:
            with self.subTest(shape=label):
                self.put(content)
                _, warning = self.load_cache()
                self.assertIn("CACHE:", warning)
                self.assertIn(os.path.basename(self.m.CACHE_FILE), warning)
                self.assertIn(found, warning)
                self.assertIn("empty", warning)
                self.assertEqual(warning.count("\n"), 1, "one line, not a stack trace")

    def test_the_warning_never_repeats_the_files_content(self):
        for label, content, _ in WRONG_SHAPES:
            with self.subTest(shape=label):
                self.put(content)
                _, warning = self.load_cache()
                self.assertNotIn(MARKER, warning)

    def test_the_file_is_left_exactly_as_it_was(self):
        for label, content, _ in WRONG_SHAPES:
            with self.subTest(shape=label):
                self.put(content)
                before = open(self.m.CACHE_FILE, "rb").read()
                self.load_cache()
                self.assertEqual(open(self.m.CACHE_FILE, "rb").read(), before)


class UnreadableFileTests(CacheShapeCase):
    def test_text_that_is_not_json_is_reported_and_starts_empty(self):
        self.put(b"{oops")
        result, warning = self.load_cache()
        self.assertEqual(result, (set(), {}))
        self.assertIn("not valid JSON", warning)
        self.assertIn("CACHE:", warning)

    def test_bytes_that_are_not_text_are_reported_and_start_empty(self):
        self.put(b"\xff\xfe\x00garbage\x80")
        result, warning = self.load_cache()
        self.assertEqual(result, (set(), {}))
        self.assertIn("not valid JSON", warning)

    def test_an_empty_file_is_reported_and_starts_empty(self):
        self.put(b"")
        result, warning = self.load_cache()
        self.assertEqual(result, (set(), {}))
        self.assertIn("not valid JSON", warning)


class HealthyFileTests(CacheShapeCase):
    """Pins: what already worked still does, and stays quiet."""

    def test_a_missing_file_is_empty_and_silent(self):
        result, warning = self.load_cache()
        self.assertEqual((result, warning), ((set(), {}), ""))

    def test_an_empty_object_is_empty_and_silent(self):
        self.put({})
        self.assertEqual(self.load_cache(), ((set(), {}), ""))

    def test_an_object_with_no_seen_key_is_empty_and_silent(self):
        self.put({"something": "else"})
        self.assertEqual(self.load_cache(), ((set(), {}), ""))

    def test_a_good_file_loads_its_active_repos_and_push_dates(self):
        fresh = self.m.datetime.now(self.m.timezone.utc).isoformat()
        self.put({"seen": {"acme/a": {"first_seen": fresh, "last_pushed": "2026-11-20T00:00:00Z"}, "acme/b": fresh}})
        (active, pushed), warning = self.load_cache()
        self.assertEqual((active, pushed), ({"acme/a", "acme/b"}, {"acme/a": "2026-11-20T00:00:00Z"}))
        self.assertEqual(warning, "")

    def test_the_old_list_format_keeps_its_own_migration_message(self):
        self.put({"seen": ["acme/a", "acme/b"]})
        result, warning = self.load_cache()
        self.assertEqual(result, (set(), {}))
        self.assertIn("old list format (2 entries), migrating to v2", warning)

    def test_an_entry_of_the_wrong_type_is_dropped_not_fatal(self):
        fresh = self.m.datetime.now(self.m.timezone.utc).isoformat()
        self.put({"seen": {"acme/good": fresh, "acme/bad": 7, "acme/worse": None}})
        (active, _), warning = self.load_cache()
        self.assertEqual(active, {"acme/good"})
        self.assertIn("pruned 2 expired entries", warning)


if __name__ == "__main__":
    unittest.main()
