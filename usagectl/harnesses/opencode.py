"""opencode: ~/.local/share/opencode/opencode.db (SQLite, opened read-only),
plus legacy JSON messages under storage/message/.

Aligned with opencode's current storage:

- Data folder: OPENCODE_DATA_DIR (comma-separated), else
  ${XDG_DATA_HOME:-~/.local/share}/opencode. The database is opencode.db,
  else the first opencode-<channel>.db.
- session_v2 holds the session (directory, parent_id for subagents);
  session_message rows of type `assistant` or `compaction` carry model
  {id, providerID, variant} (or modelID/providerID), time {created} and
  tokens {input, output, reasoning, cache {read, write}}. An older schema's
  `message` table and legacy storage/message/<session>/<id>.json files hold
  the same message shape; a message id counts once, database rows first.
- `input` is uncached input; reasoning is billed at the output rate on top
  of `output`. A row without a model or provider is skipped.
- A fork (session_v2.fork_session_id + fork_boundary) copies its parent's
  rows with new ids and the same seq: rows at or below the copied seq are
  the parent's history and are skipped.
- The `claude-agent` provider runs Claude Code, which writes its own
  transcript. Such a row records that Claude Code session id
  (content[].native.sessionID, or in its first session_part); traces.load
  drops the row when it read that Claude Code session.
An unknown schema skips the harness with a footer note.
"""
import glob
import json
import os
import re
import sqlite3

from ..traces import EFFORTS, Call, env_roots, mtime_ok, normalize_model, parse_ts, sqlite_uri, xdg_dir

NAME = "opencode"
DB = ".local/share/opencode/opencode.db"
_CHANNEL_DB = re.compile(r"^opencode-[A-Za-z0-9_-]+\.db$")


def data_dirs(home):
    default = os.path.join(xdg_dir(home, "XDG_DATA_HOME", ".local/share"), "opencode")
    return env_roots(home, "OPENCODE_DATA_DIR", [default])


def db_path(folder):
    p = os.path.join(folder, "opencode.db")
    if os.path.isfile(p):
        return p
    try:
        names = sorted(n for n in os.listdir(folder) if _CHANNEL_DB.match(n))
    except OSError:
        return None
    for n in names:
        if os.path.isfile(os.path.join(folder, n)):
            return os.path.join(folder, n)
    return None


def _legacy_files(folder):
    return sorted(glob.glob(os.path.join(folder, "storage", "message", "**", "*.json"), recursive=True))


def exists(home):
    return any(db_path(d) or os.path.isdir(os.path.join(d, "storage", "message")) for d in data_dirs(home))


def _connect(path):
    return sqlite3.connect(sqlite_uri(path), uri=True)


def _tables(con):
    return set(r[0] for r in con.execute("select name from sqlite_master where type = 'table'"))


def _columns(con, table):
    return set(r[1] for r in con.execute('pragma table_info("%s")' % table))


def _fork_cutoffs(con, tables):
    """fork session id -> last seq copied from its parent."""
    out = {}
    if "session_v2" not in tables or not {"fork_session_id", "fork_boundary"} <= _columns(con, "session_v2"):
        return out
    if "seq" not in _columns(con, "session_message"):
        return out
    for fid, parent, boundary in con.execute(
            "select id, fork_session_id, fork_boundary from session_v2 "
            "where fork_session_id is not null and fork_boundary is not null"):
        try:
            b = json.loads(boundary)
            kind, mid = b.get("type"), b.get("messageID")
        except (ValueError, TypeError, AttributeError):
            continue
        if not fid or not parent or not isinstance(mid, str):
            continue
        row = con.execute("select seq from session_message where session_id = ? and id = ? limit 1",
                          (parent, mid)).fetchone()
        if not row or row[0] is None:
            continue
        if kind == "through":
            out[fid] = row[0]
        elif kind == "before":
            prev = con.execute("select max(seq) from session_message where session_id = ? and seq < ?",
                               (parent, row[0])).fetchone()
            if prev and prev[0] is not None:
                out[fid] = prev[0]
    return out


def _native_session(d):
    """Claude Code session id a claude-agent message ran in, from content[]."""
    content = d.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        native = item.get("native") if isinstance(item, dict) else None
        sid = native.get("sessionID") if isinstance(native, dict) else None
        if isinstance(sid, str) and sid.strip():
            return sid.strip()
    return None


def _part_native_session(con, message_id):
    try:
        rows = con.execute("select data from session_part where message_id = ? order by ordinal",
                           (message_id,)).fetchall()
    except sqlite3.DatabaseError:
        return None
    for (raw,) in rows:
        try:
            d = json.loads(raw)
        except (ValueError, TypeError):
            continue
        native = d.get("native") if isinstance(d, dict) else None
        sid = native.get("sessionID") if isinstance(native, dict) else None
        if isinstance(sid, str) and sid.strip():
            return sid.strip()
    return None


