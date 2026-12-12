import json
import unittest
from xml.etree import ElementTree

from usagectl import persona_card as card


class ScaleTest(unittest.TestCase):
    def test_scores_show_session_shares_against_cutoffs(self):
        self.assertEqual(card.score_lines([70, 20, 30, 80], method=card.V3_METHOD),
                         ["More of a Builder than most developers — You changed code in 70% of your sessions. A typical developer: 55%.",
                          "Leaning Pair, close to most developers — 20% of your sessions were a single request handed over. A typical developer: 25%.",
                          "Leaning Free spirit, close to most developers — You stepped in during 30% of your multi-message sessions. A typical developer: 35%.",
                          "More of a Marathoner than most developers — 80% of your sessions ran long. A typical developer: 55%."])

    def test_cutoffs_change_only_for_the_new_method(self):
        self.assertEqual(card.METHOD, "instrument-local-v4")
        self.assertEqual(card.METHOD_LINES[card.V3_METHOD], (55, 25, 35, 55))
        self.assertEqual(card.REFERENCE_LINES, (25, 25, 10, 55))
        self.assertEqual(card.type_for([24, 22, 9, 60]), "EPFM")
        self.assertEqual(card.type_for([25, 22, 10, 60]), "BPCM")
        self.assertEqual(card.type_for([38, 22, 15, 61], method=card.V3_METHOD), "EPFM")

    def test_exact_cutoffs_favor_the_right_and_missing_controller_has_no_share(self):
        for index, (limit, side) in enumerate(zip(card.REFERENCE_LINES, ("Builder", "Delegator", "Controller", "Marathoner"))):
            self.assertEqual(card.axis_verdict(index, limit, limit, card.METHOD), f"Leaning {side}, close to most developers")
        self.assertEqual(card.score_lines([70, 20, None, 80], method=card.METHOD)[2], "Not enough to measure.")
        self.assertEqual(card.axis_verdict(0, 49, 55, card.V3_METHOD), "More of an Explorer than most developers")
        self.assertEqual(card.axis_verdict(0, 50, 55, card.V3_METHOD), "Leaning Explorer, close to most developers")
        self.assertEqual(card.axis_verdict(0, 60, 55, card.V3_METHOD), "Leaning Builder, close to most developers")
        self.assertEqual(card.axis_verdict(0, 61, 55, card.V3_METHOD), "More of a Builder than most developers")

    def test_v4_nearness_depends_on_population_and_clamps_extremes(self):
        self.assertEqual(card.axis_verdict(0, 21, 25, card.METHOD), "Leaning Explorer, close to most developers")
        self.assertEqual(card.axis_verdict(1, 21, 25, card.METHOD), "More of a Pair than most developers")
        self.assertEqual(card.axis_verdict(0, 29, 25, card.METHOD), "Leaning Builder, close to most developers")
        self.assertEqual(card.axis_verdict(1, 29, 25, card.METHOD), "More of a Delegator than most developers")
        for index, line in enumerate(card.REFERENCE_LINES):
            self.assertEqual(card.axis_percentile(index, line, card.METHOD), .5)
            self.assertEqual(card.axis_percentile(index, 0, card.METHOD), card.axis_percentile(index, .5, card.METHOD))
            self.assertEqual(card.axis_percentile(index, 100, card.METHOD), card.axis_percentile(index, 99.5, card.METHOD))

    def test_private_svg_places_share_and_line_independently_on_linear_scale(self):
        ns = "{http://www.w3.org/2000/svg}"
        svg = ElementTree.fromstring(card.svg("BPFM", scores=[70, 20, None, 80], method=card.V3_METHOD))
        for index, (expected, marker) in enumerate(((234.4, 208.6), (148.4, 157), (None, 174.2), (251.6, 208.6))):
            row = svg.find(f"./{ns}g[@id='scale-{index + 1}']")
            tick = row.find(f"{ns}line")
            self.assertAlmostEqual(float(tick.get("x1")), marker, places=3)
            captions = row.findall(f"{ns}g/{ns}text")
            self.assertLess(float(captions[-1].get("y")) + 2, float(tick.get("y1")))
            dot = row.find(f"{ns}circle")
            if expected is None:
                self.assertIsNone(dot)
                self.assertEqual([caption.text for caption in captions], ["Not enough to measure."])
            else:
                self.assertAlmostEqual(float(dot.get("cx")), expected, places=3)
                self.assertEqual(float(tick.get("y2")) - float(tick.get("y1")), 12)
                self.assertTrue(captions[-1].text.startswith("A typical developer:"))

    def test_private_svg_with_no_method_calls_its_hand_set_reference_a_line(self):
        svg = card.svg("BPFM", scores=[70, 20, None, 80], lines=(65, 35, 30, 85))
        self.assertIn("Leaning Builder, close to the line", svg)
        self.assertIn("Pair side of the line", svg)
        self.assertIn("The line: 65%.", svg)
        self.assertNotIn("developer", svg)

    def test_small_reference_group_does_not_display_rank_bands(self):
        summary = json.loads((card.DATA / "persona-reference.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["method"], card.V3_METHOD)
        self.assertEqual(summary["count"], 9)
        self.assertEqual([sum(buckets) for buckets in summary["buckets"]], [summary["count"]] * len(card.AXES))
        scores = [70, 20, 30, 80]
        self.assertNotIn("Local rank", card.svg(card.type_for(scores), scores=scores))


if __name__ == "__main__":
    unittest.main()
