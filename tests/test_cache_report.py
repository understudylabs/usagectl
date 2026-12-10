"""`usagectl cache`: each prompt-cache metric on hand-made calls, the provider
rules (Anthropic vs providers that report no cache writes), zero denominators,
and the report's token and $ totals against the period reports on the same
synthetic traces."""
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import WEEK, Home, build_sample, epoch, iso, pin_tz, render  # noqa: E402

from usagectl import cli, reports, usage  # noqa: E402
from usagectl.traces import Call  # noqa: E402


def setUpModule():
    pin_tz()


IN, CR, CW5, CW1H, OUT = 1e-6, 0.1e-6, 1.25e-6, 2e-6, 5e-6     # stub USD per token


class StubCtx(object):
    """CacheContext with a fixed price list: input 1, read 0.1, 5 min write 1.25,
    1 h write 2, output 5 (USD per million tokens)."""
    write_models = set()

    def writes_reported(self, c):
        return c.provider == "anthropic" or c.cache_write > 0

    def input_rate(self, c):
        return None if c.cost is None else IN


def call(n=[0], model="claude-opus-5-5", priced=True, ts=None, missing=(), **tokens):
    n[0] += 1
    c = Call("claude_code" if model.startswith("claude") else "codex", "m%d" % n[0],
             ts or epoch("2026-12-01", 10, n[0] % 60), model, missing=missing, **tokens)
    if priced:
        c.cost = (c.input * IN, c.output * OUT, c.cache_read * CR, c.cw5 * CW5, c.cw1h * CW1H)
        c.usd = sum(c.cost)
    return c


def agg(*calls, causes=None):
    a = usage.CacheAgg(StubCtx())
    for c in calls:
        cause = (causes or {}).get(id(c), ("context_growth", None))
        for s in usage.call_slices(c, cause):
            a.add(s)
    return a


