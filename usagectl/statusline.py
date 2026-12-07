"""Claude Code status-line advisor: `usagectl statusline`.

Claude Code pipes a JSON object on stdin (session_id, transcript_path,
model, workspace, ...) and shows the first line we print. We read only the
tail of the transcript (seek from the end, bounded bytes) to find the last
main-chain assistant call: its prompt size, model, time and cache TTL. From
that we say whether the prompt cache is still warm (and until when, as a
clock time, so a line that is not refreshed while idle stays true), or what
the next message will cost to write the whole context to cache again.

Fails quiet: bad input, a missing file or an odd record prints a shorter
line or nothing, never a traceback, and always exits 0 (Claude Code blanks
the status line on a non-zero exit). Prints numbers and times only, never
message content.
"""
import json
import os
import time

from .traces import Call, Prices, normalize_model, parse_ts

TTL_S = {"5m": 300, "1h": 3600}
FIRST_READ = 256 * 1024          # covers the last call in real transcripts (p99 ~18 KB from EOF)
MAX_READ = 8 * 1024 * 1024       # hard cap on bytes read from one transcript
STDIN_MAX = 1024 * 1024
LARGE_CTX = 200000               # above this, add a "big chat" hint
WIDTH = 80

MARK_USAGE = b'"usage"'
MARK_COMPACT = b'"compact_boundary"'
MARK_USER = (b'"type":"user"', b'"type": "user"')


class Last(object):
    """What the transcript tail says about the session's last model call."""
    __slots__ = ("model", "ttl", "ts", "ctx", "speed", "compacted", "post_tokens", "msg_id")

    def __init__(self):
        self.model = None
        self.ttl = None
        self.ts = None           # earliest timestamp of the last reply (request start, roughly)
        self.ctx = None          # prompt + output tokens of the last call
        self.speed = None
        self.compacted = False   # a compact boundary came after the last call
        self.post_tokens = None  # context size right after that compaction, when recorded
        self.msg_id = None


