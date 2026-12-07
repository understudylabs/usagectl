"""Synthetic traces for the sources added after ccusage 20.1.2's README list:
Droid, Codebuff, Cline, Hermes Agent, Goose, OpenClaw, Kilo Code, Kimi CLI,
Qwen Code, Grok Build, ZCode and DeepSeek Harness.

Every value is made up: fake ids, fake paths under /Users/tester, no real
prompts. Each builder covers the source's token classes and its dedupe
rule. Cases where usagectl deliberately differs from ccusage (output that
ccusage infers by subtraction, the Kilo Code extension that ccusage does
not read) are left out here and tested in tests/test_harnesses_more.py.
"""
import json
import os
import shutil
import sqlite3
import subprocess

from synth import SECRET, epoch, iso

# harness -> (folders under HOME mounted read-only, ccusage command)
HARNESSES = {
    "droid": ((".factory/sessions",), "droid"),
    "codebuff": ((".config/manicode", ".config/manicode-dev"), "codebuff"),
    "cline": ((".cline", "Library/Application Support/Code/User/globalStorage/saoudrizwan.claude-dev",
               ".config/Cursor/User/globalStorage/saoudrizwan.claude-dev"), "cline"),
    "hermes": ((".hermes",), "hermes"),
    "goose": ((".local/share/goose",), "goose"),
    "openclaw": ((".openclaw", ".clawdbot"), "openclaw"),
    "kilo": ((".local/share/kilo",), "kilo"),
    "kimi": ((".kimi",), "kimi"),
    "qwen": ((".qwen",), "qwen"),
    "grok": ((".grok",), "grok"),
    "zcode": ((".zcode",), "zcode"),
    "dsh": ((".dsh",), "dsh"),
}


def ms(day, hh=12, mm=0, ss=0):
    return int(epoch(day, hh, mm, ss) * 1000)


def _write(root, rel, content):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        if isinstance(content, str):
            fh.write(content)
        elif isinstance(content, list) and rel.endswith(".jsonl"):
            for rec in content:
                fh.write((rec if isinstance(rec, str) else json.dumps(rec)) + "\n")
        else:
            json.dump(content, fh)
    return p


# ---------------------------------------------------------------- Droid

def build_droid(root):
    base = ".factory/sessions"
    _write(root, base + "/-Users-tester-repo/d-1.settings.json", {
        "model": "claude-sonnet-4-6", "providerLock": "anthropic",
        "providerLockTimestamp": iso("2026-12-02", 9),
        "tokenUsage": {"inputTokens": 1200, "outputTokens": 300, "cacheCreationTokens": 4000,
                       "cacheReadTokens": 50000, "thinkingTokens": 150, "totalTokens": 55650}})
    # model only in the sidecar transcript; custom: prefix and [..] suffix dropped
    _write(root, base + "/-Users-tester-other/d-2.settings.json", {
        "providerLockTimestamp": iso("2026-12-03", 15),
        "tokenUsage": {"inputTokens": 800, "outputTokens": 90, "cacheReadTokens": 7000}})
    _write(root, base + "/-Users-tester-other/d-2.jsonl", [
        {"type": "session_start", "id": "d-2"},
        {"type": "message", "text": "Model: custom:gpt-5.2 [OpenAI] " + SECRET}])
    # no usage: ignored
    _write(root, base + "/-Users-tester-other/d-3.settings.json", {"model": "gpt-5.2"})


# ---------------------------------------------------------------- Codebuff

