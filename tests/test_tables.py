"""Bordered tables, bars, sparklines and the daily chart: colour rules, ASCII
fallback, narrow terminals, --compact, --no-color and --no-chart."""
import io
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import WEEK, Home, build_sample, cells, pin_tz, render  # noqa: E402

from usagectl import chart, reports, tables  # noqa: E402

ANSI = re.compile(r"\x1b\[[0-9;]*m")
REPORTS = (["daily"], ["weekly"], ["monthly"], ["session"], ["blocks"], ["causes"], ["compare"], ["prs"],
           ["prs", "--stats"])


class Tty(io.StringIO):
    def isatty(self):
        return True


class Latin1(io.StringIO):
    encoding = "latin-1"


def setUpModule():
    pin_tz()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Home()
        build_sample(cls.h)

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def run_cli(self, argv, env=None, out=None):
        rc, text, err = render(self.h.root, argv + WEEK if argv[0] != "prs" else argv, env=env, out=out)
        self.assertEqual(rc, 0, (argv, err))
        return text


class OutputTest(Base):
    def test_every_report_is_a_bordered_table(self):
        for argv in REPORTS:
            out = self.run_cli(argv)
            self.assertIn("┌", out, argv)
            self.assertIn("└", out, argv)
            self.assertTrue(cells(out), argv)

    def test_no_colour_in_pipes(self):
        for argv in REPORTS:
            self.assertNotIn("\x1b[", self.run_cli(argv), argv)

    def test_colour_on_a_terminal(self):
        out = self.run_cli(["daily"], out=Tty())
        self.assertIn("\x1b[1;34m", out)            # bold header
        self.assertIn("\x1b[1;33m", out)            # highlighted Total row

    def test_no_color_env_and_flag(self):
        for env, extra in (({"NO_COLOR": "1"}, []), ({}, ["--no-color"]), ({"TERM": "dumb"}, [])):
            for argv in REPORTS:
                out = self.run_cli(argv + extra, env=env, out=Tty())
                self.assertNotIn("\x1b[", out, (argv, env, extra))
                self.assertIn("┌", out)

    def test_json_and_csv_have_no_table_or_markup(self):
        for argv in (["daily"], ["causes"], ["compare"], ["prs"]):
            for fmt in ("--json", "--csv"):
                out = self.run_cli(argv + [fmt], out=Tty())
                for mark in ("\x1b[", "│", "█", "┤", "[bold"):
                    self.assertNotIn(mark, out, (argv, fmt))
            json.loads(self.run_cli(argv + ["--json"], out=Tty()))

    def test_ascii_when_the_output_cannot_encode_unicode(self):
        for argv in REPORTS:
            raw = io.BytesIO()
            out = type("Latin1Out", (io.TextIOWrapper,), {"getvalue": lambda self: ""})(raw, encoding="latin-1")
            render(self.h.root, (argv + WEEK if argv[0] != "prs" else argv) + ["--no-color"], out=out)
            out.flush()
            text = raw.getvalue().decode("latin-1")
            self.assertIn("+-", text, argv)
            self.assertNotIn("│", text, argv)

    def test_narrow_terminal_drops_bars_then_columns_and_never_wraps(self):
        wide = self.run_cli(["daily"], env={"COLUMNS": "140"}, out=Tty())
        self.assertIn("█", wide)
        self.assertIn("Cache w", wide)
        for width in (40, 60, 80, 100, 140):
            for argv in REPORTS:
                out = ANSI.sub("", self.run_cli(argv, env={"COLUMNS": str(width), "NO_COLOR": "1"}, out=Tty()))
                table = [l for l in out.splitlines() if l[:1] in "┌│├└"]
                if width >= 60:
                    self.assertTrue(all(len(l) <= width for l in table), (argv, width))
                rows = cells(out)
                self.assertTrue(all(len(r) == len(rows[0]) for r in rows), (argv, width))   # no wrapped rows
        narrow = self.run_cli(["daily"], env={"COLUMNS": "60"})
        self.assertNotIn("█", narrow)
        self.assertNotIn("Cache w", narrow)
        self.assertIn("Input", narrow)

    def test_compact_drops_bars_and_detail_columns(self):
        out = self.run_cli(["weekly", "--compact"], env={"COLUMNS": "200"})
        self.assertNotIn("█", out)
        self.assertNotIn("Days", out)
        self.assertNotIn("Cache w", out)
        out = self.run_cli(["prs", "--compact"], env={"COLUMNS": "200"})
        self.assertNotIn("build/coord", out)

    def test_bars_sparklines_and_compare_arrows(self):
        weekly = self.run_cli(["weekly"], env={"COLUMNS": "160"})
        self.assertIn("Days", weekly)
        self.assertTrue(re.search("[▁▂▃▄▅▆▇█]", weekly))
        causes = self.run_cli(["causes"], env={"COLUMNS": "120"})
        self.assertIn("Share", causes)
        self.assertIn("█", causes)
        compare = self.run_cli(["compare", "--since", "2026-12-01", "--until", "2026-12-04"], out=Tty())
        self.assertTrue(re.search("[▲▼]", compare))
        self.assertTrue("\x1b[31m" in compare or "\x1b[32m" in compare)
        self.assertIn("build/coord", self.run_cli(["prs"], env={"COLUMNS": "120"}))


