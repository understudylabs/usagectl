"""Antigravity (CLI, IDE, app): ~/.gemini/antigravity*/conversations/*.db and
~/.config/antigravity/conversations/*.db, SQLite opened read-only.

Adapted from third-party MIT-licensed code (see THIRD_PARTY_NOTICES), which
reads real databases. Each conversation database holds protobuf blobs:
- gen_metadata(idx, data): one model generation. data.1 is the chat model:
  .4 usage, .17 retry infos (.2 usage each), .9 generation info (.4
  timestamp), .3 model enum, .19/.21 model name; data.2 lists the step
  indices the generation produced.
- steps(idx, metadata): metadata.9 usage, .28 retries, .24 model info
  (.1 enum, .12/.8 name, .7 API provider), .8 or .1 timestamp.
- trajectory_metadata_blob(data): data.2 is a fallback timestamp.
Usage: .1 model enum, .2 uncached input, .3 total output, .4 cache write,
.5 cache read, .9 reasoning, .10 visible output, .7/.11/.12 message,
response and provider message ids.

A generation and the steps it produced describe the same call: records are
merged by identity (response, provider or message id, else
`step:<conversation>:<idx>`), keeping the largest count of each class, and
retries that mirror the primary usage are dropped. A usage whose model enum
has no mapping takes the model another record of the same conversation names
for that enum (a generation's name beside its enum). Output
is billed output (visible + reasoning). Model enums and display names are
mapped to model ids with the table below; an effort suffix (Gemini 3.x Flash
high/medium/low) becomes the call's effort. The working folder, parent
conversation and `source` come from conversation_summaries.db beside the
conversations folder (three columns; titles and previews are never read).
"""
import glob
import json
import os
import re
import sqlite3

from ..traces import EFFORTS, Call, env_roots, normalize_model, sqlite_uri

NAME = "antigravity"
ROOTS = (".gemini/antigravity", ".gemini/antigravity-cli", ".gemini/antigravity-ide",
         ".gemini/antigravity-backup", ".gemini/antigravity-acp", ".config/antigravity")
DEFAULT_MODEL = "gemini-internal-model"


def _roots(home):
    """Data roots (each holding conversations/). ANTIGRAVITY_DATA_DIR
    (comma-separated) replaces the defaults; a root may also
    be the conversations folder itself."""
    out = []
    for r in env_roots(home, "ANTIGRAVITY_DATA_DIR", ROOTS):
        if os.path.basename(r.rstrip(os.sep)) == "conversations" and not os.path.isdir(os.path.join(r, "conversations")):
            r = os.path.dirname(r.rstrip(os.sep))
        out.append(r)
    return out


def exists(home):
    # The CLI creates an empty conversations folder at install: present only with a database.
    return bool(list_files(home))


def list_files(home):
    out, seen = [], set()
    for r in _roots(home):
        for p in sorted(glob.glob(os.path.join(r, "conversations", "**", "*.db"), recursive=True)):
            real = os.path.realpath(p)
            if real not in seen:
                seen.add(real)
                out.append(p)
    return out


# ------------------------------------------------------------ protobuf

class ProtoError(ValueError):
    pass


def _varint(b, i):
    value, shift = 0, 0
    while True:
        if i >= len(b):
            raise ProtoError("truncated varint")
        byte = b[i]
        i += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, i
        shift += 7
        if shift > 63:
            raise ProtoError("varint overflow")


def fields(b):
    """Decode one message level: [(field number, wire type, value)]."""
    out, i = [], 0
    while i < len(b):
        tag, i = _varint(b, i)
        num, wire = tag >> 3, tag & 7
        if num == 0:
            raise ProtoError("field number zero")
        if wire == 0:
            v, i = _varint(b, i)
        elif wire == 1:
            v, i = None, i + 8
        elif wire == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
            if len(v) != n:
                raise ProtoError("truncated bytes")
        elif wire == 5:
            v, i = None, i + 4
        else:
            raise ProtoError("wire type %d" % wire)
        if i > len(b):
            raise ProtoError("truncated value")
        out.append((num, wire, v))
    return out


def _int(fs, num):
    for n, w, v in reversed(fs):
        if n == num and w == 0:
            return v
    return None


def _bytes(fs, num):
    for n, w, v in fs:
        if n == num and w == 2:
            return v
    return None


