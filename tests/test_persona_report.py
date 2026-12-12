import re
import socket
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import persona_walkthrough
from usagectl import cli, persona, persona_card as card, persona_copy as words, persona_report as report
from usagectl import persona_sessions as sessions, persona_social as social


class PersonaReportTest(unittest.TestCase):
    def test_plain_text_axes_match_the_card_scale_and_show_counts(self):
        shares = [[22, 40], [11, 40], [10, 29], [25, 40]]
        scores = card.percentages(shares)
        code = card.type_for(scores)
        lines = report.plain(code, shares, 6).splitlines()
        start = lines.index("") + 4
        scales = lines[start:start + 8]
        for index, (bar_line, detail) in enumerate(zip(scales[::2], scales[1::2])):
            bar = re.search(r"[─┼●]+", bar_line)[0]
            self.assertEqual(len(bar), 21)
            dot = int(card.scale_position(index, scores[index]) * 20 + .5)
            self.assertEqual(bar[dot], "●")
            if dot != 10:
                self.assertEqual(bar[10], "┼")
            self.assertTrue(bar_line.endswith(card.score_display(index, scores[index])))
            self.assertIn(f"({scores[index]}%, line {card.REFERENCE_LINES[index]}%)", detail)
        self.assertIn("Builder 50% (close call)", lines[start])
        self.assertIn("40 sessions you typed in, last 90 days, scored on this laptop in 6 s.", lines[-1])

    def test_all_instruments_have_a_small_distinct_ascii_drawing(self):
        self.assertEqual(set(report.DRAWINGS), set(card.TYPES))
        self.assertEqual(len(set(report.DRAWINGS.values())), len(card.TYPES))
        for drawing in report.DRAWINGS.values():
            self.assertTrue(drawing.isascii())
            lines = drawing.splitlines()
            self.assertLessEqual(len(lines), 9)
            self.assertLessEqual(max(map(len, lines)), 34)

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
        share_texts = [line for line in output.splitlines() if line.startswith("I'm the ")]
        self.assertEqual(share_texts, [social.post_text("EPFM") + " via @orchestradotai #whatinstrumentareyou",
                                       social.post_text("EPFM") + " #whatinstrumentareyou"])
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
        for text in (words.START, words.PUBLISH_NOTE, words.PUBLISH_QUESTION, words.PROFILE_QUESTION,
                     words.CONFIRM_QUESTION, words.POST_QUESTION, words.LINKEDIN_TAG_NOTE,
                     *words.PUBLISH_OPTIONS, *words.CONFIRM_OPTIONS, *words.POST_OPTIONS):
            self.assertIn(text, emphasized)
