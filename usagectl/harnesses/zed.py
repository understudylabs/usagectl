"""Zed: threads of Zed's own agent (the Agent Panel's native agent).

Format read from zed-industries/zed (crates/agent/src/db.rs, thread.rs;
crates/language_model_core). Database: threads/threads.db under Zed's data
folder: ~/Library/Application Support/Zed on macOS,
${XDG_DATA_HOME:-~/.local/share}/zed on Linux. ZED_DATA_DIR (comma-separated,
a usagectl variable) replaces them. Table threads(id, summary, updated_at,
data_type, data, parent_id, ...): `data` is the thread as JSON, compressed
with zstd when data_type is "zstd".

Since Zed's June 2026 release (PR #58378), a thread keeps
`cumulative_token_usage` {input_tokens, output_tokens,
cache_creation_input_tokens, cache_read_input_tokens}: the sum over every
model request of the thread. Zed normalizes every provider to these disjoint
classes (input is uncached; OpenAI, Gemini and compatible providers have
their cached tokens taken out by Zed itself; Gemini's output includes its
thoughts). `request_token_usage` keeps only the last request of each turn
and is not read. So Zed gives one usage row per thread: dated by the
thread's updated_at, priced with the thread's current model
(`model.model`), and flagged "per-call usage". Threads saved before that
release have no totals and are counted in the footer, not guessed.

External agents run from Zed (Claude Code, Codex, Gemini CLI over ACP) are
not stored here; they log their own usage. Messages are never kept.
"""
import json
import os
import sqlite3

from ..traces import Call, env_roots, mtime_ok, normalize_model, num, parse_ts, sqlite_uri, xdg_dir
from . import codex

NAME = "zed"


def roots(home):
    return env_roots(home, "ZED_DATA_DIR", [os.path.join(home, "Library", "Application Support", "Zed"),
                                            os.path.join(xdg_dir(home, "XDG_DATA_HOME", ".local/share"), "zed")])


def dbs(home):
    out = []
    for r in roots(home):
        p = os.path.join(r, "threads", "threads.db")
        if os.path.isfile(p) and os.path.realpath(p) not in [os.path.realpath(x) for x in out]:
            out.append(p)
    return out


def exists(home):
    return bool(dbs(home))


def _rows(path):
    con = sqlite3.connect(sqlite_uri(path), uri=True)
    try:
        cols = set(r[1] for r in con.execute("pragma table_info(threads)"))
        sel = ", ".join(c if c in cols else "null" for c in ("id", "updated_at", "data_type", "data", "parent_id"))
        return con.execute("select %s from threads" % sel).fetchall()
    finally:
        con.close()


def _thread(data_type, data, reader, quality):
    if data_type == "zstd":
        if reader is None:
            quality.zst_skipped += 1
            return None
        text = codex.decompress(bytes(data), reader)
        if text is None:
            quality.zst_skipped += 1
            return None
        quality.zst_read += 1
        quality.zst_reader = reader
    elif data_type == "json":
        text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    else:
        quality.skip("unknown thread format")
        return None
    try:
        doc = json.loads(text)
    except (ValueError, TypeError):
        quality.lines_skipped += 1
        return None
    return doc if isinstance(doc, dict) else None


def scan(home, read_from, quality, progress=None):
    paths = [p for p in dbs(home) if mtime_ok(p, read_from, quality)]
    if progress:
        progress("Zed", len(paths))
    reader = codex.zstd_reader()
    no_totals = 0
    for path in paths:
        try:
            rows = _rows(path)
        except sqlite3.DatabaseError:
            quality.note("zed: unsupported threads.db format")
            continue
        quality.file_read(NAME)
        for tid, updated, data_type, data, parent in rows:
            ts = parse_ts(updated)
            if ts is None or ts < read_from or data is None:
                continue
            quality.lines_seen += 1
            doc = _thread(data_type, data, reader, quality)
            if doc is None:
                continue
            u = doc.get("cumulative_token_usage") if isinstance(doc.get("cumulative_token_usage"), dict) else {}
            inp, out = num(u, "input_tokens"), num(u, "output_tokens")
            cw, cr = num(u, "cache_creation_input_tokens"), num(u, "cache_read_input_tokens")
            if not (inp or out or cw or cr):
                rtu = doc.get("request_token_usage")
                if isinstance(rtu, dict) and rtu:
                    no_totals += 1
                continue
            m = doc.get("model") if isinstance(doc.get("model"), dict) else {}
            raw = m.get("model") if isinstance(m.get("model"), str) and m.get("model").strip() else None
            missing = ["effort", "cwd", "per-call usage"]
            model = normalize_model(raw) if raw else None
            if not model:
                missing.append("model")
                model = "?"
            speed = "fast" if str(doc.get("speed") or "").lower() == "fast" else None
            sid = str(tid)
            yield Call(NAME, "zed:%s" % sid, parse_ts(doc.get("updated_at")) or ts, model, file_key="zed:%s" % sid,
                       session_id=str(parent) if parent else sid, kind="subagent" if parent else "main",
                       speed=speed, input=inp, output=out, cache_read=cr, cw5=cw, missing=missing)
    if no_totals:
        quality.note("Zed: %d thread%s saved before Zed kept token totals (June 2026); not counted"
                     % (no_totals, "" if no_totals == 1 else "s"))