def _read_db(path, read_from, quality):
    """(sessions {id: (parent_id, directory)}, [(id, session_id, created_ms, data dict, claimed_by)])."""
    con = _connect(path)
    try:
        tables = _tables(con)
        sessions = {}
        rows = []
        since_ms = int(read_from * 1000)
        if "session_v2" in tables:
            for r in con.execute("select id, parent_id, directory from session_v2"):
                sessions[r[0]] = (r[1], r[2])
        if "session" in tables:
            cols = _columns(con, "session")
            if "id" in cols:
                sel = ", ".join(c if c in cols else "null" for c in ("parent_id", "directory"))
                for r in con.execute("select id, %s from session" % sel):
                    sessions.setdefault(r[0], (r[1], r[2]))
        if "session_message" in tables:
            cutoffs = _fork_cutoffs(con, tables)
            has_seq = "seq" in _columns(con, "session_message")
            has_parts = "session_part" in tables
            for mid, sid, created, raw, seq in con.execute(
                    "select id, session_id, time_created, data, %s from session_message "
                    "where type in ('assistant', 'compaction') and time_created >= ? "
                    "order by session_id%s" % ("seq" if has_seq else "null", ", seq" if has_seq else ""),
                    (since_ms,)).fetchall():
                if sid in cutoffs and seq is not None and seq <= cutoffs[sid]:
                    continue          # the parent's history, copied into this fork
                d = _decode(raw, quality)
                if d is None:
                    continue
                claimed = None
                if _provider(d) == "claude-agent":
                    claimed = _native_session(d) or (_part_native_session(con, mid) if has_parts else None)
                rows.append((mid, sid, created, d, claimed))
        if "message" in tables and {"id", "session_id", "data"} <= _columns(con, "message"):
            for mid, sid, raw in con.execute("select id, session_id, data from message").fetchall():
                d = _decode(raw, quality)
                if d is None:
                    continue
                created = (d.get("time") or {}).get("created") if isinstance(d.get("time"), dict) else None
                if isinstance(created, (int, float)) and created < since_ms:
                    continue
                rows.append((mid, sid, None, d, None))
        if not ({"session_message", "message"} & tables):
            raise sqlite3.OperationalError("no message table")
        return sessions, rows
    finally:
        con.close()


def _decode(raw, quality):
    quality.lines_seen += 1
    try:
        d = json.loads(raw)
    except (ValueError, TypeError):
        quality.lines_skipped += 1
        return None
    if not isinstance(d, dict):
        quality.lines_skipped += 1
        return None
    return d


def _model(d):
    m = d.get("model") if isinstance(d.get("model"), dict) else {}
    return m.get("id") or m.get("modelID") or d.get("modelID")


def _provider(d):
    m = d.get("model") if isinstance(d.get("model"), dict) else {}
    return m.get("providerID") or d.get("providerID")


def scan(home, read_from, quality, progress=None):
    dbs, legacy = [], []
    for folder in data_dirs(home):
        p = db_path(folder)
        if p:
            dbs.append(p)
        legacy += [f for f in _legacy_files(folder) if mtime_ok(f, read_from, quality)]
    if progress:
        progress("opencode", len(dbs) + len(legacy))
    sessions, rows = {}, []
    for path in dbs:
        try:
            s, r = _read_db(path, read_from, quality)
        except sqlite3.DatabaseError:
            # Includes OperationalError (missing table/column, locked) and a non-SQLite file.
            quality.note("opencode: unsupported format")
            continue
        quality.file_read(NAME)
        sessions.update(s)
        rows += r
    seen = set(r[0] for r in rows)
    for f in legacy:
        mid = os.path.splitext(os.path.basename(f))[0]
        if mid in seen:
            continue                  # the database row of this message comes first
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                d = _decode(fh.read(), quality)
        except OSError:
            quality.files_unreadable += 1
            continue
        if d is None:
            continue
        quality.file_read(NAME)
        seen.add(mid)
        rows.append((d.get("id") or mid, d.get("sessionID") or os.path.basename(os.path.dirname(f)), None, d, None))

    root_of = {}

    def root(sid):
        visited = set()
        while sessions.get(sid) and sessions[sid][0] and sid not in visited:
            visited.add(sid)
            sid = sessions[sid][0]
        return sid

    for mid, sid, created, d, claimed in rows:
        tok = d.get("tokens")
        if not isinstance(tok, dict):
            continue
        raw_model, provider = _model(d), _provider(d)
        if not raw_model or not provider:
            continue                  # skip rows without a model and provider
        sid = sid or d.get("sessionID") or "unknown"
        rsid = root_of.setdefault(sid, root(sid))
        s = sessions.get(rsid)
        tm = d.get("time") if isinstance(d.get("time"), dict) else {}
        ts = parse_ts(tm.get("created") or created)
        if ts is None:
            quality.skip("timestamp")
            continue
        model = normalize_model(raw_model) or "?"
        mdl = d.get("model") if isinstance(d.get("model"), dict) else {}
        variant = mdl.get("variant")
        effort = variant if variant in EFFORTS else None
        cache = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
        try:
            out = int(tok.get("output") or 0)
            reasoning = int(tok.get("reasoning") or 0)
            c = Call(NAME, mid, ts, model, file_key="opencode:%s" % sid, session_id=rsid,
                     cwd=s[1] if s else None, kind="subagent" if rsid != sid else "main",
                     effort=effort, originator="opencode",
                     input=int(tok.get("input") or 0), output=out + reasoning, reasoning=reasoning,
                     cache_read=int(cache.get("read") or 0), cw5=int(cache.get("write") or 0),
                     claimed_by=claimed, missing=[] if effort else ["effort"])
        except (TypeError, ValueError):
            quality.skip("usage")
            continue
        yield c

