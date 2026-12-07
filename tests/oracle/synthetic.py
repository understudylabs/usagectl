"""A synthetic home for the harnesses this Mac has no real traces of.

Built the same way by tests/test_oracle_synthetic.py (our numbers) and by
tests/oracle/make_synthetic_expected.py (ccusage 20.1.2's numbers, run
offline in Docker and committed as reference-synthetic.json). Every value here
is made up. Cases where we deliberately differ from ccusage are left out and
tested on their own (see the adapter tests).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from synth import Home, ag_generation, ag_step, ag_usage, epoch, iso  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import synthetic_sources  # noqa: E402

# harness -> (folders under HOME mounted read-only, ccusage command)
HARNESSES = {
    "gemini": ((".gemini/tmp",), "gemini"),
    "antigravity": ((".gemini/antigravity-cli",), "antigravity"),
    "amp": ((".local/share/amp",), "amp"),
    "copilot": ((".copilot",), "copilot"),
}
HARNESSES.update(synthetic_sources.HARNESSES)
SINCE, UNTIL = "2026-11-01", "2026-12-31"


def build_gemini(h):
    h.gemini_file([
        Home.gemini_meta("gem-1"),
        {"id": "u1", "timestamp": iso("2026-12-01", 10), "type": "user", "content": "hi"},
        Home.gemini_msg(iso("2026-12-01", 10, 1), "g1", inp=15000, out=200, cached=10000, thoughts=900, tool=7),
        Home.gemini_msg(iso("2026-12-01", 10, 2), "g2", model="gemini-3.8-flash", inp=4000, out=50, cached=1000,
                        total=5050),                                  # input already excludes cached
        dict(Home.gemini_msg(iso("2026-12-01", 10, 3), "g3", inp=300000, out=900, cached=250000), model=None),
        Home.gemini_msg(iso("2026-12-01", 10, 3), "g3", inp=300000, out=1200, cached=250000, thoughts=10),
    ])
    h.gemini_file([Home.gemini_meta("child-1", kind="subagent"),
                   Home.gemini_msg(iso("2026-12-02", 9), "s1", model="gemini-3.5-flash", inp=800, out=40)],
                  name="child-1.jsonl", parent="gem-1")
    h.gemini_file(dict(Home.gemini_meta("gem-2"), messages=[
        {"id": "u2", "timestamp": iso("2026-12-03", 9), "type": "user", "content": "x"},
        Home.gemini_msg(iso("2026-12-03", 9, 1), "g9", model="gemini-2.5-pro", inp=2000, out=100, cached=500,
                        thoughts=30),
    ]), project="0" * 8, name="session-2026-12-03T09-00-ffff0000.json", root=None)


def build_antigravity(h):
    t = epoch("2026-12-02", 14)
    gens = [
        # generation 0 + the two steps it produced: same call, merged; one mirror retry, one real retry
        (0, ag_generation(ag_usage(inp=1200, total_out=300, cr=8000, reasoning=100, visible=200,
                                   response_id="resp-a"), ts=t, display="Gemini 3.8 Flash (High)",
                          retries=[ag_usage(inp=1200, total_out=300, cr=8000, reasoning=100, visible=200,
                                            response_id="resp-a"),
                                   ag_usage(inp=1100, total_out=20, cr=8000, response_id="resp-a-retry")],
                          steps=[0, 1])),
        # generation without its own timestamp: dated by the trajectory
        (1, ag_generation(ag_usage(model_enum=1402, inp=50, total_out=500, cw=30000, cr=0,
                                   message_id="msg-b"))),
        # enum-only model id, output split missing (total < visible + reasoning)
        (2, ag_generation(ag_usage(model_enum=1035, inp=400, total_out=10, cr=40000, reasoning=15, visible=20,
                                   provider_id="prov-c"), ts=t + 120)),
    ]
    steps = [
        (0, ag_step(ag_usage(inp=1200, total_out=320, cr=8000, reasoning=100, visible=220,
                             response_id="resp-a"), ts=t + 1, model_enum=1318)),
        (1, ag_step(ts=t + 2)),
        (5, ag_step(ag_usage(inp=70, total_out=7, cr=900), ts=t + 300, model="Gemini 3.1 Pro (High)")),
    ]
    h.antigravity_db("conv-a", gens=gens, steps=steps, trajectory_ts=t - 60)
    h.antigravity_db("conv-b", gens=[(0, ag_generation(ag_usage(inp=10, total_out=5, response_id="resp-z"),
                                                        ts=t + 3600, model="gemini-pro-default"))])
    h.antigravity_summaries([("conv-a", "/Users/tester/repo", None, "cli"),
                             ("conv-b", "/Users/tester/repo", "conv-a", "cli")])


def build_amp(h):
    d = "2026-12-03"
    h.amp_thread({"id": "T-ledger", "usageLedger": {"events": [
        Home.amp_event("e1", iso(d, 9), inp=1000, out=200, to=1),
        Home.amp_event("e2", iso(d, 9, 5), model="gpt-6.1-sol", inp=700, out=150, to=3),
        Home.amp_event("e3", iso(d, 9, 9), inp=300, out=70),                     # no billed message: no cache
        Home.amp_event("e4", iso(d, 9, 10), inp=10, out=1, total=11, to=5),       # message has no usage
    ]}, "messages": [
        Home.amp_message(0, role="user"),
        # message-level input/output are ignored when a ledger exists
        Home.amp_message(1, {"inputTokens": 9999, "outputTokens": 9999, "cacheCreationInputTokens": 300,
                             "cacheReadInputTokens": 4000}),
        Home.amp_message(3, {"cacheReadInputTokens": 2500}),
        Home.amp_message(5),
    ]})
    h.amp_thread({"id": "T-messages", "usageLedger": {}, "messages": [
        Home.amp_message(0, {"model": "claude-sonnet-5-5", "inputTokens": 7777, "outputTokens": 7777,
                             "timestamp": iso(d, 10)}, role="user"),                # user usage is ignored
        Home.amp_message(2, {"model": "claude-haiku-5-5", "inputTokens": 900, "outputTokens": 400,
                             "cacheCreationInputTokens": 200, "cacheReadInputTokens": 7000,
                             "timestamp": iso(d, 10, 1)}),
        Home.amp_message(4, {"inputTokens": 600, "outputTokens": 100, "cacheReadInputTokens": 3000},
                         model="claude-opus-5-5", timestamp=iso(d, 10, 2)),
        Home.amp_message(6, {"model": "claude-opus-5-5", "inputTokens": 0, "outputTokens": 0,
                             "timestamp": iso(d, 10, 3)}),
    ]})


def build_copilot(h):
    d = "2026-12-04"
    rec = Home.copilot_record
    h.copilot_session("ses-r", [
        Home.copilot_start(iso(d, 8), "ses-r"),
        rec(iso(d, 8, 1), "r1", inp=1200, out=80, cr=1000, cw=100, reasoning=20, source="ses-r", seq=1),
        {"type": "session.usage_checkpoint", "id": "cp1", "timestamp": iso(d, 8, 2),
         "data": {"totalNanoAiu": 4000000000, "usageAccountingWatermarks": {"ses-r": 1}}},
        rec(iso(d, 8, 5), "r2", model="gpt-5.4", inp=300, out=40, cr=200, source="ses-r", seq=2),
        rec(iso(d, 8, 9), "r3", model="claude-sonnet-4.6-1m", inp=500, out=60, cr=400, cw=50,
            source="ses-r", seq=3, sub=True),
        Home.copilot_shutdown(iso(d, 9), "sd-r", {"claude-sonnet-4.6": (9999, 999, 0, 0, 0, 9)},
                              watermarks={"ses-r": 3}),
    ], client="cli")
    # a resumed session that copied the first call of ses-r into its own file
    h.copilot_session("ses-copy", [
        Home.copilot_start(iso(d, 10), "ses-copy"),
        rec(iso(d, 8, 1), "r1-copy", inp=1200, out=80, cr=1000, cw=100, reasoning=20, source="ses-r", seq=1),
        rec(iso(d, 10, 1), "c1", inp=100, out=10, source="ses-copy", seq=1),
    ])
    # an older session: cumulative shutdowns only, resumed once
    h.copilot_session("ses-old", [
        Home.copilot_start(iso("2026-12-02", 8), "ses-old"),
        Home.copilot_shutdown(iso("2026-12-02", 9), "sd-1", {"claude-opus-4.6-1m": (100, 50, 10, 20, 5, 1)}),
        Home.copilot_shutdown(iso("2026-12-03", 9), "sd-2", {"claude-opus-4.6-1m": (200, 80, 20, 30, 10, 3),
                                                             "gpt-5.4": (50, 5, 0, 0, 0, 1)}),
    ])
    # shutdown before the first usage record counts; the one after it does not
    h.copilot_session("ses-mixed", [
        Home.copilot_shutdown(iso("2026-12-01", 9), "sd-m1", {"claude-sonnet-4.6": (500, 40, 300, 100, 0, 2)}),
        rec(iso("2026-12-01", 23), "m1", inp=250, out=30, cr=200, source="ses-mixed", seq=1),
        Home.copilot_shutdown(iso("2026-12-02", 1), "sd-m2", {"claude-sonnet-4.6": (750, 70, 500, 100, 0, 3)}),
    ])


def build(root=None):
    h = Home()
    if root:
        h.cleanup()
        h.root = root
        os.makedirs(root, exist_ok=True)
    build_gemini(h)
    build_antigravity(h)
    build_amp(h)
    build_copilot(h)
    synthetic_sources.build_all(h.root)
    return h
