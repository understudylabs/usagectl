"""Find, parse, dedupe and price model calls from every supported harness.

Public entry point: `load(home, since, until, ...) -> Loaded`.

Every harness adapter (usagectl/harnesses/*.py) yields the same `Call`
record (one per model response) plus `PrLink` records. This module owns
what is common to all of them:

- global dedupe by message id, keeping the final record of each reply
  (a reply streamed over several lines, or copied into a resumed or forked
  session, is counted once, with its final output count);
- the time window (local calendar days) and the look-back calls read before
  the window for cache state only (never counted);
- prices from data/prices.json, including 1-hour cache writes, long-context
  tiers and fast mode; a model without a price is "unpriced", never $0;
- the data-quality counters shown in every report footer.

Never keeps prompt, reply or tool content: adapters copy only numbers, ids,
model names, timestamps, cwd, branch and origin hints.
"""
import json
import os
import re
import time
from datetime import datetime

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

# Days read before the window start so the first in-window call of a trace
# file knows the previous call (idle gap, cache state). Never counted.
LOOKBACK_S = 2 * 86400

EFFORTS = ("low", "medium", "high", "xhigh", "max")


class NoTraces(Exception):
    """No trace folder of any supported harness exists under the home dir."""


class Call(object):
    """One model response. Token classes are disjoint:
    input = uncached input, output = billed output (includes reasoning),
    reasoning = the part of output that was reasoning (informational),
    cache_read, cw5 = 5-minute (or unspecified) cache writes, cw1h = 1-hour
    cache writes."""

    __slots__ = ("harness", "msg_id", "ts", "model", "provider", "file_key", "session_id",
                 "cwd", "branch", "kind", "effort", "ttl", "speed", "originator", "entrypoint",
                 "input", "output", "reasoning", "cache_read", "cw5", "cw1h",
                 "tools_changed", "compacted", "summary_tokens", "missing", "seq", "cost", "usd", "in_window", "origin",
                 "claimed_by", "via")

    def __init__(self, harness, msg_id, ts, model, **kw):
        self.harness = harness
        self.msg_id = msg_id
        self.ts = ts
        self.model = model
        self.provider = kw.get("provider") or provider_of(model)
        self.file_key = kw.get("file_key")
        self.session_id = kw.get("session_id")
        self.cwd = kw.get("cwd")
        self.branch = kw.get("branch")
        self.kind = kw.get("kind") or "main"
        self.effort = kw.get("effort")
        self.ttl = kw.get("ttl")
        self.speed = kw.get("speed")
        self.originator = kw.get("originator")
        self.entrypoint = kw.get("entrypoint")
        self.input = int(kw.get("input") or 0)
        self.output = int(kw.get("output") or 0)
        self.reasoning = int(kw.get("reasoning") or 0)
        self.cache_read = int(kw.get("cache_read") or 0)
        self.cw5 = int(kw.get("cw5") or 0)
        self.cw1h = int(kw.get("cw1h") or 0)
        self.tools_changed = bool(kw.get("tools_changed"))
        self.compacted = bool(kw.get("compacted"))
        # Size of the summary a compaction just before this call wrote
        # (Claude Code compactMetadata.postTokens), when recorded.
        self.summary_tokens = kw.get("summary_tokens")
        self.missing = tuple(kw.get("missing") or ())
        # Claude Code session id of an opencode `claude-agent` call: Claude Code's own
        # transcript holds the same usage, so load() drops this call when it read that session.
        self.claimed_by = kw.get("claimed_by")
        # "otel" for a call read from OpenTelemetry data (usagectl otel), None for a harness's own logs.
        self.via = kw.get("via")
        self.seq = 0
        self.cost = None   # (input, output, cache_read, cw5, cw1h) in USD, or None if unpriced
        self.usd = None
        self.in_window = False
        self.origin = None

    @property
    def tokens(self):
        return self.input + self.output + self.cache_read + self.cw5 + self.cw1h

    @property
    def prompt_tokens(self):
        return self.input + self.cache_read + self.cw5 + self.cw1h

    @property
    def cache_write(self):
        return self.cw5 + self.cw1h


