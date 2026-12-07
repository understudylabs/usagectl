"""`usagectl statusline`: synthetic transcripts only."""
import io
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import SECRET, Home, epoch, iso, pin_tz  # noqa: E402

from usagectl import cli, statusline  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAY = "2026-12-05"


def setUpModule():
    pin_tz()


def call(mid, mm=0, ss=0, ttl="5m", model="claude-opus-5-5", ctx=100000, **kw):
    """An assistant reply at 12:mm:ss whose prompt + output is `ctx` tokens."""
    w = 9000
    return Home.cc_assistant(iso(DAY, 12, mm, ss), mid, model=model, cr=ctx - w - 1000, out=1000,
                             cw5=0 if ttl == "1h" else w, cw1h=w if ttl == "1h" else 0, ttl=ttl, **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.h = Home()
        self.path = self.h.cc_file()

    def tearDown(self):
        self.h.cleanup()

    def write(self, lines):
        self.h.write_lines(self.path, lines)

    def stdin(self, model="claude-opus-5-5", **extra):
        d = {"session_id": "sess-1", "transcript_path": self.path, "cwd": "/Users/tester/repo",
             "model": {"id": model, "display_name": "Opus"}, "workspace": {"current_dir": "/Users/tester/repo"}}
        d.update(extra)
        return json.dumps(d)

    def line(self, hh, mm, ss=0, env=None, **kw):
        return statusline.render(self.stdin(**kw), now=epoch(DAY, hh, mm, ss), env=env or {})


class WarmColdTest(Base):
    def test_5m_warm_then_cold(self):
        self.write([Home.cc_user(iso(DAY, 11, 59)), call("m1")])
        self.assertEqual(self.line(12, 3), "ctx 100k · cache warm till 12:05")
        self.assertEqual(self.line(12, 6),
                         "ctx 100k · cache cold · next msg rewrites ≈$0.50 · /compact or /clear first")

    def test_1h_warm_then_cold(self):
        self.write([Home.cc_user(iso(DAY, 11, 59)), call("m1", ttl="1h")])
        self.assertEqual(self.line(12, 50), "ctx 100k · cache warm till 13:00")
        self.assertEqual(self.line(13, 1),
                         "ctx 100k · cache cold · next msg rewrites ≈$0.80 · /compact or /clear first")

    def test_ttl_from_cache_write_when_not_requested(self):
        self.write([call("m1", ttl=None)])     # no promptCacheRequested, 5m write
        self.assertEqual(self.line(12, 4), "ctx 100k · cache warm till 12:05")

    def test_reply_over_several_lines_uses_its_first_timestamp(self):
        self.write([Home.cc_user(iso(DAY, 11, 50)), call("m0"), Home.cc_user(iso(DAY, 12, 0, 30)),
                    call("m1", mm=1), call("m1", mm=3)])
        # m1 started at 12:01, its last line is 12:03: the cache was refreshed at the start
        self.assertEqual(self.line(12, 5), "ctx 100k · cache warm till 12:06")

    def test_later_lines_without_usage_are_skipped(self):
        self.write([call("m1"), Home.cc_user(iso(DAY, 12, 1)),
                    {"type": "assistant", "timestamp": iso(DAY, 12, 2), "message": {"id": "m2", "content": []}},
                    {"type": "system", "subtype": "turn_duration", "timestamp": iso(DAY, 12, 2)}])
        self.assertEqual(self.line(12, 3), "ctx 100k · cache warm till 12:05")

    def test_sidechain_and_synthetic_calls_are_ignored(self):
        side = call("s1", mm=4, ctx=5000)
        side["isSidechain"] = True
        synth = call("x1", mm=4, model="<synthetic>")
        self.write([call("m1"), side, synth])
        self.assertEqual(self.line(12, 4), "ctx 100k · cache warm till 12:05")

    def test_model_switch_is_cold(self):
        self.write([call("m1")])
        self.assertEqual(self.line(12, 1, model="claude-sonnet-5-5"),
                         "ctx 100k · model changed · next msg rewrites ≈$0.25 · /compact or /clear first")

    def test_model_id_variants_match(self):
        self.write([call("m1")])
        self.assertEqual(self.line(12, 1, model="claude-opus-5-5[1m]"), "ctx 100k · cache warm till 12:05")

    def test_large_context_hint(self):
        self.write([call("m1", ctx=412000)])
        self.assertEqual(self.line(12, 1), "ctx 412k · cache warm till 12:05 · big chat, re-read ≈$0.08/msg")
        self.assertEqual(self.line(12, 9),
                         "ctx 412k · cache cold · next msg rewrites ≈$2.06 · /compact or /clear first")

    def test_compaction_boundary(self):
        self.write([call("m1", ttl="1h", ctx=600000),
                    {"type": "system", "subtype": "compact_boundary", "timestamp": iso(DAY, 12, 2),
                     "content": "Conversation compacted " + SECRET,
                     "compactMetadata": {"trigger": "manual", "preTokens": 600000, "postTokens": 30000}},
                    Home.cc_user(iso(DAY, 12, 2), text="summary " + SECRET)])
        self.assertEqual(self.line(12, 3), "ctx 30k · just compacted · next msg writes ≈$0.24")
        # a call after the boundary is the new state
        self.write([call("m2", mm=4, ttl="1h", ctx=40000)])
        self.assertEqual(self.line(12, 5), "ctx 40k · cache warm till 13:04")

    def test_compaction_without_post_tokens(self):
        self.write([call("m1"), {"type": "system", "subtype": "compact_boundary", "timestamp": iso(DAY, 12, 2)}])
        self.assertEqual(self.line(12, 3), "just compacted · next msg starts a fresh cache")

    def test_unknown_model_shows_tokens_only(self):
        self.write([call("m1", model="claude-mystery-9", ctx=300000)])
        kw = {"model": "claude-mystery-9"}
        self.assertEqual(self.line(12, 1, **kw), "ctx 300k · cache warm till 12:05 · big chat, /clear between tasks")
        self.assertEqual(self.line(12, 9, **kw),
                         "ctx 300k · cache cold · next msg rewrites it all · /compact or /clear first")
        self.assertNotIn("$", self.line(12, 9, **kw))


class FailQuietTest(Base):
    def test_malformed_lines(self):
        bad_usage = call("m2", mm=2)
        bad_usage["message"]["usage"]["input_tokens"] = "lots"
        self.write([call("m1"), "{not json", "[1, 2]", '"usage" but not json', "\x00\xff garbage",
                    bad_usage, {"type": "assistant", "message": "nope", "usage": 3},
                    {"type": "assistant", "timestamp": "yesterday", "message": {"id": "m3", "usage": {}}},
                    '{"type":"assistant","message":{"id":"m4","usage":{"input_tokens":5'])   # torn last line
        self.assertEqual(self.line(12, 3), "ctx 100k · cache warm till 12:05")

    def test_no_usage_anywhere(self):
        self.write([Home.cc_user(iso(DAY, 12)), "{bad"])
        self.assertEqual(self.line(12, 3), "")
        cw = {"current_usage": {"input_tokens": 10, "cache_read_input_tokens": 141990,
                                "cache_creation_input_tokens": 0, "output_tokens": 0}}
        self.assertEqual(self.line(12, 3, context_window=cw), "ctx 142k")

    def test_bad_input(self):
        for raw in ("", "not json", "[]", "null", '{"transcript_path": 7}', '{"transcript_path": "/no/such/file"}',
                    json.dumps({"transcript_path": os.path.dirname(self.path)}), b"\xff\xfe{"):
            self.assertEqual(statusline.render(raw, now=0, env={}), "", raw)

    def test_empty_file(self):
        self.write([])
        self.assertEqual(self.line(12, 0), "")

    def test_never_prints_content_and_fits_80(self):
        self.write([call("m1", model="claude-mystery-9", ctx=1234567)])
        for model in ("claude-mystery-9", "claude-opus-5-5", "claude-fable-5-2"):
            for mm in (1, 30):
                out = self.line(12, mm, model=model)
                self.assertNotIn(SECRET, out)
                self.assertNotIn("answer", out)
                self.assertLessEqual(len(out), 80, out)
                self.assertTrue(out.startswith("ctx 1.2M"), out)

    def test_narrow_terminal_drops_hints(self):
        self.write([call("m1")])
        out = self.line(12, 9, env={"COLUMNS": "60"})
        self.assertEqual(out, "ctx 100k · cache cold · next msg rewrites ≈$0.50")


class LargeFileTest(Base):
    """The tail read must not read the whole transcript."""

    def counting_open(self):
        counter = {"bytes": 0}

        class Counting(object):
            def __init__(self, fh):
                self.fh = fh

            def read(self, n=-1):
                b = self.fh.read(n)
                counter["bytes"] += len(b)
                return b

            def __getattr__(self, name):
                return getattr(self.fh, name)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.fh.close()

        return counter, lambda p, mode="rb": Counting(open(p, mode))

    def big(self, mb, tail):
        filler = json.dumps(Home.cc_user(iso(DAY, 11), text="x" * 4000)) + "\n"
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(filler * (mb * 1024 * 1024 // len(filler)))
        self.write(tail)
        return os.path.getsize(self.path)

    def test_last_call_near_end_reads_one_chunk(self):
        size = self.big(12, [call("m1"), Home.cc_user(iso(DAY, 12, 1))])
        counter, opener = self.counting_open()
        out = statusline.render(self.stdin(), now=epoch(DAY, 12, 2), env={}, opener=opener)
        self.assertEqual(out, "ctx 100k · cache warm till 12:05")
        self.assertLessEqual(counter["bytes"], statusline.FIRST_READ)
        self.assertGreater(size, 40 * statusline.FIRST_READ)

    def test_no_call_reads_at_most_the_cap(self):
        size = self.big(12, [])
        counter, opener = self.counting_open()
        out = statusline.render(self.stdin(), now=epoch(DAY, 12, 2), env={}, opener=opener)
        self.assertEqual(out, "")
        self.assertLessEqual(counter["bytes"], statusline.MAX_READ)
        self.assertLess(counter["bytes"], size)

    def test_call_further_back_is_found(self):
        self.write([call("m1")])
        filler = json.dumps(Home.cc_user(iso(DAY, 12, 1), text="y" * 4000)) + "\n"
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(filler * (2 * 1024 * 1024 // len(filler)))     # 2 MB of later user lines
        counter, opener = self.counting_open()
        out = statusline.render(self.stdin(), now=epoch(DAY, 12, 2), env={}, opener=opener)
        self.assertEqual(out, "ctx 100k · cache warm till 12:05")
        self.assertLessEqual(counter["bytes"], os.path.getsize(self.path))


class CliTest(Base):
    def run_cli(self, argv, stdin):
        out, err = io.StringIO(), io.StringIO()
        rc = cli.main(argv, now=epoch(DAY, 12, 3), out=out, err=err, env={}, stdin=stdin)
        return rc, out.getvalue(), err.getvalue()

    def test_statusline_reads_stdin(self):
        self.write([call("m1")])
        rc, out, err = self.run_cli(["statusline"], io.StringIO(self.stdin()))
        self.assertEqual((rc, out, err), (0, "ctx 100k · cache warm till 12:05\n", ""))

    def test_bad_stdin_prints_nothing_and_exits_0(self):
        rc, out, err = self.run_cli(["statusline"], io.StringIO("{oops"))
        self.assertEqual((rc, out, err), (0, "", ""))

    def test_print_config(self):
        rc, out, _ = self.run_cli(["statusline", "--print-config"], io.StringIO(""))
        self.assertEqual(rc, 0)
        cfg = json.loads(out)["statusLine"]
        self.assertEqual(cfg["type"], "command")
        self.assertTrue(cfg["command"].endswith("statusline"), cfg["command"])

    def test_print_config_command_per_install(self):
        root = self.h.root
        uv_tool = os.path.join(root, ".local", "share", "uv", "tools", "usagectl", "bin", "usagectl")
        pipx = os.path.join(root, ".local", "pipx", "venvs", "usagectl", "bin", "usagectl")
        uvx = os.path.join(root, ".cache", "uv", "archive-v0", "abc123", "bin", "usagectl")
        for target in (uv_tool, pipx, uvx):
            os.makedirs(os.path.dirname(target))
            open(target, "w").close()
        link = os.path.join(root, ".local", "bin", "usagectl")
        os.makedirs(os.path.dirname(link))
        for target, kept in ((uv_tool, True), (pipx, True), (uvx, False)):
            if os.path.lexists(link):
                os.remove(link)
            os.symlink(target, link)
            cmd = cli._statusline_command(which=lambda name: link)
            if kept:
                self.assertEqual(cmd, link + " statusline", target)    # the PATH entry, not its realpath
            else:
                self.assertTrue(cmd.startswith("PYTHONPATH="), cmd)
                self.assertTrue(cmd.endswith(" -m usagectl statusline"), cmd)
        self.assertTrue(cli._statusline_command(which=lambda name: None).startswith("PYTHONPATH="))
        self.assertTrue(cli._statusline_command(which=lambda name: uvx).startswith("PYTHONPATH="))

    def test_subprocess_never_tracebacks(self):
        env = dict(os.environ, PYTHONPATH=ROOT)
        for raw in ("", "{", json.dumps({"transcript_path": "/no/such"})):
            p = subprocess.run([sys.executable, "-m", "usagectl", "statusline"], input=raw.encode(),
                               capture_output=True, env=env, cwd=ROOT, timeout=30)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, b"", b""), raw)


if __name__ == "__main__":
    unittest.main()
