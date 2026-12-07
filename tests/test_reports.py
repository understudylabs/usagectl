"""Rendering rules shared by every command: 80 columns, privacy, sanitizing,
colour, no fix suggestions, plus the `causes` report (golden output and JSON schema)."""
import io
import json
import re
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import SECRET, WEEK, Home, build_sample, check_golden, pin_tz, render  # noqa: E402

ALL_COMMANDS = (["causes"], ["causes", "--by", "harness,model"], ["causes", "--compact"],
                ["daily"], ["daily", "--by", "origin"], ["daily", "--by", "model"], ["daily", "--by", "harness,cause"],
                ["weekly"], ["monthly"], ["monthly", "--compact"], ["session"], ["session", "--by", "project"],
                ["blocks"], ["prs"], ["prs", "--compact"], ["compare"], ["compare", "--by", "origin,project"],
                ["cache"], ["cache", "--by", "harness"], ["cache", "--wide"], ["cache", "--period", "session"],
                ["cache", "--period", "total", "--by", "origin,project"])
FORMATS = ([], ["--json"], ["--csv"])


class Tty(io.StringIO):
    def isatty(self):
        return True


class RenderingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pin_tz()
        cls.h = Home()
        build_sample(cls.h)
        cls.outputs = {}
        for argv in ALL_COMMANDS:
            for fmt in FORMATS:
                a = argv + WEEK + fmt
                rc, out, err = render(cls.h.root, a)
                assert rc == 0, (a, err)
                cls.outputs[" ".join(a)] = out

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def test_80_columns(self):
        for k, text in self.outputs.items():
            if "--json" in k or "--csv" in k:
                continue
            for line in text.splitlines():
                self.assertLessEqual(len(line), 80, (k, line))

    def test_terminal_width_is_used_on_a_terminal(self):
        rc, out, _ = render(self.h.root, ["daily"] + WEEK, env={"COLUMNS": "120"}, out=Tty())
        plain = re.sub(r"\x1b\[[0-9;]*m", "", out).splitlines()
        self.assertTrue(any(len(l) > 80 for l in plain))
        self.assertTrue(all(len(l) <= 120 for l in plain))

    def test_json_and_csv_parse(self):
        import csv
        for k, text in self.outputs.items():
            if k.endswith("--json"):
                self.assertIn("schema", json.loads(text), k)
            elif k.endswith("--csv"):
                rows = list(csv.reader(io.StringIO(text)))
                self.assertGreater(len(rows), 1, k)
                self.assertTrue(all(len(r) == len(rows[0]) for r in rows), k)

    def test_no_prompt_or_tool_text_anywhere(self):
        self.assertTrue(self.outputs)
        for k, text in self.outputs.items():
            self.assertNotIn(SECRET, text, k)
            self.assertNotIn("Alice home", text, k)       # a non-automation Orca chat name
            self.assertNotIn("build the widget", text, k)

    def test_control_characters_stripped(self):
        for k, text in self.outputs.items():
            self.assertNotIn("\x1b", text, k)
            self.assertNotIn("[2J", text, k)
            self.assertNotIn("\\u001b", text, k)
        self.assertIn("evilbot", self.outputs["session " + " ".join(WEEK)])

    def test_bidi_controls_stripped(self):
        """Unicode format characters (category Cf) cannot reorder or hide a name."""
        for k, text in self.outputs.items():
            for ch in ("\u202e", "\u2066", "\u2069"):
                self.assertNotIn(ch, text, k)
            for esc in ("\\u202e", "\\u2066", "\\u2069"):
                self.assertNotIn(esc, text.lower(), k)
        from usagectl import reports
        self.assertEqual(reports.clean("main\u202e\u2067txt.exe\u200b\ufeff"), "maintxt.exe")
        self.assertEqual(reports.clean("café/ブランチ"), "café/ブランチ")

    def test_no_fix_suggestions_or_savings_anywhere(self):
        for k, text in self.outputs.items():
            low = text.lower()
            for word in ("fix", "estimate", "saves", "saving", "→", "pass", "fail"):
                self.assertNotIn(word, low, (k, word))

    def test_no_colour_in_pipes(self):
        rc, out, _ = render(self.h.root, ["causes"] + WEEK, out=io.StringIO())
        self.assertNotIn("\x1b[", out)

    def test_colour_on_tty_and_off_with_no_color(self):
        rc, out, _ = render(self.h.root, ["causes"] + WEEK, out=Tty())
        self.assertIn("\x1b[1m", out)
        rc, out, _ = render(self.h.root, ["causes"] + WEEK, env={"NO_COLOR": "1"}, out=Tty())
        self.assertNotIn("\x1b[", out)

    def test_golden_causes(self):
        check_golden(self, "causes.txt", self.outputs["causes " + " ".join(WEEK)])

    def test_causes_json_schema(self):
        d = json.loads(self.outputs["causes " + " ".join(WEEK) + " --json"])
        self.assertEqual(d["schema"], "usagectl.causes/2")
        self.assertEqual(d["unit"], "api_equivalent_usd")
        self.assertEqual(d["window"], {"from": "2026-11-28", "to": "2026-12-04", "tz": "Europe/Paris"})
        self.assertAlmostEqual(sum(c["usd"] for c in d["causes"]), d["total_usd"], places=5)
        self.assertAlmostEqual(sum(d["by_harness"].values()), d["total_usd"], places=5)
        self.assertEqual(sum(c["tokens"] for c in d["causes"]), d["totals"]["total_tokens"])
        self.assertEqual(set(d["by_harness"]), {"claude_code", "codex", "opencode", "pi"})
        self.assertIn("orca/automation", d["by_origin"])
        self.assertEqual(d["quality"]["unpriced_models"], {"claude-mystery-9": 1})
        names = [n["name"] for c in d["causes"] for b in c["breakdown"] for n in b.get("names", [])]
        self.assertIn("nightly sweep", names)
        for c in d["causes"]:
            self.assertEqual(set(c), {"id", "label", "usd", "share", "tokens", "details", "stats", "breakdown"})
            for b in c["breakdown"]:
                self.assertIn("origin", b)


if __name__ == "__main__":
    unittest.main()