class PrLink(object):
    """A harness-native record that a session opened or touched a PR."""
    __slots__ = ("harness", "session_id", "repo", "number", "ts", "file_key")

    def __init__(self, harness, session_id, repo, number, ts, file_key=None):
        self.harness = harness
        self.session_id = session_id
        self.repo = repo
        self.number = number
        self.ts = ts
        self.file_key = file_key


class Quality(object):
    """Data-quality counters for the footer and the --json `quality` block."""

    def __init__(self):
        self.files_read = {}         # harness -> files (or databases) read
        self.files_unreadable = 0
        self.lines_seen = 0          # candidate lines (after the substring pre-filter)
        self.lines_skipped = 0       # malformed or partial lines
        self.zst_read = 0
        self.zst_reader = None       # "python" | "zstd command"
        self.zst_skipped = 0
        self.synthetic_ignored = 0
        self.unpriced = {}           # model -> in-window calls
        self.priced_as = {}          # alias as logged -> {"model", "calls", "assumption"} (in-window)
        self.missing = {}            # field -> in-window calls missing it
        self.records_skipped = {}    # reason -> records read but unusable (any date)
        self.notes = []
        self.price_date = None

    def file_read(self, harness, n=1):
        self.files_read[harness] = self.files_read.get(harness, 0) + n

    def skip(self, reason):
        self.records_skipped[reason] = self.records_skipped.get(reason, 0) + 1

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    @property
    def skipped_share(self):
        return self.lines_skipped / float(self.lines_seen) if self.lines_seen else 0.0

    def to_json(self):
        return {
            "files": sum(self.files_read.values()),
            "files_by_harness": dict(self.files_read),
            "files_unreadable": self.files_unreadable,
            "lines_skipped": self.lines_skipped,
            "lines_skipped_share": round(self.skipped_share, 6),
            "zst_read": self.zst_read,
            "zst_reader": self.zst_reader,
            "zst_skipped": self.zst_skipped,
            "synthetic_ignored": self.synthetic_ignored,
            "unpriced_calls": sum(self.unpriced.values()),
            "unpriced_models": dict(self.unpriced),
            "priced_as": dict((k, dict(v)) for k, v in self.priced_as.items()),
            "calls_missing": dict(self.missing),
            "records_skipped": dict(self.records_skipped),
            "notes": list(self.notes),
            "price_table_date": self.price_date,
        }


class Loaded(object):
    def __init__(self, calls, prlinks, quality, since, until, harnesses):
        self.calls = calls            # all calls incl. look-back, sorted by time
        self.prlinks = prlinks
        self.quality = quality
        self.since = since
        self.until = until
        self.harnesses = harnesses    # harness names whose traces exist

    @property
    def window_calls(self):
        return [c for c in self.calls if c.in_window]


# ---------------------------------------------------------------- helpers

# Environment variables that relocate a harness's data (CODEX_HOME,
# CLAUDE_CONFIG_DIR, ...). load() sets this from its `env` argument; the CLI
# passes the real environment only when it reads the real home (no --dir), so
# a snapshot read with --dir, and every test, ignores them.
_ENV = {}
_CACHE = None


def parse_file_cached(adapter, path, quality, parse_fn, extra_key=None):
    """Parse one trace file through the active ParseCache (if any).

    `parse_fn(path, quality)` returns `(records, extra_meta_dict)` or `None` if
    the file could not be read. On a cache hit, `quality.file_read(adapter)` and
    cached per-file quality deltas are replayed and `(records, meta)` is returned
    without touching the file contents.
    """
    cache = _CACHE
    if cache is not None and not cache.disabled:
        hit = cache.get(adapter, path, extra_key=extra_key)
        if hit is not None:
            from . import cache as cache_mod
            records, meta = hit
            quality.file_read(adapter)
            cache_mod.apply_file_meta(quality, meta)
            return records, meta
    before_ls = quality.lines_seen
    before_lsk = quality.lines_skipped
    before_syn = quality.synthetic_ignored
    before_rsk = dict(quality.records_skipped)
    res = parse_fn(path, quality)
    if res is None:
        return None
    records, extra_meta = res
    if cache is not None and not cache.disabled:
        from . import cache as cache_mod
        meta = cache_mod.capture_file_meta(
            quality, before_ls, before_lsk, before_syn, before_rsk,
            zst_read=(extra_meta or {}).get("zr", 0),
            zst_reader=(extra_meta or {}).get("zrd"),
            torn=(extra_meta or {}).get("torn", 0),
        )
        cache.put(adapter, path, records, meta, extra_key=extra_key)
        return records, meta
    return records, extra_meta or {}


