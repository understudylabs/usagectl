"""Grok Build CLI: ~/.grok/sessions/<url-encoded cwd>/<session id>/updates.jsonl.

Format as Grok Build writes it. Only completed turns
count: each params.update with sessionUpdate `turn_completed` carries
usage {inputTokens (includes cache reads and writes), outputTokens
(includes reasoning), cachedReadTokens, cacheCreationTokens,
reasoningTokens, costUsdTicks, modelUsage {<model>: same fields}}. One turn
is one record per model of modelUsage (or one record for the session's
current model when modelUsage is absent). A turn aggregates several API
requests, so it is flagged as missing its per-call usage.

Token classes: cache read = cachedReadTokens (at most input); cache write =
cacheCreationTokens (at most what is left); uncached input = the rest;
output as recorded (reasoning is part of it). Dated by
params._meta.agentTimestampMs, else the envelope's timestamp (seconds).
Grok's own cost (costUsdTicks) is ignored: every harness is priced from the
same list prices, and a `-build` model name is priced as its base model
(grok-4.5-build -> grok-4.5, -build-fast -> -fast).

A turn counts once per (event id, model), or per (session, time, model,
tokens) without an event id. summary.json gives the session id, working
folder and current model. A killed session never writes turn_completed: its
usage is not on disk in a form that can be priced (logs/unified.jsonl has no
model ids). GROK_HOME replaces ~/.grok.
"""
import json
import os
import re

from ..traces import Call, env_roots, mtime_ok, normalize_model, num

NAME = "grok"
MARK = '"turn_completed"'


def roots(home):
    return env_roots(home, "GROK_HOME", [".grok"], single=True)


def list_files(home):
    out = []
    for r in roots(home):
        for dirpath, _dirs, names in os.walk(os.path.join(r, "sessions")):
            if "updates.jsonl" in names:
                out.append(os.path.join(dirpath, "updates.jsonl"))
    return sorted(out)


def exists(home):
    return bool(list_files(home))


def unquote(s):
    """Percent-decode a folder name (the session folder's url-encoded cwd)."""
    raw = re.sub(rb"%([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), s.encode("utf-8"))
    return raw.decode("utf-8", "replace")


def price_model(raw):
    m = raw.strip()
    if m.endswith("-build-fast"):
        m = m[:-len("-build-fast")] + "-fast"
    elif m.endswith("-build"):
        m = m[:-len("-build")]
    return normalize_model(m)


def _meta(path):
    folder = os.path.dirname(path)
    sid = os.path.basename(folder)
    cwd = unquote(os.path.basename(os.path.dirname(folder)))
    model = None
    try:
        with open(os.path.join(folder, "summary.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        info = s.get("info") if isinstance(s.get("info"), dict) else {}
        sid = info.get("id") if isinstance(info.get("id"), str) and info.get("id") else sid
        c = info.get("cwd") or s.get("git_root_dir")
        cwd = c if isinstance(c, str) and c else cwd
        m = s.get("current_model_id")
        model = m if isinstance(m, str) and m.strip() else None
    except (OSError, ValueError, AttributeError):
        pass
    return sid, (cwd if cwd.startswith("/") else None), model


def _ts(d, params):
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    ms = meta.get("agentTimestampMs")
    if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms > 0:
        return int(ms) / 1000.0
    s = d.get("timestamp")
    if isinstance(s, (int, float)) and not isinstance(s, bool) and s > 0:
        return float(int(s))
    return None


def scan(home, read_from, quality, progress=None):
    files = [f for f in list_files(home) if mtime_ok(f, read_from, quality)]
    if progress:
        progress("Grok Build", len(files))
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.file_read(NAME)
        sid0, cwd, default_model = _meta(path)
        for line in lines:
            if MARK not in line:
                continue
            quality.lines_seen += 1
            try:
                d = json.loads(line)
            except ValueError:
                quality.lines_skipped += 1
                continue
            params = d.get("params") if isinstance(d, dict) and isinstance(d.get("params"), dict) else None
            upd = params.get("update") if params and isinstance(params.get("update"), dict) else None
            if not upd or upd.get("sessionUpdate") != "turn_completed" or not isinstance(upd.get("usage"), dict):
                continue
            for c in _turn(d, params, upd["usage"], path, sid0, cwd, default_model, quality):
                yield c


def _turn(d, params, usage, path, sid0, cwd, default_model, quality):
    mu = usage.get("modelUsage")
    if isinstance(mu, dict) and mu:
        rows = sorted((k, v) for k, v in mu.items() if isinstance(v, dict))
    else:
        rows = [(default_model or "unknown", usage)]
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    eid = meta.get("eventId") if isinstance(meta.get("eventId"), str) and meta.get("eventId") else None
    sid = params.get("sessionId") if isinstance(params.get("sessionId"), str) and params.get("sessionId") else sid0
    ts = None
    for raw, u in rows:
        total_in = num(u, "inputTokens")
        cr = min(num(u, "cachedReadTokens"), total_in)
        cw = min(num(u, "cacheCreationTokens"), total_in - cr)
        inp = total_in - cr - cw
        out, reasoning = num(u, "outputTokens"), num(u, "reasoningTokens")
        if not (inp or out or cr or cw or reasoning):
            continue
        ts = ts or _ts(d, params)
        if ts is None:
            quality.skip("timestamp")
            return
        key = "event:%s:%s" % (eid, raw) if eid else "content:%s|%d|%s|%d|%d|%d|%d|%d" % (
            sid, int(ts * 1000), raw, inp, out, cr, cw, reasoning)
        missing = ["per-call usage", "effort"] + ([] if cwd else ["cwd"])
        model = price_model(raw) if raw != "unknown" else None
        if not model:
            missing.append("model")
            model = "?"
        yield Call(NAME, key, ts, model, file_key=path, session_id=sid, cwd=cwd,
                   input=inp, output=out, reasoning=min(reasoning, out), cache_read=cr, cw5=cw,
                   missing=missing)
