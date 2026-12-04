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


class ReportPathTests(SettingsCase):
    """The plain report's last line names the real file, wherever the data folder was moved to."""

    def last_line(self, text):
        return text.rstrip("\n").split("\n")[-1]

    def stats(self, repos):
        """The stats a run hands to the plain report (the keys it reads)."""
        return {
            "active_threshold": 75, "collection_queries": 1, "total_collected": repos, "after_filter": repos,
            "after_dedup": repos, "scored": repos, "noise": 0, "signal_rate_pct": 100.0, "noise_rate_pct": 0.0,
            "tuning_actions": [],
        }

    def test_the_last_line_names_the_real_path_of_the_shared_discoveries_file(self):
        m = self.load()
        out, _ = RunTests.run_main(self, m, [RunTests.item(self, "acme/a")])
        self.assertEqual(self.last_line(out), f"Full results: {os.path.normpath(m.OUTPUT_FILE)} (1 repos)")

    def test_the_path_follows_the_data_folder_and_is_not_written_into_the_text(self):
        m = self.load()
        moved = os.path.join(os.path.dirname(m.OUTPUT_FILE), "elsewhere", "discoveries.json")
        m.OUTPUT_FILE = moved
        text = m.build_text_summary([], self.stats(3), {})
        self.assertEqual(self.last_line(text), f"Full results: {moved} (3 repos)")
        self.assertNotIn("data/discoveries.json", text)

    def test_the_path_is_normalised_so_it_has_no_dot_dot_in_it(self):
        m = self.load()
        m.OUTPUT_FILE = os.path.join(os.path.dirname(m.OUTPUT_FILE), "..", "data", "discoveries.json")
        self.assertNotIn("..", self.last_line(m.build_text_summary([], self.stats(0), {})))

    def test_a_default_install_names_a_path_that_ends_in_data_discoveries_json(self):
        """The folder is wherever the script lives; the tail is what a user recognises."""
        import subprocess, sys
        from test_gitradar import ROOT
        probe = (
            "import os, sys, importlib.util as u\n"
            "sys.argv = ['gitradar-discover.py']\n"
            "spec = u.spec_from_file_location('g', %r)\n"
            "m = u.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "print(os.path.normpath(m.OUTPUT_FILE))\n" % str(ROOT / "scripts" / "gitradar-discover.py")
        )
        dead = "http://127.0.0.1:9"
        env = dict(os.environ, https_proxy=dead, HTTPS_PROXY=dead, http_proxy=dead, HTTP_PROXY=dead)
        done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), str(ROOT / "data" / "discoveries.json"))


class HelpTextTests(SettingsCase):
    """--help runs before the settings file is read (a broken file must not stop it), so it cannot name
    the real folders; it names where they are by default and which setting moves them."""

    def help_text(self):
        import subprocess, sys
        from test_gitradar import ROOT
        dead = "http://127.0.0.1:9"
        env = dict(os.environ, https_proxy=dead, HTTPS_PROXY=dead, http_proxy=dead, HTTP_PROXY=dead)
        env.pop("DRY_RUN", None)
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "gitradar-discover.py"), "--help"],
                              capture_output=True, text=True, env=env, cwd=self.folder_for_cwd(), timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def folder_for_cwd(self):
        import tempfile, shutil
        folder = tempfile.mkdtemp(prefix="gitradar-help-")
        self.addCleanup(shutil.rmtree, folder, True)
        return folder

    def test_help_names_both_folders_and_the_settings_that_move_them(self):
        text = self.help_text()
        for needle in ("paths.data_dir", "paths.output_dir", "discoveries.json"):
            self.assertIn(needle, text)

    def test_help_does_not_claim_the_data_folder_is_fixed(self):
        self.assertNotIn("- data/discoveries.json", self.help_text())

    def test_help_still_lists_the_flags(self):
        text = self.help_text()
        for flag in ("--mode", "--settings"):
            self.assertIn(flag, text)

    def test_help_from_any_folder_leaves_nothing_behind(self):
        import subprocess, sys
        from test_gitradar import ROOT
        cwd = self.folder_for_cwd()
        subprocess.run([sys.executable, str(ROOT / "scripts" / "gitradar-discover.py"), "--help"], cwd=cwd, capture_output=True, timeout=30)
        self.assertEqual(os.listdir(cwd), [])


if __name__ == "__main__":
    unittest.main()