def build_codebuff(root):
    chat = ".config/manicode/projects/repo/chats/2026-12-02T10-20-30.000Z/chat-messages.json"
    _write(root, chat, [
        {"variant": "user", "content": SECRET, "timestamp": iso("2026-12-02", 10, 20)},
        {"id": "m1", "variant": "ai", "timestamp": iso("2026-12-02", 10, 21), "credits": 3,
         "metadata": {"model": "anthropic/claude-sonnet-4.6",
                      "usage": {"inputTokens": 900, "outputTokens": 120, "cacheReadInputTokens": 6000,
                                "cacheCreationInputTokens": 700, "totalTokens": 7720}}},
        # usage in metadata.codebuff.usage, OpenAI-style names; no message timestamp: the chat id dates it
        {"id": "m2", "variant": "agent",
         "metadata": {"codebuff": {"usage": {"prompt_tokens": 400, "completion_tokens": 60,
                                             "prompt_tokens_details": {"cached_tokens": 100},
                                             "model": "gpt-5.2"}}}},
        # usage only in the run state: the newest assistant entry wins per field
        {"id": "m3", "role": "assistant", "createdAt": iso("2026-12-02", 10, 25),
         "metadata": {"runState": {"sessionState": {"mainAgentState": {"messageHistory": [
             {"role": "assistant", "providerOptions": {"usage": {"inputTokens": 1, "outputTokens": 1}}},
             {"role": "user", "content": SECRET},
             {"role": "assistant", "providerOptions": {"codebuff": {
                 "model": "gemini-2.5-pro", "usage": {"inputTokens": 300, "outputTokens": 40,
                                                      "cacheReadInputTokens": 2000}}}}]}}}}},
        # the same message id again with its final counts: counted once, last wins
        {"id": "m1", "variant": "ai", "timestamp": iso("2026-12-02", 10, 21), "credits": 3,
         "metadata": {"model": "anthropic/claude-sonnet-4.6",
                      "usage": {"inputTokens": 900, "outputTokens": 150, "cacheReadInputTokens": 6000,
                                "cacheCreationInputTokens": 700}}},
    ])
    _write(root, ".config/manicode-dev/projects/other/chats/2026-12-03T08-00-00.000Z/chat-messages.json", [
        {"variant": "ai", "timestamp": iso("2026-12-03", 8, 1),
         "metadata": {"model": "claude-haiku-4-5", "usage": {"input_tokens": 50, "output_tokens": 5}}},
    ])


# ---------------------------------------------------------------- Cline

def _api_req(ts, model, tin, tout, cr, cw, partial=None, provider="anthropic"):
    m = {"ts": ts, "type": "say", "say": "api_req_started",
         "text": json.dumps({"request": SECRET, "tokensIn": tin, "tokensOut": tout,
                             "cacheReads": cr, "cacheWrites": cw, "cost": 0.5})}
    if model is not None:
        m["modelInfo"] = {"modelId": model, "providerId": provider, "mode": "act"}
    if partial is not None:
        m["partial"] = partial
    return m


def build_cline(root):
    ext = "Library/Application Support/Code/User/globalStorage/saoudrizwan.claude-dev"
    _write(root, ext + "/tasks/1764670000000/ui_messages.json", [
        {"ts": ms("2026-12-02", 9), "type": "say", "say": "text", "text": SECRET},
        _api_req(ms("2026-12-02", 9, 1), "claude-sonnet-4-6", 30, 400, 9000, 1200),
        _api_req(ms("2026-12-02", 9, 2), "claude-sonnet-4-6", 10, 99, 0, 0, partial=True),   # streaming
        _api_req(ms("2026-12-02", 9, 3), None, 10, 99, 0, 0),                                 # no model
        _api_req(ms("2026-12-02", 9, 4), "unknown", 10, 99, 0, 0),                            # unknown model
        {"ts": ms("2026-12-02", 9, 5), "type": "say", "say": "deleted_api_reqs",
         "text": json.dumps({"tokensIn": 5000, "tokensOut": 5000, "cacheReads": 0, "cacheWrites": 0})},
        _api_req(ms("2026-12-02", 9, 6), "gpt-5.2", 700, 80, 300, 0, provider="openai"),
    ])
    cur = ".config/Cursor/User/globalStorage/saoudrizwan.claude-dev"
    _write(root, cur + "/tasks/1764750000000/ui_messages.json", [
        _api_req(ms("2026-12-03", 14), "claude-haiku-4-5", 20, 60, 1000, 0)])
    # CLI session transcript: inputTokens include both cache classes
    _write(root, ".cline/data/sessions/cli-1/cli-1.messages.json", {"messages": [
        {"role": "user", "content": SECRET, "ts": ms("2026-12-04", 8)},
        {"role": "assistant", "ts": ms("2026-12-04", 8, 1), "modelInfo": {"id": "claude-sonnet-4-6",
                                                                         "provider": "anthropic"},
         "metrics": {"inputTokens": 5000, "outputTokens": 200, "cacheReadTokens": 3000,
                     "cacheWriteTokens": 1500, "cost": 0.1}},
        {"role": "assistant", "timestamp": "2026-12-04T07:05:00.000Z", "modelInfo": {"id": "gpt-5.2"},
         "metrics": {"inputTokens": 900, "outputTokens": 30, "cacheReadTokens": 400, "cacheWriteTokens": 0}},
        # cache above input: inconsistent, skipped
        {"role": "assistant", "ts": ms("2026-12-04", 8, 9), "modelInfo": {"id": "gpt-5.2"},
         "metrics": {"inputTokens": 10, "outputTokens": 30, "cacheReadTokens": 400, "cacheWriteTokens": 0}},
    ]})
    # older CLI task layout
    _write(root, ".cline/data/tasks/1764900000000/ui_messages.json", [
        _api_req(ms("2026-12-05", 11), "claude-sonnet-4-6", 15, 25, 500, 0)])