def _all_bytes(fs, num):
    return [v for n, w, v in fs if n == num and w == 2]


def _text(fs, num):
    for n, w, v in reversed(fs):
        if n == num and w == 2:
            try:
                s = v.decode("utf-8")
            except UnicodeDecodeError:
                return None
            return s if s.strip() else None
    return None


class Usage(object):
    __slots__ = ("model_id", "input", "total_output", "cw", "cr", "reasoning", "visible", "provider",
                 "message_id", "response_id", "provider_id")

    def __init__(self, blob):
        fs = fields(blob)
        self.model_id = _int(fs, 1) or None
        self.input = _int(fs, 2) or 0
        self.total_output = _int(fs, 3) or 0
        self.cw = _int(fs, 4) or 0
        self.cr = _int(fs, 5) or 0
        self.reasoning = _int(fs, 9) or 0
        self.visible = _int(fs, 10) or 0
        self.provider = _int(fs, 6) or None
        self.message_id = _text(fs, 7)
        self.response_id = _text(fs, 11)
        self.provider_id = _text(fs, 12)

    def counts(self):
        return (self.model_id, self.input, self.total_output, self.cw, self.cr, self.reasoning, self.visible)

    def has_tokens(self):
        return any(self.counts()[1:])

    def identities(self):
        out = []
        for prefix, v in (("response", self.response_id), ("provider", self.provider_id),
                          ("message", self.message_id)):
            if v:
                out.append("%s:%s" % (prefix, v))
        return out

    def preferred_id(self):
        if self.response_id:
            return self.response_id, 3
        if self.provider_id:
            return self.provider_id, 2
        return self.message_id, 1


