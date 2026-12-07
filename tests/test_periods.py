"""Period reports (daily, weekly, monthly, session, blocks) and the flags every
report shares: --since/--until formats, --days, --tz, --order, --harness,
--project, --by, --compact, --json and --csv."""
import csv
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import WEEK, Home, cells, build_sample, check_golden, epoch, iso, pin_tz, render  # noqa: E402

from usagectl import traces  # noqa: E402

CLASSES = ("input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens")


def setUpModule():
    pin_tz()


def js(home, argv, now=None):
    rc, out, err = render(home, argv + ["--json"], now=now)
    assert rc == 0, err
    return json.loads(out)


def rows_csv(home, argv):
    rc, out, err = render(home, argv + ["--csv"])
    assert rc == 0, err
    return list(csv.DictReader(io.StringIO(out)))


def exit_code(home, argv):
    with mock.patch("sys.stderr", new=io.StringIO()):
        try:
            return render(home, argv)[0]
        except SystemExit as e:
            return e.code


class SampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pin_tz()
        cls.h = Home()
        build_sample(cls.h)
        L = traces.load(cls.h.root, epoch("2026-11-28", 0), epoch("2026-12-05", 0))
        cls.calls = L.window_calls

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def test_goldens(self):
        for name, argv in (("daily.txt", ["daily"]), ("weekly.txt", ["weekly"]), ("session.txt", ["session"]),
                           ("blocks.txt", ["blocks"]), ("daily-by.txt", ["daily", "--by", "harness,model"]),
                           ("monthly-compact.txt", ["monthly", "--compact"])):
            rc, out, err = render(self.h.root, argv + WEEK)
            self.assertEqual(rc, 0, err)
            check_golden(self, name, out)

    def test_token_totals_are_the_calls_tokens_unpriced_included(self):
        d = js(self.h.root, ["daily"] + WEEK)
        t = d["totals"]
        self.assertEqual(t["input_tokens"], sum(c.input for c in self.calls))
        self.assertEqual(t["output_tokens"], sum(c.output for c in self.calls))
        self.assertEqual(t["cache_read_tokens"], sum(c.cache_read for c in self.calls))
        self.assertEqual(t["cache_write_tokens"], sum(c.cw5 + c.cw1h for c in self.calls))
        self.assertEqual(t["cache_write_1h_tokens"], sum(c.cw1h for c in self.calls))
        self.assertEqual(t["calls"], len(self.calls))
        self.assertEqual(t["unpriced_calls"], 1)
        self.assertAlmostEqual(t["usd"], sum(c.usd or 0 for c in self.calls), places=6)

    def test_rows_add_up_to_totals_in_every_period(self):
        for cmd in ("daily", "weekly", "monthly", "session", "blocks"):
            d = js(self.h.root, [cmd] + WEEK)
            self.assertEqual(d["schema"], "usagectl.%s/2" % cmd)
            for k in CLASSES + ("calls",):
                self.assertEqual(sum(r[k] for r in d["rows"]), d["totals"][k], (cmd, k))
            self.assertAlmostEqual(sum(r["usd"] for r in d["rows"]), d["totals"]["usd"], places=5)

    def test_period_keys(self):
        self.assertEqual([r["date"] for r in js(self.h.root, ["daily"] + WEEK)["rows"]],
                         ["2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"])
        self.assertEqual([r["week_start"] for r in js(self.h.root, ["weekly"] + WEEK)["rows"]],
                         ["2026-11-23", "2026-11-30"])
        self.assertEqual([r["month"] for r in js(self.h.root, ["monthly"] + WEEK)["rows"]], ["2026-11", "2026-12"])

    def test_session_rows(self):
        d = js(self.h.root, ["session"] + WEEK)
        by_id = dict((r["session_id"], r) for r in d["rows"])
        self.assertEqual(by_id["home-1"]["origin"], "orca/bot")
        self.assertEqual(by_id["home-1"]["project"], "alice")
        self.assertEqual(by_id["work-1"]["project"], "widget")
        self.assertEqual(by_id["work-1"]["calls"], 3)            # main chat and its subagent
        self.assertEqual(by_id["thr-x"]["harness"], "codex")
        usd = [r["usd"] for r in d["rows"]]
        self.assertEqual(usd, sorted(usd, reverse=True))      # most expensive first

    def test_order_desc_reverses(self):
        asc = [r["date"] for r in js(self.h.root, ["daily"] + WEEK)["rows"]]
        desc = [r["date"] for r in js(self.h.root, ["daily", "--order", "desc"] + WEEK)["rows"]]
        self.assertEqual(desc, asc[::-1])

    def test_breakdown_children_add_up(self):
        for by in (["harness"], ["model"], ["origin"], ["project"], ["cause"], ["harness,model"],
                   ["harness", "--by", "origin"]):
            d = js(self.h.root, ["daily", "--by"] + by + WEEK)
            dims = d["by"]
            self.assertEqual(len(dims), 2 if len(by) > 1 or "," in by[0] else 1)
            for r in d["rows"]:
                for k in CLASSES:
                    self.assertEqual(sum(b[k] for b in r["breakdown"]), r[k], (by, k))
                self.assertAlmostEqual(sum(b["usd"] for b in r["breakdown"]), r["usd"], places=6)
                for b in r["breakdown"]:
                    self.assertTrue(all(dim in b for dim in dims))

    def test_by_cause_puts_each_token_class_in_its_causes(self):
        d = js(self.h.root, ["daily", "--by", "cause"] + WEEK)
        for r in d["rows"]:
            for b in r["breakdown"]:
                if b["cause"] == "context_reread":
                    self.assertEqual(b["total_tokens"], b["cache_read_tokens"])
                if b["cause"] in ("idle_rebuild", "session_start", "cache_bust", "context_growth"):
                    self.assertEqual(b["total_tokens"], b["cache_write_tokens"])
                if b["cause"] == "output":
                    self.assertEqual(b["total_tokens"], b["output_tokens"])

    def test_csv(self):
        rows = rows_csv(self.h.root, ["daily"] + WEEK)
        self.assertEqual(list(rows[0])[:2], ["date", "input_tokens"])
        self.assertEqual(len(rows), 6)
        d = js(self.h.root, ["daily"] + WEEK)
        self.assertEqual(sum(int(r["total_tokens"]) for r in rows), d["totals"]["total_tokens"])
        rows = rows_csv(self.h.root, ["session", "--by", "model"] + WEEK)
        self.assertIn("session_id", rows[0])
        self.assertIn("model", rows[0])

    def test_filters(self):
        d = js(self.h.root, ["daily", "--harness", "codex,pi"] + WEEK)
        self.assertEqual(set(h for r in d["rows"] for h in r["harnesses"]), {"codex", "pi"})
        d = js(self.h.root, ["session", "--project", "widget"] + WEEK)
        self.assertEqual(set(r["project"] for r in d["rows"]), {"widget"})
        self.assertEqual(set(r["session_id"] for r in d["rows"]), {"work-1", "thr-x", "cond-1"})
        d = js(self.h.root, ["session", "--project", "WIDGET,tool"] + WEEK)
        self.assertEqual(set(r["project"] for r in d["rows"]), {"widget", "tool"})
        rc, out, err = render(self.h.root, ["daily", "--project", "nope"] + WEEK)
        self.assertEqual((rc, out), (0, "No model calls between 2026-11-28 and 2026-12-04 in project nope\n"))

    def test_compact_has_fewer_columns(self):
        out = render(self.h.root, ["daily", "--compact"] + WEEK)[1]
        head = cells(out)[0]
        self.assertNotIn("Cache w", head)
        self.assertIn("Input", head)
        self.assertNotIn("█", out)                                            # no bars either

    def test_date_formats_and_days(self):
        a = js(self.h.root, ["daily", "--since", "20261128", "--until", "20261204"])
        b = js(self.h.root, ["daily"] + WEEK)
        self.assertEqual(a["rows"], b["rows"])
        c = js(self.h.root, ["daily", "--since", "2026-11-28", "--days", "3"])
        self.assertEqual(c["window"]["to"], "2026-11-30")
        self.assertEqual(exit_code(self.h.root, ["daily", "--since", "2026-13-01"]), 2)

    def test_default_windows(self):
        now = epoch("2026-12-05", 9)
        self.assertEqual(js(self.h.root, ["daily"], now)["window"]["from"], "2026-11-29")
        self.assertEqual(js(self.h.root, ["weekly"], now)["window"]["from"], "2026-11-09")    # Monday, 4 weeks
        self.assertEqual(js(self.h.root, ["monthly"], now)["window"]["from"], "2026-10-01")   # 3 months
        self.assertEqual(js(self.h.root, ["prs"], now)["window"]["from"], "2026-11-06")


