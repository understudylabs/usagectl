import re
import socket
import unittest
from hashlib import sha256
from pathlib import Path
from statistics import NormalDist
from unittest.mock import patch

from scripts import persona_walkthrough
from usagectl import __version__, cli, persona, persona_card as card, persona_copy as words, persona_report as report
from usagectl import persona_sessions as sessions, persona_social as social


DRAWING_SNAPSHOTS = {
    "BDCS": (8, "20d7f70609271a81"),
    "BDCM": (8, "4e850062d6eb3eb6"),
    "BDFS": (6, "920c3113aef7e205"),
    "BDFM": (8, "713f90e0544dc844"),
    "BPCS": (7, "e8574cfbde33cf08"),
    "BPCM": (9, "908841f61552f1d4"),
    "BPFS": (6, "a74821f1b8ed2bca"),
    "BPFM": (7, "134268af2194f435"),
    "EDCS": (7, "f25a70117b81e689"),
    "EDCM": (6, "cab58886c809cc7e"),
    "EDFS": (5, "390dc7febb5c03ba"),
    "EDFM": (8, "41d0299c0eee11f9"),
    "EPCS": (7, "c338bb99ba64545d"),
    "EPCM": (8, "3d836ae13d0b7ad0"),
    "EPFS": (4, "c1801b43c0601572"),
    "EPFM": (4, "c716d037ba08be6e"),
}


