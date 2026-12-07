"""GitHub Copilot CLI: ~/.copilot/session-state/<session id>/events.jsonl.

Format as Copilot CLI writes it. Current Copilot CLI
versions write one `session.usage_record` event per model call:
data.usage {model, inputTokens (includes both cache buckets), outputTokens
(includes reasoningTokens), cacheReadTokens, cacheWriteTokens,
reasoningTokens, accounting {sourceSessionId, sequence}, interactionType}.
A call copied into another session's file keeps its (sourceSessionId,
sequence) and counts once, attributed to the source session.

Older sessions have no usage records, only `session.shutdown` events whose
modelMetrics.<model>.usage totals every call of the session so far. The
first shutdown counts as is and each later one as the
difference from the previous one (per model); in a session with usage
records only the shutdowns written before the first record count, and a
shutdown or checkpoint with usageAccountingWatermarks means records hold
the calls. These interval rows are not single calls and are flagged as
missing their per-call usage. Usage checkpoints carry no tokens.

Not read: the opt-in OpenTelemetry export
(~/.copilot/otel) and Copilot's credit totals (nano-AIU); every harness is
priced from the same list prices. The working folder and branch come from
session.start data.context; workspace.yaml's client_name is the originator
(`vscode-agent-host` when VS Code runs the session). Messages are never kept.
"""
import glob
import json
import os
import re

from ..traces import Call, env_roots, normalize_model, parse_file_cached, parse_ts

NAME = "copilot"
ROOT = ".copilot/session-state"
RECORD, SHUTDOWN, CHECKPOINT, START = ("session.usage_record", "session.shutdown",
                                       "session.usage_checkpoint", "session.start")
MARKS = tuple('"%s"' % t for t in (RECORD, SHUTDOWN, CHECKPOINT, START))


def _root(home):
    # COPILOT_HOME relocates ~/.copilot (one folder).
    return os.path.join(env_roots(home, "COPILOT_HOME", [".copilot"], single=True)[0], "session-state")


def exists(home):
    return os.path.isdir(_root(home))


def list_files(home):
    return sorted(glob.glob(os.path.join(_root(home), "*", "events.jsonl")))


def model_id(raw):
    m = (raw or "").strip()
    m = re.sub(r"-1m(-internal)?$", "", m)
    return normalize_model(m)


def _n(d, key):
    v = d.get(key) if isinstance(d, dict) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return max(int(v), 0)


def _tokens(u):
    cr, cw = _n(u, "cacheReadTokens"), _n(u, "cacheWriteTokens")
    return {"input": max(_n(u, "inputTokens") - cr - cw, 0), "output": _n(u, "outputTokens"),
            "reasoning": _n(u, "reasoningTokens"), "cache_read": cr, "cw5": cw}


def _client_name(folder):
    try:
        with open(os.path.join(folder, "workspace.yaml"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("client_name:"):
                    return line.split(":", 1)[1].strip().strip("'\"") or None
    except OSError:
        pass
    return None


def _parse_file(path, quality):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        quality.files_unreadable += 1
        return None
    quality.file_read(NAME)
    return list(parse_lines(lines, path, quality)), {}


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
        progress("Copilot CLI", len(files))
    step = getattr(progress, "step", None)
    for path in files:
        client = _client_name(os.path.dirname(path)) or ""
        res = parse_file_cached(NAME, path, quality, _parse_file, extra_key=client)
        if step:
            step()
        if res is None:
            continue
        for c in res[0]:
            yield c


def parse_lines(lines, path, quality):
    folder = os.path.dirname(path)
    sid = os.path.basename(folder)
    cwd, branch = None, None
    records, shutdowns = [], []
    covered = False                    # usage records (here or elsewhere) hold this session's calls
    for idx, line in enumerate(lines):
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
        data = d.get("data") if isinstance(d.get("data"), dict) else {}
        if t == START:
            ctx = data.get("context") if isinstance(data.get("context"), dict) else {}
            cwd = ctx.get("cwd") or cwd
            branch = ctx.get("branch") or branch
            continue
        ts = parse_ts(d.get("timestamp"))
        if t == RECORD:
            u = data.get("usage")
            if not isinstance(u, dict) or not model_id(u.get("model")):
                continue
            if ts is None:
                quality.skip("timestamp")
                continue
            covered = True
            acc = u.get("accounting") if isinstance(u.get("accounting"), dict) else {}
            src, seq = acc.get("sourceSessionId"), _n(acc, "sequence")
            if src and seq > 0:
                key = "usage-record:%s:%d" % (src, seq)
            elif d.get("id"):
                key = "usage-record:%s:event:%s" % (sid, d["id"])
            else:
                key = "usage-record:%s:line:%d" % (sid, idx)
            records.append((ts, key, src or sid, u))
            continue
        if t not in (SHUTDOWN, CHECKPOINT):
            continue
        wm = data.get("usageAccountingWatermarks")
        if isinstance(wm, dict) and any(isinstance(v, int) and not isinstance(v, bool) and v > 0
                                        for v in wm.values()):
            covered = True
        if covered or t != SHUTDOWN:
            continue
        if ts is None:
            quality.skip("timestamp")
            continue
        metrics = data.get("modelMetrics") if isinstance(data.get("modelMetrics"), dict) else {}
        for raw, m in sorted(metrics.items()):
            if not isinstance(m, dict) or not isinstance(m.get("usage"), dict):
                continue
            mid = model_id(raw)
            tok = _tokens(m["usage"])
            requests = _n(m.get("requests") if isinstance(m.get("requests"), dict) else {}, "count")
            if mid and (any(tok.values()) or requests):
                shutdowns.append((ts, d.get("id") or "line:%d" % idx, mid, tok))
    base = dict(file_key=path, cwd=cwd, branch=branch, originator=_client_name(folder))
    missing = ["effort"] + ([] if cwd else ["cwd"])
    for ts, key, session, u in records:
        sub = u.get("interactionType") == "conversation-subagent"
        yield Call(NAME, key, ts, model_id(u.get("model")), session_id=session,
                   kind="subagent" if sub else "main", missing=missing, **dict(base, **_tokens(u)))
    previous = {}
    for ts, eid, mid, tok in sorted(shutdowns, key=lambda r: r[0]):
        prev = previous.get(mid)
        previous[mid] = tok
        diff = dict((k, max(v - prev[k], 0)) for k, v in tok.items()) if prev else tok
        yield Call(NAME, "shutdown:%s:%s:%s" % (sid, eid, mid), ts, mid, session_id=sid,
                   missing=missing + ["per-call usage"], **dict(base, **diff))
