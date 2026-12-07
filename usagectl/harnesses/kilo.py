"""Kilo Code: the Kilo CLI database ~/.local/share/kilo/kilo.db and the Kilo
Code VS Code extension's globalStorage (kilocode.kilo-code).

kilo.db is read as Kilo Code's CLI writes it (KILO_DATA_DIR,
comma-separated, replaces ~/.local/share/kilo): table message(id, session_id,
data) where data is an opencode-style message: role assistant, modelID,
providerID, time.created (epoch ms), tokens {input (uncached), output,
reasoning, cache {read, write}, total}. Reasoning is billed as output on top
of `output`; a total above the classes is not billed. A message id counts
once (the first one read). session(id, parent_id, directory) gives the
working folder and subagent links when present.

The extension (a fork of Roo Code, itself a Cline fork) is read too.
Its tasks are read like Roo Code's (see roo.py):
tasks/<id>/ui_messages.json under the globalStorage of VS Code, VS Code
Insiders, Cursor, Windsurf and VSCodium, on macOS and Linux. tokensIn
includes the cache classes from 2025-11-01 on (and for the OpenAI protocol
before), as in Roo. The model comes from modelInfo.modelId when written,
else from the request history's <model> tag; a request with neither is
still counted, as an unpriced call missing its model, rather than dropped.
"""
import json
import os
import sqlite3

from ..traces import Call, env_roots, normalize_model, parse_ts, sqlite_uri
from . import cline, roo

NAME = "kilo"
EXTENSION = "kilocode.kilo-code"


def dbs(home):
    out = []
    for r in env_roots(home, "KILO_DATA_DIR", [".local/share/kilo"]):
        p = os.path.join(r, "kilo.db")
        if os.path.isfile(p) and os.path.realpath(p) not in [os.path.realpath(x) for x in out]:
            out.append(p)
    return out


def extension_files(home):
    out = []
    for r in cline.global_storage(home, EXTENSION):
        if os.path.isdir(r):
            out += [f for f in cline.task_files(r) if f[0] == "task"]
    return out


def exists(home):
    return bool(dbs(home) or extension_files(home))


def _n(d, k):
    v = d.get(k) if isinstance(d, dict) else None
    return max(int(v), 0) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def scan(home, read_from, quality, progress=None):
    paths = dbs(home)
    ext = extension_files(home)
    if progress:
        progress("Kilo Code", len(paths))
    seen = set()
    for path in paths:
        try:
            con = sqlite3.connect(sqlite_uri(path), uri=True)
            try:
                rows = con.execute("select id, session_id, data from message").fetchall()
                sessions = {}
                tables = set(r[0] for r in con.execute("select name from sqlite_master where type = 'table'"))
                if "session" in tables:
                    cols = set(r[1] for r in con.execute("pragma table_info(session)"))
                    if "id" in cols:
                        sel = ", ".join(c if c in cols else "null" for c in ("parent_id", "directory"))
                        sessions = dict((r[0], (r[1], r[2])) for r in con.execute("select id, %s from session" % sel))
            finally:
                con.close()
        except sqlite3.DatabaseError:
            quality.note("kilo: unsupported format")
            continue
        quality.file_read(NAME)
        for row_id, row_sid, raw in rows:
            c = parse_message(row_id, row_sid, raw, path, sessions, quality)
            if c is None or c.msg_id in seen:
                continue
            seen.add(c.msg_id)
            yield c
    tasks = [(sid, path) for _kind, sid, path in ext]
    for c in roo.read_tasks(NAME, "Kilo Code extension", tasks, read_from, quality, None):
        yield c


def parse_message(row_id, row_sid, raw, path, sessions, quality):
    quality.lines_seen += 1
    try:
        d = json.loads(raw)
    except (ValueError, TypeError):
        quality.lines_skipped += 1
        return None
    if not isinstance(d, dict) or d.get("role") != "assistant" or not isinstance(d.get("tokens"), dict):
        return None
    tok = d["tokens"]
    cache = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
    inp, out, reasoning = _n(tok, "input"), _n(tok, "output"), _n(tok, "reasoning")
    cr, cw, total = _n(cache, "read"), _n(cache, "write"), _n(tok, "total")
    if not (inp or out or cr or cw or reasoning):
        if total:
            quality.skip("tokens without a class")
        return None
    model = d.get("modelID")
    if not isinstance(model, str) or not model.strip():
        return None
    tm = d.get("time") if isinstance(d.get("time"), dict) else {}
    created = tm.get("created")
    ts = parse_ts(created) if isinstance(created, (int, float)) and not isinstance(created, bool) and created > 0 \
        else None
    if ts is None:
        quality.skip("timestamp")
        return None
    sid = d.get("sessionID") if isinstance(d.get("sessionID"), str) and d.get("sessionID") else row_sid
    root, seen = sid, set()
    while sessions.get(root) and sessions[root][0] and root not in seen:
        seen.add(root)
        root = sessions[root][0]
    s = sessions.get(root)
    cwd = s[1] if s else None
    mid = d.get("id") if isinstance(d.get("id"), str) and d.get("id") else "%s:%s" % (path, row_id)
    missing = ["effort"] + ([] if cwd else ["cwd"])
    if total > inp + out + cr + cw + reasoning:
        missing.append("token split")
    return Call(NAME, mid, ts, normalize_model(model.strip()) or "?", file_key="kilo:%s" % sid,
                session_id=root, cwd=cwd, kind="subagent" if root != sid else "main",
                input=inp, output=out + reasoning, reasoning=reasoning, cache_read=cr, cw5=cw,
                missing=missing)
