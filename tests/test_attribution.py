import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import SECRET, Home, iso, pin_tz  # noqa: E402

from usagectl import attribution as A  # noqa: E402
from usagectl import traces  # noqa: E402

DAY = "2026-12-01"
M = 1e6


def setUpModule():
    pin_tz()


def run(home, since="2026-11-28", until="2026-12-05", orca_db=None):
    L = traces.load(home.root, traces.local_midnight(since), traces.local_midnight(until))
    return A.attribute(L, A.Origins(home.root, orca_db=orca_db))


def cause(b, cid):
    return b.by_cause()[cid]


class CauseTest(unittest.TestCase):
    """One fixture per bucket, exact $ (Opus 5.5: in 4, out 20, read 0.2,
    write 5 min 5, write 1 h 8 per 1M tokens)."""

    def setUp(self):
        self.h = Home()
        self.f = self.h.cc_file()

    def tearDown(self):
        self.h.cleanup()

    def write(self, recs):
        self.h.write_lines(self.f, recs)

    def test_session_start(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", cw1h=1000000)])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "session_start"), 8.0, places=9)

    def test_idle_rebuild_after_1h(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", cw1h=100000),
                    Home.cc_assistant(iso(DAY, 11, 30), "m2", cr=0, cw1h=1000000)])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "idle_rebuild"), 8.0, places=9)
        self.assertAlmostEqual(cause(b, "session_start"), 0.8, places=9)

    def test_gap_under_ttl_with_warm_cache_is_growth(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", cw1h=100000),
                    Home.cc_assistant(iso(DAY, 10, 50), "m2", cr=100000, cw1h=1000000)])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "context_growth"), 8.0, places=9)
        self.assertAlmostEqual(cause(b, "context_reread"), 0.02, places=9)

    def test_5m_ttl_subagent_idle(self):
        f = self.h.cc_file(sub="subagent")
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY, 10), "s1", cw5=100000, ttl="5m", sidechain=True),
                               Home.cc_assistant(iso(DAY, 10, 6), "s2", cw5=1000000, ttl="5m", sidechain=True)])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "idle_rebuild"), 5.0, places=9)
        self.assertEqual(b.group(lambda p: p.detail, b.filter(lambda p: p.cause == "idle_rebuild")), {"5m": 5.0})

    def test_bust_by_model_switch(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", cw1h=100000),
                    Home.cc_assistant(iso(DAY, 10, 1), "m2", model="claude-sonnet-5-5", cw1h=1000000)])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "cache_bust"), 4.0, places=9)   # Sonnet 5.5 1 h write $4
        self.assertEqual(list(b.group(lambda p: p.detail, b.filter(lambda p: p.cause == "cache_bust"))),
                         ["model switch"])

    def test_bust_by_tool_change(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", cw1h=100000),
                    Home.cc_tools_delta(iso(DAY, 10, 0, 30)),
                    Home.cc_assistant(iso(DAY, 10, 1), "m2", cr=1000, cw1h=1000000)])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "cache_bust"), 8.0, places=9)
        self.assertEqual(list(b.group(lambda p: p.detail, b.filter(lambda p: p.cause == "cache_bust"))),
                         ["tool list changed"])

    def test_bust_after_compaction_says_so(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", cr=150000, cw1h=1000),
                    {"type": "system", "subtype": "compact_boundary", "timestamp": iso(DAY, 10, 0, 30),
                     "sessionId": "sess-1", "content": "Conversation compacted"},
                    Home.cc_assistant(iso(DAY, 10, 1), "m2", cr=20000, cw1h=1000000)])
        b = run(self.h)
        self.assertEqual(list(b.group(lambda p: p.detail, b.filter(lambda p: p.cause == "cache_bust"))),
                         ["compaction"])

    def test_output_by_effort_and_uncached_input(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", inp=1000000, out=1000000, effort="xhigh")])
        b = run(self.h)
        self.assertAlmostEqual(cause(b, "output"), 20.0, places=9)
        self.assertAlmostEqual(cause(b, "uncached_input"), 4.0, places=9)
        self.assertEqual(b.group(lambda p: p.detail, b.filter(lambda p: p.cause == "output")), {"xhigh": 20.0})

    def test_openai_cache_miss_bucket(self):
        f = self.h.codex_file()
        self.h.write_lines(f, self.h.codex_lines(records=[(iso(DAY), "resp_1", 2000000, 1000000, 500000, 0, 0)]))
        b = run(self.h)
        # gpt-6.1-sol: in 2, read 0.1, write 2.5; cache writes are cache misses for OpenAI-style providers
        self.assertAlmostEqual(cause(b, "uncached_input"), 0.5 * 2 + 0.5 * 2.5, places=9)
        self.assertAlmostEqual(cause(b, "context_reread"), 0.1, places=9)
        for cid in ("session_start", "idle_rebuild", "cache_bust", "context_growth"):
            self.assertEqual(cause(b, cid), 0.0)

    def test_lookback_first_in_window_call_is_not_a_start(self):
        self.write([Home.cc_assistant(iso("2026-11-27", 23, 50), "pre", cw1h=100000),
                    Home.cc_assistant(iso("2026-11-28", 0, 10), "in", cr=100000, cw1h=1000000)])
        b = run(self.h)
        self.assertEqual(cause(b, "session_start"), 0.0)
        self.assertAlmostEqual(cause(b, "context_growth"), 8.0, places=9)
        self.assertAlmostEqual(b.total, 8.0 + 0.02, places=9)   # the pre-window call is never counted

    def test_unpriced_calls_are_not_in_any_bucket(self):
        self.write([Home.cc_assistant(iso(DAY, 10), "m1", model="claude-mystery-9", out=1000)])
        b = run(self.h)
        self.assertEqual(b.total, 0.0)
        self.assertEqual(sum(b.by_cause().values()), 0.0)


class PartitionPropertyTest(unittest.TestCase):
    def test_buckets_sum_to_total_for_every_harness(self):
        rnd = random.Random(7)
        h = Home()
        try:
            for s in range(4):
                f = h.cc_file(session="s%d" % s, sub=("subagent" if s == 3 else None))
                recs = []
                for i in range(40):
                    hh, mm = 8 + i // 6, (i * 7) % 60
                    recs.append(Home.cc_assistant(
                        iso(rnd.choice(["2026-11-27", DAY, "2026-12-02"]), hh, mm), "m%d-%d" % (s, i),
                        model=rnd.choice(["claude-opus-5-5", "claude-haiku-5-5", "claude-sonnet-5-5", "zzz"]),
                        inp=rnd.randint(0, 5000), out=rnd.randint(0, 9000), cr=rnd.randint(0, 300000),
                        cw5=rnd.randint(0, 50000), cw1h=rnd.randint(0, 50000),
                        effort=rnd.choice(["low", "high", None]), session="s%d" % s))
                h.write_lines(f, recs)
            cf = h.codex_file()
            h.write_lines(cf, h.codex_lines(records=[(iso(DAY, 9, i), "r%d" % i, rnd.randint(100, 9000),
                                                      50, 20, rnd.randint(1, 900), 3) for i in range(20)]))
            b = run(h)
            self.assertGreater(b.total, 0)
            self.assertAlmostEqual(sum(b.by_cause().values()), b.total, places=9)
            self.assertAlmostEqual(sum(c.usd for c in b.calls if c.usd), b.total, places=9)
            self.assertEqual(set(c.harness for c in b.calls), {"claude_code", "codex"})
        finally:
            h.cleanup()


class OriginTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def tag(self, cwd, session="x", kind="main", originator=None, entrypoint=None, orca=None, harness="claude_code"):
        c = traces.Call(harness, "m", 0.0, "claude-opus-5-5", cwd=cwd, session_id=session, kind=kind,
                        originator=originator, entrypoint=entrypoint)
        return A.Origins(self.h.root, orca_db=orca if orca is not None else "").tag(c)

    def test_path_rules(self):
        self.assertEqual(self.tag("/Users/tester/conductor/workspaces/repo/paris")[0], "conductor")
        self.assertEqual(self.tag("/Users/tester/.openhands/agent-canvas/workspaces/automation-runs/r1")[0],
                         "openhands/automation")
        self.assertEqual(self.tag("/Users/tester/.openhands/agent-canvas/x")[0], "openhands")
        self.assertEqual(self.tag("/Users/tester/code/thing", kind="workflow"), ("workflow", "thing"))
        self.assertEqual(self.tag("/Users/tester/code/thing", kind="subagent")[0], "subagent")
        self.assertEqual(self.tag("/Users/tester/code/thing", originator="codex_exec")[0], "codex/exec")
        self.assertEqual(self.tag("/Users/tester/code/thing", originator="Codex Desktop")[0], "codex/app")
        self.assertEqual(self.tag("/Users/tester/code/thing", originator="vscode-agent-host",
                                  harness="copilot")[0], "copilot/vscode")
        self.assertEqual(self.tag("/Users/tester/conductor/workspaces/repo/paris", originator="vscode-agent-host",
                                  harness="copilot")[0], "conductor")
        self.assertEqual(self.tag("/Users/tester/code/thing"), ("terminal", "thing"))
        self.assertEqual(self.tag("/opt/weird/place")[0], "terminal")
        self.assertEqual(self.tag(None)[0], "terminal")

    def test_subagents_of_other_harnesses_are_not_claude_code_subagents(self):
        self.assertEqual(self.tag("/Users/tester/code/thing", kind="subagent", originator="codex_exec",
                                  harness="codex")[0], "codex/exec")
        self.assertEqual(self.tag("/Users/tester/code/thing", kind="subagent", harness="opencode")[0], "terminal")

    def test_orca_fallback_without_db_gives_three_origins(self):
        self.assertEqual(self.tag("/Users/tester/.orca/bots/alice/work"), ("orca/bot", "alice"))
        self.assertEqual(self.tag("/Users/tester/orca/workspaces/repo/ws"), ("orca/worker", "repo"))
        self.assertEqual(self.tag("/Users/tester/x", entrypoint="orca")[0], "orca/worker")
        lau = A.Origins(self.h.root, orca_db="")
        self.assertEqual(lau.orca_status, "missing")
        self.assertIsNone(lau.footer_note)            # no Orca session tagged yet
        lau.tag(traces.Call("claude_code", "m", 0.0, "claude-opus-5-5", cwd="/Users/tester/.orca/bots/alice"))
        self.assertIn("Orca automation runs not detected", lau.footer_note)

    def test_orca_db_run_names(self):
        db = self.h.orca_db([("native-run", "nightly sweep run 466"),
                             ("native-home", "Secret plans " + SECRET),
                             ("native-worker", "fix the bug")])
        bot = "/Users/tester/.orca/bots/alice"
        self.assertEqual(self.tag(bot, session="native-run", orca=db), ("orca/automation", "nightly sweep"))
        self.assertEqual(self.tag(bot, session="native-home", orca=db), ("orca/bot", "alice"))
        self.assertEqual(self.tag("/Users/tester/orca/workspaces/repo/ws", session="native-worker", orca=db),
                         ("orca/worker", "repo"))
        lau = A.Origins(self.h.root, orca_db=db)
        self.assertEqual(lau.orca_status, "ok")
        self.assertIsNone(lau.footer_note)
        # only automation names are ever kept
        self.assertEqual(set(v for v in lau.orca.values() if v), {"nightly sweep"})

    def test_default_orca_db_location_under_dir(self):
        self.h.orca_db([("native-run", "nightly run 3")])
        lau = A.Origins(self.h.root)
        self.assertEqual(lau.orca_status, "ok")

    def test_unreadable_orca_db_falls_back(self):
        d = self.h.path("bad.db")
        with open(d, "w") as fh:
            fh.write("this is not sqlite")
        lau = A.Origins(self.h.root, orca_db=d)
        self.assertEqual(lau.orca_status, "unreadable")
        lau.tag(traces.Call("claude_code", "m", 0.0, "claude-opus-5-5", cwd="/Users/tester/x", entrypoint="orca"))
        self.assertIn("unreadable", lau.footer_note)

    def test_changed_orca_schema_falls_back(self):
        import sqlite3
        p = self.h.path("new.db")
        con = sqlite3.connect(p)
        con.execute("create table agent_session_records (session_id text, other text)")
        con.commit()
        con.close()
        self.assertEqual(A.Origins(self.h.root, orca_db=p).orca_status, "unreadable")

    def test_locked_orca_db_falls_back(self):
        import sqlite3
        p = self.h.orca_db([("native-run", "nightly run 3")])
        con = sqlite3.connect(p, isolation_level=None)
        con.execute("pragma locking_mode=exclusive")
        con.execute("begin exclusive")
        try:
            lau = A.Origins(self.h.root, orca_db=p)
        finally:
            con.execute("rollback")
            con.close()
        self.assertIn(lau.orca_status, ("unreadable", "ok"))   # ok only if the platform ignores the lock


class OrcaFooterTest(unittest.TestCase):
    """The footer appears only when Orca sessions exist and its database can't be read."""
    NOTE = "Orca automation runs not detected"

    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def sessions(self, orca):
        f = self.h.cc_file(project="-p", session="s1")
        cwd = "/Users/tester/.orca/bots/alice" if orca else "/Users/tester/code/thing"
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY, 10), "m1", out=1000, session="s1", cwd=cwd,
                                                 entrypoint="orca" if orca else "cli")])

    def outputs(self, orca_db=None):
        import io
        import json
        from usagectl import cli
        texts, jsons = [], []
        for cmd in (["causes"], ["daily"], ["session"], ["prs"]):
            argv = cmd + ["--dir", self.h.root, "--since", "2026-11-28", "--until", "2026-12-04"]
            if orca_db is not None:
                argv += ["--orca-db", orca_db]
            for js in (False, True):
                out = io.StringIO()
                rc = cli.main(argv + (["--json"] if js else []), out=out, err=io.StringIO(), env={})
                self.assertEqual(rc, 0)
                (jsons if js else texts).append(out.getvalue())
        return texts, [json.loads(j) for j in jsons]

    def check(self, shown, status, orca_db=None):
        texts, docs = self.outputs(orca_db)
        for t in texts:
            (self.assertIn if shown else self.assertNotIn)(self.NOTE, t)
        for d in docs:
            self.assertEqual(d["orca_db"], status)    # --json always says it

    def test_no_orca_sessions_no_database_no_footer(self):
        self.sessions(orca=False)
        self.check(False, "missing")

    def test_orca_sessions_missing_database_footer(self):
        self.sessions(orca=True)
        self.check(True, "missing")

    def test_orca_sessions_unknown_schema_footer(self):
        import sqlite3
        self.sessions(orca=True)
        p = self.h.path("new.db")
        con = sqlite3.connect(p)
        con.execute("create table agent_session_records (session_id text, other text)")
        con.commit()
        con.close()
        self.check(True, "unreadable", orca_db=p)

    def test_orca_sessions_locked_database_footer(self):
        import sqlite3
        self.sessions(orca=True)
        p = self.h.orca_db([("other", "nightly run 3")])
        con = sqlite3.connect(p, isolation_level=None)
        con.execute("pragma locking_mode=exclusive")
        con.execute("begin exclusive")
        try:
            if A.Origins(self.h.root, orca_db=p).orca_status != "unreadable":
                self.skipTest("this platform ignores the exclusive lock")
            self.check(True, "unreadable", orca_db=p)
        finally:
            con.execute("rollback")
            con.close()

    def test_orca_sessions_readable_database_no_footer(self):
        self.sessions(orca=True)
        p = self.h.orca_db([("s1", "Alice home")])
        self.check(False, "ok", orca_db=p)


