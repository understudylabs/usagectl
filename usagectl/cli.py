"""Command line: python3 -m usagectl <report> [options].

Reports: daily, weekly, monthly, session, blocks (tokens and $ per period),
causes (where the $ comes from), cache (prompt-cache statistics), compare (two
windows side by side), prs (cost per pull request), plus statusline for Claude
Code and otel (take in OpenTelemetry usage).

Local only: reads trace files on this machine, no network, no telemetry. The one
exception is opt-in: `usagectl otel serve` listens for OTLP on 127.0.0.1 (otel_server.py).
"""
import argparse
import json
import os
import shlex
import shutil
import sys
import textwrap
import threading
import time

from . import __version__, attribution, reports, statusline, traces, usage

DESCRIPTION = ("Usage, cost and where the spend comes from, for coding agents. Reads the traces of "
               "Claude Code, Codex, opencode, pi, Gemini CLI, Antigravity, Amp, Copilot CLI, Droid, "
               "Codebuff, Cline, Hermes Agent, Goose, OpenClaw, Kilo Code, Kimi CLI, Qwen Code, Grok "
               "Build, ZCode, DeepSeek Harness, Roo Code, OpenHands and Zed on this machine, plus "
               "OpenTelemetry usage sent to `usagectl otel`. $ are API-equivalent list prices, "
               "a proxy for plan quota. Reports use token counts and metadata; only Persona reads typed "
               "messages, after consent. No outbound requests or telemetry from usagectl.")


# Where each harness's traces are read (the variable replaces the default).
SOURCES = (
    ("claude_code", "~/.claude/projects, ~/.config/claude/projects", "CLAUDE_CONFIG_DIR"),
    ("codex", "~/.codex/sessions, ~/.codex/archived_sessions", "CODEX_HOME"),
    ("opencode", "~/.local/share/opencode/opencode.db, storage/message", "OPENCODE_DATA_DIR"),
    ("pi", "~/.pi/agent/sessions", "PI_AGENT_DIR"),
    ("gemini", "~/.gemini/tmp", "GEMINI_DATA_DIR"),
    ("antigravity", "~/.gemini/antigravity*/conversations, ~/.config/antigravity", "ANTIGRAVITY_DATA_DIR"),
    ("amp", "~/.local/share/amp/threads", "AMP_DATA_DIR"),
    ("copilot", "~/.copilot/session-state", "COPILOT_HOME"),
    ("droid", "~/.factory/sessions/**/*.settings.json", "DROID_SESSIONS_DIR"),
    ("codebuff", "~/.config/manicode{,-dev,-staging}/projects", "CODEBUFF_DATA_DIR"),
    ("cline", "~/.cline, <editor>/User/globalStorage/saoudrizwan.claude-dev", "CLINE_DATA_DIR"),
    ("hermes", "~/.hermes/state.db", "HERMES_HOME"),
    ("goose", "~/.local/share/goose/sessions/sessions.db", "GOOSE_PATH_ROOT"),
    ("openclaw", "~/.openclaw (and ~/.clawdbot, ~/.moltbot, ~/.moldbot)", "OPENCLAW_DIR"),
    ("kilo", "~/.local/share/kilo/kilo.db, <editor>/User/globalStorage/kilocode.kilo-code", "KILO_DATA_DIR"),
    ("kimi", "~/.kimi/sessions, ~/.kimi-code/sessions", "KIMI_DATA_DIR"),
    ("qwen", "~/.qwen/projects/*/chats", "QWEN_DATA_DIR"),
    ("grok", "~/.grok/sessions", "GROK_HOME"),
    ("zcode", "~/.zcode/cli/db/db.sqlite", "ZCODE_HOME"),
    ("dsh", "~/.dsh/sessions", "DSH_HOME"),
    ("roo", "<editor>/User/globalStorage/rooveterinaryinc.roo-cline", "ROO_CODE_DATA_DIR"),
    ("openhands", "~/.openhands/**/<conversation>/base_state.json", "OPENHANDS_PERSISTENCE_DIR"),
    ("zed", "Zed's data folder: threads/threads.db", "ZED_DATA_DIR"),
)