class TimeZoneTest(unittest.TestCase):
    def test_tz_moves_calls_between_days_and_is_restored(self):
        h = Home()
        try:
            f = h.cc_file()
            # 00:30 in Paris on Dec 1 is 23:30 UTC on Nov 30.
            h.write_lines(f, [Home.cc_assistant(iso("2026-12-01", 0, 30), "m1", out=1000)])
            paris = js(h.root, ["daily", "--since", "2026-11-30", "--until", "2026-12-01"])
            utc = js(h.root, ["daily", "--since", "2026-11-30", "--until", "2026-12-01", "--tz", "UTC"])
            self.assertEqual([r["date"] for r in paris["rows"]], ["2026-12-01"])
            self.assertEqual([r["date"] for r in utc["rows"]], ["2026-11-30"])
            self.assertEqual(utc["window"]["tz"], "UTC")
            self.assertEqual(os.environ["TZ"], "Europe/Paris")
            self.assertEqual(time.strftime("%Z", time.localtime(epoch("2026-12-01"))), "CET")
            self.assertEqual(exit_code(h.root, ["daily", "--tz", "Mars/Olympus"]), 2)
        finally:
            h.cleanup()


class BlocksTest(unittest.TestCase):
    def test_five_hour_windows_and_active_block(self):
        h = Home()
        try:
            f = h.cc_file()
            recs = [Home.cc_assistant(iso("2026-12-04", 9, 40), "a", out=1000),
                    Home.cc_assistant(iso("2026-12-04", 13, 50), "b", out=1000),      # same block (start 09:00)
                    Home.cc_assistant(iso("2026-12-04", 14, 10), "c", out=1000),      # > 5 h after 09:00: new block
                    Home.cc_assistant(iso("2026-12-05", 8, 5), "d", out=1000)]        # long gap: new block
            h.write_lines(f, recs)
            d = js(h.root, ["blocks", "--since", "2026-12-04", "--until", "2026-12-05"], now=epoch("2026-12-05", 9))
            self.assertEqual([r["calls"] for r in d["rows"]], [2, 1, 1])
            self.assertEqual([r["start"][11:16] for r in d["rows"]], ["09:00", "14:00", "08:00"])
            self.assertEqual([r["active"] for r in d["rows"]], [False, False, True])
            out = render(h.root, ["blocks", "--since", "2026-12-04", "--until", "2026-12-05"],
                         now=epoch("2026-12-05", 9))[1]
            self.assertIn("Dec 05 08:00 (4h00 left)", out)
        finally:
            h.cleanup()


