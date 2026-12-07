import os
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import SECRET, Home, ag_generation, ag_step, ag_usage, epoch, iso, pin_tz  # noqa: E402

from usagectl import traces  # noqa: E402
from usagectl.harnesses import codex  # noqa: E402

DAY = "2026-12-01"
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def setUpModule():
    pin_tz()


def load(home, since="2026-11-28", until="2026-12-05", **kw):
    return traces.load(home.root, traces.local_midnight(since), traces.local_midnight(until), **kw)


def totals(calls):
    out = {"calls": 0, "input": 0, "output": 0, "cache_read": 0, "cw5": 0, "cw1h": 0, "usd": 0.0}
    for c in calls:
        out["calls"] += 1
        for k in ("input", "output", "cache_read", "cw5", "cw1h"):
            out[k] += getattr(c, k)
        out["usd"] += c.usd or 0.0
    return out


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_missing_dir_raises(self):
        with self.assertRaises(traces.NoTraces):
            load(self.h)

    def test_malformed_partial_and_bad_bytes_are_skipped_and_counted(self):
        f = self.h.cc_file()
        a = Home.cc_assistant(iso(DAY), "m1", out=10)
        self.h.write_lines(f, [a, '{"type":"assistant","usage": {broken', Home.cc_user(iso(DAY))])
        with open(f, "ab") as fh:
            fh.write(b'{"type":"assistant","message":{"usage":\xff\xfe')   # bad bytes, partial last line
        L = load(self.h)
        self.assertEqual(len(L.window_calls), 1)
        self.assertEqual(L.quality.lines_skipped, 2)

    def test_unreadable_file_is_counted(self):
        if os.geteuid() == 0:
            self.skipTest("root can read anything")
        f = self.h.cc_file(session="a")
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY), "m1", out=10)])
        g = self.h.cc_file(session="b")
        self.h.write_lines(g, [Home.cc_assistant(iso(DAY), "m2", out=10)])
        os.chmod(g, 0)
        try:
            L = load(self.h)
        finally:
            os.chmod(g, 0o600)
        self.assertEqual(L.quality.files_unreadable, 1)
        self.assertEqual(len(L.window_calls), 1)

    def test_old_files_are_not_read(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-10-01"), "m1", out=10)])
        old = epoch("2026-10-01")
        os.utime(f, (old, old))
        L = load(self.h)
        self.assertEqual(L.quality.files_read.get("claude_code", 0), 0)


class DedupeTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_reply_split_over_three_records_counts_once_with_final_output(self):
        f = self.h.cc_file()
        recs = [Home.cc_assistant(iso(DAY, 12, 0, s), "m1", inp=5, out=o, cr=100, cw1h=50)
                for s, o in ((0, 8), (1, 300), (2, 8460))]
        self.h.write_lines(f, recs)
        L = load(self.h)
        t = totals(L.window_calls)
        self.assertEqual((t["calls"], t["output"], t["input"], t["cache_read"]), (1, 8460, 5, 100))

    def test_resumed_copy_in_another_file_counts_once(self):
        a = self.h.cc_file(session="orig")
        b = self.h.cc_file(session="resumed")
        rec = Home.cc_assistant(iso(DAY), "m1", out=100, cw1h=1000)
        self.h.write_lines(a, [rec])
        self.h.write_lines(b, [rec, Home.cc_assistant(iso(DAY, 13), "m2", out=5)])
        self.assertEqual(totals(load(self.h).window_calls)["calls"], 2)

    def test_partial_copy_does_not_replace_final_record(self):
        a = self.h.cc_file(session="a")
        b = self.h.cc_file(session="b")
        self.h.write_lines(a, [Home.cc_assistant(iso(DAY), "m1", out=8460)])
        self.h.write_lines(b, [Home.cc_assistant(iso(DAY), "m1", out=8)])
        self.assertEqual(totals(load(self.h).window_calls)["output"], 8460)


class PricesTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def one(self, **kw):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY), "m1", **kw)], mode="w")
        calls = load(self.h).window_calls
        self.assertEqual(len(calls), 1)
        return calls[0]

    def test_5m_and_1h_writes_have_their_own_rates(self):
        c = self.one(cw5=1000000, cw1h=1000000)
        self.assertAlmostEqual(c.usd, 5.0 + 8.0, places=9)   # Opus 5.5: $5 (5 min), $8 (1 h) per 1M

    def test_every_class_list_price(self):
        c = self.one(inp=1000000, out=1000000, cr=1000000)
        self.assertAlmostEqual(c.usd, 4.0 + 20.0 + 0.2, places=9)

    def test_haiku_long_context_tier(self):
        small = self.one(model="claude-haiku-5-5", inp=100, cr=99900, out=1000)       # exactly 100K: base rate
        self.assertAlmostEqual(small.usd, (100 * 0.1 + 99900 * 0.01 + 1000 * 0.5) / 1e6, places=12)
        big = self.one(model="claude-haiku-5-5", inp=100, cr=99901, out=1000)         # above: 5x every class
        self.assertAlmostEqual(big.usd, 5 * (100 * 0.1 + 99901 * 0.01 + 1000 * 0.5) / 1e6, places=12)

    def test_per_class_long_context_rates(self):
        f = self.h.gemini_file([Home.gemini_meta(), Home.gemini_msg(iso(DAY), "g1", inp=200000, out=1000),
                                Home.gemini_msg(iso(DAY, 12, 1), "g2", inp=250000, cached=60000, out=1000)])
        self.assertTrue(f)
        small, big = load(self.h).window_calls
        self.assertAlmostEqual(small.usd, (200000 * 2.0 + 1000 * 12.0) / 1e6, places=12)   # exactly 200K
        self.assertAlmostEqual(big.usd, (190000 * 4.0 + 60000 * 0.4 + 1000 * 18.0) / 1e6, places=12)

    def test_dated_rates_price_each_call_by_its_own_day(self):
        # Gemini 3.8 Flash doubles on 2027-01-01 (UTC); one window spans the change.
        f = self.h.gemini_file([Home.gemini_meta(),
                            Home.gemini_msg("2026-12-31T23:59:59.000Z", "old", model="gemini-3.8-flash",
                                            inp=1000000, out=1000000, cached=1000000),
                            Home.gemini_msg("2027-01-01T00:00:00.000Z", "new", model="gemini-3.8-flash",
                                            inp=1000000, out=1000000, cached=1000000)])
        os.utime(f, (epoch("2027-01-02"), epoch("2027-01-02")))    # files older than the window are not read
        old, new = load(self.h, since="2026-12-30", until="2027-01-03").window_calls
        self.assertAlmostEqual(old.usd, 0.075 + 3.75, places=9)   # the prompt is all cached
        self.assertAlmostEqual(new.usd, 0.15 + 7.5, places=9)

    def test_footer_date_is_the_newest_fetch_date(self):
        import json
        import re
        with open(os.path.join(traces.DATA, "prices.json")) as fh:
            raw = json.load(fh)
        dates = [d for s in raw["sources"] for d in re.findall(r"fetched (\d{4}-\d\d-\d\d)", s)]
        self.assertEqual(raw["fetched_at"], max(dates))

    def test_fast_mode_doubles(self):
        c = self.one(out=1000000, speed="fast")
        self.assertAlmostEqual(c.usd, 40.0, places=9)

    def test_unknown_model_is_unpriced_never_zero(self):
        c = self.one(model="claude-mystery-9", out=1000)
        self.assertIsNone(c.usd)
        L = load(self.h)
        self.assertEqual(L.quality.unpriced, {"claude-mystery-9": 1})

    def test_synthetic_is_ignored(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso(DAY), "m1", model="<synthetic>", out=0)])
        L = load(self.h)
        self.assertEqual(L.window_calls, [])
        self.assertEqual(L.quality.synthetic_ignored, 1)

    def test_model_names_are_normalized(self):
        n = traces.normalize_model
        self.assertEqual(n("anthropic/claude-opus-5.5"), "claude-opus-5-5")
        self.assertEqual(n("claude-opus-5-5[1m]"), "claude-opus-5-5")
        self.assertEqual(n("us.anthropic.claude-sonnet-5-5-20260101-v1:0"), "claude-sonnet-5-5")
        self.assertEqual(n("openai/gpt-6.1-sol"), "gpt-6.1-sol")

    def test_missing_cache_split_falls_back_to_5m(self):
        f = self.h.cc_file()
        rec = Home.cc_assistant(iso(DAY), "m1", cw5=1000000)
        del rec["message"]["usage"]["cache_creation"]
        del rec["promptCacheRequested"]
        self.h.write_lines(f, [rec])
        c = load(self.h).window_calls[0]
        self.assertEqual((c.cw5, c.cw1h, c.ttl), (1000000, 0, "5m"))
        self.assertIn("cache TTL", c.missing)


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_local_day_bounds_and_lookback(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-11-27", 23, 59), "before", out=1),
                               Home.cc_assistant(iso("2026-11-28", 0, 1), "first", out=1),
                               Home.cc_assistant(iso("2026-12-04", 23, 59), "last", out=1),
                               Home.cc_assistant(iso("2026-12-05", 0, 0), "after", out=1)])
        L = load(self.h)
        self.assertEqual([c.msg_id for c in L.window_calls], ["first", "last"])
        self.assertEqual([c.msg_id for c in L.calls], ["before", "first", "last"])


class CodexTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_plain_rollout_input_math(self):
        f = self.h.codex_file()
        self.h.write_lines(f, self.h.codex_lines(records=[(iso(DAY), "resp_1", 1000, 600, 300, 50, 20)]))
        c = load(self.h).window_calls[0]
        self.assertEqual((c.input, c.cache_read, c.cw5, c.output, c.reasoning), (100, 600, 300, 50, 20))
        self.assertEqual((c.harness, c.effort, c.originator, c.branch), ("codex", "high", "codex_cli_rs", "feat/x"))
        self.assertAlmostEqual(c.usd, (100 * 2 + 600 * 0.1 + 300 * 2.5 + 50 * 10) / 1e6, places=12)

    def test_token_count_fallback_skips_repeated_totals(self):
        f = self.h.codex_file()
        base = self.h.codex_lines()
        for i, (last, tot) in enumerate(((100, 100), (100, 100), (40, 140))):
            base.append({"timestamp": iso(DAY, 12, i), "type": "event_msg", "ordinal": 10 + i,
                         "payload": {"type": "token_count", "info": {
                             "last_token_usage": {"input_tokens": last, "output_tokens": 1},
                             "total_token_usage": {"input_tokens": tot}}}})
        self.h.write_lines(f, base)
        self.assertEqual(totals(load(self.h).window_calls)["input"], 140)

    def _token_count(self, ordinal, ts, last, total):
        info = None if total is None else {"last_token_usage": {"input_tokens": last, "output_tokens": 1},
                                           "total_token_usage": {"input_tokens": total}}
        return {"timestamp": ts, "type": "event_msg", "ordinal": ordinal,
                "payload": {"type": "token_count", "info": info, "rate_limits": {}}}

    def test_token_count_without_info_does_not_reset_the_repeat_check(self):
        f = self.h.codex_file()
        lines = self.h.codex_lines()
        lines += [self._token_count(10, iso(DAY, 12, 0), 100, 100),
                  self._token_count(11, iso(DAY, 12, 1), 0, None),        # rate-limit-only event
                  self._token_count(12, iso(DAY, 12, 2), 100, 100)]       # repeat of the first
        self.h.write_lines(f, lines)
        self.assertEqual(totals(load(self.h).window_calls)["input"], 100)

    def test_forked_rollout_copies_token_count_history_once(self):
        events = [self._token_count(10, iso(DAY, 12, 0), 100, 100), self._token_count(11, iso(DAY, 12, 1), 50, 150)]
        a = self.h.codex_file("rollout-a.jsonl")
        self.h.write_lines(a, self.h.codex_lines(thread="thr-a") + events)
        b = self.h.codex_file("rollout-b.jsonl")
        self.h.write_lines(b, self.h.codex_lines(thread="thr-b") + events +
                           [self._token_count(12, iso(DAY, 13), 30, 180)])
        self.assertEqual(totals(load(self.h).window_calls)["input"], 180)

    def test_record_skips_are_not_reported_as_calls_missing_a_field(self):
        f = self.h.cc_file()
        rec = Home.cc_assistant(iso(DAY), "m1", out=10)
        rec["timestamp"] = "not a time"
        self.h.write_lines(f, [rec, {"type": "pr-link", "sessionId": "sess-1", "prNumber": "x"}])
        q = load(self.h).quality
        self.assertEqual(q.missing, {})
        self.assertEqual(q.records_skipped, {"timestamp": 1, "pr-link fields": 1})

    def _zst_home(self):
        d = self.h.path(".codex", "sessions", "2026", "12", "01")
        os.makedirs(d)
        dst = os.path.join(d, "rollout-z.jsonl.zst")
        shutil.copy(os.path.join(FIXTURES, "codex-rollout.jsonl.zst"), dst)
        os.utime(dst, (epoch(DAY), epoch(DAY)))

    def _check_zst(self, reader):
        L = load(self.h)
        t = totals(L.window_calls)
        self.assertEqual((t["calls"], t["input"], t["cache_read"], t["output"]), (2, 150, 1800, 70))
        self.assertEqual((L.quality.zst_read, L.quality.zst_reader, L.quality.zst_skipped), (1, reader, 0))

    def test_zst_with_python_module(self):
        if codex._python_zstd() is None:
            self.skipTest("needs Python 3.14+ compression.zstd")
        self._zst_home()
        self._check_zst("python")

    def test_zst_with_zstd_command(self):
        if not shutil.which("zstd"):
            self.skipTest("zstd command not installed")
        self._zst_home()
        with mock.patch.object(codex, "_python_zstd", return_value=None):
            self._check_zst("zstd command")

    def test_zst_without_any_reader_is_skipped_and_counted(self):
        self._zst_home()
        with mock.patch.object(codex, "_python_zstd", return_value=None), \
                mock.patch.object(codex.shutil, "which", return_value=None):
            L = load(self.h)
        self.assertEqual(L.window_calls, [])
        self.assertEqual(L.quality.zst_skipped, 1)

    def test_corrupt_zst_is_skipped(self):
        d = self.h.path(".codex", "sessions")
        os.makedirs(d)
        with open(os.path.join(d, "bad.jsonl.zst"), "wb") as fh:
            fh.write(b"not zstd at all")
        if codex.zstd_reader() is None:
            self.skipTest("no zstd reader")
        self.assertEqual(load(self.h).quality.zst_skipped, 1)


class OpencodeTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_reads_assistant_tokens_and_subagent_root(self):
        ms = int(epoch(DAY) * 1000)
        msg = {"model": {"id": "gpt-6.1-sol", "providerID": "gateway", "variant": "high"},
               "time": {"created": ms}, "tokens": {"input": 1000, "output": 10, "reasoning": 5,
                                                    "cache": {"read": 2000, "write": 0}}}
        self.h.opencode_db([("m1", "ses-1", ms, msg), ("m2", "ses-child", ms + 1000, msg)],
                           sessions=(("ses-1", None, "/Users/tester/repo"), ("ses-child", "ses-1", "/Users/tester/repo")))
        calls = load(self.h).window_calls
        self.assertEqual(len(calls), 2)
        c = calls[0]
        self.assertEqual((c.input, c.output, c.reasoning, c.cache_read, c.effort), (1000, 15, 5, 2000, "high"))
        self.assertEqual({x.kind for x in calls}, {"main", "subagent"})
        self.assertEqual({x.session_id for x in calls}, {"ses-1"})

    def test_unknown_schema_is_skipped_with_note(self):
        self.h.opencode_db([], schema="other")
        L = load(self.h)
        self.assertIn("opencode: unsupported format", L.quality.notes)


class PiTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_reads_usage_and_thinking_level(self):
        self.h.pi_file([
            {"type": "session", "id": "pi-1", "cwd": "/Users/tester/repo", "timestamp": iso(DAY)},
            {"type": "thinking_level_change", "thinkingLevel": "medium", "timestamp": iso(DAY)},
            {"type": "message", "id": "a1", "timestamp": iso(DAY, 12, 1), "message": {
                "role": "assistant", "model": "gpt-6.1-sol", "provider": "openai", "responseId": "r1",
                "content": [{"type": "text", "text": SECRET}],
                "usage": {"input": 10, "output": 100, "reasoning": 40, "cacheRead": 1000, "cacheWrite": 200,
                          "cost": {"total": 99}}}},
        ])
        c = load(self.h).window_calls[0]
        self.assertEqual((c.input, c.output, c.cache_read, c.cw5, c.effort, c.session_id),
                         (10, 100, 1000, 200, "medium", "pi-1"))
        self.assertAlmostEqual(c.usd, (10 * 2 + 100 * 10 + 1000 * 0.1 + 200 * 2.5) / 1e6, places=12)


class GeminiTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_token_split_matches_the_reference_rules(self):
        self.h.gemini_file([
            Home.gemini_meta(),
            Home.gemini_msg(iso(DAY), "g1", inp=15000, out=200, cached=10000, thoughts=900, tool=7),
            # total that does not include `cached` in input: input is already uncached
            Home.gemini_msg(iso(DAY, 12, 1), "g2", inp=500, out=10, cached=100, total=610),
        ])
        a, b = load(self.h).window_calls
        self.assertEqual((a.input, a.output, a.reasoning, a.cache_read, a.cw5), (5007, 1100, 900, 10000, 0))
        self.assertEqual((b.input, b.output, b.cache_read), (500, 10, 100))
        self.assertEqual((a.cwd, a.session_id, a.kind, a.provider), ("/Users/tester/repo", "gem-1", "main", "other"))
        self.assertAlmostEqual(a.usd, (5007 * 2.0 + 1100 * 12.0 + 10000 * 0.2) / 1e6, places=12)

    def test_reappended_message_and_migrated_legacy_json_count_once(self):
        first = Home.gemini_msg(iso(DAY), "g1", out=5)
        del first["tokens"]
        final = Home.gemini_msg(iso(DAY), "g1", inp=1000, out=50)
        self.h.gemini_file([Home.gemini_meta(), first, final])
        legacy = dict(Home.gemini_meta(), messages=[final])
        self.h.gemini_file(legacy, name="session-2026-12-01T10-00-abcd1234.json")
        calls = load(self.h).window_calls
        self.assertEqual([(c.input, c.output) for c in calls], [(1000, 50)])

    def test_subagent_groups_with_parent_session(self):
        self.h.gemini_file([Home.gemini_meta("child-1", kind="subagent"),
                            Home.gemini_msg(iso(DAY), "s1", model="gemini-3.8-flash", inp=100, out=1)],
                           name="child-1.jsonl", parent="gem-1")
        c = load(self.h).window_calls[0]
        self.assertEqual((c.kind, c.session_id), ("subagent", "gem-1"))

    def test_no_project_root_and_logs_array(self):
        self.h.gemini_file([Home.gemini_meta(), Home.gemini_msg(iso(DAY), "g1", model="gemini-3-flash", inp=1)],
                           project="0123abcd", root=None)
        with open(self.h.path(".gemini", "tmp", "0123abcd", "logs.json"), "w") as fh:
            fh.write('[{"type": "user", "message": "%s"}]' % SECRET)
        L = load(self.h)
        c = L.window_calls[0]
        self.assertIsNone(c.cwd)
        self.assertIn("cwd", c.missing)
        self.assertEqual(L.quality.unpriced, {"gemini-3-flash": 1})


class AntigravityTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_generation_and_its_steps_are_one_call(self):
        t = epoch(DAY, 12)
        self.h.antigravity_db("conv-1", gens=[(0, ag_generation(
            ag_usage(inp=100, total_out=30, cr=5000, reasoning=10, visible=20, response_id="r1"),
            ts=t, display="Gemini 3.8 Flash (High)", steps=[0]))],
            steps=[(0, ag_step(ag_usage(inp=100, total_out=35, cr=5000, reasoning=10, visible=25,
                                        response_id="r1"), ts=t + 1, model_enum=1318))])
        self.h.antigravity_summaries([("conv-1", "/Users/tester/repo", None, "cli")])
        L = load(self.h)
        c, = L.window_calls
        self.assertEqual((c.input, c.output, c.reasoning, c.cache_read, c.cw5), (100, 35, 10, 5000, 0))
        self.assertEqual((c.model, c.effort, c.cwd, c.session_id, c.kind, c.originator),
                         ("gemini-3.8-flash", "high", "/Users/tester/repo", "conv-1", "main", "cli"))
        self.assertEqual(c.ts, t)
        self.assertAlmostEqual(c.usd, (100 * 0.75 + 35 * 3.75 + 5000 * 0.075) / 1e6, places=12)

    def test_child_conversation_and_unknown_model(self):
        self.h.antigravity_db("conv-2", gens=[(0, ag_generation(ag_usage(model_enum=999, inp=5, total_out=1),
                                                                ts=epoch(DAY)))])
        self.h.antigravity_summaries([("conv-2", None, "conv-1", "")])
        L = load(self.h)
        c, = L.window_calls
        self.assertEqual((c.kind, c.session_id, c.cwd, c.model), ("subagent", "conv-1", None, "antigravity-model-999"))
        self.assertIsNone(c.usd)
        self.assertIn("cwd", c.missing)

    def test_install_without_conversations_is_not_a_harness(self):
        os.makedirs(self.h.path(".gemini", "antigravity-cli", "conversations"))
        self.h.cc_file()
        self.h.write_lines(self.h.cc_file(), [Home.cc_assistant(iso(DAY), "m1", out=1)])
        self.assertEqual(load(self.h).harnesses, ["claude_code"])

    def test_other_databases_are_skipped_or_noted(self):
        d = self.h.path(".gemini", "antigravity", "conversations")
        os.makedirs(d)
        import sqlite3
        con = sqlite3.connect(os.path.join(d, "empty.db"))
        con.close()
        con = sqlite3.connect(os.path.join(d, "odd.db"))
        con.execute("create table steps (idx integer, metadata blob)")
        con.commit()
        con.close()
        with open(os.path.join(d, "broken.db"), "wb") as fh:
            fh.write(b"not sqlite " + SECRET.encode())
        L = load(self.h)
        self.assertEqual(L.window_calls, [])
        self.assertEqual(L.harnesses, ["antigravity"])
        self.assertEqual(L.quality.lines_skipped, 2)
        self.assertIn("antigravity: a conversation database could not be read", L.quality.notes)


class AmpTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_replayed_event_and_copied_thread_count_once(self):
        ev = Home.amp_event("e1", iso(DAY), inp=100, out=10, to=1)
        thread = {"id": "T-1", "usageLedger": {"events": [ev, ev]},
                  "messages": [Home.amp_message(1, {"cacheReadInputTokens": 50})]}
        self.h.amp_thread(thread)
        self.h.amp_thread(thread, name="T-1-copy")
        c, = load(self.h).window_calls
        self.assertEqual((c.input, c.output, c.cache_read, c.session_id, c.kind), (100, 10, 50, "T-1", "main"))
        self.assertAlmostEqual(c.usd, (100 * 4.0 + 10 * 20.0 + 50 * 0.2) / 1e6, places=12)

    def test_tokens_without_a_class_are_not_priced(self):
        self.h.amp_thread({"id": "T-2", "usageLedger": {"events": [
            Home.amp_event("e1", iso(DAY), total=500),
            Home.amp_event("e2", iso(DAY, 12, 1), inp=100, out=10, total=200),
            dict(Home.amp_event("e3", iso(DAY, 12, 2), inp=5), model=None),
        ]}, "messages": []})
        L = load(self.h)
        c, = L.window_calls
        self.assertEqual((c.input, c.output, c.tokens), (100, 10, 110))
        self.assertIn("token split", c.missing)
        self.assertEqual(L.quality.records_skipped, {"tokens without a class": 1, "model": 1})

    def test_thread_without_id_is_skipped(self):
        self.h.amp_thread({"messages": [Home.amp_message(1, {"model": "claude-opus-5-5", "inputTokens": 5,
                                                             "timestamp": iso(DAY)})]}, name="T-none")
        L = load(self.h)
        self.assertEqual(L.window_calls, [])
        self.assertEqual(L.quality.records_skipped, {"thread id": 1})


class CopilotTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_usage_record_is_one_call_with_uncached_input(self):
        self.h.copilot_session("ses-1", [
            Home.copilot_start(iso(DAY), "ses-1"),
            Home.copilot_record(iso(DAY, 12, 1), "r1", model="claude-opus-4.6-1m-internal", inp=100, out=50,
                                cr=10, cw=20, reasoning=5, source="ses-1", seq=1),
        ], client="vscode-agent-host")
        c, = load(self.h).window_calls
        self.assertEqual((c.model, c.input, c.output, c.reasoning, c.cache_read, c.cw5),
                         ("claude-opus-4-6", 70, 50, 5, 10, 20))
        self.assertEqual((c.cwd, c.branch, c.originator, c.session_id), ("/Users/tester/repo", "feat/x",
                                                                         "vscode-agent-host", "ses-1"))
        self.assertAlmostEqual(c.usd, 0.00173, places=9)     # ccusage's documented example

    def test_cumulative_shutdowns_become_intervals(self):
        self.h.copilot_session("ses-old", [
            Home.copilot_shutdown(iso(DAY, 9), "sd1", {"gpt-6.1-sol": (100, 10, 0, 0, 0, 1)}),
            Home.copilot_shutdown(iso(DAY, 10), "sd2", {"gpt-6.1-sol": (250, 25, 0, 0, 0, 2)}),
        ])
        a, b = load(self.h).window_calls
        self.assertEqual([(a.input, a.output), (b.input, b.output)], [(100, 10), (150, 15)])
        self.assertIn("per-call usage", b.missing)

    def test_watermarked_snapshots_and_copied_records_are_not_counted_twice(self):
        rec = Home.copilot_record(iso(DAY, 12), "r1", inp=100, out=1, source="ses-a", seq=1)
        self.h.copilot_session("ses-a", [rec, Home.copilot_shutdown(
            iso(DAY, 13), "sd", {"claude-sonnet-4.6": (999, 99, 0, 0, 0, 5)}, watermarks={"ses-a": 1})])
        self.h.copilot_session("ses-b", [dict(rec, id="r1-copy")])
        c, = load(self.h).window_calls
        self.assertEqual((c.input, c.session_id), (100, "ses-a"))


if __name__ == "__main__":
    unittest.main()
