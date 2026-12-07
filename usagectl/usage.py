"""Token and dollar totals per period, session, 5-hour block or breakdown key.

Every report reads the same slices: each in-window call split into its four
token classes (uncached input, output, cache write, cache read), each slice
with the cause it belongs to (attribution.py) and its $ (None when the model
is unpriced). Summing slices gives per-class token totals, and the $ of
the slices of priced calls add up to the Breakdown's total.

Public entry points:
- `Scope(breakdown, prices, projects=None)`: the slices to report on, with the
  --project filter and the key functions for --by.
- `group(scope, period, by)` -> [(period key, Agg, [(by key, Agg)])]
- `blocks(calls, now)` -> 5-hour usage-limit windows.
"""
import time

from .attribution import CAUSE_IDS, CAUSE_LABELS, active_seconds, project_of
from .traces import HARNESS_LABELS, local_day, tilde

TOKEN_CLASSES = ("input", "output", "cache_write", "cache_read")
DIMENSIONS = ("harness", "model", "origin", "project", "cause")
BLOCK_S = 5 * 3600
NO_PROJECT = "(none)"


class Agg(object):
    """Token classes, $, calls, and the harnesses and models seen."""
    __slots__ = ("input", "output", "reasoning", "cache_write", "cache_write_1h", "cache_read", "usd", "calls",
                 "unpriced_calls", "harnesses", "models", "first", "last", "_seen")

    def __init__(self):
        self.input = self.output = self.reasoning = self.cache_write = self.cache_write_1h = self.cache_read = 0
        self.usd = 0.0
        self.calls = self.unpriced_calls = 0
        self.harnesses = {}
        self.models = {}
        self.first = self.last = None
        self._seen = None

    @property
    def tokens(self):
        return self.input + self.output + self.cache_write + self.cache_read

    def add(self, s):
        c = s.call
        n = s.tokens
        if (n or s.usd) and self._seen is not c:
            # A call counts once, in each group one of its slices with tokens lands in
            # (slices of one call are consecutive).
            self._seen = c
            self.calls += 1
            if c.usd is None:
                self.unpriced_calls += 1
            self.first = c.ts if self.first is None else min(self.first, c.ts)
            self.last = c.ts if self.last is None else max(self.last, c.ts)
        if s.cls == "input":
            self.input += n
        elif s.cls == "output":
            self.output += n
            self.reasoning += c.reasoning
        elif s.cls == "cache_read":
            self.cache_read += n
        else:
            self.cache_write += n
            self.cache_write_1h += c.cw1h
        usd = s.usd or 0.0
        self.usd += usd
        w = (usd, n)
        h = self.harnesses.get(c.harness, (0.0, 0))
        self.harnesses[c.harness] = (h[0] + w[0], h[1] + w[1])
        m = self.models.get(c.model or "?", (0.0, 0))
        self.models[c.model or "?"] = (m[0] + w[0], m[1] + w[1])

    def merge(self, other):
        for k in ("input", "output", "reasoning", "cache_write", "cache_write_1h", "cache_read", "usd", "calls", "unpriced_calls"):
            setattr(self, k, getattr(self, k) + getattr(other, k))
        for mine, theirs in ((self.harnesses, other.harnesses), (self.models, other.models)):
            for k, (u, n) in theirs.items():
                a = mine.get(k, (0.0, 0))
                mine[k] = (a[0] + u, a[1] + n)
        for t in (other.first, other.last):
            if t is not None:
                self.first = t if self.first is None else min(self.first, t)
                self.last = t if self.last is None else max(self.last, t)

    @staticmethod
    def _ranked(d):
        return [k for k, _ in sorted(d.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))]

    def harness_list(self):
        return self._ranked(self.harnesses)

    def model_list(self):
        return self._ranked(self.models)

    def to_json(self):
        return {"input_tokens": self.input, "output_tokens": self.output, "reasoning_tokens": self.reasoning,
                "cache_write_tokens": self.cache_write, "cache_write_1h_tokens": self.cache_write_1h,
                "cache_read_tokens": self.cache_read, "total_tokens": self.tokens,
                "usd": round(self.usd, 6), "calls": self.calls, "unpriced_calls": self.unpriced_calls,
                "harnesses": self.harness_list(), "models": self.model_list()}


