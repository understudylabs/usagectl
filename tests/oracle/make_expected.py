"""Write the ccusage reference numbers the oracle test compares against.

Local only: needs Docker, an image with ccusage 20.1.2 on its PATH
($CCUSAGE_IMAGE, default ccusage:20.1.2) and a frozen trace snapshot of your
own. ccusage runs with --network none, --offline, a throw-away HOME and the
snapshot mounted read-only. Only aggregate token counts and dollars are
written, to $ORACLE_EXPECTED, a file OUTSIDE the repository. Never commit it.

Usage:
  ORACLE_EXPECTED=PATH python3 tests/oracle/make_expected.py SNAPSHOT_HOME [SINCE] [UNTIL]
  (defaults: 2026-11-28 2026-12-04, TZ Europe/Paris)
"""
import json
import os
import subprocess
import sys

IMAGE = os.environ.get("CCUSAGE_IMAGE", "ccusage:20.1.2")
MOUNTS = {
    "claude_code": (".claude/projects", "claude"),
    "codex": (".codex", "codex"),
    "opencode": (".local/share/opencode", "opencode"),
    "pi": (".pi", "pi"),
    "gemini": (".gemini/tmp", "gemini"),
    "antigravity": (".gemini", "antigravity"),
    "amp": (".local/share/amp", "amp"),
    "copilot": (".copilot", "copilot"),
    "droid": (".factory", "droid"),
    "codebuff": (".config/manicode", "codebuff"),
    "cline": (".cline", "cline"),
    "hermes": (".hermes", "hermes"),
    "goose": (".local/share/goose", "goose"),
    "openclaw": (".openclaw", "openclaw"),
    "kilo": (".local/share/kilo", "kilo"),
    "kimi": (".kimi", "kimi"),
    "qwen": (".qwen", "qwen"),
    "grok": (".grok", "grok"),
    "zcode": (".zcode", "zcode"),
    "dsh": (".dsh", "dsh"),
}
# The rest of each source's default folders (Codebuff channels, Cline's editor storage, ...)
# are not mounted: a snapshot holding them needs extra -v flags here.


def run(snap, harness, since, until, tz, all_time=False):
    rel, sub = MOUNTS[harness]
    cmd = ["docker", "run", "--rm", "--network", "none", "-e", "TZ=" + tz, "-e", "HOME=/home/bench",
           "-e", "NO_COLOR=1", "--tmpfs", "/home/bench",
           "-v", "%s:/home/bench/%s:ro" % (os.path.join(snap, rel), rel),
           IMAGE, "ccusage", sub, "daily", "--json", "--offline"]
    if harness != "claude_code":
        cmd += ["--mode", "calculate"]   # auto would report recorded costs or credits, not token prices
    if all_time:
        pass
    elif harness == "claude_code":
        cmd += ["--since", since.replace("-", ""), "--until", until.replace("-", "")]
    else:
        cmd += ["--since", since, "--until", until]
    out = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    d = json.loads(out)
    t = d["totals"]
    res = {"input": t.get("inputTokens", 0), "output": t.get("outputTokens", 0),
           "cache_read": t.get("cacheReadTokens", 0), "cache_write": t.get("cacheCreationTokens", 0),
           "usd": t.get("totalCost", t.get("costUSD"))}
    if harness == "claude_code":
        res["cache_write_1h"] = sum(b.get("cacheCreation1hTokens", 0)
                                    for day in d["daily"] for b in day.get("modelBreakdowns", []))
    return res


def main():
    if len(sys.argv) < 2 or not os.environ.get("ORACLE_EXPECTED"):
        sys.exit(__doc__)
    snap = sys.argv[1]
    since = sys.argv[2] if len(sys.argv) > 2 else "2026-11-28"
    until = sys.argv[3] if len(sys.argv) > 3 else "2026-12-04"
    tz = os.environ.get("ORACLE_TZ", "Europe/Paris")
    out = {"tool": "ccusage 20.1.2", "since": since, "until": until, "tz": tz, "harnesses": {}}
    for h in MOUNTS:
        if os.path.exists(os.path.join(snap, MOUNTS[h][0])):
            out["harnesses"][h] = run(snap, h, since, until, tz)
    if os.path.exists(os.path.join(snap, ".codex")):
        # Whole Codex history: exercises the compressed .jsonl.zst rollouts.
        out["codex_all_time"] = run(snap, "codex", since, until, tz, all_time=True)
    path = os.path.abspath(os.environ["ORACLE_EXPECTED"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(out, fh, indent=1)
    os.chmod(path, 0o600)
    print("wrote", path)


if __name__ == "__main__":
    main()
