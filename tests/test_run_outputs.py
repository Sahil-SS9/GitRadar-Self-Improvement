"""What a complete run prints and writes.

These drive the real main() with every outside call replaced (no network, no
token, no trending page), in a sandboxed folder, and look at the result: what
goes to stdout, which files appear and how they relate. Repos are made up.
"""

import contextlib
import io
import json
import os
import unittest
from unittest import mock

from test_settings import SettingsCase

STDOUT_FORMAT_KEY = {"output": {"stdout_format": "chat"}}


class StdoutFormatSettingTests(SettingsCase):
    def test_the_default_is_the_plain_report(self):
        self.assertEqual(self.load().STDOUT_FORMAT, "text")

    def test_a_value_in_the_file_reaches_the_script(self):
        path = self.write_settings(STDOUT_FORMAT_KEY)
        self.assertEqual(self.load("--settings", path).STDOUT_FORMAT, "chat")

    def test_anything_else_is_refused(self):
        for bad in ("Chat", "json", "", "text ", 7, None, ["text"]):
            with self.subTest(value=bad):
                code, message = self.refused(self.write_settings({"output": {"stdout_format": bad}}))
                self.assertNotEqual(code, 0)
                self.assertIn("output.stdout_format", message)
                self.assertIn('"text"', message)
                self.assertIn('"chat"', message)


class RunTests(SettingsCase):
    def run_main(self, module, items=()):
        """Run main() with the outside world replaced; return (stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()

        def search(query, sort="stars", order="desc", per_page=100, page=1):
            return (list(items), len(items)) if page == 1 else ([], len(items))

        with mock.patch.object(module, "gh_auth_token", return_value="tok"), \
             mock.patch.object(module, "wait_for_rate_limit"), \
             mock.patch.object(module, "scrape_all_trending", return_value=[]), \
             mock.patch.object(module, "github_search", side_effect=search), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            module.main()
        return out.getvalue(), err.getvalue()

    def item(self, name):
        return {"full_name": name, "description": "agent tooling mcp server", "stargazers_count": 500,
                "forks_count": 1, "language": "Python", "topics": ["llm", "mcp"],
                "created_at": "2026-11-01T00:00:00Z", "pushed_at": "2026-11-20T00:00:00Z",
                "open_issues_count": 0, "license": {"spdx_id": "MIT"}, "html_url": f"https://github.com/{name}"}

    def test_by_default_a_run_prints_the_plain_report(self):
        out, _ = self.run_main(self.load())
        self.assertTrue(out.startswith("=== GitHub Radar \u00b7 "), out[:60])
        self.assertNotIn("**GitHub Radar**", out)

    def test_in_chat_format_a_run_prints_the_short_post_ending_with_the_report_path(self):
        path = self.write_settings(STDOUT_FORMAT_KEY)
        m = self.load("--settings", path, name="run_chat")
        out, _ = self.run_main(m)
        self.assertTrue(out.startswith("**GitHub Radar** \u00b7 "), out[:60])
        self.assertEqual(out.rstrip("\n").split("\n")[-1], f"**Full detail:** {m.HTML_FILE}")

    def test_a_complete_run_writes_the_report_the_repos_list_and_the_run_records(self):
        m = self.load()
        self.run_main(m, [self.item("acme/a"), self.item("acme/b")])
        for name in ("HTML_FILE", "REPOS_TXT_MODE_FILE", "REPOS_TXT_FILE", "DISCOVERIES_MODE_FILE",
                     "OUTPUT_FILE", "MANIFEST_FILE", "COMMIT_FILE"):
            self.assertTrue(os.path.exists(getattr(m, name)), name)

    def test_the_commit_pointer_binds_the_repos_list_and_the_per_mode_file(self):
        import hashlib
        m = self.load()
        self.run_main(m, [self.item("acme/a"), self.item("acme/b")])
        commit = json.load(open(m.COMMIT_FILE))
        text = open(m.REPOS_TXT_MODE_FILE, "rb").read()
        self.assertEqual(commit["text_file"], os.path.basename(m.REPOS_TXT_MODE_FILE))
        self.assertEqual(commit["text_sha256"], hashlib.sha256(text).hexdigest())
        self.assertEqual(commit["discoveries_file"], os.path.basename(m.DISCOVERIES_MODE_FILE))
        self.assertEqual(commit["repos_listed"], commit["repos_text_blocks"])

    def test_the_plain_report_still_lists_why_repos_were_filtered(self):
        """The Filtering section breaks the noise down by reason. The reasons now live at the top
        level of the discoveries file instead of in its stats, so the summary must be handed them."""
        m = self.load()
        out, _ = self.run_main(m, [self.item("acme/ok"), dict(self.item("acme/low"), stargazers_count=1)])
        section = out.split("Filtering")[1].split("Tuning")[0]
        self.assertIn("Noise: 1", section)
        self.assertIn("dead_repo: 1", section)

    def test_the_discoveries_file_keeps_the_reasons_at_the_top_level_and_adds_no_stats_key_for_them(self):
        m = self.load()
        self.run_main(m, [self.item("acme/ok"), dict(self.item("acme/low"), stargazers_count=1)])
        data = json.load(open(m.DISCOVERIES_MODE_FILE))
        self.assertEqual(data["filter_reasons"], {"dead_repo": 1})
        self.assertNotIn("filter_reasons", data["stats"])

    def test_the_public_reader_accepts_what_a_run_just_wrote(self):
        """The writer and the reader in this file agree: no hand-built files in between."""
        m = self.load()
        self.run_main(m, [self.item("acme/a")])
        result = m.read_committed_discoveries()
        self.assertIsNotNone(result, "the reader refused a run's own output")
        self.assertEqual([r["full_name"] for r in result[0]["repos"]], ["acme/a"])

    def test_the_shared_copy_has_the_same_bytes_as_the_per_mode_file(self):
        m = self.load()
        self.run_main(m, [self.item("acme/a")])
        self.assertEqual(open(m.OUTPUT_FILE, "rb").read(), open(m.DISCOVERIES_MODE_FILE, "rb").read())

    def test_a_run_writes_nothing_outside_its_sandbox(self):
        m = self.load()
        self.run_main(m, [self.item("acme/a")])
        root = os.path.realpath(m._isolated_data_dir)
        for name in ("HTML_FILE", "REPOS_TXT_MODE_FILE", "DISCOVERIES_MODE_FILE", "MANIFEST_FILE", "COMMIT_FILE"):
            self.assertTrue(os.path.realpath(getattr(m, name)).startswith(root), name)


if __name__ == "__main__":
    unittest.main()
