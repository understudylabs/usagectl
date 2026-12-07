"""Write ccusage 20.1.2's numbers for the synthetic home (tests/oracle/synthetic.py).

Needs Docker and an image with ccusage 20.1.2 on its PATH ($CCUSAGE_IMAGE,
default ccusage:20.1.2). ccusage runs with
--network none, --offline, a throw-away HOME and the synthetic folder mounted
read-only. The fixtures are synthetic, so the output is committed:
tests/oracle/reference-synthetic.json, read by tests/test_oracle_synthetic.py.

Usage: python3 tests/oracle/make_synthetic_expected.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import synthetic  # noqa: E402

IMAGE = os.environ.get("CCUSAGE_IMAGE", "ccusage:20.1.2")
TZ = "Europe/Paris"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reference-synthetic.json")


def run(root, rels, command):
    cmd = ["docker", "run", "--rm", "--network", "none", "-e", "TZ=" + TZ, "-e", "HOME=/home/bench",
           "-e", "NO_COLOR=1", "-e", "DO_NOT_TRACK=1", "--tmpfs", "/home/bench"]
    for rel in rels:
        if os.path.exists(os.path.join(root, rel)):
            cmd += ["-v", "%s:/home/bench/%s:ro" % (os.path.join(root, rel), rel)]
    cmd += [IMAGE, "ccusage", command, "daily", "--json", "--offline", "--mode", "calculate"]
    out = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    t = json.loads(out)["totals"]
    return {"input": t["inputTokens"], "output": t["outputTokens"], "cache_read": t["cacheReadTokens"],
            "cache_write": t["cacheCreationTokens"], "total": t["totalTokens"], "usd": round(t["totalCost"], 6)}


def main():
    root = tempfile.mkdtemp(prefix="usagectl-synthetic-")
    try:
        synthetic.build(root)
        res = {"tool": "ccusage 20.1.2 (--offline --mode calculate)", "tz": TZ, "harnesses": {}}
        for h, (rels, command) in sorted(synthetic.HARNESSES.items()):
            res["harnesses"][h] = run(root, rels, command)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