def env_roots(home, var, defaults, single=False, env=None):
    """Data roots of one harness: the comma-separated paths in environment
    variable `var` when it is set (one path when `single`), else `defaults`
    (folders relative to `home`). A
    set variable replaces the default roots, it does not add to them."""
    raw = ((_ENV if env is None else env).get(var) or "").strip() if var else ""
    if raw:
        parts = [raw] if single else raw.split(",")
        out = []
        for p in parts:
            p = p.strip()
            if p:
                p = os.path.abspath(os.path.join(home, p[2:]) if p.startswith("~/") and env is not None
                                    else os.path.expanduser(p))
                if p not in out:
                    out.append(p)
        if out:
            return out
    return [os.path.join(home, d) for d in defaults]


def unset(var, env=None):
    return not ((_ENV if env is None else env).get(var) or "").strip()


def profiles(base, marker):
    """Config folders nested one level inside `base` that have their own `marker`
    folder, e.g. ~/.claude/work/projects: where profile switchers and apps that
    run their own copy of an agent point CLAUDE_CONFIG_DIR or CODEX_HOME."""
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    return [os.path.join(base, n) for n in names
            if n != marker and os.path.isdir(os.path.join(base, n, marker))]


def xdg_dir(home, var, default, env=None):
    """$XDG_CONFIG_HOME / $XDG_DATA_HOME when set (real home only), else
    `default` under home."""
    raw = ((_ENV if env is None else env).get(var) or "").strip()
    if raw.startswith("~/") and env is not None:
        return os.path.join(home, raw[2:])
    return os.path.abspath(os.path.expanduser(raw)) if raw else os.path.join(home, default)


def mtime_ok(path, read_from, quality):
    """True when the file may hold calls at or after `read_from`."""
    try:
        return os.path.getmtime(path) >= read_from
    except OSError:
        quality.files_unreadable += 1
        return False


def num(d, key):
    """A non-negative integer count from a JSON object, or 0 (bools, strings
    and missing values count as 0)."""
    v = d.get(key) if isinstance(d, dict) else None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return max(int(v), 0)

def parse_ts(value):
    """ISO 8601 string (with Z or offset) or epoch seconds/ms -> epoch seconds."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value / 1000.0 if value > 1e11 else float(value)
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Python 3.9 fromisoformat accepts only 3 or 6 fraction digits.
    m = re.match(r"^(.*T\d\d:\d\d:\d\d)\.(\d+)(.*)$", s)
    if m:
        frac = (m.group(2) + "000000")[:6]
        s = "%s.%s%s" % (m.group(1), frac, m.group(3))
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return time.mktime(dt.timetuple()) + dt.microsecond / 1e6
    return dt.timestamp()


_DATE_SUFFIX = re.compile(r"-20\d{6}$")


def normalize_model(model):
    """Map harness-specific model ids to the price table's ids."""
    if not model or not isinstance(model, str):
        return None
    m = model.strip().lower()
    if m.startswith("<"):
        return m
    m = m.split("[", 1)[0]                       # claude-opus-5-5[1m]
    m = m.split("@", 1)[0]                       # vertex claude-x@20250101
    if "/" in m:
        m = m.rsplit("/", 1)[1]                  # openai/gpt-6.1-sol, anthropic/claude-...
    for prefix in ("global.anthropic.", "us.anthropic.", "eu.anthropic.", "apac.anthropic.", "anthropic."):
        if m.startswith(prefix):
            m = m[len(prefix):]
    m = re.sub(r"-v\d+:\d+$", "", m)             # bedrock version suffix
    m = _DATE_SUFFIX.sub("", m)
    m = re.sub(r"^(claude-[a-z]+-\d+)\.(\d+)", r"\1-\2", m)   # claude-opus-5.5 -> claude-opus-5-5
    return m


