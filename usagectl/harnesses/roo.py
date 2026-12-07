"""Roo Code: the VS Code extension rooveterinaryinc.roo-cline (a Cline fork).

Format read from Roo Code's source (RooCodeInc/Roo-Code, src/core/task/Task.ts,
src/shared/cost.ts, src/core/environment/getEnvironmentDetails.ts). Data root:
the extension's globalStorage under VS Code, VS Code Insiders, Cursor,
Windsurf and VSCodium, on macOS (~/Library/Application Support/<editor>/...)
and Linux (${XDG_CONFIG_HOME:-~/.config}/<editor>/...). ROO_CODE_DATA_DIR
(comma-separated, a usagectl variable) replaces them, e.g. for Roo's
`customStoragePath` setting. Under each root, tasks/<id>/:

- ui_messages.json: one call per complete `say: api_req_started` message. Its
  `text` is JSON with tokensIn, tokensOut, cacheReads and cacheWrites (all
  four required) and, since 2025, apiProtocol ("anthropic" | "openai"); `ts`
  is epoch milliseconds. Partial messages are skipped.
- api_conversation_history.json: the request messages. Roo writes no model id
  into ui_messages.json; each request's user message carries
  `<model>ID</model>` in its environment details. A call takes the model of
  the last such message at or before its time (or, when the history has no
  timestamps, the last model in the file). Only that tag is read; message
  text is never kept.

What tokensIn means changed in Roo 3.29.5 (commit 416fa5727, released
2025-11-01): from then on it is the total input, cache reads and writes
included, for every provider (`tokensIn: costResult.totalInputTokens`).
Before, it was the provider's own input count: uncached for the Anthropic
protocol, cache-inclusive for the OpenAI protocol. So uncached input is
tokensIn - cacheReads - cacheWrites for a request dated 2025-11-01 or later
or sent over the OpenAI protocol, else tokensIn as written. A request whose
tokensIn is below its own cache counts cannot include them and is read as
uncached. The cache classes and output are billed as stated; recorded costs
are ignored (every harness is priced from the same list prices).

Kilo Code's extension (kilocode.kilo-code) forked Roo and carries the same
change (Kilo-Org/kilocode-legacy, same commit); kilo.py reads its tasks with
`read_tasks` below.
"""
import calendar
import json
import os
import re

from ..traces import Call, env_roots, mtime_ok, normalize_model
from . import cline

NAME = "roo"
EXTENSION = "rooveterinaryinc.roo-cline"
# Roo 3.29.5 release day (UTC): tokensIn includes the cache classes from then on.
GROSS_FROM = calendar.timegm((2025, 11, 1, 0, 0, 0))
_MODEL_TAG = re.compile(r"<model>\s*([^<\s][^<]*?)\s*</model>")


def roots(home):
    return env_roots(home, "ROO_CODE_DATA_DIR", cline.global_storage(home, EXTENSION))


def task_files(root):
    """(task id, ui_messages.json path) of every task under one root."""
    base = os.path.join(root, "tasks")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(base, n, "ui_messages.json")
        if os.path.isfile(p):
            out.append((n, p))
    return out


def all_tasks(home, root_list):
    out, seen = [], set()
    for r in root_list:
        for tid, p in task_files(r):
            real = os.path.realpath(p)
            if real not in seen:
                seen.add(real)
                out.append((tid, p))
    return out


def exists(home):
    return bool(all_tasks(home, roots(home)))


def _count(d, key):
    v = d.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _text_blocks(content):
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and isinstance(b.get("text"), str):
                yield b["text"]


def history_models(path):
    """[(ts or None, model id)] from the request history, in file order."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return []
    out = []
    if not isinstance(doc, list):
        return out
    for m in doc:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        model = None
        for text in _text_blocks(m.get("content")):
            for found in _MODEL_TAG.findall(text):
                model = found
        if model:
            ts = m.get("ts")
            ts = ts / 1000.0 if isinstance(ts, (int, float)) and not isinstance(ts, bool) and ts > 0 else None
            out.append((ts, model))
    return out


def model_at(models, ts):
    """The model of the last request message at or before ts."""
    if not models:
        return None
    dated = [m for m in models if m[0] is not None]
    if not dated or ts is None:
        return models[-1][1]
    best = None
    for t, m in dated:
        if t <= ts + 1:                 # the request message is written just before api_req_started
            best = m
    return best or dated[0][1]


def uncached_input(tokens_in, cr, cw, ts, protocol):
    """Roo's tokensIn as uncached input (see the module docstring)."""
    gross = ts >= GROSS_FROM or (isinstance(protocol, str) and protocol.rsplit("/", 1)[-1].lower() == "openai")
    if gross and tokens_in >= cr + cw:
        return tokens_in - cr - cw
    return tokens_in


def records(messages):
    """(index, ts, model from modelInfo or None, input, output, cache read,
    cache write) from a ui_messages.json array."""
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or m.get("type") != "say" or m.get("say") != "api_req_started":
            continue
        if m.get("partial") is True or not isinstance(m.get("text"), str):
            continue
        try:
            d = json.loads(m["text"])
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        counts = [_count(d, k) for k in ("tokensIn", "tokensOut", "cacheReads", "cacheWrites")]
        if any(c is None for c in counts) or not any(counts):
            continue
        tin, out, cr, cw = counts
        ts = m.get("ts")
        ts = ts / 1000.0 if isinstance(ts, int) and not isinstance(ts, bool) and ts > 0 else None
        if ts is None:
            yield i, None, None, 0, 0, 0, 0
            continue
        protocol = d.get("apiProtocol") or m.get("apiProtocol")
        info = m.get("modelInfo") if isinstance(m.get("modelInfo"), dict) else {}
        model = cline._valid_model(info.get("modelId"))
        yield i, ts, model, uncached_input(tin, cr, cw, ts, protocol), out, cr, cw


def read_tasks(name, label, tasks, read_from, quality, progress):
    """Shared by Roo Code and the Kilo Code extension."""
    tasks = [t for t in tasks if mtime_ok(t[1], read_from, quality)]
    if progress:
        progress(label, len(tasks))
    for tid, path in tasks:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.lines_seen += 1
        try:
            doc = json.loads(text)
        except ValueError:
            quality.lines_skipped += 1
            continue
        quality.file_read(name)
        if not isinstance(doc, list):
            continue
        models = None
        session = "task:%s" % tid
        for i, ts, raw, inp, out, cr, cw in records(doc):
            if ts is None:
                quality.skip("timestamp")
                continue
            if raw is None:
                if models is None:
                    models = history_models(os.path.join(os.path.dirname(path), "api_conversation_history.json"))
                raw = model_at(models, ts)
            missing = ["effort", "cwd"]
            model = normalize_model(raw) if raw else None
            if not model:
                missing.append("model")
                model = "?"
            yield Call(name, "%s:%d:%s" % (session, i, ts), ts, model, file_key=path, session_id=session,
                       input=inp, output=out, cache_read=cr, cw5=cw, missing=missing)


def scan(home, read_from, quality, progress=None):
    for c in read_tasks(NAME, "Roo Code", all_tasks(home, roots(home)), read_from, quality, progress):
        yield c
