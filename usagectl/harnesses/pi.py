"""pi: ~/.pi/agent/sessions/**/*.jsonl (PI_AGENT_DIR replaces the
folder).

A `session` header gives the session id and cwd; `thinking_level_change`
records set the effort; one call per assistant message with message.usage
{input (uncached), output, cacheRead, cacheWrite, reasoning}. pi's own per-message cost is ignored:
every harness is priced from the same table.
"""
import glob
import json
import os

from ..traces import Call, env_roots, normalize_model, parse_file_cached, parse_ts

NAME = "pi"
ROOT = ".pi/agent/sessions"
MARKS = ('"usage"', '"type":"session"', '"thinking_level_change"', '"type": "session"')


def _roots(home):
    return env_roots(home, "PI_AGENT_DIR", [ROOT])


def exists(home):
    return any(os.path.isdir(r) for r in _roots(home))


def list_files(home):
    out = []
    for r in _roots(home):
        out += glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True)
    return out


def _parse_file(path, quality):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        quality.files_unreadable += 1
        return None
    quality.file_read(NAME)
    sid, cwd, level = os.path.basename(path), None, None
    records = []
    for line in lines:
        if not any(m in line for m in MARKS):
            continue
        quality.lines_seen += 1
        try:
            d = json.loads(line)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if not isinstance(d, dict):
            quality.lines_skipped += 1
            continue
        t = d.get("type")
        if t == "session":
            sid = d.get("id") or sid
            cwd = d.get("cwd") or cwd
            continue
        if t == "thinking_level_change":
            level = d.get("thinkingLevel") or level
            continue
        m = d.get("message")
        if t != "message" or not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        u = m.get("usage")
        if not isinstance(u, dict):
            continue
        ts = parse_ts(d.get("timestamp")) or parse_ts(m.get("timestamp"))
        if ts is None:
            quality.skip("timestamp")
            continue
        effort = m.get("thinkingLevel") or level
        if effort not in ("low", "medium", "high", "xhigh", "max"):
            effort = None
        model = normalize_model(m.get("model")) or "?"
        try:
            c = Call(NAME, m.get("responseId") or "%s:%s" % (sid, d.get("id")), ts, model,
                     file_key=path, session_id=sid, cwd=cwd, effort=effort, originator="pi",
                     input=int(u.get("input") or 0), output=int(u.get("output") or 0),
                     reasoning=int(u.get("reasoning") or 0),
                     cache_read=int(u.get("cacheRead") or 0), cw5=int(u.get("cacheWrite") or 0),
                     missing=[] if effort else ["effort"])
        except (TypeError, ValueError):
            quality.skip("usage")
            continue
        records.append(c)
    return records, {}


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
        progress("pi", len(files))
    step = getattr(progress, "step", None)
    for path in files:
        res = parse_file_cached(NAME, path, quality, _parse_file)
        if step:
            step()
        if res is None:
            continue
        for c in res[0]:
            yield c
