"""Gemini CLI: ~/.gemini/tmp/<project>/chats/**/*.jsonl and legacy *.json.
GEMINI_DATA_DIR (comma-separated) replaces ~/.gemini/tmp.

Format from Gemini CLI's chatRecordingService (v0.72). A session file starts
with a metadata record (sessionId, kind main|subagent); each model reply is a `type: "gemini"` message whose
`tokens` are the API's usage metadata: input = promptTokenCount (includes
cached), output = candidates, cached, thoughts, tool (tool-use prompt) and
total. A message is re-appended whenever it changes, so the last record of an
id wins; a resumed legacy `.json` session is copied into a `.jsonl` file with
the same message ids, and the global dedupe counts it once.

Token classes: uncached input = input - cached
(only when `total` shows that input includes cached) + tool; cache read =
cached; output = candidates + thoughts (thoughts are billed as output).
Gemini has implicit caching only, so there are no cache writes. Subagent
sessions sit in chats/<parent session id>/. The project folder comes from
tmp/<project>/.project_root when Gemini CLI wrote one (newer versions);
there is no originator field, so the launcher is decided by folder rules.
Message text, thoughts and tool calls are never kept.
"""
import glob
import json
import os

from ..traces import Call, env_roots, normalize_model, parse_file_cached, parse_ts

NAME = "gemini"
ROOT = ".gemini/tmp"
MARK = '"gemini"'
META_MARKS = ('"sessionId"', '"projectHash"')


def _roots(home):
    return env_roots(home, "GEMINI_DATA_DIR", [ROOT])


def exists(home):
    return any(os.path.isdir(r) for r in _roots(home))


def list_files(home):
    out = []
    for base in _roots(home):
        out += glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True)
        out += glob.glob(os.path.join(base, "**", "*.json"), recursive=True)
    return sorted(out)


def _num(tokens, *keys):
    for k in keys:
        v = tokens.get(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            return max(int(v), 0)
    return None


def split_tokens(tokens):
    """Gemini usage metadata -> (uncached input, output incl. thoughts,
    thoughts, cache read), or None when it carries no tokens."""
    if not isinstance(tokens, dict):
        return None
    inp = _num(tokens, "input", "prompt", "input_tokens", "prompt_tokens") or 0
    out = _num(tokens, "output", "candidates", "output_tokens", "candidates_tokens") or 0
    cached = _num(tokens, "cached", "cached_tokens") or 0
    thoughts = _num(tokens, "thoughts", "reasoning", "thoughts_tokens", "reasoning_tokens") or 0
    tool = _num(tokens, "tool", "tool_tokens") or 0
    total = _num(tokens, "total", "total_tokens")
    inclusive = inp + out + thoughts + tool
    if cached and total == inclusive and total != inclusive + cached:
        inp -= min(inp, cached)       # prompt count includes the cached tokens
    inp += tool
    if not (inp or out or cached or thoughts):
        return None
    return inp, out + thoughts, thoughts, cached


def _project_root(path, home):
    """Working directory recorded in tmp/<project>/.project_root, if any."""
    base = next((r for r in _roots(home) if path.startswith(r.rstrip(os.sep) + os.sep)), None)
    if base is None:
        return None
    rel = os.path.relpath(path, base).split(os.sep)
    if len(rel) < 2:
        return None
    marker = os.path.join(base, rel[0], ".project_root")
    try:
        with open(marker, encoding="utf-8", errors="replace") as fh:
            value = fh.read(4096).strip()
    except OSError:
        return None
    return value if value.startswith("/") else None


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
        progress("Gemini CLI", len(files))
    step = getattr(progress, "step", None)
    roots = {}
    for path in files:
        project = os.path.dirname(path)
        if project not in roots:
            roots[project] = _project_root(path, home)
        cwd = roots[project]

        def _parse(p, q, _cwd=cwd):
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                q.files_unreadable += 1
                return None
            if MARK not in text:
                return None           # logs.json, settings and sessions without replies
            q.file_read(NAME)
            if p.endswith(".jsonl"):
                records = _jsonl_records(text, q)
            else:
                records = _json_records(text, q)
            return list(_calls(records, p, _cwd, q)), {}

        res = parse_file_cached(NAME, path, quality, _parse, extra_key=cwd or "")
        if step:
            step()
        if res is None:
            continue
        for c in res[0]:
            yield c


def _jsonl_records(text, quality):
    for line in text.splitlines():
        if MARK not in line and not any(m in line for m in META_MARKS):
            continue
        quality.lines_seen += 1
        try:
            d = json.loads(line)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if isinstance(d, dict):
            yield d
        else:
            quality.lines_skipped += 1


def _json_records(text, quality):
    quality.lines_seen += 1
    try:
        d = json.loads(text)
    except ValueError:
        quality.lines_skipped += 1
        return
    if not isinstance(d, dict):
        return                        # e.g. a logs.json prompt array
    msgs = d.get("messages")
    yield dict((k, v) for k, v in d.items() if k != "messages")
    if isinstance(msgs, list):
        for m in msgs:
            if isinstance(m, dict):
                yield m


def _calls(records, path, cwd, quality):
    sid, kind, model = os.path.splitext(os.path.basename(path))[0], "main", None
    for d in records:
        if d.get("sessionId") and d.get("type") is None:
            sid = d["sessionId"]
            if d.get("kind") == "subagent":
                # chats/<parent session id>/<session id>.jsonl: group with the parent session
                kind, sid = "subagent", os.path.basename(os.path.dirname(path))
            continue
        if d.get("model"):
            model = d.get("model")
        if d.get("type") != "gemini":
            continue
        split = split_tokens(d.get("tokens"))
        if split is None:
            continue
        ts = parse_ts(d.get("timestamp"))
        if ts is None:
            quality.skip("timestamp")
            continue
        inp, out, thoughts, cached = split
        norm = normalize_model(d.get("model") or model)
        missing = ["effort"]
        if not norm:
            missing.append("model")
            norm = "?"
        if not cwd:
            missing.append("cwd")
        mid = d.get("id") or "%s:%s" % (sid, d.get("timestamp"))
        yield Call(NAME, mid, ts, norm,
                   file_key=path, session_id=sid, cwd=cwd, kind=kind,
                   input=inp, output=out, reasoning=thoughts, cache_read=cached,
                   missing=missing)