def read_tail(path, first=FIRST_READ, cap=MAX_READ, opener=open, parse=None):
    """Read `path` backwards from the end in growing chunks (first, then x4)
    until `parse(lines)` returns something, the file start is reached or
    `cap` bytes were read. Each byte is read at most once. Returns
    parse(lines) of the last attempt; `lines` are complete lines only."""
    parse = parse or scan
    with opener(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        buf = b""
        step = first
        while True:
            want = min(len(buf) + step, size, cap)
            start = size - want
            fh.seek(start)
            buf = fh.read(want - len(buf)) + buf
            lines = buf.split(b"\n")
            if start > 0:
                lines = lines[1:]          # first line is cut
            found = parse(lines)
            if found is not None or start == 0 or want >= cap:
                return found
            step *= 4


def _json(line):
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return None


def scan(lines):
    """Walk the tail backwards; fill a Last or return None."""
    last = Last()
    found = False
    for raw in reversed(lines):
        if not raw.strip():
            continue
        if found:
            # Earlier lines of the same reply carry an earlier timestamp;
            # stop at the user turn before it.
            if raw.startswith(b"{") and any(m in raw for m in MARK_USER):
                break
            if MARK_USAGE not in raw:
                continue
            d = _json(raw)
            m = d.get("message") if d else None
            if not isinstance(m, dict):
                continue
            if m.get("id") != last.msg_id:
                break
            ts = parse_ts(d.get("timestamp"))
            if ts is not None and ts < last.ts:
                last.ts = ts
            continue
        if MARK_COMPACT in raw and MARK_USAGE not in raw and not last.compacted:
            d = _json(raw)
            if d and d.get("subtype") == "compact_boundary" and not d.get("isSidechain"):
                last.compacted = True
                meta = d.get("compactMetadata")
                if isinstance(meta, dict):
                    pt = _int(meta.get("postTokens"))
                    last.post_tokens = pt if pt else None
            continue
        if MARK_USAGE not in raw:
            continue
        d = _json(raw)
        if not d or d.get("type") != "assistant" or d.get("isSidechain"):
            continue
        m = d.get("message")
        if not isinstance(m, dict) or m.get("model") == "<synthetic>":
            continue
        u = m.get("usage")
        ts = parse_ts(d.get("timestamp"))
        if not isinstance(u, dict) or ts is None:
            continue
        cc = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
        parts = [_int(u.get(k)) for k in ("input_tokens", "cache_read_input_tokens",
                                          "cache_creation_input_tokens", "output_tokens")]
        cw1h, cw5 = _int(cc.get("ephemeral_1h_input_tokens")), _int(cc.get("ephemeral_5m_input_tokens"))
        if None in parts or None in (cw1h, cw5) or sum(parts[:3]) <= 0:
            continue
        last.ctx = sum(parts)
        last.model = normalize_model(m.get("model"))
        last.ts = ts
        last.speed = u.get("speed")
        last.msg_id = m.get("id")
        ttl = d.get("promptCacheRequested")
        if ttl not in TTL_S:
            ttl = "1h" if cw1h else "5m"   # no write on this call: assume the shorter, safer TTL
        last.ttl = ttl
        found = True
        if last.compacted or not last.msg_id:
            break
    return last if (found or last.compacted) else None


# ---------------------------------------------------------------- render

def fmt_tokens(n):
    if n >= 999500:
        return "%.1fM" % (n / 1e6)
    if n >= 1000:
        return "%dk" % int(round(n / 1000.0))
    return str(n)


def fmt_usd(x):
    if x < 0.01:
        return "<$0.01"
    if x >= 100:
        return "$%d" % int(round(x))
    return "$%.2f" % x


def _cost(prices, model, tokens, ttl, speed, kind):
    """USD to write (kind='write') or read (kind='read') `tokens` of prompt
    cache for `model`, or None when the model has no price."""
    if not model or not tokens:
        return None
    if kind == "write":
        c = Call("claude_code", None, 0, model, speed=speed,
                 cw1h=tokens if ttl == "1h" else 0, cw5=0 if ttl == "1h" else tokens)
    else:
        c = Call("claude_code", None, 0, model, speed=speed, cache_read=tokens)
    cost = prices.price(c)
    return sum(cost) if cost else None


def fit(parts, width):
    """Join parts with ' · ', dropping trailing hints until the line fits."""
    parts = [p for p in parts if p]
    while len(parts) > 1 and len(" · ".join(parts)) > width:
        parts.pop()
    return " · ".join(parts)[:width]


def line(last, now, prices, model_now=None, width=WIDTH):
    """The status line for a session whose last call is `last`."""
    model = model_now if (model_now and prices.models.get(model_now)) else last.model
    if last.compacted:
        ctx = last.post_tokens
        parts = ["ctx " + fmt_tokens(ctx) if ctx else "", "just compacted"]
        usd = _cost(prices, model, ctx, last.ttl or "5m", last.speed, "write")
        parts.append("next msg writes ≈" + fmt_usd(usd) if usd is not None else "next msg starts a fresh cache")
        return fit(parts, width)
    ctx = last.ctx
    parts = ["ctx " + fmt_tokens(ctx)]
    expires = last.ts + TTL_S[last.ttl]
    switched = bool(model_now and last.model and model_now != last.model)
    if now < expires and not switched:
        parts.append("cache warm till " + time.strftime("%H:%M", time.localtime(expires)))
        if ctx >= LARGE_CTX:
            usd = _cost(prices, model, ctx, last.ttl, last.speed, "read")
            parts.append("big chat, re-read ≈%s/msg" % fmt_usd(usd) if usd is not None
                         else "big chat, /clear between tasks")
        return fit(parts, width)
    parts.append("model changed" if switched else "cache cold")
    usd = _cost(prices, model, ctx, last.ttl, last.speed, "write")
    parts.append("next msg rewrites ≈" + fmt_usd(usd) if usd is not None else "next msg rewrites it all")
    parts.append("/compact or /clear first")
    return fit(parts, width)


def _width(env):
    try:
        cols = int(env.get("COLUMNS") or 0)
    except ValueError:
        cols = 0
    return min(WIDTH, cols - 4) if cols > 24 else WIDTH


def _fallback(data):
    """Context size from Claude Code's own context_window block, when the
    transcript gave nothing."""
    cw = data.get("context_window")
    cu = cw.get("current_usage") if isinstance(cw, dict) else None
    if not isinstance(cu, dict):
        return ""
    n = sum(_int(cu.get(k)) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                             "cache_creation_input_tokens", "output_tokens"))
    return "ctx " + fmt_tokens(n) if n > 0 else ""


def render(raw, now=None, env=None, prices=None, opener=open):
    """Status-line text for the stdin payload `raw` (bytes or str); '' when
    there is nothing useful to say. Never raises."""
    try:
        now = time.time() if now is None else now
        env = os.environ if env is None else env
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            return ""
        path = data.get("transcript_path")
        last = None
        if isinstance(path, str) and path:
            try:
                last = read_tail(os.path.expanduser(path), opener=opener)
            except (OSError, ValueError):
                last = None
        if last is None:
            return _fallback(data)
        model = data.get("model")
        model_now = normalize_model(model.get("id")) if isinstance(model, dict) else None
        return line(last, now, prices or Prices(), model_now=model_now, width=_width(env))
    except Exception:
        return ""


def print_config(command):
    return json.dumps({"statusLine": {"type": "command", "command": command, "padding": 0,
                                      "refreshInterval": 30}}, indent=2)
