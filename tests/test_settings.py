"""``--settings``: one JSON file holds everything an operator may change.

A bad file must stop the run before anything leaves the machine or lands on
disk, so these tests load the script under a stub that fails the moment a
request is made, a subprocess is started or a file is opened for writing.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from test_gitradar import ROOT, load_module

SCRIPT = "scripts/gitradar-discover.py"
EXAMPLE = ROOT / "config" / "settings.example.json"


class SideEffectStub:
    """Fail on any request, subprocess or write to disk."""

    def __init__(self):
        self.attempts = []
        self._real_open = open
        self._patches = []

    def _refuse(self, what):
        def refuse(*args, **kwargs):
            self.attempts.append(what)
            raise AssertionError(f"{what} attempted: {args!r}")

        return refuse

    def _guarded_open(self, file, mode="r", *args, **kwargs):
        if any(flag in str(mode) for flag in "wax+"):
            self.attempts.append(f"open({file!r}, {mode!r})")
            raise AssertionError(f"write attempted: {file!r}")
        return self._real_open(file, mode, *args, **kwargs)

    def __enter__(self):
        targets = [
            (urllib.request, "urlopen", self._refuse("request")),
            (subprocess, "run", self._refuse("subprocess")),
            (subprocess, "Popen", self._refuse("subprocess")),
            (subprocess, "check_output", self._refuse("subprocess")),
            (os, "makedirs", self._refuse("makedirs")),
            (tempfile, "mkstemp", self._refuse("mkstemp")),
            (os, "replace", self._refuse("replace")),
        ]
        for owner, name, stub in targets:
            patcher = mock.patch.object(owner, name, stub)
            patcher.start()
            self._patches.append(patcher)
        patcher = mock.patch("builtins.open", self._guarded_open)
        patcher.start()
        self._patches.append(patcher)
        return self

    def __exit__(self, *exc_info):
        for patcher in reversed(self._patches):
            patcher.stop()
        return False


class SettingsCase(unittest.TestCase):
    def write_settings(self, content, folder=None):
        """Write a settings file (a dict, or raw text) and return its path."""
        if folder is None:
            folder = tempfile.mkdtemp(prefix="gitradar-settings-")
            self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "settings.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content if isinstance(content, str) else json.dumps(content))
        return path

    def load(self, *extra, name="settings_probe"):
        return load_module(name, SCRIPT, argv=["probe", *extra], testcase=self)

    def refused(self, settings_path):
        """Load with a settings file that must be refused; return (code, stderr)."""
        err = io.StringIO()
        with SideEffectStub() as stub, contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                self.load("--settings", settings_path)
        self.assertEqual(stub.attempts, [], "something ran before the refusal")
        return caught.exception.code, err.getvalue()


class SettingsLoadingTests(SettingsCase):
    def test_without_a_settings_file_the_defaults_apply(self):
        module = self.load()
        self.assertEqual(module.USER_AGENT, "GitRadar/1.0")
        self.assertIsNone(module.SETTINGS_PATH)

    def test_a_value_in_the_file_reaches_the_script(self):
        path = self.write_settings({"http": {"user_agent": "Example-Radar/9"}})
        module = self.load("--settings", path)
        self.assertEqual(module.USER_AGENT, "Example-Radar/9")
        self.assertEqual(module.SETTINGS_PATH, path)

    def test_a_partial_file_keeps_defaults_for_everything_else(self):
        path = self.write_settings({})
        module = self.load("--settings", path)
        self.assertEqual(module.USER_AGENT, "GitRadar/1.0")

    def test_mode_and_settings_can_be_given_together(self):
        path = self.write_settings({})
        module = self.load("--mode", "weekly", "--settings", path)
        self.assertEqual(module.MODE, "weekly")

    def test_user_agent_is_sent_on_every_request(self):
        path = self.write_settings({"http": {"user_agent": "Example-Radar/9"}})
        module = self.load("--settings", path)
        seen = []

        def record(request, *args, **kwargs):
            seen.append(request.get_header("User-agent"))
            raise urllib.error.URLError("stub")

        with mock.patch.object(urllib.request, "urlopen", record), mock.patch.object(
            module, "gh_auth_token", return_value="not-a-real-token"
        ), contextlib.redirect_stderr(io.StringIO()):
            module.github_search("topic:example")
            module.scrape_trending("https://github.com/trending?since=daily", "daily")
            module.github_repo_metadata("acme/widget")
        self.assertEqual(seen, ["Example-Radar/9"] * 3)


class SettingsRefusalTests(SettingsCase):
    def test_unknown_key_is_refused_and_names_the_nearest_setting(self):
        path = self.write_settings({"http": {"user_agnet": "x"}})
        code, message = self.refused(path)
        self.assertNotEqual(code, 0)
        self.assertIn("http.user_agnet", message)
        self.assertIn("http.user_agent", message)

    def test_unknown_section_is_refused(self):
        code, message = self.refused(self.write_settings({"nonsense": {"a": 1}}))
        self.assertNotEqual(code, 0)
        self.assertIn("nonsense", message)

    def test_wrong_type_is_refused(self):
        code, message = self.refused(self.write_settings({"http": {"user_agent": 7}}))
        self.assertNotEqual(code, 0)
        self.assertIn("http.user_agent", message)
        self.assertIn("non-empty string", message)

    def test_empty_value_is_refused(self):
        code, message = self.refused(self.write_settings({"http": {"user_agent": "  "}}))
        self.assertNotEqual(code, 0)
        self.assertIn("http.user_agent", message)

    def test_a_scalar_where_a_section_belongs_is_refused(self):
        code, message = self.refused(self.write_settings({"http": "oops"}))
        self.assertNotEqual(code, 0)
        self.assertIn("http", message)

    def test_invalid_json_is_refused(self):
        code, message = self.refused(self.write_settings("{not json"))
        self.assertNotEqual(code, 0)
        self.assertIn("not valid JSON", message)

    def test_json_that_is_not_an_object_is_refused(self):
        code, message = self.refused(self.write_settings("[1, 2]"))
        self.assertNotEqual(code, 0)
        self.assertIn("JSON object", message)

    def test_missing_file_is_refused(self):
        code, message = self.refused(os.path.join(tempfile.gettempdir(), "gitradar-no-such-settings.json"))
        self.assertNotEqual(code, 0)
        self.assertIn("cannot read", message)

    def test_flag_without_a_path_is_refused(self):
        err = io.StringIO()
        with SideEffectStub() as stub, contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as caught:
                self.load("--settings")
        self.assertEqual(stub.attempts, [])
        self.assertNotEqual(caught.exception.code, 0)
        self.assertIn("--settings needs a path", err.getvalue())

    def test_every_problem_is_reported_in_one_go(self):
        path = self.write_settings({"http": {"user_agent": 7}, "extra": 1, "other": 2})
        code, message = self.refused(path)
        for needle in ("http.user_agent", "extra", "other"):
            self.assertIn(needle, message)

    def test_refusal_message_names_the_file(self):
        path = self.write_settings({"extra": 1})
        _, message = self.refused(path)
        self.assertIn(path, message)

    def test_help_ignores_settings_and_still_exits_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            self.load("--help", "--settings", "/nonexistent/settings.json")
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("--settings", out.getvalue())


class SettingsExampleTests(SettingsCase):
    def test_example_file_is_valid(self):
        module = self.load("--settings", str(EXAMPLE))
        self.assertEqual(module.SETTINGS_PATH, str(EXAMPLE))

    def test_example_lists_every_setting(self):
        module = self.load()
        listed = set()

        def walk(node, prefix=""):
            for key, value in node.items():
                dotted = prefix + key
                if dotted in module.SETTING_SPECS:
                    listed.add(dotted)
                else:
                    walk(value, dotted + ".")

        walk(json.loads(EXAMPLE.read_text(encoding="utf-8")))
        self.assertEqual(listed, set(module.SETTING_SPECS))


class FolderSettingTests(SettingsCase):
    """Where "paths.data_dir" and "paths.output_dir" end up.

    A deployment puts the settings file in one folder and the data in another ("../data/radar" from a
    "gitradar" folder), so the rule has to be exact: a relative value is read from the folder the settings
    file is in. Not from where the command was typed, and not from where the script is.
    """

    def folders(self, settings_path, cwd=None, home=None):
        """The (data, output) folders the script settles on for this settings file."""
        previous = os.getcwd()
        if cwd:
            os.chdir(cwd)
            self.addCleanup(os.chdir, previous)
        env = {"HOME": home} if home else {}
        with mock.patch.dict(os.environ, env):
            module = self.load("--settings", settings_path)
        real = module._real_state_paths
        return real["DATA_DIR"], real["OUTPUT_DIR"]

    def make_root(self):
        root = os.path.realpath(tempfile.mkdtemp(prefix="gitradar-folders-"))
        self.addCleanup(shutil.rmtree, root, True)
        return root

    def settings_in(self, folder, data, output):
        os.makedirs(folder)
        return self.write_settings({"paths": {"data_dir": data, "output_dir": output}}, folder=folder)

    def test_relative_folders_are_read_from_the_settings_files_own_folder(self):
        root = self.make_root()
        elsewhere = os.path.join(root, "somewhere-else")
        os.makedirs(elsewhere)
        path = self.settings_in(os.path.join(root, "conf"), "../data/radar", "../reports")
        data, output = self.folders(path, cwd=elsewhere)
        self.assertEqual((data, output), (os.path.join(root, "data", "radar"), os.path.join(root, "reports")))

    def test_the_result_is_tidy_with_no_dot_dot_in_it(self):
        root = self.make_root()
        path = self.settings_in(os.path.join(root, "a", "b"), "../../data", "../../out/x/..")
        data, output = self.folders(path)
        self.assertEqual((data, output), (os.path.join(root, "data"), os.path.join(root, "out")))
        self.assertNotIn("..", data + output)

    def test_a_settings_path_given_relative_to_the_current_folder_still_anchors_on_the_files_real_folder(self):
        root = self.make_root()
        self.settings_in(os.path.join(root, "conf"), "../data/radar", "../reports")
        data, output = self.folders(os.path.join("conf", "settings.json"), cwd=root)
        self.assertEqual((data, output), (os.path.join(root, "data", "radar"), os.path.join(root, "reports")))

    def test_the_same_file_gives_the_same_folders_from_any_working_folder(self):
        root = self.make_root()
        path = self.settings_in(os.path.join(root, "conf"), "../data/radar", "../reports")
        other = os.path.join(root, "other")
        os.makedirs(other)
        self.assertEqual(self.folders(path, cwd=root), self.folders(path, cwd=other))

    def test_absolute_folders_stay_where_they_are_put(self):
        root = self.make_root()
        target = os.path.join(root, "fixed", "place")
        path = self.settings_in(os.path.join(root, "conf"), target, target + "-out")
        self.assertEqual(self.folders(path), (target, target + "-out"))

    def test_a_leading_tilde_means_the_home_folder(self):
        root = self.make_root()
        home = os.path.join(root, "home")
        os.makedirs(home)
        path = self.settings_in(os.path.join(root, "conf"), "~/radar/data", "~/radar/reports")
        self.assertEqual(self.folders(path, home=home), (os.path.join(home, "radar", "data"), os.path.join(home, "radar", "reports")))

    def test_with_no_folders_set_they_sit_beside_the_scripts_folder(self):
        root = self.make_root()
        folder = os.path.join(root, "conf")
        os.makedirs(folder)
        data, output = self.folders(self.write_settings({}, folder=folder))
        self.assertEqual((os.path.normpath(data), os.path.normpath(output)), (str(ROOT / "data"), str(ROOT / "output")))


if __name__ == "__main__":
    unittest.main()
