"""`compare`: two windows side by side, per breakdown row, biggest change first."""
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import Home, cells, build_sample, check_golden, epoch, iso, pin_tz, render  # noqa: E402

NOW = epoch("2026-12-05", 9)


def setUpModule():
    pin_tz()


class CompareTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()
        bots = "/Users/tester/.orca/bots/alice"
        f = self.h.cc_file()
        recs = []
        # before week: idle rebuild $8, start $0.8; after week: rebuild $2, start $0.8, new output $5
        for day, rebuild in (("2026-11-23", 1000000), ("2026-11-30", 250000)):
            recs += [Home.cc_assistant(iso(day, 9), "s" + day, cw1h=100000, cwd=bots, session="x" + day),
                     Home.cc_assistant(iso(day, 9, 4), "g" + day, cr=100000, out=0, cwd=bots, session="x" + day),
                     Home.cc_assistant(iso(day, 12), "r" + day, cw1h=rebuild, cwd=bots, session="x" + day)]
        recs.append(Home.cc_assistant(iso("2026-12-01", 10), "o1", out=200000, session="y", cwd="/Users/tester/code/app"))
        self.h.write_lines(f, recs)

    def tearDown(self):
        self.h.cleanup()

    def run_json(self, argv):
        rc, out, err = render(self.h.root, ["compare", "--json"] + argv, now=NOW)
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def test_default_is_last_7_days_vs_the_7_before(self):
        d = self.run_json([])
        self.assertEqual(d["schema"], "usagectl.compare/2")
        self.assertEqual((d["before"]["from"], d["before"]["to"]), ("2026-11-22", "2026-11-28"))
        self.assertEqual((d["after"]["from"], d["after"]["to"]), ("2026-11-29", "2026-12-05"))
        self.assertEqual(d["by"], ["cause"])

    def test_rows_biggest_change_first_with_dollars_and_percent(self):
        d = self.run_json(["--before", "2026-11-23", "--after", "2026-11-30", "--days", "7"])
        rows = d["rows"]
        changes = [abs(r["change_usd"]) for r in rows]
        self.assertEqual(changes, sorted(changes, reverse=True))
        idle = [r for r in rows if r["cause"] == "idle_rebuild"][0]
        self.assertAlmostEqual(idle["before_usd"], 8.0, places=9)
        self.assertAlmostEqual(idle["after_usd"], 2.0, places=9)
        self.assertAlmostEqual(idle["change"], -0.75, places=9)
        out = [r for r in rows if r["cause"] == "output"][0]
        self.assertIsNone(out["change"])                       # nothing before: no %
        self.assertEqual(d["before"]["active_hours"], round(240 / 3600.0, 4))
        self.assertIn("usd_per_active_hour", d)

    def test_text_has_no_verdicts(self):
        rc, out, err = render(self.h.root, ["compare", "--before", "2026-11-23", "--after", "2026-11-30",
                                            "--days", "7", "--by", "cause,origin"], now=NOW)
        self.assertEqual(rc, 0, err)
        for word in ("PASS", "FAIL", "✓", "✗", "target", "fix"):
            self.assertNotIn(word, out)
        line = " ".join([c for c in cells(out) if c[0] == "Cache rebuilt after idle · orca/bot"][0])
        self.assertIn("−6.00", line)
        self.assertIn("−75%", line)
        self.assertIn("$ per active hour", out)

    def test_csv(self):
        rc, out, err = render(self.h.root, ["compare", "--csv", "--by", "origin"], now=NOW)
        self.assertEqual(out.splitlines()[0], "origin,before_usd,after_usd,change_usd,change,before_tokens,after_tokens")

    def test_bad_windows_exit_2(self):
        for argv in (["--after", "2026-11-30", "--since", "2026-11-30"],
                     ["--before", "2026-11-28", "--after", "2026-11-30"],
                     ["--fix", "idle_rebuild"], ["--by", "harness,model,origin"], ["--by", "launcher"]):
            with mock.patch("sys.stderr", new=io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    render(self.h.root, ["compare"] + argv, now=NOW)
            self.assertEqual(cm.exception.code, 2, argv)


class CompareGoldenTest(unittest.TestCase):
    def test_golden_compare(self):
        h = Home()
        try:
            build_sample(h)
            rc, out, err = render(h.root, ["compare", "--since", "2026-12-01", "--until", "2026-12-04", "--by", "harness"])
            self.assertEqual(rc, 0, err)
            check_golden(self, "compare.txt", out)
        finally:
            h.cleanup()


if __name__ == "__main__":
    unittest.main()
