"""Codebuff: ~/.config/manicode{,-dev,-staging}/projects/<project>/chats/<chat id>/chat-messages.json.

Format as Codebuff writes it. A chat file is a JSON
array of messages; each assistant message (variant or role ai, agent or
assistant) may carry usage in metadata.usage, metadata.codebuff.usage or
the newest assistant entry of metadata.runState.sessionState.mainAgentState
.messageHistory[].providerOptions (.usage or .codebuff.usage). Earlier
sources win per field: input (inputTokens, promptTokens, ...),
output (the first positive of outputTokens, completionTokens, ...), cache
read (cacheReadInputTokens or promptTokensDetails.cachedTokens), cache write
(cacheCreationInputTokens, cacheCreationTokens, cachedTokensCreated, ...).

Classes are taken as recorded (input is uncached input). A total above
them has no class: it is not billed and the call is flagged as missing its
token split. Credits are ignored: every harness is priced from the same
list prices. A call is dated by its message timestamp, else the date in the
chat id (2026-12-01T10-20-30...). CODEBUFF_DATA_DIR (comma-separated channel
roots) replaces the defaults. Message text is never kept.
"""
import glob
import json
import os

from ..traces import Call, env_roots, mtime_ok, normalize_model, parse_ts

NAME = "codebuff"
CHANNELS = ("manicode", "manicode-dev", "manicode-staging")
_IN = ("inputTokens", "input_tokens", "promptTokens", "prompt_tokens")
_OUT = ("outputTokens", "output_tokens", "completionTokens", "completion_tokens")
_CR = ("cacheReadInputTokens", "cache_read_input_tokens")
_CW = ("cacheCreationInputTokens", "cache_creation_input_tokens", "cacheCreationTokens",
       "cache_creation_tokens", "cachedTokensCreated", "cached_tokens_created")
_TOTAL = ("totalTokens", "total_tokens", "total")


def roots(home):
    out = []
    for r in env_roots(home, "CODEBUFF_DATA_DIR", [os.path.join(".config", c) for c in CHANNELS]):
        out.append(r if os.path.basename(r.rstrip(os.sep)) == "projects" else os.path.join(r, "projects"))
    return out


def exists(home):
    return any(os.path.isdir(r) for r in roots(home))


def list_files(home):
    out = []
    for r in roots(home):
        out += glob.glob(os.path.join(r, "**", "chat-messages.json"), recursive=True)
    return sorted(set(out))


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def _pick(rec, keys):
    for k in keys:
        n = _int(rec.get(k))
        if n:
            return n
    return 0


def _usage(rec):
    """One usage object -> dict of classes (output None when not recorded)."""
    u = {"input": 0, "output": None, "cw": 0, "cr": 0, "total": 0, "model": None}
    if not isinstance(rec, dict):
        return u
    u["input"] = _pick(rec, _IN)
    for k in _OUT:
        v = rec.get(k)
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            u["output"] = _prefer(u["output"], v)
    det = [rec.get("promptTokensDetails"), rec.get("prompt_tokens_details")]
    u["cr"] = max(_pick(rec, _CR), _int((det[0] or {}).get("cachedTokens")) if isinstance(det[0], dict) else 0,
                  _int((det[1] or {}).get("cached_tokens")) if isinstance(det[1], dict) else 0)
    u["cw"] = _pick(rec, _CW)
    u["total"] = _pick(rec, _TOTAL)
    m = rec.get("model")
    u["model"] = m.strip() if isinstance(m, str) and m.strip() else None
    return u


def _prefer(primary, fallback):
    """The first positive output wins, else the first recorded one."""
    if primary:
        return primary
    if fallback is not None:
        return fallback
    return primary


def _merge(target, fb):
    for k in ("input", "cw", "cr", "total"):
        if not target[k]:
            target[k] = fb[k]
    target["output"] = _prefer(target["output"], fb["output"])
    if target["model"] is None:
        target["model"] = fb["model"]


def _signal(u):
    return u["input"] or u["output"] or u["cw"] or u["cr"] or u["total"]


