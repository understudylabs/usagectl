import json
import unittest
from xml.etree import ElementTree

from usagectl import persona_card as card


class ScaleTest(unittest.TestCase):
    def test_scores_show_session_shares_against_cutoffs(self):
        self.assertEqual(card.score_lines([70, 20, 30, 80]),
                         ["70% of your sessions built (Builder from 55%) → Builder",
                          "20% were a single message (Delegator from 25%) → Pair",
                          "30% you stepped in (Controller from 35%) → Free spirit",
                          "80% ran long (Marathoner from 55%) → Marathoner"])

    def test_exact_cutoffs_favor_the_right_and_missing_controller_has_no_share(self):
        self.assertEqual(card.score_lines([55, 25, 35, 55]),
                         ["55% of your sessions built (Builder from 55%) → Builder",
                          "25% were a single message (Delegator from 25%) → Delegator",
                          "35% you stepped in (Controller from 35%) → Controller",
                          "55% ran long (Marathoner from 55%) → Marathoner"])
        self.assertEqual(card.score_lines([70, 20, None, 80])[2], "Controller: not enough to measure")

    def test_private_svg_centres_lines_and_maps_example_markers(self):
        ns = "{http://www.w3.org/2000/svg}"
        svg = ElementTree.fromstring(card.svg("BPFM", scores=[70, 20, None, 80]))
        for index, expected in enumerate((200 + 86 * 15 / 45, 114 + 86 * 20 / 25, None, 200 + 86 * 25 / 45)):
            row = svg.find(f"./{ns}g[@id='scale-{index + 1}']")
            self.assertEqual(row.find(f"{ns}line").get("x1"), "200")
            caption = row.findall(f"{ns}text")[-1]
            self.assertEqual(caption.get("font-size"), "10")
            self.assertLess(float(caption.get("y")) + 2, float(row.find(f"{ns}line").get("y1")))
            dot = row.find(f"{ns}circle")
            if expected is None:
                self.assertIsNone(dot)
                text = " ".join(row.itertext())
                self.assertIn("not enough to measure", text)
                self.assertNotIn("%", text)
            else:
                self.assertAlmostEqual(float(dot.get("cx")), expected, places=3)

    def test_small_reference_group_does_not_display_rank_bands(self):
        summary = json.loads((card.DATA / "persona-reference.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["method"], card.METHOD)
        self.assertEqual(summary["count"], 9)
        self.assertEqual([sum(buckets) for buckets in summary["buckets"]], [summary["count"]] * len(card.AXES))
        scores = [70, 20, 30, 80]
        self.assertNotIn("Local rank", card.svg(card.type_for(scores), scores=scores))


if __name__ == "__main__":
    unittest.main()
