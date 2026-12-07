"""Model names that do not name a priced model on their own: a bare gateway
alias (opencode `claude-sonnet`) and an Antigravity placeholder enum that only
a sibling record of the same conversation names. Synthetic traces only."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import SECRET, Home, ag_generation, ag_step, ag_usage, epoch, pin_tz, render  # noqa: E402

from usagectl import traces  # noqa: E402

DAY = "2026-12-03"


def setUpModule():
    pin_tz()


def load(home):
    return traces.load(home.root, traces.local_midnight("2026-12-01"), traces.local_midnight("2026-12-05"))


def opencode_msg(ts_ms, model="claude-sonnet", provider="litellm", inp=0, out=0, cr=0):
    return {"model": {"id": model, "providerID": provider, "variant": "default"},
            "time": {"created": ts_ms}, "tokens": {"input": inp, "output": out, "reasoning": 0,
                                                   "cache": {"read": cr, "write": 0}}}


class BareSonnetAliasTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()
        ms = int(epoch(DAY) * 1000)
        self.h.opencode_db([("m1", "ses-1", ms, opencode_msg(ms, inp=20000, out=40, cr=1000)),
                            ("m2", "ses-1", ms + 2000, opencode_msg(ms + 2000, inp=21000, out=30))])

    def tearDown(self):
        self.h.cleanup()

    def test_priced_as_the_current_sonnet_and_marked_as_an_assumption(self):
        L = load(self.h)
        a, b = L.window_calls
        self.assertEqual((a.model, b.model), ("claude-sonnet-5-5", "claude-sonnet-5-5"))
        self.assertAlmostEqual(a.usd, (20000 * 2.0 + 40 * 10.0 + 1000 * 0.1) / 1e6, places=12)
        self.assertAlmostEqual(b.usd, (21000 * 2.0 + 30 * 10.0) / 1e6, places=12)
        self.assertEqual(L.quality.unpriced, {})
        p = L.quality.priced_as["claude-sonnet"]
        self.assertEqual((p["model"], p["label"], p["calls"]), ("claude-sonnet-5-5", "Sonnet 5.5", 2))
        self.assertTrue(p["assumption"])

    def test_footer_and_json(self):
        argv = ["daily", "--since", "2026-12-01", "--until", "2026-12-04"]
        out = render(self.h.root, argv)[1]
        self.assertNotIn("unpriced", out)
        self.assertNotIn("Assumed", out)                 # -v only
        out = render(self.h.root, argv + ["-v"])[1]
        self.assertIn("Assumed: claude-sonnet priced as Sonnet 5.5 (2 calls)", " ".join(out.split()))
        self.assertIn("Sonnet 5.5", out)
        q = json.loads(render(self.h.root, argv + ["--json"])[1])["quality"]
        self.assertEqual(q["unpriced_calls"], 0)
        self.assertEqual(q["priced_as"]["claude-sonnet"]["model"], "claude-sonnet-5-5")
        self.assertEqual(q["priced_as"]["claude-sonnet"]["calls"], 2)
        self.assertNotIn(SECRET, out)


class AliasEntryTest(unittest.TestCase):
    def prices(self, models):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "prices.json")
        with open(p, "w") as fh:
            json.dump({"fetched_at": "2026-12-06", "models": models}, fh)
        self.addCleanup(lambda: (os.remove(p), os.rmdir(d)))
        return traces.Prices(p)

    def test_dated_alias_follows_the_target_in_force_that_day(self):
        prices = self.prices({
            "old": {"label": "Old", "input": 1.0, "output": 2.0},
            "new": {"label": "New", "input": 3.0, "output": 4.0},
            "bare": {"alias": "old", "dated": [{"from": "2026-12-02", "alias": "new"}]},
        })
        before = traces.Call("x", "1", epoch("2026-12-01"), "bare", input=1000000)
        after = traces.Call("x", "2", epoch("2026-12-03"), "bare", input=1000000)
        self.assertEqual(prices.alias("bare", before.ts), ("old", None))
        self.assertEqual(prices.alias("bare", after.ts), ("new", None))
        self.assertAlmostEqual(sum(prices.price(before)), 1.0, places=9)
        self.assertAlmostEqual(sum(prices.price(after)), 3.0, places=9)

    def test_alias_to_a_missing_model_stays_unpriced(self):
        prices = self.prices({"bare": {"alias": "nowhere"}})
        self.assertIsNone(prices.alias("bare"))
        self.assertIsNone(prices.price(traces.Call("x", "1", epoch(DAY), "bare", input=10)))


class AntigravityPlaceholderTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_placeholder_enum_takes_the_model_its_conversation_names(self):
        # Enum 1999 (placeholder m999) has no mapping; the generation names it.
        t = epoch(DAY, 9)
        self.h.antigravity_db("conv-1", gens=[(0, ag_generation(
            ag_usage(model_enum=1999, inp=18000, total_out=28, cr=13000, reasoning=25, visible=3, response_id="r2"),
            model="gemini-4-neon", model_enum=1999, steps=[2]))],
            steps=[(1, ag_step(ag_usage(model_enum=1999, inp=7600, total_out=28, cr=8000, reasoning=25, visible=3,
                                        response_id="r1"), ts=t)),
                   (2, ag_step(ag_usage(model_enum=1999, inp=18000, total_out=28, cr=13000, reasoning=25, visible=3,
                                        response_id="r2"), ts=t + 2))])
        L = load(self.h)
        self.assertEqual([c.model for c in L.window_calls], ["gemini-4-neon", "gemini-4-neon"])
        first = L.window_calls[0]
        self.assertAlmostEqual(first.usd, (7600 * 3.0 + 28 * 15.0 + 8000 * 0.15) / 1e6, places=12)
        self.assertEqual(L.quality.unpriced, {})

    def test_another_conversations_name_is_not_borrowed(self):
        self.h.antigravity_db("conv-1", gens=[(0, ag_generation(ag_usage(model_enum=1999, inp=5, total_out=1),
                                                                model="gemini-4-neon", model_enum=1999,
                                                                ts=epoch(DAY)))])
        self.h.antigravity_db("conv-2", steps=[(0, ag_step(ag_usage(model_enum=1999, inp=7, total_out=1,
                                                                    response_id="r9"), ts=epoch(DAY)))])
        L = load(self.h)
        self.assertEqual(L.quality.unpriced, {"model_placeholder_m999": 1})

    def test_m467_is_gemini_4_neon(self):
        self.h.antigravity_db("conv-1", steps=[(0, ag_step(ag_usage(model_enum=1467, inp=100, total_out=2,
                                                                    response_id="r1"), ts=epoch(DAY)))])
        c, = load(self.h).window_calls
        self.assertEqual(c.model, "gemini-4-neon")
        self.assertIsNotNone(c.usd)

    def test_placeholder_without_tokens_is_not_a_call(self):
        self.h.antigravity_db("conv-1", steps=[
            (0, ag_step(ag_usage(model_enum=1998, response_id="r0"), ts=epoch(DAY))),
            (1, ag_step(ag_usage(model_enum=1319, inp=10, total_out=1, response_id="r1"), ts=epoch(DAY, 12, 1)))])
        L = load(self.h)
        self.assertEqual(len(L.window_calls), 1)
        self.assertEqual(L.quality.unpriced, {})


if __name__ == "__main__":
    unittest.main()