class DstTest(unittest.TestCase):
    def test_days_follow_local_time_across_dst_change(self):
        h = Home()
        try:
            f = h.cc_file()
            days = ["2026-10-22", "2026-10-23", "2026-10-24", "2026-10-25", "2026-10-26", "2026-10-27", "2026-10-28"]
            recs = []
            for i, d in enumerate(days):
                recs.append(Home.cc_assistant(iso(d, 0, 30), "a" + d, out=1000000 * (i + 1)))
                recs.append(Home.cc_assistant(iso(d, 23, 30), "b" + d, out=1000000 * (i + 1)))
            h.write_lines(f, recs)
            d = js(h.root, ["daily", "--since", days[0], "--until", days[-1]])
            self.assertEqual([x["date"] for x in d["rows"]], days)
            self.assertEqual([round(x["usd"]) for x in d["rows"]], [40 * (i + 1) for i in range(7)])
        finally:
            h.cleanup()


class SessionTopTest(unittest.TestCase):
    """`session` lists the 20 most expensive sessions; --all lists every one."""

    @classmethod
    def setUpClass(cls):
        pin_tz()
        cls.h = Home()
        for i in range(25):     # session i costs more as i grows; 5 cheapest fall off the list
            sid = "s%02d" % i
            path = cls.h.cc_file(project="-Users-tester-proj%02d" % i, session=sid)
            cls.h.write_lines(path, [Home.cc_assistant(iso("2026-12-02", 10, i), "m%02d" % i, out=1000 * (i + 1),
                                                       session=sid, cwd="/Users/tester/proj%02d" % i)])

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def names(self, out):
        return [c[0].split()[2] for c in cells(out) if c[0].startswith("Dec 02 ")]

    def test_top_20_by_cost_with_a_footer(self):
        rc, out, err = render(self.h.root, ["session"] + WEEK)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.names(out), ["proj%02d" % i for i in range(24, 4, -1)])
        rest = sum(js(self.h.root, ["session"] + WEEK)["rows"][k]["usd"] for k in range(20, 25))
        lines = out.splitlines()
        more = [l for l in lines if l.startswith("… 5 more sessions")][0]
        self.assertIn("($%.2f)" % rest, more)
        self.assertIn("--all", more)
        self.assertEqual(lines[lines.index(more) - 1][0], "└")                # just below the table
        total = [c for c in cells(out) if c[0] == "Total"][0]
        self.assertEqual(total[6], "%.2f" % js(self.h.root, ["session"] + WEEK)["totals"]["usd"])   # counts all 25

    def test_order_asc_keeps_the_top_20(self):
        rc, out, _ = render(self.h.root, ["session", "--order", "asc"] + WEEK)
        self.assertEqual(self.names(out), ["proj%02d" % i for i in range(5, 25)])

    def test_all_and_json_list_every_session(self):
        rc, out, _ = render(self.h.root, ["session", "--all"] + WEEK)
        self.assertEqual(len(self.names(out)), 25)
        self.assertNotIn("more sessions", out)
        self.assertEqual(len(js(self.h.root, ["session"] + WEEK)["rows"]), 25)

    def test_names_use_a_wide_terminal(self):
        h = Home()
        try:
            path = h.cc_file(project="-Users-tester-dependency-audit-service", session="x")
            h.write_lines(path, [Home.cc_assistant(iso("2026-12-02"), "m1", out=10, session="x",
                                                   cwd="/Users/tester/dependency-audit-service")])
            narrow = render(h.root, ["session"] + WEEK)[1]
            wide = render(h.root, ["session"] + WEEK, env={"COLUMNS": "100"},
                          out=type("Tty", (io.StringIO,), {"isatty": lambda self: True})())[1]
            # 80 columns: the cache columns go before the name is cut
            self.assertIn("Dec 02 dependency-audit-service ", narrow)
            self.assertNotIn("Cache w", narrow)
            self.assertIn("Dec 02 dependency-audit-service ", wide)
            self.assertIn("Cache w", wide)
            self.assertIn("Claude", wide)                                      # harness column kept
        finally:
            h.cleanup()