class PersonaReportTest(unittest.TestCase):
    def test_plain_text_puts_each_side_and_its_details_above_the_linear_scale(self):
        shares = [[14, 40], [8, 40], [4, 32], [24, 40]]
        output = report.plain("EPFM", shares, method=card.V3_METHOD)
        blocks = output.split("\n\n")[2:6]
        expected = (
            ("Explorer", "You changed code in 35% of your sessions with tools (14 of 40).",
             "Edits and commits; notes and docs alone do not count.", 7, 11),
            ("Pair", "20% of your sessions were a single request handed over (8 of 40).",
             "One request handed over, or many turns together.", 4, 5),
            ("Free spirit", "You stepped in during 13% of your multi-message sessions (4 of 32).",
             "Stops, refusals and redirections in multi-message sessions.", 3, 7),
            ("Marathoner", "60% of your sessions ran long (24 of 40).",
             "At least 10 active minutes or 8 messages from you.", 12, 11),
        )
        self.assertEqual(len(blocks), len(expected))
        for index, (block, (side, sentence, explanation, dot, tick)) in enumerate(zip(blocks, expected)):
            headline, detail, comparison, explained, scale = block.splitlines()
            self.assertEqual(headline, f"  {side}")
            self.assertEqual(detail, f"    {sentence}")
            self.assertEqual(comparison, f"    A typical developer: {card.METHOD_LINES[card.V3_METHOD][index]}%.")
            self.assertEqual(explained, f"    {explanation}")
            bar = re.search(r"[─┼●]+", scale)[0]
            self.assertEqual(len(bar), 21)
            self.assertEqual(bar[dot], "●")
            self.assertEqual(bar[tick], "┼")
            left, right = card.SCALE_LABELS[index]
            self.assertTrue(scale.strip().startswith(left))
            self.assertTrue(scale.endswith(right))
        self.assertIn("40 sessions you typed in, last 90 days, scored on this laptop.", output)

    def test_plain_text_shows_tick_below_dot_when_both_land_in_the_same_cell(self):
        output = report.plain("BDFM", [[22, 40], [10, 40], [2, 32], [24, 40]], method=card.V3_METHOD)
        heading, _, comparison, _, bar, marker = output.split("\n\n")[2].splitlines()
        self.assertEqual(heading, "  Builder")
        self.assertEqual(comparison, "    A typical developer: 55%.")
        self.assertEqual(re.search(r"[─●]+", bar)[0].index("●"), 11)
        self.assertEqual(bar.index("●"), marker.index("┼"))

    def test_plain_text_fits_in_78_columns_for_every_instrument_with_large_counts(self):
        for code in card.TYPES:
            for method, limits in card.METHOD_LINES.items():
                with self.subTest(code=code, method=method):
                    total = 999_999_999
                    shares = [[total if letter == axis[0] else (limit - 1) * total // 100, total]
                              for letter, axis, limit in zip(code, card.AXES, limits)]
                    self.assertEqual(card.type_for(card.percentages(shares), method=method), code)
                    output = report.plain(code, shares, method=method)
                    self.assertTrue(all(len(line) <= 78 for line in output.splitlines()), output)
                    self.assertEqual(" ".join(output.split()).count("of 999999999)"), 4)

    def test_html_uses_raw_positions_and_offers_neutral_wording_for_hand_set_lines(self):
        shares = [[14, 40], [8, 40], [4, 32], [24, 40]]
        page = report.html("EPFM", shares, method=card.V3_METHOD)
        self.assertIn('<strong>Explorer</strong>'
                      '<p>You changed code in 35% of your sessions with tools (14 of 40). '
                      '<span class="reference">A typical developer: 55%.</span></p>'
                      '<p>Edits and commits; notes and docs alone do not count.</p>', page)
        for share, explanation in zip(("20% of your sessions were a single request handed over (8 of 40).",
                                       "You stepped in during 13% of your multi-message sessions (4 of 32).",
                                       "60% of your sessions ran long (24 of 40)."), words.AXIS_EXPLANATIONS[1:]):
            self.assertIn(f"<p>{share} ", page)
            self.assertIn(f"</span></p><p>{explanation}</p><div class=\"scale\"", page)
        self.assertNotIn("<small>", page)
        self.assertEqual(re.findall(r'--line:(\d+)%;?', page), ["55", "25", "35", "55"])
        self.assertEqual(re.findall(r'<i style="left:(\d+)%"', page), ["35", "20", "13", "60"])
        for rendered, explorer, pair in ((report.html, "<strong>Explorer</strong>", "<strong>Pair</strong>"),
                                         (report.plain, "\n  Explorer\n", "\n  Pair\n")):
            generic = rendered("EPFM", shares, limits=(40, 30, 40, 50))
            self.assertIn(explorer, generic)
            self.assertIn(pair, generic)
            self.assertIn("The line: 40%.", generic)
            self.assertNotIn("developer", generic)

    def test_v4_report_positions_are_percentiles_and_headings_match_each_side(self):
        shares = [[15, 40], [8, 40], [4, 32], [24, 40]]
        ascii_report = report.plain("BPCM", shares, method=card.METHOD)
        page = report.html("BPCM", shares, method=card.METHOD)
        scores = [38, 20, 13, 60]
        comparisons = ["Builders: 25% or more.", "A typical developer: 25%.",
                       "Controllers: 10% or more.", "A typical developer: 55%."]
        expected_sides = ["Builder", "Pair", "Controller", "Marathoner"]
        self.assertEqual([block.splitlines()[0] for block in ascii_report.split("\n\n")[2:6]],
                         [f"  {side}" for side in expected_sides])
        self.assertEqual(re.findall(r"<strong>([^<]+)</strong>", page), expected_sides)
        bars = re.findall(r"[─●]{21}", ascii_report)
        svg_dots = re.findall(r'<path d="M([\d.]+) 4h\.01"/>', page)
        self.assertEqual(len(bars), 4)
        self.assertEqual(len(svg_dots), 4)
        self.assertNotIn("┼", ascii_report)
        self.assertNotIn("--line:", page)
        self.assertNotIn('<i style="left:', page)
        for index, (score, limit, sd) in enumerate(zip(scores, (25, 25, 10, 55), (.98, .37, 1.04, .39))):
            expected = NormalDist(card.logit(limit), sd).cdf(card.logit(score))
            self.assertEqual(bars[index].index("●"), round(20 * expected))
            self.assertAlmostEqual(float(svg_dots[index]) / 240, expected, places=5)
            for output in (ascii_report, page):
                self.assertIn(f"{score}%", output)
                self.assertIn(comparisons[index], output)
        for output in (ascii_report, re.search(r"<ul>(.*?)</ul>", page)[1]):
            self.assertEqual(re.findall(r"\b(\d+)%", output), ["38", "25", "20", "25", "13", "10", "60", "55"])

    def test_v4_text_dot_matches_the_letter_side_for_every_whole_share(self):
        for index, axis in enumerate(card.AXES):
            for share in range(101):
                with self.subTest(axis=axis[1], share=share):
                    scores = list(card.REFERENCE_LINES)
                    scores[index] = share
                    code = card.type_for(scores)
                    output = report.plain(code, [[score, 100] for score in scores], method=card.METHOD)
                    bar = re.findall(r"[─●]{21}", output)[index]
                    dot = bar.index("●")
                    self.assertNotEqual(dot, 10)
                    self.assertEqual(dot < 10, code[index] == axis[2])

    def test_drawings_match_their_exact_snapshots_and_print_verbatim(self):
        self.assertEqual(set(report.DRAWINGS), set(card.TYPES))
        self.assertEqual(set(DRAWING_SNAPSHOTS), set(card.TYPES))
        for code, drawing in report.DRAWINGS.items():
            with self.subTest(code=code):
                height, digest = DRAWING_SNAPSHOTS[code]
                lines = drawing.split("\n")
                self.assertEqual(len(lines), height)
                self.assertLessEqual(height, 9)
                self.assertEqual(sha256(drawing.encode("utf-8")).hexdigest()[:16], digest)
                for line in lines:
                    self.assertRegex(line, r"^[a-zA-Z0-9 _=|/()\[\]<>.,:;*#+─┼●-]{1,34}\Z")
                    self.assertEqual(line, line.rstrip())
                self.assertTrue(report.plain(code, [[9, 20], [5, 20], [3, 15], [13, 20]]).startswith(drawing + "\n\n"))

    def test_report_is_byte_identical_and_its_checksum_covers_the_body(self):
        shares = [[9, 20], [5, 20], [3, 15], [13, 20]]
        output = report.plain("EDFM", shares).encode("utf-8")
        self.assertEqual(output, report.plain("EDFM", shares).encode("utf-8"))
        self.assertEqual(report.html("EDFM", shares), report.html("EDFM", shares))
        body, integrity, final = output.rsplit(b"\n", 2)
        self.assertEqual(final, b"")
        digest = sha256(body + b"\n").hexdigest()[:6]
        self.assertEqual(integrity.decode("utf-8"), f"persona {__version__} · report {digest}")
        other_report = report.plain("EDFM", [[10, 20], *shares[1:]]).encode("utf-8")
        self.assertNotEqual(integrity, other_report.rsplit(b"\n", 2)[1])

    def test_unmeasured_controller_has_no_percentage_or_dot(self):
        shares = [[9, 20], [20, 20], [0, 0], [13, 20]]
        output = report.plain("BDFM", shares, method=card.METHOD)
        controller = output.split("\n\n")[4]
        self.assertTrue(controller.lstrip().startswith("Not enough to measure."))
        self.assertIn(words.AXIS_EXPLANATIONS[2], controller)
        self.assertIn("─────────────────────", controller)
        self.assertNotIn("%", controller)
        self.assertNotIn("●", controller)
        html = report.html("BDFM", shares, method=card.METHOD)
        self.assertEqual(html.count('viewBox="0 0 240 8"'), 3)
        self.assertIn(f"<strong>Not enough to measure.</strong><p>{words.AXIS_EXPLANATIONS[2]}</p>", html)

    def test_walkthrough_uses_only_made_up_sessions_and_previews_both_editors(self):
        with patch.object(socket, "socket", side_effect=AssertionError("network")), patch.object(
                sessions, "collect", side_effect=AssertionError("real logs")), patch.object(
                social, "open_editor", side_effect=AssertionError("real editor")), patch.object(
                persona, "_write", side_effect=AssertionError("unexpected local write")):
            output = persona_walkthrough.walkthrough()
        for prompt, options in ((words.PUBLISH_QUESTION, words.PUBLISH_OPTIONS),
                                (words.CONFIRM_QUESTION, words.CONFIRM_OPTIONS), (words.POST_QUESTION, words.POST_OPTIONS)):
            self.assertIn(prompt, output)
            for option in options:
                self.assertIn("- " + option, output)
        for drawing in report.DRAWINGS.values():
            self.assertIn(drawing, output)
        before, after = output.split(words.WALKTHROUGH_TURN_END, 1)
        self.assertTrue(before.rstrip().endswith(words.PUBLISH_INVITATION))
        self.assertIn(f"persona {__version__} · report ", before)
        progress = before.split("```", 1)[0]
        for question in words.AXIS_STEPS:
            self.assertIn(f"{question:<34}✓\n", progress)
        self.assertNotIn("→", progress)
        self.assertNotIn(words.PUBLISH_QUESTION, before)
        self.assertIn(words.PUBLISH_QUESTION, after)
        self.assertIn("You're the Cello (BPCM). Publish your card?", after)
        share_texts = [line for line in output.splitlines() if line.startswith("I'm the ")]
        self.assertEqual(share_texts, [social.post_text("BPCM") + " via @orchestradotai #whatinstrumentareyou",
                                       social.post_text("BPCM") + " #whatinstrumentareyou"])
        self.assertIn(words.LINKEDIN_TAG_NOTE, output)
        self.assertIn('"name": "Avery Example"', output)
        self.assertNotIn("delete_token", output)
        persona_parser = cli.build_parser()._subparsers._group_actions[0].choices["persona"]
        self.assertNotIn("walkthrough", persona_parser.format_help())

    def test_skill_prompts_match_cli_copy(self):
        source = Path(__file__).parents[1] / "skills/persona/SKILL.md"
        skill = source.read_text(encoding="utf-8")
        self.assertIn("disable-model-invocation: true", skill)
        self.assertIn("AskUserQuestion", skill)
        self.assertIn("ORCA_CHAT_SCRATCH_DIR", skill)
        self.assertIn('::orca-visual{file="<file name>" title="' + words.HTML_TITLE + '"}', skill)
        self.assertNotIn("walkthrough", skill)
        self.assertNotIn("persona begin", skill)
        emphasized = re.findall(r"\*\*([^*]+)\*\*", skill)
        for text in (words.START, words.PUBLISH_NOTE, words.PUBLISH_QUESTION, words.PUBLISH_INVITATION,
                     words.PUBLISH_RESULT_QUESTION, words.PROFILE_QUESTION,
                     words.CONFIRM_QUESTION, words.POST_QUESTION, words.LINKEDIN_TAG_NOTE,
                     *words.PUBLISH_OPTIONS, *words.CONFIRM_OPTIONS, *words.POST_OPTIONS):
            self.assertIn(text, emphasized)
        self.assertIn("Do not call a question tool in that turn.", skill)
        self.assertIn("character for character", skill)