def _run_state(meta):
    try:
        hist = meta["runState"]["sessionState"]["mainAgentState"]["messageHistory"]
    except (KeyError, TypeError):
        return None
    if not isinstance(hist, list):
        return None
    out = _usage(None)
    found = False
    for item in reversed(hist):
        if not isinstance(item, dict) or item.get("role") != "assistant":
            continue
        po = item.get("providerOptions")
        if not isinstance(po, dict):
            continue
        e = _usage(po.get("usage"))
        cb = po.get("codebuff")
        if isinstance(cb, dict):
            _merge(e, _usage(cb.get("usage")))
            m = cb.get("model")
            if isinstance(m, str) and m.strip():
                e["model"] = m.strip()
        if _signal(e) or e["model"]:
            found = True
        _merge(out, e)
    return out if found else None


def assistant_usage(msg):
    u = _usage(None)
    meta = msg.get("metadata")
    if isinstance(meta, dict):
        m = meta.get("model")
        u["model"] = m.strip() if isinstance(m, str) and m.strip() else None
        _merge(u, _usage(meta.get("usage")))
        cb = meta.get("codebuff")
        _merge(u, _usage(cb.get("usage") if isinstance(cb, dict) else None))
        rs = _run_state(meta)
        if rs:
            _merge(u, rs)
    return u


def chat_ts(chat_id):
    """'2026-12-01T10-20-30.000Z' style chat folder name -> epoch seconds."""
    if "T" not in chat_id:
        return None
    date, rest = chat_id.split("T", 1)
    rest = rest.replace("-", ":", 2)
    return parse_ts("%sT%s" % (date, rest))


def _msg_ts(msg):
    for v in (msg.get("timestamp"), msg.get("createdAt"),
              (msg.get("metadata") or {}).get("timestamp") if isinstance(msg.get("metadata"), dict) else None):
        ts = parse_ts(v)
        if ts is not None:
            return ts
    return None


def scan(home, read_from, quality, progress=None):
    files = [f for f in list_files(home) if mtime_ok(f, read_from, quality)]
    if progress:
        progress("Codebuff", len(files))
    for path in files:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.lines_seen += 1
        try:
            msgs = json.loads(text)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if not isinstance(msgs, list):
            continue
        quality.file_read(NAME)
        for c in parse_chat(msgs, path, quality):
            yield c


def parse_chat(msgs, path, quality):
    chat_dir = os.path.dirname(path)
    chat_id = os.path.basename(chat_dir) or "unknown"
    project = os.path.basename(os.path.dirname(os.path.dirname(chat_dir))) or "unknown"
    channel = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(chat_dir)))))
    sid = "%s/%s/%s" % (channel or "manicode", project, chat_id)
    fallback_ts = chat_ts(chat_id)
    for i, m in enumerate(msgs):
        if not isinstance(m, dict):
            continue
        role = m.get("variant") or m.get("role")
        if role not in ("ai", "agent", "assistant"):
            continue
        u = assistant_usage(m)
        out = u["output"] or 0
        if not (u["input"] or out or u["cw"] or u["cr"]):
            if u["total"]:
                quality.skip("tokens without a class")
            continue
        ts = _msg_ts(m) or fallback_ts
        if ts is None:
            quality.skip("timestamp")
            continue
        missing = ["effort", "cwd"]
        model = normalize_model(u["model"])
        if not model:
            missing.append("model")
            model = "?"
        if u["total"] > u["input"] + out + u["cw"] + u["cr"]:
            missing.append("token split")
        mid = m.get("id") if isinstance(m.get("id"), str) and m.get("id").strip() else None
        key = "%s:%s" % (sid, mid) if mid else "%s:%d:%s:%d:%d:%d:%d" % (
            sid, i, ts, u["input"], out, u["cr"], u["cw"])
        yield Call(NAME, key, ts, model, file_key=path, session_id=sid,
                   input=u["input"], output=out, cache_read=u["cr"], cw5=u["cw"], missing=missing)