def _timestamp(blob):
    fs = fields(blob)
    sec = _int(fs, 1)
    if not sec or sec <= 0:
        return None
    nanos = min(_int(fs, 2) or 0, 999999999)
    return sec + (nanos // 1000000) / 1000.0


def _usages(primary_blob, retry_blobs):
    primary = Usage(primary_blob) if primary_blob is not None else None
    retries = []
    for rb in retry_blobs:
        u = _bytes(fields(rb), 2)
        if u is not None:
            retries.append(Usage(u))
    if primary is not None:
        ids = set(primary.identities())
        for i, r in enumerate(retries):
            if r.counts() == primary.counts() and all(x in ids for x in r.identities()):
                del retries[i]          # retry_infos repeats the primary attempt once
                break
    return primary, retries


def parse_generation(blob):
    root = fields(blob)
    chat = _bytes(root, 1)
    if chat is None:
        raise ProtoError("missing chat model")
    cf = fields(chat)
    primary, retries = _usages(_bytes(cf, 4), _all_bytes(cf, 17))
    ts = None
    info = _bytes(cf, 9)
    if info is not None:
        tsb = _bytes(fields(info), 4)
        ts = _timestamp(tsb) if tsb is not None else None
    model = _text(cf, 19) or _text(cf, 21)
    steps = []
    for n, w, v in root:
        if n != 2:
            continue
        if w == 0:
            steps.append(v)
        elif w == 2:
            i = 0
            try:
                while i < len(v):
                    x, i = _varint(v, i)
                    steps.append(x)
            except ProtoError:
                pass
    return {"model": model, "model_id": _int(cf, 3) or None, "usage": primary, "retries": retries,
            "ts": ts, "steps": steps}


def parse_step(blob):
    fs = fields(blob)
    primary, retries = _usages(_bytes(fs, 9), _all_bytes(fs, 28))
    model, model_id, provider = None, None, None
    mi = _bytes(fs, 24)
    if mi is not None:
        mf = fields(mi)
        model = _text(mf, 12) or _text(mf, 8)
        model_id = _int(mf, 1) or None
        provider = _int(mf, 7) or None
    tsb = _bytes(fs, 8)
    if tsb is None:
        tsb = _bytes(fs, 1)
    return {"model": model, "model_id": model_id, "provider": provider, "usage": primary,
            "retries": retries, "ts": _timestamp(tsb) if tsb is not None else None}


# ------------------------------------------------------------ models

_ENUMS = {246: "gemini-2.5-pro", 312: "gemini-2.5-flash", 313: "gemini-2.5-flash-thinking",
          329: "gemini-2.5-flash-thinking", 330: "gemini-2.5-flash-lite", 281: "claude-sonnet-4",
          282: "claude-sonnet-4", 290: "claude-opus-4", 291: "claude-opus-4", 333: "claude-4.5-sonnet",
          334: "claude-4.5-sonnet", 340: "claude-4.5-haiku", 341: "claude-4.5-haiku",
          342: "model_openai_gpt_oss_120b_medium"}
_PLACEHOLDER = "model_placeholder_m"
_UNRESOLVED = "antigravity-model-"

_NAMES = {
    "gemini 3.8 flash": "gemini-3.8-flash", "gemini 3.8 flash thinking": "gemini-3.8-flash",
    "gemini 3.7 flash": "gemini-3.7-flash", "gemini 3.7 flash thinking": "gemini-3.7-flash",
    "gemini 3.7 pro": "gemini-3.7-pro", "gemini 3.7 pro thinking": "gemini-3.7-pro",
    "gemini 3.6 flash": "gemini-3.6-flash", "gemini 3 flash": "gemini-3.6-flash",
    "gemini 3.6 pro": "gemini-3.6-pro", "gemini 3 pro": "gemini-3-pro", "gemini 3 pro thinking": "gemini-3-pro",
    "gemini 2.5 flash": "gemini-2.5-flash", "gemini 2.5 pro": "gemini-2.5-pro",
    "gemini 2.0 flash": "gemini-2.0-flash", "gemini 2 flash": "gemini-2.0-flash", "gemini 2.0 pro": "gemini-2.0-pro",
    "gemini 1.5 flash": "gemini-1.5-flash", "gemini 1.5 pro": "gemini-1.5-pro",
    "model_placeholder_m318": "gemini-3.8-flash-high", "model_placeholder_m319": "gemini-3.8-flash-medium",
    "model_placeholder_m320": "gemini-3.8-flash-low", "model_placeholder_m298": "gemini-3.7-flash-high",
    "model_placeholder_m299": "gemini-3.7-flash-medium", "model_placeholder_m300": "gemini-3.7-flash-low",
    "model_placeholder_m71": "gemini-3.6-flash-high", "model_placeholder_m72": "gemini-3.6-flash-medium",
    "model_placeholder_m73": "gemini-3.6-flash-low", "model_placeholder_m417": "gemini-4-argon",
    "model_placeholder_m418": "gemini-4-argon", "model_placeholder_m419": "gemini-4-argon",
    "model_placeholder_m402": "claude-opus-5-5", "model_placeholder_m467": "gemini-4-neon", "model_placeholder_m50": "gemini-3.1-flash-lite",
    "model_placeholder_m26": "claude-opus-4-6", "model_placeholder_m35": "claude-sonnet-4-6",
    "model_placeholder_m36": "gemini-3.1-pro", "model_placeholder_m37": "gemini-3.1-pro",
    "model_placeholder_m16": "gemini-3.1-pro", "model_placeholder_m18": "gemini-3-flash-preview",
    "model_placeholder_m84": "gemini-3-flash-preview", "model_placeholder_m47": "gemini-3-flash-preview",
    "model_placeholder_m132": "gemini-3.5-flash-high", "model_placeholder_m133": "gemini-3.5-flash-high",
    "model_placeholder_m187": "gemini-3.5-flash-extra-low", "model_placeholder_m20": "gemini-3.5-flash-medium",
    "model_openai_gpt_oss_120b_medium": "gpt-oss-120b-medium",
    "gemini-pro-default": "gemini-3.1-pro", "gemini-pro-agent": "gemini-3.1-pro",
    "gemini-3-flash-agent": "gemini-3.5-flash-high", "gemini-3-flash-agent-a": "gemini-3.5-flash-high",
    "gemini-3-flash-agent-b": "gemini-3.5-flash-high", "gemini-3-flash-a": "gemini-3.5-flash-high",
    "gemini-3-flash-b": "gemini-3.5-flash-high", "gemini-3-flash-c": "gemini-3-flash-preview",
    "gemini-3-flash": "gemini-3-flash-preview", "gemini-3.5-flash-low": "gemini-3.5-flash-medium",
    "gemini-3.1-pro-high": "gemini-3.1-pro", "gemini-3.1-pro-low": "gemini-3.1-pro",
    "gemini-3-pro-high": "gemini-3-pro", "gemini-3-pro-low": "gemini-3-pro",
    "claude 3.7 sonnet": "claude-3-7-sonnet", "claude 3.7 sonnet thinking": "claude-3-7-sonnet",
    "claude 3.5 sonnet": "claude-3-5-sonnet", "claude 3.5 haiku": "claude-3-5-haiku", "claude 3 opus": "claude-3-opus",
}
_FLASH_EFFORT = re.compile(r"^(gemini-3\.[678]-flash)-(high|medium|low)$")


def model_name(raw):
    """Display name, enum or placeholder -> model id."""
    t = (raw or "").strip()
    if not t:
        return None
    low = t.lower()
    m = re.match(r"^([^(-]+?) \((high|medium|low)\)$", low)
    if m:
        variant = "%s-%s" % (m.group(1).replace(" ", "-"), m.group(2))
        if _FLASH_EFFORT.match(variant):
            return variant
    base = low.split("(", 1)[0].strip()
    if base in _NAMES:
        return _NAMES[base]
    conv = base.replace(" ", "-")
    if conv.startswith(("gemini-", "claude-", "gpt-")):
        return conv
    return t


def model_from_enum(n):
    if n is None:
        return None
    if n in _ENUMS:
        return model_name(_ENUMS[n])
    if n >= 1000:
        return model_name("%s%d" % (_PLACEHOLDER, n - 1000))
    return model_name("%s%d" % (_UNRESOLVED, n))


def _resolution(model):
    if model == DEFAULT_MODEL:
        return 0
    if model.startswith((_PLACEHOLDER, _UNRESOLVED)):
        return 1
    return 2


def _row_model(name, enum):
    if name and name.strip():
        return name
    return model_from_enum(enum)


_CLAUDE_OLD = re.compile(r"^claude-(\d)\.(\d)-(sonnet|haiku|opus)$")
_EFFORT_SUFFIX = re.compile(r"^(gemini-[\d.]+-flash)-(high|medium|low|extra-low)$")
_OSS = re.compile(r"^(gpt-oss-\d+b)-(high|medium|low)$")


def price_id(model):
    """Antigravity model id -> (price-table id, effort)."""
    m = _CLAUDE_OLD.match(model)
    if m:                                              # claude-4.5-sonnet -> claude-sonnet-4-5
        return "claude-%s-%s-%s" % (m.group(3), m.group(1), m.group(2)), None
    for rx in (_EFFORT_SUFFIX, _OSS):
        m = rx.match(model)
        if m:
            effort = m.group(2) if m.group(2) in EFFORTS else None
            return m.group(1), effort
    return normalize_model(model) or model, None


# ------------------------------------------------------------ events

class Event(object):
    __slots__ = ("ts", "ts_rank", "session", "model", "input", "output", "cw", "cr", "reasoning",
                 "total_output", "mid", "mid_rank", "ids", "path")


def _event(u, model, row_enum, ts, ids_ts, trajectory_ts, session, fallback_ids, path, quality, learned=None):
    if not u.has_tokens():
        return None
    ids = u.identities() or list(fallback_ids)
    stamp = ts
    if stamp is None:
        for i in ids + list(fallback_ids):
            if i in ids_ts:
                stamp = ids_ts[i]
                break
    if stamp is None and trajectory_ts is not None:
        stamp = (trajectory_ts, 1)
    if stamp is None:
        quality.skip("timestamp")
        return None
    total_out = max(u.total_output, u.visible + u.reasoning)
    out = max(u.visible, total_out - u.reasoning)
    reasoning = max(u.reasoning, total_out - out)
    id_model = model_from_enum(u.model_id)
    if id_model and _resolution(id_model) == 1 and learned and u.model_id in learned:
        id_model = learned[u.model_id]
    row_model = model_name(model) if model else None
    same = row_enum == u.model_id
    if id_model and _resolution(id_model) == 2:
        chosen = id_model
    elif row_model and same and _resolution(row_model) == 2:
        chosen = row_model
    else:
        chosen = id_model or row_model or DEFAULT_MODEL
    for i in ids:
        old = ids_ts.get(i)
        if old is None or stamp[1] > old[1] or (stamp[1] == old[1] and stamp[0] < old[0]):
            ids_ts[i] = stamp
    e = Event()
    e.ts, e.ts_rank = stamp
    e.session, e.model, e.path = session, chosen, path
    e.input, e.output, e.cw, e.cr = u.input, out, u.cw, u.cr
    e.reasoning, e.total_output = reasoning, total_out
    e.mid, e.mid_rank = u.preferred_id()
    e.ids = ids
    return e


def _merge(t, d):
    t.input = max(t.input, d.input)
    t.output = max(t.output, d.output)
    t.cw = max(t.cw, d.cw)
    t.cr = max(t.cr, d.cr)
    t.reasoning = max(t.reasoning, d.reasoning)
    t.total_output = max(t.total_output, d.total_output, t.output + t.reasoning)
    if _resolution(d.model) > _resolution(t.model):
        t.model = d.model
    if d.ts_rank > t.ts_rank or (d.ts_rank == t.ts_rank and d.ts < t.ts):
        t.ts, t.ts_rank = d.ts, d.ts_rank
    if d.mid_rank > t.mid_rank:
        t.mid, t.mid_rank = d.mid, d.mid_rank
    for i in d.ids:
        if i not in t.ids:
            t.ids.append(i)


def dedupe(events):
    slots, index = [], {}
    for e in events:
        hits = sorted(set(index[i] for i in e.ids if i in index))
        if not hits:
            for i in e.ids:
                index[i] = len(slots)
            slots.append(e)
            continue
        target = slots[hits[0]]
        for h in hits[1:]:
            if slots[h] is not None:
                _merge(target, slots[h])
                slots[h] = None
        _merge(target, e)
        for i in target.ids:
            index[i] = hits[0]
    return [e for e in slots if e is not None]


# ------------------------------------------------------------ reading

def _connect(path):
    try:
        con = sqlite3.connect(sqlite_uri(path), uri=True)
        con.execute("select 1 from sqlite_master limit 1")
        return con
    except sqlite3.OperationalError:
        # Some sandboxes refuse the locking a plain read-only open needs.
        return sqlite3.connect(sqlite_uri(path) + "&immutable=1", uri=True)


def _tables(con):
    return set(r[0] for r in con.execute("select name from sqlite_master where type = 'table'"))


def parse_db(path, quality):
    """Events of one conversation database, or None when it is not one."""
    session = os.path.splitext(os.path.basename(path))[0]
    con = _connect(path)
    try:
        tables = _tables(con)
        if "gen_metadata" not in tables:
            if "steps" in tables or "trajectory_metadata_blob" in tables:
                raise sqlite3.DatabaseError("unsupported schema")
            return None
        trajectory_ts = None
        if "trajectory_metadata_blob" in tables:
            for (blob,) in con.execute("select data from trajectory_metadata_blob order by rowid"):
                tb = _bytes(fields(bytes(blob)), 2)
                t = _timestamp(tb) if tb is not None else None
                if trajectory_ts is None:
                    trajectory_ts = t
        gens = [(idx, parse_generation(bytes(blob)))
                for idx, blob in con.execute("select idx, data from gen_metadata order by idx")]
        steps = []
        if "steps" in tables:
            steps = [(idx, parse_step(bytes(blob))) for idx, blob in con.execute(
                "select idx, metadata from steps where metadata is not null order by idx")]
    finally:
        con.close()

    def gen_ids(idx, g):
        if g["steps"]:
            return ["step:%s:%d" % (session, s) for s in g["steps"]]
        return ["gen:%s:%d" % (session, idx)]

    # Enum -> model id, from the records of this conversation that carry both a
    # model name and its enum: a step whose usage holds only an unmapped
    # placeholder enum takes the model a sibling record names for that enum.
    learned = {}
    for _, r in steps + gens:
        name = model_name(r["model"]) if r["model"] else None
        if r["model_id"] and name and _resolution(name) == 2:
            learned.setdefault(r["model_id"], name)
    gen_model = None
    for _, g in reversed(gens):
        gen_model = _row_model(g["model"], g["model_id"])
        if gen_model:
            break
    ids_ts = {}
    timed = [(s["ts"], ["step:%s:%d" % (session, idx)], s) for idx, s in steps if s["ts"] is not None]
    timed += [(g["ts"], gen_ids(idx, g), g) for idx, g in gens if g["ts"] is not None]
    for ts, ids, rec in timed:
        us = ([rec["usage"]] if rec["usage"] else []) + rec["retries"]
        for i in ids + [x for u in us for x in u.identities()]:
            cur = ids_ts.setdefault(i, (ts, 3))
            ids_ts[i] = (min(cur[0], ts), cur[1])
    events = []
    for idx, s in steps:
        model = _row_model(s["model"], s["model_id"]) or gen_model
        ts = (s["ts"], 3) if s["ts"] is not None else None
        fb = ["step:%s:%d" % (session, idx)]
        for u, fallback in ([(s["usage"], fb)] if s["usage"] else []) + [(r, []) for r in s["retries"]]:
            e = _event(u, model, s["model_id"], ts, ids_ts, trajectory_ts, session, fallback, path, quality, learned)
            if e:
                events.append(e)
    current = None
    for idx, g in gens:
        resolved = _row_model(g["model"], g["model_id"])
        if not resolved and g["usage"] is not None:
            resolved = model_from_enum(g["usage"].model_id)
        if resolved:
            current = resolved
        ts = (g["ts"], 3) if g["ts"] is not None else None
        fb = gen_ids(idx, g)
        for u, fallback in ([(g["usage"], fb)] if g["usage"] else []) + [(r, []) for r in g["retries"]]:
            e = _event(u, current, g["model_id"], ts, ids_ts, trajectory_ts, session, fallback, path, quality, learned)
            if e:
                events.append(e)
    return events


def _summaries(home):
    """conversation id -> (cwd, parent conversation id, source), per root."""
    out = {}
    for r in _roots(home):
        p = os.path.join(r, "conversation_summaries.db")
        if not os.path.exists(p):
            continue
        try:
            con = _connect(p)
            try:
                cols = set(row[1] for row in con.execute("pragma table_info(conversation_summaries)"))
                if "conversation_id" not in cols:
                    continue
                sel = ", ".join(c if c in cols else "''" for c in
                                ("workspace_uris", "parent_conversation_id", "source"))
                rows = con.execute("select conversation_id, %s from conversation_summaries" % sel).fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            continue
        for cid, uris, parent, source in rows:
            out[cid] = (_workspace(uris), parent or None, source or None)
    return out


def _workspace(uris):
    try:
        first = json.loads(uris)[0]
    except (ValueError, TypeError, IndexError, KeyError):
        return None
    if not isinstance(first, str):
        return None
    m = re.match(r"^file://(?:localhost)?(/[^?#]*)", first.strip(), re.I)
    if not m:
        return None                  # remote or non-file workspace
    raw = re.sub(rb"%([0-9A-Fa-f]{2})", lambda x: bytes([int(x.group(1), 16)]), m.group(1).encode("utf-8"))
    return raw.decode("utf-8", "replace").rstrip("/") or "/"


def scan(home, read_from, quality, progress=None):
    files = []
    for f in list_files(home):
        try:
            if os.path.getmtime(f) < read_from:
                continue
        except OSError:
            quality.files_unreadable += 1
            continue
        files.append(f)
    if progress:
        progress("Antigravity", len(files))
    events = []
    for path in files:
        quality.lines_seen += 1
        try:
            parsed = parse_db(path, quality)
        except (sqlite3.DatabaseError, ProtoError, IndexError):
            quality.lines_skipped += 1
            quality.note("antigravity: a conversation database could not be read")
            continue
        if parsed is None:
            continue
        quality.file_read(NAME)
        events += parsed
    if not events:
        return
    summaries = _summaries(home)
    for e in sorted(dedupe(events), key=lambda e: e.ts):
        cwd, parent, source = summaries.get(e.session, (None, None, None))
        model, effort = price_id(e.model)
        missing = [] if effort else ["effort"]
        if not cwd:
            missing.append("cwd")
        yield Call(NAME, e.mid or e.ids[0], e.ts, model, file_key=e.path,
                   session_id=parent or e.session, cwd=cwd, kind="subagent" if parent else "main",
                   effort=effort, originator=source,
                   input=e.input, output=e.total_output, reasoning=e.total_output - e.output,
                   cache_read=e.cr, cw5=e.cw, missing=missing)