def sources_epilog():
    lines = ["sources read (variable = replaces the default folder; <editor> = VS Code, Insiders, Cursor,",
             "Windsurf or VSCodium globalStorage on macOS and Linux):"]
    for h, path, var in SOURCES:
        lines.append("  %-17s %s  [%s]" % (traces.HARNESS_LABELS[h], path, var))
    return "\n".join(lines)


PERIODS = ("daily", "weekly", "monthly", "session", "blocks")
DEFAULT_DAYS = {"prs": 30}
MAX_BY = 2


def _date(s):
    t = s.strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return time.strftime("%Y-%m-%d", time.strptime(t, fmt))
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("expected a date like 2026-12-04 or 20261204, got %r" % s)


def _positive(s):
    try:
        n = int(s)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a whole number, got %r" % s)
    if n < 1:
        raise argparse.ArgumentTypeError("must be 1 or more, got %d" % n)
    return n


# Where the C library looks up the zone named in TZ, which is how --tz is applied.
ZONE_DIRS = tuple(d for d in (os.environ.get("TZDIR"), "/usr/share/zoneinfo", "/usr/lib/zoneinfo",
                              "/usr/share/lib/zoneinfo", "/etc/zoneinfo") if d)


def _tz(s):
    """IANA time zone name that this system's zone files know."""
    if not callable(getattr(time, "tzset", None)):
        raise argparse.ArgumentTypeError("--tz needs POSIX time zones (not available on this system); "
                                         "set TZ before running instead")
    name = s.strip()
    if name and not name.startswith("/") and ".." not in name.split("/"):
        for root in ZONE_DIRS:
            if os.path.isfile(os.path.join(root, name)):
                return name
    raise argparse.ArgumentTypeError("unknown time zone %r (expected an IANA name like Europe/Paris or UTC)" % s)


def _list(s):
    return [x.strip() for x in s.split(",") if x.strip()]