# ---------------------------------------------------------------- Hermes

def build_hermes(root):
    p = os.path.join(root, ".hermes", "state.db")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("create table sessions (id text primary key, source text, model text, billing_provider text, "
                "started_at real, ended_at real, message_count integer, input_tokens integer, "
                "output_tokens integer, cache_read_tokens integer, cache_write_tokens integer, "
                "reasoning_tokens integer, estimated_cost_usd real, actual_cost_usd real, title text)")
    rows = [
        ("h-1", "cli", "claude-sonnet-4-6", "anthropic", epoch("2026-12-02", 10), None, 12, 3000, 900, 40000,
         5000, 200, 0.2, None, SECRET),
        ("h-2", "cli", "gpt-5.2", "openai", epoch("2026-12-03", 16, 30), None, 4, 800, 120, 0, 0, 60, None, 0.01,
         "x"),
        ("h-3", "cli", "gpt-5.2", "openai", epoch("2026-12-03", 17), None, 1, 0, 0, 0, 0, 0, None, None, "empty"),
        ("h-4", "cli", "  ", "openai", epoch("2026-12-03", 18), None, 1, 99, 9, 0, 0, 0, None, None, "no model"),
    ]
    con.executemany("insert into sessions values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.execute("create table messages (id integer primary key, session_id text, content text)")
    con.execute("insert into messages values (1, 'h-1', ?)", (SECRET,))
    con.commit()
    con.close()


# ---------------------------------------------------------------- Goose

def build_goose(root):
    p = os.path.join(root, ".local", "share", "goose", "sessions", "sessions.db")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("create table sessions (id text primary key, name text, working_dir text, created_at text, "
                "model_config_json text, provider_name text, total_tokens integer, input_tokens integer, "
                "output_tokens integer, accumulated_total_tokens integer, accumulated_input_tokens integer, "
                "accumulated_output_tokens integer)")
    rows = [
        # accumulated totals win over the last-turn ones
        ("g-1", SECRET, "/Users/tester/repo", "2026-12-02 09:30:00",
         json.dumps({"model_name": "claude-sonnet-4-6", "context_limit": 200000}), "anthropic",
         1100, 1000, 100, 22000, 20000, 2000),
        ("g-2", "x", "/Users/tester/other", iso("2026-12-04", 14),
         json.dumps({"model_name": "gpt-5.2"}), "openai", 950, 900, 50, None, None, None),
        ("g-3", "x", "/Users/tester/other", "2026-12-04 15:00:00", json.dumps({"model_name": "gpt-5.2"}), "openai",
         0, 0, 0, 0, 0, 0),
    ]
    con.executemany("insert into sessions values (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


# ---------------------------------------------------------------- OpenClaw

def _oc_msg(ts_ms, inp, out, cr=0, cw=0, total=None, model=None, eid=None):
    u = {"input": inp, "output": out, "cacheRead": cr, "cacheWrite": cw,
         "totalTokens": total if total is not None else inp + out + cr + cw, "cost": {"total": 0.01}}
    m = {"role": "assistant", "content": [{"type": "text", "text": SECRET}], "usage": u, "timestamp": ts_ms}
    if model:
        m["model"] = model
    rec = {"type": "message", "message": m, "timestamp": iso("2026-12-01", 0)}
    if eid:
        rec["id"] = eid
    return rec


def build_openclaw(root):
    s1 = [
        {"type": "session", "id": "oc-1", "cwd": "/Users/tester/repo"},
        {"type": "model_change", "provider": "anthropic", "modelId": "claude-sonnet-4-6"},
        {"type": "message", "message": {"role": "user", "content": SECRET}},
        _oc_msg(ms("2026-12-02", 10), 20, 300, cr=12000, cw=800, eid="e1"),
        {"type": "custom", "customType": "model-snapshot", "data": {"provider": "openai", "modelId": "gpt-5.2"}},
        _oc_msg(ms("2026-12-02", 10, 5), 700, 90, cr=2000, eid="e2"),
        _oc_msg(ms("2026-12-02", 10, 6), 50, 5, model="claude-haiku-4-5", eid="e3"),
    ]
    _write(root, ".openclaw/agents/main/sessions/oc-1.jsonl", s1)
    # a reset copy of the same session: identical records count once
    _write(root, ".openclaw/agents/main/sessions/oc-1.jsonl.reset.2026-12-03T00-00-00", s1[:4])
    # the former tool name's folder
    _write(root, ".clawdbot/agents/main/sessions/old-1.jsonl", [
        {"type": "model_change", "modelId": "claude-sonnet-4-6"},
        _oc_msg(ms("2026-12-01", 9), 10, 40, cr=500)])
    # 2026.9 database-first store: events keyed by (session, id); oc-1's e2 was migrated here
    p = os.path.join(root, ".openclaw", "agents", "main", "agent", "openclaw-agent.sqlite")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("create table transcript_events (session_id text, seq integer, event_json text, created_at integer)")
    events = [
        ("oc-1", 1, {"type": "model_change", "modelId": "gpt-5.2", "provider": "openai"}, ms("2026-12-02", 10)),
        ("oc-1", 2, _oc_msg(ms("2026-12-02", 10, 5), 700, 90, cr=2000, eid="e2"), ms("2026-12-02", 10, 5)),
        ("db-1", 1, {"type": "model_change", "modelId": "claude-sonnet-4-6"}, ms("2026-12-04", 9)),
        ("db-1", 2, dict(_oc_msg(None, 400, 60, cr=9000, cw=300, eid="x1"),
                         message=dict(_oc_msg(None, 400, 60, cr=9000, cw=300)["message"], timestamp=None),
                         timestamp=None), ms("2026-12-04", 9, 1)),
        ("db-1", 3, _oc_msg(ms("2026-12-04", 9, 2), 30, 20, eid="x2"), ms("2026-12-04", 9, 2)),
        ("db-1", 4, _oc_msg(ms("2026-12-04", 9, 2), 30, 20, eid="x2"), ms("2026-12-04", 9, 2)),   # same event id
    ]
    con.executemany("insert into transcript_events values (?,?,?,?)",
                    [(s, q, json.dumps(e), c) for s, q, e, c in events])
    con.commit()
    con.close()


# ---------------------------------------------------------------- Kilo (CLI database)

def build_kilo(root):
    p = os.path.join(root, ".local", "share", "kilo", "kilo.db")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("create table session (id text primary key, parent_id text, directory text, title text)")
    con.execute("create table message (id text primary key, session_id text, time_created integer, data text)")
    con.executemany("insert into session values (?,?,?,?)", [("k-1", None, "/Users/tester/repo", SECRET),
                                                             ("k-2", "k-1", "/Users/tester/repo", "child")])

    def msg(mid, sid, ts, model, provider, inp, out, reasoning=0, cr=0, cw=0, role="assistant"):
        return {"id": mid, "sessionID": sid, "role": role, "modelID": model, "providerID": provider,
                "time": {"created": ts, "completed": ts + 500}, "cost": 0.02,
                "tokens": {"input": inp, "output": out, "reasoning": reasoning,
                           "cache": {"read": cr, "write": cw}, "total": inp + out + reasoning + cr + cw}}
    rows = [
        ("r1", "k-1", msg("km-1", "k-1", ms("2026-12-02", 11), "claude-sonnet-4-6", "anthropic", 25, 310,
                          cr=15000, cw=900)),
        ("r2", "k-1", msg("km-2", "k-1", ms("2026-12-02", 11, 2), "gpt-5.2", "openai", 1500, 200, reasoning=120,
                          cr=500)),
        ("r3", "k-2", msg("km-3", "k-2", ms("2026-12-02", 11, 3), "claude-haiku-4-5", "anthropic", 60, 30)),
        ("r4", "k-1", msg("km-4", "k-1", ms("2026-12-02", 11, 4), "gpt-5.2", "openai", 9, 9, role="user")),
        # the same message id in a second row: the first one counts
        ("r5", "k-1", msg("km-2", "k-1", ms("2026-12-02", 11, 2), "gpt-5.2", "openai", 1500, 200, reasoning=120,
                          cr=500)),
    ]
    con.executemany("insert into message values (?,?,?,?)",
                    [(rid, sid, json.loads(json.dumps(d))["time"]["created"], json.dumps(d)) for rid, sid, d in rows])
    con.commit()
    con.close()


# ---------------------------------------------------------------- Kimi

def build_kimi(root):
    _write(root, ".kimi/config.json", {"model": "kimi-k2.6"})
    s = ".kimi/sessions/0f0f0f0f/k-sess-1/wire.jsonl"
    rec = {"type": "usage.record", "usageScope": "turn", "time": ms("2026-12-02", 13), "model": "kimi-code/kimi-for-coding",
           "usage": {"inputOther": 1200, "output": 340, "inputCacheCreation": 0, "inputCacheRead": 18000}}
    _write(root, s, [
        {"type": "metadata", "protocol_version": "1"},
        {"message": {"type": "TurnBegin", "payload": {"user_input": SECRET}}, "timestamp": epoch("2026-12-02", 13)},
        rec,
        dict(rec),                                                    # the same record twice: once
        {"type": "usage.record", "usageScope": "step", "time": ms("2026-12-02", 13), "model": "kimi-for-coding",
         "usage": {"inputOther": 999, "output": 999}},              # not a turn: ignored
        {"type": "usage.record", "usageScope": "turn", "time": ms("2026-12-02", 13, 10),
         "usage": {"inputOther": 300, "output": 45, "inputCacheCreation": 2000, "inputCacheRead": 4000}},
    ])
    legacy = {"message": {"type": "StatusUpdate", "payload": {"message_id": "chatcmpl-1", "token_usage": {
        "input_other": 800, "output": 70, "input_cache_creation": 0, "input_cache_read": 6000, "total": 6870}}},
        "timestamp": epoch("2026-12-03", 9, 30) + 0.25}
    lost = json.loads(json.dumps(legacy))
    lost["message"]["payload"]["token_usage"]["output"] = 0          # a copy that lost its output
    _write(root, ".kimi/sessions/0f0f0f0f/k-sess-2/wire.jsonl", [legacy, lost])
    _write(root, ".kimi/sessions/0f0f0f0f/k-sess-1/agents/a-1/wire.jsonl", [
        {"type": "usage.record", "usageScope": "turn", "time": ms("2026-12-02", 13, 20), "model": "kimi-k2.5",
         "usage": {"inputOther": 100, "output": 20, "inputCacheRead": 1000}}])


# ---------------------------------------------------------------- Qwen Code

def _qwen(ts, sid, model, prompt, cand, cached=0, thoughts=0, total=None, cwd="/Users/tester/repo"):
    u = {"promptTokenCount": prompt, "candidatesTokenCount": cand, "cachedContentTokenCount": cached,
         "thoughtsTokenCount": thoughts, "totalTokenCount": total if total is not None else prompt + cand}
    return {"uuid": "u-" + ts, "sessionId": sid, "timestamp": ts, "type": "assistant", "cwd": cwd, "model": model,
            "message": {"role": "model", "parts": [{"text": SECRET}]}, "usageMetadata": u}


def build_qwen(root):
    live = [
        {"sessionId": "q-1", "timestamp": iso("2026-12-02", 8), "type": "user",
         "message": {"role": "user", "parts": [{"text": SECRET}]}},
        _qwen(iso("2026-12-02", 8, 1), "q-1", "qwen3-coder-plus", 12000, 300, cached=9000),
        # Gemini-style: thoughts recorded apart and inside the total
        _qwen(iso("2026-12-02", 8, 2), "q-1", "qwen3-coder-plus", 5000, 100, cached=1000, thoughts=50, total=5150),
        # OpenAI-style: thoughts already inside candidates (total = prompt + candidates)
        _qwen(iso("2026-12-02", 8, 3), "q-1", "qwen3-coder-flash", 3000, 220, thoughts=80, total=3220),
    ]
    _write(root, ".qwen/projects/-Users-tester-repo/chats/q-1.jsonl", live)
    # archived copy of the first calls: counted once
    _write(root, ".qwen/projects/-Users-tester-repo/chats/archive/q-1.jsonl", live[:3])
    _write(root, ".qwen/projects/-Users-tester-repo/chats/q-2.jsonl", [
        _qwen(iso("2026-12-04", 17), "q-2", "qwen3-coder-plus", 700, 40)])


# ---------------------------------------------------------------- Grok Build

def _turn(eid, agent_ms, envelope_s, usage, session="g-sess-1"):
    params = {"sessionId": session, "update": {"sessionUpdate": "turn_completed", "usage": usage}}
    meta = {}
    if eid:
        meta["eventId"] = eid
    if agent_ms:
        meta["agentTimestampMs"] = agent_ms
    if meta:
        params["_meta"] = meta
    return {"jsonrpc": "2.0", "method": "session/update", "timestamp": envelope_s, "params": params}


def _gu(inp, out, cr=0, cw=0, reasoning=0):
    return {"inputTokens": inp, "outputTokens": out, "cachedReadTokens": cr, "cacheCreationTokens": cw,
            "reasoningTokens": reasoning, "costUsdTicks": 1234567890}


def build_grok(root):
    folder = ".grok/sessions/%2FUsers%2Ftester%2Frepo/g-sess-1"
    _write(root, folder + "/summary.json", {"info": {"id": "g-sess-1", "cwd": "/Users/tester/repo"},
                                            "current_model_id": "grok-4.5-build", "title": SECRET})
    t = ms("2026-12-03", 10)
    both = dict(_gu(30000, 900, cr=25000, reasoning=300),
                modelUsage={"grok-4.5-build": _gu(28000, 800, cr=24000, reasoning=300),
                            "grok-4.3-build": _gu(2000, 100, cr=1000)})
    _write(root, folder + "/updates.jsonl", [
        {"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "g-sess-1", "update": {
            "sessionUpdate": "agent_message_chunk", "content": {"text": SECRET}}}},
        _turn("ev-1", t, int(t / 1000), both),
        _turn("ev-1", t, int(t / 1000), both),                         # the same event again: once
        _turn(None, None, int(epoch("2026-12-03", 10, 5)), _gu(6000, 150, cr=4000, cw=500)),   # summary's model
    ])


