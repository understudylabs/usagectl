"""Table, JSON and CSV output for every report.

Reports only read a Breakdown (attribution.py) through usage.Scope; they
never recompute $. Rules:
- never print prompt, reply or tool content (none reaches this module);
- strip control characters from every trace-derived string;
- 80 columns in pipes, the terminal's width on a terminal;
- minimal colour (bold, dim) only on an interactive terminal, off with
  NO_COLOR and in pipes.
"""
import csv
import io
import math
import os
import re
import statistics
import time
import unicodedata

from . import __version__, usage
from .attribution import CAUSE_LABELS, pr_label, ttl_label
from . import chart as charts
from . import tables as T
from .traces import HARNESS_LABELS, local_day

WIDTH = 80
MIN_WIDTH, MAX_WIDTH = 40, 250
UNIT = "api_equivalent_usd"
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


ASCII = dict((ord(a), b) for a, b in (("–", "-"), ("—", "-"), ("−", "-"), ("·", "*"), ("…", "..."), ("→", "->"),
                                        ("▲", "^"), ("▼", "v"), ("≈", "~"), ("×", "x")))


def ascii_safe(text, encoding):
    """Text for a stream that cannot encode it: common symbols spelled in
    ASCII, anything else replaced."""
    return text.translate(ASCII).encode(encoding or "ascii", "replace").decode(encoding or "ascii")


def clean(s):
    """Trace-derived string -> printable text: terminal escape sequences, other
    control characters and Unicode format characters (category Cf: bidi
    overrides and isolates, zero-width marks) removed, so a folder or branch
    name cannot reorder or hide what is printed next to it."""
    if s is None:
        return ""
    s = _CTRL.sub("", _ANSI.sub("", str(s)))
    if s.isascii():
        return s
    return "".join(c for c in s if unicodedata.category(c) != "Cf")


def plural(n, word, many=None):
    return "{:,} {}".format(n, word if n == 1 else (many or word + "s"))


class Style(object):
    """How text output looks: colour on or off, the width to fit, Unicode or ASCII."""

    def __init__(self, enabled, width=WIDTH, unicode=True, tty=False):
        self.enabled = enabled
        self.width = width
        self.unicode = unicode
        self.tty = tty

    @classmethod
    def for_stream(cls, stream, env=None, no_color=False):
        """Colour only on a terminal, without NO_COLOR, --no-color or TERM=dumb.
        Width: $COLUMNS, else the terminal's, else 80; ASCII when the stream's
        encoding is not UTF-8."""
        env = os.environ if env is None else env
        tty = hasattr(stream, "isatty") and stream.isatty()
        width = None
        try:
            width = int(env.get("COLUMNS") or 0) or None
        except ValueError:
            width = None
        if width is None and tty:
            try:
                width = os.get_terminal_size(stream.fileno()).columns
            except (OSError, AttributeError, ValueError, io.UnsupportedOperation):
                width = None
        width = max(MIN_WIDTH, min(width or WIDTH, MAX_WIDTH))
        enc = (getattr(stream, "encoding", None) or "utf-8").lower().replace("_", "-")
        color = bool(tty and not no_color and "NO_COLOR" not in env and env.get("TERM") != "dumb")
        return cls(color, width, enc in ("utf-8", "utf8"), tty)

    def _w(self, code, s):
        return "\x1b[%sm%s\x1b[0m" % (code, s) if self.enabled else s

    def bold(self, s):
        return self._w("1", s)

    def dim(self, s):
        return self._w("2", s)


# ------------------------------------------------------------------ formatting

def money(x, decimals=2):
    if x is None:
        return "n/a"
    return "{:,.{d}f}".format(x, d=decimals)


def dollars(x, decimals=2):
    return "$" + money(x, decimals)


def pct(x):
    return "%d%%" % round(100 * x)


def signed_pct(x):
    if x is None:
        return "new"
    if not round(100 * x):
        return "0%"
    return ("−" if x < 0 else "+") + pct(abs(x))


def signed_money(x):
    if abs(x) < 0.005:
        return "0.00"
    return ("−" if x < 0 else "+") + money(abs(x))


def tok(n):
    """Token count in 7 characters at most: 950, 12.3k, 512k, 4.21M, 1.23B."""
    n = int(n)
    if n < 1000:
        return str(n)
    if n < 10000:
        return "%.1fk" % (n / 1e3)
    if n < 999500:
        return "%dk" % round(n / 1e3)
    if n < 9.995e6:
        return "%.2fM" % (n / 1e6)
    if n < 99.95e6:
        return "%.1fM" % (n / 1e6)
    if n < 999.5e6:
        return "%dM" % round(n / 1e6)
    return "%.2fB" % (n / 1e9)


def harness_short(h):
    """'Claude', 'Codex', 'Gemini', ...: the first word of the harness name."""
    return HARNESS_LABELS.get(h, h).split()[0]


def span_label(since, until):
    a = time.localtime(since)
    b = time.localtime(until - 1)
    if a[:3] == b[:3]:
        return "%s %d" % (time.strftime("%b", a), a.tm_mday)
    if a.tm_year == b.tm_year and a.tm_mon == b.tm_mon:
        return "%s %d – %d" % (time.strftime("%b", a), a.tm_mday, b.tm_mday)
    return "%s %d – %s %d" % (time.strftime("%b", a), a.tm_mday, time.strftime("%b", b), b.tm_mday)


def fit(s, width=WIDTH):
    return s if len(s) <= width else s[:max(0, width - 1)] + "…"


def join_fit(items, width, sep=" · "):
    out = ""
    for it in items:
        cand = it if not out else out + sep + it
        if len(cand) > width:
            break
        out = cand
    return out


def tz_name():
    return os.environ.get("TZ") or time.strftime("%Z")


def window_json(since, until):
    return {"from": local_day(since), "to": local_day(until - 1), "tz": tz_name()}


def iso_local(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(ts)) if ts is not None else None


def title_line(left, right, width=WIDTH):
    return left + " " * max(1, width - len(left) - len(right)) + right


def quality_lines(b, width=WIDTH, verbose=False):
    q = b.loaded.quality
    lines = []
    if verbose:
        data = [plural(sum(q.files_read.values()), "file"),
                "%s lines skipped" % "{:,}".format(q.lines_skipped)]
        if q.files_unreadable:
            data.append("%d files unreadable" % q.files_unreadable)
        if q.zst_read:
            data.append("%d compressed logs read via %s" % (q.zst_read, "zstd" if q.zst_reader == "zstd command" else "Python zstd"))
        if q.zst_skipped:
            data.append("%d compressed logs skipped" % q.zst_skipped)
        if q.synthetic_ignored:
            data.append("%d synthetic records ignored" % q.synthetic_ignored)
        lines.extend(_wrap("Data: " + " · ".join(data), width))
    pr = ["Prices: list prices of %s" % (q.price_date or "?")]
    if q.unpriced:
        models = ", ".join(clean(m) for m in sorted(q.unpriced))
        pr.append("%s unpriced (%s)" % (plural(sum(q.unpriced.values()), "call"), models))
    lines.extend(_wrap(" · ".join(pr), width))
    if verbose:
        for name, p in sorted(q.priced_as.items()):
            if p.get("assumption"):
                lines.extend(_wrap("Assumed: %s priced as %s (%s): %s" % (
                    clean(name), clean(p["label"]), plural(p["calls"], "call"), clean(p["assumption"])), width))
        if q.missing:
            items = ["%s %s" % (clean(k), "{:,}".format(v)) for k, v in sorted(q.missing.items(), key=lambda kv: -kv[1])]
            lines.extend(_wrap("Calls missing a field: " + " · ".join(items), width))
        if q.records_skipped:
            items = ["no %s %s" % (clean(k), "{:,}".format(v)) for k, v in sorted(q.records_skipped.items(), key=lambda kv: -kv[1])]
            lines.extend(_wrap("Records skipped: " + " · ".join(items), width))
    unattr = b.by_cause().get("unattributed", 0.0)
    if abs(unattr) >= 0.005:
        lines.append("Unattributed: $%s" % money(unattr))
    if verbose:
        for n in q.notes:
            lines.extend(_wrap(clean(n), width))
    note = b.origins.footer_note
    if note:
        lines.extend(_wrap(note, width))
    if q.skipped_share > 0.05:
        lines.extend(_wrap("Warning: %s of lines could not be read; results may be wrong." % pct(q.skipped_share), width))
    return lines


