"""The README's commands on the demo data, and their committed output.

Each entry is (golden file, command as shown in the README). The command runs
in-process on the demo home with TZ=UTC and "today" pinned to the demo's last
day, so it prints exactly what that command prints on that day.

Two entries are scenes rather than one command: `statusline` renders the line
Claude Code would show at three moments of two demo chats, and `otel` imports
a synthetic Mistral Vibe OTLP export into a copy of the demo home, then runs a
report on it. Both run the real code; see SCENES.

  python3 demo/goldens.py          rewrite demo/golden/*
  python3 -m unittest tests.test_demo   fail when output drifts
"""
import io
import os
import shlex
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
GOLDEN = os.path.join(HERE, "golden")
COLUMNS = 120   # the terminal width the README output is shown at

COMMANDS = (
    ("daily.txt", "usagectl daily"),
    ("weekly.txt", "usagectl weekly --by harness"),
    ("session.txt", "usagectl session --days 1"),
    ("blocks.txt", "usagectl blocks --days 1"),
    ("causes.txt", "usagectl causes"),
    ("cache.txt", "usagectl cache --period total --by harness"),
    ("compare.txt", "usagectl compare"),
    ("monthly.txt", "usagectl monthly"),
    ("prs.txt", "usagectl prs"),
    ("prs-stats.txt", "usagectl prs --stats"),
    ("statusline.txt", "usagectl statusline"),
    ("otel.txt", "usagectl otel import vibe-otel.json"),
    ("daily.json", "usagectl daily --json --days 2"),
    ("daily.csv", "usagectl daily --csv --days 3 --by harness"),
)


def pin_utc():
    os.environ["TZ"] = "UTC"
    time.tzset()


def now_for(end):
    """23:00 UTC on the demo's last day, after its last call."""
    return time.mktime(time.strptime(end, "%Y-%m-%d")) + 23 * 3600


def argv_of(command):
    words = shlex.split(command)
    assert words[0] == "usagectl", command
    return words[1:]


def run(command, home, end, color=False, argv=None):
    """(exit code, stdout) of a README command on the demo home."""
    sys.path.insert(0, ROOT)
    from usagectl import cli

    class Out(io.StringIO):
        def isatty(self):
            return True     # what a terminal shows; colour only for the screenshots

    out = Out()
    env = {"TERM": "xterm-256color", "COLUMNS": str(COLUMNS)}
    if not color:
        env["NO_COLOR"] = "1"
    rc = cli.main((argv or argv_of(command)) + ["--dir", home], now=now_for(end), out=out, err=io.StringIO(),
                  env=env)
    return rc, out.getvalue()


def _last_transcript(home, folder_part):
    """(path, last call) of the latest main transcript in a project folder
    whose name contains `folder_part`."""
    import glob
    from usagectl import statusline
    best = None
    for path in sorted(glob.glob(os.path.join(home, ".claude", "projects", "*%s*" % folder_part, "*.jsonl"))):
        last = statusline.read_tail(path)
        if last is not None and (best is None or last.ts > best[1].ts):
            best = (path, last)
    return best


def statusline_scene(home, end, color=False):
    """The line Claude Code shows, at three moments: a bot's big chat just
    after a reply, the developer's chat just after a reply, then that chat
    75 minutes later, once its 1-hour cache has expired."""
    from usagectl import statusline
    import json
    bot, term = _last_transcript(home, "orca-bots"), _last_transcript(home, "code-storefront")
    lines = []
    for name, (path, last), minutes in (("release-bot", bot, 3), ("storefront", term, 2), ("storefront", term, 75)):
        when = last.ts + minutes * 60
        text = statusline.render(json.dumps({"transcript_path": path, "model": {"id": last.model}}), now=when, env={})
        label = "%s %-11s" % (time.strftime("%H:%M", time.localtime(when)), name)
        lines.append(("\x1b[2m%s\x1b[0m" % label if color else label) + " " + text)
    return [(None, "\n".join(lines) + "\n")]


def otel_scene(home, end, color=False):
    """`otel import` of a synthetic Mistral Vibe export into a copy of the demo
    home, then a report that now includes those calls."""
    import json
    import shutil
    from demo import make_demo
    tmp = tempfile.mkdtemp(prefix="usagectl-otel-")
    try:
        copy = os.path.join(tmp, "home")
        shutil.copytree(home, copy)
        export = os.path.join(tmp, "vibe-otel.json")
        with open(export, "w", encoding="utf-8") as fh:
            json.dump(make_demo.vibe_otel_export(end), fh)
        steps = []
        for command, argv in (("usagectl otel import vibe-otel.json", ["otel", "import", export]),
                              ("usagectl daily --days 1 --by harness", None)):
            rc, text = run(command, copy, end, color=color, argv=argv)
            assert rc == 0, command
            steps.append((command, text.replace(copy, "~")))
        return steps
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


SCENES = {"statusline.txt": statusline_scene, "otel.txt": otel_scene}


def steps(name, command, home, end, color=False):
    """[(command shown at a prompt, or None; its output)] for one golden."""
    if name in SCENES:
        return SCENES[name](home, end, color=color)
    rc, text = run(command, home, end, color=color)
    assert rc == 0, command
    return [(command, text)]


def golden_text(name, command, home, end):
    """What demo/golden/<name> holds: the output, or for a scene of several
    commands, each command after a "$ " then its output."""
    st = steps(name, command, home, end)
    if len(st) == 1:
        return st[0][1]
    return "".join("$ %s\n%s" % (c, t) for c, t in st)


def build_demo(dest=None):
    sys.path.insert(0, ROOT)
    from demo import make_demo
    dest = dest or tempfile.mkdtemp(prefix="usagectl-demo-")
    home = os.path.join(dest, "home")
    make_demo.main(["--out", home])
    return home, make_demo.DEFAULT_END


def write_all():
    pin_utc()
    home, end = build_demo()
    os.makedirs(GOLDEN, exist_ok=True)
    for name, command in COMMANDS:
        text = golden_text(name, command, home, end)
        with open(os.path.join(GOLDEN, name), "w", encoding="utf-8") as fh:
            fh.write(text)
        print("wrote demo/golden/%s" % name)


if __name__ == "__main__":
    write_all()
