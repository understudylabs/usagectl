"""DeepSeek Harness (dsh): ~/.dsh/sessions/<project>/<session id>/session.jsonl
or session.v<N>.jsonl, optionally zstd-compressed (.zstd).

Format as DeepSeek Harness writes it. Only the newest log
generation of a session folder is read (session.jsonl is generation 0).
The first record is the session header {type: session, id, createdAt (ms),
cwd, isSeeded}; then events:
- request/header (data.header.config {provider, model}) and request/context
  (data {provider, model}) set the route of the requests that follow;
- assistant/message and assistant/attempt carry one request's usage in
  data.usage, else in the last `usage` chunk of data.stream;
- compaction/summary carries its own provider, model and usage;
- session/end-seed with data.inherited ends the history a fork copied from
  its parent: usage before it is the parent's and is dropped (a seeded log
  with no such marker is all parent usage and is dropped).
Usage {inputTokens (uncached), outputTokens, cacheReadTokens,
cacheWriteTokens, totalTokens}: disjoint classes, as recorded. An event is
dated by its time (ms), else the header's createdAt.

An event without outputTokens gets no output here (it is not inferred as
total - the other classes); a total above the classes
is never billed and flags the call as missing its token split.

A request counts once per (session, seq), keeping the copy with the most
billable tokens (the first on a tie). DSH_HOME (comma-separated)
replaces ~/.dsh. Compressed logs need Python 3.14's compression.zstd or the
zstd command, as for Codex; a log that cannot be decompressed is skipped
and counted in the footer. A log whose last zstd frame is cut (still being
written) keeps the complete frames before the cut, with a
footer note. Messages are never kept.
"""
import json
import os
import re

from ..traces import Call, env_roots, mtime_ok, normalize_model, num
from . import codex

NAME = "dsh"
_LOG = re.compile(r"^session(?:\.v(\d+))?\.jsonl(\.zstd)?$")
MARKS = ("request/header", "request/context", "session/end-seed", "assistant/message", "assistant/attempt",
         "compaction/summary", "request\\/", "session\\/", "assistant\\/", "compaction\\/")


def roots(home):
    return env_roots(home, "DSH_HOME", [".dsh"])


def list_files(home):
    """The newest log generation of every session folder."""
    out, seen = [], set()
    for r in roots(home):
        base = os.path.join(r, "sessions")
        try:
            projects = sorted(os.listdir(base))
        except OSError:
            continue
        for p in projects:
            try:
                sessions = sorted(os.listdir(os.path.join(base, p)))
            except OSError:
                continue
            for s in sessions:
                folder = os.path.join(base, p, s)
                try:
                    names = os.listdir(folder)
                except OSError:
                    continue
                best = None
                for n in names:
                    m = _LOG.match(n)
                    if m:
                        gen = int(m.group(1) or 0)
                        rank = (gen, 0 if m.group(2) else 1)     # plain text over .zstd at equal generation
                        if best is None or rank > best[0]:
                            best = (rank, n)
                if best:
                    path = os.path.join(folder, best[1])
                    real = os.path.realpath(path)
                    if real not in seen:
                        seen.add(real)
                        out.append(path)
    return out


def exists(home):
    return bool(list_files(home))


def _read(path, quality):
    if path.endswith(".zstd"):
        reader = codex.zstd_reader()
        text, torn = codex.read_zst_frames(path, reader) if reader else (None, False)
        if text is None:
            quality.zst_skipped += 1
            return None, False
        quality.zst_read += 1
        quality.zst_reader = reader
        return text.splitlines(), torn
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.readlines(), False
    except OSError:
        quality.files_unreadable += 1
        return None, False


def scan(home, read_from, quality, progress=None):
    files = [f for f in list_files(home) if mtime_ok(f, read_from, quality)]
    if progress:
        progress("DeepSeek Harness", len(files))
    kept = {}
    torn = 0
    for path in files:
        lines, cut = _read(path, quality)
        if lines is None:
            continue
        torn += cut
        quality.file_read(NAME)
        for c in parse_lines(lines, path, quality):
            cur = kept.get(c.msg_id)
            # keep the copy with more billable tokens, then more output; else the first
            if cur is None or (c.tokens, c.output) > (cur.tokens, cur.output):
                kept[c.msg_id] = c
    codex.torn_note(quality, "DeepSeek Harness", torn)
    for c in kept.values():
        yield c