class Slice(object):
    __slots__ = ("call", "cause", "detail", "cls", "tokens", "usd")

    def __init__(self, call, cause, detail, cls, tokens, usd):
        self.call = call
        self.cause = cause
        self.detail = detail
        self.cls = cls
        self.tokens = tokens
        self.usd = usd


def call_slices(c, write_cause):
    """The four token-class slices of one call. $ per slice comes from the
    call's own priced cost, so it matches the Breakdown's parts exactly."""
    cost = c.cost
    wcause, wdetail = write_cause
    return (Slice(c, "uncached_input", None, "input", c.input, cost[0] if cost else None),
            Slice(c, "output", c.effort or "unknown", "output", c.output, cost[1] if cost else None),
            Slice(c, "context_reread", None, "cache_read", c.cache_read, cost[2] if cost else None),
            Slice(c, wcause, wdetail, "cache_write", c.cw5 + c.cw1h, (cost[3] + cost[4]) if cost else None))


class Scope(object):
    """In-window calls after the --project filter, cut into slices, and the
    key and label functions for each --by dimension."""

    def __init__(self, breakdown, prices, projects=None):
        self.b = breakdown
        self.prices = prices
        self.home = breakdown.origins.home
        self._project = {}
        want = set(p.lower() for p in projects) if projects else None
        self.calls = [c for c in breakdown.calls if want is None or self.project(c).lower() in want]
        self.slices = []
        for c in self.calls:
            self.slices.extend(call_slices(c, breakdown.write_cause.get(id(c), ("unattributed", None))))

    def project(self, c):
        """Repository or folder of the call's working directory; an Orca bot
        home counts as the bot's name."""
        key = (c.cwd, c.origin)
        p = self._project.get(key)
        if p is None:
            p = project_of(tilde(c.cwd, self.home)) if c.cwd else None
            if not p and c.origin and c.origin[0] == "orca/bot":
                p = c.origin[1]
            p = self._project[key] = p or NO_PROJECT
        return p

    def key(self, dim, s):
        c = s.call
        if dim == "harness":
            return c.harness
        if dim == "model":
            return c.model or "?"
        if dim == "origin":
            return c.origin[0] if c.origin else "terminal"
        if dim == "project":
            return self.project(c)
        if dim == "cause":
            return s.cause
        raise ValueError(dim)

    def keyf(self, by):
        return lambda s: tuple(self.key(d, s) for d in by)

    def label(self, dim, k):
        if dim == "harness":
            return HARNESS_LABELS.get(k, k)
        if dim == "model":
            return self.prices.label(k) if self.prices else k
        if dim == "cause":
            return CAUSE_LABELS.get(k, k)
        return k

    def labels(self, by, key):
        return " · ".join(self.label(d, k) for d, k in zip(by, key))

    def total(self):
        a = Agg()
        for s in self.slices:
            a.add(s)
        return a


# ------------------------------------------------------------------ periods

def week_start(day):
    """Monday of the ISO week holding `day` ('YYYY-MM-DD')."""
    t = time.strptime(day, "%Y-%m-%d")
    noon = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 12, 0, 0, 0, 0, -1))
    return local_day(noon - t.tm_wday * 86400)


def period_key(period, c):
    if period == "daily":
        return local_day(c.ts)
    if period == "weekly":
        return week_start(local_day(c.ts))
    if period == "monthly":
        return local_day(c.ts)[:7]
    if period == "session":
        return (c.harness, c.session_id or c.file_key or "?")
    raise ValueError(period)


def group(scope, period, by=(), blockmap=None):
    """[(period key, Agg, [(by key, Agg) ranked by $])] in key order.
    period 'blocks' takes `blockmap` (id(call) -> block start)."""
    rows = {}
    kf = scope.keyf(by) if by else None
    for s in scope.slices:
        pk = blockmap[id(s.call)] if period == "blocks" else period_key(period, s.call)
        e = rows.get(pk)
        if e is None:
            e = rows[pk] = (Agg(), {})
        e[0].add(s)
        if kf:
            k = kf(s)
            sub = e[1].get(k)
            if sub is None:
                sub = e[1][k] = Agg()
            sub.add(s)
    out = []
    for pk, (agg, subs) in rows.items():
        ranked = sorted(subs.items(), key=lambda kv: (-kv[1].usd, -kv[1].tokens, kv[0]))
        out.append((pk, agg, ranked))
    if period == "session":
        out.sort(key=lambda r: (r[1].usd, r[1].tokens, r[1].last, r[0]))   # cheapest first, like prs
    else:
        out.sort(key=lambda r: r[0])
    return out


