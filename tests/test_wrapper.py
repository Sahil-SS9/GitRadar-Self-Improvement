"""The weekly wrapper and the cron example.

The wrapper is a few lines of shell, so these tests run it for real, but never
against the real script: each test copies the wrapper into a temp folder beside
a stub gitradar-discover.py that only prints what it was given. That keeps the
tests safe even when the wrapper is wrong, because a wrong wrapper then runs
the stub and not a real scan.
"""

import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

from test_gitradar import ROOT

WRAPPER = ROOT / "scripts" / "gitradar-weekly.sh"
CRONTAB = ROOT / "config" / "crontab.example"
STUB = '#!/usr/bin/env python3\nimport sys\nprint("STUB RAN", " ".join(sys.argv[1:]))\nsys.exit(int(__import__("os").environ.get("STUB_EXIT", "0")))\n'


class WrapperTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="gitradar-wrapper-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        scripts = os.path.join(self.folder, "scripts")
        os.makedirs(scripts)
        self.wrapper = os.path.join(scripts, "gitradar-weekly.sh")
        shutil.copy(WRAPPER, self.wrapper)
        with open(os.path.join(scripts, "gitradar-discover.py"), "w") as handle:
            handle.write(STUB)

    def run_wrapper(self, *args, **env):
        environment = {k: v for k, v in os.environ.items() if k not in ("DRY_RUN", "STUB_EXIT")}
        environment.update(env)
        elsewhere = os.path.join(self.folder, "elsewhere")
        os.makedirs(elsewhere, exist_ok=True)
        return subprocess.run(["bash", self.wrapper, *args], capture_output=True, text=True, env=environment, cwd=elsewhere, timeout=30)

    def test_it_is_strict_bash(self):
        lines = WRAPPER.read_text().split("\n")
        self.assertEqual(lines[0], "#!/usr/bin/env bash")
        self.assertIn("set -euo pipefail", lines)

    def test_bash_accepts_its_syntax(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(WRAPPER)], capture_output=True).returncode, 0)

    def test_it_is_executable(self):
        self.assertTrue(WRAPPER.stat().st_mode & stat.S_IXUSR, "cron could not run it directly")

    def test_dry_run_names_the_wrapper_and_stops_before_the_script(self):
        done = self.run_wrapper(DRY_RUN="1")
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "[DRY_RUN] gitradar-weekly.sh\n", ""))
        self.assertNotIn("STUB RAN", done.stdout)

    def test_it_runs_the_script_beside_it_in_weekly_mode_from_any_folder(self):
        done = self.run_wrapper()
        self.assertEqual((done.returncode, done.stdout), (0, "STUB RAN --mode weekly\n"))

    def test_extra_arguments_are_passed_on(self):
        done = self.run_wrapper("--settings", "/path/to/settings.json")
        self.assertEqual(done.stdout, "STUB RAN --mode weekly --settings /path/to/settings.json\n")

    def test_a_failing_run_fails_the_wrapper_with_the_same_code(self):
        self.assertEqual(self.run_wrapper(STUB_EXIT="3").returncode, 3)

    def test_dry_run_set_to_anything_else_does_not_stop_it(self):
        for value in ("0", "", "true"):
            with self.subTest(DRY_RUN=value):
                self.assertIn("STUB RAN", self.run_wrapper(DRY_RUN=value).stdout)


class CrontabExampleTests(unittest.TestCase):
    def test_every_script_the_example_names_exists(self):
        text = CRONTAB.read_text()
        named = set(re.findall(r"scripts/([\w.-]+\.(?:py|sh))", text))
        self.assertTrue(named, "the example names no script at all")
        missing = sorted(n for n in named if not (ROOT / "scripts" / n).exists())
        self.assertEqual(missing, [], "the example runs scripts this repo does not have")

    def test_the_example_covers_the_daily_run_and_the_weekly_wrapper(self):
        text = CRONTAB.read_text()
        self.assertRegex(text, r"(?m)^[0-9*]+ [0-9*]+ \* \* \* .*scripts/gitradar-discover\.py")
        self.assertRegex(text, r"(?m)^[0-9*]+ [0-9*]+ \* \* [1-7] .*scripts/gitradar-weekly\.sh")

    def test_the_example_shows_how_to_pass_a_settings_file(self):
        self.assertIn("--settings", CRONTAB.read_text())


if __name__ == "__main__":
    unittest.main()
