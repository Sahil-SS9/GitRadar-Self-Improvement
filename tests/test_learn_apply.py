"""Stage 4b: an active version reorders the idea check; nothing else changes it.

Four locks keep learning inert: the setting, the marks bar (no version exists
without it), an explicit activate, and the one hook. With learning off, or on
with nothing active, the idea check is byte for byte what it was, JSON and
Markdown, and rolling back restores the old order exactly. A damaged version
leaves the text ranking and says why; it never changes what was found.
"""

import json
import os
import unittest

from learn_harness import LearnCase, iso, NOON, load_learn, write_version


class ApplyCase(LearnCase):
    IDEAS = ("memory store", "store memory", "memory")

    def setUp(self):
        super().setUp()
        self.learn = load_learn(self)
        rows = []
        for i in range(20):
            rows.append({"full_name": f"acme/memory-{i:02d}", "description": "memory store",
                         "stars": 10, "sources": "radar_lists" if i % 2 == 0 else "library"})
        self.make_index(rows)
        self.weights = {"source:library": 0.10, "source:radar_lists": -0.10}

    def outputs(self, ideas=None):
        return [(idea, flag, self.run_main(idea, as_json=flag)[:3]) for idea in (ideas or self.IDEAS)
                for flag in (True, False)]

    def exists(self, idea="memory store"):
        answer, _ = self.answer(idea)
        return self.shown(answer)

    def activate(self, number=1):
        write_version(self, self.learn, self.weights, active=number)


class OffMeansIdenticalTests(ApplyCase):
    def test_every_way_of_not_applying_gives_the_same_bytes(self):
        baseline = self.outputs()
        self.assertTrue(all(code == 0 for _i, _f, (code, _o, _e) in baseline))
        # an active, valid version sits on disk the whole time
        self.activate()
        cases = {"no learning block": {}, "explicit off": {"enabled": False, "record_impressions": False},
                 "off with the bar raised": {"min_marks": 400}}
        for name, settings in cases.items():
            with self.subTest(name):
                self.learning(**settings)
                self.assertEqual(self.outputs(), baseline)
        self.assertFalse(os.path.exists(os.path.join(self.learn_dir, "impressions.jsonl")))

    def test_on_with_no_versions_file_changes_nothing(self):
        baseline = self.outputs()
        self.learning(enabled=True)
        self.assertEqual(self.outputs(), baseline)

    def test_on_with_a_version_that_is_not_active_changes_nothing(self):
        baseline = self.outputs()
        write_version(self, self.learn, self.weights, active=None)
        self.learning(enabled=True)
        self.assertEqual(self.outputs(), baseline)

    def test_recording_alone_never_applies_an_active_version(self):
        baseline = self.outputs()
        self.activate()
        self.learning(enabled=False, record_impressions=True)
        self.assertEqual(self.outputs(), baseline)
        self.assertTrue(os.path.exists(os.path.join(self.learn_dir, "impressions.jsonl")))

    def test_the_network_calls_are_the_same_with_learning_on(self):
        _, _, _, off = self.run_main("memory store")
        self.activate()
        self.learning(enabled=True)
        _, _, _, on = self.run_main("memory store")
        self.assertEqual(on.urls, off.urls)


class ApplyTests(ApplyCase):
    def setUp(self):
        super().setUp()
        self.baseline = self.exists()
        self.activate()
        self.learning(enabled=True)

    def expected(self, idea="memory store"):
        rows = self.answer(idea)[0]["parts"]["exists"]  # already learned; rebuild the text order from the baseline
        by_name = {row["full_name"]: row for row in rows}
        candidates = [{"repo": name, "pos": i, "f": self.learn.features_of(by_name[name], idea)}
                      for i, name in enumerate(self.baseline)]
        return [c["repo"] for c in self.learn.rerank(candidates, self.weights)]

    def test_the_exists_list_is_the_learned_order_and_really_differs(self):
        shown = self.exists()
        self.assertNotEqual(shown, self.baseline)
        self.assertEqual(shown, self.expected())
        self.assertEqual(sorted(shown), sorted(self.baseline))

    def test_library_repos_are_lifted_but_not_over_everything(self):
        shown = self.exists()
        library = lambda names: [i for i, name in enumerate(names) if int(name[-2:]) % 2 == 1]
        self.assertLess(sum(library(shown)), sum(library(self.baseline)))
        self.assertIn(shown[0], self.baseline[:3])

    def test_rows_and_every_other_part_are_untouched(self):
        learned, _ = self.answer()
        self.learning(enabled=False)
        plain, _ = self.answer()
        self.assertEqual(sorted(learned["parts"]["exists"], key=lambda r: r["full_name"]),
                         sorted(plain["parts"]["exists"], key=lambda r: r["full_name"]))
        for part in ("dead", "unchecked", "already_ours", "gap"):
            self.assertEqual(learned["parts"][part], plain["parts"][part], part)
        self.assertEqual(learned["live"], plain["live"])

    def test_the_answer_says_which_version_was_applied(self):
        answer, _ = self.answer()
        self.assertEqual(answer["learning"]["state"], "applied")
        self.assertEqual(answer["learning"]["version"], 1)
        code, out, _, _ = self.run_main("memory store", as_json=False)
        self.assertIn("Ranking: applied (learned version 1)", out)

    def test_rolling_back_restores_the_old_output_exactly(self):
        from learn_harness import run_learn
        self.learning(enabled=False)
        before = self.outputs()
        self.learning(enabled=True)
        self.assertNotEqual(self.outputs(), before)
        code, out, err = run_learn(self.settings, "rollback", "none")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.outputs(), before)

    def test_recording_notes_the_text_order_and_the_version_that_was_applied(self):
        self.learning(record_impressions=True)
        self.answer("memory store")
        with open(os.path.join(self.learn_dir, "impressions.jsonl"), encoding="utf-8") as handle:
            record = json.loads(handle.readline())
        self.assertEqual([c["repo"] for c in record["candidates"]], [n.lower() for n in self.baseline])
        self.assertEqual(record["applied"], 1)


class FailureTests(ApplyCase):
    def setUp(self):
        super().setUp()
        self.baseline = self.outputs()
        self.learning(enabled=True)
        self.path = os.path.join(self.learn_dir, "versions.json")

    def test_a_damaged_file_keeps_the_text_order_and_says_why(self):
        os.makedirs(self.learn_dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        answer, _ = self.answer()
        self.assertEqual(self.shown(answer), self.exists_off())
        self.assertEqual(answer["learning"]["state"], "unavailable")
        self.assertIn("versions.json", answer["learning"]["reason"])

    def test_an_edited_active_version_is_not_applied(self):
        write_version(self, self.learn, self.weights, active=1)
        with open(self.path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["versions"][0]["weights"]["source:library"] = 0.05
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        answer, _ = self.answer()
        self.assertEqual(self.shown(answer), self.exists_off())
        self.assertEqual(answer["learning"]["state"], "unavailable")
        self.assertIn("hash", answer["learning"]["reason"])

    def test_the_failure_does_not_change_the_exit_code_or_the_rest_of_the_answer(self):
        os.makedirs(self.learn_dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{broken")
        code, out, err, _ = self.run_main("memory store")
        self.assertEqual(code, 0, err)
        learned = json.loads(out)
        learned.pop("learning")
        self.learning(enabled=False)
        self.assertEqual(learned, json.loads(self.run_main("memory store")[1]))

    def exists_off(self):
        self.learning(enabled=False)
        shown = self.shown(self.answer()[0])
        self.learning(enabled=True)
        return shown


if __name__ == "__main__":
    unittest.main()