class MetricTest(unittest.TestCase):
    def test_hit_rate_and_token_classes(self):
        a = agg(call(input=100, cache_read=8000, cw5=1000, cw1h=900, output=50))
        self.assertAlmostEqual(a.hit_rate, 8000 / 10000.0)
        self.assertEqual((a.input, a.cache_read, a.cache_write, a.cw_5m, a.cw_1h, a.cw_other),
                         (100, 8000, 1900, 1000, 900, 0))

    def test_dollars_and_read_share(self):
        a = agg(call(input=1000, cache_read=10000, cw5=2000))
        self.assertAlmostEqual(a.input_usd, 1000 * IN)
        self.assertAlmostEqual(a.read_usd, 10000 * CR)
        self.assertAlmostEqual(a.write_usd, 2000 * CW5)
        self.assertAlmostEqual(a.read_share, (10000 * CR) / (1000 * IN + 10000 * CR + 2000 * CW5))

    def test_saved_premium_and_net(self):
        a = agg(call(cache_read=10000, cw5=2000, cw1h=1000))
        saved = 10000 * (IN - CR)
        premium = 2000 * (CW5 - IN) + 1000 * (CW1H - IN)
        self.assertAlmostEqual(a.saved_usd, saved)
        self.assertAlmostEqual(a.premium_usd, premium)
        self.assertAlmostEqual(a.net_usd, saved - premium)

    def test_net_can_be_negative(self):
        # A big 1 h write read back once: the premium is more than the reads gave back.
        a = agg(call(cw1h=100000), call(cache_read=1000))
        self.assertLess(a.net_usd, 0)
        self.assertAlmostEqual(a.net_usd, 1000 * (IN - CR) - 100000 * (CW1H - IN))
        j = reports.cache_json_row(a)
        self.assertLess(j["net_saved_usd"], 0)

    def test_reuse_ratio(self):
        a = agg(call(cw5=1000), call(cache_read=1000, cw5=500), call(cache_read=1500))
        self.assertAlmostEqual(a.reuse, 2500 / 1500.0)

    def test_context_size_per_call(self):
        sizes = [10, 20, 30, 40, 50, 60, 70, 80, 90, 1000]
        a = agg(*[call(input=n) for n in sizes])
        n, avg, p50, p90 = a.context()
        self.assertEqual(n, 10)
        self.assertAlmostEqual(avg, sum(sizes) / 10.0)
        self.assertEqual(p50, 50)          # nearest rank: the 5th of 10
        self.assertEqual(p90, 90)          # the 9th of 10
        # Session-total rows are not calls: their context size is left out.
        b = agg(call(input=5, cache_read=95), call(input=10 ** 6, missing=["per-call usage"]))
        self.assertEqual(b.context(), (1, 100.0, 100, 100))

    def test_writes_by_cause(self):
        c1, c2, c3, c4 = call(cw1h=1000), call(cache_read=1000, cw1h=200), call(cw1h=1200), call(cache_read=500, cw5=300)
        causes = {id(c1): ("session_start", "main"), id(c2): ("context_growth", None),
                  id(c3): ("idle_rebuild", "1h"), id(c4): ("cache_bust", "compaction")}
        a = agg(c1, c2, c3, c4, causes=causes)
        self.assertEqual(a.causes["session_start"][0::2], [1000, 1])
        self.assertEqual(a.causes["context_growth"][0::2], [200, 1])
        self.assertEqual(a.causes["idle_rebuild"][0::2], [1200, 1])
        self.assertEqual(a.causes["cache_bust"][0::2], [300, 1])
        self.assertAlmostEqual(a.causes["idle_rebuild"][1], 1200 * CW1H)
        self.assertEqual(sum(e[0] for e in a.causes.values()), a.cache_write)
        self.assertAlmostEqual(sum(e[1] for e in a.causes.values()), a.write_usd)

    def test_provider_without_cache_writes(self):
        """OpenAI-style: only cached vs uncached input. Hit rate and $ saved apply;
        writes, their split, their premium, reuse and causes are '-' (None), never 0."""
        a = agg(call(model="gpt-6.1-sol", input=2000, cache_read=6000, output=10))
        self.assertAlmostEqual(a.hit_rate, 0.75)
        self.assertAlmostEqual(a.saved_usd, 6000 * (IN - CR))
        self.assertAlmostEqual(a.net_usd, a.saved_usd)
        j = reports.cache_json_row(a)
        for k in ("cache_write_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens",
                  "cache_write_ttl_unknown_tokens", "cache_write_usd", "write_premium_usd", "reuse_ratio",
                  "cache_writes_by_cause"):
            self.assertIsNone(j[k], k)
        self.assertEqual(j["cache_read_tokens"], 6000)
        self.assertEqual(j["input_tokens"], 2000)
        cells = dict((h, f(a)) for h, f, _, _ in reports.CACHE_COLS)
        for h in ("Cache w", "W 5m", "W 1h", "Write $", "Premium $", "Reuse", "Rebuilds", "Busts"):
            self.assertEqual(cells[h], "-", h)
        self.assertEqual(cells["Hit %"], "75.0%")

    def test_other_provider_writes_have_no_ttl(self):
        a = agg(call(model="glm-5", cache_read=900, cw5=100))
        j = reports.cache_json_row(a)
        self.assertEqual(j["cache_write_tokens"], 100)
        self.assertIsNone(j["cache_write_5m_tokens"])
        self.assertEqual(j["cache_write_ttl_unknown_tokens"], 100)

    def test_zero_denominator_row(self):
        """Output only: nothing read or written, so every ratio is '-'."""
        a = agg(call(output=500))
        self.assertIsNone(a.hit_rate)
        self.assertIsNone(a.read_share)
        self.assertIsNone(a.reuse)
        self.assertEqual(a.context(), (0, None, None, None))
        j = reports.cache_json_row(a)
        self.assertIsNone(j["hit_rate"])
        self.assertIsNone(j["read_share_of_input_usd"])
        self.assertEqual(j["saved_usd"], 0.0)
        cells = dict((h, f(a)) for h, f, _, _ in reports.CACHE_COLS)
        for h in ("Hit %", "Read share", "Reuse", "Ctx avg", "Ctx p50", "Ctx p90"):
            self.assertEqual(cells[h], "-", h)
        self.assertIsNone(usage.CacheAgg(StubCtx()).hit_rate)     # no call at all

    def test_unpriced_calls(self):
        a = agg(call(model="claude-mystery-9", priced=False, input=10, cache_read=90, cw5=100))
        self.assertAlmostEqual(a.hit_rate, 0.45)
        j = reports.cache_json_row(a)
        for k in ("input_usd", "cache_read_usd", "cache_write_usd", "saved_usd", "write_premium_usd", "net_saved_usd"):
            self.assertIsNone(j[k], k)
        self.assertEqual(dict((h, f(a)) for h, f, _, _ in reports.CACHE_COLS)["Saved $"], "n/a")

    def test_nearest_rank(self):
        self.assertIsNone(usage.nearest_rank([], 0.5))
        self.assertEqual(usage.nearest_rank([7], 0.9), 7)
        self.assertEqual(usage.nearest_rank([1, 2, 3], 0.5), 2)
        self.assertEqual(usage.nearest_rank(list(range(1, 101)), 0.9), 90)


