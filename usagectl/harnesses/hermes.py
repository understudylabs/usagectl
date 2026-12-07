"""Hermes Agent: ~/.hermes/state.db (SQLite, opened read-only).

Format as Hermes Agent writes it. Hermes keeps one row per
session in `sessions`: id, model, billing_provider, started_at (epoch
seconds), input_tokens, output_tokens (includes reasoning), cache_read_tokens,
cache_write_tokens, reasoning_tokens. One row is one record: the session's
totals, dated by its start, so it is flagged as missing its per-call usage.
Reasoning is part of output, so it is not billed again. Hermes's recorded
cost is ignored: every harness is priced from the same list prices.
HERMES_HOME (comma-separated) replaces ~/.hermes. Messages are never read.
"""
import os
import sqlite3

from ..traces import Call, env_roots, normalize_model, sqlite_uri

NAME = "hermes"
COLS = ("id", "model", "billing_provider", "started_at", "input_tokens", "output_tokens",
        "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")


def dbs(home):
    out = []
    for r in env_roots(home, "HERMES_HOME", [".hermes"]):
        p = os.path.join(r, "state.db")
        if os.path.isfile(p) and p not in out:
            out.append(p)
    return out


def exists(home):
    return bool(dbs(home))


def _n(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return max(int(v), 0)


def scan(home, read_from, quality, progress=None):
    paths = dbs(home)
    if progress:
        progress("Hermes Agent", len(paths))
    for path in paths:
        try:
            con = sqlite3.connect(sqlite_uri(path), uri=True)
            try:
                cols = set(r[1] for r in con.execute("pragma table_info(sessions)"))
                if not {"id", "model", "started_at"} <= cols:
                    raise sqlite3.OperationalError("no sessions table")
                sel = ", ".join(c if c in cols else "null" for c in COLS)
                rows = con.execute("select %s from sessions where model is not null and trim(model) != ''"
                                   % sel).fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            quality.note("hermes: unsupported format")
            continue
        quality.file_read(NAME)
        for row in rows:
            quality.lines_seen += 1
            c = parse_row(row, path, quality)
            if c is not None:
                yield c


def parse_row(row, path, quality):
    sid, model, _provider, started, inp, out, cr, cw, reasoning = row
    inp, out, cr, cw, reasoning = _n(inp), _n(out), _n(cr), _n(cw), _n(reasoning)
    if not (inp or out or cr or cw):
        if reasoning:
            quality.skip("tokens without a class")
        return None
    if not isinstance(sid, str) or not sid:
        quality.skip("session id")
        return None
    if isinstance(started, bool) or not isinstance(started, (int, float)) or started <= 0:
        quality.skip("timestamp")
        return None
    return Call(NAME, "hermes:%s" % sid, float(started), normalize_model(str(model).strip()) or "?",
                file_key=path, session_id=sid, input=inp, output=out, reasoning=min(reasoning, out),
                cache_read=cr, cw5=cw, missing=["per-call usage", "effort", "cwd"])
