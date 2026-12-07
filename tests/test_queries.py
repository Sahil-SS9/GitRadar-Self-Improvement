"""The star floor on each search query.

Every query template names its own minimum (star_base). The script raises
that minimum with the tuned threshold, so a stricter threshold means stricter
searches. Neither copy of the script had a test for this, so these are new:
they pin the rule that runs today (floor = three quarters of the threshold,
applied to every query the same way) so a later change to it shows as a
failing test and not as a quiet change in which repos are found.

Templates are read from the script, not copied here, so a new template cannot
slip past the tests.
"""

from test_settings import SettingsCase


def thresholds(star_threshold):
    return {"star_threshold": star_threshold}


class QueryFloorTests(SettingsCase):
    def setUp(self):
        self.module = self.load()

    def effective(self, star_threshold):
        """Return {template q: minimum stars used} for a threshold."""
        built = self.module.build_queries(thresholds(star_threshold))
        found = {}
        for tpl, query in zip(self.module.QUERY_TEMPLATES, built):
            floor = int(query["q"].rsplit(">", 1)[1])
            found[tpl["q"]] = floor
        return found

    def test_one_query_is_built_per_template_in_order(self):
        built = self.module.build_queries(thresholds(100))
        self.assertEqual(len(built), len(self.module.QUERY_TEMPLATES))
        for tpl, query in zip(self.module.QUERY_TEMPLATES, built):
            self.assertEqual((query["sort"], query["order"]), (tpl["sort"], tpl["order"]))
            self.assertNotIn("{stars}", query["q"])

    def test_the_floor_is_three_quarters_of_the_threshold_when_that_is_higher(self):
        # 0.75 * 300 = 225, above every template's own star_base.
        for template, floor in self.effective(300).items():
            self.assertEqual(floor, 225, template)

    def test_a_template_never_searches_below_its_own_star_base(self):
        # 0.75 * 4 = 3, below every star_base: each keeps its own.
        by_template = {tpl["q"]: tpl["star_base"] for tpl in self.module.QUERY_TEMPLATES}
        for template, floor in self.effective(4).items():
            self.assertEqual(floor, by_template[template], template)

    def test_the_floor_rounds_down(self):
        # int(0.75 * 301) is 225, not 226.
        for floor in self.effective(301).values():
            self.assertEqual(floor, 225)

    def test_a_stricter_threshold_never_loosens_any_query(self):
        loose, strict = self.effective(100), self.effective(400)
        for template in loose:
            self.assertGreaterEqual(strict[template], loose[template], template)

    def test_every_query_text_carries_a_number_after_the_greater_than_sign(self):
        for query in self.module.build_queries(thresholds(120)):
            self.assertRegex(query["q"], r">\d+$")


class TopicFloorSwitchTests(SettingsCase):
    """``search.topic_star_floors``: topic searches keep their own low minimum.

    The rule that runs today raises every minimum with the tuned threshold, so
    the topic searches - the ones meant to find small ecosystem repos - end up
    searching at the general floor. Turning this switch on restores each topic
    query's own low minimum, and nothing else changes.
    """

    def floors(self, module, star_threshold):
        built = module.build_queries(thresholds(star_threshold))
        return {tpl["q"]: int(q["q"].rsplit(">", 1)[1]) for tpl, q in zip(module.QUERY_TEMPLATES, built)}

    def test_the_switch_is_off_by_default_and_today_s_rule_holds(self):
        module = self.load(name="queries_topic_default")
        self.assertIs(module.SETTINGS["search.topic_star_floors"], False)
        floors = self.floors(module, 300)
        self.assertEqual(set(floors.values()), {225})

    def test_with_the_switch_on_only_topic_queries_keep_their_own_minimum(self):
        path = self.write_settings({"search": {"topic_star_floors": True}})
        module = self.load("--settings", path, name="queries_topic_on")
        floors = self.floors(module, 300)
        topic_seen = 0
        for tpl in module.QUERY_TEMPLATES:
            if tpl["q"].startswith("topic:"):
                topic_seen += 1
                self.assertEqual(floors[tpl["q"]], tpl["star_base"], tpl["q"])
            else:
                self.assertEqual(floors[tpl["q"]], 225, tpl["q"])
        self.assertGreater(topic_seen, 0, "no topic template to check")

    def test_the_switch_never_raises_a_topic_floor_above_its_own_minimum(self):
        path = self.write_settings({"search": {"topic_star_floors": True}})
        module = self.load("--settings", path, name="queries_topic_low_threshold")
        floors = self.floors(module, 4)
        for tpl in module.QUERY_TEMPLATES:
            self.assertEqual(floors[tpl["q"]], tpl["star_base"], tpl["q"])


if __name__ == "__main__":
    import unittest

    unittest.main()