def _by(s):
    dims = _list(s)
    bad = [d for d in dims if d not in usage.DIMENSIONS]
    if bad or not dims:
        raise argparse.ArgumentTypeError("unknown breakdown %r (one or two of: %s)" % (s, "|".join(usage.DIMENSIONS)))
    return dims


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("period")
    g.add_argument("--since", type=_date, metavar="DATE", help="first day, YYYY-MM-DD or YYYYMMDD")
    g.add_argument("--until", type=_date, metavar="DATE", help="last day (included)")
    g.add_argument("--days", type=_positive, metavar="N", help="last N days, today included")
    g.add_argument("--tz", type=_tz, metavar="ZONE", help="time zone for days and hours, e.g. Europe/Paris "
                   "(default: this machine's)")
    f = common.add_argument_group("filters")
    f.add_argument("--harness", type=_list, metavar="LIST",
                   help="only these harnesses, comma separated (%s)" % ", ".join(traces.HARNESS_LABELS))
    f.add_argument("--project", type=_list, metavar="LIST",
                   help="only these projects (repository or folder name), comma separated")
    o = common.add_argument_group("output")
    o.add_argument("--json", action="store_true", help="versioned JSON instead of a table")
    o.add_argument("--csv", action="store_true", help="CSV instead of a table")
    o.add_argument("--no-color", action="store_true", help="no colours (also: NO_COLOR set, or not a terminal)")
    o.add_argument("-v", "--verbose", action="store_true",
                   help="show full data-quality diagnostics in the footer (files read, missing fields, notes)")
    o.add_argument("--no-cache", action="store_true",
                   help="bypass the local parse cache (also: USAGECTL_NO_CACHE=1)")
    o.add_argument("--dir", metavar="PATH", default=None,
                   help="a home-like folder to read instead of your home (a trace snapshot); "
                        "data-folder variables such as CODEX_HOME are then ignored")
    # For tests and troubleshooting; not shown in --help.
    o.add_argument("--orca-db", metavar="PATH", help=argparse.SUPPRESS)
    o.add_argument("--debug", action="store_true", help=argparse.SUPPRESS)

    def layout(sp):
        for g in sp._action_groups:
            if g.title == "layout":
                return g
        return sp.add_argument_group("layout")

    def by_arg(sp, default_help):
        layout(sp).add_argument("--by", type=_by, action="append", metavar="DIM",
                                help="split by harness, model, origin, project or cause; one or two, "
                                     "e.g. harness,model (%s)" % default_help)

    def order_arg(sp, default, meaning):
        layout(sp).add_argument("--order", choices=("asc", "desc"), default=default,
                                help="%s (default %s)" % (meaning, default))

    def compact_arg(sp):
        layout(sp).add_argument("--compact", action="store_true", help="fewer columns, no bars: for narrow terminals")

    p = argparse.ArgumentParser(prog="usagectl", description=textwrap.fill(DESCRIPTION, 79, break_on_hyphens=False),
                                epilog=sources_epilog(),
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version="usagectl " + __version__)
    sub = p.add_subparsers(dest="command", metavar="<command>")
    helps = {"daily": "tokens and $ per day (default: last 7 days)",
             "weekly": "tokens and $ per week, Monday first (default: last 4 weeks)",
             "monthly": "tokens and $ per month (default: last 3 months)",
             "session": "tokens and $ per session, most expensive first (default: last 7 days, top %d)" % reports.SESSION_TOP,
             "blocks": "tokens and $ per 5-hour usage-limit window, per harness (default: last 7 days)"}
    for name in PERIODS:
        sp = sub.add_parser(name, parents=[common], help=helps[name], description=helps[name])
        by_arg(sp, "default: none")
        if name == "session":
            order_arg(sp, "desc", "desc: most expensive first, asc: cheapest first")
            layout(sp).add_argument("--all", action="store_true",
                                    help="list every session (default: the %d most expensive)" % reports.SESSION_TOP)
        else:
            order_arg(sp, "asc", "asc: oldest first, desc: newest first")
        compact_arg(sp)
        if name == "daily":
            layout(sp).add_argument("--no-chart", action="store_true",
                                    help="no line chart of $ per day above the table (shown on a terminal)")
    c = sub.add_parser("causes", parents=[common], help="where the $ comes from, by cause (default: last 7 days)",
                       description="Every $ in exactly one cause: session starts, cache rebuilt after idle, "
                                   "cache lost mid-session, context growth, context re-read, output, "
                                   "uncached input.")
    by_arg(c, "what each cause is split by; default: origin")
    compact_arg(c)
    ca = sub.add_parser("cache", parents=[common],
                        help="prompt-cache statistics: hit rate, tokens and $ read and written, $ saved, "
                             "writes by cause (default: last 7 days, per day)",
                        description="Prompt caching per period: hit rate, uncached input, cache read and cache "
                                    "write tokens and $, $ saved by cache reads, net of the write premium, "
                                    "cache read tokens per write token, cache writes by cause and context size "
                                    "per call. Providers that report only cached vs uncached input (OpenAI and "
                                    "others) show - where a metric does not apply.")
    layout(ca).add_argument("--period", choices=tuple(reports.CACHE_PERIODS), action="append", dest="periods",
                            help="one row per day, week, month or session, or one for the whole window "
                                 "(total; with --by, one row per key) (default day)")
    layout(ca).add_argument("--weekly", action="store_true", help="short for --period week")
    by_arg(ca, "harness, model, origin or project; default: none")
    layout(ca).add_argument("--order", choices=("asc", "desc"), default=None,
                            help="asc: oldest (sessions: cheapest) first, desc: the reverse "
                                 "(default asc; sessions: desc)")
    layout(ca).add_argument("--all", action="store_true",
                            help="with --period session, list every session (default: the %d most expensive)"
                                 % reports.SESSION_TOP)
    compact_arg(ca)
    layout(ca).add_argument("--wide", action="store_true",
                            help="more columns: 5 min and 1 h writes, read share of input $, write premium, "
                                 "context avg, p50 and p90 per call, rebuilds and busts")
    cmp_ = sub.add_parser("compare", parents=[common],
                          help="$ before vs after, per breakdown row (default: last 7 days vs the 7 before)",
                          description="The after window is the report window (--since/--until/--days, or "
                                      "--after); the before window has the same length and ends where it "
                                      "starts, or starts on --before.")
    by_arg(cmp_, "default: cause")
    compact_arg(cmp_)
    w = cmp_.add_argument_group("windows")
    w.add_argument("--after", type=_date, metavar="DATE",
                   help="first day of the after window, e.g. the day you changed something (same as --since)")
    w.add_argument("--before", type=_date, metavar="DATE",
                   help="first day of the before window (default: the days just before the after window)")
    r = sub.add_parser("prs", parents=[common], help="cost per pull request, build vs coordination (default: 30 days)",
                       description="One row per PR (default: last 30 days), or with --stats one row per week or "
                                   "month (default: last 12 weeks or 6 months): PRs, median, average and p90 $ per "
                                   "PR, and the share of all $ linked to a PR. A PR counts in the period it merged, "
                                   "from the merge or squash commit in the local git clone (git log, offline), else "
                                   "in the period of its last call. " + reports.HISTORY_NOTE)
    by_arg(r, "harness, model, origin or project; default: none")
    order_arg(r, "desc", "desc: most expensive first, asc: cheapest first")
    compact_arg(r)
    layout(r).add_argument("--limit", type=_positive, default=20, metavar="N", help="PRs to show (default 20)")
    st = r.add_argument_group("cost per PR over time")
    st.add_argument("--stats", action="store_true", help="one row per week or month instead of one per PR")
    st.add_argument("--period", choices=("week", "month"), default="week", help="--stats rows (default week)")
    s = sub.add_parser("statusline",
                       help="one-line cache advisor for Claude Code's status line (reads its JSON on stdin)")
    s.add_argument("--print-config", action="store_true",
                   help="print the settings.json snippet to paste (never edits your settings)")
    o = sub.add_parser("otel", help="take in OpenTelemetry usage: a local OTLP/HTTP receiver, or import collector files")
    osub = o.add_subparsers(dest="otel_command", metavar="<serve|import>")
    os_ = osub.add_parser("serve", help="receive OTLP/HTTP (JSON or protobuf) on this machine; keeps token usage only")
    os_.add_argument("--host", default="127.0.0.1", help="interface to listen on (default 127.0.0.1, this machine only)")
    os_.add_argument("--port", type=int, default=4318, help="port (default 4318, the OTLP/HTTP default)")
    os_.add_argument("--dir", metavar="PATH", default=None, help="a home-like folder to store into instead of your home")
    oi = osub.add_parser("import", help="read OTLP JSON files written by an OpenTelemetry Collector's file exporter")
    oi.add_argument("files", nargs="+", metavar="FILE", help="OTLP JSON (one export request per line, or one document; .gz ok)")
    oi.add_argument("--dir", metavar="PATH", default=None, help="a home-like folder to store into instead of your home")
    from . import persona
    persona.add_parser(sub)
    return p


