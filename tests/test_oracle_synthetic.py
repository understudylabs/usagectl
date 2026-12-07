"""Our adapters vs ccusage 20.1.2 on the synthetic home (tests/oracle/synthetic.py).

For harnesses with no real traces on the reference Mac (Gemini CLI,
Antigravity, Amp, Copilot CLI, and the twelve sources in
tests/oracle/synthetic_sources.py). ccusage's numbers were written by
tests/oracle/make_synthetic_expected.py (Docker, offline) and committed, so
this runs in CI. Every token class must match exactly. Where ccusage reports
reasoning outside `outputTokens` (and inside its total: Gemini CLI,
Antigravity, Droid thinking, Kilo Code, Qwen Code thoughts), our output minus
reasoning is compared with its output; the others count reasoning inside
output on both sides.
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "oracle"))

import synthetic  # noqa: E402
from synth import pin_tz  # noqa: E402

from usagectl import traces  # noqa: E402

EXPECTED = os.path.join(HERE, "oracle", "reference-synthetic.json")

# Dollars agree where both price tables hold the same list prices. The others
# differ by price source, on purpose: ccusage prices gemini-2.5-pro at
# $0.75/$3.75 per 1M with no long-context tier (Google listed $1.25/$10 for
# prompts <= 200K); DeepSeek, Kimi, Qwen, GLM and Grok models by their
# first-party or LiteLLM rows, where our table uses OpenRouter list prices.
DOLLARS_MATCH = ("antigravity", "amp", "copilot", "cline", "codebuff", "droid", "goose", "hermes", "kilo",
                 "openclaw")
REASONING_OUTSIDE_OUTPUT = ("gemini", "antigravity", "droid", "kilo", "qwen")


class SyntheticOracleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pin_tz()
        with open(EXPECTED) as fh:
            cls.exp = json.load(fh)["harnesses"]
        cls.h = synthetic.build()
        cls.loaded = traces.load(cls.h.root, traces.local_midnight(synthetic.SINCE),
                                 traces.local_midnight(synthetic.UNTIL))

    @classmethod
    def tearDownClass(cls):
        cls.h.cleanup()

    def ours(self, harness):
        out = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0, "usd": 0.0}
        for c in self.loaded.window_calls:
            if c.harness != harness:
                continue
            out["input"] += c.input
            out["output"] += c.output - (c.reasoning if harness in REASONING_OUTSIDE_OUTPUT else 0)
            out["cache_read"] += c.cache_read
            out["cache_write"] += c.cw5 + c.cw1h
            out["total"] += c.tokens
            out["usd"] += c.usd or 0.0
        return out

    def test_every_token_class_matches_the_reference(self):
        for harness in sorted(synthetic.HARNESSES):
            got, exp = self.ours(harness), self.exp[harness]
            for k in ("input", "output", "cache_read", "cache_write", "total"):
                self.assertEqual(got[k], exp[k], "%s %s" % (harness, k))
            self.assertGreater(got["total"], 0, harness)

    def test_every_new_source_is_checked(self):
        self.assertEqual(set(synthetic.HARNESSES), set(self.exp))
        # ccusage 20.1.2 reads none of Roo Code, OpenHands, Zed or OpenTelemetry (tests/test_sources_more.py).
        beyond = {"roo", "openhands", "zed", "vibe", "otel"}
        self.assertEqual(set(synthetic.HARNESSES),
                         set(traces.HARNESS_LABELS) - {"claude_code", "codex", "opencode", "pi"} - beyond)

    def test_every_model_is_priced(self):
        self.assertEqual(self.loaded.quality.unpriced, {})

    def test_dollars_match_where_prices_agree(self):
        for harness in DOLLARS_MATCH:
            self.assertAlmostEqual(self.ours(harness)["usd"], self.exp[harness]["usd"], delta=1e-6, msg=harness)


if __name__ == "__main__":
    unittest.main()
