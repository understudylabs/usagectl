"""OpenTelemetry intake: turn OTLP logs and traces into usage records.

Two ways in, both local:

- `usagectl otel serve`: an OTLP/HTTP receiver on 127.0.0.1:4318 (POST
  /v1/logs and /v1/traces, JSON or protobuf, gzip or not; /v1/metrics is
  accepted and ignored). Point a harness's OTLP exporter at it.
- `usagectl otel import FILE...`: OTLP JSON written by an OpenTelemetry
  Collector's file exporter (one export request per line, or one JSON
  document; .gz accepted).

Only usage is kept. Each model call found becomes one line in
~/.usagectl/otel/usage-YYYY-MM-DD.jsonl (USAGECTL_OTEL_DIR replaces the
folder): harness, service, record kind, time, ids, model and token counts.
Prompts, replies, tool content, user e-mails and every other attribute are
dropped at intake and never written.

What counts as a model call (attribute names from each harness's source or
docs, checked 2026-12-06):

- Claude Code: the `claude_code.api_request` log event and the
  `claude_code.llm_request` span: input_tokens (uncached), output_tokens,
  cache_read_tokens, cache_creation_tokens (cache_creation_5m_tokens and
  cache_creation_1h_tokens when set), model, request_id, session.id, speed.
  Both describe the same request and share request_id, so it counts once.
- Codex: the `codex.sse_event` log event with event.kind response.completed:
  input_token_count (includes cached and cache-write tokens, OpenAI style),
  output_token_count (includes reasoning), cached_token_count,
  cache_write_token_count, reasoning_token_count, model, conversation.id.
- Gemini CLI: the `gemini_cli.api_response` log event: input_token_count
  (Gemini's promptTokenCount, includes cached), output_token_count,
  cached_content_token_count, thoughts_token_count (billed as output on top
  of output_token_count, as in gemini.py), model, session.id.
- Anything else that follows the OpenTelemetry GenAI conventions, as a span
  or a log record: gen_ai.usage.input_tokens (the convention says it
  includes cached tokens), gen_ai.usage.cache_read.input_tokens,
  gen_ai.usage.cache_creation.input_tokens (Codex writes
  gen_ai.usage.cache_write.input_tokens), gen_ai.usage.output_tokens
  (includes gen_ai.usage.reasoning.output_tokens), gen_ai.response.model or
  gen_ai.request.model, gen_ai.provider.name or gen_ai.system,
  gen_ai.conversation.id or session.id. Spans of agent or tool operations
  (gen_ai.operation.name invoke_agent, create_agent, execute_tool) are
  skipped: they sum their child calls. Mistral Vibe, for one, emits only
  these.

A cache class is split out of an inclusive input count only when the record
states it; a class the record does not state is never inferred. A record
whose input count is below its own cache counts is read as uncached input.
"""
import gzip
import hashlib
import json
import os
import struct
import sys
import time
import zlib

from . import traces

STORE_VERSION = 1

# service.name -> usagectl harness. Codex's service name follows its
# originator (codex_cli_rs, codex_exec, codex-tui, ...).
_SERVICES = (("claude-code", "claude_code"), ("claude_code", "claude_code"), ("codex", "codex"),
             ("gemini-cli", "gemini"), ("gemini_cli", "gemini"), ("mistral-vibe", "vibe"),
             ("opencode", "opencode"), ("goose", "goose"))
_SKIP_OPS = ("invoke_agent", "create_agent", "execute_tool")


def harness_of(service, name):
    """usagectl harness for a record, from its event or span name first."""
    n = name or ""
    if n.startswith("claude_code."):
        return "claude_code"
    if n.startswith("codex."):
        return "codex"
    if n.startswith("gemini_cli."):
        return "gemini"
    s = (service or "").lower()
    for prefix, h in _SERVICES:
        if s == prefix or s.startswith(prefix):
            return h
    if "copilot" in s:                        # Copilot's service name is not documented
        return "copilot"
    return "otel"


def store_dir(home, env=None):
    raw = ((env or {}).get("USAGECTL_OTEL_DIR") or "").strip()
    if raw:
        return os.path.abspath(os.path.expanduser(raw))
    return os.path.join(home, ".usagectl", "otel")


# ------------------------------------------------------------ OTLP JSON

