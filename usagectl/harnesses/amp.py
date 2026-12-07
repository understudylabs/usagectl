"""Amp: ~/.local/share/amp/threads/**/*.json, one JSON document per thread
(AMP_DATA_DIR replaces ~/.local/share/amp).

Format as Amp writes it. A thread is {id, messages,
usageLedger: {events}}. When the ledger has an events list, each event is
one call: {id, timestamp, model, tokens {input, output, total},
toMessageId}; its cache tokens live on the assistant message it billed
(messages[].messageId == toMessageId, usage.cacheCreationInputTokens and
cacheReadInputTokens). Without a ledger, each assistant message with a
usage block {inputTokens, outputTokens, cacheCreationInputTokens,
cacheReadInputTokens, totalTokens, model, timestamp} is one call.

A `total` above the sum of the known classes has no class:
those tokens are not priced; the call is counted as missing its token split
(a record with a total only is skipped and counted). Thread files record no working folder, effort or launcher, so Amp
sessions are "terminal". Credits are ignored: every harness is priced from
the same list prices. Message text is never kept.
"""
import glob
import json
import os

from ..traces import Call, env_roots, normalize_model, parse_ts

NAME = "amp"
ROOT = ".local/share/amp/threads"


def _roots(home):
    return [os.path.join(d, "threads") for d in env_roots(home, "AMP_DATA_DIR", [".local/share/amp"])]


def exists(home):
    return any(os.path.isdir(r) for r in _roots(home))


def list_files(home):
    out = []
    for r in _roots(home):
        out += glob.glob(os.path.join(r, "**", "*.json"), recursive=True)
    return sorted(out)


def _n(d, key):
    v = d.get(key) if isinstance(d, dict) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return max(int(v), 0)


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
        progress("Amp", len(files))
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.lines_seen += 1
        try:
            thread = json.loads(text)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if not isinstance(thread, dict):
            continue
        quality.file_read(NAME)
        for c in parse_thread(thread, path, quality):
            yield c


def parse_thread(thread, path, quality):
    messages = [m for m in thread.get("messages") or [] if isinstance(m, dict)] \
        if isinstance(thread.get("messages"), list) else []
    ledger = thread.get("usageLedger")
    events = ledger.get("events") if isinstance(ledger, dict) else None
    tid = thread.get("id") if isinstance(thread.get("id"), str) and thread.get("id").strip() else None
    if isinstance(events, list):
        records = _ledger(events, messages)
    else:
        records = _messages(messages)
    for i, (rid, ts_raw, model, inp, out, cw, cr, total) in enumerate(records):
        if tid is None:
            quality.skip("thread id")
            continue
        known = inp + out + cw + cr
        if not known:
            if total > 0:
                quality.skip("tokens without a class")   # a total-only record: nothing to price
            continue
        if not model:
            quality.skip("model")
            continue
        ts = parse_ts(ts_raw)
        if ts is None:
            quality.skip("timestamp")
            continue
        missing = ["effort", "cwd"]
        if total > known:
            missing.append("token split")
        yield Call(NAME, "%s:%s" % (tid, rid if rid is not None else "#%d" % i), ts,
                   normalize_model(model) or "?", file_key=path, session_id=tid,
                   input=inp, output=out, cache_read=cr, cw5=cw, missing=missing)


def _ledger(events, messages):
    cache = {}
    for m in messages:
        mid = m.get("messageId")
        if m.get("role") == "assistant" and isinstance(mid, int) and not isinstance(mid, bool):
            u = m.get("usage") if isinstance(m.get("usage"), dict) else {}
            cache[mid] = (_n(u, "cacheCreationInputTokens"), _n(u, "cacheReadInputTokens"))
    for e in events:
        if not isinstance(e, dict) or not isinstance(e.get("tokens"), dict):
            continue
        t = e["tokens"]
        to = e.get("toMessageId")
        cw, cr = cache.get(to, (0, 0)) if isinstance(to, int) and not isinstance(to, bool) else (0, 0)
        yield (e.get("id"), e.get("timestamp"), e.get("model"),
               _n(t, "input"), _n(t, "output"), cw, cr, _n(t, "total"))


def _messages(messages):
    for m in messages:
        u = m.get("usage")
        if m.get("role") != "assistant" or not isinstance(u, dict):
            continue
        mid = m.get("messageId")
        yield (mid if isinstance(mid, (int, str)) and not isinstance(mid, bool) else None,
               u.get("timestamp") or m.get("timestamp"), u.get("model") or m.get("model"),
               _n(u, "inputTokens"), _n(u, "outputTokens"), _n(u, "cacheCreationInputTokens"),
               _n(u, "cacheReadInputTokens"), _n(u, "totalTokens"))
