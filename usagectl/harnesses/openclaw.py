"""OpenClaw (formerly Clawdbot, Moltbot): ~/.openclaw/**/*.jsonl and
agents/*/agent/openclaw-agent.sqlite.

Format as OpenClaw writes it. A transcript is a
stream of records: `model_change` (or a `custom` record of customType
`model-snapshot`) sets the current model {modelId|model, provider} from its
`data` object or the record itself; each `message` record whose
message.role is assistant and has message.usage {input, output, cacheRead,
cacheWrite, totalTokens} is one call, dated by message.timestamp, else the
record's timestamp (numbers are epoch milliseconds). Classes are disjoint,
as recorded; a total above them has no class and is not billed.

Sources: every *.jsonl (also *.jsonl.deleted.* and *.jsonl.reset.*) under
~/.openclaw, ~/.clawdbot, ~/.moltbot and ~/.moldbot (OPENCLAW_DIR,
comma-separated, replaces them), session id = file name; and the 2026.9
database-first store, transcript_events(session_id, seq, event_json,
created_at). Database events with an id count once per (session, id); a
JSONL record with the same session, time, model and tokens as a database
event is its migrated copy and is dropped; identical JSONL records count
once. Recorded costs are ignored. Message text is never kept.
"""
import glob
import json
import os
import re
import sqlite3

from ..traces import Call, env_roots, mtime_ok, normalize_model, num, parse_ts, sqlite_uri

NAME = "openclaw"
DEFAULTS = (".openclaw", ".clawdbot", ".moltbot", ".moldbot")
_FILE = re.compile(r"\.jsonl(\.deleted\..*|\.reset\..*)?$")
MARKS = ('"model_change"', '"model-snapshot"', '"usage"')


def roots(home):
    return env_roots(home, "OPENCLAW_DIR", DEFAULTS)


def jsonl_files(root):
    out = []
    for dirpath, _dirs, names in os.walk(root):
        for n in names:
            i = n.find(".jsonl")
            if i > 0 and _FILE.match(n[i:]):
                out.append(os.path.join(dirpath, n))
    return sorted(out)


def databases(root):
    return sorted(p for p in glob.glob(os.path.join(root, "agents", "*", "agent", "openclaw-agent.sqlite"))
                  if os.path.isfile(p) and not os.path.islink(p))


def exists(home):
    return any(jsonl_files(r) or databases(r) for r in roots(home) if os.path.isdir(r))


def session_of(path):
    name = os.path.basename(path)
    i = name.find(".jsonl")
    return name[:i] if i > 0 else name


def _ts(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v / 1000.0 if v >= 0 else None      # numbers are epoch milliseconds
    return parse_ts(v)


def _s(v):
    return v.strip() if isinstance(v, str) and v.strip() else None


class Transcript(object):
    """Model state of one transcript, fed one decoded record at a time."""

    def __init__(self, session):
        self.session = session
        self.model = None
        self.provider = None

    def read(self, d, fallback_ts=None):
        """-> (ts, raw model, input, output, cache read, cache write, total) or None."""
        t = d.get("type")
        if t == "model_change" or (t == "custom" and d.get("customType") == "model-snapshot"):
            src = d.get("data") if isinstance(d.get("data"), dict) else d
            model = _s(src.get("modelId")) or _s(src.get("model"))
            if model:
                self.model = model
            if _s(src.get("provider")):
                self.provider = _s(src.get("provider"))
            return None
        m = d.get("message")
        if t != "message" or not isinstance(m, dict) or m.get("role") != "assistant":
            return None
        u = m.get("usage")
        if not isinstance(u, dict):
            return None
        inp, out, cr, cw = num(u, "input"), num(u, "output"), num(u, "cacheRead"), num(u, "cacheWrite")
        total = max(num(u, "totalTokens"), inp + out + cr + cw)
        if not total:
            return None
        ts = _ts(m.get("timestamp"))
        if ts is None:
            ts = _ts(d.get("timestamp"))
        if ts is None:
            ts = fallback_ts
        model = _s(m.get("modelId")) or _s(m.get("model")) or self.model or "unknown"
        return ts, model, inp, out, cr, cw, total


def _content_key(session, rec):
    ts, model, inp, out, cr, cw, total = rec
    return "%s|%d|%s|%d|%d|%d|%d|%d" % (session, int(round(ts * 1000)), model, inp, out, cw, cr,
                                       total - (inp + out + cr + cw))


def scan(home, read_from, quality, progress=None):
    dbs, files = [], []
    for r in roots(home):
        if not os.path.isdir(r):
            continue
        dbs += databases(r)
        files += [f for f in jsonl_files(r) if mtime_ok(f, read_from, quality)]
    if progress:
        progress("OpenClaw", len(dbs) + len(files))
    db_contents = set()
    out = []                                         # (key, path, session, rec)
    for path in dbs:
        try:
            con = sqlite3.connect(sqlite_uri(path), uri=True)
            try:
                rows = con.execute("select session_id, seq, event_json, created_at from transcript_events "
                                   "order by session_id, seq").fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            quality.note("openclaw: an agent database could not be read")
            continue
        quality.file_read(NAME)
        reader = None
        for sid, _seq, raw, created in rows:
            if not isinstance(raw, str) or not any(m in raw for m in MARKS):
                continue
            if reader is None or reader.session != sid:
                reader = Transcript(sid)
            d = _decode(raw, quality)
            if d is None:
                continue
            rec = reader.read(d, _ts(created) if isinstance(created, (int, float)) else None)
            if rec is None:
                continue
            if rec[0] is None:
                quality.skip("timestamp")
                continue
            content = _content_key(sid, rec)
            eid = _s(d.get("id"))
            key = "event:%s:%s" % (sid, eid) if eid else "content:" + content
            db_contents.add(content)
            out.append((key, path, sid, rec))
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.file_read(NAME)
        sid = session_of(path)
        reader = Transcript(sid)
        for line in lines:
            if not any(m in line for m in MARKS):
                continue
            d = _decode(line, quality)
            if d is None:
                continue
            rec = reader.read(d)
            if rec is None:
                continue
            if rec[0] is None:
                quality.skip("timestamp")
                continue
            content = _content_key(sid, rec)
            if content in db_contents:
                continue                             # migrated into the agent database
            out.append(("content:" + content, path, sid, rec))
    for key, path, sid, (ts, model, inp, outp, cr, cw, total) in out:
        missing = ["effort", "cwd"]
        norm = normalize_model(model) if model != "unknown" else None
        if not norm:
            missing.append("model")
            norm = "?"
        if total > inp + outp + cr + cw:
            missing.append("token split")
        yield Call(NAME, key, ts, norm, file_key=path, session_id=sid,
                   input=inp, output=outp, cache_read=cr, cw5=cw, missing=missing)


def _decode(raw, quality):
    quality.lines_seen += 1
    try:
        d = json.loads(raw)
    except ValueError:
        quality.lines_skipped += 1
        return None
    if not isinstance(d, dict):
        quality.lines_skipped += 1
        return None
    return d