class ChartTest(Base):
    def test_chart_above_daily_on_a_terminal(self):
        out = ANSI.sub("", self.run_cli(["daily"], env={"COLUMNS": "100"}, out=Tty()))
        lines = out.splitlines()
        axis = [i for i, l in enumerate(lines) if "└┬" in l][0]
        top = [i for i, l in enumerate(lines) if l.startswith("┌")][0]
        self.assertLess(axis, top)                                   # above the table
        ticks = [l for l in lines[:axis] if re.match(r"^ *\$[\d,.]+ [┤┼]", l)]
        self.assertTrue(4 <= len(ticks) <= 6, ticks)
        self.assertIn("$0.00 ┼", out)
        self.assertTrue(re.search("[╭╮╰╯]", out))
        self.assertIn("Nov 29", out)                                 # dates on the x-axis

    def test_one_accent_colour_and_none_without_colour(self):
        out = self.run_cli(["daily"], env={"COLUMNS": "100"}, out=Tty())
        chart_part = out.split("┌")[0]
        self.assertIn("\x1b[34m", chart_part)
        self.assertEqual(set(re.findall(r"\x1b\[([0-9;]*)m", chart_part)) - {"0", "2", "34"}, set())
        plain = self.run_cli(["daily"], env={"COLUMNS": "100", "NO_COLOR": "1"}, out=Tty())
        self.assertIn("┼", plain.split("┌")[0])
        self.assertNotIn("\x1b[", plain)

    def test_chart_hidden(self):
        def has_chart(out):
            return "└┬" in out
        self.assertFalse(has_chart(self.run_cli(["daily"], env={"COLUMNS": "100"})))              # not a terminal
        self.assertFalse(has_chart(self.run_cli(["daily", "--compact"], env={"COLUMNS": "100"}, out=Tty())))
        self.assertFalse(has_chart(self.run_cli(["daily", "--no-chart"], env={"COLUMNS": "100"}, out=Tty())))
        self.assertFalse(has_chart(self.run_cli(["daily"], env={"COLUMNS": "50"}, out=Tty())))    # narrow
        rc, out, _ = render(self.h.root, ["daily", "--since", "2026-12-03", "--until", "2026-12-04"],
                            env={"COLUMNS": "100"}, out=Tty())
        self.assertFalse(has_chart(out))                                                         # 2 days
        for fmt in ("--json", "--csv"):
            self.assertFalse(has_chart(self.run_cli(["daily", fmt], env={"COLUMNS": "100"}, out=Tty())))
        self.assertFalse(has_chart(self.run_cli(["weekly"], env={"COLUMNS": "100"}, out=Tty())))


class UnitTest(unittest.TestCase):
    def test_chart_render(self):
        days = ["2026-12-0%d" % d for d in range(1, 8)]
        lines = chart.render(days, [1, 2, 4, 8, 4, 2, 1], 80)
        self.assertEqual(len(lines), chart.HEIGHT + 3)
        self.assertTrue(all(len(l) <= 80 for l in lines))
        self.assertEqual(chart.render(days, [0] * 7, 80), [])
        self.assertEqual(chart.render(days[:2], [1, 2], 80), [])
        self.assertEqual(chart.render(days, [1] * 7, 40), [])
        many = ["2026-%02d-%02d" % (m, d) for m in (10, 11) for d in range(1, 29)]
        self.assertTrue(all(len(l) <= 70 for l in chart.render(many, list(range(56)), 70)))

    def test_bar_and_spark(self):
        st = reports.Style(False, 80, True)
        self.assertEqual(tables.bar(1.0, st).plain, "█" * tables.BAR_W)
        self.assertEqual(tables.bar(0.0, st).plain, "")
        self.assertEqual(tables.bar(0.001, st).plain, "▏")
        self.assertEqual(tables.spark([0, 1, 2, 4], st).plain, " ▂▄█")
        ascii_ = reports.Style(False, 80, False)
        self.assertEqual(tables.bar(0.5, ascii_).plain, "#####")
        self.assertEqual(tables.spark([1, 2], ascii_).plain, "")

    def test_style_for_stream(self):
        st = reports.Style.for_stream(Tty(), {"COLUMNS": "30"})
        self.assertEqual(st.width, reports.MIN_WIDTH)
        self.assertTrue(st.enabled and st.tty and st.unicode)
        self.assertFalse(reports.Style.for_stream(Tty(), {}, no_color=True).enabled)
        self.assertFalse(reports.Style.for_stream(Latin1(), {}).unicode)
        pipe = reports.Style.for_stream(io.StringIO(), {})
        self.assertEqual((pipe.width, pipe.enabled, pipe.tty), (80, False, False))


if __name__ == "__main__":
    unittest.main()


class LazyRichTest(unittest.TestCase):
    def test_status_line_starts_without_rich(self):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = ("import io, sys\nfrom usagectl import cli\nsys.stdin = io.StringIO('{}')\n"
                "cli.main(['statusline'], out=io.StringIO(), err=io.StringIO(), env={})\n"
                "print(any(m == 'rich' or m.startswith('rich.') for m in sys.modules))\n")
        res = subprocess.run([sys.executable, "-c", code], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(res.stdout.strip(), b"False", res.stderr.decode())
