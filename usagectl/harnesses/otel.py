"""OpenTelemetry usage stored by `usagectl otel` (see usagectl/otel.py).

Reads ~/.usagectl/otel/usage-*.jsonl (USAGECTL_OTEL_DIR replaces the folder).
Each line is one model call with its harness (Claude Code, Codex, Gemini CLI,
Mistral Vibe, ... or `otel` when the service is not one usagectl knows),
already split into disjoint token classes.

Within OpenTelemetry, one call can arrive several ways (a harness's own log
event, its span, a GenAI-convention record). A call counts once per id, and
a harness's own events win: when the data read holds any native event of a
harness (claude_code.api_request, codex.sse_event, gemini_cli.api_response),
its GenAI-convention records are dropped. Codex's spans, for one, carry
usage but no conversation id, so they cannot be matched call by call.

Against local logs, local logs win: traces.load() drops OTel calls of a
harness whose own logs it read, for the sessions those logs hold (see
traces.OTEL_SESSION_MATCH).
"""
import json
import os

from ..traces import Call, mtime_ok, normalize_model

NAME = "otel"


def store(home):
    from ..traces import _ENV
    from .. import otel
    return otel.store_dir(home, _ENV)


def files(home):
    d = store(home)
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    return [os.path.join(d, n) for n in names if n.startswith("usage-") and n.endswith(".jsonl")]


def exists(home):
    return bool(files(home))


def _n(r, k):
    v = r.get(k)
    return max(int(v), 0) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def scan(home, read_from, quality, progress=None):
    paths = [p for p in files(home) if mtime_ok(p, read_from, quality)]
    if progress:
        progress("OpenTelemetry", len(paths))
    recs = {}
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()
        except OSError:
            quality.files_unreadable += 1
            continue
        quality.file_read(NAME)
        for line in lines:
            quality.lines_seen += 1
            try:
                r = json.loads(line)
            except ValueError:
                quality.lines_skipped += 1
                continue
            if not isinstance(r, dict) or not isinstance(r.get("harness"), str) or not r.get("id"):
                quality.lines_skipped += 1
                continue
            ts = r.get("ts")
            if not isinstance(ts, (int, float)) or ts < read_from:
                continue
            recs[(r["harness"], str(r["id"]))] = (r, path)
    native = set(h for (h, _i), (r, _p) in recs.items() if r.get("kind") == "native")
    dropped = 0
    for (h, rid), (r, path) in sorted(recs.items(), key=lambda kv: kv[1][0]["ts"]):
        if r.get("kind") != "native" and h in native:
            dropped += 1
            continue
        raw = r.get("model") if isinstance(r.get("model"), str) else None
        model = normalize_model(raw) if raw else None
        missing = [m for m in (r.get("missing") or []) if isinstance(m, str)]
        if not model:
            model = "?"
            if "model" not in missing:
                missing.append("model")
        session = r.get("session") if isinstance(r.get("session"), str) and r.get("session") else None
        # The cache rules run per trace file: give each OTel session its own sequence.
        fkey = "otel:%s:%s" % (h, session or r.get("service") or "?")
        yield Call(h, "otel:%s" % rid, float(r["ts"]), model, file_key=fkey, session_id=session,
                   effort=r.get("effort"), speed=r.get("speed"), via="otel",
                   input=_n(r, "input"), output=_n(r, "output"), reasoning=_n(r, "reasoning"),
                   cache_read=_n(r, "cache_read"), cw5=_n(r, "cw5"), cw1h=_n(r, "cw1h"), missing=missing)
    if dropped:
        quality.note("OpenTelemetry: %d GenAI span%s or record%s left out; the same harness's own events "
                     "count those calls" % (dropped, "" if dropped == 1 else "s", "" if dropped == 1 else "s"))