def run_json(home, argv):
    rc, out, err = render(home, argv + ["--json"])
    assert rc == 0, (argv, err)
    return json.loads(out)


class ReconcileTest(unittest.TestCase):
    """Token and $ totals of `cache` equal the period reports' for the same
    window and breakdown."""

    @classmethod
    def setUpClass(cls):
        cls.h = Home()
        build_sample(cls.h)

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def same(self, c, d, where):
        self.assertEqual(c["input_tokens"], d["input_tokens"], where)
        self.assertEqual(c["cache_read_tokens"], d["cache_read_tokens"], where)
        self.assertEqual(c["cache_write_tokens"] or 0, d["cache_write_tokens"], where)
        self.assertEqual(c["output_tokens"], d["output_tokens"], where)
        self.assertEqual(c["calls"], d["calls"], where)
        self.assertEqual(c["unpriced_calls"], d["unpriced_calls"], where)
        self.assertAlmostEqual(c["usd"] or 0.0, d["usd"], places=5, msg=where)
        parts = [c[k] or 0.0 for k in ("input_usd", "cache_read_usd", "cache_write_usd", "output_usd")]
        self.assertAlmostEqual(sum(parts), d["usd"], places=5, msg=where)
        split = [c[k] or 0 for k in ("cache_write_5m_tokens", "cache_write_1h_tokens", "cache_write_ttl_unknown_tokens")]
        self.assertEqual(sum(split), d["cache_write_tokens"], where)
        causes = c["cache_writes_by_cause"]
        if causes:
            self.assertEqual(sum(e["tokens"] for e in causes.values()), d["cache_write_tokens"], where)

    def test_periods_and_breakdowns(self):
        field = {"daily": "date", "weekly": "week_start", "monthly": "month"}
        for period, report in (("day", "daily"), ("week", "weekly"), ("month", "monthly"), ("session", "session")):
            for by in ([], ["--by", "harness"], ["--by", "model"], ["--by", "origin"], ["--by", "project"],
                       ["--by", "harness,model"]):
                where = (period, by)
                c = run_json(self.h.root, ["cache", "--period", period] + by + WEEK)
                d = run_json(self.h.root, [report] + by + WEEK)
                self.same(c["totals"], d["totals"], where)
                key = (lambda r: (r["harness"], r["session_id"])) if report == "session" else \
                    (lambda r, f=field[report]: r[f])
                drows = dict((key(r), r) for r in d["rows"])
                self.assertEqual(set(key(r) for r in c["rows"]), set(drows), where)
                for r in c["rows"]:
                    self.same(r, drows[key(r)], where)
                    if by:
                        dims = by[1].split(",")
                        dkids = dict((tuple(k[x] for x in dims), k) for k in drows[key(r)]["breakdown"])
                        self.assertEqual(len(r["breakdown"]), len(dkids), where)
                        for k in r["breakdown"]:
                            self.same(k, dkids[tuple(k[x] for x in dims)], where)

    def test_total_period_by_key(self):
        for dim in ("harness", "model", "origin", "project"):
            c = run_json(self.h.root, ["cache", "--period", "total", "--by", dim] + WEEK)
            d = run_json(self.h.root, ["daily", "--by", dim] + WEEK)
            sums = {}
            for row in d["rows"]:
                for k in row["breakdown"]:
                    s = sums.setdefault(k[dim], dict.fromkeys(
                        ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "calls",
                         "unpriced_calls", "usd"), 0))
                    for f in s:
                        s[f] += k[f]
            self.assertEqual(set(r[dim] for r in c["rows"]), set(sums), dim)
            for r in c["rows"]:
                self.same(r, sums[r[dim]], (dim, r[dim]))
            self.same(c["totals"], d["totals"], dim)

    def test_csv_and_text(self):
        rc, out, _ = render(self.h.root, ["cache", "--csv", "--by", "harness"] + WEEK)
        self.assertEqual(rc, 0)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("date,harness,calls,unpriced_calls,hit_rate,"))
        self.assertTrue(all(l.count(",") == lines[0].count(",") for l in lines))
        for argv in (["cache"], ["cache", "--wide"], ["cache", "--period", "session"],
                     ["cache", "--period", "total", "--by", "harness,model"], ["cache", "--compact"]):
            rc, out, _ = render(self.h.root, argv + WEEK)
            self.assertEqual(rc, 0, argv)
            self.assertIn("Total", out)
            for line in out.splitlines():
                self.assertLessEqual(len(line), 80, (argv, line))

    def test_weekly_alias(self):
        for fmt in ([], ["--json"]):
            with self.subTest(format=fmt):
                rc, expected, _ = render(self.h.root, ["cache", "--period", "week"] + fmt)
                self.assertEqual(rc, 0)
                for flags in (["--weekly"], ["--weekly", "--period", "week"]):
                    rc, out, _ = render(self.h.root, ["cache"] + flags + fmt)
                    self.assertEqual(rc, 0)
                    self.assertEqual(out, expected)

    def test_provider_rows_on_traces(self):
        """Codex reports cached vs uncached input only: its write cells are '-';
        Claude Code's are numbers; the cause table is shown."""
        d = run_json(self.h.root, ["cache", "--period", "total", "--by", "harness"] + WEEK)
        rows = dict((r["harness"], r) for r in d["rows"])
        self.assertIsNone(rows["codex"]["cache_write_tokens"])
        self.assertIsNone(rows["codex"]["cache_writes_by_cause"])
        self.assertEqual(rows["codex"]["cache_read_tokens"], 250000)
        self.assertGreater(rows["codex"]["saved_usd"], 0)
        self.assertIsNotNone(rows["claude_code"]["cache_write_1h_tokens"])
        self.assertGreater(rows["claude_code"]["cache_writes_by_cause"]["idle_rebuild"]["writes"], 0)
        rc, out, _ = render(self.h.root, ["cache", "--period", "total", "--by", "harness"] + WEEK,
                            env={"COLUMNS": "120"})
        self.assertIn("Cache writes by cause", out)
        self.assertIn("Cache rebuilt after idle", out)
        codex = [l for l in out.splitlines() if "Codex" in l][0]
        self.assertIn(" - ", codex)
        for line in out.splitlines():
            self.assertLessEqual(len(line), 120, line)