# ---------------------------------------------------------------- ZCode

def build_zcode(root):
    p = os.path.join(root, ".zcode", "cli", "db", "db.sqlite")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("create table session (id text primary key, directory text, version text, title text)")
    con.execute("create table model_usage (id text primary key, session_id text, started_at integer, "
                "model_id text, provider_id text, status text, input_tokens integer, output_tokens integer, "
                "cache_creation_input_tokens integer, cache_read_input_tokens integer, "
                "computed_total_tokens integer, prompt text)")
    con.execute("insert into session values ('z-1', '/Users/tester/repo', '0.16.3', ?)", (SECRET,))
    rows = [
        ("u1", "z-1", ms("2026-12-02", 15), "glm-4.7", "zai", "completed", 50000, 700, 3000, 40000, 50700, SECRET),
        ("u2", "z-1", ms("2026-12-02", 15, 1), "GLM-4.7", None, "completed", 1200, 80, 0, 0, 1280, None),
        ("u3", "z-1", ms("2026-12-02", 15, 2), "glm-4.7", "zai", "failed", 9999, 9, 0, 0, 0, None),
        ("u4", "z-1", ms("2026-12-02", 15, 3), "deepseek-v4-flash", "custom-1", "completed", 4000, 100, 0, 3000,
         4100, None),
    ]
    con.executemany("insert into model_usage values (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()


# ---------------------------------------------------------------- DeepSeek Harness

def _dsh_usage(inp, out, cr=0, cw=0):
    return {"inputTokens": inp, "outputTokens": out, "cacheReadTokens": cr, "cacheWriteTokens": cw,
            "totalTokens": inp + out + cr + cw}


def build_dsh(root, compress=True):
    base = ".dsh/sessions/-Users-tester-repo"
    created = ms("2026-12-02", 7)
    header = {"type": "session", "version": 4, "id": "dsh-1", "createdAt": created, "cwd": "/Users/tester/repo",
              "isSeeded": False}
    events = [
        header,
        {"type": "user/message", "seq": 1, "time": created + 500, "data": {"text": SECRET}},
        {"type": "request/header", "seq": 2, "time": created + 1000,
         "data": {"header": {"config": {"provider": "deepseek-official", "model": "deepseek-v4-pro"}}}},
        {"type": "assistant/message", "seq": 3, "time": created + 5000,
         "data": {"usage": _dsh_usage(1200, 300, cr=8000)}},
        # no settled usage: the last usage chunk of the stream
        {"type": "assistant/attempt", "seq": 4, "time": created + 9000, "data": {"stream": [
            {"type": "chunk", "chunk": {"type": "usage", "usage": _dsh_usage(1, 1)}},
            {"type": "chunk", "chunk": {"type": "text", "text": SECRET}},
            {"type": "chunk", "chunk": {"type": "usage", "usage": _dsh_usage(900, 120, cr=7000, cw=64)}}]}},
        {"type": "request/context", "seq": 5, "data": {"provider": "deepseek-official", "model": "deepseek-v4-flash"}},
        {"type": "assistant/message", "seq": 6, "data": {"usage": _dsh_usage(400, 50, cr=3000)}},   # header time
        {"type": "compaction/summary", "seq": 7, "time": created + 20000,
         "data": {"provider": "deepseek-official", "model": "deepseek-v4-flash", "usage": _dsh_usage(30000, 900)}},
        {"type": "assistant/message", "seq": 3, "time": created + 5000,
         "data": {"usage": _dsh_usage(1200, 300, cr=8000)}},           # the same seq again: once
    ]
    # the harness may escape slashes in event types
    lines = [json.dumps(e).replace('"request/context"', '"request\\/context"') for e in events]
    # an older generation beside the newest one: not read
    _write(root, base + "/dsh-1/session.jsonl", [header, events[3]])
    _write(root, base + "/dsh-1/session.v2.jsonl", "\n".join(lines) + "\n")
    # a fork: usage before its inherited end-seed marker is the parent's
    fork = [
        {"type": "session", "version": 4, "id": "dsh-2", "createdAt": ms("2026-12-03", 7), "isSeeded": True,
         "cwd": "/Users/tester/repo"},
        {"type": "request/header", "seq": 1, "data": {"header": {"config": {"model": "deepseek-v4-pro"}}}},
        {"type": "assistant/message", "seq": 2, "time": ms("2026-12-02", 7), "data": {"usage": _dsh_usage(99, 99)}},
        {"type": "session/end-seed", "seq": 3, "data": {"inherited": True}},
        {"type": "assistant/message", "seq": 4, "time": ms("2026-12-03", 7, 1), "data": {"usage": _dsh_usage(700, 70)}},
    ]
    p = _write(root, base + "/dsh-2/session.jsonl", fork)
    # a seeded log that never reached its marker: all parent usage
    _write(root, base + "/dsh-3/session.jsonl", [dict(fork[0], id="dsh-3"), fork[1], fork[2]])
    if compress and shutil.which("zstd"):
        # one zstd frame per write batch, as the harness appends
        tmp = p + ".parts"
        os.makedirs(tmp)
        frames = []
        for i, chunk in enumerate((fork[:2], fork[2:])):
            part = os.path.join(tmp, "%d.jsonl" % i)
            with open(part, "w") as fh:
                fh.write("".join(json.dumps(e) + "\n" for e in chunk))
            subprocess.run(["zstd", "-q", "-f", part, "-o", part + ".zst"], check=True)
            with open(part + ".zst", "rb") as fh:
                frames.append(fh.read())
        with open(p + ".zstd", "wb") as fh:
            fh.write(b"".join(frames))
        shutil.rmtree(tmp)
        os.remove(p)


def build_all(root):
    build_droid(root)
    build_codebuff(root)
    build_cline(root)
    build_hermes(root)
    build_goose(root)
    build_openclaw(root)
    build_kilo(root)
    build_kimi(root)
    build_qwen(root)
    build_grok(root)
    build_zcode(root)
    build_dsh(root)
