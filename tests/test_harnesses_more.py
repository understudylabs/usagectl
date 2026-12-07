"""Adapters for Droid, Codebuff, Cline, Hermes Agent, Goose, OpenClaw, Kilo
Code, Kimi CLI, Qwen Code, Grok Build, ZCode and DeepSeek Harness, plus the
opencode and data-folder changes that came with them.

Synthetic fixtures only (tests/oracle/synthetic_sources.py and inline
ones): fake ids, fake paths, no real traces. Totals per source are checked
against ccusage 20.1.2 in tests/test_oracle_synthetic.py; these tests pin
single calls, dedupe and the cases where we deliberately differ.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "oracle"))

import synthetic_sources as src  # noqa: E402
from synth import SECRET, Home, epoch, iso, pin_tz  # noqa: E402

from usagectl import traces  # noqa: E402
from usagectl.harnesses import codex  # noqa: E402

SINCE, UNTIL = traces.local_midnight("2026-11-01"), traces.local_midnight("2027-01-01")


class Base(unittest.TestCase):
    def setUp(self):
        pin_tz()
        self.root = tempfile.mkdtemp(prefix="usagectl-test-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def load(self, harness, env=None, home=None):
        return traces.load(home or self.root, SINCE, UNTIL, harnesses=[harness], env=env)

    def calls(self, harness, **kw):
        return sorted(self.load(harness, **kw).window_calls, key=lambda c: (c.ts, c.msg_id))

    def classes(self, c):
        return (c.input, c.output, c.reasoning, c.cache_read, c.cw5 + c.cw1h)

    def no_secret(self, loaded):
        for c in loaded.calls:
            for v in (c.msg_id, c.session_id, c.cwd, c.model, c.file_key):
                self.assertNotIn(SECRET, str(v))


class DroidTest(Base):
    def test_session_totals_with_thinking_billed_as_output(self):
        src.build_droid(self.root)
        L = self.load("droid")
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        self.assertEqual(len(cs), 2)
        a, b = cs
        self.assertEqual((a.model, self.classes(a)), ("claude-sonnet-4-6", (1200, 450, 150, 50000, 4000)))
        self.assertEqual(a.session_id, "d-1")
        self.assertIn("per-call usage", a.missing)
        # model from the sidecar transcript, custom: prefix and [..] dropped
        self.assertEqual((b.model, self.classes(b)), ("gpt-5.2", (800, 90, 0, 7000, 0)))
        self.assertEqual(L.quality.unpriced, {})
        self.no_secret(L)

    def test_total_above_the_classes_is_not_billed(self):
        src._write(self.root, ".factory/sessions/x/d-9.settings.json", {
            "model": "gpt-5.2", "providerLockTimestamp": iso("2026-12-02"),
            "tokenUsage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 100}})
        (c,) = self.calls("droid")
        self.assertEqual(c.tokens, 15)
        self.assertIn("token split", c.missing)

    def test_env_relocates_the_sessions_folder(self):
        other = os.path.join(self.root, "elsewhere")
        src._write(other, "s/d-5.settings.json", {"model": "gpt-5.2", "providerLockTimestamp": iso("2026-12-02"),
                                                  "tokenUsage": {"inputTokens": 3, "outputTokens": 1}})
        self.assertEqual(len(self.calls("droid", env={"DROID_SESSIONS_DIR": os.path.join(other, "s")})), 1)
        with self.assertRaises(traces.NoTraces):
            self.load("droid")                     # without the variable: nothing under ~/.factory


class CodebuffTest(Base):
    def test_usage_sources_and_last_copy_wins(self):
        src.build_codebuff(self.root)
        cs = self.calls("codebuff")
        by = dict((c.msg_id.rsplit(":", 1)[-1] if ":m" in c.msg_id else c.model, c) for c in cs)
        self.assertEqual(len(cs), 4)
        self.assertEqual(self.classes(by["m1"]), (900, 150, 0, 6000, 700))     # the later copy
        self.assertEqual(by["m1"].model, "claude-sonnet-4-6")
        self.assertEqual((by["m2"].model, self.classes(by["m2"])), ("gpt-5.2", (400, 60, 0, 100, 0)))
        self.assertEqual(by["m2"].ts, epoch("2026-12-02", 11, 20, 30))         # dated by the chat id (UTC)
        self.assertEqual((by["m3"].model, self.classes(by["m3"])), ("gemini-2.5-pro", (300, 40, 0, 2000, 0)))
        self.assertTrue(by["m1"].session_id.startswith("manicode/repo/"))
        self.assertIn("claude-haiku-4-5", by)


class ClineTest(Base):
    def test_extension_and_cli_records(self):
        src.build_cline(self.root)
        L = self.load("cline")
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        got = [(c.session_id.split(":")[0], c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("task", "claude-sonnet-4-6", (30, 400, 0, 9000, 1200)),
            ("task", "gpt-5.2", (700, 80, 0, 300, 0)),                      # partial, model-less, unknown skipped
            ("task", "claude-haiku-4-5", (20, 60, 0, 1000, 0)),              # Cursor's globalStorage (Linux path)
            ("cli", "claude-sonnet-4-6", (500, 200, 0, 3000, 1500)),         # input minus both cache classes
            ("cli", "gpt-5.2", (500, 30, 0, 400, 0)),                       # ISO timestamp
            ("task", "claude-sonnet-4-6", (15, 25, 0, 500, 0)),              # older CLI data/tasks layout
        ])
        self.no_secret(L)

    def test_cline_data_dir_replaces_the_defaults(self):
        src.build_cline(self.root)
        cs = self.calls("cline", env={"CLINE_DATA_DIR": os.path.join(self.root, ".cline")})
        self.assertEqual(sorted(c.session_id.split(":")[0] for c in cs), ["cli", "cli", "task"])


class HermesTest(Base):
    def test_one_record_per_session_reasoning_inside_output(self):
        src.build_hermes(self.root)
        cs = self.calls("hermes")
        self.assertEqual([(c.session_id, self.classes(c)) for c in cs],
                         [("h-1", (3000, 900, 200, 40000, 5000)), ("h-2", (800, 120, 60, 0, 0))])
        self.assertIn("per-call usage", cs[0].missing)


class GooseTest(Base):
    def test_accumulated_totals_and_timestamps(self):
        src.build_goose(self.root)
        cs = self.calls("goose")
        self.assertEqual([(c.session_id, c.model, self.classes(c)) for c in cs],
                         [("g-1", "claude-sonnet-4-6", (20000, 2000, 0, 0, 0)),
                          ("g-2", "gpt-5.2", (900, 50, 0, 0, 0))])
        self.assertEqual(cs[0].ts, epoch("2026-12-02", 10, 30))                 # 09:30 UTC
        self.assertEqual(cs[0].cwd, "/Users/tester/repo")


class OpenClawTest(Base):
    def test_model_state_copies_and_migrated_events(self):
        src.build_openclaw(self.root)
        L = self.load("openclaw")
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        got = [(c.session_id, c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("old-1", "claude-sonnet-4-6", (10, 40, 0, 500, 0)),            # the ~/.clawdbot folder
            ("oc-1", "claude-sonnet-4-6", (20, 300, 0, 12000, 800)),         # reset copy counted once
            ("oc-1", "gpt-5.2", (700, 90, 0, 2000, 0)),                      # JSONL copy of a database event
            ("oc-1", "claude-haiku-4-5", (50, 5, 0, 0, 0)),
            ("db-1", "claude-sonnet-4-6", (400, 60, 0, 9000, 300)),           # dated by created_at
            ("db-1", "claude-sonnet-4-6", (30, 20, 0, 0, 0)),                 # same event id once
        ])
        self.no_secret(L)


class KiloTest(Base):
    def test_cli_database(self):
        src.build_kilo(self.root)
        cs = self.calls("kilo")
        got = [(c.msg_id, c.model, c.kind, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("km-1", "claude-sonnet-4-6", "main", (25, 310, 0, 15000, 900)),
            ("km-2", "gpt-5.2", "main", (1500, 320, 120, 500, 0)),            # reasoning billed as output
            ("km-3", "claude-haiku-4-5", "subagent", (60, 30, 0, 0, 0)),
        ])
        self.assertEqual(cs[0].cwd, "/Users/tester/repo")

    def test_vscode_extension_tasks(self):
        ext = "Library/Application Support/Code/User/globalStorage/kilocode.kilo-code"
        src._write(self.root, ext + "/tasks/t-1/ui_messages.json", [
            src._api_req(src.ms("2026-12-02", 9), "claude-sonnet-4-6", 40, 500, 7000, 300),
            src._api_req(src.ms("2026-12-02", 9, 1), None, 10, 20, 0, 0)])       # no modelInfo: still counted
        src._write(self.root, ".config/VSCodium/User/globalStorage/kilocode.kilo-code/tasks/t-2/ui_messages.json",
                   [src._api_req(src.ms("2026-12-03", 9), "gpt-5.2", 5, 6, 0, 0)])
        L = self.load("kilo")
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        self.assertEqual([(c.model, self.classes(c)) for c in cs],
                         [("claude-sonnet-4-6", (40, 500, 0, 7000, 300)), ("?", (10, 20, 0, 0, 0)),
                          ("gpt-5.2", (5, 6, 0, 0, 0))])
        self.assertIn("model", cs[1].missing)
        self.assertEqual(L.quality.unpriced, {"?": 1})


class KimiTest(Base):
    def test_turn_records_legacy_updates_and_copies(self):
        src.build_kimi(self.root)
        cs = self.calls("kimi")
        got = [(c.session_id, c.kind, c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("k-sess-1", "main", "kimi-for-coding", (1200, 340, 0, 18000, 0)),   # duplicate line once
            ("k-sess-1", "main", "kimi-for-coding", (300, 45, 0, 4000, 2000)),   # default model
            ("k-sess-1", "subagent", "kimi-k2.5", (100, 20, 0, 1000, 0)),
            ("k-sess-2", "main", "kimi-k2.6", (800, 70, 0, 6000, 0)),            # copy without output dropped
        ])

    def test_kimi_for_coding_is_priced_by_date(self):
        prices = traces.Prices()
        old = traces.Call("kimi", "a", epoch("2026-04-01"), "kimi-for-coding", input=1000000)
        new = traces.Call("kimi", "b", epoch("2026-05-01"), "kimi-for-coding", input=1000000)
        self.assertAlmostEqual(sum(prices.price(old)), 0.5)
        self.assertAlmostEqual(sum(prices.price(new)), 0.95)


class QwenTest(Base):
    def test_thoughts_and_archived_copies(self):
        src.build_qwen(self.root)
        cs = self.calls("qwen")
        got = [(c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("qwen3-coder-plus", (3000, 300, 0, 9000, 0)),
            ("qwen3-coder-plus", (4000, 150, 50, 1000, 0)),       # thoughts outside candidates: billed
            ("qwen3-coder-flash", (3000, 220, 0, 0, 0)),          # thoughts inside candidates: not again
            ("qwen3-coder-plus", (700, 40, 0, 0, 0)),
        ])
        self.assertEqual(cs[0].cwd, "/Users/tester/repo")

    def test_output_is_never_inferred_from_the_total(self):
        # ccusage would bill total - prompt = 90 output tokens here
        src._write(self.root, ".qwen/projects/p/chats/s.jsonl", [
            {"type": "assistant", "sessionId": "s", "timestamp": iso("2026-12-02"), "model": "qwen3-coder-plus",
             "usageMetadata": {"promptTokenCount": 1000, "cachedContentTokenCount": 200, "totalTokenCount": 1090}}])
        (c,) = self.calls("qwen")
        self.assertEqual(self.classes(c), (800, 0, 0, 200, 0))
        self.assertIn("token split", c.missing)


class GrokTest(Base):
    def test_turns_per_model_and_event_dedupe(self):
        src.build_grok(self.root)
        cs = self.calls("grok")
        got = [(c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("grok-4.3", (1000, 100, 0, 1000, 0)),
            ("grok-4.5", (4000, 800, 300, 24000, 0)),              # -build priced as the base model
            ("grok-4.5", (1500, 150, 0, 4000, 500)),              # summary's current model; cache write carved out
        ])
        self.assertEqual(cs[0].cwd, "/Users/tester/repo")
        self.assertEqual(cs[2].ts, epoch("2026-12-03", 10, 5))
        self.assertIn("per-call usage", cs[0].missing)


class ZcodeTest(Base):
    def test_completed_rows_with_inclusive_input(self):
        src.build_zcode(self.root)
        cs = self.calls("zcode")
        got = [(c.msg_id, c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("u1", "glm-4.7", (7000, 700, 0, 40000, 3000)),
            ("u2", "glm-4.7", (1200, 80, 0, 0, 0)),
            ("u4", "deepseek-v4-flash", (1000, 100, 0, 3000, 0)),   # the failed row is not counted
        ])
        self.assertEqual(cs[0].cwd, "/Users/tester/repo")

    def test_glm_cache_writes_are_priced_as_input(self):
        r = traces.Prices().rates(traces.Call("zcode", "x", epoch("2026-12-02"), "glm-4.7"))
        self.assertEqual(r[0], r[3])


class DshTest(Base):
    def test_routes_streams_seeds_and_generations(self):
        src.build_dsh(self.root, compress=False)
        cs = self.calls("dsh")
        got = [(c.session_id, c.model, self.classes(c)) for c in cs]
        self.assertEqual(got, [
            ("dsh-1", "deepseek-v4-flash", (400, 50, 0, 3000, 0)),      # no time: the header's createdAt
            ("dsh-1", "deepseek-v4-pro", (1200, 300, 0, 8000, 0)),      # repeated seq once; v2 log only
            ("dsh-1", "deepseek-v4-pro", (900, 120, 0, 7000, 64)),      # last usage chunk of the stream
            ("dsh-1", "deepseek-v4-flash", (30000, 900, 0, 0, 0)),      # compaction summary
            ("dsh-2", "deepseek-v4-pro", (700, 70, 0, 0, 0)),           # after the inherited end-seed
        ])

    @unittest.skipUnless(codex.zstd_reader(), "no zstd reader")
    def test_compressed_log(self):
        src.build_dsh(self.root, compress=True)
        L = self.load("dsh")
        self.assertIn(("dsh-2", 770), [(c.session_id, c.tokens) for c in L.window_calls])
        self.assertEqual(L.quality.zst_skipped, 0)

    def test_output_is_never_inferred_from_the_total(self):
        src._write(self.root, ".dsh/sessions/p/s/session.jsonl", [
            {"type": "session", "id": "s", "createdAt": src.ms("2026-12-02")},
            {"type": "request/header", "seq": 1, "data": {"header": {"config": {"model": "deepseek-v4-pro"}}}},
            {"type": "assistant/message", "seq": 2, "data": {"usage": {"inputTokens": 100, "totalTokens": 160}}}])
        (c,) = self.calls("dsh")
        self.assertEqual(self.classes(c), (100, 0, 0, 0, 0))
        self.assertIn("token split", c.missing)


class OpencodeMoreTest(Base):
    def _db(self, path, rows, sessions=(("s-1", None, None, None, "/Users/tester/repo"),), parts=()):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        con = sqlite3.connect(path)
        con.execute("create table session_v2 (id text primary key, parent_id text, fork_session_id text, "
                    "fork_boundary text, directory text)")
        con.execute("create table session_message (id text primary key, session_id text, type text, seq integer, "
                    "time_created integer, data text)")
        con.execute("create table session_part (id text, message_id text, ordinal integer, data text)")
        con.executemany("insert into session_v2 values (?,?,?,?,?)", sessions)
        con.executemany("insert into session_message values (?,?,?,?,?,?)",
                        [(i, s, t, q, ts, json.dumps(d)) for i, s, t, q, ts, d in rows])
        con.executemany("insert into session_part values (?,?,?,?)", parts)
        con.commit()
        con.close()

    @staticmethod
    def msg(ts, inp, out, provider="anthropic", model="claude-sonnet-4-6", **extra):
        d = {"model": {"id": model, "providerID": provider}, "time": {"created": ts},
             "tokens": {"input": inp, "output": out, "reasoning": 0, "cache": {"read": 0, "write": 0}}}
        d.update(extra)
        return d

    def test_compaction_rows_forks_and_channel_db(self):
        t = src.ms("2026-12-02", 9)
        rows = [("m1", "s-1", "assistant", 1, t, self.msg(t, 100, 10)),
                ("m2", "s-1", "assistant", 2, t + 1000, self.msg(t + 1000, 200, 20)),
                ("c1", "s-1", "compaction", 3, t + 2000, self.msg(t + 2000, 5000, 300)),
                # a fork through m2: f1 and f2 are copies of the parent's rows, f3 is its own
                ("f1", "s-2", "assistant", 1, t, self.msg(t, 100, 10)),
                ("f2", "s-2", "assistant", 2, t + 1000, self.msg(t + 1000, 200, 20)),
                ("f3", "s-2", "assistant", 4, t + 5000, self.msg(t + 5000, 7, 1)),
                ("x1", "s-1", "assistant", 5, t + 6000, dict(self.msg(t + 6000, 9, 9), model={"id": "gpt-5.2"}))]
        sessions = [("s-1", None, None, None, "/Users/tester/repo"),
                    ("s-2", None, "s-1", json.dumps({"type": "through", "messageID": "m2"}), "/Users/tester/repo")]
        # no opencode.db: the channel database is read
        self._db(os.path.join(self.root, ".local/share/opencode/opencode-beta.db"), rows, sessions)
        cs = self.calls("opencode")
        self.assertEqual(sorted(c.msg_id for c in cs), ["c1", "f3", "m1", "m2"])   # x1 has no provider

    def test_legacy_json_messages_behind_database_rows(self):
        t = src.ms("2026-12-02", 9)
        self._db(os.path.join(self.root, ".local/share/opencode/opencode.db"),
                 [("m1", "s-1", "assistant", 1, t, self.msg(t, 100, 10))])
        legacy = dict(self.msg(t, 100, 10), id="m1", sessionID="s-1", role="assistant", modelID="claude-sonnet-4-6",
                      providerID="anthropic")
        src._write(self.root, ".local/share/opencode/storage/message/s-1/m1.json", legacy)
        src._write(self.root, ".local/share/opencode/storage/message/s-9/m9.json",
                   dict(legacy, id="m9", sessionID="s-9"))
        cs = self.calls("opencode")
        self.assertEqual(sorted(c.msg_id for c in cs), ["m1", "m9"])

    def test_claude_agent_rows_count_under_claude_code(self):
        t = src.ms("2026-12-02", 9)
        linked = dict(self.msg(t, 100, 10, provider="claude-agent", model="sonnet"),
                      content=[{"type": "text", "native": {"sessionID": "cc-1"}}])
        unlinked = self.msg(t + 1000, 50, 5, provider="claude-agent", model="sonnet")
        self._db(os.path.join(self.root, ".local/share/opencode/opencode.db"),
                 [("m1", "s-1", "assistant", 1, t, linked), ("m2", "s-1", "assistant", 2, t + 1000, unlinked),
                  ("m3", "s-1", "assistant", 3, t + 2000, self.msg(t + 2000, 1, 1, provider="claude-agent",
                                                                 model="sonnet"))],
                 parts=[("p1", "m3", 0, json.dumps({"type": "text"})),
                        ("p2", "m3", 1, json.dumps({"native": {"sessionID": "cc-1"}}))])
        h = Home()
        h.root = self.root
        h.write_lines(h.cc_file(session="cc-1"),
                      [Home.cc_assistant(iso("2026-12-02", 10), "msg_1", inp=100, out=10, session="cc-1")])
        L = traces.load(self.root, SINCE, UNTIL)
        self.assertEqual(sorted((c.harness, c.msg_id) for c in L.window_calls),
                         [("claude_code", "msg_1"), ("opencode", "m2")])
        self.assertTrue(any("claude-agent" in n for n in L.quality.notes))
        # without the Claude Code transcript, opencode keeps them
        shutil.rmtree(os.path.join(self.root, ".claude"))
        self.assertEqual(len(self.calls("opencode")), 3)


class DataRootTest(Base):
    def test_claude_reads_dot_config_claude_and_claude_config_dir(self):
        h = Home()
        h.root = self.root
        p = os.path.join(self.root, ".config", "claude", "projects", "-Users-tester-repo", "s.jsonl")
        os.makedirs(os.path.dirname(p))
        h.write_lines(p, [Home.cc_assistant(iso("2026-12-02"), "msg_x", inp=5, out=1, session="s")])
        self.assertEqual([c.msg_id for c in self.calls("claude_code")], ["msg_x"])
        other = os.path.join(self.root, "cfg")
        os.makedirs(os.path.join(other, "projects", "p"))
        h.write_lines(os.path.join(other, "projects", "p", "t.jsonl"),
                      [Home.cc_assistant(iso("2026-12-02"), "msg_y", inp=5, out=1, session="t")])
        self.assertEqual([c.msg_id for c in self.calls("claude_code", env={"CLAUDE_CONFIG_DIR": other})], ["msg_y"])
        self.assertEqual([c.msg_id for c in self.calls(
            "claude_code", env={"CLAUDE_CONFIG_DIR": os.path.join(other, "projects")})], ["msg_y"])

    def test_codex_home(self):
        h = Home()
        h.root = os.path.join(self.root, "alt")
        p = h.codex_file()
        h.write_lines(p, h.codex_lines(records=[(iso("2026-12-01"), "resp-1", 100, 50, 0, 10, 0)]))
        alt = os.path.join(self.root, "alt", ".codex")
        self.assertTrue(self.calls("codex", env={"CODEX_HOME": alt}))
        with self.assertRaises(traces.NoTraces):
            self.load("codex")

    def test_env_is_ignored_without_an_environment(self):
        src.build_droid(self.root)
        L = traces.load(self.root, SINCE, UNTIL, harnesses=["droid"])
        self.assertEqual(len(L.window_calls), 2)
        self.assertEqual(traces.env_roots(self.root, "DROID_SESSIONS_DIR", ["x"]), [os.path.join(self.root, "x")])


class SessionTotalsTest(Base):
    def test_cache_writes_of_session_totals_get_no_cause(self):
        from usagectl import attribution
        src.build_droid(self.root)
        b = attribution.attribute(self.load("droid"), attribution.Origins(self.root, orca_db=os.devnull))
        writes = [p for p in b.parts if p.call and p.call.session_id == "d-1" and p.cause not in
                  ("uncached_input", "output", "context_reread")]
        self.assertEqual([(p.cause, p.detail) for p in writes], [("unattributed", "session totals")])
        self.assertAlmostEqual(sum(b.by_cause().values()), b.total)


class RegistryTest(unittest.TestCase):
    def test_every_source_has_a_label_and_an_adapter(self):
        names = [m.NAME for m in traces._adapters()]
        self.assertEqual(len(names), 24)           # 23 harness adapters and the OpenTelemetry store
        # Mistral Vibe is read through OpenTelemetry only.
        self.assertEqual(set(names) | {"vibe"}, set(traces.HARNESS_LABELS))


if __name__ == "__main__":
    unittest.main()
