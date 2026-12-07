"""Sources beyond ccusage: Roo Code, OpenHands, Zed, OpenTelemetry intake,
and torn zstd tails (DeepSeek Harness, Codex).

Synthetic fixtures only: made-up ids, paths and numbers, shaped after each
harness's source (see the adapter docstrings). Planted secrets must never
reach a call or the OTel store.
"""
import gzip
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "oracle"))

import synthetic_sources as src  # noqa: E402
from synth import SECRET, Home, epoch, iso, pin_tz  # noqa: E402

from usagectl import cli, otel, traces  # noqa: E402
from usagectl.harnesses import codex  # noqa: E402

SINCE, UNTIL = traces.local_midnight("2026-11-01"), traces.local_midnight("2027-01-01")
STORAGE = "Library/Application Support/Code/User/globalStorage/"


class Base(unittest.TestCase):
    def setUp(self):
        pin_tz()
        self.root = tempfile.mkdtemp(prefix="usagectl-test-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def load(self, harnesses=None, env=None, since=SINCE, until=UNTIL):
        return traces.load(self.root, since, until, harnesses=harnesses, env=env)

    def calls(self, harness, **kw):
        return sorted(self.load([harness], **kw).window_calls, key=lambda c: (c.ts, c.msg_id))

    def classes(self, c):
        return (c.input, c.output, c.reasoning, c.cache_read, c.cw5, c.cw1h)

    def no_secret(self, loaded):
        for c in loaded.calls:
            for v in (c.msg_id, c.session_id, c.cwd, c.model, c.file_key):
                self.assertNotIn(SECRET, str(v))


# ------------------------------------------------------------------ Roo Code

def roo_req(ts_ms, tin, tout, cr, cw, protocol="anthropic", partial=None):
    text = {"apiProtocol": protocol, "tokensIn": tin, "tokensOut": tout, "cacheReads": cr, "cacheWrites": cw,
            "cost": 0.42, "request": SECRET}
    m = {"ts": ts_ms, "type": "say", "say": "api_req_started", "text": json.dumps(text)}
    if partial is not None:
        m["partial"] = partial
    return m


def roo_user(ts_ms, model):
    env = ("<environment_details>\n# Current Mode\n<slug>code</slug>\n<name>Code</name>\n<model>%s</model>\n"
           "</environment_details>" % model)
    return {"role": "user", "ts": ts_ms, "content": [{"type": "text", "text": "fix it " + SECRET},
                                                      {"type": "text", "text": env}]}


class RooCodeTest(Base):
    def task(self, tid, ui, history=None, ext="rooveterinaryinc.roo-cline", base=STORAGE):
        src._write(self.root, base + ext + "/tasks/%s/ui_messages.json" % tid, ui)
        if history is not None:
            src._write(self.root, base + ext + "/tasks/%s/api_conversation_history.json" % tid, history)

    def test_total_input_split_by_release_date_and_protocol(self):
        t = src.ms
        self.task("t-1", [
            roo_req(t("2026-12-02", 9), 10000, 300, 8000, 500),                   # 3.29.5+: tokensIn is the total
            roo_req(t("2026-12-02", 9, 5), 200, 40, 8000, 500),                   # below its cache: already uncached
            roo_req(t("2026-12-02", 9, 6), 50, 5, 0, 0, partial=True),            # still streaming: skipped
        ], [roo_user(t("2026-12-02", 9) - 500, "anthropic/claude-sonnet-4.6")])
        self.task("t-2", [
            roo_req(t("2025-10-20", 9), 300, 20, 8000, 500),                      # before 3.29.5, Anthropic: uncached
            roo_req(t("2025-10-20", 10), 9000, 20, 8000, 500, protocol="openai"),  # before, OpenAI: total
        ], [roo_user(t("2025-10-20", 9) - 500, "gpt-5.2")])
        L = self.load(["roo"], since=traces.local_midnight("2025-10-01"))
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        self.assertEqual([(c.model, self.classes(c)) for c in cs], [
            ("gpt-5.2", (300, 20, 0, 8000, 500, 0)),
            ("gpt-5.2", (500, 20, 0, 8000, 500, 0)),
            ("claude-sonnet-4-6", (1500, 300, 0, 8000, 500, 0)),
            ("claude-sonnet-4-6", (200, 40, 0, 8000, 500, 0)),
        ])
        self.assertEqual(cs[0].session_id, "task:t-2")
        self.assertEqual(L.quality.unpriced, {})
        self.no_secret(L)

    def test_model_follows_the_request_history(self):
        t = src.ms
        self.task("t-3", [roo_req(t("2026-12-03", 9), 100, 10, 0, 0), roo_req(t("2026-12-03", 10), 100, 10, 0, 0),
                          roo_req(t("2026-12-03", 11), 100, 10, 0, 0)],
                  [roo_user(t("2026-12-03", 9) - 100, "claude-haiku-4-5"),
                   roo_user(t("2026-12-03", 10) - 100, "gpt-5.2")])                 # switched mid-task
        self.task("t-4", [roo_req(t("2026-12-03", 12), 100, 10, 0, 0)], [])       # no history: unpriced
        cs = self.calls("roo")
        self.assertEqual([c.model for c in cs], ["claude-haiku-4-5", "gpt-5.2", "gpt-5.2", "?"])
        self.assertIn("model", cs[-1].missing)

    def test_history_without_timestamps_uses_the_last_model(self):
        h = roo_user(0, "claude-haiku-4-5")
        del h["ts"]
        self.task("t-5", [roo_req(src.ms("2026-12-03", 9), 100, 10, 0, 0)], [h])
        (c,) = self.calls("roo")
        self.assertEqual(c.model, "claude-haiku-4-5")

    def test_data_dir_variable_and_other_editors(self):
        other = os.path.join(self.root, "custom")
        src._write(other, "tasks/t-9/ui_messages.json", [roo_req(src.ms("2026-12-03", 9), 100, 10, 0, 0)])
        self.task("t-6", [roo_req(src.ms("2026-12-03", 9), 100, 10, 0, 0)], base=".config/Cursor/User/globalStorage/")
        self.assertEqual([c.session_id for c in self.calls("roo")], ["task:t-6"])
        self.assertEqual([c.session_id for c in self.calls("roo", env={"ROO_CODE_DATA_DIR": other})], ["task:t-9"])

    def test_kilo_extension_follows_roo(self):
        self.task("k-1", [roo_req(src.ms("2026-12-02", 9), 10000, 300, 8000, 500)],
                  [roo_user(src.ms("2026-12-02", 8), "claude-sonnet-4-6")], ext="kilocode.kilo-code")
        (c,) = self.calls("kilo")
        self.assertEqual((c.model, self.classes(c)), ("claude-sonnet-4-6", (1500, 300, 0, 8000, 500, 0)))


# ------------------------------------------------------------------ OpenHands

def oh_usage(rid, prompt, out, cr=0, cw=0, reasoning=0, model="litellm_proxy/anthropic/claude-sonnet-4-6"):
    return {"model": model, "prompt_tokens": prompt, "completion_tokens": out, "cache_read_tokens": cr,
            "cache_write_tokens": cw, "reasoning_tokens": reasoning, "context_window": 200000,
            "per_turn_token": prompt + out, "response_id": rid}


class OpenHandsTest(Base):
    def conv(self, folder, cid, roles, events, kind="Agent", meta=None, cwd="/Users/tester/repo"):
        base = ".openhands/" + folder + "/" + cid
        state = {"id": cid, "agent": {"kind": kind, "llm": {"model": "x", "api_key": SECRET}},
                 "workspace": {"kind": "LocalWorkspace", "working_dir": cwd},
                 "stats": {"usage_to_metrics": dict(
                     (role, {"model_name": "m", "accumulated_cost": 0.1, "costs": [], "response_latencies": [],
                             "token_usages": us}) for role, us in roles.items())}}
        src._write(self.root, base + "/base_state.json", state)
        src._write(self.root, base + "/meta.json", meta or {"id": cid, "title": SECRET})
        for i, (rid, ts) in enumerate(events):
            src._write(self.root, base + "/events/event-%05d-e%d.json" % (i, i),
                       {"id": "e%d" % i, "kind": "ActionEvent", "source": "agent", "timestamp": ts,
                        "llm_response_id": rid, "thought": [{"text": SECRET}]})

    def test_per_call_usage_with_cache_inside_prompt(self):
        self.conv("conversations", "c-1",
                  {"default": [oh_usage("r-1", 12000, 300, cr=0, cw=11000, reasoning=50),
                               oh_usage("r-2", 12500, 200, cr=11000, cw=400),
                               oh_usage("r-3", 900, 20)],                             # no event: not dated
                   "condenser": [oh_usage("r-4", 30000, 1500, model="openai/kimi-k3.1-pro")]},
                  [("r-1", "2026-12-02T10:00:00.100000"), ("r-1", "2026-12-02T10:00:00.200000"),
                   ("r-2", "2026-12-02T10:01:00.000000"), ("r-4", "2026-12-02T10:05:00.000000")])
        L = self.load(["openhands"])
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        self.assertEqual([(c.msg_id, c.model, self.classes(c)) for c in cs], [
            ("r-1", "claude-sonnet-4-6", (1000, 300, 50, 0, 11000, 0)),
            ("r-2", "claude-sonnet-4-6", (1100, 200, 0, 11000, 400, 0)),
            ("r-4", "kimi-k3.1-pro", (30000, 1500, 0, 0, 0, 0)),
        ])
        self.assertEqual(cs[0].ts, epoch("2026-12-02", 10) + 0.1)                 # earliest event, local time
        self.assertEqual((cs[0].session_id, cs[0].cwd), ("c-1", "/Users/tester/repo"))
        self.assertEqual(L.quality.records_skipped, {"timestamp": 1})
        self.assertEqual(L.quality.unpriced, {})
        self.no_secret(L)

    def test_acp_conversations_and_fork_copies(self):
        self.conv("agent-canvas/dev_conversations", "c-acp", {"acp-managed": [oh_usage("r-9", 5000, 50)]},
                  [("r-9", "2026-12-02T11:00:00")], kind="ACPAgent")
        self.conv("conversations", "c-2", {"default": [oh_usage("r-5", 800, 40)]}, [("r-5", "2026-12-02T12:00:00")])
        self.conv("conversations", "c-3", {"default": [oh_usage("r-5", 800, 40), oh_usage("r-6", 700, 30)]},
                  [("r-5", "2026-12-02T12:00:00"), ("r-6", "2026-12-02T12:30:00")],
                  meta={"id": "c-3", "forked_from_conversation_id": "c-2"})
        L = self.load(["openhands"])
        self.assertEqual(sorted(c.msg_id for c in L.window_calls), ["r-5", "r-6"])
        self.assertIn("OpenHands: 1 ACP conversation not read here; the agent it ran logs its own usage",
                      L.quality.notes)

    def test_sub_conversation_counts_under_its_parent(self):
        self.conv("conversations", "c-child", {"default": [oh_usage("r-7", 800, 40)]},
                  [("r-7", "2026-12-02T12:00:00")], meta={"id": "c-child", "parent_conversation_id": "c-root"})
        (c,) = self.calls("openhands")
        self.assertEqual((c.session_id, c.kind), ("c-root", "subagent"))


# ------------------------------------------------------------------ Zed

class ZedTest(Base):
    def db(self, rows, base="Library/Application Support/Zed"):
        p = os.path.join(self.root, base, "threads", "threads.db")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        con = sqlite3.connect(p)
        con.execute("create table threads (id text primary key, summary text not null, updated_at text not null, "
                    "data_type text not null, data blob not null, parent_id text, folder_paths text, "
                    "folder_paths_order text, created_at text)")
        for tid, updated, dtype, data, parent in rows:
            con.execute("insert into threads (id, summary, updated_at, data_type, data, parent_id) "
                        "values (?, ?, ?, ?, ?, ?)", (tid, SECRET, updated, dtype, data, parent))
        con.commit()
        con.close()

    @staticmethod
    def thread(updated, usage, model="claude-sonnet-4-6", provider="zed.dev", speed=None, requests=None):
        d = {"title": SECRET, "messages": [{"User": {"content": [{"Text": SECRET}]}}], "updated_at": updated,
             "cumulative_token_usage": usage, "request_token_usage": requests or {},
             "model": {"provider": provider, "model": model}, "version": "0.3.0"}
        if speed:
            d["speed"] = speed
        return json.dumps(d).encode("utf-8")

    def test_thread_totals(self):
        u = {"input_tokens": 1200, "output_tokens": 900, "cache_creation_input_tokens": 30000,
             "cache_read_input_tokens": 250000}
        rows = [("th-1", iso("2026-12-02", 15), "json", self.thread(iso("2026-12-02", 15), u), None),
                ("th-2", iso("2026-12-02", 16), "json",
                 self.thread(iso("2026-12-02", 16), {"input_tokens": 50, "output_tokens": 5}, model="gpt-5.2",
                             provider="openai", speed="fast"), "th-1"),
                ("th-old", iso("2026-12-02", 17), "json",
                 self.thread(iso("2026-12-02", 17), {}, requests={"u1": {"input_tokens": 9}}), None)]
        self.db(rows)
        L = self.load(["zed"])
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        self.assertEqual([(c.session_id, c.kind, c.model, self.classes(c)) for c in cs], [
            ("th-1", "main", "claude-sonnet-4-6", (1200, 900, 0, 250000, 30000, 0)),
            ("th-1", "subagent", "gpt-5.2", (50, 5, 0, 0, 0, 0)),
        ])
        self.assertIn("per-call usage", cs[0].missing)
        self.assertEqual(cs[1].speed, "fast")
        self.assertEqual(cs[0].ts, epoch("2026-12-02", 15))
        self.assertTrue(any("1 thread saved before Zed kept token totals" in n for n in L.quality.notes))
        self.no_secret(L)

    @unittest.skipUnless(shutil.which("zstd"), "zstd command not installed")
    def test_zstd_rows_and_linux_folder(self):
        raw = self.thread(iso("2026-12-03", 9), {"input_tokens": 10, "output_tokens": 20})
        blob = subprocess.run(["zstd", "-q", "-c"], input=raw, stdout=subprocess.PIPE, check=True).stdout
        self.db([("th-z", iso("2026-12-03", 9), "zstd", blob, None)], base=".local/share/zed")
        (c,) = self.calls("zed")
        self.assertEqual(self.classes(c), (10, 20, 0, 0, 0, 0))


# ------------------------------------------------------------------ torn zstd tails

def zframes(*chunks):
    out = b""
    for ch in chunks:
        out += subprocess.run(["zstd", "-q", "-c"], input=ch.encode("utf-8"), stdout=subprocess.PIPE,
                              check=True).stdout
    return out


@unittest.skipUnless(shutil.which("zstd"), "zstd command not installed")
class TornZstdTest(Base):
    def test_complete_frames(self):
        a, b = zframes("one\n"), zframes("two\n")
        skip = struct.pack("<II", 0x184D2A50, 3) + b"abc"
        self.assertEqual(codex.complete_frames(a + b), len(a + b))
        self.assertEqual(codex.complete_frames(a + skip + b), len(a + skip + b))
        for cut in range(1, len(b)):
            self.assertEqual(codex.complete_frames(a + b[:cut]), len(a))
        self.assertEqual(codex.complete_frames(b"not zstd"), 0)
        self.assertEqual(codex.complete_frames(a[:5]), 0)

    def dsh_events(self):
        return [
            [{"type": "session", "id": "dsh-t", "createdAt": src.ms("2026-12-02", 7), "cwd": "/Users/tester/repo"},
             {"type": "request/header", "seq": 1, "data": {"header": {"config": {"model": "deepseek-v4-pro"}}}},
             {"type": "assistant/message", "seq": 2, "time": src.ms("2026-12-02", 7, 1),
              "data": {"usage": src._dsh_usage(500, 50)}}],
            [{"type": "assistant/message", "seq": 3, "time": src.ms("2026-12-02", 7, 2),
              "data": {"usage": src._dsh_usage(600, 60)}}],
            [{"type": "assistant/message", "seq": 4, "time": src.ms("2026-12-02", 7, 3),
              "data": {"usage": src._dsh_usage(700, 70)}}],
        ]

    def _readers(self):
        out = [("zstd command", mock.patch.object(codex, "_python_zstd", return_value=None))]
        if codex._python_zstd() is not None:
            out.append(("python", mock.patch.object(codex, "_python_zstd", wraps=codex._python_zstd)))
        return out

    def test_dsh_log_cut_mid_frame_keeps_the_frames_before(self):
        frames = [zframes("".join(json.dumps(e) + "\n" for e in chunk)) for chunk in self.dsh_events()]
        data = frames[0] + frames[1] + frames[2][:len(frames[2]) // 2]
        p = os.path.join(self.root, ".dsh/sessions/p/dsh-t/session.jsonl.zstd")
        os.makedirs(os.path.dirname(p))
        with open(p, "wb") as fh:
            fh.write(data)
        for reader, patch in self._readers():
            with patch:
                L = self.load(["dsh"])
            self.assertEqual(sorted(c.input for c in L.window_calls), [500, 600], reader)
            self.assertEqual((L.quality.zst_skipped, L.quality.zst_reader), (0, reader))
            self.assertTrue(any(n.startswith("DeepSeek Harness: 1 compressed log ends in a partial frame")
                                for n in L.quality.notes), L.quality.notes)

    def test_codex_rollout_cut_mid_frame(self):
        fixture = os.path.join(HERE, "fixtures", "codex-rollout.jsonl.zst")
        text = subprocess.run(["zstd", "-dcq", fixture], stdout=subprocess.PIPE, check=True).stdout.decode()
        lines = text.splitlines(True)
        whole = zframes(text)
        d = os.path.join(self.root, ".codex/sessions/2026/12/01")
        os.makedirs(d)
        p = os.path.join(d, "rollout-a.jsonl.zst")
        with open(p, "wb") as fh:                      # all lines in two frames, then a torn third frame
            fh.write(zframes("".join(lines[:3]), "".join(lines[3:])) + whole[:len(whole) - 3])
        os.utime(p, (epoch("2026-12-01"), epoch("2026-12-01")))
        L = self.load(["codex"])
        self.assertEqual(L.quality.zst_skipped, 0)
        self.assertTrue(any(n.startswith("Codex: 1 compressed log ends in a partial frame") for n in L.quality.notes))
        self.assertEqual((len(L.window_calls), sum(c.input for c in L.window_calls)), (2, 150))


# ------------------------------------------------------------------ OpenTelemetry

def jattrs(d):
    out = []
    for k, v in d.items():
        if isinstance(v, bool):
            val = {"boolValue": v}
        elif isinstance(v, int):
            val = {"intValue": str(v)}
        elif isinstance(v, float):
            val = {"doubleValue": v}
        else:
            val = {"stringValue": v}
        out.append({"key": k, "value": val})
    return out


def jlogs(service, records):
    """OTLP JSON ExportLogsServiceRequest: records = [(epoch, attrs, eventName)]."""
    return {"resourceLogs": [{"resource": {"attributes": jattrs({"service.name": service, "user.email": SECRET})},
                              "scopeLogs": [{"scope": {"name": service}, "logRecords": [
                                  {"timeUnixNano": str(int(ts * 1e9)), "eventName": en, "body": {"stringValue": SECRET},
                                   "attributes": jattrs(a)} for ts, a, en in records]}]}]}


def jspans(service, spans):
    """OTLP JSON ExportTraceServiceRequest: spans = [(name, epoch, attrs, span id)]."""
    return {"resourceSpans": [{"resource": {"attributes": jattrs({"service.name": service})},
                               "scopeSpans": [{"scope": {"name": service}, "spans": [
                                   {"traceId": "aa" * 16, "spanId": sid, "name": name,
                                    "startTimeUnixNano": str(int((ts - 1) * 1e9)), "endTimeUnixNano": str(int(ts * 1e9)),
                                    "attributes": jattrs(a)} for name, ts, a, sid in spans]}]}]}


# Minimal protobuf encoder with fixed64 and doubles, for OTLP protobuf bodies.
def _v(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _ld(num, b):
    return _v(num << 3 | 2) + _v(len(b)) + b


def _f64(num, n):
    return _v(num << 3 | 1) + struct.pack("<Q", n)


def pany(v):
    if isinstance(v, bool):
        return _v(2 << 3) + _v(int(v))
    if isinstance(v, int):
        return _v(3 << 3) + _v(v & 0xFFFFFFFFFFFFFFFF)
    if isinstance(v, float):
        return _v(4 << 3 | 1) + struct.pack("<d", v)
    return _ld(1, v.encode("utf-8"))


def pkv(k, v):
    return _ld(1, k.encode("utf-8")) + _ld(2, pany(v))


def plogs(service, records):
    res = b"".join(_ld(1, pkv(k, v)) for k, v in {"service.name": service, "user.email": SECRET}.items())
    recs = b""
    for ts, a, en in records:
        body = _f64(1, int(ts * 1e9)) + _ld(5, pany(SECRET)) + b"".join(_ld(6, pkv(k, v)) for k, v in a.items())
        if en:
            body += _ld(12, en.encode("utf-8"))
        recs += _ld(2, body)
    return _ld(1, _ld(1, res) + _ld(2, recs))


def pspans(service, spans):
    res = _ld(1, pkv("service.name", service))
    out = b""
    for name, ts, a, sid in spans:
        body = (_ld(1, bytes(16)) + _ld(2, sid.encode("utf-8")) + _ld(5, name.encode("utf-8"))
                + _f64(7, int((ts - 1) * 1e9)) + _f64(8, int(ts * 1e9)) + b"".join(_ld(9, pkv(k, v)) for k, v in a.items()))
        out += _ld(2, body)
    return _ld(1, _ld(1, res) + _ld(2, out))


def claude_event(ts, req, session="cc-otel-1", **tok):
    a = {"event.name": "api_request", "event.timestamp": iso_ms(ts), "session.id": session, "model": "claude-opus-5-5",
         "request_id": req, "input_tokens": 10, "output_tokens": 400, "cache_read_tokens": 90000,
         "cache_creation_tokens": 5000, "cost_usd": 0.5, "user.email": SECRET, "prompt": SECRET}
    a.update(tok)
    return (ts, a, "claude_code.api_request")


def codex_event(ts, conv="codex-otel-1"):
    a = {"event.name": "codex.sse_event", "event.kind": "response.completed", "event.timestamp": iso_ms(ts),
         "conversation.id": conv, "model": "gpt-6.1-sol", "slug": "gpt-6.1-sol", "input_token_count": "23250",
         "output_token_count": "95", "cached_token_count": 20000, "cache_write_token_count": 3000,
         "reasoning_token_count": 40, "tool_token_count": "23345", "model_reasoning_effort": "high"}
    return (ts, a, "event otel/src/events/session_telemetry.rs:1189")


def gemini_event(ts, session="gem-otel-1"):
    a = {"event.name": "gemini_cli.api_response", "event.timestamp": iso_ms(ts), "session.id": session,
         "model": "gemini-3.1-pro-preview", "input_token_count": 12000, "output_token_count": 300,
         "cached_content_token_count": 10000, "thoughts_token_count": 120, "total_token_count": 12420,
         "prompt_id": "p-1", "response_text": SECRET}
    return (ts, a, None)


def iso_ms(ts):
    import time as _t
    return _t.strftime("%Y-%m-%dT%H:%M:%S", _t.gmtime(ts)) + ".%03dZ" % int(round((ts % 1) * 1000))


class OtelTest(Base):
    def store(self, recs):
        return otel.append(self.root, recs)

    def test_native_events_per_harness(self):
        t = epoch("2026-12-02", 10)
        recs = otel.usage_records(otel.records_from_json(jlogs("claude-code", [
            claude_event(t, "req-1", cache_creation_5m_tokens=1000, cache_creation_1h_tokens=4000),
            claude_event(t + 60, "req-2")])))
        recs += otel.usage_records(otel.records_from_json(jlogs("codex_exec", [codex_event(t + 120)])))
        recs += otel.usage_records(otel.records_from_json(jlogs("gemini-cli", [gemini_event(t + 180)])))
        self.store(recs)
        L = self.load()
        cs = sorted(L.window_calls, key=lambda c: c.ts)
        self.assertEqual([(c.harness, c.via, c.model, self.classes(c)) for c in cs], [
            ("claude_code", "otel", "claude-opus-5-5", (10, 400, 0, 90000, 1000, 4000)),
            ("claude_code", "otel", "claude-opus-5-5", (10, 400, 0, 90000, 5000, 0)),
            ("codex", "otel", "gpt-6.1-sol", (250, 95, 40, 20000, 3000, 0)),        # input includes both caches
            ("gemini", "otel", "gemini-3.1-pro-preview", (2000, 420, 120, 10000, 0, 0)),  # thoughts billed as output
        ])
        self.assertEqual([c.session_id for c in cs], ["cc-otel-1", "cc-otel-1", "codex-otel-1", "gem-otel-1"])
        self.assertEqual(cs[2].effort, "high")
        self.assertEqual(L.quality.unpriced, {})
        self.assertEqual(L.harnesses, ["otel"])

    def test_store_keeps_usage_only(self):
        t = epoch("2026-12-02", 10)
        self.store(otel.usage_records(otel.records_from_json(jlogs("claude-code", [claude_event(t, "req-1")]))))
        d = otel.store_dir(self.root)
        text = ""
        for n in os.listdir(d):
            with open(os.path.join(d, n)) as fh:
                text += fh.read()
        self.assertNotIn(SECRET, text)
        self.assertNotIn("user.email", text)
        self.assertEqual(set(json.loads(text.splitlines()[0])),
                         {"v", "harness", "service", "kind", "ts", "id", "session", "model", "input", "output",
                          "reasoning", "cache_read", "cw5", "cw1h", "missing"})

    def test_genai_spans_and_agent_spans(self):
        t = epoch("2026-12-02", 11)
        chat = {"gen_ai.operation.name": "chat", "gen_ai.provider.name": "mistral_ai",
                "gen_ai.request.model": "mistral-vibe-cli-latest", "gen_ai.conversation.id": "vibe-1",
                "gen_ai.usage.input_tokens": 5000, "gen_ai.usage.output_tokens": 300,
                "gen_ai.input.messages": SECRET}
        agent = dict(chat, **{"gen_ai.operation.name": "invoke_agent", "gen_ai.usage.input_tokens": 99999})
        cached = {"gen_ai.response.model": "claude-sonnet-4-6", "gen_ai.usage.input_tokens": 10000,
                  "gen_ai.usage.cache_read.input_tokens": 8000, "gen_ai.usage.cache_creation.input_tokens": 1500,
                  "gen_ai.usage.output_tokens": 70, "gen_ai.usage.reasoning.output_tokens": 30,
                  "gen_ai.response.id": "msg-1"}
        recs = otel.usage_records(otel.records_from_json(jspans("mistral-vibe", [
            ("chat mistral-vibe-cli-latest", t, chat, "s1"), ("invoke_agent mistral-vibe", t + 1, agent, "s2")])))
        recs += otel.usage_records(otel.records_from_json(jspans("my-agent", [("chat", t + 2, cached, "s3")])))
        self.store(recs)
        cs = sorted(self.load().window_calls, key=lambda c: c.ts)
        self.assertEqual([(c.harness, c.model, self.classes(c)) for c in cs], [
            ("vibe", "mistral-vibe-cli-latest", (5000, 300, 0, 0, 0, 0)),
            ("otel", "claude-sonnet-4-6", (500, 70, 30, 8000, 1500, 0)),
        ])
        self.assertEqual(cs[0].session_id, "vibe-1")

    def test_native_events_win_over_genai_spans(self):
        t = epoch("2026-12-02", 12)
        span = {"gen_ai.usage.input_tokens": 23250, "gen_ai.usage.output_tokens": 95,
                "gen_ai.usage.cache_read.input_tokens": 20000, "gen_ai.usage.cache_write.input_tokens": 3000}
        self.store(otel.usage_records(otel.records_from_json(jspans("codex_exec", [("handle_responses", t, span, "s")]))))
        self.assertEqual([c.input for c in self.load().window_calls], [250])        # spans alone still count
        self.store(otel.usage_records(otel.records_from_json(jlogs("codex_exec", [codex_event(t)]))))
        L = self.load()
        self.assertEqual([(c.input, c.session_id) for c in L.window_calls], [(250, "codex-otel-1")])
        self.assertTrue(any(n.startswith("OpenTelemetry: 1 GenAI span") for n in L.quality.notes))

    def test_local_logs_win_for_the_same_session(self):
        h = Home()
        shutil.rmtree(h.root, ignore_errors=True)
        h.root = self.root
        t = epoch("2026-12-02", 13)
        h.write_lines(h.cc_file(session="cc-otel-1"), [h.cc_assistant(iso("2026-12-02", 13), "msg-a", session="cc-otel-1", inp=10,
                                                                       out=400, cr=90000, cw5=5000)])
        self.store(otel.usage_records(otel.records_from_json(jlogs("claude-code", [
            claude_event(t, "req-1"),                                          # same session as the log
            claude_event(t + 60, "req-2", session="cc-elsewhere")]))))          # e.g. another machine
        self.store(otel.usage_records(otel.records_from_json(jspans("opencode", [
            ("chat", t, {"gen_ai.usage.input_tokens": 10, "gen_ai.usage.output_tokens": 1}, "s")]))))
        L = self.load()
        got = sorted((c.harness, c.via or "", c.session_id or "") for c in L.window_calls)
        # opencode's OTel call stays: there are no opencode logs here to prefer
        self.assertEqual(got, [("claude_code", "", "cc-otel-1"), ("claude_code", "otel", "cc-elsewhere"),
                               ("opencode", "otel", "")])
        self.assertIn("OpenTelemetry: 1 Claude Code call also in its own logs; counted once, from the logs",
                      L.quality.notes)
        # with opencode logs present, its OTel calls cannot be matched by session and are left out
        h.opencode_db([])
        self.assertNotIn("opencode", [c.harness for c in self.load().window_calls])

    def test_harness_filter_reaches_otel_calls(self):
        t = epoch("2026-12-02", 14)
        self.store(otel.usage_records(otel.records_from_json(jlogs("claude-code", [claude_event(t, "r")]))))
        self.store(otel.usage_records(otel.records_from_json(jlogs("gemini-cli", [gemini_event(t)]))))
        self.assertEqual([c.harness for c in self.load(["gemini"]).window_calls], ["gemini"])
        with self.assertRaises(traces.NoTraces):
            self.load(["droid"])

    def test_protobuf_matches_json(self):
        t = epoch("2026-12-02", 15)
        evs = [claude_event(t, "req-p", cache_creation_5m_tokens=0, cache_creation_1h_tokens=5000)]
        a = otel.decode_body("/v1/logs", plogs("claude-code", evs), "application/x-protobuf", None)
        b = otel.decode_body("/v1/logs", json.dumps(jlogs("claude-code", evs)).encode(), "application/json", None)
        self.assertEqual(a, b)
        self.assertEqual((a[0]["input"], a[0]["cw1h"], a[0]["id"]), (10, 5000, "req-p"))
        spans = [("chat", t, {"gen_ai.request.model": "gpt-5.2", "gen_ai.usage.input_tokens": 100,
                              "gen_ai.usage.output_tokens": 7, "gen_ai.response.id": "resp-1"}, "s")]
        c = otel.decode_body("/v1/traces", gzip.compress(pspans("x", spans)), "application/x-protobuf", "gzip")
        self.assertEqual([(r["model"], r["input"], r["output"], r["id"]) for r in c], [("gpt-5.2", 100, 7, "resp-1")])
        self.assertEqual(otel.decode_body("/v1/metrics", b"\x0a\x00", "application/x-protobuf", None), [])

    def test_collector_file_import(self):
        t = epoch("2026-12-02", 16)
        p = os.path.join(self.root, "export.json.gz")
        lines = [json.dumps(jlogs("claude-code", [claude_event(t, "req-1")])),
                 json.dumps(jspans("vibe-x", [("chat", t, {"gen_ai.usage.input_tokens": 9,
                                                           "gen_ai.usage.output_tokens": 1}, "s")])),
                 "not json"]
        with gzip.open(p, "wt") as fh:
            fh.write("\n".join(lines) + "\n")
        for _ in range(2):                                                         # a second import adds nothing
            rc, out = self.cli(["otel", "import", p, "--dir", self.root])
            self.assertEqual(rc, 0)
        self.assertIn("2 model calls found, 0 new", out)
        self.assertEqual(len(self.load().window_calls), 2)

    def cli(self, argv):
        import io
        out, err = io.StringIO(), io.StringIO()
        rc = cli.main(argv, out=out, err=err, env={"HOME": self.root})
        return rc, out.getvalue()

    def receiver(self):
        """Start `otel serve` on a free port; returns (post, log). post(path,
        body, ctype, enc=None, headers=None) returns the HTTP status."""
        from usagectl import otel_server
        servers = []
        ready = threading.Event()
        import io
        log = io.StringIO()

        def started(httpd):
            servers.append(httpd)
            ready.set()

        th = threading.Thread(target=otel_server.serve, args=(self.root,),
                              kwargs={"port": 0, "out": log, "ready": started}, daemon=True)
        th.start()
        self.assertTrue(ready.wait(5))
        self.addCleanup(servers[0].shutdown)
        port = servers[0].server_address[1]
        import http.client

        def post(path, body, ctype, enc=None, headers=None):
            con = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            h = {"Content-Type": ctype} if ctype is not None else {}
            if enc:
                h["Content-Encoding"] = enc
            h.update(headers or {})
            con.request("POST", path, body=body, headers=h)
            r = con.getresponse()
            r.read()
            con.close()
            return r.status

        post.port = port
        return post, log

    def test_receiver_end_to_end(self):
        post, log = self.receiver()
        t = epoch("2026-12-02", 17)
        self.assertEqual(post("/v1/logs", json.dumps(jlogs("codex_exec", [codex_event(t)])).encode(),
                              "application/json"), 200)
        self.assertEqual(post("/v1/logs", gzip.compress(plogs("claude-code", [claude_event(t, "r-9")])),
                              "application/x-protobuf", "gzip"), 200)
        self.assertEqual(post("/v1/metrics", b"", "application/x-protobuf"), 200)
        self.assertEqual(post("/v1/logs", b"\xff\xff", "application/x-protobuf"), 400)
        self.assertEqual(post("/elsewhere", b"{}", "application/json"), 404)
        self.assertEqual(sorted(c.harness for c in self.load().window_calls), ["claude_code", "codex"])
        self.assertIn("model call", log.getvalue())

    def test_receiver_takes_only_what_an_exporter_sends(self):
        """A web page (DNS rebinding, a 'simple' text/plain POST) or a gzip
        bomb gets nothing stored."""
        post, log = self.receiver()
        t = epoch("2026-12-02", 18)
        good = json.dumps(jlogs("codex_exec", [codex_event(t)])).encode()
        self.assertEqual(post("/v1/logs", good, "text/plain"), 415)
        self.assertEqual(post("/v1/logs", good, "application/x-www-form-urlencoded"), 415)
        self.assertEqual(post("/v1/logs", good, None), 415)
        self.assertEqual(post("/v1/logs", good, "application/json", headers={"Host": "evil.example:4318"}), 403)
        self.assertEqual(post("/v1/logs", good, "application/json", headers={"Host": "127.0.0.1.evil.example"}), 403)
        bomb = gzip.compress(b"\0" * (otel.MAX_DECODED + 1))
        self.assertLess(len(bomb), otel.MAX_BODY)
        self.assertEqual(post("/v1/logs", bomb, "application/x-protobuf", "gzip"), 413)
        self.assertEqual(post("/v1/logs", b"\0", "application/x-protobuf",
                              headers={"Content-Length": str(otel.MAX_BODY + 1)}), 413)   # refused unread
        with self.assertRaises(traces.NoTraces):
            self.load()
        # what exporters do send still works: charset parameter, localhost and [::1] Host names
        self.assertEqual(post("/v1/logs", good, "application/json; charset=utf-8",
                              headers={"Host": "localhost:%d" % post.port}), 200)
        self.assertEqual(post("/v1/logs", gzip.compress(plogs("claude-code", [claude_event(t, "r-h")])),
                              "application/x-protobuf", "gzip", headers={"Host": "[::1]:%d" % post.port}), 200)
        self.assertEqual(sorted(c.harness for c in self.load().window_calls), ["claude_code", "codex"])

    def test_allowed_hosts(self):
        from usagectl import otel_server
        self.assertEqual(otel_server.allowed_hosts("127.0.0.1"), {"127.0.0.1", "localhost", "::1"})
        self.assertEqual(otel_server.allowed_hosts("0.0.0.0"), {"127.0.0.1", "localhost", "::1"})
        self.assertIn("192.168.1.5", otel_server.allowed_hosts("192.168.1.5"))
        self.assertEqual(otel_server.host_name("LocalHost:4318"), "localhost")
        self.assertEqual(otel_server.host_name("[::1]:4318"), "::1")
        self.assertEqual(otel_server.host_name(None), "")

    def test_gunzip_is_bounded(self):
        data = b"x" * 1000
        self.assertEqual(otel.gunzip(gzip.compress(data) + gzip.compress(data)), data * 2)   # two members
        with self.assertRaises(otel.BodyTooLarge):
            otel.gunzip(gzip.compress(data), limit=999)
        self.assertEqual(otel.gunzip(gzip.compress(data), limit=1000), data)
        with self.assertRaises(ValueError):
            otel.gunzip(gzip.compress(data)[:-6])
        with self.assertRaises(ValueError):
            otel.decode_body("/v1/logs", b"\x1f\x8bnot gzip", "application/x-protobuf", None)
        with self.assertRaises(otel.BodyTooLarge):
            otel.decode_body("/v1/logs", b"\0" * (otel.MAX_BODY + 1), "application/x-protobuf", None)

    def test_store_is_private(self):
        import stat
        t = epoch("2026-12-02", 19)
        old = os.umask(0o022)
        try:
            otel.append(self.root, otel.usage_records(otel.records_from_json(jlogs("claude-code",
                                                                                   [claude_event(t, "p")]))))
        finally:
            os.umask(old)
        d = otel.store_dir(self.root)
        self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
        files = os.listdir(d)
        self.assertEqual(len(files), 1)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, files[0])).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()


# ------------------------------------------------------------------ reports over the new sources

class ReportsTest(Base):
    """The period, session, blocks and causes reports take every new source,
    OTel calls included, and their rows add up to what load() read."""

    def build(self):
        t = src.ms
        RooCodeTest.task(self, "t-1", [roo_req(t("2026-12-02", 9), 10000, 300, 8000, 500)],
                         [roo_user(t("2026-12-02", 8), "claude-sonnet-4-6")])
        OpenHandsTest.conv(self, "conversations", "c-1", {"default": [oh_usage("r-1", 12000, 300, cw=11000)]},
                           [("r-1", "2026-12-02T10:00:00")],
                           cwd="/Users/tester/.openhands/agent-canvas/workspaces/automation-runs/run-1")
        ZedTest.db(self, [("th-1", iso("2026-12-02", 15), "json",
                           ZedTest.thread(iso("2026-12-02", 15), {"input_tokens": 1200, "output_tokens": 900}), None)])
        e = epoch("2026-12-02", 11)
        otel.append(self.root, otel.usage_records(otel.records_from_json(jlogs("claude-code", [claude_event(e, "q")]))))
        otel.append(self.root, otel.usage_records(otel.records_from_json(jspans("mistral-vibe", [
            ("chat", e, {"gen_ai.request.model": "mistral-vibe-cli-latest", "gen_ai.usage.input_tokens": 700,
                         "gen_ai.usage.output_tokens": 70, "gen_ai.conversation.id": "v-1"}, "s")]))))

    def run_json(self, *argv):
        import io
        out, err = io.StringIO(), io.StringIO()
        rc = cli.main(list(argv) + ["--dir", self.root, "--since", "2026-12-01", "--until", "2026-12-03", "--json"],
                      out=out, err=err, env={"HOME": self.root})
        self.assertEqual(rc, 0, err.getvalue())
        return json.loads(out.getvalue())

    def test_every_report_takes_the_new_sources(self):
        self.build()
        calls = self.load(since=traces.local_midnight("2026-12-01"), until=traces.local_midnight("2026-12-04")).window_calls
        want = {}
        for c in calls:
            want[c.harness] = want.get(c.harness, 0) + c.tokens
        self.assertEqual(set(want), {"roo", "openhands", "zed", "claude_code", "vibe"})
        d = self.run_json("daily", "--by", "harness")
        got = {}
        for row in d["rows"]:
            for b in row["breakdown"]:
                got[b["harness"]] = got.get(b["harness"], 0) + b["total_tokens"]
        self.assertEqual(got, want)
        for report in ("weekly", "monthly", "session", "blocks"):
            self.assertEqual(self.run_json(report)["totals"]["total_tokens"], sum(want.values()), report)
        causes = self.run_json("causes", "--by", "origin")
        self.assertAlmostEqual(causes["total_usd"], sum(c.usd or 0 for c in calls), places=6)
        self.assertIn("openhands/automation", json.dumps(causes["by_origin"]))
