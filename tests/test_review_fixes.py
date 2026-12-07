"""Regression tests: block boundaries across the
window start, block sequences per harness, default windows with only
--until, compare rows at $0 in both windows, CSV headers on empty results,
control characters in JSON, and --tz checks."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import Home, cells, build_sample, epoch, iso, pin_tz, render  # noqa: E402

from usagectl import cli  # noqa: E402


def setUpModule():
    pin_tz()


def js(home, argv, now=None):
    rc, out, err = render(home, argv + ["--json"], now=now)
    assert rc == 0, err
    return json.loads(out)


def exit_code(home, argv):
    with mock.patch("sys.stderr", new=io.StringIO()):
        try:
            return render(home, argv)[0]
        except SystemExit as e:
            return e.code


class Case(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()


class BlockStartTest(Case):
    def test_block_started_before_the_window_keeps_its_start(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-12-03", 22, 10), "a", out=1000),
                               Home.cc_assistant(iso("2026-12-04", 1, 0), "b", out=1000)])
        d = js(self.h.root, ["blocks", "--since", "2026-12-04", "--until", "2026-12-04"],
               now=epoch("2026-12-04", 1, 30))
        self.assertEqual(len(d["rows"]), 1)
        r = d["rows"][0]
        self.assertTrue(r["start"].startswith("2026-12-03T22:00"), r["start"])
        self.assertEqual(r["calls"], 1)                     # only the in-window call is counted
        self.assertTrue(r["active"])
        out = render(self.h.root, ["blocks", "--since", "2026-12-04", "--until", "2026-12-04"],
                     now=epoch("2026-12-04", 1, 30))[1]
        self.assertIn("(1h30 left)", out)


class BlockHarnessTest(Case):
    def test_each_harness_has_its_own_blocks(self):
        x = self.h.codex_file()
        self.h.write_lines(x, self.h.codex_lines(thread="thr-x", records=[(iso("2026-12-04", 6), "r1", 1000, 0, 0, 100, 0)]))
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-12-04", 8, 10), "a", out=1000)])
        d = js(self.h.root, ["blocks", "--since", "2026-12-04", "--until", "2026-12-04"], now=epoch("2026-12-04", 9))
        by = dict((r["harness"], r) for r in d["rows"])
        self.assertEqual(set(by), {"codex", "claude_code"})
        self.assertTrue(by["claude_code"]["start"].startswith("2026-12-04T08:00"))
        self.assertTrue(by["codex"]["start"].startswith("2026-12-04T06:00"))


class DefaultWindowWithUntilTest(Case):
    def test_weekly_and_monthly_keep_their_length_with_only_until(self):
        build_sample(self.h)
        self.assertEqual(js(self.h.root, ["monthly", "--until", "2026-12-04"])["window"]["from"], "2026-10-01")
        self.assertEqual(js(self.h.root, ["weekly", "--until", "2026-12-04"])["window"]["from"], "2026-11-09")
        self.assertEqual(js(self.h.root, ["daily", "--until", "2026-12-04"])["window"]["from"], "2026-11-28")


class CompareZeroTest(Case):
    def test_zero_in_both_windows_is_no_change_not_new(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-11-25", 9), "a", model="claude-mystery-9", out=100),
                               Home.cc_assistant(iso("2026-12-02", 9), "b", model="claude-mystery-9", out=100)])
        argv = ["compare", "--by", "model"]
        d = js(self.h.root, argv)
        row = d["rows"][0]
        self.assertEqual((row["before_usd"], row["after_usd"], row["change"]), (0.0, 0.0, 0.0))
        out = render(self.h.root, argv)[1]
        line = " ".join([c for c in cells(out) if c[0] == "claude-mystery-9"][0])
        self.assertNotIn("new", line)


class EmptyCsvTest(Case):
    def test_empty_csv_still_has_its_header(self):
        build_sample(self.h)
        for cmd, first in (("daily", "date"), ("weekly", "week_start"), ("session", "session_id"),
                           ("blocks", "start"), ("causes", "cause"), ("compare", "cause"), ("prs", "pr")):
            rc, out, err = render(self.h.root, [cmd, "--csv", "--project", "nope", "--since", "2026-11-28",
                                                "--until", "2026-12-04"])
            self.assertEqual(rc, 0, err)
            lines = out.splitlines()
            self.assertEqual(len(lines), 1, (cmd, out))
            self.assertEqual(lines[0].split(",")[0], first, cmd)


class JsonControlCharactersTest(Case):
    def test_model_names_are_cleaned_in_json(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-12-04", 9), "a", model="x\x9b2J", out=100)])
        for cmd in ("daily", "session", "blocks", "causes"):
            rc, out, err = render(self.h.root, [cmd, "--json", "--since", "2026-12-04", "--until", "2026-12-04"])
            self.assertEqual(rc, 0, err)
            self.assertNotIn("\x9b", out, cmd)


class TzTest(Case):
    def test_zone_unknown_to_the_system_zone_files_is_refused(self):
        os.makedirs(self.h.path(".claude", "projects"))
        empty = tempfile.mkdtemp()
        try:
            with mock.patch.object(cli, "ZONE_DIRS", (empty,)):
                self.assertEqual(exit_code(self.h.root, ["daily", "--tz", "Europe/Paris"]), 2)
        finally:
            os.rmdir(empty)

    def test_no_tzset_is_a_clear_error(self):
        os.makedirs(self.h.path(".claude", "projects"))
        import time
        with mock.patch.object(time, "tzset", None, create=True):
            self.assertEqual(exit_code(self.h.root, ["daily", "--tz", "Europe/Paris"]), 2)


if __name__ == "__main__":
    unittest.main()


class BlockChainTest(Case):
    def test_nonstop_use_reads_back_until_a_gap_anchors_the_chain(self):
        from usagectl import traces, usage
        f = self.h.cc_file()
        start = epoch("2026-11-14", 0, 30)
        recs = [Home.cc_assistant(iso("2026-11-12", 9), "first", out=100)]   # then a long gap, then nonstop
        t = start
        i = 0
        while t < epoch("2026-12-04", 23):
            lt = __import__("time").localtime(t)
            day = "%04d-%02d-%02d" % lt[:3]
            recs.append(Home.cc_assistant(iso(day, lt.tm_hour, lt.tm_min), "m%d" % i, out=100))
            t += 2 * 3600 + 25 * 60
            i += 1
        self.h.write_lines(f, recs)
        L = traces.load(self.h.root, epoch("2026-11-01", 0), epoch("2026-12-05", 0))
        truth, info = usage.blocks(L.calls, epoch("2026-12-05", 9))
        want = sorted(set(truth[id(c)][0] for c in L.calls if epoch("2026-12-04", 0) <= c.ts < epoch("2026-12-05", 0)))
        d = js(self.h.root, ["blocks", "--since", "2026-12-04", "--until", "2026-12-04"], now=epoch("2026-12-05", 9))
        got = [r["start"] for r in d["rows"]]
        import time as _t
        self.assertEqual(got, [_t.strftime("%Y-%m-%dT%H:%M:%S%z", _t.localtime(s)) for s in want])


class BlocksLiveWindowTest(Case):
    def test_call_written_after_startup_now_still_marks_block_active(self):
        # Simulates a live agent writing a call a few seconds after `now` was captured.
        f = self.h.cc_file()
        self.h.write_lines(f, [
            Home.cc_assistant(iso("2026-12-05", 8, 5), "a", out=1000),
            Home.cc_assistant(iso("2026-12-05", 9, 0, 15), "b", out=1000),
        ])
        d = js(self.h.root, ["blocks", "--since", "2026-12-05", "--until", "2026-12-05"],
               now=epoch("2026-12-05", 9, 0, 0))
        self.assertEqual(len(d["rows"]), 1)
        self.assertTrue(d["rows"][0]["active"])
        out = render(self.h.root, ["blocks", "--since", "2026-12-05", "--until", "2026-12-05"],
                     now=epoch("2026-12-05", 9, 0, 0))[1]
        self.assertIn("Dec 05 08:00 (4h00 left)", out)


class PrFormattingAndCoordTest(Case):
    def test_long_repo_name_preserves_pr_number(self):
        f = self.h.cc_file(project="-p", session="s1")
        cwd = "/Users/tester/orca/workspaces/very-long-organization-platform-repo/ws"
        self.h.write_lines(f, [
            Home.cc_assistant(iso("2026-12-01", 10), "m1", out=100000, session="s1", cwd=cwd, branch="feat/x"),
            Home.cc_prlink(iso("2026-12-01", 10, 5), repo="org/very-long-organization-platform-repo", number=1072, session="s1"),
        ])
        rc, out, err = render(self.h.root, ["prs", "--since", "2026-11-28", "--until", "2026-12-04"],
                              env={"COLUMNS": "80"})
        self.assertEqual(rc, 0, err)
        self.assertIn("#1072", out)
        for line in out.splitlines():
            self.assertLessEqual(len(line), 80, line)

    def test_ambiguous_long_repo_preserves_numbers(self):
        from usagectl import attribution, reports
        key = attribution.AmbiguousPR([("very-long-platform-repo", 1074), ("very-long-platform-repo", 1081)])
        fitted = reports._fit_pr_name(key, 24)
        self.assertLessEqual(len(fitted), 24)
        self.assertIn("#1074", fitted)
        self.assertIn("#1081", fitted)

    def test_long_idle_bot_session_does_not_attribute_unrelated_days_to_pr(self):
        f = self.h.cc_file(project="-bot", session="bot-s1")
        cwd = "/Users/tester/.orca/bots/alice"
        self.h.write_lines(f, [
            # Day 1: unrelated chat
            Home.cc_assistant(iso("2026-12-01", 10), "m1", out=1000000, session="bot-s1", cwd=cwd, branch="HEAD"),
            # Day 3 (>4h gap): linked PR #99
            Home.cc_assistant(iso("2026-12-03", 10), "m2", out=100000, session="bot-s1", cwd=cwd, branch="HEAD"),
            Home.cc_prlink(iso("2026-12-03", 10, 5), repo="acme/repo", number=99, session="bot-s1"),
        ])
        d = js(self.h.root, ["prs", "--since", "2026-11-28", "--until", "2026-12-04"])
        self.assertEqual(len(d["prs"]), 1)
        self.assertAlmostEqual(d["prs"][0]["coordination_usd"], 2.0, places=5)
        self.assertAlmostEqual(d["no_pr_usd"], 20.0, places=5)

    def test_prs_stats_by_origin_hides_zero_pr_breakdown_rows_in_text(self):
        # PR built in week 1, merged/last-call in week 2: week 1 has linked spend for orca/worker
        # but 0 PRs; text output should not display a confusing `0 PRs / $0.00 / 100% PR share` row.
        worker = "/Users/tester/orca/workspaces/repo/a"
        f = self.h.cc_file(project="-w-a", session="wa")
        self.h.write_lines(f, [
            Home.cc_assistant(iso("2026-11-17", 10), "a1", out=4000, session="wa", cwd=worker, branch="feat/a"),
            Home.cc_prlink(iso("2026-11-17", 11), repo="acme/repo", number=1, session="wa"),
            Home.cc_assistant(iso("2026-11-24", 10), "a2", out=1000, session="wa", cwd=worker, branch="feat/a"),
        ])
        rc, out, err = render(self.h.root, ["prs", "--stats", "--by", "origin", "--since", "2026-11-16", "--until", "2026-11-29"])
        self.assertEqual(rc, 0, err)
        # Only one sub-row (in week 2026-11-23 where the PR lands), none with 0 PRs.
        sub_rows = [c for c in cells(out) if c[0].startswith("└─")]
        self.assertEqual(len(sub_rows), 1)
        self.assertEqual(sub_rows[0][1], "1")


class FooterAndVerboseTest(Case):
    def test_default_footer_concise_and_verbose_shows_diagnostics(self):
        build_sample(self.h)
        rc, plain, err = render(self.h.root, ["daily", "--since", "2026-11-28", "--until", "2026-12-04"])
        self.assertEqual(rc, 0, err)
        self.assertNotIn("Data:", plain)
        self.assertIn("Prices: list prices of", plain)
        self.assertIn("unpriced", plain)
        rc, verb, err = render(self.h.root, ["daily", "--verbose", "--since", "2026-11-28", "--until", "2026-12-04"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Data: 10 files", verb)
        self.assertIn("Prices: list prices of", verb)
        # JSON always retains the full quality block even without --verbose.
        d = js(self.h.root, ["daily", "--since", "2026-11-28", "--until", "2026-12-04"])
        self.assertEqual(d["quality"]["files"], 10)


class QuickHelpTest(unittest.TestCase):
    def test_no_arg_help_is_short_and_dash_help_is_full(self):
        out = io.StringIO()
        rc = cli.main([], out=out, err=io.StringIO(), env={})
        self.assertEqual(rc, 0)
        short = out.getvalue()
        self.assertLess(len(short.splitlines()), 30)
        self.assertIn("usagectl --help", short)
        self.assertNotIn("CLAUDE_CONFIG_DIR", short)

        full = cli.build_parser().format_help()
        self.assertIn("CLAUDE_CONFIG_DIR", full)
        self.assertIn("ROO_CODE_DATA_DIR", full)
        self.assertGreater(len(full.splitlines()), len(short.splitlines()))


class ParseCacheTest(Case):
    def test_hit_miss_invalidation_corrupt_and_no_cache(self):
        from usagectl import cache, traces
        f = self.h.cc_file(session="s1")
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-12-01", 10), "m1", out=1000, session="s1")])
        cache_dir = tempfile.mkdtemp(prefix="usagectl-cache-")
        try:
            env = {"XDG_CACHE_HOME": cache_dir}
            c1 = cache.ParseCache(env=env)
            L1 = traces.load(self.h.root, epoch("2026-11-28", 0), epoch("2026-12-05", 0), cache=c1)
            c1.close()
            self.assertEqual((c1.hits, c1.misses), (0, 1))
            self.assertEqual(len(L1.window_calls), 1)
            # Cache lives in cache_dir, never inside the trace home dir.
            self.assertTrue(os.path.isfile(cache.cache_path(env)))
            self.assertFalse(os.path.exists(os.path.join(self.h.root, ".cache")))
            # Second load hits the cache and produces identical totals.
            c2 = cache.ParseCache(env=env)
            L2 = traces.load(self.h.root, epoch("2026-11-28", 0), epoch("2026-12-05", 0), cache=c2)
            c2.close()
            self.assertEqual((c2.hits, c2.misses), (1, 0))
            self.assertEqual(L2.window_calls[0].output, 1000)
            self.assertEqual(L2.quality.files_read, L1.quality.files_read)
            # Appending to the file invalidates the entry (mtime/size change).
            self.h.write_lines(f, [Home.cc_assistant(iso("2026-12-01", 10, 5), "m2", out=2000, session="s1")])
            c3 = cache.ParseCache(env=env)
            L3 = traces.load(self.h.root, epoch("2026-11-28", 0), epoch("2026-12-05", 0), cache=c3)
            c3.close()
            self.assertEqual((c3.hits, c3.misses), (0, 1))
            self.assertEqual(sum(c.output for c in L3.window_calls), 3000)
            # Corrupt cache file falls back silently without crashing.
            with open(cache.cache_path(env), "wb") as fh:
                fh.write(b"not a sqlite database at all")
            rc, out, err = render(self.h.root, ["daily", "--json", "--since", "2026-11-28", "--until", "2026-12-04"],
                                  env=env)
            self.assertEqual(rc, 0, err)
            self.assertEqual(json.loads(out)["totals"]["output_tokens"], 3000)
            # --no-cache bypasses cache without creating/updating it.
            no_cache_dir = tempfile.mkdtemp(prefix="usagectl-nocache-")
            try:
                rc, out, err = render(self.h.root, ["daily", "--no-cache", "--json", "--since", "2026-11-28",
                                                    "--until", "2026-12-04"],
                                      env={"XDG_CACHE_HOME": no_cache_dir})
                self.assertEqual(rc, 0, err)
                self.assertFalse(os.path.exists(cache.cache_path({"XDG_CACHE_HOME": no_cache_dir})))
            finally:
                import shutil
                shutil.rmtree(no_cache_dir, ignore_errors=True)
        finally:
            import shutil
            shutil.rmtree(cache_dir, ignore_errors=True)


class SessionDisambiguateTest(Case):
    def test_duplicate_session_names_same_day_get_short_id(self):
        for sid, out_tok in (("aaaa1111", 10000), ("bbbb2222", 20000)):
            f = self.h.cc_file(project="-p", session=sid)
            self.h.write_lines(f, [Home.cc_assistant(iso("2026-12-02", 10), "m-" + sid, out=out_tok,
                                                     session=sid, cwd="/Users/tester/code/myproj")])
        rc, out, err = render(self.h.root, ["session", "--since", "2026-11-28", "--until", "2026-12-04"])
        self.assertEqual(rc, 0, err)
        self.assertIn("Dec 02 myproj (aaaa11)", out)
        self.assertIn("Dec 02 myproj (bbbb22)", out)
