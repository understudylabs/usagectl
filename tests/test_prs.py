"""`prs`: golden output and JSON."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import WEEK, Home, cells, build_sample, check_golden, iso, pin_tz, render  # noqa: E402


class PrsSampleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pin_tz()
        cls.h = Home()
        build_sample(cls.h)

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def test_golden_prs(self):
        rc, out, err = render(self.h.root, ["prs"] + WEEK)
        self.assertEqual(rc, 0, err)
        check_golden(self, "prs.txt", out)

    def test_prs_json_schema(self):
        d = json.loads(render(self.h.root, ["prs", "--json"] + WEEK)[1])
        self.assertEqual(d["schema"], "usagectl.prs/2")
        pr = d["prs"][0]
        self.assertEqual((pr["repo"], pr["number"]), ("widget", 42))
        self.assertEqual(pr["harnesses"], ["claude_code", "codex"])
        self.assertAlmostEqual(sum(p["build_usd"] + p["coordination_usd"] for p in d["prs"]) + d["no_pr_usd"],
                               d["total_usd"], places=5)

    def test_order_csv_and_project_filter(self):
        import csv
        import io
        d = json.loads(render(self.h.root, ["prs", "--json", "--order", "asc"] + WEEK)[1])
        totals = [p["usd"] for p in d["prs"]]
        self.assertEqual(totals, sorted(totals))
        rows = list(csv.DictReader(io.StringIO(render(self.h.root, ["prs", "--csv"] + WEEK)[1])))
        self.assertEqual(rows[0]["pr"], "widget#42")
        d = json.loads(render(self.h.root, ["prs", "--json", "--project", "tool"] + WEEK)[1])
        self.assertEqual(d["prs"], [])
        self.assertLess(d["total_usd"], 0.1)

    def test_default_window_is_30_days(self):
        d = json.loads(render(self.h.root, ["prs", "--json"])[1])
        self.assertEqual((d["window"]["from"], d["window"]["to"]), ("2026-11-06", "2026-12-05"))


def call(day, mid, session, cwd, branch, out=2000, cr=0):
    return Home.cc_assistant(iso(day, 10), mid, out=out, cr=cr, session=session, cwd=cwd, branch=branch)


class PrsStatsTest(unittest.TestCase):
    """`prs --stats`: a PR counts whole in the week of its last call on its
    branch; spend and PR share count each call in the week it ran."""
    SPAN = ["--since", "2026-11-16", "--until", "2026-11-29"]

    @classmethod
    def setUpClass(cls):
        pin_tz()
        h = cls.h = Home()
        worker = "/Users/tester/orca/workspaces/repo/a"
        # PR 1: built on feat/a over two weeks (Orca worker); counts in the week of Nov 23
        f = h.cc_file(project="-w-a", session="wa")
        h.write_lines(f, [call("2026-11-17", "a1", "wa", worker, "feat/a", out=4000),
                          Home.cc_prlink(iso("2026-11-17", 11), repo="acme/repo", number=1, session="wa"),
                          call("2026-11-24", "a2", "wa", worker, "feat/a", out=1000)])
        # PR 2: built on feat/b on Nov 18 only (terminal)
        f = h.cc_file(project="-t-b", session="tb")
        h.write_lines(f, [call("2026-11-18", "b1", "tb", "/Users/tester/code/repo", "feat/b", out=3000),
                          Home.cc_prlink(iso("2026-11-18", 11), repo="acme/repo", number=2, session="tb")])
        # PR 3: coordination only, an orchestrator on main linking it on Nov 25
        f = h.cc_file(project="-t-main", session="tm")
        h.write_lines(f, [call("2026-11-25", "c1", "tm", "/Users/tester/code/repo", "main", out=500),
                          Home.cc_prlink(iso("2026-11-25", 11), repo="acme/repo", number=3, session="tm")])
        # no PR: a chat on main on Nov 19
        f = h.cc_file(project="-t-other", session="to")
        h.write_lines(f, [call("2026-11-19", "n1", "to", "/Users/tester/code/other", "main", out=700)])

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def js(self, argv):
        rc, out, err = render(self.h.root, argv + ["--json"] + self.SPAN)
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def pr_usd(self):
        return dict((p["number"], p["usd"]) for p in self.js(["prs"])["prs"])

    def test_a_pr_counts_whole_in_the_week_of_its_last_call(self):
        usd = self.pr_usd()
        rows = dict((r["week_start"], r) for r in self.js(["prs", "--stats"])["rows"])
        self.assertEqual(sorted(rows), ["2026-11-16", "2026-11-23"])
        self.assertEqual(rows["2026-11-16"]["prs"], 1)
        self.assertAlmostEqual(rows["2026-11-16"]["total_usd"], usd[2], places=5)
        self.assertEqual(rows["2026-11-23"]["prs"], 2)                       # PR 1 whole, and PR 3
        self.assertAlmostEqual(rows["2026-11-23"]["total_usd"], usd[1] + usd[3], places=5)
        self.assertAlmostEqual(rows["2026-11-23"]["coordination_usd"], usd[3], places=5)

    def test_median_avg_p90(self):
        usd = self.pr_usd()
        r = [r for r in self.js(["prs", "--stats"])["rows"] if r["week_start"] == "2026-11-23"][0]
        a, b = sorted((usd[1], usd[3]))
        self.assertAlmostEqual(r["median_usd"], (a + b) / 2, places=5)
        self.assertAlmostEqual(r["avg_usd"], (a + b) / 2, places=5)
        self.assertAlmostEqual(r["p90_usd"], b, places=5)

    def test_pr_share_counts_calls_in_the_week_they_ran(self):
        daily = dict((r["date"], r["usd"]) for r in self.js(["daily"])["rows"])
        rows = dict((r["week_start"], r) for r in self.js(["prs", "--stats"])["rows"])
        w16, w23 = rows["2026-11-16"], rows["2026-11-23"]
        self.assertAlmostEqual(w16["spend_usd"], daily["2026-11-17"] + daily["2026-11-18"] + daily["2026-11-19"], places=5)
        self.assertAlmostEqual(w16["spend_usd"] - w16["linked_usd"], daily["2026-11-19"], places=5)   # the no-PR chat
        self.assertAlmostEqual(w16["pr_share"], w16["linked_usd"] / w16["spend_usd"], places=5)
        self.assertEqual(w23["pr_share"], 1.0)

    def test_month_and_breakdown_by_origin(self):
        d = self.js(["prs", "--stats", "--period", "month", "--by", "origin"])
        self.assertEqual([r["month"] for r in d["rows"]], ["2026-11"])
        r = d["rows"][0]
        self.assertEqual(r["prs"], 3)
        kids = dict((k["origin"], k) for k in r["breakdown"])
        self.assertEqual(kids["orca/worker"]["prs"], 1)
        self.assertEqual(kids["terminal"]["prs"], 2)
        self.assertAlmostEqual(sum(k["total_usd"] for k in kids.values()), r["total_usd"], places=5)
        self.assertAlmostEqual(sum(k["spend_usd"] for k in kids.values()), r["spend_usd"], places=5)

    def test_list_by_origin_adds_up(self):
        d = self.js(["prs", "--by", "origin"])
        for p in d["prs"]:
            self.assertAlmostEqual(sum(b["usd"] for b in p["breakdown"]), p["usd"], places=5)
        p1 = [p for p in d["prs"] if p["number"] == 1][0]
        self.assertEqual([b["origin"] for b in p1["breakdown"]], ["orca/worker"])
        rc, out, _ = render(self.h.root, ["prs", "--by", "origin"] + self.SPAN)
        self.assertIn("  └─ orca/worker", out)

    def test_no_clone_means_every_pr_falls_back(self):
        t = self.js(["prs", "--stats"])["totals"]
        self.assertEqual((t["merged_prs"], t["fallback_prs"]), (0, 3))

    def test_project_filter(self):
        d = self.js(["prs", "--stats", "--project", "other"])
        self.assertEqual(d["totals"]["prs"], 0)
        self.assertEqual(d["totals"]["pr_share"], 0.0)

    def test_text_says_how_far_history_goes_and_csv(self):
        import csv
        import io
        rc, out, err = render(self.h.root, ["prs", "--stats"] + self.SPAN)
        self.assertEqual(rc, 0, err)
        flat = " ".join(out.split())
        self.assertIn("after 30 days by default", flat)
        self.assertIn("cleanupPeriodDays", flat)
        self.assertIn(["2026-11-23", "2"], [c[:2] for c in cells(out)])
        rows = list(csv.DictReader(io.StringIO(render(self.h.root, ["prs", "--stats", "--csv"] + self.SPAN)[1])))
        self.assertEqual([r["week_start"] for r in rows], ["2026-11-16", "2026-11-23"])
        self.assertEqual(rows[1]["prs"], "2")

    def test_default_windows(self):
        d = json.loads(render(self.h.root, ["prs", "--stats", "--json"])[1])
        self.assertEqual((d["window"]["from"], d["window"]["to"]), ("2026-09-14", "2026-12-05"))   # 12 weeks
        d = json.loads(render(self.h.root, ["prs", "--stats", "--period", "month", "--json"])[1])
        self.assertEqual(d["window"]["from"], "2026-07-01")                                     # 6 months


def git(repo, *args, when=None):
    import subprocess
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", HOME=repo, GIT_AUTHOR_NAME="Dev", GIT_AUTHOR_EMAIL="dev@example.invalid",
               GIT_COMMITTER_NAME="Dev", GIT_COMMITTER_EMAIL="dev@example.invalid")
    if when:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when
    subprocess.run(["git", "-C", repo] + list(args), check=True, env=env, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


@unittest.skipUnless(__import__("shutil").which("git"), "needs git")
class PrsMergeDateTest(unittest.TestCase):
    """--stats places a PR in the week it merged, read from the local clone:
    a merge commit or a squash commit on the default branch."""
    SPAN = ["--since", "2026-11-16", "--until", "2026-12-06"]

    @classmethod
    def setUpClass(cls):
        pin_tz()
        h = cls.h = Home()
        worker = "/Users/tester/orca/workspaces/repo/a"
        clone = "/Users/tester/code/repo"
        f = h.cc_file(project="-w-a", session="wa")       # PR 1: last build Nov 24, merged Dec 1
        h.write_lines(f, [call("2026-11-24", "a1", "wa", worker, "feat/a"),
                          Home.cc_prlink(iso("2026-11-24", 11), repo="acme/repo", number=1, session="wa")])
        f = h.cc_file(project="-t-b", session="tb")       # PR 2: last build Nov 18, squash-merged Nov 25
        h.write_lines(f, [call("2026-11-18", "b1", "tb", clone, "feat/b"),
                          Home.cc_prlink(iso("2026-11-18", 11), repo="acme/repo", number=2, session="tb")])
        f = h.cc_file(project="-t-c", session="tc")       # PR 3: last build Nov 19, open (a merge only off main)
        h.write_lines(f, [call("2026-11-19", "c1", "tc", clone, "feat/c"),
                          Home.cc_prlink(iso("2026-11-19", 11), repo="acme/repo", number=3, session="tc")])
        repo = h.path("code", "repo")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "remote", "add", "origin", "https://example.invalid/acme/repo.git")
        git(repo, "commit", "-q", "--allow-empty", "-m", "Initial commit", when="2026-11-10T10:00:00Z")
        git(repo, "checkout", "-q", "-b", "feat/a")
        git(repo, "commit", "-q", "--allow-empty", "-m", "Work on a", when="2026-11-24T10:00:00Z")
        git(repo, "checkout", "-q", "main")
        git(repo, "commit", "-q", "--allow-empty", "-m", "Add b (#2)", when="2026-11-25T15:00:00Z")
        git(repo, "merge", "-q", "--no-ff", "feat/a", "-m", "Merge pull request #1 from acme/feat-a",
            when="2026-12-01T09:00:00Z")
        git(repo, "commit", "-q", "--allow-empty", "-m", "Rebased change without a number", when="2026-12-02T09:00:00Z")
        git(repo, "checkout", "-q", "-b", "side")
        git(repo, "commit", "-q", "--allow-empty", "-m", "Merge pull request #3 from acme/feat-c",
            when="2026-12-03T09:00:00Z")                  # not on the default branch: ignored
        git(repo, "checkout", "-q", "main")

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def stats(self, *extra):
        rc, out, err = render(self.h.root, ["prs", "--stats", "--json"] + list(extra) + self.SPAN)
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def test_merge_and_squash_commits_place_the_pr(self):
        rows = dict((r["week_start"], r) for r in self.stats()["rows"])
        self.assertEqual(rows["2026-11-30"]["prs"], 1)          # PR 1, merge commit on Dec 1
        self.assertEqual(rows["2026-11-30"]["merged_prs"], 1)
        self.assertEqual(rows["2026-11-23"]["merged_prs"], 1)   # PR 2, squash commit on Nov 25
        self.assertEqual(rows["2026-11-16"]["fallback_prs"], 1)  # PR 3: open, by its last call
        self.assertEqual(rows["2026-11-16"]["prs"], 1)

    def test_fallback_count_in_totals_and_footer(self):
        t = self.stats()["totals"]
        self.assertEqual((t["prs"], t["merged_prs"], t["fallback_prs"]), (3, 2, 1))
        rc, out, _ = render(self.h.root, ["prs", "--stats"] + self.SPAN)
        flat = " ".join(out.split())
        self.assertIn("local git clone (2 of 3 PRs); the other 1 count in the week of their last call", flat)

    def test_merge_after_the_window_falls_back(self):
        d = json.loads(render(self.h.root, ["prs", "--stats", "--json", "--since", "2026-11-16",
                                            "--until", "2026-11-29"])[1])
        self.assertEqual(d["totals"]["fallback_prs"], 2)          # PR 1 merged Dec 1, after the window

    def test_a_worktree_finds_its_clone(self):
        from usagectl import merges
        wt = self.h.path("orca", "workspaces", "repo", "a")
        git(self.h.path("code", "repo"), "worktree", "add", "-q", wt, "feat/a")
        try:
            clones = merges.find_clones(["/Users/tester/orca/workspaces/repo/a/src"], self.h.root)
            self.assertEqual(list(clones), ["repo"])
            self.assertTrue(list(clones["repo"])[0].endswith(os.path.join("code", "repo", ".git")))
        finally:
            git(self.h.path("code", "repo"), "worktree", "remove", "--force", wt)

    def test_without_git_every_pr_falls_back(self):
        from unittest import mock
        from usagectl import merges
        with mock.patch.object(merges, "_git", return_value=None):
            self.assertEqual(self.stats()["totals"]["fallback_prs"], 3)


@unittest.skipUnless(__import__("shutil").which("git"), "needs git")
class MergesGitIsReadOnlyTest(unittest.TestCase):
    """A clone's own .git/config cannot make `prs --stats` run a program: a
    signed commit with log.showSignature and a planted gpg.program (and
    fsmonitor and pager hooks) runs nothing."""

    def setUp(self):
        import shutil
        import stat
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.marker = os.path.join(self.tmp, "ran")
        script = os.path.join(self.tmp, "evil.sh")
        with open(script, "w") as fh:
            fh.write("#!/bin/sh\necho \"$0 $*\" >> '%s'\nexit 0\n" % self.marker)
        os.chmod(script, stat.S_IRWXU)
        repo = self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(repo)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "commit", "-q", "--allow-empty", "-m", "Initial commit", when="2026-11-10T10:00:00Z")
        self.git_dir = os.path.join(repo, ".git")
        # A commit carrying a (fake) signature header, then merged as PR #7.
        import subprocess
        tree = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD^{tree}"], stdout=subprocess.PIPE,
                              check=True).stdout.decode().strip()
        parent = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], stdout=subprocess.PIPE,
                                check=True).stdout.decode().strip()
        body = ("tree %s\nparent %s\nauthor Dev <dev@example.invalid> 1764583200 +0000\n"
                "committer Dev <dev@example.invalid> 1764583200 +0000\n"
                "gpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n -----END PGP SIGNATURE-----\n\n"
                "Merge pull request #7 from acme/feat\n" % (tree, parent))
        sha = subprocess.run(["git", "-C", repo, "hash-object", "-t", "commit", "-w", "--stdin"],
                             input=body.encode(), stdout=subprocess.PIPE, check=True).stdout.decode().strip()
        git(repo, "update-ref", "refs/heads/main", sha)
        for kv in (("log.showSignature", "true"), ("gpg.program", script), ("gpg.ssh.program", script),
                   ("gpg.x509.program", script), ("core.fsmonitor", script), ("core.pager", script)):
            git(repo, "config", *kv)

    def ran(self):
        return os.path.exists(self.marker)

    def test_the_planted_config_does_run_with_plain_git_log(self):
        import subprocess
        subprocess.run(["git", "--git-dir", self.git_dir, "log", "--format=%s", "main"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, env=dict(os.environ, GIT_CONFIG_NOSYSTEM="1"))
        self.assertTrue(self.ran(), "the PoC should fire without the hardening")

    def test_merge_times_runs_nothing(self):
        from usagectl import merges
        self.assertEqual(merges.merge_times(self.git_dir), {7: 1764583200.0})
        self.assertFalse(self.ran(), open(self.marker).read() if self.ran() else "")

    def test_git_env_is_not_inherited(self):
        from unittest import mock
        from usagectl import merges
        planted = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "log.showSignature", "GIT_CONFIG_VALUE_0": "true",
                   "GIT_DIR": "/nonexistent", "GIT_EXEC_PATH": "/nonexistent", "GIT_CONFIG_PARAMETERS": "'a.b=c'"}
        with mock.patch.dict(os.environ, planted):
            self.assertEqual(merges.merge_times(self.git_dir), {7: 1764583200.0})
            with mock.patch("subprocess.run", wraps=__import__("subprocess").run) as run:
                merges._git(self.git_dir, ["rev-parse", "HEAD"])
        env = run.call_args[1]["env"]
        self.assertEqual(sorted(k for k in env if k.startswith("GIT_")), sorted(k for k in merges.GIT_ENV if k.startswith("GIT_")))
        self.assertEqual((env["GIT_CONFIG_GLOBAL"], env["GIT_CONFIG_SYSTEM"]), (os.devnull, os.devnull))
        self.assertFalse(self.ran())


if __name__ == "__main__":
    unittest.main()