def provider_of(model):
    m = model or ""
    if m.startswith("claude"):
        return "anthropic"
    if m.startswith(("gpt", "o1", "o3", "o4", "codex")):
        return "openai"
    return "other"


def sqlite_uri(path):
    """Read-only SQLite URI for a local path (spaces, ?, # escaped)."""
    esc = path.replace("%", "%25").replace(" ", "%20").replace("?", "%3f").replace("#", "%23")
    return "file:%s?mode=ro" % esc


def local_midnight(date_str):
    """'YYYY-MM-DD' -> epoch seconds of local midnight (honours TZ)."""
    y, mo, d = [int(x) for x in date_str.split("-")]
    return time.mktime((y, mo, d, 0, 0, 0, 0, 0, -1))


def local_day(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


_USER_HOME = re.compile(r"^(?:/Users/[^/]+|/home/[^/]+|/root)(?=/|$)")


def tilde(path, home):
    """Path in ~ form. Traces record absolute paths of the machine that wrote
    them, so any /Users/<name> or /home/<name> prefix counts as home too
    (a snapshot read with --dir still matches the origin rules)."""
    if not path:
        return path
    home = (home or "").rstrip("/")
    if home and path == home:
        return "~"
    if home and path.startswith(home + "/"):
        return "~" + path[len(home):]
    return _USER_HOME.sub("~", path, count=1)


# ---------------------------------------------------------------- prices

class Prices(object):
    def __init__(self, path=None):
        path = path or os.path.join(DATA, "prices.json")
        with open(path) as fh:
            raw = json.load(fh)
        self.date = raw.get("fetched_at")
        self.models = raw["models"]

    def alias(self, model, ts=None):
        """(target model id, assumption text or None) when `model` is an alias
        entry of the price table at `ts`, else None."""
        e = self.models.get(model)
        if not e:
            return None
        e = _rates_at(e, ts)
        target = e.get("alias")
        if not target or target == model or target not in self.models:
            return None
        return target, e.get("assumed")

    def _entry(self, model, ts=None):
        a = self.alias(model, ts)
        return self.models.get(a[0] if a else model)

    def label(self, model):
        e = self._entry(model) or {}
        return e.get("label") or model or "?"

    def vendor(self, model):
        e = self._entry(model)
        return e.get("vendor") if e else None

    def price(self, call):
        """Cost per token class (input, output, cache_read, cw5, cw1h) or None."""
        r = self.rates(call)
        if r is None:
            return None
        return (call.input * r[0], call.output * r[1], call.cache_read * r[2], call.cw5 * r[3], call.cw1h * r[4])

    def rates(self, call):
        """USD per token (input, output, cache_read, cw5, cw1h) as this call
        was billed (long-context tier and fast mode included), or None."""
        e = self._entry(call.model, call.ts)
        if not e or e.get("unpriced") or e.get("input") is None:
            return None
        e = _rates_at(e, call.ts)
        inp = float(e["input"])
        out = float(e["output"])
        cr = e.get("cache_read")
        cw = e.get("cache_write")
        cw1 = e.get("cache_write_1h")
        cr = inp if cr is None else float(cr)
        cw = inp if cw is None else float(cw)
        cw1 = cw if cw1 is None else float(cw1)
        mult = 1.0
        lc = e.get("long_context")
        if lc and call.prompt_tokens > int(lc["threshold"]):
            if "multiplier" in lc:
                mult *= float(lc["multiplier"])
            else:
                # Per-class rates above the threshold (Gemini Pro: input 2x, output 1.5x).
                inp = float(lc.get("input", inp))
                out = float(lc.get("output", out))
                cr = float(lc.get("cache_read", cr))
                cw = float(lc.get("cache_write", cw))
                cw1 = float(lc.get("cache_write_1h", cw1))
        if call.speed == "fast" and e.get("fast_multiplier"):
            mult *= float(e["fast_multiplier"])
        f = mult / 1e6
        return (inp * f, out * f, cr * f, cw * f, cw1 * f)


def _rates_at(entry, ts):
    """The entry with the `dated` rates in force at `ts` (UTC calendar days):
    each {"from": "YYYY-MM-DD", ...rates} replaces the rates it names from
    that day on, so a window across a price change prices each call by its
    own date."""
    dated = entry.get("dated")
    if not dated or ts is None:
        return entry
    day = time.strftime("%Y-%m-%d", time.gmtime(ts))
    out = dict(entry)
    for d in sorted(dated, key=lambda d: d["from"]):
        if day >= d["from"]:
            out.update((k, v) for k, v in d.items() if k not in ("from", "source"))
    return out


# ---------------------------------------------------------------- load

def _adapters():
    from .harnesses import (amp, antigravity, claude_code, cline, codebuff, codex, copilot, droid, dsh,
                            gemini, goose, grok, hermes, kilo, kimi, openclaw, opencode, openhands, pi, qwen,
                            roo, zcode, zed)
    from .harnesses import otel
    return [claude_code, codex, opencode, pi, gemini, antigravity, amp, copilot,
            droid, codebuff, cline, hermes, goose, openclaw, kilo, kimi, qwen, grok, zcode, dsh,
            roo, openhands, zed, otel]


HARNESS_LABELS = {"claude_code": "Claude Code", "codex": "Codex", "opencode": "opencode", "pi": "pi",
                  "gemini": "Gemini CLI", "antigravity": "Antigravity", "amp": "Amp",
                  "copilot": "Copilot CLI", "droid": "Droid", "codebuff": "Codebuff", "cline": "Cline",
                  "hermes": "Hermes Agent", "goose": "Goose", "openclaw": "OpenClaw", "kilo": "Kilo Code",
                  "kimi": "Kimi CLI", "qwen": "Qwen Code", "grok": "Grok Build", "zcode": "ZCode",
                  "dsh": "DeepSeek Harness", "roo": "Roo Code", "openhands": "OpenHands", "zed": "Zed",
                  "vibe": "Mistral Vibe", "otel": "Other (OTel)"}

# Harnesses whose OpenTelemetry session id is the session id their own logs
# record (Claude Code session.id, Codex conversation.id, Gemini CLI
# session.id): an OTel call of such a harness is dropped only when its session
# was read from the logs. For any other harness whose logs were read, its OTel
# calls are dropped outright, since they cannot be matched.
OTEL_SESSION_MATCH = ("claude_code", "codex", "gemini")
_UUIDISH = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def load(home, since, until, harnesses=None, prices=None, progress=None, env=None, lookback=LOOKBACK_S,
         use_cache=True, cache=None):
    """Read every harness under `home` (a HOME-like folder).

    since/until: epoch seconds, window is [since, until). Calls from
    `lookback` seconds before `since` are returned for state only (in_window False).
    env: the process environment, for the variables that relocate a
    harness's data (see env_roots); None ignores them.
    Raises NoTraces when no harness has a trace folder.
    """
    global _ENV, _CACHE
    _ENV = dict(env or {})
    own_cache = False
    prev_cache = _CACHE
    if cache is not None:
        _CACHE = cache
    elif use_cache and not (os.environ.get("USAGECTL_NO_CACHE") or (env or {}).get("USAGECTL_NO_CACHE")):
        from . import cache as cache_mod
        _CACHE = cache_mod.ParseCache(env=env if env is not None else os.environ)
        own_cache = True
    else:
        _CACHE = None
    prices = prices or Prices()
    quality = Quality()
    quality.price_date = prices.date
    present = []
    raw = []
    prlinks = []
    read_from = since - lookback
    seq = 0
    try:
        for mod in _adapters():
            via_otel = mod.NAME == "otel"
            if harnesses and mod.NAME not in harnesses and not via_otel:
                continue
            if not mod.exists(home):
                continue
            n_before = len(raw)
            for rec in mod.scan(home, read_from, quality, progress):
                if isinstance(rec, PrLink):
                    prlinks.append(rec)
                    continue
                if via_otel and harnesses and rec.harness not in harnesses:
                    continue                  # OTel holds calls of every harness: keep the ones asked for
                seq += 1
                rec.seq = seq
                raw.append(rec)
            if not via_otel or not harnesses or "otel" in harnesses or len(raw) > n_before:
                present.append(mod.NAME)
    finally:
        if own_cache and _CACHE is not None:
            _CACHE.close()
        elif _CACHE is not None:
            _CACHE.flush()
        _CACHE = prev_cache
    if not present:
        raise NoTraces(home)

    # Global dedupe by (harness, message id), keeping the final record: later
    # records replace earlier ones unless they carry a smaller (partial,
    # still-streaming) output count. The reply keeps the time of its first
    # record, when it started, so a reply streamed across midnight counts on
    # the day it started.
    kept = {}
    for c in raw:
        key = (c.harness, c.msg_id)
        cur = kept.get(key)
        if cur is None or c.output >= cur.output:
            if cur is not None:
                c.tools_changed = c.tools_changed or cur.tools_changed
                c.compacted = c.compacted or cur.compacted
                c.summary_tokens = c.summary_tokens or cur.summary_tokens
                if cur.ts is not None and (c.ts is None or cur.ts < c.ts):
                    c.ts = cur.ts
            kept[key] = c
        elif c.ts is not None and cur.ts is not None and c.ts < cur.ts:
            cur.ts = c.ts
    # Local logs win over OpenTelemetry for the same harness (see OTEL_SESSION_MATCH).
    local = set(present) - {"otel"}
    local_ids = {}
    for c in kept.values():
        if c.via is None:
            ids = local_ids.setdefault(c.harness, set())
            ids.add(c.session_id)
            ids.update(_UUIDISH.findall(os.path.basename(c.file_key or "")))
    twice = {}
    for key, c in list(kept.items()):
        if c.via == "otel" and c.harness in local:
            if c.harness in OTEL_SESSION_MATCH and c.session_id and c.session_id not in local_ids.get(c.harness, ()):
                continue
            twice[c.harness] = twice.get(c.harness, 0) + 1
            del kept[key]
    for h in sorted(twice):
        quality.note("OpenTelemetry: %d %s call%s also in its own logs; counted once, from the logs"
                     % (twice[h], HARNESS_LABELS.get(h, h), "" if twice[h] == 1 else "s"))
    # opencode's claude-agent provider runs Claude Code, which writes its own
    # transcript: count those calls once, under Claude Code.
    claude_sessions = set(c.session_id for c in kept.values()
                          if c.harness == "claude_code" and c.kind == "main" and c.session_id)
    claimed = 0
    calls = []
    for c in kept.values():
        if c.claimed_by and c.claimed_by in claude_sessions:
            claimed += 1
            continue
        if c.ts is None or c.ts < read_from or c.ts >= until:
            continue
        if c.tokens == 0:
            continue
        c.in_window = since <= c.ts < until
        alias = prices.alias(c.model, c.ts)
        if alias:
            # A price-table alias (a bare gateway name): report the call under the model it stands for.
            if c.in_window:
                p = quality.priced_as.setdefault(c.model, {"model": alias[0], "label": prices.label(alias[0]),
                                                                "calls": 0, "assumption": alias[1]})
                p["calls"] += 1
            c.model = alias[0]
        if c.in_window:
            c.cost = prices.price(c)
            if c.cost is None:
                quality.unpriced[c.model or "?"] = quality.unpriced.get(c.model or "?", 0) + 1
            else:
                c.usd = sum(c.cost)
            for f in c.missing:
                quality.missing[f] = quality.missing.get(f, 0) + 1
        calls.append(c)
    if claimed:
        quality.note("opencode: %d claude-agent call%s counted under Claude Code, which logged them too"
                     % (claimed, "" if claimed == 1 else "s"))
    calls.sort(key=lambda c: (c.ts, c.seq))
    loaded = Loaded(calls, prlinks, quality, since, until, present)
    loaded.read_from = read_from
    return loaded