class HeaderRangeTest(unittest.TestCase):
    """The header names the dates the rows cover, not the empty start of the window."""

    @classmethod
    def setUpClass(cls):
        pin_tz()
        cls.h = Home()
        path = cls.h.cc_file()
        cls.h.write_lines(path, [Home.cc_assistant(iso(day), "m-" + day, out=500)
                                 for day in ("2026-11-18", "2026-11-25", "2026-12-03")])

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def header(self, argv):
        rc, out, err = render(self.h.root, argv)
        self.assertEqual(rc, 0, err)
        return out.splitlines()[0]

    def test_weekly_starts_at_the_first_week_shown(self):
        # default window: 4 weeks from Mon Nov 16 (today is Dec 5); first row is the week of Nov 16
        self.assertIn("Nov 16 – Dec 5", self.header(["weekly"]))
        self.assertIn("Nov 23 – Dec 5", self.header(["weekly", "--since", "2026-11-20"]))   # no call Nov 20 – 22

    def test_monthly_starts_at_the_first_month_shown(self):
        # default window: Oct 1 – Dec 5, but October has no calls
        self.assertIn("Nov 1 – Dec 5", self.header(["monthly"]))

    def test_daily_ends_at_the_last_day_shown(self):
        self.assertIn("Nov 18 – 25", self.header(["daily", "--since", "2026-11-10", "--until", "2026-11-30"]))

    def test_json_window_is_still_the_window_asked(self):
        d = js(self.h.root, ["monthly"])
        self.assertEqual(d["window"]["from"], "2026-10-01")


if __name__ == "__main__":
    unittest.main()
