"""Kimi CLI: ~/.kimi/sessions/<work dir hash>/<session id>/wire.jsonl (also
under agents/<agent>/ for subagents, and the same layout under ~/.kimi-code).

Format as Kimi CLI writes it. Two record shapes count:
- `usage.record` with usageScope `turn`: usage {inputOther (uncached),
  output, inputCacheCreation, inputCacheRead}, time (epoch ms), model
  (a `kimi-code/` prefix is dropped; default `kimi-for-coding`);
- legacy StatusUpdate messages: message.payload.token_usage {input_other,
  output, input_cache_creation, input_cache_read, total}, timestamp (epoch
  seconds), message_id; the model is config.json's `model` in the data
  folder, else `kimi-for-coding`.
Classes are disjoint, as recorded; a total above them is not billed.

A record copied into another file counts once: copies match on session,
message id, time, model and token counts, keeping the one with the most
output (a copy without output matches when its unclassed total equals the
complete copy's output). `kimi-for-coding` is the Kimi Code plan alias;
the price table prices it as Kimi K2.5 before 2026-04-21 and K2.6 from then.
KIMI_DATA_DIR (comma-separated) replaces the defaults.
Messages are never kept.
"""
import json
import os

from ..traces import Call, env_roots, mtime_ok, normalize_model, num, parse_ts

NAME = "kimi"
DEFAULT_MODEL = "kimi-for-coding"
MARKS = ('"token_usage"', '"usage.record"')


def roots(home):
    return env_roots(home, "KIMI_DATA_DIR", [".kimi", ".kimi-code"])


def list_files(home):
    """(path, session id, data root, subagent?) of every wire.jsonl."""
    out = []
    for r in roots(home):
        base = os.path.join(r, "sessions")
        for dirpath, _dirs, names in os.walk(base):
            if "wire.jsonl" not in names:
                continue
            rel = os.path.relpath(dirpath, base).split(os.sep)
            if len(rel) == 2:
                out.append((os.path.join(dirpath, "wire.jsonl"), rel[1], r, False))
            elif len(rel) == 4 and rel[2] == "agents":
                out.append((os.path.join(dirpath, "wire.jsonl"), rel[1], r, True))
    return sorted(set(out))


def exists(home):
    return bool(list_files(home))


def _config_model(root, cache):
    if root not in cache:
        model = None
        try:
            with open(os.path.join(root, "config.json"), encoding="utf-8") as fh:
                m = json.load(fh).get("model")
            model = m if isinstance(m, str) and m.strip() else None
        except (OSError, ValueError, AttributeError):
            pass
        cache[root] = model or DEFAULT_MODEL
    return cache[root]


def scan(home, read_from, quality, progress=None):
    files = [f for f in list_files(home) if mtime_ok(f[0], read_from, quality)]
    if progress:
        progress("Kimi CLI", len(files))
    configs = {}
    for path, sid, root, sub in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.file_read(NAME)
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
            rec = parse_record(d, lambda: _config_model(root, configs))
            if rec is None:
                continue
            ts, model, mid, inp, out, cw, cr, total = rec
            if ts is None:
                quality.skip("timestamp")
                continue
            rest = max(total - (inp + out + cw + cr), 0)
            # copy key: a copy that lost its output matches on the unclassed rest.
            key = "%s|%s|%d|%s|%d|%d|%d|%d" % (sid, mid or "", int(round(ts * 1000)), model, inp,
                                               out if out else rest, cw, cr)
            missing = ["effort", "cwd"] + (["token split"] if rest else [])
            yield Call(NAME, key, ts, normalize_model(model) or "?", file_key=path, session_id=sid,
                       kind="subagent" if sub else "main", input=inp, output=out, cache_read=cr, cw5=cw,
                       missing=missing)


def parse_record(d, config_model):
    """-> (ts, model, message id, input, output, cache write, cache read, total) or None."""
    if d.get("type") == "usage.record":
        if d.get("usageScope") != "turn" or not isinstance(d.get("usage"), dict):
            return None
        u = d["usage"]
        inp, out = num(u, "inputOther"), num(u, "output")
        cw, cr = num(u, "inputCacheCreation"), num(u, "inputCacheRead")
        if not (inp or out or cw or cr):
            return None
        t = d.get("time")
        ts = t / 1000.0 if isinstance(t, int) and not isinstance(t, bool) else None
        raw = d.get("model") if isinstance(d.get("model"), str) and d.get("model") else DEFAULT_MODEL
        model = raw[len("kimi-code/"):] if raw.startswith("kimi-code/") else raw
        return ts, model, None, inp, out, cw, cr, inp + out + cw + cr
    if d.get("type") == "metadata":
        return None
    m = d.get("message")
    if not isinstance(m, dict) or m.get("type") != "StatusUpdate":
        return None
    p = m.get("payload") if isinstance(m.get("payload"), dict) else {}
    u = p.get("token_usage")
    if not isinstance(u, dict):
        return None
    inp, out = num(u, "input_other"), num(u, "output")
    cw, cr, total = num(u, "input_cache_creation"), num(u, "input_cache_read"), num(u, "total")
    if not (inp or out or cw or cr or total):
        return None
    t = d.get("timestamp")
    ts = parse_ts(float(t)) if isinstance(t, (int, float)) and not isinstance(t, bool) else None
    mid = p.get("message_id") if isinstance(p.get("message_id"), str) else None
    return ts, config_model(), mid, inp, out, cw, cr, max(total, inp + out + cw + cr)