class CliTest(unittest.TestCase):
    def test_weekly_conflicting_period(self):
        for flags in (["--weekly", "--period", "day"], ["--period", "month", "--weekly"],
                      ["--weekly", "--period", "total", "--period", "week"]):
            with self.subTest(flags=flags), mock.patch("sys.stderr", new=io.StringIO()) as err:
                with self.assertRaises(SystemExit) as cm:
                    cli.main(["cache"] + flags, out=io.StringIO(), env={})
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("--weekly can only be combined with --period week", err.getvalue())

    def test_flags(self):
        h = Home()
        try:
            build_sample(h)
            for argv in (["cache", "--by", "cause"], ["cache", "--period", "year"]):
                with mock.patch("sys.stderr", new=io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        cli.main(argv + ["--dir", h.root], now=epoch("2026-12-05", 9), out=io.StringIO(),
                                 err=io.StringIO(), env={})
                self.assertEqual(cm.exception.code, 2, argv)
            d = run_json(h.root, ["cache", "--period", "week"])
            self.assertEqual(d["window"]["from"], "2026-11-09")       # 4 weeks, Monday first
            self.assertEqual(d["period"], "week")
            d = run_json(h.root, ["cache", "--period", "session"])
            usd = [r["usd"] or 0 for r in d["rows"]]
            self.assertEqual(usd, sorted(usd, reverse=True))           # most expensive first
            rc, out, _ = render(h.root, ["cache", "--json", "--since", "2026-10-01", "--until", "2026-10-02"])
            self.assertEqual(json.loads(out)["schema"], "usagectl.cache/1")
        finally:
            h.cleanup()


if __name__ == "__main__":
    unittest.main()