def to_csv(header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow([clean(x) if isinstance(x, str) else x for x in r])
    return buf.getvalue().rstrip("\n")


def _meta(scope, schema, extra=None):
    b = scope.b
    out = {"schema": schema, "version": __version__, "window": window_json(b.loaded.since, b.loaded.until),
           "unit": UNIT}
    out.update(extra or {})
    return out


def _tail(scope):
    return {"quality": quality_json(scope.b.loaded.quality), "orca_db": scope.b.origins.orca_status}


def _by_json(scope, by, key):
    return dict((d, clean(k)) for d, k in zip(by, key))


def quality_json(q):
    """The data-quality block, trace-derived names (model ids, reasons) cleaned."""
    d = q.to_json()
    for k in ("unpriced_models", "calls_missing", "records_skipped"):
        d[k] = dict((clean(n), v) for n, v in d[k].items())
    d["priced_as"] = dict((clean(n), dict(v, label=clean(v.get("label")))) for n, v in d["priced_as"].items())
    d["notes"] = [clean(n) for n in d["notes"]]
    return d


def agg_json(agg):
    """Agg as JSON, trace-derived names cleaned."""
    d = agg.to_json()
    d["harnesses"] = [clean(h) for h in d["harnesses"]]
    d["models"] = [clean(m) for m in d["models"]]
    return d


def _models_text(scope, agg):
    return ", ".join(clean(scope.label("model", m)) for m in agg.model_list())


# ------------------------------------------------------------------ token tables

FULL = (("Input", "input"), ("Output", "output"), ("Cache w", "cache_write"), ("Cache r", "cache_read"),
        ("Total", "tokens"))
COMPACT_HIDES = ("cache_write", "cache_read", "tokens")


def _usd_cell(agg):
    """$ of the priced calls; 'n/a' when every call is of an unpriced model."""
    if agg.calls and agg.unpriced_calls == agg.calls:
        return "n/a"
    return money(agg.usd)


def sub_label(label, style):
    """A breakdown row's label, drawn as a branch of the row above."""
    return ("  └─ " if style.unicode else "  - ") + label


def token_table(rows, total, style, label_head, compact=False, trailing_head="Models", sparks=None):
    """rows: [(label, Agg, trailing text, [(child label, Agg)])]; sparks: one
    list of values per row (a sparkline column), or None. A $ bar follows the
    $ column; the trailing column (models) is shortened first when narrow."""
    cols = [T.Col(label_head, "left", shrink=T.LABEL, min_width=20)]
    cols += [T.Col(h, drop=T.DETAIL if attr in COMPACT_HIDES else T.KEEP) for h, attr in FULL]
    cols += [T.Col("$"), T.Col("", "left", drop=T.BARS)]
    if sparks is not None:
        cols.append(T.Col("Days", "left", drop=T.SPARKS))
    cols.append(T.Col(trailing_head, "left", drop=T.OPTIONAL, shrink=T.ELASTIC, min_width=8))
    top = max([a.usd for _, a, _, _ in rows] + [0.0])
    spark_top = max([v for vals in sparks or () for v in vals] + [0.0])

    def cells(label, agg, bar_style=None):
        out = [label] + [tok(getattr(agg, attr)) for _, attr in FULL] + [_usd_cell(agg)]
        out.append(T.bar(agg.usd / top if top else 0, style) if bar_style is not False else "")
        return out

    trows = []
    for n, (label, agg, trailing, children) in enumerate(rows):
        c = cells(label, agg)
        if sparks is not None:
            c.append(T.spark(sparks[n], style, top=spark_top))
        trows.append(T.Row(c + [trailing or ""]))
        for clabel, cagg in children:
            c = cells(sub_label(clabel, style), cagg)
            if sparks is not None:
                c.append("")
            trows.append(T.Row(c + [""], "sub"))
    c = cells("Total", total, bar_style=False)
    if sparks is not None:
        c.append("")
    trows.append(T.Row(c + [""], "total"))
    return T.render(style, cols, trows, compact=compact)


def day_usd(scope):
    """{local day: $} over the scope's priced slices."""
    out = {}
    for s in scope.slices:
        if s.usd:
            d = local_day(s.call.ts)
            out[d] = out.get(d, 0.0) + s.usd
    return out


def _days_of(period, key):
    """The local days of a weekly or monthly row key, in order."""
    lo, hi = _period_bounds(period, key)
    days, t = [], lo
    while t < hi:
        days.append(local_day(t))
        y, m, d = [int(x) for x in days[-1].split("-")]
        t = time.mktime((y, m, d + 1, 0, 0, 0, 0, 0, -1))
    return days


# ------------------------------------------------------------------ period reports

PERIOD_HEAD = {"daily": "Date", "weekly": "Week of", "monthly": "Month", "session": "Session", "blocks": "Block (5 h)"}


def _session_info(scope):
    """(harness, session) -> (project, origin, name to show) of its first call in scope.
    The name is the project, else what the origin names (an automation), else the origin."""
    info = {}
    for c in scope.calls:
        k = usage.period_key("session", c)
        if k not in info:
            origin = c.origin or ("terminal", None)
            project = scope.project(c)
            name = project if project != usage.NO_PROJECT else (origin[1] or origin[0])
            info[k] = (project, origin[0], name)
    return info


def _short_sid(sid, peers):
    if not sid:
        return ""
    if len(sid) <= 6:
        return sid
    # Use the leading 6 chars when they are unique among peers (UUIDs),
    # otherwise the trailing 6 chars (handles prefixed ids like sess-000123).
    if len(set(p[:6] for p in peers)) == len(peers):
        return sid[:6]
    return sid[-6:]


def session_labels(rows, info):
    """{session key: 'Dec 04 name'}, a duplicate (date, name) told apart by a
    short session-id suffix."""
    base = {}
    peers = {}
    for key, agg, _ in rows:
        b = base[key] = "%s %s" % (time.strftime("%b %d", time.localtime(agg.last)), clean(info[key][2]))
        peers.setdefault(b, []).append(clean(key[1]).strip())
    out = {}
    for key, _, _ in rows:
        b = base[key]
        if len(peers[b]) > 1:
            short = _short_sid(clean(key[1]).strip(), peers[b])
            out[key] = "%s (%s)" % (b, short) if short else b
        else:
            out[key] = b
    return out


def period_data(scope, period, by=(), order="asc", now=None):
    blockmap = binfo = None
    if period == "blocks":
        # Every loaded call of each harness, look-back included and --project ignored:
        # a usage-limit window is the account's, whatever project the calls ran in.
        blockmap, binfo = usage.blocks(scope.b.loaded.calls, now if now is not None else time.time())
    rows = usage.group(scope, period, by, blockmap)
    if order == "desc":
        rows.reverse()
    return rows, binfo


def _block_label(key, binfo, now):
    start = key[0]
    end, active = binfo[key]
    label = time.strftime("%b %d %H:%M", time.localtime(start))
    if active:
        left = max(0, int(end - now) // 60)
        label += " (%dh%02d left)" % (left // 60, left % 60)
    return label


SESSION_TOP = 20


def _period_bounds(period, key):
    """[start, end) in epoch seconds of a daily, weekly or monthly row key."""
    if period == "monthly":
        y, m = int(key[:4]), int(key[5:7])
        return (time.mktime((y, m, 1, 0, 0, 0, 0, 0, -1)), time.mktime((y, m + 1, 1, 0, 0, 0, 0, 0, -1)))
    y, m, d = [int(x) for x in key.split("-")]
    n = 7 if period == "weekly" else 1
    return time.mktime((y, m, d, 0, 0, 0, 0, 0, -1)), time.mktime((y, m, d + n, 0, 0, 0, 0, 0, -1))


def shown_span(period, rows, since, until):
    """The dates the rows of a daily, weekly or monthly table cover, within
    the window: the header names what is shown, not periods with no calls."""
    if period not in ("daily", "weekly", "monthly") or not rows:
        return since, until
    keys = [r[0] for r in rows]
    return max(since, _period_bounds(period, min(keys))[0]), min(until, _period_bounds(period, max(keys))[1])


def daily_chart(scope, rows, style):
    """The line chart of $ per day shown above the daily table: on a terminal,
    with 3 days or more, when it fits; [] otherwise."""
    if not (style.tty and style.unicode) or not rows:
        return []
    lo, hi = shown_span("daily", rows, scope.b.loaded.since, scope.b.loaded.until)
    days, t = [], lo
    while t < hi:
        days.append(local_day(t))
        y, m, d = [int(x) for x in days[-1].split("-")]
        t = time.mktime((y, m, d + 1, 0, 0, 0, 0, 0, -1))
    per_day = day_usd(scope)
    color = (lambda s: T.ansi(T.colored(s, T.BAR, style), style)) if style.enabled else None
    lines = charts.render(days, [per_day.get(d, 0.0) for d in days], style.width, color=color, dim=style.dim)
    return [""] + lines + [""] if lines else []


def period_text(scope, period, by, style, rows, binfo, compact=False, now=None, show_all=False, order="asc",
                chart=True, verbose=False):
    b = scope.b
    harnesses = sorted(set(s.call.harness for s in scope.slices))
    right = "%s · %s · %s" % (span_label(*shown_span(period, rows, b.loaded.since, b.loaded.until)),
                              plural(len(harnesses), "harness", "harnesses"), tz_name())
    lines = [title_line("usagectl " + period, right, style.width)]
    if period == "daily" and chart and not compact:
        lines.extend(daily_chart(scope, rows, style))
    info = _session_info(scope) if period == "session" else None
    rest = []
    if period == "session" and not show_all and len(rows) > SESSION_TOP:
        # the most expensive SESSION_TOP, in the order asked
        if order == "asc":
            rows, rest = rows[-SESSION_TOP:], rows[:-SESSION_TOP]
        else:
            rows, rest = rows[:SESSION_TOP], rows[SESSION_TOP:]
    trows = []
    slabels = session_labels(rows, info) if period == "session" else None
    for key, agg, children in rows:
        if period == "session":
            label = slabels[key]
            trailing = harness_short(key[0])
        elif period == "blocks":
            label = _block_label(key, binfo, now)
            trailing = "%s: %s" % (harness_short(key[1]), _models_text(scope, agg))
        else:
            label, trailing = key, _models_text(scope, agg)
        kids = [(clean(scope.labels(by, k)), a) for k, a in children]
        trows.append((label, agg, trailing, kids))
    sparks = None
    if period in ("weekly", "monthly"):
        per_day = day_usd(scope)
        sparks = [[per_day.get(d, 0.0) for d in _days_of(period, key)] for key, _, _ in rows]
    lines.extend(token_table(trows, scope.total(), style, PERIOD_HEAD[period], compact=compact,
                             trailing_head={"session": "Harness", "blocks": "Harness: models"}.get(period, "Models"),
                             sparks=sparks))
    if rest:   # the Total row counts every session
        more = "… %d more sessions ($%s) · --all lists every session" % (len(rest), money(sum(a.usd for _, a, _ in rest)))
        lines.append(style.dim(fit(more, style.width)))
    hint = "Tokens: k = thousand, M = million, B = billion · $ = API-equivalent list prices"
    for part in _wrap(hint, style.width):
        lines.append(style.dim(part))
    for q in quality_lines(b, width=style.width, verbose=verbose):
        lines.append(style.dim(q))
    return "\n".join(lines)


def _period_fields(scope, period, key, agg, binfo, info):
    if period == "session":
        project, origin, _ = info[key]
        return {"session_id": clean(key[1]), "harness": key[0], "project": clean(project), "origin": origin,
                "first": iso_local(agg.first), "last": iso_local(agg.last)}
    if period == "blocks":
        end, active = binfo[key]
        return {"start": iso_local(key[0]), "end": iso_local(end), "harness": key[1], "last": iso_local(agg.last),
                "active": active}
    return {{"daily": "date", "weekly": "week_start", "monthly": "month"}[period]: key}


def period_json(scope, period, by, rows, binfo, order):
    info = _session_info(scope) if period == "session" else None
    out_rows = []
    for key, agg, children in rows:
        r = _period_fields(scope, period, key, agg, binfo, info)
        r.update(agg_json(agg))
        if by:
            r["breakdown"] = [dict(_by_json(scope, by, k), **agg_json(a)) for k, a in children]
        out_rows.append(r)
    out = _meta(scope, "usagectl.%s/2" % period, {"by": list(by), "order": order})
    out["rows"] = out_rows
    out["totals"] = agg_json(scope.total())
    out.update(_tail(scope))
    return out


TOKEN_CSV = ("input_tokens", "output_tokens", "cache_write_tokens", "cache_read_tokens", "total_tokens", "usd", "calls")


def _agg_csv(agg):
    return [agg.input, agg.output, agg.cache_write, agg.cache_read, agg.tokens, round(agg.usd, 6), agg.calls]


PERIOD_COLUMNS = {"daily": ("date",), "weekly": ("week_start",), "monthly": ("month",),
                  "session": ("session_id", "harness", "project", "origin", "first", "last"),
                  "blocks": ("start", "end", "harness", "last", "active")}


def period_csv(scope, period, by, rows, binfo):
    info = _session_info(scope) if period == "session" else None
    head = list(PERIOD_COLUMNS[period]) + list(by) + list(TOKEN_CSV) + ([] if by else ["models"])
    out = []
    for key, agg, children in rows:
        f = _period_fields(scope, period, key, agg, binfo, info)
        if by:
            for k, a in children:
                out.append(list(f.values()) + [clean(x) for x in k] + _agg_csv(a))
        else:
            out.append(list(f.values()) + _agg_csv(agg) + [";".join(clean(m) for m in agg.model_list())])
    return to_csv(head, out)


# ------------------------------------------------------------------ causes

def _stats(scope, cid, details):
    out = {}
    if cid == "context_reread":
        sizes = usage.context_sizes(scope)
        if sizes:
            out["median_context_tokens"] = int(statistics.median(sizes))
            out["p90_context_tokens"] = sizes[min(len(sizes) - 1, int(0.9 * len(sizes)))]
    if cid in ("session_start", "idle_rebuild", "cache_bust"):
        out["events"] = usage.events(scope, cid)
    return out


def _stat_line(cid, stats, details):
    if cid == "context_reread" and "median_context_tokens" in stats:
        return "Median %s tokens per call" % tok(stats["median_context_tokens"])
    if cid in ("idle_rebuild", "session_start", "cache_bust") and stats.get("events"):
        noun = {"idle_rebuild": "rebuild", "session_start": "start", "cache_bust": "bust"}[cid]
        extra = ""
        if cid == "idle_rebuild":
            ttl = max(details, key=lambda k: details[k]) if details else "1h"
            extra = " after >%s idle" % ttl_label(ttl)
        if cid == "cache_bust" and details:
            extra = " (mostly %s)" % max(details, key=lambda k: details[k])
        return plural(stats["events"], noun) + extra
    if cid == "output" and details:
        tot = sum(details.values())
        items = sorted(details.items(), key=lambda kv: -kv[1])[:2]
        return "Effort " + ", ".join("%s %s" % (clean(k), pct(v / tot)) for k, v in items)
    return None


def _names(scope, cid):
    """Per origin: the projects, bots or automations that spent on this cause."""
    out = {}
    for s in scope.slices:
        if s.cause != cid or not s.usd or not s.call.origin or not s.call.origin[1]:
            continue
        o, name = s.call.origin
        d = out.setdefault(o, {})
        d[name] = d.get(name, 0.0) + s.usd
    return out


def causes_data(scope, by=("origin",)):
    total = scope.total()
    out = []
    for cid, agg, split, details in usage.cause_rows(scope, by):
        if cid == "unattributed" and not agg.usd:
            continue
        stats = _stats(scope, cid, details)
        names = _names(scope, cid) if tuple(by) == ("origin",) else {}
        rows = []
        for k, a in split:
            r = dict(_by_json(scope, by, k), usd=a.usd, share=(a.usd / agg.usd if agg.usd else 0.0))
            if names:
                ranked = sorted(names.get(k[0], {}).items(), key=lambda kv: (-kv[1], kv[0]))[:5]
                r["names"] = [{"name": clean(n), "usd": v} for n, v in ranked]
            rows.append((k, a, r))
        out.append({"id": cid, "label": CAUSE_LABELS[cid], "agg": agg,
                    "share": agg.usd / total.usd if total.usd else 0.0,
                    "details": details, "stats": stats, "split": rows})
    return total, out


def _harness_line(harnesses, usd, width):
    """'Claude Code $8.05 · Codex $0.16 ...', costliest first; when that does
    not fit, the ones that do, then '+N more'."""
    items = ["%s %s" % (HARNESS_LABELS.get(h, h), dollars(usd.get(h, 0.0))) for h in harnesses]
    for n in range(len(items), 0, -1):
        rest = len(items) - n
        line = " · ".join(items[:n]) + (" · +%d more" % rest if rest else "")
        if len(line) <= width:
            return line
    return fit(items[0], width)


def causes_text(scope, by, style, compact=False, verbose=False):
    b = scope.b
    total, causes = causes_data(scope, by)
    harnesses = total.harness_list()
    right = "%s · %s · %s" % (span_label(b.loaded.since, b.loaded.until),
                              plural(len(harnesses), "harness", "harnesses"), tz_name())
    w = style.width
    lines = [title_line("usagectl causes", right, w)]
    lines.append(style.bold("%s API-equivalent" % dollars(total.usd)) + " · %s tokens" % tok(total.tokens) +
                 " · a proxy for plan quota (/usage)")
    lines.append(_harness_line(harnesses, dict((h, v[0]) for h, v in total.harnesses.items()), w))
    lines.append("")
    cols = [T.Col("Where the $ comes from", "left", shrink=T.LABEL, min_width=24), T.Col("Tokens"), T.Col("$"),
            T.Col("Share"), T.Col("", "left", drop=T.BARS)]
    shown = [c for c in causes if c["agg"].usd or c["agg"].tokens]
    top = max([c["share"] for c in shown] + [0.0])
    rows = [T.Row([c["label"], tok(c["agg"].tokens), money(c["agg"].usd), pct(c["share"]),
                   T.bar(c["share"] / top if top else 0, style)]) for c in shown]
    rows.append(T.Row(["Total", tok(total.tokens), money(total.usd), "100%", ""], "total"))
    room = T.room(style, cols, rows, 0, compact)
    for row, c in zip(rows, shown):
        if compact:
            continue
        details = []
        items = []
        stat = _stat_line(c["id"], c["stats"], c["details"])
        if stat:
            items.append(stat)
        for k, a, r in c["split"][:4]:
            if c["agg"].usd and r["share"] >= 0.01:
                items.append("%s %s" % (clean(scope.labels(by, k)), pct(r["share"])))
        if items and join_fit(items, room - 2):
            details.append("  " + join_fit(items, room - 2))
        top_split = c["split"][0][2] if c["split"] else None
        if top_split and top_split.get("names"):
            prefix = "%s: " % top_split["origin"]
            names = ["%s %s" % (n["name"], money(n["usd"])) for n in top_split["names"][:4]]
            if join_fit(names, room - 2 - len(prefix)):
                details.append("  " + prefix + join_fit(names, room - 2 - len(prefix)))
        if details:
            cell = T.Text(c["label"])
            cell.append("\n" + "\n".join(details), style="dim" if style.enabled else None)
            row.cells[0] = cell
    lines.extend(T.render(style, cols, rows, compact=compact))
    split = "+".join(by)
    lines.append(style.dim(fit("Each $ lands in exactly one cause · split by %s (--by) · --json" % split, w)))
    for q in quality_lines(b, width=w, verbose=verbose):
        lines.append(style.dim(q))
    return "\n".join(lines)


def causes_json(scope, by):
    total, causes = causes_data(scope, by)
    groups = {}
    for dim in ("harness", "origin", "model"):
        g = {}
        for s in scope.slices:
            k = scope.key(dim, s)
            g[k] = g.get(k, 0.0) + (s.usd or 0.0)
        groups["by_" + dim] = dict((clean(k), round(v, 6)) for k, v in sorted(g.items(), key=lambda kv: -kv[1]))
    out = _meta(scope, "usagectl.causes/2", {"by": list(by)})
    out["total_usd"] = round(total.usd, 6)
    out["totals"] = agg_json(total)
    out.update(groups)
    out["causes"] = []
    for c in causes:
        split = []
        for k, a, r in c["split"]:
            r = dict(r, usd=round(r["usd"], 6), share=round(r["share"], 6))
            if "names" in r:
                r["names"] = [dict(n, usd=round(n["usd"], 6)) for n in r["names"]]
            split.append(r)
        out["causes"].append({"id": c["id"], "label": c["label"], "usd": round(c["agg"].usd, 6),
                              "share": round(c["share"], 6), "tokens": c["agg"].tokens,
                              "details": dict((clean(k), round(v, 6)) for k, v in
                                              sorted(c["details"].items(), key=lambda kv: -kv[1])),
                              "stats": c["stats"], "breakdown": split})
    out["calls"] = total.calls
    out.update(_tail(scope))
    return out


def causes_csv(scope, by):
    _, causes = causes_data(scope, by)
    rows = []
    for c in causes:
        for k, a, r in c["split"]:
            rows.append([c["id"]] + [clean(x) for x in k] + _agg_csv(a) + [round(r["share"], 6)])
    return to_csv(["cause"] + list(by) + list(TOKEN_CSV) + ["share_of_cause"], rows)


# ------------------------------------------------------------------ compare

def compare_data(before, after, by):
    rows = usage.compare_rows(before, after, by)
    hb, rb = usage.per_active_hour(before)
    ha, ra = usage.per_active_hour(after)
    return rows, (hb, rb), (ha, ra)


def _change(bv, av):
    """Relative change; 0 when both are 0, None (shown 'new') when only before is 0."""
    if not bv:
        return 0.0 if not av else None
    return (av - bv) / bv


def _arrow(d, style):
    if abs(d) < 0.005:
        return ""
    return ("▲ " if d > 0 else "▼ ") if style.unicode else ("^ " if d > 0 else "v ")


def _delta(d, text, style):
    """A change: red when spend went up, green when it went down."""
    if abs(d) < 0.005:
        return text
    return T.colored(text, T.UP if d > 0 else T.DOWN, style)


def compare_text(before, after, by, style, compact=False, verbose=False):
    rows, (hb, rb), (ha, ra) = compare_data(before, after, by)
    w = style.width
    lb, la = before.b.loaded, after.b.loaded
    days = int(round((lb.until - lb.since) / 86400.0))
    right = "before %s · after %s · %s" % (span_label(lb.since, lb.until), span_label(la.since, la.until),
                                           plural(days, "day"))
    lines = [title_line("usagectl compare", right, w)]
    head = " + ".join(d.capitalize() for d in by)
    cols = [T.Col(head, "left", shrink=T.LABEL, min_width=20), T.Col("before $"), T.Col("after $"), T.Col("change $", drop=T.DETAIL),
            T.Col("change")]

    def row(label, bv, av, kind="row"):
        if bv is None or av is None:
            return T.Row([label, "n/a" if bv is None else money(bv), "n/a" if av is None else money(av), "n/a", "n/a"],
                         kind)
        return T.Row([label, money(bv), money(av), _delta(av - bv, signed_money(av - bv), style),
                      _delta(av - bv, _arrow(av - bv, style) + signed_pct(_change(bv, av)), style)], kind)

    trows = [row(clean(before.labels(by, k)), a.usd, b.usd) for k, a, b in rows]
    tb, ta = before.total(), after.total()
    trows.append(row("Total", tb.usd, ta.usd, "total"))
    trows.append(row("$ per active hour", rb, ra, "plain"))
    lines.extend(T.render(style, cols, trows, compact=compact))
    lines.append(style.dim(fit("Active hours: %.1f before, %.1f after (time with calls under 5 min apart)"
                               % (hb, ha), w)))
    lines.append(style.dim(fit("Biggest change first · --by harness|model|origin|project|cause · --json", w)))
    if verbose:
        for q in quality_lines(after.b, width=w, verbose=True):
            lines.append(style.dim(q))
    return "\n".join(lines)


def compare_json(before, after, by):
    rows, (hb, rb), (ha, ra) = compare_data(before, after, by)

    def win(scope, h, r):
        return dict(window_json(scope.b.loaded.since, scope.b.loaded.until), usd=round(scope.total().usd, 6),
                    active_hours=round(h, 4), usd_per_active_hour=None if r is None else round(r, 6))

    out = {"schema": "usagectl.compare/2", "version": __version__, "unit": UNIT, "by": list(by),
           "before": win(before, hb, rb), "after": win(after, ha, ra), "rows": []}
    for k, a, b in rows:
        ch = _change(a.usd, b.usd)
        out["rows"].append(dict(_by_json(before, by, k), before_usd=round(a.usd, 6), after_usd=round(b.usd, 6),
                                change_usd=round(b.usd - a.usd, 6), change=None if ch is None else round(ch, 6),
                                before_tokens=a.tokens, after_tokens=b.tokens))
    ch = _change(rb, ra) if (rb and ra is not None) else None
    out["usd_per_active_hour"] = {"before": None if rb is None else round(rb, 6),
                                  "after": None if ra is None else round(ra, 6),
                                  "change": None if ch is None else round(ch, 6)}
    out["quality"] = {"before": quality_json(before.b.loaded.quality), "after": quality_json(after.b.loaded.quality)}
    return out


def compare_csv(before, after, by):
    rows, _, _ = compare_data(before, after, by)
    out = []
    for k, a, b in rows:
        ch = _change(a.usd, b.usd)
        out.append([clean(x) for x in k] + [round(a.usd, 6), round(b.usd, 6), round(b.usd - a.usd, 6),
                                             "" if ch is None else round(ch, 6), a.tokens, b.tokens])
    return to_csv(list(by) + ["before_usd", "after_usd", "change_usd", "change", "before_tokens", "after_tokens"],
                  out)


# ------------------------------------------------------------------ prs

def _pr_name(key):
    if hasattr(key, "prs"):
        return " / ".join("%s#%d" % (clean(r), n) for r, n in key.prs) + " (ambiguous)"
    return "%s#%d" % (clean(key[0]), key[1])


def _fit_pr_name(key, width, unicode=True):
    """Shorten a PR label to `width` while keeping `#<number>` intact."""
    full = _pr_name(key)
    if len(full) <= width:
        return full
    ell = "…" if unicode else "..."
    if hasattr(key, "prs"):
        parts = ["%s#%d" % (clean(r), n) for r, n in key.prs]
        joined = " / ".join(parts)
        if len(joined) <= width:
            return joined
        repos = set(clean(r) for r, _ in key.prs)
        nums = [n for _, n in key.prs]
        if len(repos) == 1:
            # Same repo: `repo#1 / #2` (or truncated repo + `#1 / #2`)
            repo = clean(key.prs[0][0])
            num_tail = " / ".join("#%d" % n for n in nums)
            if len(repo) + len(num_tail) <= width:
                return repo + num_tail
            room = width - len(num_tail)
            if room > len(ell):
                return repo[:room - len(ell)] + ell + num_tail
            # Too many PRs to list all: keep first and last numbers
            short_tail = "#%d / %s#%d" % (nums[0], ell, nums[-1])
            if len(repo) + len(short_tail) <= width:
                return repo + short_tail
            room = width - len(short_tail)
            if room > len(ell):
                return repo[:room - len(ell)] + ell + short_tail
            return short_tail[:width]
        first_r, first_n = clean(key.prs[0][0]), key.prs[0][1]
        tail = "#%d / %s#%d" % (first_n, ell, key.prs[-1][1])
        room = width - len(tail)
        if room > len(ell):
            return first_r[:room - len(ell)] + ell + tail
        return ("#%d / #%d" % (first_n, key.prs[-1][1]))[:width]
    repo, num = clean(key[0]), key[1]
    suffix = "#%d" % num
    room = width - len(suffix)
    if room > len(ell):
        return repo[:room - len(ell)] + ell + suffix
    if len(suffix) <= width:
        return suffix
    return full[:max(0, width - len(ell))] + ell


def _pr_item(r):
    if hasattr(r.key, "prs"):
        item = {"repo": None, "number": None, "ambiguous": [{"repo": clean(x), "number": n} for x, n in r.key.prs]}
    else:
        item = {"repo": clean(r.key[0]), "number": r.key[1], "ambiguous": None}
    item.update({"usd": round(r.total, 6), "build_usd": round(r.build, 6), "coordination_usd": round(r.coordination, 6),
                 "sessions": len(r.sessions), "harnesses": sorted(r.harnesses),
                 "last_build": iso_local(r.last_build) if r.last_build is not None else None,
                 "last": iso_local(r.last) if r.last is not None else None})
    return item


def _pr_split(r):
    """[(--by key, build $, coordination $)], most expensive first."""
    return sorted(((k, v[0], v[1]) for k, v in r.split.items()), key=lambda x: (-(x[1] + x[2]), x[0]))


def prs_json(scope, rep, by=()):
    b = scope.b
    items = []
    for r in rep.rows:
        it = _pr_item(r)
        if by:
            it["breakdown"] = [dict(_by_json(scope, by, k), usd=round(bu + co, 6), build_usd=round(bu, 6),
                                    coordination_usd=round(co, 6)) for k, bu, co in _pr_split(r)]
        items.append(it)
    return {"schema": "usagectl.prs/2", "version": __version__,
            "window": window_json(b.loaded.since, b.loaded.until), "unit": UNIT, "by": list(by),
            "total_usd": round(rep.total, 6), "no_pr_usd": round(rep.no_pr, 6),
            "no_pr_sessions": len(rep.no_pr_sessions), "prs": items,
            "quality": quality_json(b.loaded.quality), "orca_db": b.origins.orca_status}


def prs_csv(rep, by=()):
    rows = []
    for r in rep.rows:
        it = _pr_item(r)
        if by:
            for k, bu, co in _pr_split(r):
                rows.append([_pr_name(r.key)] + [clean(x) for x in k] +
                            [round(bu + co, 6), round(bu, 6), round(co, 6)])
        else:
            rows.append([_pr_name(r.key), it["usd"], it["build_usd"], it["coordination_usd"], it["sessions"],
                         ";".join(it["harnesses"])])
    if by:
        return to_csv(["pr"] + list(by) + ["usd", "build_usd", "coordination_usd"], rows)
    return to_csv(["pr", "usd", "build_usd", "coordination_usd", "sessions", "harnesses"], rows)


def prs_text(scope, rep, style, limit=20, compact=False, by=(), verbose=False):
    b = scope.b
    w = style.width
    right = "%s · %s" % (span_label(b.loaded.since, b.loaded.until), tz_name())
    lines = [title_line("usagectl prs", right, w)]
    cols = [T.Col("PR", "left", shrink=T.LABEL, min_width=16), T.Col("$"), T.Col("build $"), T.Col("coord $"),
            T.Col("Sessions", drop=T.DETAIL), T.Col("build/coord", "left", drop=T.BARS),
            T.Col("Harnesses", "left", drop=T.DETAIL, shrink=T.ELASTIC, min_width=8)]
    trows = []
    pr_row_keys = []
    coord_only = 0
    for r in rep.rows[:limit]:
        if r.build == 0 and r.coordination > 0:
            coord_only += 1
        pr_row_keys.append((len(trows), r.key))
        trows.append(T.Row([_pr_name(r.key), money(r.total), money(r.build), money(r.coordination),
                            str(len(r.sessions)), T.split_bar(r.build, r.coordination, style),
                            ", ".join(harness_short(h) for h in sorted(r.harnesses))]))
        for k, bu, co in _pr_split(r) if by else ():
            trows.append(T.Row([sub_label(clean(scope.labels(by, k)), style), money(bu + co), money(bu), money(co),
                                "", T.split_bar(bu, co, style), ""], "sub"))
    if trows:
        idx, widths = T.layout(cols, trows, style.width, compact)
        pr_w = widths[0]
        for row_i, key in pr_row_keys:
            trows[row_i].cells[0] = _fit_pr_name(key, pr_w, unicode=style.unicode)
        lines.extend(T.render(style, cols, trows, compact=compact))
    if len(rep.rows) > limit:
        rest = rep.rows[limit:]
        lines.append(style.dim("… %d more PRs ($%s) · --limit N" % (len(rest), money(sum(r.total for r in rest)))))
    linked = sum(r.total for r in rep.rows)
    lines.append(style.bold("Linked to a PR: $%s of $%s" % (money(linked), money(rep.total))))
    coord_note = ""
    if coord_only:
        coord_note = " Rows with $0 build are coord-only (linked from a chat on main/another branch)."
    legend = ("Build: calls on the PR's branch. Coord: calls of a session that linked the PR from another branch"
              " (e.g. an orchestrator on main).%s No PR: $%s." % (coord_note, money(rep.no_pr)))
    for part in _wrap(legend, w):
        lines.append(style.dim(part))
    for q in quality_lines(b, width=w, verbose=verbose):
        lines.append(style.dim(q))
    return "\n".join(lines)


STATS_PERIODS = {"week": "weekly", "month": "monthly"}
HISTORY_NOTE = ("History goes back only as far as local logs: Claude Code deletes them after 30 days by default; "
                "raise cleanupPeriodDays in its settings to keep more.")


def _stats_key(period, ts):
    day = local_day(ts)
    return usage.week_start(day) if period == "weekly" else day[:7]


def _p90(values):
    """Nearest-rank 90th percentile."""
    s = sorted(values)
    return s[max(0, int(math.ceil(0.9 * len(s))) - 1)]


class PrStats(object):
    """The PRs of one period (or one --by key of it), and that period's spend."""

    def __init__(self):
        self.values, self.build, self.coordination, self.spend, self.linked = [], 0.0, 0.0, 0.0, 0.0
        self.fallback = 0     # PRs placed by their last call: no merge commit found

    def add_pr(self, build, coordination, fallback=False):
        self.values.append(build + coordination)
        self.build += build
        self.coordination += coordination
        self.fallback += 1 if fallback else 0

    def json(self):
        v = self.values
        return {"prs": len(v), "merged_prs": len(v) - self.fallback, "fallback_prs": self.fallback,
                "median_usd": round(statistics.median(v), 6) if v else None,
                "avg_usd": round(sum(v) / len(v), 6) if v else None, "p90_usd": round(_p90(v), 6) if v else None,
                "total_usd": round(sum(v), 6), "build_usd": round(self.build, 6),
                "coordination_usd": round(self.coordination, 6), "spend_usd": round(self.spend, 6),
                "linked_usd": round(self.linked, 6),
                "pr_share": round(self.linked / self.spend, 6) if self.spend else None}


def prs_stats_data(scope, rep, period, by=(), merged=None):
    """([(period key, PrStats, [(by key, PrStats)])] oldest first, total PrStats).
    A PR counts whole in the period it merged (`merged`: PR key -> time, from
    the local git clone), else of PrRow.when (its last call); spend and linked
    spend count each call in the period it ran."""
    merged = merged or {}
    per, total = {}, PrStats()

    def cell(pk, k=None):
        e = per.get(pk)
        if e is None:
            e = per[pk] = (PrStats(), {})
        if k is None:
            return e[0]
        return e[1].setdefault(k, PrStats())

    keyf = scope.keyf(by) if by else None
    for r in rep.rows:
        when = merged.get(r.key)
        fallback = when is None
        pk = _stats_key(period, r.when if fallback else when)
        cell(pk).add_pr(r.build, r.coordination, fallback)
        total.add_pr(r.build, r.coordination, fallback)
        for k, bu, co in _pr_split(r) if by else ():
            cell(pk, k).add_pr(bu, co, fallback)
    linked = set(id(c) for c in rep.linked_calls)
    for c in scope.calls:
        if c.usd is None:
            continue
        pk = _stats_key(period, c.ts)
        is_linked = id(c) in linked
        targets = [cell(pk), total] + ([cell(pk, keyf(usage.Slice(c, None, None, None, 0, None)))] if by else [])
        for st in targets:
            st.spend += c.usd
            if is_linked:
                st.linked += c.usd
    rows = []
    for pk in sorted(per):
        st, subs = per[pk]
        kids = sorted(subs.items(), key=lambda kv: (-sum(kv[1].values), kv[0]))
        rows.append((pk, st, kids))
    return rows, total


def prs_stats_json(scope, rep, period, by=(), merged=None):
    rows, total = prs_stats_data(scope, rep, period, by, merged)
    field = {"weekly": "week_start", "monthly": "month"}[period]
    out = _meta(scope, "usagectl.prs-stats/1", {"by": list(by), "period": period})
    out["rows"] = []
    for pk, st, kids in rows:
        r = dict({field: pk}, **st.json())
        if by:
            r["breakdown"] = [dict(_by_json(scope, by, k), **ks.json()) for k, ks in kids]
        out["rows"].append(r)
    out["totals"] = total.json()
    out["notes"] = {"pr_period": "a PR counts whole in the period it merged: the committer date of its merge commit "
                                 "('Merge pull request #N') or squash commit ('... (#N)') on the default branch of the "
                                 "local git clone; without one (open, rebase-merged, no clone) in the period of its "
                                 "last call on its branch (fallback_prs)",
                    "pr_share": "of all $ spent in the period, the part linked to a PR (build or coordination)",
                    "history": HISTORY_NOTE}
    out.update(_tail(scope))
    return out


def prs_stats_csv(scope, rep, period, by=(), merged=None):
    rows, _ = prs_stats_data(scope, rep, period, by, merged)
    field = {"weekly": "week_start", "monthly": "month"}[period]
    cols = ("prs", "merged_prs", "fallback_prs", "median_usd", "avg_usd", "p90_usd", "total_usd", "build_usd", "coordination_usd", "spend_usd",
            "linked_usd", "pr_share")
    out = []
    for pk, st, kids in rows:
        for k, ks in (kids if by else [((), st)]):
            j = ks.json()
            out.append([pk] + [clean(x) for x in k] + ["" if j[c] is None else j[c] for c in cols])
    return to_csv([field] + list(by) + list(cols), out)


def prs_stats_text(scope, rep, period, style, by=(), merged=None, verbose=False):
    rows, total = prs_stats_data(scope, rep, period, by, merged)
    b = scope.b
    w = style.width
    unit = {"weekly": "week", "monthly": "month"}[period]
    right = "%s · per %s · %s" % (span_label(*shown_span(period, rows, b.loaded.since, b.loaded.until)), unit,
                                   tz_name())
    lines = [title_line("usagectl prs --stats", right, w)]
    cols = [T.Col({"weekly": "Week of", "monthly": "Month"}[period], "left", shrink=T.LABEL, min_width=10), T.Col("PRs"),
            T.Col("median $"), T.Col("avg $", drop=T.DETAIL), T.Col("p90 $"), T.Col("total $"), T.Col("PR share")]

    def cells(label, st):
        j = st.json()
        m = lambda v: "–" if v is None else money(v)   # noqa: E731
        return [label, str(j["prs"]), m(j["median_usd"]), m(j["avg_usd"]), m(j["p90_usd"]), money(j["total_usd"]),
                "–" if j["pr_share"] is None else pct(j["pr_share"])]

    trows = []
    for pk, st, kids in rows:
        trows.append(T.Row(cells(pk, st)))
        for k, ks in kids:
            if ks.values:                   # breakdown rows with 0 PRs in this period are in --json only
                trows.append(T.Row(cells(sub_label(clean(scope.labels(by, k)), style), ks), "sub"))
    trows.append(T.Row(cells("Total", total), "total"))
    lines.extend(T.render(style, cols, trows))
    medians = [st.json()["median_usd"] for _, st, _ in rows]
    if style.unicode and len([v for v in medians if v is not None]) > 1:
        known = [v for v in medians if v is not None]
        line = "Median $ per PR, %s by %s: " % (unit, unit)
        lines.append(line + T.ansi(T.spark([v or 0.0 for v in medians], style), style)
                     + "  (first %s, last %s)" % (money(known[0]), money(known[-1])))
    n, fb = len(total.values), total.fallback
    notes = ("A PR counts whole in the %s it merged, read from the local git clone (%d of %d PRs); the other %d "
             "count in the %s of their last call (open, no merge commit or no clone). PR share: of all $ spent that "
             "%s, the part linked to a PR, build or coord. " % (unit, n - fb, n, fb, unit, unit) + HISTORY_NOTE)
    for part in _wrap(notes, w):
        lines.append(style.dim(part))
    for q in quality_lines(b, width=w, verbose=verbose):
        lines.append(style.dim(q))
    return "\n".join(lines)


def _wrap(text, width):
    import textwrap
    return textwrap.wrap(text, width, break_on_hyphens=False)


def pr_sort(rows, order):
    """Most expensive first; --order asc puts the cheapest first."""
    if order == "asc":
        return sorted(rows, key=lambda r: (round(r.total, 9), pr_label(r.key)))
    return rows


# ------------------------------------------------------------------ cache

CACHE_PERIODS = {"day": "daily", "week": "weekly", "month": "monthly", "session": "session", "total": "total"}
CACHE_CAUSES = (("session_start", "Session and subagent starts"), ("idle_rebuild", "Cache rebuilt after idle"),
                ("cache_bust", "Cache lost mid-session"), ("context_growth", "New context written to cache"),
                ("unattributed", "Not classified"))
NA = "-"     # a metric that does not apply (or has nothing to divide by)


def cache_data(scope, period, by=(), order="asc"):
    """([(period key, CacheAgg, [(by key, CacheAgg)])], total CacheAgg).
    Period 'total' gives one row, the whole window, with its --by rows."""
    rows, total = usage.cache_group(scope, period, by)
    if period == "total":
        rows = [("total", total, rows[0][2] if rows else [])]
    elif order == "desc":
        rows.reverse()
    return rows, total


def _r(x, nd=6):
    return None if x is None else round(x, nd)


def cache_json_row(a):
    """One CacheAgg as JSON: counts the traces state, $ of the priced calls,
    None where a metric does not apply."""
    n, avg, p50, p90 = a.context()
    w = a.has_writes
    usd = a._usd
    return {
        "calls": a.calls, "unpriced_calls": a.unpriced_calls,
        "hit_rate": _r(a.hit_rate),
        "input_tokens": a.input, "cache_read_tokens": a.cache_read,
        "cache_write_tokens": a.cache_write if w else None,
        "cache_write_5m_tokens": a.cw_5m if a.anthropic_calls else None,
        "cache_write_1h_tokens": a.cw_1h if a.anthropic_calls else None,
        "cache_write_ttl_unknown_tokens": a.cw_other if a.other_write_calls else None,
        "output_tokens": a.output,
        "input_usd": _r(usd(a.input_usd)), "cache_read_usd": _r(usd(a.read_usd)),
        "cache_write_usd": _r(usd(a.write_usd)) if w else None,
        "output_usd": _r(usd(a.output_usd)), "usd": _r(usd(a.usd)),
        "read_share_of_input_usd": _r(a.read_share),
        "saved_usd": _r(a.saved_usd), "write_premium_usd": _r(a.premium_usd), "net_saved_usd": _r(a.net_usd),
        "reuse_ratio": _r(a.reuse, 4),
        "context_tokens": {"calls": n, "avg": None if avg is None else int(round(avg)), "p50": p50, "p90": p90},
        "cache_writes_by_cause": dict(
            (cid, {"tokens": e[0], "usd": _r(usd(e[1])), "writes": e[2]})
            for cid, e in ((cid, a.causes[cid]) for cid, _ in CACHE_CAUSES)) if w else None,
        "harnesses": [clean(h) for h in a.harness_list()],
        "models": [clean(m) for m in a.model_list()],
    }


CACHE_NOTES = {
    "hit_rate": "cache read tokens / (uncached input + cache read + cache write tokens)",
    "read_share_of_input_usd": "cache read $ / (uncached input $ + cache read $ + cache write $)",
    "saved_usd": "the cache reads at the uncached input price, minus what they cost",
    "write_premium_usd": "cache write $, minus the same tokens at the uncached input price",
    "net_saved_usd": "saved_usd minus write_premium_usd; negative when writes cost more than reads gave back",
    "reuse_ratio": "cache read tokens per cache write token, over calls whose provider reports cache writes",
    "context_tokens": "uncached input + cache read + cache write per call; sources that log session totals "
                      "only are left out",
    "null": "the metric does not apply (a provider that reports no cache writes, nothing to divide by, or "
            "every call unpriced)",
    "cache_write_5m_tokens": "Anthropic writes at the 5-minute rate (traces without the 5 min / 1 h split "
                             "count here, as they are billed)",
    "cache_write_ttl_unknown_tokens": "cache writes of other providers, whose traces do not say the cache lifetime",
}


def cache_json(scope, period, by, rows, total, order):
    info = _session_info(scope) if period == "session" else None
    out_rows = []
    for key, agg, children in rows:
        if period == "total":
            # One row per --by key (none without --by: the totals say it all).
            out_rows.extend(dict(_by_json(scope, by, k), **cache_json_row(a)) for k, a in children)
            continue
        r = _period_fields(scope, period, key, agg, None, info)
        r.update(cache_json_row(agg))
        if by:
            r["breakdown"] = [dict(_by_json(scope, by, k), **cache_json_row(a)) for k, a in children]
        out_rows.append(r)
    out = _meta(scope, "usagectl.cache/1", {"period": CACHE_PERIOD_NAMES[period], "by": list(by), "order": order})
    out["rows"] = out_rows
    out["totals"] = cache_json_row(total)
    out["notes"] = CACHE_NOTES
    out.update(_tail(scope))
    return out


CACHE_PERIOD_NAMES = dict((v, k) for k, v in CACHE_PERIODS.items())


CACHE_CSV = ("calls", "unpriced_calls", "hit_rate", "input_tokens", "cache_read_tokens", "cache_write_tokens",
             "cache_write_5m_tokens", "cache_write_1h_tokens", "cache_write_ttl_unknown_tokens", "output_tokens",
             "input_usd", "cache_read_usd", "cache_write_usd", "output_usd", "usd", "read_share_of_input_usd",
             "saved_usd", "write_premium_usd", "net_saved_usd", "reuse_ratio")


def _cache_csv_cells(a):
    j = cache_json_row(a)
    ctx = j["context_tokens"]
    causes = j["cache_writes_by_cause"]
    out = ["" if j[k] is None else j[k] for k in CACHE_CSV]
    out += ["" if ctx[k] is None else ctx[k] for k in ("avg", "p50", "p90")]
    for cid, _ in CACHE_CAUSES:
        e = causes[cid] if causes else None
        out += ["" if e is None or e[k] is None else e[k] for k in ("tokens", "usd", "writes")]
    return out


def cache_csv(scope, period, by, rows):
    info = _session_info(scope) if period == "session" else None
    head = ([] if period == "total" else list(PERIOD_COLUMNS[period])) + list(by) + list(CACHE_CSV)
    head += ["context_avg_tokens", "context_p50_tokens", "context_p90_tokens"]
    for cid, _ in CACHE_CAUSES:
        head += ["%s_write_tokens" % cid, "%s_write_usd" % cid, "%s_writes" % cid]
    out = []
    for key, agg, children in rows:
        f = [] if period == "total" else list(_period_fields(scope, period, key, agg, None, info).values())
        if by:
            for k, a in children:
                out.append(f + [clean(x) for x in k] + _cache_csv_cells(a))
        else:
            out.append(f + _cache_csv_cells(agg))
    return to_csv(head, out)


def _ratio_pct(x):
    return NA if x is None else "%.1f%%" % (100 * x)


def _reuse(x):
    if x is None:
        return NA
    return "%.1fx" % x if x < 100 else "{:,}x".format(int(round(x)))


def _cache_money(a, x):
    """$ cell: '-' when the metric does not apply, 'n/a' when every call is unpriced."""
    if not a.priced:
        return "n/a" if a.calls else NA
    return NA if x is None else money(x)


# (header, cell function, drop level, --wide only). Tokens drop first on a
# narrow terminal; hit rate and $ stay.
CACHE_COLS = (
    ("Hit %", lambda a: _ratio_pct(a.hit_rate), T.KEEP, False),
    ("Input", lambda a: tok(a.input), T.DETAIL, False),
    ("Cache r", lambda a: tok(a.cache_read), T.DETAIL, False),
    ("Cache w", lambda a: tok(a.cache_write) if a.has_writes else NA, T.DETAIL, False),
    ("W 5m", lambda a: tok(a.cw_5m) if a.anthropic_calls else NA, T.DETAIL, True),
    ("W 1h", lambda a: tok(a.cw_1h) if a.anthropic_calls else NA, T.DETAIL, True),
    ("Input $", lambda a: _cache_money(a, a.input_usd), T.KEEP, False),
    ("Read $", lambda a: _cache_money(a, a.read_usd), T.KEEP, False),
    ("Write $", lambda a: _cache_money(a, a.write_usd if a.has_writes else None), T.KEEP, False),
    ("Read share", lambda a: _ratio_pct(a.read_share), T.DETAIL, True),
    ("Saved $", lambda a: _cache_money(a, a.saved_usd), T.KEEP, False),
    ("Premium $", lambda a: _cache_money(a, a.premium_usd), T.DETAIL, True),
    ("Net $", lambda a: _cache_money(a, a.net_usd), T.KEEP, False),
    ("Reuse", lambda a: _reuse(a.reuse), T.DETAIL, False),
    ("Ctx avg", lambda a: NA if a.context()[1] is None else tok(a.context()[1]), T.DETAIL, True),
    ("Ctx p50", lambda a: NA if a.context()[2] is None else tok(a.context()[2]), T.DETAIL, True),
    ("Ctx p90", lambda a: NA if a.context()[3] is None else tok(a.context()[3]), T.DETAIL, True),
    ("Rebuilds", lambda a: "{:,}".format(a.causes["idle_rebuild"][2]) if a.has_writes else NA, T.DETAIL, True),
    ("Busts", lambda a: "{:,}".format(a.causes["cache_bust"][2]) if a.has_writes else NA, T.DETAIL, True),
)


def _cause_table(total, style):
    """Cache writes of the whole window by cause: tokens, $, writes, share of write $."""
    if not total.has_writes or not total.cache_write:
        return []
    cols = [T.Col("Cache writes by cause", "left", shrink=T.LABEL, min_width=20), T.Col("Tokens"), T.Col("$"),
            T.Col("Writes"), T.Col("Share"), T.Col("", "left", drop=T.BARS)]
    shown = [(label, total.causes[cid]) for cid, label in CACHE_CAUSES if total.causes[cid][0]]
    top = max([e[1] for _, e in shown] + [0.0])
    rows = []
    for label, (n, usd, writes) in shown:
        share = usd / total.write_usd if total.priced and total.write_usd else None
        rows.append(T.Row([label, tok(n), _cache_money(total, usd), "{:,}".format(writes), _ratio_pct(share),
                           T.bar(usd / top if top else 0, style)]))
    rows.append(T.Row(["Total", tok(total.cache_write), _cache_money(total, total.write_usd),
                       "{:,}".format(sum(e[2] for _, e in shown)), "100.0%" if total.priced and total.write_usd else NA,
                       ""], "total"))
    return T.render(style, cols, rows)


CACHE_HEAD = {"daily": "Date", "weekly": "Week of", "monthly": "Month", "session": "Session"}


def cache_text(scope, period, by, style, rows, total, compact=False, wide=False, show_all=False, order="asc",
               verbose=False):
    b = scope.b
    w = style.width
    harnesses = sorted(set(c.harness for c in scope.calls))
    span = shown_span(period, rows, b.loaded.since, b.loaded.until) if period != "total" \
        else (b.loaded.since, b.loaded.until)
    unit = {"daily": "per day", "weekly": "per week", "monthly": "per month", "session": "per session",
            "total": "whole window"}[period]
    right = "%s · %s · %s · %s" % (span_label(*span), unit, plural(len(harnesses), "harness", "harnesses"), tz_name())
    lines = [title_line("usagectl cache", right, w)]
    spec = [c for c in CACHE_COLS if wide or not c[3]]
    if period == "total":
        head = " + ".join(d.capitalize() for d in by) if by else "Window"
    else:
        head = CACHE_HEAD[period]
    cols = [T.Col(head, "left", shrink=T.LABEL, min_width=12)]
    cols += [T.Col(h, drop=(T.OPTIONAL if wide_only else drop)) for h, _, drop, wide_only in spec]

    def cells(label, a):
        return [label] + [f(a) for _, f, _, _ in spec]

    rest = []
    if period == "session" and not show_all and len(rows) > SESSION_TOP:
        if order == "asc":
            rows, rest = rows[-SESSION_TOP:], rows[:-SESSION_TOP]
        else:
            rows, rest = rows[:SESSION_TOP], rows[SESSION_TOP:]
    trows = []
    if period == "total":
        for k, a in rows[0][2] if rows else []:
            trows.append(T.Row(cells(clean(scope.labels(by, k)), a)))
    else:
        slabels = session_labels(rows, _session_info(scope)) if period == "session" else None
        for key, a, children in rows:
            trows.append(T.Row(cells(slabels[key] if slabels else key, a)))
            for k, ca in children:
                trows.append(T.Row(cells(sub_label(clean(scope.labels(by, k)), style), ca), "sub"))
    trows.append(T.Row(cells("Total", total), "total"))
    lines.extend(T.render(style, cols, trows, compact=compact))
    if rest:
        lines.append(style.dim(fit("… %d more sessions · --all lists every session" % len(rest), w)))
    if not compact:
        causes = _cause_table(total, style)
        if causes:
            lines.append("")
            lines.extend(causes)
    notes = ("Hit % = cache read / (uncached input + cache read + cache write) tokens. Saved $ = cache reads at "
             "the uncached input price, minus their cost; Net $ = Saved $ minus the write premium (write $ "
             "over the same tokens at the input price). Reuse = cache read tokens per cache write token. "
             "- = not reported by the provider, or nothing to divide by.")
    notes += (" Ctx = context tokens per call (uncached input + cache read + cache write)." if wide else
              " --wide: 5 min / 1 h writes, read share of input $, write premium, context tokens per call "
              "(avg, p50, p90), rebuilds, busts.")
    for part in _wrap(notes, w):
        lines.append(style.dim(part))
    for q in quality_lines(b, width=w, verbose=verbose):
        lines.append(style.dim(q))
    return "\n".join(lines)
