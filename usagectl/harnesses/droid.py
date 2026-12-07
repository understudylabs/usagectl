"""Droid (Factory): ~/.factory/sessions/**/<session id>.settings.json.

Format as Droid writes it. Droid keeps cumulative
session counters in each session's settings file, next to its JSONL
transcript: tokenUsage {inputTokens, outputTokens, cacheCreationTokens,
cacheReadTokens, thinkingTokens, totalTokens}. One settings file is one
record: the whole session's tokens, dated by providerLockTimestamp (else
the file's modification time). These are session totals, not single calls,
so the record is flagged as missing its per-call usage.

Token classes: input, output, cache write and cache read as recorded;
thinking tokens are billed as output on top of outputTokens (at the
output rate). A totalTokens above those classes has no class: it is not
billed and the record is flagged as missing its token split.

The model is settings.model, else the first "Model: <id>" in the sidecar
transcript's first 500 lines; a `custom:` prefix and bracketed suffixes are
dropped. DROID_SESSIONS_DIR (comma-separated) replaces ~/.factory/sessions.
Settings files record no working folder or effort. Prompts are never read.
"""
import glob
import json
import os
import re

from ..traces import Call, env_roots, mtime_ok, normalize_model, num, parse_ts

NAME = "droid"
SUFFIX = ".settings.json"


def roots(home):
    return env_roots(home, "DROID_SESSIONS_DIR", [".factory/sessions"])


def exists(home):
    return any(os.path.isdir(r) for r in roots(home))


def list_files(home):
    out = []
    for r in roots(home):
        out += glob.glob(os.path.join(r, "**", "*" + SUFFIX), recursive=True)
    return sorted(set(out))


def model_name(raw):
    """Droid model label -> price-table id: drop `custom:` and [..] parts."""
    if not isinstance(raw, str):
        return None
    m = raw.strip()
    if m.startswith("custom:"):
        m = m[len("custom:"):]
    m = re.sub(r"\[[^\]]*\]", "", m).strip().rstrip("-").strip()
    return normalize_model(m) if m else None


def _sidecar_model(path):
    side = path[:-len(SUFFIX)] + ".jsonl"
    try:
        with open(side, encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i >= 500:
                    break
                if "Model:" in line:
                    raw = re.split(r'["\\\[]', line.split("Model:", 1)[1], 1)[0].strip()
                    if raw:
                        return raw
    except OSError:
        pass
    return None


def scan(home, read_from, quality, progress=None):
    files = [f for f in list_files(home) if mtime_ok(f, read_from, quality)]
    if progress:
        progress("Droid", len(files))
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            mtime = os.path.getmtime(path)
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.lines_seen += 1
        try:
            d = json.loads(text)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if not isinstance(d, dict):
            continue
        quality.file_read(NAME)
        c = parse_settings(d, path, mtime, quality)
        if c is not None:
            yield c


def parse_settings(d, path, mtime, quality):
    u = d.get("tokenUsage")
    if not isinstance(u, dict):
        return None
    inp, out = num(u, "inputTokens"), num(u, "outputTokens")
    cw, cr = num(u, "cacheCreationTokens"), num(u, "cacheReadTokens")
    thinking, total = num(u, "thinkingTokens"), num(u, "totalTokens")
    if not (inp or out or cw or cr or thinking):
        if total:
            quality.skip("tokens without a class")
        return None
    raw = d.get("model") if isinstance(d.get("model"), str) and d.get("model").strip() else _sidecar_model(path)
    model = model_name(raw)
    ts = parse_ts(d.get("providerLockTimestamp")) or mtime
    missing = ["per-call usage", "effort", "cwd"]
    if not model:
        missing.append("model")
        model = "?"
    if total > inp + out + cw + cr + thinking:
        missing.append("token split")
    sid = os.path.basename(path)[:-len(SUFFIX)] or "unknown"
    return Call(NAME, "session:%s" % sid, ts, model, file_key=path, session_id=sid,
                input=inp, output=out + thinking, reasoning=thinking, cache_read=cr, cw5=cw,
                missing=missing)