def _otel(args, parser, out, err, env):
    from . import otel
    home = os.path.abspath(os.path.expanduser(args.dir or env.get("HOME") or "~"))
    oenv = None if args.dir else env
    if args.otel_command == "import":
        missing = [f for f in args.files if not os.path.isfile(f)]
        if missing:
            parser.error("no such file: %s" % ", ".join(missing))
        return otel.import_files(home, args.files, env=oenv, out=out)
    if args.otel_command == "serve":
        from . import otel_server
        try:
            return otel_server.serve(home, host=args.host, port=args.port, env=oenv, out=err)
        except OSError as e:
            err.write("usagectl otel: cannot listen on %s:%d (%s)\n" % (args.host, args.port, e))
            return 1
    parser.parse_args(["otel", "--help"])
    return 2


def _today(now):
    return time.strftime("%Y-%m-%d", time.localtime(now))


def _add_days(day, n):
    t = traces.local_midnight(day) + n * 86400 + 3 * 3600   # noon-ish guard against DST
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _default_since(command, today):
    if command == "weekly":
        return _add_days(usage.week_start(today), -21)
    if command == "prs-week":
        return _add_days(usage.week_start(today), -77)
    if command in ("monthly", "prs-month"):
        y, m = int(today[:4]), int(today[5:7]) - (2 if command == "monthly" else 5)
        if m < 1:
            y, m = y - 1, m + 12
        return "%04d-%02d-01" % (y, m)
    return _add_days(today, -(DEFAULT_DAYS.get(command, 7) - 1))


