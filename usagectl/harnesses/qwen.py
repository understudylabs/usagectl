"""Qwen Code: ~/.qwen/projects/<project>/chats/*.jsonl (and chats/archive/).

Format as Qwen Code writes it. Each `type: "assistant"`
record with usageMetadata {promptTokenCount (includes cached),
candidatesTokenCount, thoughtsTokenCount, cachedContentTokenCount,
totalTokenCount} is one call, dated by its timestamp, with sessionId,
model and cwd.

Token classes: cache read = cached (at most the
prompt); uncached input = prompt - cache read; output = candidates (at most
total - prompt when the total says so). Thoughts recorded apart from
candidates (Gemini-style) are billed as output, up to what the total leaves
after prompt and candidates; OpenAI-compatible providers count them inside
candidates already. Qwen has implicit caching only: no cache writes.

A record without candidatesTokenCount gets no output here: output is not
inferred as total - prompt, since we never bill tokens
inferred by subtraction, so the call is flagged as missing its token split.

A session moved to chats/archive/ is the same session: a call present in
both places counts once (same session, timestamp, model and tokens).
QWEN_DATA_DIR (comma-separated) replaces ~/.qwen. Message text is never kept.
"""
import json
import os

from ..traces import Call, env_roots, mtime_ok, normalize_model, parse_file_cached, parse_ts

NAME = "qwen"
MARK = '"usageMetadata"'


def roots(home):
    return env_roots(home, "QWEN_DATA_DIR", [".qwen"])


def list_files(home):
    out = []
    for r in roots(home):
        base = os.path.join(r, "projects")
        try:
            projects = sorted(os.listdir(base))
        except OSError:
            continue
        for p in projects:
            for sub in ("chats", os.path.join("chats", "archive")):
                folder = os.path.join(base, p, sub)
                try:
                    names = sorted(os.listdir(folder))
                except OSError:
                    continue
                out += [(os.path.join(folder, n), p) for n in names
                        if n.endswith(".jsonl") and os.path.isfile(os.path.join(folder, n))]
    return out


def exists(home):
    return bool(list_files(home))


def _opt(d, k):
    v = d.get(k)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return max(int(v), 0)


def split_usage(u):
    """usageMetadata -> (input, output, reasoning billed as output, cache read,
    tokens of the total left without a class)."""
    prompt = _opt(u, "promptTokenCount") or 0
    cand = _opt(u, "candidatesTokenCount")
    thoughts = _opt(u, "thoughtsTokenCount") or 0
    cached = _opt(u, "cachedContentTokenCount") or 0
    total = _opt(u, "totalTokenCount") or 0
    cr = min(cached, prompt)
    if cand is None:
        out = 0                       # total - prompt is never billed here
    else:
        out = min(cand, total - prompt) if total > prompt else cand
    inp = prompt - cr
    rest = max(total - (prompt + out), 0)
    reasoning = thoughts if (cand is None and total == 0) else min(thoughts, rest)
    return inp, out, reasoning, cr, rest - min(reasoning, rest)


def scan(home, read_from, quality, progress=None):
    files = [f for f in list_files(home) if mtime_ok(f[0], read_from, quality)]
    if progress:
        progress("Qwen Code", len(files))
    step = getattr(progress, "step", None)
    for path, project in files:
        def _parse(p, q, _proj=project):
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                q.files_unreadable += 1
                return None
            q.file_read(NAME)
            recs = []
            for line in lines:
                if MARK not in line:
                    continue
                q.lines_seen += 1
                try:
                    d = json.loads(line)
                except ValueError:
                    q.lines_skipped += 1
                    continue
                if not isinstance(d, dict) or d.get("type") != "assistant" or not isinstance(d.get("usageMetadata"), dict):
                    continue
                inp, out, reasoning, cr, unclassed = split_usage(d["usageMetadata"])
                if not (inp or out or reasoning or cr):
                    if unclassed:
                        q.skip("tokens without a class")
                    continue
                raw_ts = d.get("timestamp")
                ts = parse_ts(raw_ts) if isinstance(raw_ts, str) else None
                if ts is None:
                    q.skip("timestamp")
                    continue
                stem = os.path.splitext(os.path.basename(p))[0]
                sid = d.get("sessionId") if isinstance(d.get("sessionId"), str) and d.get("sessionId") \
                    else "%s-%s" % (_proj, stem)
                model = d.get("model") if isinstance(d.get("model"), str) and d.get("model") else None
                cwd = d.get("cwd") if isinstance(d.get("cwd"), str) and d.get("cwd").startswith("/") else None
                missing = ["effort"] + ([] if cwd else ["cwd"]) + (["token split"] if unclassed else [])
                norm = normalize_model(model)
                if not norm:
                    missing.append("model")
                    norm = "?"
                key = "%s|%s|%s|%d|%d" % (sid, raw_ts, model or "", inp, cr)
                recs.append(Call(NAME, key, ts, norm, file_key=p, session_id=sid, cwd=cwd,
                                 input=inp, output=out + reasoning, reasoning=reasoning, cache_read=cr,
                                 missing=missing))
            return recs, {}

        res = parse_file_cached(NAME, path, quality, _parse, extra_key=project)
        if step:
            step()
        if res is None:
            continue
        for c in res[0]:
            yield c
