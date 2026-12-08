"""Stage 4b: every trained version is kept, nothing is active until told, and undo is one step.

`train` writes a new numbered version and does not activate it. `activate vN`
and `rollback [vN|none]` only move a pointer: no version is edited, deleted or
recomputed. A version whose hash or bounds do not hold is refused on load.
"""

import json
import os
import stat
import unittest

from learn_harness import LearnCase, NOON, fill, load_learn, run_learn


def signal(index, label):
    return ["source:library", "stars:100-999"] if label else ["source:radar_lists", "stars:0"]


class VersionCase(LearnCase):
    def setUp(self):
        super().setUp()
        self.lists_dir()
        self.learn = load_learn(self)

    @property
    def path(self):
        return os.path.join(self.learn_dir, "versions.json")

    def data(self):
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)

    def train(self, **kwargs):
        fill(self, 50, 50, features=signal, **kwargs)
        return run_learn(self.settings, "train")

    def train_n(self, count):
        for _ in range(count):
            code, _, err = self.train()
            self.assertEqual(code, 0, err)


class TrainTests(VersionCase):
    def test_below_the_bar_it_refuses_says_why_and_writes_nothing(self):
        fill(self, 40, 40, features=signal)
        code, out, err = run_learn(self.settings, "train")
        self.assertEqual(code, 3)
        self.assertIn("Not enough to learn: 80 usable real marks", err)
        self.assertTrue(err.rstrip().endswith("Nothing was changed."))
        self.assertFalse(os.path.exists(self.path))

    def test_it_writes_version_1_and_does_not_activate_it(self):
        code, out, err = self.train()
        self.assertEqual(code, 0, err)
        data = self.data()
        self.assertEqual([v["id"] for v in data["versions"]], [1])
        self.assertIsNone(data["active"])
        self.assertIn("v1", out)
        self.assertIn("not active", out)

    def test_a_version_records_what_it_was_trained_and_held_out_on(self):
        self.train()
        version = self.data()["versions"][0]
        self.assertEqual((version["trained_on"]["n"], version["held_out"]["n"]), (70, 30))
        self.assertLess(version["trained_on"]["to"], version["held_out"]["from"])
        self.assertEqual(version["features"], list(self.learn.FEATURES))
        self.assertIsNone(version["parent"])

    def test_the_weights_come_from_the_oldest_70_percent_only(self):
        # The older marks lean weakly towards library repos; the newest 30 lean the other way, so a fit
        # that peeked at them would give different (and unclipped) weights.
        seen = {1: 0, 0: 0}

        def flipping(index, label):
            seen[label] += 1
            if index >= 70:
                return ["source:radar_lists"] if label else ["source:library"]
            library = seen[label] <= 20 if label else seen[label] <= 15
            return ["source:library"] if library else ["source:radar_lists"]
        fill(self, 50, 50, features=flipping)
        run_learn(self.settings, "train")
        radar = self.learn.load_radar(self.settings)
        _real, joined, _lost = self.learn.gather(radar)
        train, test = self.learn.split(joined)
        stored = self.data()["versions"][0]["weights"]
        self.assertEqual(stored, self.learn.train_weights(train))
        self.assertNotEqual(stored, self.learn.train_weights(joined))

    def test_each_train_adds_a_version_and_keeps_the_old_ones_byte_for_byte(self):
        self.train()
        first = json.dumps(self.data()["versions"][0], sort_keys=True)
        self.train()
        data = self.data()
        self.assertEqual([v["id"] for v in data["versions"]], [1, 2])
        self.assertEqual(json.dumps(data["versions"][0], sort_keys=True), first)
        self.assertEqual(data["versions"][1]["parent"], 1)

    def test_the_same_marks_train_the_same_weights(self):
        self.train_n(2)
        one, two = self.data()["versions"]
        self.assertEqual(one["weights"], two["weights"])

    def test_the_file_is_private_and_nothing_else_is_left_beside_it(self):
        self.train()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(self.learn_dir)), ["impressions.jsonl", "versions.json"])

    def test_training_never_touches_the_marks_or_the_network(self):
        import urllib.request
        from unittest import mock
        fill(self, 50, 50, features=signal)
        before = open(os.path.join(self.data_dir, "outcomes.json"), "rb").read()
        with mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network")):
            self.assertEqual(run_learn(self.settings, "train")[0], 0)
        self.assertEqual(open(os.path.join(self.data_dir, "outcomes.json"), "rb").read(), before)