def window(args, command, now):
    """(since, until) in epoch seconds, until excluded."""
    today = _today(now)
    if args.since or args.until:
        if args.since and args.days and not args.until:
            until = _add_days(args.since, args.days - 1)
        else:
            until = args.until or today
        if args.since:
            since = args.since
        elif args.days:
            since = _add_days(until, -(args.days - 1))
        else:
            since = _default_since(command, until)
    elif args.days:
        until, since = today, _add_days(today, -(args.days - 1))
    else:
        until, since = today, _default_since(command, today)
    if since > until:
        raise ValueError("--since %s is after --until %s" % (since, until))
    return traces.local_midnight(since), traces.local_midnight(_add_days(until, 1))


def quick_help():
    """Short overview printed when `usagectl` is run with no arguments."""
    return "\n".join([
        "usagectl — tokens, dollars, and spend causes across 23 coding agents (offline).",
        "",
        "Commands:",
        "  daily       tokens and $ per day (default: last 7 days)",
        "  weekly      tokens and $ per week (default: last 4 weeks)",
        "  monthly     tokens and $ per month (default: last 3 months)",
        "  session     most expensive sessions (default: last 7 days, top %d)" % reports.SESSION_TOP,
        "  blocks      5-hour usage-limit windows per harness",
        "  causes      where the $ comes from (starts, idle rebuilds, re-reads, output)",
        "  cache       prompt-cache hit rate, tokens, $ and $ saved, per day or session",
        "  compare     before vs after, biggest move first",
        "  prs         cost per pull request, build vs coordination (--stats over time)",
        "  persona     coding instrument; reads typed messages only after consent",
        "  statusline  one-line cache advisor for Claude Code's status line",
        "  otel        local OTLP receiver or collector file import",
        "",
        "Quick start:",
        "  usagectl daily                  # last 7 days",
        "  usagectl causes                 # where the $ comes from",
        "  usagectl prs                    # cost per pull request",
        "  usagectl daily --by harness     # split by agent",
        "",
        "Run 'usagectl --help' for all 23 agent paths and environment variables,",
        "or 'usagectl <command> --help' for flags.",
    ])


