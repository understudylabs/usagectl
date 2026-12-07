"""Cline: the VS Code extension's globalStorage and the Cline CLI (~/.cline).

Format as Cline writes it. Data roots: ~/.cline and
the extension folder saoudrizwan.claude-dev under the globalStorage of VS
Code, VS Code Insiders, Cursor, Windsurf and VSCodium, on macOS
(~/Library/Application Support/<editor>/User/globalStorage/...) and Linux
(${XDG_CONFIG_HOME:-~/.config}/<editor>/User/globalStorage/...). CLINE_DATA_DIR
(comma-separated) replaces them. Under each root:

- tasks/<id>/ui_messages.json and data/tasks/<id>/ui_messages.json (extension
  and older CLI): one call per complete `say: api_req_started` message: its
  `text` is JSON with tokensIn (uncached), tokensOut, cacheWrites and
  cacheReads, all four required; modelInfo.modelId names the model; ts is
  epoch milliseconds. Partial messages are skipped.
- data/sessions/<id>/<id>.messages.json and sessions/<id>/<id>.messages.json
  (CLI): one call per assistant message with metrics {inputTokens (includes
  both cache classes), outputTokens, cacheReadTokens, cacheWriteTokens};
  uncached input = input - cache read - cache write (the record is skipped
  if that is negative); modelInfo.id names the model.

A record without a model (blank or `unknown`), timestamp or full counter
set is skipped. Recorded costs are ignored: every harness is
priced from the same list prices. Sessions are `task:<id>` or `cli:<id>`.
Message text is never kept.
"""
import glob
import json
import os

from ..traces import Call, env_roots, mtime_ok, normalize_model, parse_ts, xdg_dir

NAME = "cline"
EXTENSION = "saoudrizwan.claude-dev"
EDITORS = ("Code", "Code - Insiders", "Cursor", "Windsurf", "VSCodium")


def global_storage(home, extension):
    """The extension's globalStorage folder for every editor, macOS and Linux."""
    out = []
    bases = [os.path.join(home, "Library", "Application Support"), xdg_dir(home, "XDG_CONFIG_HOME", ".config")]
    for base in bases:
        for ed in EDITORS:
            out.append(os.path.join(base, ed, "User", "globalStorage", extension))
    return out


def roots(home):
    return env_roots(home, "CLINE_DATA_DIR", [os.path.join(home, ".cline")] + global_storage(home, EXTENSION))


def task_files(root):
    """(kind, session id, path) of every usage file under one data root."""
    out = []
    for rel in ("tasks", os.path.join("data", "tasks")):
        for p in sorted(glob.glob(os.path.join(root, rel, "*", "ui_messages.json"))):
            out.append(("task", os.path.basename(os.path.dirname(p)), p))
    for rel in (os.path.join("data", "sessions"), "sessions"):
        for p in sorted(glob.glob(os.path.join(root, rel, "*", "*.messages.json"))):
            sid = os.path.basename(os.path.dirname(p))
            if sid and os.path.basename(p) == sid + ".messages.json":
                out.append(("cli", sid, p))
    return out


def exists(home):
    return any(task_files(r) for r in roots(home) if os.path.isdir(r))


def _count(d, key):
    v = d.get(key)
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _valid_model(v):
    if not isinstance(v, str) or not v.strip() or v.strip().lower() == "unknown":
        return None
    return v.strip()


def _ms(v):
    return v / 1000.0 if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def extension_records(messages, require_model=True):
    """(index, ts, raw model or None, input, output, cache read, cache write)
    from a ui_messages.json array."""
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or m.get("type") != "say" or m.get("say") != "api_req_started":
            continue
        if m.get("partial") is True or not isinstance(m.get("text"), str):
            continue
        try:
            metrics = json.loads(m["text"])
        except ValueError:
            continue
        if not isinstance(metrics, dict):
            continue
        info = m.get("modelInfo") if isinstance(m.get("modelInfo"), dict) else {}
        model = _valid_model(info.get("modelId"))
        if model is None and require_model:
            continue
        counts = [_count(metrics, k) for k in ("tokensIn", "tokensOut", "cacheReads", "cacheWrites")]
        if any(c is None for c in counts) or not any(counts):
            continue
        ts = _ms(m.get("ts"))
        yield i, ts, model, counts[0], counts[1], counts[2], counts[3]


def cli_records(doc):
    msgs = doc.get("messages") if isinstance(doc, dict) else None
    if not isinstance(msgs, list):
        return
    for i, m in enumerate(msgs):
        if not isinstance(m, dict) or m.get("role") != "assistant" or not isinstance(m.get("metrics"), dict):
            continue
        met = m["metrics"]
        counts = [_count(met, k) for k in ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")]
        if any(c is None for c in counts):
            continue
        inp, out, cr, cw = counts
        if cr + cw > inp:
            continue                  # inconsistent: cache tokens are part of input
        inp -= cr + cw
        if not (inp or out or cr or cw):
            continue
        info = m.get("modelInfo") if isinstance(m.get("modelInfo"), dict) else {}
        model = _valid_model(info.get("id"))
        if model is None:
            continue
        ts = _ms(m["ts"]) if "ts" in m else parse_ts(m.get("timestamp"))
        yield i, ts, model, inp, out, cr, cw


def read_files(name, label, files, read_from, quality, progress, require_model=True):
    """Shared by Cline and Kilo Code (whose extension is a Cline fork)."""
    files = [f for f in files if mtime_ok(f[2], read_from, quality)]
    if progress:
        progress(label, len(files))
    for kind, sid, path in files:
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
        if kind == "task":
            recs = extension_records(doc, require_model) if isinstance(doc, list) else ()
        else:
            recs = cli_records(doc)
        session = "%s:%s" % (kind, sid)
        for i, ts, raw, inp, out, cr, cw in recs:
            if ts is None:
                quality.skip("timestamp")
                continue
            missing = ["effort", "cwd"]
            model = normalize_model(raw) if raw else None
            if not model:
                missing.append("model")
                model = "?"
            yield Call(name, "%s:%d:%s" % (session, i, ts), ts, model, file_key=path, session_id=session,
                       input=inp, output=out, cache_read=cr, cw5=cw, missing=missing)


def scan(home, read_from, quality, progress=None):
    files, seen = [], set()
    for r in roots(home):
        for f in task_files(r):
            real = os.path.realpath(f[2])
            if real not in seen:
                seen.add(real)
                files.append(f)
    for c in read_files(NAME, "Cline", files, read_from, quality, progress):
        yield c
