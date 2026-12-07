"""ZCode: ~/.zcode/cli/db/db.sqlite (SQLite, opened read-only).

Format as ZCode writes it. Each completed row of
model_usage (status `completed`) is one call: id, session_id, started_at
(epoch ms), model_id, provider_id, input_tokens (includes both cache
classes), output_tokens, cache_read_input_tokens,
cache_creation_input_tokens, computed_total_tokens; session.directory is
the working folder. Cache read is at most input, cache write at most what
is left, uncached input is the rest. A computed total above the classes is
not billed. Z.ai bills a cache write as new input: the GLM price entries
have no cache-write price, so those tokens are priced at the input rate.
ZCODE_HOME (comma-separated) replaces ~/.zcode; a usage id counts once
(the first root read). Prompts and responses are never read.
"""
import os
import sqlite3

from ..traces import Call, env_roots, normalize_model, sqlite_uri

NAME = "zcode"
REL = os.path.join("cli", "db", "db.sqlite")
OPTIONAL = ("cache_creation_input_tokens", "cache_read_input_tokens", "computed_total_tokens", "provider_id")


def dbs(home):
    out, seen = [], set()
    for r in env_roots(home, "ZCODE_HOME", [".zcode"]):
        p = os.path.join(r, REL)
        real = os.path.realpath(p)
        if os.path.isfile(p) and real not in seen:
            seen.add(real)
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
        progress("ZCode", len(paths))
    seen = set()
    for path in paths:
        try:
            con = sqlite3.connect(sqlite_uri(path), uri=True)
            try:
                mcols = set(r[1] for r in con.execute("pragma table_info(model_usage)"))
                scols = set(r[1] for r in con.execute("pragma table_info(session)"))
                need = {"id", "session_id", "started_at", "model_id", "status", "input_tokens", "output_tokens"}
                if not need <= mcols or not {"id", "directory"} <= scols:
                    raise sqlite3.OperationalError("unsupported schema")
                opt = ", ".join("m.%s" % c if c in mcols else "null" for c in OPTIONAL)
                rows = con.execute(
                    "select m.id, m.session_id, m.started_at, m.model_id, m.input_tokens, m.output_tokens, %s, "
                    "s.directory from model_usage m left join session s on s.id = m.session_id "
                    "where m.status = 'completed' and m.started_at >= ?" % opt,
                    (int(read_from * 1000),)).fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            quality.note("zcode: unsupported format")
            continue
        quality.file_read(NAME)
        for row in rows:
            quality.lines_seen += 1
            c = parse_row(row, path, quality)
            if c is None or c.msg_id in seen:
                continue
            seen.add(c.msg_id)
            yield c


def parse_row(row, path, quality):
    uid, sid, started, model, inp_all, out, cw_raw, cr_raw, total, _provider, directory = row
    inp_all, out, total = _n(inp_all), _n(out), _n(total)
    cr = min(_n(cr_raw), inp_all)
    cw = min(_n(cw_raw), inp_all - cr)
    inp = inp_all - cr - cw
    if not (inp or out or cr or cw):
        if total:
            quality.skip("tokens without a class")
        return None
    if not uid or not sid or not isinstance(model, str) or not model.strip():
        quality.skip("usage identity")
        return None
    if isinstance(started, bool) or not isinstance(started, (int, float)) or started <= 0:
        quality.skip("timestamp")
        return None
    cwd = directory if isinstance(directory, str) and directory.strip() else None
    missing = ["effort"] + ([] if cwd else ["cwd"])
    if total > inp + out + cr + cw:
        missing.append("token split")
    return Call(NAME, str(uid), started / 1000.0, normalize_model(model.strip()) or "?", file_key=path,
                session_id=str(sid), cwd=cwd, input=inp, output=out, cache_read=cr, cw5=cw, missing=missing)