def blocks(calls, now, length=BLOCK_S):
    """5-hour windows, one sequence per harness (each
    provider has its own usage-limit window): a block starts at the hour (UTC)
    of its first call and ends 5 h later; a call more than 5 h after the block
    start, or after the previous call, starts a new block. Pass the look-back
    calls too, so a block that began before the report window keeps its start.
    Returns (id(call) -> (block start, harness), {(start, harness): (end, active)})."""
    out, info = {}, {}
    state = {}                      # harness -> (block start, last call ts)
    for c in sorted(calls, key=lambda c: (c.ts, c.seq)):
        start, last = state.get(c.harness, (None, None))
        if start is None or c.ts - start > length or c.ts - last > length:
            start = c.ts - (c.ts % 3600)
            info[(start, c.harness)] = (start + length, False)
        out[id(c)] = (start, c.harness)
        state[c.harness] = (start, c.ts)
    for h, (start, last) in state.items():
        if last <= now < start + length and now - last < length:
            info[(start, h)] = (start + length, True)
        elif last > now and last < start + length:
            # A call written while traces were being read can land a few seconds after
            # the wall-clock timestamp taken at startup; treat the block as active.
            info[(start, h)] = (start + length, True)
    return out, info


def blocks_anchored(calls, read_from, since, length=BLOCK_S):
    """True when, for every harness with calls in the window, the calls read
    before the window hold a gap of more than 5 h: the block chain restarts
    there, so the window's blocks are the same as with the whole history."""
    pts = {}
    for c in sorted(calls, key=lambda c: c.ts):
        p = pts.setdefault(c.harness, [read_from])
        if p[-1] is None:
            continue
        p.append(c.ts)
        if c.ts >= since:
            p.append(None)            # first in-window call reached
    for h, p in pts.items():
        if p[-1] is not None:
            continue                  # no call in the window
        ts = p[:-1]
        if not any(b - a > length for a, b in zip(ts, ts[1:])):
            return False
    return True


# ------------------------------------------------------------------ causes

def cause_rows(scope, by=("origin",)):
    """[(cause, Agg, [(by key, Agg)], {detail: usd})] ranked by $."""
    rows = dict((cid, (Agg(), {}, {})) for cid in CAUSE_IDS)
    kf = scope.keyf(by)
    for s in scope.slices:
        agg, subs, details = rows[s.cause]
        agg.add(s)
        k = kf(s)
        sub = subs.get(k)
        if sub is None:
            sub = subs[k] = Agg()
        sub.add(s)
        if s.detail is not None and s.usd:
            details[s.detail] = details.get(s.detail, 0.0) + s.usd
    out = []
    for cid in CAUSE_IDS:
        agg, subs, details = rows[cid]
        ranked = sorted(subs.items(), key=lambda kv: (-kv[1].usd, -kv[1].tokens, kv[0]))
        out.append((cid, agg, ranked, details))
    out.sort(key=lambda r: (-r[1].usd, -r[1].tokens, CAUSE_IDS.index(r[0])))
    return out


def events(scope, cause):
    """Number of calls whose cache write is this cause (starts, rebuilds, busts)."""
    return sum(1 for s in scope.slices if s.cause == cause and s.cls == "cache_write" and s.tokens)


def context_sizes(scope):
    return sorted(s.call.prompt_tokens for s in scope.slices if s.cls == "cache_read" and s.tokens)


# ------------------------------------------------------------------ compare

def compare_rows(before, after, by):
    """[(key, before Agg, after Agg)] for every key seen in either window,
    biggest $ change first."""
    def keyed(scope):
        out = {}
        kf = scope.keyf(by)
        for s in scope.slices:
            k = kf(s)
            a = out.get(k)
            if a is None:
                a = out[k] = Agg()
            a.add(s)
        return out

    kb, ka = keyed(before), keyed(after)
    rows = [(k, kb.get(k) or Agg(), ka.get(k) or Agg()) for k in set(kb) | set(ka)]
    rows.sort(key=lambda r: (-abs(r[2].usd - r[1].usd), r[0]))
    return rows


def per_active_hour(scope):
    hours = active_seconds(scope.calls) / 3600.0
    usd = sum(c.usd or 0.0 for c in scope.calls)
    return hours, (usd / hours if hours else None)