def _json_value(v):
    if not isinstance(v, dict):
        return None
    for k in ("stringValue", "boolValue", "doubleValue"):
        if k in v:
            return v[k]
    if "intValue" in v:                       # int64 is a JSON string in OTLP JSON
        try:
            return int(v["intValue"])
        except (TypeError, ValueError):
            return None
    if "arrayValue" in v:
        vals = (v["arrayValue"] or {}).get("values") or []
        return [_json_value(x) for x in vals]
    if "kvlistValue" in v:
        return _json_attrs((v["kvlistValue"] or {}).get("values"))
    return None


def _json_attrs(kvs):
    out = {}
    for kv in kvs or ():
        if isinstance(kv, dict) and isinstance(kv.get("key"), str):
            out[kv["key"]] = _json_value(kv.get("value"))
    return out


def _nanos(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n / 1e9 if n > 0 else None


def records_from_json(doc):
    """Flat records {kind, service, name, ts, attrs, ids} from one OTLP JSON
    export request (logs, traces or both)."""
    if not isinstance(doc, dict):
        return
    for rs in doc.get("resourceSpans") or ():
        res = _json_attrs(((rs or {}).get("resource") or {}).get("attributes"))
        for ss in (rs or {}).get("scopeSpans") or (rs or {}).get("instrumentationLibrarySpans") or ():
            for sp in (ss or {}).get("spans") or ():
                if not isinstance(sp, dict):
                    continue
                yield {"kind": "span", "res": res, "name": sp.get("name"),
                       "ts": _nanos(sp.get("endTimeUnixNano")) or _nanos(sp.get("startTimeUnixNano")),
                       "attrs": _json_attrs(sp.get("attributes")),
                       "rid": "%s:%s" % (sp.get("traceId") or "", sp.get("spanId") or "")}
    for rl in doc.get("resourceLogs") or ():
        res = _json_attrs(((rl or {}).get("resource") or {}).get("attributes"))
        for sl in (rl or {}).get("scopeLogs") or (rl or {}).get("instrumentationLibraryLogs") or ():
            for lr in (sl or {}).get("logRecords") or ():
                if not isinstance(lr, dict):
                    continue
                yield {"kind": "log", "res": res, "name": lr.get("eventName"),
                       "ts": _nanos(lr.get("timeUnixNano")) or _nanos(lr.get("observedTimeUnixNano")),
                       "attrs": _json_attrs(lr.get("attributes")), "rid": None}


# ------------------------------------------------------------ OTLP protobuf
# Just enough of the protobuf wire format for ExportLogsServiceRequest and
# ExportTraceServiceRequest (opentelemetry-proto v1): varint, fixed64,
# length-delimited and fixed32 fields.

def _fields(buf):
    i, n = 0, len(buf)
    while i < n:
        key, i = _varint(buf, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            val, i = _varint(buf, i)
        elif wt == 1:
            val, i = buf[i:i + 8], i + 8
        elif wt == 2:
            ln, i = _varint(buf, i)
            val, i = buf[i:i + ln], i + ln
        elif wt == 5:
            val, i = buf[i:i + 4], i + 4
        else:
            raise ValueError("unsupported protobuf wire type %d" % wt)
        if i > n:
            raise ValueError("truncated protobuf")
        yield num, wt, val


def _varint(buf, i):
    shift = result = 0
    while True:
        if i >= len(buf):
            raise ValueError("truncated varint")
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7
        if shift > 70:
            raise ValueError("bad varint")


def _pb_value(buf):
    for num, wt, val in _fields(buf):
        if num == 1 and wt == 2:
            return val.decode("utf-8", "replace")
        if num == 2 and wt == 0:
            return bool(val)
        if num == 3 and wt == 0:
            return val - (1 << 64) if val >= 1 << 63 else val
        if num == 4 and wt == 1:
            return struct.unpack("<d", val)[0]
        if num == 5 and wt == 2:
            return [_pb_value(v) for n2, w2, v in _fields(val) if n2 == 1 and w2 == 2]
        if num == 6 and wt == 2:
            return _pb_attrs(v for n2, w2, v in _fields(val) if n2 == 1 and w2 == 2)
    return None


def _pb_kv(buf):
    key, value = None, None
    for num, wt, val in _fields(buf):
        if num == 1 and wt == 2:
            key = val.decode("utf-8", "replace")
        elif num == 2 and wt == 2:
            value = _pb_value(val)
    return key, value


def _pb_attrs(kv_bufs):
    out = {}
    for b in kv_bufs:
        k, v = _pb_kv(b)
        if k is not None:
            out[k] = v
    return out


def _sub(buf, field):
    return [v for n, w, v in _fields(buf) if n == field and w == 2]


def _fixed64(val):
    n = struct.unpack("<Q", val)[0]
    return n / 1e9 if n > 0 else None


def records_from_protobuf(buf, signal):
    """Flat records from an ExportLogsServiceRequest ("logs") or
    ExportTraceServiceRequest ("traces") body."""
    out = []
    for rbuf in _sub(buf, 1):                                   # resource_logs / resource_spans
        res = {}
        for r in _sub(rbuf, 1):                                 # resource
            res = _pb_attrs(_sub(r, 1))
        for sbuf in _sub(rbuf, 2):                              # scope_logs / scope_spans
            for item in _sub(sbuf, 2):                          # log_records / spans
                attrs, name, ts, obs, tid, sid, start = {}, None, None, None, "", "", None
                kvs = []
                for num, wt, val in _fields(item):
                    if signal == "logs":
                        if num == 1 and wt == 1:
                            ts = _fixed64(val)
                        elif num == 11 and wt == 1:
                            obs = _fixed64(val)
                        elif num == 6 and wt == 2:
                            kvs.append(val)
                        elif num == 12 and wt == 2:
                            name = val.decode("utf-8", "replace")
                    else:
                        if num == 1 and wt == 2:
                            tid = val.hex()
                        elif num == 2 and wt == 2:
                            sid = val.hex()
                        elif num == 5 and wt == 2:
                            name = val.decode("utf-8", "replace")
                        elif num == 7 and wt == 1:
                            start = _fixed64(val)
                        elif num == 8 and wt == 1:
                            ts = _fixed64(val)
                        elif num == 9 and wt == 2:
                            kvs.append(val)
                attrs = _pb_attrs(kvs)
                if signal == "logs":
                    out.append({"kind": "log", "res": res, "name": name, "ts": ts or obs, "attrs": attrs,
                                "rid": None})
                else:
                    out.append({"kind": "span", "res": res, "name": name, "ts": ts or start, "attrs": attrs,
                                "rid": "%s:%s" % (tid, sid)})
    return out


# ------------------------------------------------------------ usage extraction

def _int(a, *keys):
    """First of `keys` present in attributes `a` as a non-negative integer,
    else None (strings of digits count: some exporters stringify)."""
    for k in keys:
        v = a.get(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            return max(int(v), 0)
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
    return None


def _str(a, *keys):
    for k in keys:
        v = a.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _split(total, cr, cw):
    """Uncached input from an input count that includes the cache classes."""
    return total - cr - cw if total >= cr + cw else total


def usage(rec):
    """One usage record (dict) from a flat OTLP record, or None."""
    a = dict(rec.get("res") or {})
    a.update(rec.get("attrs") or {})
    service = _str(a, "service.name")
    # The event.name attribute names the event (Claude Code, Codex, Gemini CLI); a
    # log record's own eventName can be a call site (Codex: "event otel/src/...").
    name = (_str(a, "event.name") or rec.get("name") or "") if rec.get("kind") == "log" else (rec.get("name") or "")
    if name and "." not in name and service and service.startswith("claude"):
        name = "claude_code." + name                      # Claude Code: event.name "api_request"
    ts = traces.parse_ts(_str(a, "event.timestamp")) or rec.get("ts")
    if ts is None:
        return None
    harness = harness_of(service, name)
    missing = []
    if name in ("claude_code.api_request", "claude_code.llm_request"):
        inp, out = _int(a, "input_tokens"), _int(a, "output_tokens")
        cr, cw = _int(a, "cache_read_tokens") or 0, _int(a, "cache_creation_tokens") or 0
        cw5, cw1h = _int(a, "cache_creation_5m_tokens") or 0, _int(a, "cache_creation_1h_tokens") or 0
        if inp is None and out is None:
            return None
        if cw5 + cw1h and cw5 + cw1h == cw:
            cw = None
        else:
            cw5, cw1h = cw, 0
        rid = _str(a, "request_id", "gen_ai.response.id", "client_request_id")
        speed = "fast" if _str(a, "speed") == "fast" else None
        return _rec(harness, service, "native", ts, rid or _hash(a, ts), _str(a, "session.id"),
                    _str(a, "model", "gen_ai.request.model"), inp or 0, out or 0, 0, cr, cw5, cw1h, speed,
                    missing + ([] if _str(a, "effort") else ["effort"]), _str(a, "effort"))
    if name == "codex.sse_event":
        if _str(a, "event.kind") != "response.completed":
            return None
        total, out = _int(a, "input_token_count"), _int(a, "output_token_count")
        if total is None and out is None:
            return None
        cr, cw = _int(a, "cached_token_count") or 0, _int(a, "cache_write_token_count") or 0
        reasoning = _int(a, "reasoning_token_count") or 0
        effort = _str(a, "model_reasoning_effort")
        return _rec(harness, service, "native", ts, None, _str(a, "conversation.id"), _str(a, "model", "slug"),
                    _split(total or 0, cr, cw), out or 0, reasoning, cr, cw, 0,
                    "fast" if _str(a, "service_tier") in ("priority", "fast") else None,
                    missing + ([] if effort else ["effort"]), effort, a=a)
    if name == "gemini_cli.api_response":
        total, out = _int(a, "input_token_count"), _int(a, "output_token_count")
        if total is None and out is None:
            return None
        cr = _int(a, "cached_content_token_count") or 0
        thoughts = _int(a, "thoughts_token_count") or 0
        return _rec(harness, service, "native", ts, None, _str(a, "session.id"), _str(a, "model"),
                    _split(total or 0, cr, 0), (out or 0) + thoughts, thoughts, cr, 0, 0, None,
                    missing + ["effort"], None, a=a)
    total = _int(a, "gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens")
    out = _int(a, "gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens")
    if total is None and out is None:
        return None
    if (_str(a, "gen_ai.operation.name") or "") in _SKIP_OPS:
        return None
    cr = _int(a, "gen_ai.usage.cache_read.input_tokens", "gen_ai.usage.cache_read_input_tokens") or 0
    cw = _int(a, "gen_ai.usage.cache_creation.input_tokens", "gen_ai.usage.cache_write.input_tokens",
              "gen_ai.usage.cache_creation_input_tokens") or 0
    reasoning = _int(a, "gen_ai.usage.reasoning.output_tokens") or 0
    model = _str(a, "gen_ai.response.model", "gen_ai.request.model")
    rid = _str(a, "gen_ai.response.id") or rec.get("rid")
    return _rec(harness, service, "genai", ts, rid if rid and rid != ":" else None,
                _str(a, "gen_ai.conversation.id", "session.id", "conversation.id"), model,
                _split(total or 0, cr, cw), out or 0, min(reasoning, out or 0), cr, cw, 0, None,
                missing + ["effort", "cwd"], None, a=a,
                provider=_str(a, "gen_ai.provider.name", "gen_ai.system"))


def _hash(a, ts, *extra):
    h = hashlib.sha1(json.dumps([sorted((k, v) for k, v in a.items() if isinstance(v, (int, float, str))
                                        and (k.startswith(("gen_ai.usage", "session", "conversation"))
                                             or "token" in k)), ts] + list(extra),
                                default=str).encode("utf-8"))
    return h.hexdigest()[:20]


def _rec(harness, service, kind, ts, rid, session, model, inp, out, reasoning, cr, cw5, cw1h, speed,
         missing, effort, a=None, provider=None):
    if not (inp or out or cr or cw5 or cw1h):
        return None
    if rid is None:
        rid = _hash(a or {}, ts)
    if "cwd" not in missing:
        missing.append("cwd")
    if not model:
        missing.append("model")
    r = {"v": STORE_VERSION, "harness": harness, "service": service, "kind": kind, "ts": round(ts, 6),
         "id": rid, "session": session, "model": model, "input": inp, "output": out, "reasoning": reasoning,
         "cache_read": cr, "cw5": cw5, "cw1h": cw1h, "missing": missing}
    if speed:
        r["speed"] = speed
    if effort:
        r["effort"] = effort
    if provider:
        r["provider"] = provider
    return r


def usage_records(flat):
    out = []
    for rec in flat:
        try:
            u = usage(rec)
        except (TypeError, ValueError, AttributeError):
            u = None
        if u is not None:
            out.append(u)
    return out


# ------------------------------------------------------------ store

def append(home, records, env=None, now=None):
    """Append usage records to today's store file; returns how many."""
    if not records:
        return 0
    d = store_dir(home, env)
    # Private to the user, like the parse cache: a 0700 folder (only ours to
    # tighten when we create it or it is the default one) and 0600 files.
    if not os.path.isdir(d) or d == store_dir(home):
        os.makedirs(d, mode=0o700, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    path = os.path.join(d, "usage-%s.jsonl" % time.strftime("%Y-%m-%d", time.localtime(now or time.time())))
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        pass
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    return len(records)


def stored_ids(home, env=None):
    out = set()
    d = store_dir(home, env)
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for n in names:
        if n.endswith(".jsonl"):
            try:
                with open(os.path.join(d, n), encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            r = json.loads(line)
                            out.add((r.get("harness"), r.get("id")))
                        except ValueError:
                            pass
            except OSError:
                pass
    return out


def _open(path):
    with open(path, "rb") as fh:
        head = fh.read(2)
    if head == b"\x1f\x8b":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, encoding="utf-8", errors="replace")


def read_export_file(path):
    """Usage records from an OTLP JSON file: one export request per line
    (the Collector's file exporter) or a single JSON document."""
    with _open(path) as fh:
        text = fh.read()
    docs = []
    try:
        docs.append(json.loads(text))
    except ValueError:
        for line in text.splitlines():
            line = line.strip()
            if line:
                try:
                    docs.append(json.loads(line))
                except ValueError:
                    pass
    flat = []
    for d in docs:
        for doc in (d if isinstance(d, list) else [d]):
            flat.extend(records_from_json(doc))
    return usage_records(flat)


def import_files(home, paths, env=None, out=None):
    out = out or sys.stdout
    have = stored_ids(home, env)
    total = new = 0
    for p in paths:
        recs = read_export_file(p)
        total += len(recs)
        fresh = []
        for r in recs:
            key = (r["harness"], r["id"])
            if key not in have:
                have.add(key)
                fresh.append(r)
        new += append(home, fresh, env)
    out.write("%d model call%s found, %d new, stored in %s\n"
              % (total, "" if total == 1 else "s", new, store_dir(home, env)))
    return 0


# ------------------------------------------------------------ receiver

MAX_BODY = 8 << 20        # bytes of one request body as sent
MAX_DECODED = 32 << 20    # and once gunzipped
MEDIA_TYPES = ("application/json", "application/x-protobuf")


class BodyTooLarge(ValueError):
    pass


def media_type(content_type):
    """The bare media type of a Content-Type header, lowercased."""
    return (content_type or "").split(";", 1)[0].strip().lower()


def gunzip(body, limit=MAX_DECODED):
    """gzip.decompress that stops at `limit` bytes of output (no gzip bomb)."""
    out, size, data = [], 0, body
    while data:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            chunk = d.decompress(data, limit - size + 1) + d.flush()
        except zlib.error as e:
            raise ValueError("bad gzip data: %s" % e)
        size += len(chunk)
        if size > limit or d.unconsumed_tail:
            raise BodyTooLarge("more than %d bytes once decompressed" % limit)
        if not d.eof:
            raise ValueError("truncated gzip data")
        out.append(chunk)
        data = d.unused_data
        if not data.strip(b"\0"):
            break
    return b"".join(out)


def decode_body(path, body, content_type, encoding):
    """Usage records from one OTLP/HTTP request body."""
    if len(body) > MAX_BODY:
        raise BodyTooLarge("more than %d bytes" % MAX_BODY)
    if (encoding or "").lower() == "gzip" or body[:2] == b"\x1f\x8b":
        body = gunzip(body)
    if path.rstrip("/").endswith("/v1/metrics"):
        return []
    signal = "traces" if path.rstrip("/").endswith("/v1/traces") else "logs"
    if media_type(content_type) == "application/json":
        return usage_records(records_from_json(json.loads(body.decode("utf-8", "replace"))))
    return usage_records(records_from_protobuf(body, signal))
