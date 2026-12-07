"""Accuracy oracle: our totals vs ccusage 20.1.2 on a frozen trace snapshot.

Local only. Skips unless both are set and exist:
- the snapshot: $USAGECTL_ORACLE_HOME, a home-like folder of real traces,
- ccusage's numbers for it: $ORACLE_EXPECTED, a JSON file written by
  tests/oracle/make_expected.py (ccusage in Docker, offline, read-only mount).

The snapshot holds private traces: nothing from it is committed or printed;
failures report harness, token class and numbers only. SQLite files
(opencode, Antigravity) are copied to a temporary folder first so the
snapshot is never touched. Harnesses without real traces in the snapshot
skip here; tests/test_oracle_synthetic.py checks them on synthetic data.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from usagectl import traces  # noqa: E402

SNAP = os.environ.get("USAGECTL_ORACLE_HOME", "")
EXPECTED = os.environ.get("ORACLE_EXPECTED", "")
TOLERANCE = 0.001   # 0.1%


@unittest.skipUnless(SNAP and EXPECTED and os.path.isdir(SNAP) and os.path.exists(EXPECTED),
                     "USAGECTL_ORACLE_HOME / ORACLE_EXPECTED not set")
class OracleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(EXPECTED) as fh:
            cls.exp = json.load(fh)
        cls._tz = os.environ.get("TZ")
        os.environ["TZ"] = cls.exp.get("tz", "Europe/Paris")
        time.tzset()
        cls.tmp = tempfile.mkdtemp(prefix="usagectl-oracle-")
        for d in (".claude", ".codex", ".pi", ".copilot", os.path.join(".gemini", "tmp"),
                  os.path.join(".local", "share", "amp")):
            if os.path.exists(os.path.join(SNAP, d)):
                os.makedirs(os.path.dirname(os.path.join(cls.tmp, d)), exist_ok=True)
                os.symlink(os.path.join(SNAP, d), os.path.join(cls.tmp, d))
        for root in ("antigravity", "antigravity-cli", "antigravity-ide", "antigravity-backup", "antigravity-acp"):
            src = os.path.join(SNAP, ".gemini", root)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(cls.tmp, ".gemini", root),
                                ignore=shutil.ignore_patterns("brain", "log", "builtin", "*.pb"))
        # The newer sources: copied (several are SQLite) and small.
        for d in (".factory", os.path.join(".config", "manicode"), ".cline", ".hermes",
                  os.path.join(".local", "share", "goose"), ".openclaw", os.path.join(".local", "share", "kilo"),
                  ".kimi", ".qwen", ".grok", ".zcode", ".dsh"):
            if os.path.isdir(os.path.join(SNAP, d)):
                shutil.copytree(os.path.join(SNAP, d), os.path.join(cls.tmp, d), symlinks=True)
        oc = os.path.join(SNAP, ".local", "share", "opencode")
        if os.path.isdir(oc):
            dst = os.path.join(cls.tmp, ".local", "share", "opencode")
            os.makedirs(dst, exist_ok=True)
            for name in ("opencode.db", "opencode.db-wal"):
                if os.path.exists(os.path.join(oc, name)):
                    shutil.copy(os.path.join(oc, name), os.path.join(dst, name))
        since = traces.local_midnight(cls.exp["since"])
        y, m, d = [int(x) for x in cls.exp["until"].split("-")]
        until = time.mktime((y, m, d + 1, 0, 0, 0, 0, 0, -1))
        cls.loaded = traces.load(cls.tmp, since, until)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        if cls._tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = cls._tz
        time.tzset()

    def ours(self, harness):
        out = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "cache_write_1h": 0, "usd": 0.0}
        for c in self.loaded.window_calls:
            if c.harness != harness:
                continue
            out["input"] += c.input
            # ccusage counts reasoning separately from output for these; the others include it.
            out["output"] += c.output - (c.reasoning if harness in ("opencode", "gemini", "antigravity", "droid",
                                                                   "kilo", "qwen") else 0)
            out["cache_read"] += c.cache_read
            out["cache_write"] += c.cw5 + c.cw1h
            out["cache_write_1h"] += c.cw1h
            out["usd"] += c.usd or 0.0
        return out

    def check_tokens(self, harness):
        exp = self.exp["harnesses"].get(harness)
        if exp is None:
            self.skipTest("no reference numbers for %s" % harness)
        got = self.ours(harness)
        for k in ("input", "output", "cache_read", "cache_write", "cache_write_1h"):
            if k not in exp:
                continue
            e, g = exp[k], got[k]
            if e == 0:
                self.assertEqual(g, 0, "%s %s" % (harness, k))
            else:
                self.assertLessEqual(abs(g - e) / float(e), TOLERANCE,
                                     "%s %s: ours %d vs reference %d" % (harness, k, g, e))
        return got

    def test_claude_code_tokens_and_dollars(self):
        got = self.check_tokens("claude_code")
        # Dollars to the cent: same list prices incl. 1-hour writes and the Haiku 5.5 long-context rate.
        self.assertEqual(round(got["usd"], 2), round(self.exp["harnesses"]["claude_code"]["usd"], 2))

    def test_codex_tokens(self):
        self.check_tokens("codex")

    def test_opencode_tokens(self):
        self.check_tokens("opencode")

    def test_pi_tokens(self):
        self.check_tokens("pi")

    def test_gemini_tokens(self):
        self.check_tokens("gemini")

    def test_antigravity_tokens(self):
        self.check_tokens("antigravity")

    def test_amp_tokens(self):
        self.check_tokens("amp")

    def test_copilot_tokens(self):
        self.check_tokens("copilot")

    def test_newer_sources_tokens(self):
        for h in ("droid", "codebuff", "cline", "hermes", "goose", "openclaw", "kilo", "kimi", "qwen", "grok",
                  "zcode", "dsh"):
            if h in self.exp["harnesses"]:
                with self.subTest(harness=h):
                    self.check_tokens(h)

    def test_codex_all_time_incl_compressed_logs(self):
        exp = self.exp.get("codex_all_time")
        if exp is None:
            self.skipTest("no all-time Codex numbers")
        L = traces.load(self.tmp, 0.0 + traces.LOOKBACK_S, time.time() + 86400, harnesses=["codex"])
        got = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        for c in L.window_calls:
            got["input"] += c.input
            got["output"] += c.output
            got["cache_read"] += c.cache_read
            got["cache_write"] += c.cw5 + c.cw1h
        for k, g in got.items():
            e = exp[k]
            self.assertLessEqual(abs(g - e) / float(e or 1), TOLERANCE, "codex all-time %s: ours %d vs reference %d" % (k, g, e))
        self.assertEqual(L.quality.zst_skipped, 0)


if __name__ == "__main__":
    unittest.main()
