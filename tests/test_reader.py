"""The public reader follows the commit pointer to the file it names.

A run writes its results to a per-mode file (discoveries-daily.json or
discoveries-weekly.json) and a commit pointer that names that file and binds
its bytes. A second, shared discoveries.json is kept for older readers; the
pointer does not bind it. The reader therefore has to open the file the pointer
names, not assume the shared one.

These tests build a committed generation by hand, so they do not depend on how
a run writes it. Repos are made up.
"""

import hashlib
import json
import os
import unittest

from test_settings import SettingsCase


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class ReaderFollowsPointerTests(SettingsCase):
    def setUp(self):
        self.use("daily")

    def use(self, mode):
        """Load the script in a mode and make sure the folders its files live in exist."""
        extra = [] if mode == "daily" else ["--mode", mode]
        self.d = self.load(*extra, name=f"reader_{mode}")
        for path in (self.d.DATA_DIR, os.path.dirname(self.d.COMMIT_FILE), os.path.dirname(self.d.OUTPUT_FILE)):
            os.makedirs(path, exist_ok=True)

    def where(self, name):
        """Where a run would write a file of this name: its configured path, else the data folder."""
        for known in (self.d.OUTPUT_FILE, self.d.DISCOVERIES_MODE_FILE):
            if os.path.basename(known) == name:
                return known
        return os.path.join(self.d.DATA_DIR, name)

    def write(self, path, raw):
        with open(path, "wb") as handle:
            handle.write(raw)

    def publish(self, bound_name=None, payload=None, mode="daily"):
        """Write a bound file, a manifest and a commit pointer; return the bound file's path."""
        bound_name = bound_name or os.path.basename(self.d.DISCOVERIES_MODE_FILE)
        payload = {"repos": [{"full_name": "acme/a"}], "mode": mode} if payload is None else payload
        raw = json.dumps(payload, indent=2).encode()
        bound = self.where(bound_name)
        self.write(bound, raw)
        manifest = json.dumps({"generation": "g1", "mode": mode, "discoveries_sha256": sha(raw)}).encode()
        self.write(self.d.MANIFEST_FILE, manifest)
        commit = {
            "generation": "g1", "mode": mode, "date": self.d.DATE_STR, "status": "complete",
            "discoveries_file": bound_name, "discoveries_sha256": sha(raw),
            "manifest_file": os.path.basename(self.d.MANIFEST_FILE), "manifest_sha256": sha(manifest),
        }
        self.write(self.d.COMMIT_FILE, json.dumps(commit).encode())
        return bound

    def test_the_file_the_pointer_names_is_the_one_read(self):
        self.publish()
        result = self.d.read_committed_discoveries()
        self.assertIsNotNone(result, "a committed per-mode generation was not read")
        payload, commit = result
        self.assertEqual(payload["repos"][0]["full_name"], "acme/a")
        self.assertEqual(commit["discoveries_file"], "discoveries-daily.json")

    def test_a_weekly_pointer_reads_the_weekly_file(self):
        self.use("weekly")
        self.publish(mode="weekly")
        result = self.d.read_committed_discoveries()
        self.assertIsNotNone(result)
        self.assertEqual(result[0]["mode"], "weekly")

    def test_the_shared_copy_is_not_what_is_checked(self):
        """The pointer does not bind discoveries.json, so damage to it does not matter here."""
        self.publish()
        self.write(self.d.OUTPUT_FILE, b'{"repos": [], "tampered": true}')
        self.assertIsNotNone(self.d.read_committed_discoveries())

    def test_changed_bytes_in_the_bound_file_are_detected(self):
        bound = self.publish()
        self.write(bound, b'{"repos": [], "tampered": true}')
        self.assertIsNone(self.d.read_committed_discoveries())

    def test_a_pointer_naming_a_file_that_is_not_there_is_refused(self):
        bound = self.publish()
        os.remove(bound)
        self.assertIsNone(self.d.read_committed_discoveries())

    def test_an_explicit_path_must_be_the_file_the_pointer_names(self):
        bound = self.publish()
        self.assertIsNotNone(self.d.read_committed_discoveries(bound))
        self.assertIsNone(self.d.read_committed_discoveries(self.d.OUTPUT_FILE))

    def test_a_pointer_that_still_names_the_shared_file_is_read_as_before(self):
        self.publish("discoveries.json")
        self.assertIsNotNone(self.d.read_committed_discoveries())


if __name__ == "__main__":
    unittest.main()