def _settled_usage(data):
    if isinstance(data.get("usage"), dict):
        return data["usage"]
    stream = data.get("stream")
    if isinstance(stream, list):
        for rec in reversed(stream):
            chunk = rec.get("chunk") if isinstance(rec, dict) and rec.get("type") == "chunk" else None
            if isinstance(chunk, dict) and chunk.get("type") == "usage" and isinstance(chunk.get("usage"), dict):
                return chunk["usage"]
    return None


def parse_lines(lines, path, quality):
    header = None
    awaiting_seed = False
    route = (None, None)
    entries = []
    for line in lines:
        if header is None:
            if not line.strip():
                continue
            try:
                h = json.loads(line)
            except ValueError:
                h = None
            if not isinstance(h, dict) or h.get("type") != "session":
                quality.skip("session header")
                return
            sid = h.get("id") if isinstance(h.get("id"), str) and h.get("id") else \
                os.path.basename(os.path.dirname(path))
            created = h.get("createdAt")
            created = created / 1000.0 if isinstance(created, int) and not isinstance(created, bool) and created > 0 \
                else None
            cwd = h.get("cwd") if isinstance(h.get("cwd"), str) and h.get("cwd") else None
            header = (sid, created, cwd)
            awaiting_seed = h.get("isSeeded") is True
            continue
        if not any(m in line for m in MARKS):
            continue
        quality.lines_seen += 1
        try:
            d = json.loads(line)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if not isinstance(d, dict) or not isinstance(d.get("data"), dict):
            continue
        t, data = d.get("type"), d["data"]
        if t == "request/header":
            hd = data.get("header") if isinstance(data.get("header"), dict) else {}
            cfg = hd.get("config") if isinstance(hd.get("config"), dict) else {}
            if cfg.get("model"):
                route = (cfg.get("provider"), cfg.get("model"))
            continue
        if t == "request/context":
            if data.get("model"):
                route = (data.get("provider"), data.get("model"))
            continue
        if t == "session/end-seed":
            if data.get("inherited") is True:
                entries = []
                awaiting_seed = False
            continue
        if t in ("assistant/message", "assistant/attempt"):
            usage, model = _settled_usage(data), route[1]
        elif t == "compaction/summary":
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
            model = data.get("model")
        else:
            continue
        if usage is None:
            continue
        inp, cr, cw = num(usage, "inputTokens"), num(usage, "cacheReadTokens"), num(usage, "cacheWriteTokens")
        out, total = num(usage, "outputTokens"), num(usage, "totalTokens")
        if not (inp or out or cr or cw):
            if total:
                quality.skip("tokens without a class")
            continue
        tm = d.get("time")
        ts = tm / 1000.0 if isinstance(tm, int) and not isinstance(tm, bool) and tm > 0 else header[1]
        if ts is None:
            quality.skip("timestamp")
            continue
        seq = d.get("seq")
        sid = header[0]
        if isinstance(seq, int) and not isinstance(seq, bool):
            key = "%s:%d" % (sid, seq)
        else:
            key = "%s:%d:%s:%d:%d:%d:%d" % (sid, int(ts * 1000), model or "unknown", inp, out, cw, cr)
        missing = ["effort"] + ([] if header[2] else ["cwd"])
        if total > inp + out + cr + cw:
            missing.append("token split")
        norm = normalize_model(model) if isinstance(model, str) and model.strip() else None
        if not norm:
            missing.append("model")
            norm = "?"
        entries.append(Call(NAME, key, ts, norm, file_key=path, session_id=sid, cwd=header[2],
                            input=inp, output=out, cache_read=cr, cw5=cw, missing=missing))
    if awaiting_seed:
        return                        # a seeded fork log without its end marker: all parent usage
    for c in entries:
        yield c
