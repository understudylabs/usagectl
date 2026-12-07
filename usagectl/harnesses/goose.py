"""Goose: ~/.local/share/goose/sessions/sessions.db (and the macOS and Block
folders), SQLite opened read-only.

Format as Goose writes it. Goose keeps one row per
session in `sessions`: id, model_config_json {model_name}, provider_name,
created_at, input/output/total_tokens and their accumulated_* totals (used
first when positive). One row is one record: the session's totals, dated
by its creation, so it is flagged as missing its per-call usage. Goose
records no cache classes; a total above input + output has no class, is not
billed and flags the record as missing its token split. The working folder
comes from working_dir when the column exists.

GOOSE_PATH_ROOT (one folder) replaces the defaults with
<root>/data/sessions/sessions.db. Messages are never read.
"""
import json
import os
import sqlite3

from ..traces import Call, env_roots, normalize_model, parse_ts, sqlite_uri

NAME = "goose"
DEFAULTS = (".local/share/goose/sessions", "Library/Application Support/goose/sessions",
            ".local/share/Block/goose/sessions")
COLS = ("id", "model_config_json", "provider_name", "created_at", "total_tokens", "input_tokens",
        "output_tokens", "accumulated_total_tokens", "accumulated_input_tokens", "accumulated_output_tokens",
        "working_dir")


def dbs(home):
    raw = env_roots(home, "GOOSE_PATH_ROOT", [], single=True)
    folders = [os.path.join(r, "data", "sessions") for r in raw] if raw else [os.path.join(home, d) for d in DEFAULTS]
    out, seen = [], set()
    for f in folders:
        p = os.path.join(f, "sessions.db")
        real = os.path.realpath(p)
        if os.path.isfile(p) and real not in seen:
            seen.add(real)
            out.append(p)
    return out


def exists(home):
    return bool(dbs(home))


def _pos(v):
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        return None
    return v


def created_ts(v):
    """created_at: epoch seconds or ms, ISO 8601, or 'YYYY-MM-DD HH:MM:SS' (UTC)."""
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return parse_ts(v) if v > 0 else None
    s = str(v).strip()
    if not s:
        return None
    if s.lstrip("-").isdigit():
        n = int(s)
        return parse_ts(n) if n > 0 else None
    if len(s) == 19 and s[4] == "-" and s[7] == "-" and s[10] in " T":
        return parse_ts("%sT%sZ" % (s[:10], s[11:]))
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return parse_ts(s + "T00:00:00Z")
    return parse_ts(s)


def scan(home, read_from, quality, progress=None):
    paths = dbs(home)
    if progress:
        progress("Goose", len(paths))
    for path in paths:
        try:
            con = sqlite3.connect(sqlite_uri(path), uri=True)
            try:
                cols = set(r[1] for r in con.execute("pragma table_info(sessions)"))
                if not {"id", "model_config_json", "created_at"} <= cols:
                    raise sqlite3.OperationalError("no sessions table")
                sel = ", ".join(c if c in cols else "null" for c in COLS)
                rows = con.execute("select %s from sessions where model_config_json is not null "
                                   "and trim(model_config_json) != ''" % sel).fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            quality.note("goose: unsupported format")
            continue
        quality.file_read(NAME)
        for row in rows:
            quality.lines_seen += 1
            c = parse_row(row, path, quality)
            if c is not None:
                yield c


def parse_row(row, path, quality):
    sid, config, _provider, created, total, inp, out, acc_total, acc_in, acc_out, cwd = row
    inp = _pos(acc_in) or _pos(inp) or 0
    out = _pos(acc_out) or _pos(out) or 0
    total = _pos(acc_total) or _pos(total) or (inp + out)
    if not (inp or out):
        if total:
            quality.skip("tokens without a class")
        return None
    try:
        model = json.loads(config).get("model_name")
    except (ValueError, TypeError, AttributeError):
        model = None
    if not isinstance(model, str) or not model.strip():
        quality.skip("model")
        return None
    if not sid:
        quality.skip("session id")
        return None
    ts = created_ts(created)
    if ts is None:
        quality.skip("timestamp")
        return None
    missing = ["per-call usage", "effort"]
    if total > inp + out:
        missing.append("token split")
    if not cwd:
        missing.append("cwd")
    return Call(NAME, "goose:%s" % sid, ts, normalize_model(model.strip()) or "?", file_key=path,
                session_id=str(sid), cwd=cwd or None, input=inp, output=out, missing=missing)