class PointerTests(VersionCase):
    def setUp(self):
        super().setUp()
        self.train_n(3)

    def active(self):
        return self.data()["active"]

    def test_activate_moves_only_the_pointer(self):
        before = json.dumps(self.data()["versions"], sort_keys=True)
        code, out, err = run_learn(self.settings, "activate", "v2")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.active(), 2)
        self.assertEqual(json.dumps(self.data()["versions"], sort_keys=True), before)

    def test_rollback_with_no_name_returns_to_what_was_active_before(self):
        run_learn(self.settings, "activate", "v1")
        run_learn(self.settings, "activate", "v3")
        code, out, err = run_learn(self.settings, "rollback")
        self.assertEqual((code, self.active()), (0, 1))

    def test_rollback_to_any_version_by_name_in_one_step(self):
        run_learn(self.settings, "activate", "v3")
        run_learn(self.settings, "rollback", "v1")
        self.assertEqual(self.active(), 1)
        run_learn(self.settings, "rollback", "v2")
        self.assertEqual(self.active(), 2)

    def test_rollback_none_returns_to_the_old_ranking(self):
        run_learn(self.settings, "activate", "v2")
        code, out, err = run_learn(self.settings, "rollback", "none")
        self.assertEqual((code, self.active()), (0, None))
        self.assertIn("text ranking", out)

    def test_rollback_with_nothing_to_go_back_to_says_so_and_changes_nothing(self):
        before = open(self.path, "rb").read()
        code, out, err = run_learn(self.settings, "rollback")
        self.assertEqual(code, 3)
        self.assertIn("nothing to roll back to", err)
        self.assertEqual(open(self.path, "rb").read(), before)

    def test_rollback_does_not_recompute_anything(self):
        run_learn(self.settings, "activate", "v2")
        run_learn(self.settings, "activate", "v3")
        before = json.dumps(self.data()["versions"], sort_keys=True)
        run_learn(self.settings, "rollback", "v1")
        self.assertEqual(json.dumps(self.data()["versions"], sort_keys=True), before)

    def test_every_move_is_written_to_an_append_only_event_list(self):
        run_learn(self.settings, "activate", "v2")
        run_learn(self.settings, "rollback", "none")
        events = self.data()["events"]
        self.assertEqual([(e["action"], e["from"], e["to"]) for e in events[-2:]],
                         [("activate", None, 2), ("rollback", 2, None)])
        self.assertEqual([e["action"] for e in events[:3]], ["train"] * 3)

    def test_an_unknown_version_is_refused_and_changes_nothing(self):
        before = open(self.path, "rb").read()
        for word in ("v9", "7", "banana", "v0", "v-1"):
            code, out, err = run_learn(self.settings, "activate", word)
            self.assertEqual(code, 3, word)
            self.assertEqual(open(self.path, "rb").read(), before)

    def test_versions_lists_each_with_its_state(self):
        run_learn(self.settings, "activate", "v2")
        code, out, err = run_learn(self.settings, "versions")
        self.assertIn("v1", out)
        self.assertIn("v2  (active)", out)
        self.assertIn("v3", out)

    def test_status_names_the_active_version(self):
        self.assertIn("Active version: none", run_learn(self.settings, "status")[1])
        run_learn(self.settings, "activate", "v3")
        self.assertIn("Active version: v3", run_learn(self.settings, "status")[1])


class IntegrityTests(VersionCase):
    def setUp(self):
        super().setUp()
        self.train_n(2)

    def damage(self, change):
        data = self.data()
        change(data)
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def refused(self, command="activate", word="v1"):
        before = open(self.path, "rb").read()
        code, out, err = run_learn(self.settings, command, word)
        self.assertEqual(code, 3, err)
        self.assertEqual(open(self.path, "rb").read(), before)
        return err

    def test_an_edited_weight_fails_its_hash(self):
        self.damage(lambda d: d["versions"][0]["weights"].update({"source:library": 0.05}))
        self.assertIn("hash", self.refused())

    def test_a_weight_outside_the_bound_is_refused_even_with_a_matching_hash(self):
        def widen(data):
            version = data["versions"][0]
            version["weights"]["source:library"] = 0.5
            version["hash"] = self.learn.version_hash(version)
        self.damage(widen)
        self.assertIn("bound", self.refused())

    def test_a_changed_feature_list_is_refused(self):
        def swap(data):
            version = data["versions"][0]
            version["features"] = version["features"][:-1]
            version["hash"] = self.learn.version_hash(version)
        self.damage(swap)
        self.assertIn("features", self.refused())

    def test_a_damaged_file_is_refused_by_every_command_without_a_crash(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        for command in ("activate", "rollback", "versions"):
            code, out, err = run_learn(self.settings, command, "v1")
            self.assertEqual(code, 3, command)
            self.assertIn("versions.json", err)

    def test_train_refuses_to_add_to_a_damaged_file(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        fill(self, 50, 50, features=signal)
        self.assertEqual(run_learn(self.settings, "train")[0], 3)
        self.assertEqual(open(self.path).read(), "{broken")

    def test_active_weights_refuse_a_damaged_active_version(self):
        run_learn(self.settings, "activate", "v1")
        self.damage(lambda d: d["versions"][0]["weights"].update({"source:library": 0.05}))
        radar = self.learn.load_radar(self.settings)
        with self.assertRaises(self.learn.LearnError):
            self.learn.active_weights(radar)

    def test_no_file_means_no_active_version(self):
        os.remove(self.path)
        radar = self.learn.load_radar(self.settings)
        self.assertEqual(self.learn.active_weights(radar), (None, None))


if __name__ == "__main__":
    unittest.main()