class OriginRulesTest(unittest.TestCase):
    def test_rules_only_name_known_origins(self):
        with open(os.path.join(traces.DATA, "orchestrators.json")) as fh:
            raw = json.load(fh)
        for r in raw["rules"]:
            self.assertTrue(r["origin"] in raw["origins"] or r.get("orca"), r)


class PrJoinTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def prs(self):
        b = run(self.h)
        return b, A.pr_costs(b, b.loaded.prlinks)

    def test_branch_match_and_coordination(self):
        repo = "/Users/tester/orca/workspaces/repo/ws1"
        w = self.h.cc_file(session="worker")
        self.h.write_lines(w, [Home.cc_assistant(iso(DAY, 10), "w1", out=1000000, session="worker", cwd=repo,
                                                 branch="feat/a"),
                               Home.cc_prlink(iso(DAY, 10, 5), number=7, session="worker")])
        o = self.h.cc_file(project="-orch", session="orch")
        self.h.write_lines(o, [Home.cc_assistant(iso(DAY, 11), "o1", out=500000, session="orch",
                                                 cwd="/Users/tester/orca/workspaces/repo/main", branch="main"),
                               Home.cc_prlink(iso(DAY, 11, 1), number=7, session="orch")])
        other = self.h.cc_file(project="-later", session="later")
        self.h.write_lines(other, [Home.cc_assistant(iso(DAY, 12), "l1", out=100000, session="later",
                                                     cwd="/Users/tester/orca/workspaces/repo/ws2", branch="feat/a")])
        b, rep = self.prs()
        self.assertEqual(len(rep.rows), 1)
        r = rep.rows[0]
        self.assertEqual(r.key, ("repo", 7))
        self.assertAlmostEqual(r.build, 20.0 + 2.0, places=9)
        self.assertAlmostEqual(r.coordination, 10.0, places=9)
        self.assertEqual(len(r.sessions), 3)
        self.assertAlmostEqual(rep.no_pr, 0.0, places=9)

    def test_main_without_link_is_no_pr(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY, 10), "m1", out=1000000, branch="main")])
        b, rep = self.prs()
        self.assertEqual(rep.rows, [])
        self.assertAlmostEqual(rep.no_pr, 20.0, places=9)

    def test_ambiguous_branch(self):
        repo = "/Users/tester/orca/workspaces/repo/ws1"
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY, 10), "m1", out=1000000, cwd=repo, branch="feat/b"),
                               Home.cc_prlink(iso(DAY, 10, 1), number=8),
                               Home.cc_assistant(iso(DAY, 10, 2), "m2", out=1000000, cwd=repo, branch="feat/b"),
                               Home.cc_prlink(iso(DAY, 10, 3), number=9)])
        b, rep = self.prs()
        self.assertEqual(len(rep.rows), 1)
        self.assertIsInstance(rep.rows[0].key, A.AmbiguousPR)
        self.assertEqual(rep.rows[0].key.prs, (("repo", 8), ("repo", 9)))
        self.assertAlmostEqual(rep.rows[0].build, 40.0, places=9)


class PrJoinRepoTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def _link(self, cwd, branch, number=5, repo="acme/usagectl", session="link"):
        f = self.h.cc_file(project="-" + session, session=session)
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY, 10), session + "1", out=1000000, session=session,
                                                 cwd=cwd, branch=branch),
                               Home.cc_prlink(iso(DAY, 10, 1), repo=repo, number=number, session=session)])

    def _call(self, cwd, branch, session):
        f = self.h.cc_file(project="-" + session, session=session)
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY, 11), session + "1", out=1000000, session=session,
                                                 cwd=cwd, branch=branch)])

    def rows(self):
        b = run(self.h)
        return A.pr_costs(b, b.loaded.prlinks)

    def test_same_branch_name_in_another_repo_is_not_build_cost(self):
        self._link("/Users/tester/code/usagectl", "dev")
        self._call("/Users/tester/code/other-repo", "dev", "other1")
        self._call("/Users/tester/orca/workspaces/other-repo/ws", "dev", "other2")
        rep = self.rows()
        self.assertAlmostEqual(rep.rows[0].build, 20.0, places=9)   # only the linking session
        self.assertAlmostEqual(rep.no_pr, 40.0, places=9)

    def test_link_from_a_subfolder_of_the_repo_still_maps_the_branch(self):
        self._link("/Users/tester/code/usagectl/usagectl", "feat-x", number=7)
        self._call("/Users/tester/code/usagectl", "feat-x", "later")
        rep = self.rows()
        self.assertEqual(rep.rows[0].key, ("usagectl", 7))
        self.assertAlmostEqual(rep.rows[0].build, 40.0, places=9)
        self.assertAlmostEqual(rep.rows[0].coordination, 0.0, places=9)

    def test_equal_totals_sort_by_pr_name(self):
        self._link("/Users/tester/orca/workspaces/zeta/ws", "z", number=1, repo="acme/zeta", session="z")
        self._link("/Users/tester/orca/workspaces/alpha/ws", "a", number=2, repo="acme/alpha", session="a")
        self.assertEqual([A.pr_label(r.key) for r in self.rows().rows], ["alpha#2", "zeta#1"])
        self.assertEqual(A.pr_label(A.AmbiguousPR([("r", 9), ("r", 8)])), "r#8 / r#9")


class ActiveTimeTest(unittest.TestCase):
    def test_gaps_under_5_minutes_count(self):
        calls = [traces.Call("x", str(i), t, "m") for i, t in enumerate([0, 60, 120, 1000, 1100, 5000])]
        self.assertEqual(A.active_seconds(calls), 60 + 60 + 100)


if __name__ == "__main__":
    unittest.main()
