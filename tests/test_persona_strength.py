import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from usagectl import persona_card as card


@patch.object(card, "LINES", (35, 55, 15, 40))
class StrengthTest(unittest.TestCase):
    def test_site_examples_and_rounding(self):
        self.assertEqual(card.score_lines([70, 20, 30, 80]),
                         ["Builder 77%", "Pair 82%", "Controller 59%", "Marathoner 83%"])
        self.assertEqual(card.score_display(3, 6), "Sprinter 93%")
        self.assertEqual(card.score_lines([0, 0, 0, 0]),
                         ["Explorer 100%", "Pair 100%", "Free spirit 100%", "Sprinter 100%"])
        self.assertEqual(card.score_lines([100] * 4),
                         ["Builder 100%", "Delegator 100%", "Controller 100%", "Marathoner 100%"])

    def test_close_calls_and_missing_controller(self):
        self.assertEqual(card.score_lines([35, 55, 15, 40]),
                         ["Builder 50% (close call)", "Delegator 50% (close call)",
                          "Controller 50% (close call)", "Marathoner 50% (close call)"])
        self.assertEqual(card.score_display(2, 22), "Controller 54% (close call)")
        self.assertEqual(card.score_display(2, 23), "Controller 55%")
        self.assertEqual(card.score_lines([70, 20, None, 80])[2], "Controller: not enough to measure")

    def test_private_svg_centres_lines_and_maps_example_markers(self):
        ns = "{http://www.w3.org/2000/svg}"
        svg = ElementTree.fromstring(card.svg("BPCM", scores=[70, 20, None, 80]))
        for index, expected in enumerate((200 + 86 * 35 / 65, 114 + 86 * 20 / 55, None, 200 + 86 * 40 / 60)):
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


if __name__ == "__main__":
    unittest.main()