class Progress(object):
    """Live in-place progress indicator on TTY stderr once a scan passes 0.5 s.
    Clears its line cleanly before the report is printed."""

    def __init__(self, stream):
        self.stream = stream
        self.files = 0
        self.done = 0
        self.shown = False
        self._lock = threading.Lock()
        self._last_draw = 0.0
        self._stopped = False
        self.tty = bool(hasattr(stream, "isatty") and stream.isatty())
        self.timer = None
        if self.tty:
            self.timer = threading.Timer(0.5, self._tick)
            self.timer.daemon = True
            self.timer.start()

    def __call__(self, harness, n):
        with self._lock:
            self.files += n
            if self.shown and not self._stopped:
                self._draw_locked(force=True)

    def step(self, n=1):
        with self._lock:
            self.done += n
            if self.shown and not self._stopped:
                self._draw_locked(force=False)

    def _tick(self):
        with self._lock:
            if self._stopped:
                return
            self.shown = True
            self._draw_locked(force=True)

    def _draw_locked(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_draw < 0.1:
            return
        self._last_draw = now
        if self.done and self.files:
            msg = "\r\x1b[KReading %s / %s files…" % ("{:,}".format(min(self.done, self.files)), "{:,}".format(self.files))
        else:
            msg = "\r\x1b[KReading %s files…" % "{:,}".format(self.files)
        try:
            self.stream.write(msg)
            self.stream.flush()
        except OSError:
            pass

    def stop(self):
        with self._lock:
            self._stopped = True
            if self.timer:
                self.timer.cancel()
            if self.shown:
                try:
                    self.stream.write("\r\x1b[K")
                    self.stream.flush()
                except OSError:
                    pass
                self.shown = False


# `blocks` reads further back, up to this, until a gap of more than 5 h anchors
# the chain of 5-hour windows (nonstop use, e.g. bots, may never have one).
BLOCKS_LOOKBACK_MAX = 35 * 86400


def _load(args, since, until, home, prices, err, lookback=traces.LOOKBACK_S, env=None, cache=None):
    harnesses = args.harness or None
    if harnesses:
        unknown = [h for h in harnesses if h not in traces.HARNESS_LABELS]
        if unknown:
            raise ValueError("unknown harness %s (one of: %s)" % (", ".join(unknown), ",".join(traces.HARNESS_LABELS)))
    prog = Progress(err)
    t0 = time.time()
    use_cache = not getattr(args, "no_cache", False)
    try:
        loaded = traces.load(home, since, until, harnesses=harnesses, prices=prices, progress=prog,
                             lookback=lookback, env=env, use_cache=use_cache, cache=cache)
    finally:
        prog.stop()
    if args.debug:
        cinfo = ""
        if cache is not None and not cache.disabled:
            cinfo = "; cache %d hits / %d misses" % (cache.hits, cache.misses)
        err.write("debug: read %s in %.1f s; files %s; calls %d (window %d); orca db %s%s\n" % (
            home, time.time() - t0, loaded.quality.files_read, len(loaded.calls),
            len(loaded.window_calls), args.orca_db or "default", cinfo))
    return loaded


def main(argv=None, now=None, out=None, err=None, env=None, stdin=None):
    out = out or sys.stdout
    err = err or sys.stderr
    env = os.environ if env is None else env
    now_pinned = now is not None
    now = time.time() if now is None else now
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        out.write(quick_help() + "\n")
        return 0
    if args.command == "statusline":
        return _statusline(args, now, out, err, env, stdin)
    if args.command == "otel":
        return _otel(args, parser, out, err, env)
    if args.command == "persona":
        from . import persona
        try:
            return persona.run(args, now, out, err, env, sys.stdin if stdin is None else stdin)
        except KeyboardInterrupt:
            err.write("\nInterrupted.\n")
            return 130
    if args.json and args.csv:
        parser.error("--json and --csv: give one")
    if args.command == "cache":
        periods = args.periods or []
        if args.weekly and any(period != "week" for period in periods):
            parser.error("--weekly can only be combined with --period week")
        args.period = "week" if args.weekly else (periods or ["day"])[-1]
    old_tz = os.environ.get("TZ")
    if args.tz:
        os.environ["TZ"] = args.tz
        time.tzset()
    try:
        return _run(args, parser, now, out, err, env, now_pinned=now_pinned)
    except KeyboardInterrupt:
        err.write("\nInterrupted.\n")
        return 130
    finally:
        if args.tz:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()


def _temporary(path):
    """True for an executable in uvx's cache (~/.cache/uv/..., archive-v*
    folders), which uv may delete at any time. `uv tool install` and pipx
    installs are permanent."""
    parts = path.replace(os.sep, "/").split("/")
    if any(p.startswith("archive-v") for p in parts):
        return True
    return any(a == ".cache" and b == "uv" for a, b in zip(parts, parts[1:]))


def _statusline_command(which=shutil.which):
    """The command to put in settings.json: the usagectl on PATH (as found
    there, not its realpath), or this Python running this checkout."""
    exe = which("usagectl")
    if exe and not _temporary(os.path.realpath(exe)):
        return "%s statusline" % shlex.quote(os.path.abspath(exe))
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return "PYTHONPATH=%s %s -m usagectl statusline" % (shlex.quote(root), shlex.quote(sys.executable))


def _statusline(args, now, out, err, env, stdin):
    if args.print_config:
        out.write(statusline.print_config(_statusline_command()) + "\n")
        return 0
    stdin = stdin if stdin is not None else sys.stdin
    try:
        if stdin.isatty():
            err.write("usagectl statusline reads Claude Code's status-line JSON on stdin.\n"
                      "Run `usagectl statusline --print-config` for the settings.json snippet.\n")
            return 0
        src = getattr(stdin, "buffer", stdin)
        text = statusline.render(src.read(statusline.STDIN_MAX), now=now, env=env)
        if text:
            out.write(text + "\n")
    except Exception:
        pass
    return 0   # Claude Code blanks the status line on a non-zero exit


def _by_dims(args, default):
    dims = []
    for group in getattr(args, "by", None) or []:
        for d in group:
            if d not in dims:
                dims.append(d)
    if len(dims) > MAX_BY:
        raise ValueError("--by takes at most %d dimensions, got %s" % (MAX_BY, ",".join(dims)))
    return tuple(dims) if dims else default


def _windows(args, now):
    cmd = args.command
    if cmd == "prs" and args.stats:
        cmd = "prs-" + args.period
    if cmd == "cache":
        cmd = {"week": "weekly", "month": "monthly"}.get(args.period, cmd)
    if cmd != "compare":
        return [window(args, cmd, now)]
    if args.after:
        if args.since:
            raise ValueError("--after and --since name the same day; give one")
        args.since = args.after
    a0, a1 = window(args, cmd, now)
    n = int(round((a1 - a0) / 86400.0))
    after_first = traces.local_day(a0)
    before_first = args.before or _add_days(after_first, -n)
    b0 = traces.local_midnight(before_first)
    b1 = traces.local_midnight(_add_days(before_first, n))
    if b1 > a0:
        raise ValueError("the before window (%s, %d days) overlaps the after window (from %s)"
                         % (before_first, n, after_first))
    return [(b0, b1), (a0, a1)]


SCHEMAS = {"cache": "usagectl.cache/1"}

NO_TRACES = ("No coding-agent traces under %s. Looked for the data folders of: %s.\n"
             "`usagectl --help` lists their paths. Use --dir PATH.\n")


def _emit(args, out, text=None, doc=None):
    if args.json:
        out.write(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    else:
        try:
            out.write(text + "\n")
        except UnicodeEncodeError:
            out.write(reports.ascii_safe(text, getattr(out, "encoding", None)) + "\n")
    return 0


def _run(args, parser, now, out, err, env, now_pinned=False):
    from . import cache as cache_mod
    home = os.path.abspath(os.path.expanduser(args.dir or env.get("HOME") or "~"))
    style = reports.Style.for_stream(out, env, no_color=getattr(args, "no_color", False))
    prices = traces.Prices()
    cmd = args.command
    verbose = getattr(args, "verbose", False)
    try:
        wins = _windows(args, now)
        by = _by_dims(args, {"causes": ("origin",), "compare": ("cause",)}.get(cmd, ()))
        if cmd in ("prs", "cache") and "cause" in by:
            raise ValueError("%s --by takes harness, model, origin or project (%s)" % (
                cmd, "a call's $ spans several causes" if cmd == "prs" else "cache writes by cause are always shown"))
    except ValueError as e:
        parser.error(str(e))
    origins = attribution.Origins(home, orca_db=args.orca_db)
    no_cache = getattr(args, "no_cache", False) or bool(env.get("USAGECTL_NO_CACHE") or os.environ.get("USAGECTL_NO_CACHE"))
    parse_cache = cache_mod.ParseCache(env=env, disabled=no_cache)
    scopes = []
    try:
        for since, until in wins:
            # Data-folder variables (CODEX_HOME, CLAUDE_CONFIG_DIR, ...) apply to your own
            # home only: a snapshot read with --dir is read as it is.
            data_env = None if args.dir else env
            try:
                loaded = _load(args, since, until, home, prices, err, env=data_env, cache=parse_cache)
                lookback = traces.LOOKBACK_S
                while (cmd == "blocks" and lookback < BLOCKS_LOOKBACK_MAX
                       and not usage.blocks_anchored(loaded.calls, loaded.read_from, since)):
                    lookback = min(BLOCKS_LOOKBACK_MAX, lookback * 3)
                    loaded = _load(args, since, until, home, prices, err, lookback, env=data_env, cache=parse_cache)
            except traces.NoTraces:
                err.write(NO_TRACES % (home, ", ".join(traces.HARNESS_LABELS.values())))
                return 1
            except ValueError as e:
                parser.error(str(e))
            scopes.append(usage.Scope(attribution.attribute(loaded, origins), prices, projects=args.project))
    finally:
        parse_cache.close()

    if not now_pinned:
        # Re-sample wall time after loading traces so calls written during a slow scan
        # are not treated as in the future when checking active 5-hour blocks.
        now = time.time()

    if not args.csv and not any(sc.calls for sc in scopes):
        lo = scopes[0].b.loaded
        msg = "No model calls between %s and %s" % (traces.local_day(lo.since), traces.local_day(scopes[-1].b.loaded.until - 1))
        if args.project:
            msg += " in project %s" % ",".join(args.project)
        return _emit(args, out, msg, {"schema": SCHEMAS.get(cmd, "usagectl.%s/2" % cmd), "version": __version__,
                                      "window": reports.window_json(lo.since, scopes[-1].b.loaded.until),
                                      "unit": reports.UNIT, "total_usd": 0.0, "empty": True, "message": msg,
                                      "quality": reports.quality_json(lo.quality)})

    if cmd == "compare":
        before, after = scopes
        if args.csv:
            return _emit(args, out, reports.compare_csv(before, after, by))
        return _emit(args, out, None if args.json else reports.compare_text(before, after, by, style, compact=args.compact,
                                                                            verbose=verbose),
                     reports.compare_json(before, after, by) if args.json else None)

    sc = scopes[0]
    if cmd in PERIODS:
        rows, binfo = reports.period_data(sc, cmd, by, args.order, now=now)
        if args.csv:
            return _emit(args, out, reports.period_csv(sc, cmd, by, rows, binfo))
        if args.json:
            return _emit(args, out, doc=reports.period_json(sc, cmd, by, rows, binfo, args.order))
        return _emit(args, out, reports.period_text(sc, cmd, by, style, rows, binfo, compact=args.compact, now=now,
                                                    show_all=getattr(args, "all", False), order=args.order,
                                                    chart=not getattr(args, "no_chart", False), verbose=verbose))
    if cmd == "cache":
        period = reports.CACHE_PERIODS[args.period]
        order = args.order or ("desc" if period == "session" else "asc")
        rows, total = reports.cache_data(sc, period, by, order)
        if args.csv:
            return _emit(args, out, reports.cache_csv(sc, period, by, rows))
        if args.json:
            return _emit(args, out, doc=reports.cache_json(sc, period, by, rows, total, order))
        return _emit(args, out, reports.cache_text(sc, period, by, style, rows, total, compact=args.compact,
                                                   wide=args.wide, show_all=args.all, order=order, verbose=verbose))
    if cmd == "causes":
        if args.csv:
            return _emit(args, out, reports.causes_csv(sc, by))
        if args.json:
            return _emit(args, out, doc=reports.causes_json(sc, by))
        return _emit(args, out, reports.causes_text(sc, by, style, compact=args.compact, verbose=verbose))
    # prs
    keyf = None
    if by:
        kf = sc.keyf(by)
        keyf = lambda c: kf(usage.Slice(c, None, None, None, 0, None))   # noqa: E731
    rep = attribution.pr_costs(sc.b, sc.b.loaded.prlinks, counted=sc.calls if args.project else None, keyf=keyf)
    rep.rows = reports.pr_sort(rep.rows, args.order)
    if args.stats:
        from . import merges
        period = reports.STATS_PERIODS[args.period]
        lo = sc.b.loaded
        merged = merges.lookup([r.key for r in rep.rows], [c.cwd for c in lo.calls], home, lo.since, lo.until)
        if args.csv:
            return _emit(args, out, reports.prs_stats_csv(sc, rep, period, by, merged))
        if args.json:
            return _emit(args, out, doc=reports.prs_stats_json(sc, rep, period, by, merged))
        return _emit(args, out, reports.prs_stats_text(sc, rep, period, style, by, merged, verbose=verbose))
    if args.csv:
        return _emit(args, out, reports.prs_csv(rep, by))
    if args.json:
        return _emit(args, out, doc=reports.prs_json(sc, rep, by))
    return _emit(args, out, reports.prs_text(sc, rep, style, limit=args.limit, compact=args.compact, by=by,
                                             verbose=verbose))
