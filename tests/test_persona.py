import hashlib
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from unittest.mock import patch
from xml.etree import ElementTree

from usagectl import cli, persona
from usagectl import persona_card as card
from usagectl import persona_copy as words
from usagectl import persona_publish as publisher
from usagectl import persona_sessions as sessions
from usagectl import persona_social as social

NOW = datetime(2026, 7, 1, 12, tzinfo=timezone.utc).timestamp()
UNTRUSTED = "This synthetic session phrase must stay on the device."
SVG_NS = "{http://www.w3.org/2000/svg}"


def write(path, rows, stamp=NOW - 1200):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({"timestamp": stamp, **row}) + "\n" for row in rows), encoding="utf-8")


def claude_user(text, **kwargs):
    return {"type": "user", "message": {"content": text}, **kwargs}


def claude_queued(prompt, mode="prompt", **attachment):
    return {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": mode,
                                                 "prompt": prompt, **attachment}}


def codex_user(text, **kwargs):
    return {"type": "response_item", "payload": {"type": "message", "role": "user",
            "content": [{"type": "input_text", "text": text}]}, **kwargs}


def write_sessions(home, count):
    for index in range(count):
        word = chr(103 + index // 20) + chr(103 + index % 20)
        first = word + " Build a synthetic color picker. " + (UNTRUSTED if index == 0 else "")
        later = "Undo that change and use blue."
        stamp = NOW - 3600 - (index % 80) * 86400
        if index % 2:
            rows = [claude_user(first, entrypoint="sdk-ts"),
                    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Write",
                                                                       "input": {"file_path": "palette.py"}}]}},
                    claude_user(later, timestamp=stamp + 90)]
            folder = home / ".claude/projects/example"
        else:
            rows = [{"type": "session_meta", "payload": {"source": "example-app"}}, codex_user(first),
                    {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                                                           "input": "*** Add File: palette.py\n+synthetic"}},
                    codex_user(later, timestamp=stamp + 90)]
            folder = home / ".codex/sessions"
        write(folder / f"example-{index}.jsonl", rows, stamp)


def scale_rows(svg):
    return [ElementTree.fromstring(svg).find(f"./{SVG_NS}g[@id='scale-{index + 1}']") for index in range(4)]


class Terminal(io.StringIO):
    def isatty(self):
        return True


class PersonaTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.env = {"HOME": str(self.home)}
        self.location = self.home / ".usagectl-persona/claude"

    def command(self, *action, stdin="", terminal=False, agent=None, now=NOW, live=False):
        stream = Terminal(stdin) if terminal else io.StringIO(stdin)
        out, err = io.StringIO(), Terminal() if live else io.StringIO()
        with patch.object(socket, "socket", side_effect=AssertionError("Persona opened a socket")):
            status = cli.main(["persona", *(["--agent", agent] if agent else []), *action], env=self.env,
                              now=now, stdin=stream, out=out, err=err)
        return status, out.getvalue(), err.getvalue()

    def notice(self, agent="claude"):
        status, output, errors = self.command("notice", agent=agent)
        self.assertEqual((status, errors), (0, ""))
        return output

    def test_scan_ignores_legacy_consent_without_reading_it(self):
        self.location.mkdir(parents=True, mode=0o700)
        self.location.parent.chmod(0o700)
        obsolete = self.location / "consent.json"
        obsolete.write_bytes(b"not valid JSON")
        (self.location / "run.json").write_text(json.dumps({"protocol": 3, "summaries": []}))
        write_sessions(self.home, 20)
        self.assertEqual(self.command(agent="claude")[0], 0)
        self.assertFalse((self.location / "run.json").exists())
        self.assertEqual(obsolete.read_bytes(), b"not valid JSON")

    def test_cleaning_legacy_runs_from_every_host_preserves_other_files(self):
        root = self.location.parent
        legacy = []
        preserved = {}
        for host in ("claude", "codex", "local"):
            location = root / host
            location.mkdir(parents=True)
            legacy.extend(location / filename for filename in ("run.json", "progress.json"))
            for filename in ("card.svg", "card.png", "card.json", "consent.json", "publish-preview.json"):
                preserved[location / filename] = filename.encode()
        (root / "published").mkdir()
        preserved[root / "published/test-card.json"] = b"saved publication"
        preserved[root / "recovery-test-card.json"] = b"saved recovery receipt"
        for path, content in preserved.items():
            path.write_bytes(content)
        for path in legacy:
            path.write_text(json.dumps({"summaries": [UNTRUSTED]}))

        persona._remove_legacy_runs(root)
        for path in legacy:
            self.assertFalse(path.exists())
        for path, content in preserved.items():
            self.assertEqual(path.read_bytes(), content)

    @unittest.skipIf(os.name == "nt", "requires symbolic links")
    def test_legacy_run_cleanup_does_not_follow_directory_links(self):
        root = self.location.parent
        outside = self.home / "outside"
        outside.mkdir()
        target = outside / "run.json"
        target.write_text("synthetic data")
        for linked in (root, self.location):
            with self.subTest(folder=linked.name):
                linked.symlink_to(outside, target_is_directory=True)
                persona._remove_legacy_runs(root)
                self.assertEqual(target.read_text(), "synthetic data")
                self.assertFalse((root / "local").exists())
                linked.unlink()
                root.mkdir(exist_ok=True)

    def test_notice_does_not_read_sessions_or_write_state(self):
        with patch.object(sessions, "collect") as collect, patch.object(persona, "_load") as load:
            for host in ("claude", "codex"):
                notice = self.notice(host)
                self.assertIn("Claude Code and Codex messages, tool activity and session metadata", notice)
                self.assertIn("score every typed session", notice)
                self.assertIn("no session text to a model or to Orchestra", notice)
                self.assertIn("its provider can see that result", notice)
                self.assertIn(f"~/.usagectl-persona/{host}/", notice)
                self.assertNotIn("excerpts", notice)
            self.assertNotIn(words.NOTICE_CHAT, self.notice(None))
            collect.assert_not_called()
            load.assert_not_called()
        self.assertFalse(self.location.parent.exists())

    def test_immediate_scan_reports_each_step_without_prompting_when_piped(self):
        write_sessions(self.home, 20)
        for host in (None, "claude", "codex"):
            status, output, err = self.command(agent=host, stdin="Publish anonymously\nPublish\n")
            self.assertEqual(status, 0)
            self.assertIn("PNG:", output)
            self.assertNotIn("\r", err)
            lines = err.splitlines()
            self.assertRegex(lines[0], re.escape(f"{words.READ_STEP:<34}") + r"20 logs \(\d+ s\)$")
            self.assertEqual(lines[1:], [f"{question:<34}✓" for question in words.AXIS_STEPS])
            self.assertFalse((self.location.parent / (host or "local") / "consent.json").exists())

    def test_terminal_progress_uses_a_single_live_bar_and_five_completed_lines(self):
        write_sessions(self.home, 20)
        status, _, err = self.command(agent="claude", live=True)
        self.assertEqual(status, 0)
        self.assertRegex(err, r"\[--------------------\] 0/20 log files")
        self.assertRegex(err, r"\[####################\] 20/20 log files")
        self.assertEqual(err.count("\n"), 5)
        self.assertIn("\r", err)
        completed = [line.rsplit("\r", 1)[-1].rstrip() for line in err.split("\n")[:-1]]
        self.assertEqual(completed[1:], [f"{question:<34}✓" for question in words.AXIS_STEPS])

    def test_twenty_typed_sessions_are_required(self):
        write_sessions(self.home, 19)
        status, out, err = self.command(agent="claude")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("Only 19 typed sessions found; need at least 20", err)
        self.assertFalse((self.location / "card.json").exists())
        write_sessions(self.home, 20)
        self.assertEqual(self.command(agent="claude")[0], 0)

    def test_every_typed_session_scores_the_same_in_all_three_hosts(self):
        write_sessions(self.home, 180)
        outputs, results = [], []
        with patch.object(persona.subprocess, "Popen", side_effect=AssertionError("Unexpected window")):
            for host, seconds in (("claude", 6), ("codex", 1), ("local", 3)):
                with patch.object(persona.report, "monotonic", side_effect=(0, seconds)):
                    if host == "local":
                        status, out, err = self.command(stdin="Don't publish\n", terminal=True)
                    else:
                        status, out, err = self.command(agent=host)
                self.assertEqual(status, 0)
                self.assertIn(f"180 logs ({seconds} s)", err.splitlines()[0])
                self.assertNotIn(UNTRUSTED, out)
                self.assertRegex(out, rf"PNG: ~/\.usagectl-persona/{host}/card\.png\n$")
                location = self.location.parent / host
                saved = location / "card.json"
                self.assertEqual((location / "card.png").read_bytes(), card.png("BPCS"))
                self.assertFalse((location / "scores.json").exists())
                self.assertFalse((location / "progress.json").exists())
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)
                results.append(json.loads(saved.read_text()))
                outputs.append(out[:out.index("PNG: ")].encode("utf-8"))
        self.assertEqual(outputs, [outputs[0]] * 3)
        for text in ("The Violin · BPCS · Strings", "You changed code in 100% of your sessions with tools (180 of 180).",
                     "0% of your sessions were a single request handed over (0 of 180).",
                     "You stepped in during 100% of your multi-message sessions (180 of 180).",
                     "0% of your sessions ran long (0 of 180)."):
            self.assertIn(text.encode("utf-8"), outputs[0])
        self.assertRegex(outputs[0], rb"\npersona \S+ .+ report [0-9a-f]{6}\n\Z")
        self.assertEqual(results, [{"method": card.METHOD, "type": "BPCS", "lines": list(card.REFERENCE_LINES),
                                    "shares": [[180, 180], [0, 180], [180, 180], [0, 180]], "midturn": 100}] * 3)

    def test_finish_restores_the_png_without_rescanning(self):
        write_sessions(self.home, 20)
        status, output, _ = self.command(agent="claude")
        self.assertEqual(status, 0)
        png = self.location / "card.png"
        png.unlink()
        png.symlink_to(self.location / "card.json")
        with patch.object(sessions, "collect") as collect:
            self.assertEqual(self.command("finish", agent="claude"), (0, output, ""))
            collect.assert_not_called()
        self.assertFalse(png.is_symlink())
        self.assertEqual(png.read_bytes(), card.png("BPCS"))

    def test_html_report_uses_saved_scores_and_embeds_the_card_without_remote_assets(self):
        write_sessions(self.home, 20)
        self.assertEqual(self.command(agent="claude")[0], 0)
        path = self.home / "my report.html"
        with patch.object(sessions, "collect", side_effect=AssertionError("report rescanned the logs")):
            self.assertEqual(self.command("report", "--html", str(path), agent="claude"), (0, f"HTML: {path}\n", ""))
        page = path.read_text(encoding="utf-8")
        self.assertIn("<h1>The Violin</h1>", page)
        self.assertIn("You changed code in 100% of your sessions with tools (20 of 20).", page)
        self.assertIn("A typical developer: 55%.", page)
        self.assertIn("<footer>20 sessions you typed in, last 90 days, scored on this laptop.</footer>", page)
        self.assertIn("<figure><svg", page)
        self.assertEqual(page.count('class="track population"'), 4)
        self.assertIn("default-src 'none'", page)
        self.assertNotRegex(page, r"<(?:script|link|img|iframe)\b")
        self.assertNotIn(UNTRUSTED, page)
        self.assertLess(len(page.encode("utf-8")), 512 * 1024)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_terminal_publish_choice_previews_then_opens_editor_directly(self):
        write_sessions(self.home, 20)
        url = social.SHARE_BASE + "/test1"

        def published(fields, pending):
            return {"id": "test1", "url": url, "card": fields, "delete_token": pending["delete_token"]}

        with patch.object(publisher, "publish", side_effect=published) as send, patch.object(
                social, "open_editor", return_value=0) as editor:
            status, output, err = self.command(stdin="Publish with my name\nAvery Example\nPublish\nPost on LinkedIn\n",
                                               terminal=True)
        self.assertEqual(status, 0)
        for sentence in ("You're the Violin (BPCS). Publish your card?", words.PUBLISH_NOTE, words.PROFILE_QUESTION,
                         words.CONFIRM_QUESTION, words.POST_QUESTION):
            self.assertEqual(err.count(sentence), 1)
        for option in (*words.PUBLISH_OPTIONS, *words.CONFIRM_OPTIONS, *words.POST_OPTIONS):
            self.assertIn(option, err)
        sent, _ = send.call_args.args
        preview, _ = json.JSONDecoder().raw_decode(output[output.index("{"):])
        self.assertEqual(preview, sent)
        self.assertEqual(sent["name"], "Avery Example")
        self.assertNotIn("location", sent)
        self.assertIn("Published card: " + url, output)
        editor.assert_called_once()
        self.assertEqual(editor.call_args.args[2], "linkedin")
        self.assertEqual(editor.call_args.kwargs["share_link"], url)

    def test_declining_or_cancelling_publication_does_not_send_or_open_editor(self):
        write_sessions(self.home, 20)
        with patch.object(publisher, "publish") as send, patch.object(social, "open_editor") as editor:
            for reply in ("Don't publish\n", "Publish anonymously\nCancel\n"):
                status, out, err = self.command(stdin=reply, terminal=True)
                self.assertEqual(status, 0)
                self.assertNotIn(words.POST_QUESTION, err)
                self.assertNotIn("Published card:", out)
                if "Cancel" in reply:
                    self.assertIn(words.CONFIRM_QUESTION, err)
                    self.assertNotIn('"name"', out)
            send.assert_not_called()
            editor.assert_not_called()

    def test_publish_choice_is_numbered_and_asks_again_when_unclear(self):
        write_sessions(self.home, 20)
        with patch.object(publisher, "publish") as send, patch.object(social, "open_editor") as editor:
            status, out, err = self.command(stdin="Publish\nmaybe\n3\n", terminal=True)
        self.assertEqual(status, 0)
        for number, option in enumerate(words.PUBLISH_OPTIONS, 1):
            self.assertIn(f"  {number}. {option}\n", err)
        self.assertEqual(err.count("Type 1, 2 or 3: "), 3)
        self.assertEqual(err.count(words.OPTION_AGAIN), 2)
        send.assert_not_called()
        editor.assert_not_called()

    def test_publish_choice_accepts_a_number_or_an_unambiguous_start(self):
        stdin = Terminal("2\npublish w\nDON'T\n\n")
        for expected in (1, 1, 2, None):
            self.assertEqual(persona._choice(stdin, io.StringIO(), "Publish?", words.PUBLISH_OPTIONS), expected)

    @unittest.skipIf(os.name == "nt", "requires POSIX file locks")
    def test_busy_run_does_not_read_logs(self):
        with persona._run_lock(self.location), patch.object(sessions, "collect") as collect:
            self.assertIn(words.BUSY, self.command(agent="claude")[2])
            self.assertIn(words.BUSY, self.command("finish", agent="claude")[2])
            collect.assert_not_called()

    def test_no_controller_score_when_no_session_has_several_messages(self):
        rows = [{"turns": 1, "active_seconds": 30, "interrupts": 0, "redirected": False,
                 "files": {"code": 1}, "tools": {"edit": 1}, "commands": {}}] * 20
        with patch.object(sessions, "collect", return_value=(rows, {})):
            status, out, _ = self.command(agent="claude")
        self.assertEqual(status, 0)
        controller = next(block for block in out.split("\n\n") if words.NOT_MEASURABLE in block)
        self.assertIn("─────────────────────", controller)
        self.assertNotIn("●", controller)
        self.assertEqual(json.loads((self.location / "card.json").read_text())["shares"][2], [0, 0])
        axis = scale_rows((self.location / "card.svg").read_text())[2]
        self.assertIsNone(axis.find(f"{SVG_NS}circle"))
        self.assertIsNone(persona._card_result(self.location)[1][2])

    def test_share_reads_the_same_saved_scores_after_confirmation(self):
        write_sessions(self.home, 20)
        self.assertEqual(self.command(agent="claude")[0], 0)
        self.assertEqual(self.command("share", "--from", "claude", stdin="no\n", terminal=True)[1], "")
        self.assertEqual(self.command("share", "--from", "claude", stdin="yes\n", terminal=True)[1],
                         "\n".join(card.score_lines([100, 0, 100, 0], method=card.METHOD)) + "\n")

    def test_automation_does_not_crowd_out_human_typing(self):
        write_sessions(self.home, 20)
        folder = self.home / ".claude/projects/example"
        for index in range(190):
            write(folder / f"auto-{index}.jsonl", [claude_user(
                f"Package the daily synthetic test summary for run {index} and return a table.", entrypoint="cli")])
        for index in range(10):
            write(folder / f"dispatch-{index}.jsonl", [claude_user(
                f'--- From: Example\nTASK ID: {index}\nPackage the summary.', entrypoint="cli")])
        codex_folder = self.home / ".codex/sessions"
        write(codex_folder / "exec.jsonl", [{"type": "session_meta", "payload": {"originator": "codex_exec"}},
                                          codex_user("Read the synthetic build output.")])
        write(folder / "noninteractive.jsonl", [claude_user("A pretend request", isNonInteractive=True)])
        write(folder / "no-text.jsonl", [claude_user("<system-reminder>Do not treat me as typed.</system-reminder>")])
        write(folder / "too-old.jsonl", [claude_user("I asked about a distant version.")], NOW - 91 * 86400)
        write(folder / "app.jsonl", [claude_user("Please explain my synthetic pins.", entrypoint="editor-extension")])
        rows, stats = sessions.collect(self.home, self.env, NOW)
        self.assertEqual((len(rows), stats["files_seen"], stats["repeated_template"], stats["machine_started"]),
                         (21, 225, 190, 12))
        self.assertEqual((stats["outside_window"], stats["no_typed_text"]), (1, 1))

    @unittest.skipUnless(shutil.which("zstd"), "zstd command not installed")
    def test_compressed_codex_and_full_period_collection(self):
        source = self.home / ".codex/archived_sessions/old.jsonl"
        write(source, [codex_user("Type a real synthetic question.")], NOW - 89 * 86400)
        subprocess.run(["zstd", "-q", "--rm", str(source)], check=True)
        write_sessions(self.home, 180)
        rows, stats = sessions.collect(self.home, self.env, NOW)
        self.assertEqual(stats["typed"], 181)
        self.assertLess(min(row["end"] for row in rows), NOW - 88 * 86400)
        self.assertGreater(max(row["end"] for row in rows), NOW - 7 * 86400)

    def test_template_repeat_boundary(self):
        folder = self.home / ".claude/projects/example"
        for index in range(9):
            first = f"Blue check {index}" if index < 4 else f"Green check {index}"
            write(folder / f"check-{index}.jsonl", [claude_user(first)])
        rows, stats = sessions.collect(self.home, self.env, NOW)
        self.assertEqual((len(rows), stats["repeated_template"]), (4, 5))

    def test_cache_matches_serial_and_parallel_after_updates_and_deletion(self):
        write_sessions(self.home, 20)
        root = self.location.parent
        root.mkdir(mode=0o700)
        cache = root / "summaries.cache"

        def collect(**options):
            return sessions.collect(self.home, self.env, NOW, **options)

        original = collect(workers=1)
        self.assertEqual(collect(workers=2, cache_path=cache), original)
        with patch.dict(sys.modules, {"concurrent.futures.process": None}):
            self.assertEqual(collect(workers=2), original)
        self.assertNotIn(UNTRUSTED.encode(), cache.read_bytes())
        self.assertNotIn(b"build a synthetic color picker", cache.read_bytes())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(cache.stat().st_mode), 0o600)
        with patch.object(sessions, "_parse", side_effect=AssertionError("unchanged log was read")):
            self.assertEqual(collect(workers=1, cache_path=cache), original)

        changed = self.home / ".claude/projects/example/example-1.jsonl"
        write(changed, [claude_user("Read the new synthetic palette."), claude_user("Actually, use orange.")])
        with patch.object(sessions, "_parse", wraps=sessions._parse) as parse:
            updated = collect(workers=1, cache_path=cache)
            self.assertEqual(parse.call_count, 1)
        self.assertEqual(updated, collect(workers=1))
        self.assertNotEqual(updated, original)

        changed.unlink()
        with patch.object(sessions, "_parse", side_effect=AssertionError("unchanged log was read")):
            reduced = collect(workers=1, cache_path=cache)
        self.assertEqual(reduced, collect(workers=1))
        self.assertNotIn(str(changed).encode(), cache.read_bytes())

        cache.write_bytes(cache.read_bytes().replace(b"example-2.jsonl", b"example-x.jsonl"))
        with patch.object(sessions, "_parse", wraps=sessions._parse) as parse:
            self.assertEqual(collect(workers=1, cache_path=cache), reduced)
            self.assertEqual(parse.call_count, 19)
        with patch.object(sessions, "_parse", side_effect=AssertionError("rebuilt cache was not reused")):
            self.assertEqual(collect(workers=1, cache_path=cache), reduced)

    def test_cache_reconsiders_timestamps_when_clock_changes(self):
        path = self.home / ".codex/sessions/timing.jsonl"
        write(path, [codex_user("Read this synthetic file."),
                     codex_user("Actually, use another one.", timestamp=NOW + 60)])
        self.location.parent.mkdir(mode=0o700)
        cache = self.location.parent / "summaries.cache"
        for now, end in ((NOW, NOW - 1200), (NOW + 60, NOW + 60), (NOW, NOW - 1200)):
            rows, stats = sessions.collect(self.home, self.env, now, cache_path=cache)
            self.assertEqual(rows[0]["end"], end)
            self.assertEqual((rows, stats), sessions.collect(self.home, self.env, now))

    def test_valid_checksum_does_not_preserve_a_malformed_cache_entry(self):
        write_sessions(self.home, 2)
        self.location.parent.mkdir(mode=0o700)
        cache = self.location.parent / "summaries.cache"
        expected = sessions.collect(self.home, self.env, NOW, cache_path=cache)
        for field, value in (("future", "not a timestamp"), ("inline", {}), ("launches", [[[]]])):
            with self.subTest(field=field):
                entries = sessions.persona_cache.load(cache)
                next(iter(entries.values()))[1][field] = value
                sessions.persona_cache.save(cache, entries)
                with patch.object(sessions, "_parse", wraps=sessions._parse) as parse:
                    self.assertEqual(sessions.collect(self.home, self.env, NOW, cache_path=cache), expected)
                    self.assertEqual(parse.call_count, 2)

    def test_next_cache_run_removes_only_its_abandoned_temporary_files(self):
        write_sessions(self.home, 2)
        root = self.location.parent
        root.mkdir(mode=0o700)
        cache = root / "summaries.cache"
        expected = sessions.collect(self.home, self.env, NOW, cache_path=cache)
        abandoned = root / ".summaries.cache.abandoned.tmp"
        unrelated = root / "unrelated.tmp"
        abandoned.write_text("partial synthetic cache")
        unrelated.write_text("unrelated synthetic data")
        with patch.object(sessions, "_parse", side_effect=AssertionError("unchanged log was read")):
            self.assertEqual(sessions.collect(self.home, self.env, NOW, cache_path=cache), expected)
        self.assertFalse(abandoned.exists())
        self.assertTrue(unrelated.exists())

    def test_broken_process_pool_warns_once_and_retries_serially(self):
        write_sessions(self.home, 2)
        expected = sessions.collect(self.home, self.env, NOW, workers=1)
        err = io.StringIO()
        with patch("concurrent.futures.process.ProcessPoolExecutor", side_effect=BrokenProcessPool(UNTRUSTED)):
            self.assertEqual(sessions.collect(self.home, self.env, NOW, workers=2, err=err), expected)
        self.assertEqual(len(err.getvalue().splitlines()), 1)
        self.assertIn("retrying serially", err.getvalue())
        self.assertNotIn(UNTRUSTED, err.getvalue())

    def test_bookkeeping_keeps_machine_metadata_even_with_escaped_keys(self):
        path = self.home / ".claude/projects/example/metadata.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text('{"type":"file-history-snapshot","\\u0069sNonInteractive":true}\n'
                        + json.dumps({"timestamp": NOW, **claude_user("Check the synthetic palette.")}) + "\n")
        rows, stats = sessions.collect(self.home, self.env, NOW)
        self.assertEqual((len(rows), stats["machine_started"]), (0, 1))

    def test_orca_dispatch_credits_exact_cross_harness_builds_and_refuses_conflicts(self):
        root = self.home / "Library" / "Application Support" / "orca"
        root.mkdir(parents=True)
        bot = self.home / ".claude/projects/example/bot.jsonl"
        write(bot, [claude_user("Explain the synthetic color picker.", cwd=str(self.home / ".orca/bots/palette"))])
        other = bot.with_name("other.jsonl")
        write(other, [claude_user("Explain the synthetic table.", cwd=str(self.home / ".orca/bots/table"))])
        worker = self.home / ".codex/sessions/worker.jsonl"
        write(worker, [{"type": "session_meta", "payload": {"source": "exec", "id": "worker"}},
                       codex_user("You are a dispatched worker. Change the synthetic picker."),
                       {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                                                              "input": "*** Add File: palette.py\n+synthetic"}}])
        sessions_db = root / "agent-session-domain.db"
        with sqlite3.connect(sessions_db) as database:
            database.execute("CREATE TABLE agent_session_records (session_id TEXT, record_json TEXT)")
            database.execute("INSERT INTO agent_session_records VALUES (?, ?)", ("orca-invalid", "{synthetic"))
            for orca_id, provider, native in (("orca-bot", "claude", "bot"), ("orca-other", "claude", "other"),
                                              ("orca-worker", "codex", "worker")):
                record = {"providerHandleChain": [{"handle": {"provider": provider, "sessionId": native}}]}
                database.execute("INSERT INTO agent_session_records VALUES (?, ?)", (orca_id, json.dumps(record)))

        def gains():
            rows, _ = sessions.collect(self.home, self.env, NOW)
            return {row["id"]: row["linked_build"] for row in rows if row["builder_gain"]}

        dispatch_db = root / "orchestration.db"
        self.assertEqual(gains(), {})
        self.assertFalse(dispatch_db.exists())
        with sqlite3.connect(dispatch_db) as database:
            database.execute("CREATE TABLE dispatch_contexts (assignee_orca_session_id TEXT, creator_orca_session_id TEXT, "
                             "dispatched_at TEXT)")
            stamp = datetime.fromtimestamp(NOW - 1200, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            database.execute("INSERT INTO dispatch_contexts VALUES (?, ?, ?)", ("orca-worker", "orca-bot", stamp))
        self.assertEqual(gains(), {"bot": ["orca dispatch"]})
        with sqlite3.connect(dispatch_db) as database:
            database.execute("UPDATE dispatch_contexts SET dispatched_at = NULL")
        self.assertEqual(gains(), {"bot": ["orca dispatch"]})

        with sqlite3.connect(sessions_db) as database:
            database.execute("UPDATE agent_session_records SET record_json = json_insert(record_json, "
                             "?, json(?)) WHERE session_id = ?",
                             ("$.providerHandleChain[#]", json.dumps({"handle": {"provider": "claude", "sessionId": "other"}}),
                              "orca-bot"))
        self.assertEqual(gains(), {})
        with sqlite3.connect(sessions_db) as database:
            database.execute("UPDATE agent_session_records SET record_json = json_remove(record_json, ?) WHERE session_id = ?",
                             ("$.providerHandleChain[1]", "orca-bot"))
        with sqlite3.connect(dispatch_db) as database:
            database.execute("INSERT INTO dispatch_contexts VALUES (?, ?, NULL)", ("orca-worker", "orca-other"))
        self.assertEqual(gains(), {})
        with sqlite3.connect(dispatch_db) as database:
            database.execute("DROP TABLE dispatch_contexts")
        self.assertEqual(gains(), {})

    def test_orca_rotated_chat_cannot_steal_older_spawn_credit(self):
        root = self.home / "Library" / "Application Support" / "orca"
        root.mkdir(parents=True)
        base = self.home / ".codex/sessions"
        bot_cwd = str(self.home / ".orca/bots/palette")
        write(base / "original-bot.jsonl", [
            {"type": "session_meta", "payload": {"cwd": bot_cwd}}, codex_user("Ask about the old synthetic palette."),
            {"type": "response_item", "payload": {"type": "function_call", "name": "spawn_agent", "call_id": "launch"}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "launch",
                                                   "output": "{\"agent_id\":\"worker\"}"}}], NOW - 1800)
        write(base / "worker.jsonl", [
            {"type": "session_meta", "payload": {"source": "exec", "id": "worker"}},
            codex_user("You are a dispatched worker. Edit the synthetic palette."),
            {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                                                   "input": "*** Add File: palette.py\n+synthetic"}}], NOW - 1700)
        write(base / "rotated-bot.jsonl", [{"type": "session_meta", "payload": {"cwd": bot_cwd}},
                                          codex_user("Ask about a new synthetic color.")], NOW - 1200)
        with sqlite3.connect(root / "agent-session-domain.db") as database:
            database.execute("CREATE TABLE agent_session_records (session_id TEXT, record_json TEXT)")
            for owner, native in (("orca-bot", "rotated-bot"), ("orca-worker", "worker")):
                record = {"providerHandleChain": [{"handle": {"provider": "codex", "threadId": native}}]}
                database.execute("INSERT INTO agent_session_records VALUES (?, ?)", (owner, json.dumps(record)))
        dispatch_db = root / "orchestration.db"
        with sqlite3.connect(dispatch_db) as database:
            database.execute("CREATE TABLE dispatch_contexts (assignee_orca_session_id TEXT, creator_orca_session_id TEXT, "
                             "dispatched_at TEXT)")
            database.execute("INSERT INTO dispatch_contexts VALUES (?, ?, NULL)", ("orca-worker", "orca-bot"))

        for when in (NOW - 1800, None, NOW - 900):
            with self.subTest(when=when):
                stamp = None if when is None else datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                with sqlite3.connect(dispatch_db) as database:
                    database.execute("UPDATE dispatch_contexts SET dispatched_at = ?", (stamp,))
                rows, _ = sessions.collect(self.home, self.env, NOW)
                self.assertEqual({row["id"]: row["linked_build"] for row in rows},
                                 {"original-bot": ["spawn result"], "rotated-bot": []})
        with sqlite3.connect(dispatch_db) as database:
            database.execute("DROP TABLE dispatch_contexts")
            database.execute("CREATE TABLE dispatch_contexts (assignee_orca_session_id TEXT, creator_orca_session_id TEXT)")
            database.execute("INSERT INTO dispatch_contexts VALUES (?, ?)", ("orca-worker", "orca-bot"))
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: row["linked_build"] for row in rows},
                         {"original-bot": ["spawn result"], "rotated-bot": []})

    def test_missing_tools_exclude_only_the_builder_axis(self):
        folder = self.home / ".codex/sessions"
        for index, word in enumerate("amber birch coral dune ember fjord gray hazel indigo jade khaki lilac mint navy ochre pink quartz red sand teal".split()):
            write(folder / f"desk-{index}.jsonl", [codex_user(f"Review the {word} palette."),
                                                   codex_user("Actually, choose a different palette.")])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({sessions.local_label(row) for row in rows}, {"-PCS"})
        self.assertEqual(card.shares(["-PCS", "BD-S", "EPFS"]), [[1, 2], [1, 3], [1, 2], [0, 3]])
        self.assertIn(words.NO_BUILD_EVIDENCE, self.command(stdin="yes\n", terminal=True)[2])

    def test_recorded_child_edit_links_do_not_turn_children_into_samples(self):
        base = self.home / ".claude/projects/example"
        edit = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Write", "input": {"file_path": "palette.py"}}]}}
        read = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read"}]}}
        task = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Task", "id": "tool-1"}]}}
        result = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "tool-1"}]},
                  "toolUseResult": {"agentId": "result-child"}}
        write(base / "side-parent.jsonl", [claude_user("Use the child directory."), read])
        write(base / "side-parent/subagents/agent-child.jsonl", [dict(edit, isSidechain=True)])
        write(base / "task-parent.jsonl", [claude_user("Use the returned reference."), task, result])
        write(base / "result-child.jsonl", [claude_user("Add the sample implementation."), edit])
        write(base / "inline-parent.jsonl", [claude_user("Use the in-line sidechain."), dict(edit, isSidechain=True)])
        write(base / "unlinked.jsonl", [claude_user("Review without editing."), read])
        write(base / "unknown-child.jsonl", [dict(edit, isNonInteractive=True)])
        codex_base = self.home / ".codex/sessions"
        write(codex_base / "parent.jsonl", [codex_user("Launch the synthetic child."),
              {"type": "session_meta", "payload": {"id": "parent"}}])
        for child, parent in (("child", "parent"), ("grandchild", "child")):
            write(codex_base / f"{child}.jsonl", [
                {"type": "session_meta", "payload": {"id": child, "source": {"subagent": {
                    "thread_spawn": {"parent_thread_id": parent}}}}},
                codex_user("Implement the synthetic data change."),
                *([{"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                                                          "input": "*** Add File: values.csv"}}]
                  if child == "grandchild" else [])])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: sessions.local_label(row) for row in rows}, {
            "side-parent": "BD-S", "task-parent": "BD-S", "inline-parent": "BD-S", "unlinked": "ED-S",
            "parent": "BD-S"})

    def test_structured_and_pasted_output_does_not_count_as_typed_or_redirect(self):
        for folder, user in ((".claude/projects/example", claude_user), (".codex/sessions", codex_user)):
            write(self.home / folder / "single.jsonl", [user("Choose a synthetic color."),
                  user("Stop the previous step.", origin={"kind": "task-notification"}),
                  user("Stop the previous step.", isMeta=True),
                  user("Your task ID: test-123\n=== TASK ===\n# My request:\nStop now."),
                  user('Tool output:\n# My request:\nStop now.'),
                  user('<task-notification>Report ready.</task-notification>\n# My request:\nStop now.'),
                  user('[{"kind":"result"}]\n# My request:\nStop now.'),
                  user("Tool output:\nStop the previous step."), user("From: Example\nNo, that failed."),
                  user("<tool-result>No, that failed.</tool-result>")])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual([(row["turns"], row["redirected"], row["injected_turns"]) for row in rows], [(1, False, 9)] * 2)

    def test_spawn_receipts_link_across_harnesses_but_git_locations_do_not(self):
        base = self.home / ".claude/projects/example"
        codex_base = self.home / ".codex/sessions"
        stamp = NOW - 1200
        work = str(self.home / "synthetic")
        new_tree = str(self.home / "added-tree")

        def parent(name, command, stdout="", error=False):
            write(base / f"{name}.jsonl", [claude_user(f"Handle the synthetic {name} task.", cwd=work),
                  {"type": "assistant", "cwd": work, "message": {"content": [
                      {"type": "tool_use", "name": "Bash", "id": "call", "input": {"command": command}}]}},
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "call", "is_error": error}]},
                   "toolUseResult": {"stdout": stdout}}], stamp)

        def child(name, cwd, branch, when, header=None, commit=False):
            write(codex_base / f"{name}.jsonl", [
                {"type": "session_meta", "payload": {"id": name, "cwd": cwd, "git": {"branch": branch}}},
                codex_user(header or f"Edit the synthetic {name} fixture."),
                {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                    "arguments": {"cmd": "git commit -m fixture"}}} if commit else
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                    "input": "*** Add File: fixture.py"}}], when)

        parent("launch", "agent launch --json", '{"result":{"taskId":"task-1234"}}')
        parent("receipt", "agent launch", "Task ID: task-23456789")
        parent("structured", "orca orchestration worker-start --spec 'Check `sample`; then report' 2>&1",
               f'dispatchId=ctx_synthetic taskId=task_synthetic state=ready terminal=fixture workspace="repo::{work}"')
        parent("not-ready", "orca orchestration worker-start --spec fixture",
               "dispatchId=ctx_not_ready taskId=task_not_ready state=starting terminal=fixture")
        parent("ordinary", "agent launch", "Could not start; existing task task-98765432 still running.")
        parent("tree", "git worktree add -b new-tree ../added-tree")
        parent("branch", "git switch -c named-branch")
        parent("failed", "git switch -c failed-branch", error=True)
        parent("late", "git switch -c used-earlier")
        child("spawn-child", new_tree, "new-tree", stamp + 1,
              "Your task ID: task-1234\n=== TASK ===\nChange the fixture.", commit=True)
        child("receipt-child", work, "", stamp + 1,
              "Your task ID is: task-23456789\n=== TASK ===\nChange the fixture.")
        child("ordinary-child", work, "", stamp + 1,
              "Your task ID: task-98765432\n=== TASK ===\nChange the fixture.")
        child("structured-child", work, "", stamp + 1,
              "Your task ID: task_synthetic\n=== TASK ===\nChange the fixture.")
        child("not-ready-child", work, "", stamp + 1,
              "Your task ID: task_not_ready\n=== TASK ===\nChange the fixture.")
        child("tree-child", new_tree, "new-tree", stamp + 1)
        child("branch-child", work, "named-branch", stamp + 1)
        child("failed-child", work, "failed-branch", stamp + 1)
        child("early-child", work, "used-earlier", stamp - 1)
        rows, _ = sessions.collect(self.home, self.env, NOW)
        gains = {row["id"]: row["linked_build"] for row in rows if row["builder_gain"]}
        self.assertEqual(gains, {"launch": ["spawn result"], "receipt": ["spawn result"], "structured": ["spawn result"]})
        self.assertTrue({"tree-child", "branch-child"} <= {row["id"] for row in rows})

    def test_indirect_bash_launch_requires_a_complete_success_receipt(self):
        base = self.home / ".claude/projects/example"
        codex = self.home / ".codex/sessions"
        variable = '"${LAUNCHER:-launcher}" orchestration worker-start --spec "Check; then report" 2>&1'
        for name, command, receipt, error, exit_code in (
                ("variable", variable, "taskId={task} state=started terminal=term-example", False, None),
                ("tail", variable + " | tail -n 20",
                 'Linked to item 12 (fixture)\ndispatchId={task} state=ready workspace="repo::{cwd}"\nNext: fixture', False, None),
                ("filtered", "agent launch | grep -F 'state=ready' | sed -n '1p' | cat",
                 "taskId={task} state=ready terminal=term-example", False, None),
                ("head", "agent launch | head -1", "taskId={task} state=ready terminal=term-example", False, 0),
                ("partial", variable, "taskId={task} state=ready", False, None),
                ("split", variable, "taskId={task} state=ready\nterminal=term-example", False, None),
                ("bare", variable, "Task ID: {task}", False, None),
                ("failure", variable, "Launch failed for {task}; state=ready terminal=term-example", False, None),
                ("failed-state", variable, "taskId={task} state=failed terminal=term-example", False, None),
                ("failure-footer", variable, "taskId={task} state=ready terminal=term-example\nLaunch failed", False, None),
                ("failure-prelude", variable, "Launch failed\ntaskId={task} state=ready terminal=term-example", False, None),
                ("error", variable, "taskId={task} state=ready terminal=term-example", True, None),
                ("exit", variable, "taskId={task} state=ready terminal=term-example", False, 1),
                ("quoted-argument", 'echo ";" "${LAUNCHER}" orchestration worker-start',
                 "taskId={task} state=ready terminal=term-example", False, None),
                ("comment", 'echo fixture # note && "$LAUNCHER" orchestration worker-start',
                 "taskId={task} state=ready terminal=term-example", False, None),
                ("ordinary-pipe", "echo orchestration worker-start | tail -n 1",
                 "taskId={task} state=ready terminal=term-example", False, None)):
            stamp = NOW - 1200
            task, cwd = f"task-{name}", str(self.home / name)
            result = {"stdout": receipt.format(task=task, cwd=cwd)}
            if exit_code is not None:
                result["exitCode"] = exit_code
            write(base / f"{name}.jsonl", [claude_user(f"Review the synthetic {name} fixture."),
                  {"type": "assistant", "message": {"content": [
                      {"type": "tool_use", "name": "Bash", "id": "call", "input": {"command": command}}]}},
                  {"type": "user", "message": {"content": [
                      {"type": "tool_result", "tool_use_id": "call", "is_error": error}]},
                   "toolUseResult": result}], stamp)
            write(codex / f"child-{name}.jsonl", [
                {"type": "session_meta", "payload": {"id": f"child-{name}", "cwd": cwd}},
                codex_user(f"Your task ID: {task if name != 'tail' else 'task-unmatched'}\n=== TASK ===\nEdit the fixture."),
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                     "input": "*** Add File: fixture.py"}}], stamp + 1)
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: row["linked_build"] for row in rows if row["builder_gain"]},
                         {"variable": ["spawn result"], "head": ["spawn result"], "tail": ["launch workspace"],
                          "filtered": ["spawn result"]})

    def test_shell_receipt_provenance_in_both_harnesses(self):
        claude = self.home / ".claude/projects/example"
        codex = self.home / ".codex/sessions"
        stamp = NOW - 1200
        expected = {}
        for harness in ("claude_code", "codex"):
            for name, command, exit_code, allowed in (
                    ("variable", '"$LAUNCHER" orchestration worker-start', 0, True),
                    ("filters", "agent launch | head -n 8 | grep -F 'ready' | sed -n '/ready/p' | cat", 0, True),
                    ("failed", "agent launch | tail -1", 1, False),
                    ("skipped", "false && agent launch", 0, False),
                    ("echoed", 'printf "%s\\n" \'{receipt}\'; false && agent launch; true', 0, False),
                    ("replay", "cat prior.log; agent launch | head -1", 0, False),
                    ("cat-file", "agent launch | cat prior.log", 0, False),
                    ("grep-file", "agent launch | grep ready prior.log", 0, False),
                    ("grep-expanded", "agent launch | grep $PATTERN", 0, False),
                    ("grep-glob", "agent launch | grep *.log", 0, False),
                    ("sed-read", "agent launch | sed -n 'r prior.log'", 0, False),
                    ("subshell", "bash -c 'cat prior.log; agent launch'", 0, False),
                    ("fallback", "agent launch || echo '{receipt}'", 0, False)):
                parent = f"{harness}-{name}"
                task = f"task-{parent}"
                receipt = f"taskId={task} state=ready terminal=term-fixture"
                command = command.format(receipt=receipt)
                if harness == "claude_code":
                    write(claude / f"{parent}.jsonl", [claude_user(f"Run the synthetic {name} fixture."),
                          {"type": "assistant", "message": {"content": [
                              {"type": "tool_use", "name": "Bash", "id": "call", "input": {"command": command}}]}},
                          {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "call"}]},
                           "toolUseResult": {"stdout": receipt, "exitCode": exit_code}}], stamp)
                else:
                    write(codex / f"{parent}.jsonl", [codex_user(f"Check the synthetic {name} fixture."),
                          {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                               "call_id": "call", "arguments": {"cmd": command}}},
                          {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call",
                               "output": f"Process exited with code {exit_code}\nOutput:\n{receipt}"}}], stamp)
                write(codex / f"child-{parent}.jsonl", [
                    codex_user(f"Your task ID: {task}\n=== TASK ===\nEdit the fixture."),
                    {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                         "input": "*** Add File: fixture.py"}}], stamp + 1)
                if allowed:
                    expected[parent] = ["spawn result"]
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: row["linked_build"] for row in rows if row["builder_gain"]}, expected)

    def test_shell_receipts_keep_multiple_launches_separate(self):
        first = ('Linked to item 1 (fixture)\ndispatchId=dispatch-one state=ready workspace="repo::/example/one"'
                 '\nNext: fixture')
        second = ('Linked to item 2 (fixture)\ntaskId=task-two state=started workspace="repo::/example/two"'
                  '\nNext: fixture')
        self.assertEqual(sessions.links.shell_receipts(first + "\n" + second),
                         [({"dispatch-one"}, {"/example/one"}), ({"task-two"}, {"/example/two"})])
        self.assertEqual(sessions.links.shell_receipts(first + "\n" + second.replace("started", "failed")), [])

    def test_ambiguous_spawn_claims_do_not_credit_either_parent(self):
        base = self.home / ".codex/sessions"
        for name in ("first-parent", "other-parent"):
            write(base / f"{name}.jsonl", [codex_user(f"Review synthetic changes for {name}."),
                  {"type": "response_item", "payload": {"type": "function_call", "name": "spawn_agent", "call_id": "call"}},
                  {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call",
                                                            "output": '{"agent_id":"child"}'}}])
        write(base / "child.jsonl", [codex_user("Make a synthetic edit."),
              {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                                                       "input": "*** Add File: synthetic.py"}}])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: sessions.local_label(row)[0] for row in rows},
                         {"first-parent": "E", "other-parent": "E", "child": "B"})

    def test_launch_workspace_requires_exact_recorded_cwd_and_unambiguous_child(self):
        base = self.home / ".claude/projects/example"
        codex_base = self.home / ".codex/sessions"
        stamp = NOW - 1200
        tree = str(self.home / "space in workspace")
        for name, cwd, error, command in (
                ("exact", tree, False, "CONTEXT=test agent session-start --name fixture"),
                ("miss", tree + "/other", False, "agent session-start"),
                ("ambiguous", tree + "/shared", False, "agent session-start"),
                ("error", tree + "/failed", True, "agent session-start"),
                ("echo", tree + "/echo", False, 'echo ";" agent launch')):
            write(base / f"{name}.jsonl", [claude_user(f"Launch the synthetic {name} example."),
                  {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "id": "call",
                       "input": {"command": command}}]}},
                  {"type": "user", "timestamp": stamp + 10, "message": {"content": [{"type": "tool_result",
                       "tool_use_id": "call", "is_error": error}]},
                   "toolUseResult": {"stdout": f"Started workspace=repository::{cwd} status=ready"}}], stamp)
        write(codex_base / "codex-parent.jsonl", [codex_user("Launch the alternate example."),
              {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command", "call_id": "call",
                   "arguments": {"cmd": "agent session-start"}}},
              {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call",
                   "output": f'Process exited with code 0\nOutput:\nStarted workspace="repository::{tree}/alternate"'}}], stamp)
        for name, cwd, opened in (("exact", tree, stamp + 1), ("older", tree, stamp - 1),
                                  ("miss", tree + "/other/.", stamp + 1), ("alternate", tree + "/alternate", stamp + 1),
                                  ("first-shared", tree + "/shared", stamp + 1), ("second-shared", tree + "/shared", stamp + 2),
                                  ("failed", tree + "/failed", stamp + 1), ("echo", tree + "/echo", stamp + 1)):
            write(codex_base / f"child-{name}.jsonl", [
                {"type": "session_meta", "payload": {"id": f"child-{name}", "cwd": cwd}},
                codex_user(f"Implement example {name}."),
                {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                      "arguments": {"cmd": "git commit -m fixture"}}}], opened)
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: row["linked_build"] for row in rows if row["builder_gain"]},
                         {"exact": ["launch workspace"], "codex-parent": ["launch workspace"]})
        self.assertNotIn("child-exact", {row["id"] for row in rows})

    def test_first_injected_prompt_can_record_parent_task_or_dispatch_id(self):
        base = self.home / ".claude/projects/example"
        codex_base = self.home / ".codex/sessions"
        read = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read"}]}}
        for name in ("alpha", "beta", "unrelated"):
            write(base / f"{name}.jsonl", [claude_user(f"Your task ID: task-{name}\n"
                  f"Your dispatch ID: dispatch-{name}\n=== TASK ===\nReview the fixture."),
                  claude_user(f"Handle the synthetic {name} example."), read])
        for name, header in (("alpha", "Parent task ID: task-alpha"), ("beta", "Your parent dispatch ID is: dispatch-beta"),
                             ("unrelated", "Your task ID: task-child\n=== TASK ===\nParent task ID: task-unrelated"),
                             ("later", "Parent task ID: task-unrelated")):
            write(codex_base / f"{name}.jsonl", [
                *([codex_user("Start a separate synthetic session.")] if name == "beta" else []),
                *([codex_user("Your task ID: task-separate\n=== TASK ===\nStart a separate task.")] if name == "later" else []),
                codex_user(header),
                {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                     "input": "*** Add File: fixture.py"}}])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: row["linked_build"] for row in rows if row["builder_gain"]},
                         {"alpha": ["parent prompt"], "beta": ["parent prompt"]})

    def test_prompt_parent_session_id_is_scoped_to_the_harness(self):
        claude = self.home / ".claude/projects/example"
        codex = self.home / ".codex/sessions"
        write(claude / "shared-id.jsonl", [claude_user("Review the first fixture.")])
        write(codex / "shared-id.jsonl", [codex_user("Review the second fixture.")])
        write(claude / "other-id.jsonl", [claude_user("Review the third fixture.")])
        write(codex / "qualified-id.jsonl", [codex_user("Review a qualified fixture.")])
        write(codex / "mismatch-id.jsonl", [codex_user("Review a mismatched fixture.")])
        write(codex / "conflict-id.jsonl", [codex_user("Review a conflicting fixture.")])
        edit = {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                "input": "*** Add File: fixture.py"}}
        write(codex / "child-one.jsonl", [codex_user("Parent session ID: shared-id"), edit])
        write(codex / "child-two.jsonl", [codex_user("Your coordinator's session ID is: other-id"), edit])
        write(codex / "child-three.jsonl", [
            codex_user("Your coordinator's Codex session ID is: codex_session_id:qualified-id"), edit])
        write(codex / "child-four.jsonl", [
            codex_user("Your coordinator's Claude Code session ID is: mismatch-id"), edit])
        write(codex / "child-five.jsonl", [
            codex_user("Your coordinator's Codex session ID is: claude_session_id:conflict-id"), edit])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({(row["harness"], row["id"]): row["linked_build"] for row in rows if row["builder_gain"]},
                         {("codex", "shared-id"): ["parent session prompt"],
                          ("codex", "qualified-id"): ["parent session prompt"]})

    def test_failed_shell_launch_cannot_claim_a_session(self):
        base = self.home / ".codex/sessions"
        for name, command, prefix in (
                ("failed", "agent launch", "Process exited with code 1\nOutput:\n"),
                ("unknown", "agent launch", ""),
                ("pipeline", "agent launch | head -1", "Process exited with code 0\nOutput:\n"),
                ("ordinary", "agent launch", "ordinary output\nProcess exited with code 0\nOutput:\n")):
            write(base / f"{name}.jsonl", [codex_user(f"Review the {name} fixture."),
                  {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command",
                        "call_id": "call", "arguments": {"cmd": command}}},
                  {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "call",
                        "output": prefix + "Session ID: child"}}])
        write(base / "child.jsonl", [codex_user("Change the separate fixture."),
              {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                    "input": "*** Add File: fixture.py"}}])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: sessions.local_label(row)[0] for row in rows},
                         {"failed": "E", "unknown": "E", "pipeline": "E", "ordinary": "E", "child": "B"})

    def test_steering_cues_respect_preceding_context(self):
        for phrase, asked, expected in (
            ("No, that needs a different API.", False, True), ("Non, ce fichier est en lecture seule.", False, True),
            ("Actually, prefer a full update.", False, True), ("En fait je voulais un résumé.", False, True),
            ("Rather, return a list.", False, True), ("Plutôt en bleu.", False, True),
            ("Wrong field.", False, True), ("Faux, le nom a changé.", False, True),
            ("Wrong link.", False, True), ("Wrong icon.", False, True), ("Incorrect link.", False, True),
            ("Still not fixed.", False, True), ("Toujours pas.", False, True),
            ("Try again.", False, False), ("Recommence avec les tests.", False, False),
            ("That’s not what I asked.", False, True), ("Non, ce n’est pas ce que je voulais.", True, True),
            ("Stop.", True, True), ("Undo that edit.", True, True), ("Revert the change.", True, True),
            ("Annule.", True, True), ("Arrête maintenant.", True, True),
            ("No problem.", False, False), ("No, no worries.", False, False), ("No, thanks.", True, False),
            ("Non-blocking checks passed.", False, False), ("Non, merci.", True, False),
            ("Rather good overall.", False, False), ("No.", True, False), ("No.", False, True),
            ("Actually, what do you recommend?", True, False), ("Plutôt bien.", True, False),
            ("Non, le bleu.", True, False), ("No, the blue one.", True, False),
            ("Use blue rather than red.", False, False), ("Rather than JSON, use CSV.", False, False),
            ("List YAML instead of JSON.", False, False), ("Plutôt que du rouge, je préfère le bleu.", False, False),
            ("Mets du bleu au lieu du rouge.", False, False),
            ("stop", True, True),
            ("Cancel it please", False, True),
            ("Cancel button needs a tooltip", False, False),
            ("Stop words should be filtered", False, False),
            ("Abort controller should wrap the fetch", False, False),
            ("Halt condition is missing", False, False),
            ("Undo button is disabled", False, False),
            ("It should be possible to export CSV", False, False),
            ("Hold on, before that", True, True),
            ("wait, why did you push?", False, True),
            ("Wait, which file?", True, False),
            ("No, just implement it", False, True),
            ("No, just implement it", True, False),
            ("no", False, True),
            ("no", True, False),
            ("nah i'm talking about the modal", False, True),
            ("nah, thanks", False, False),
            ("Actually, use tavily", False, True),
            ("Actually, use tavily", True, False),
            ("You didn't fix the header section.", False, True),
            ("Sorry, it should be in the README", False, True),
            ("i SAID push them all", True, True),
            ("I meant the other way around", True, True),
            ("still happening, can you see why?", False, True),
            ("It's still not working", False, True),
            ("why did you run a scan there?", False, True),
            ("Don't push yet.", True, True),
            ("Please don't do anything that could reset the branch", False, False),
            ("undo that change", True, True),
            ("we can always revert to the current commit", False, False),
            ("try again", False, False),
            ("keep it simple", False, False),
            ("That feels like overkill", False, False),
            ("Arrête, ce n'est pas ça", True, True),
            ("Tu as oublié les tests", False, True),
            ("ça marche toujours pas", False, True),
            ("pourquoi tu as supprimé le fichier ?", False, True),
            ("ne touche pas au fichier", False, True),
            ("Non, garde la version actuelle", True, False),
            ("non merci", False, True),
            ("Can you also add tests?", False, False),
            ("yes please", True, False),
            ("No problem, continue", False, False),
            ("en fait plutôt en bleu", True, False),
            ("en fait plutôt en bleu", False, True),
        ):
            with self.subTest(phrase=phrase, asked=asked):
                self.assertEqual(sessions._redirected(phrase, asked), expected)

    def test_context_blocks_around_typed_text_are_not_typed_text(self):
        folder = self.home / ".codex/sessions"
        app = {"type": "session_meta", "payload": {"originator": "example-app"}}
        answer = {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                  "content": [{"type": "output_text", "text": "I renamed the synthetic palette."}]}}
        for index, word in enumerate(("amber", "birch", "coral", "dune", "ember", "fjord")):
            write(folder / f"page-{index}.jsonl", [
                app, codex_user('<open_page_context>{"page_id":null}</open_page_context>'),
                codex_user(f"Sketch the synthetic {word} chart."), answer, codex_user("Looks good, thanks.")])
            write(folder / f"browser-{index}.jsonl", [
                app, codex_user('<browser-tabs source="example">Tab: example.invalid'
                                f'</browser-tabs>\n\n## My request: Compare the synthetic {word} plan.')])
        write(folder / "files.jsonl", [app, codex_user("<suggested_tools>- Example</suggested_tools>\n"
                                                       "Rename the synthetic palette."), answer,
                                       codex_user("# Files mentioned by the user:\n## a.png: ~/a.png\n"
                                                  "## My request: Stop, that is not what I meant.")])
        write(folder / "reply.jsonl", [app, codex_user("Pick a synthetic color."), answer,
                                       codex_user("<question_reply>Blue, please.</question_reply>"),
                                       codex_user("<turn_aborted>The user interrupted.</turn_aborted>")])
        write(folder / "heartbeat.jsonl", [app, codex_user("<heartbeat><job_id>x</job_id></heartbeat>")])
        write(folder / "context-only.jsonl", [app, codex_user("TASK ID: build-4\nRun the synthetic checks."),
                                              codex_user("<suggested_tools>- Example</suggested_tools>")])
        rows, stats = sessions.collect(self.home, self.env, NOW)
        self.assertEqual((len(rows), stats["repeated_template"], stats["machine_started"]), (14, 0, 2))
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(by_id["page-0"]["turns"], 2)
        self.assertEqual(by_id["browser-0"]["turns"], 1)
        self.assertTrue(by_id["files"]["redirected"])
        self.assertEqual((by_id["reply"]["turns"], by_id["reply"]["interrupts"]), (2, 1))

    def test_answers_to_recorded_questions_do_not_flip_controller(self):
        base = self.home / ".claude/projects/example"
        for name, question, answer in (
                ("english", "Which shade? Both are supported.", "No, the blue one."),
                ("french", "Comment ça s'est passé ?", "Plutôt bien."),
                ("correction", "Quelle teinte ?", "Non, ce n’est pas ce que je voulais.")):
            write(base / f"{name}.jsonl", [claude_user(f"Review sample {name}."),
                  {"type": "assistant", "message": {"content": question}}, claude_user(answer)])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: sessions.local_label(row)[2] for row in rows},
                         {"english": "F", "french": "F", "correction": "C"})

    def test_tool_written_messages_are_skipped_and_profiles_are_read(self):
        def chat(path, *texts, **kwargs):
            answer = {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]}}
            rows = [claude_user(text, cwd=str(self.home / "work/repo"), **kwargs) for text in texts]
            write(self.home / path, [row for user in rows for row in (user, answer)])

        projects = ".claude/projects/example"
        chat(f"{projects}/bot.jsonl", "[Helper: your other chats active in the last hour]",
             "[Your NOTES.md was updated; this replaces your earlier notes.]",
             "Draft the synthetic release note.", "Undo the title change and use the shorter one.")
        chat(f"{projects}/link.jsonl", "[The synthetic guide](https://example.invalid) is out of date, fix it.")
        chat(f"{projects}/mention.jsonl", "<tool_context>Example (owner)</tool_context>Summarize the synthetic thread.")
        chat(f"{projects}/bot-only.jsonl", "[Helper: item 3 is waiting]",
             "──── from: dispatch:ctx_1 (Example) ────\nCheck the synthetic queue.", "From: scheduler\nNightly run.")
        chat(f"{projects}/worker.jsonl", "You are a dispatched worker.\nFix the palette.", "Also add a synthetic test.",
             "TASK ID: build-4\nRun the synthetic checks.")
        chat(f"{projects}/tagged.jsonl", "[BUG] The synthetic build fails on Linux. Fix it.")
        chat(f"{projects}/titles.jsonl", "Name this chat from the user's first message.")
        chat(f"{projects}/subagents/helper.jsonl", "Read the synthetic file.")
        chat(".claude/work/projects/example/profile.jsonl", "Plan the synthetic migration.", entrypoint="sdk-ts")
        chat(".claude/plugins/example/ignored.jsonl", "Not a session folder.")
        write(self.home / ".codex/work/sessions/2026/06/30/rollout-profile.jsonl",
              [{"type": "session_meta", "payload": {"id": "codex-profile"}}, codex_user("Plan the synthetic launch.")])

        rows, stats = sessions.collect(self.home, self.env, NOW)
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(sorted(by_id), ["bot", "codex-profile", "link", "mention", "profile", "tagged", "worker"])
        self.assertEqual((by_id["bot"]["turns"], by_id["bot"]["redirected"]), (2, True))
        self.assertEqual([by_id[name]["turns"] for name in ("link", "mention", "tagged", "worker")], [1, 1, 1, 1])
        self.assertEqual(stats["machine_started"], 3)

        configured = dict(self.env, CLAUDE_CONFIG_DIR=str(self.home / ".claude"), CODEX_HOME=str(self.home / ".codex"))
        rows, _ = sessions.collect(self.home, configured, NOW)
        self.assertFalse({"profile", "codex-profile"} & {row["id"] for row in rows})

    def test_length_uses_active_time_or_typed_turns(self):
        for seconds, turns, expected in ((599, 7, "S"), (600, 1, "M"), (30, 8, "M")):
            with self.subTest(seconds=seconds, turns=turns):
                self.assertEqual(sessions.length_label({"active_seconds": seconds, "turns": turns}), expected)

    def test_git_commit_but_not_push_and_docs_only_is_exploring(self):
        folder = self.home / ".claude/projects/example"
        for name, command, files, expected in (
            ("commit", "git commit -m 'sample'", [], "B"),
            ("split-words", r'''g\it com"mit" -m 'sample' ''', [], "B"),
            ("chained", "git add . && git -C example commit -m 'sample' && git push", [], "B"),
            ("shell", ["/bin/zsh", "-lc", "git commit -m 'sample'"], [], "B"),
            ("push", "git push", [], "E"),
            ("quoted", "echo 'git commit -m sample'", [], "E"),
            ("dry", "git commit --dry-run", [], "E"),
            ("docs", "git commit -m 'notes'", ["docs/example.rst", "guide.md"], "E"),
            ("docs-with-temp", "git commit -m 'notes'", ["guide.md", "/tmp/scratch.md"], "E"),
            ("mixed", "git commit -m 'mixed'", ["guide.md", "palette.py"], "B"),
        ):
            with self.subTest(name=name):
                path = folder / f"{name}.jsonl"
                write(path, [claude_user(f"Try the synthetic case {name}."), {"type": "assistant", "message": {"content": [
                    *[{"type": "tool_use", "name": "Write", "input": {"file_path": file}} for file in files],
                    {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}}])
                rows, _ = sessions.collect(self.home, self.env, NOW)
                row = next(row for row in rows if row["id"] == name)
                self.assertEqual(sessions.local_label(row)[0], expected)
                self.assertEqual(bool(row["commands"].get("commit")),
                                 name in {"commit", "split-words", "chained", "shell", "docs", "docs-with-temp", "mixed"})

    def codex_tool_session(self, *events):
        write(self.home / ".codex/sessions/example.jsonl", [
            {"type": "session_meta", "payload": {"cwd": "/example/project"}},
            codex_user("Update the synthetic color palette."), *events,
        ])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual(len(rows), 1)
        return rows[0]

    @staticmethod
    def codex_exec(*, patch_text=None, command=None):
        body = []
        if patch_text is not None:
            body.append("await tools.apply_patch(" + json.dumps(patch_text) + ");")
        if command is not None:
            body.append("await tools.exec_command({cmd: " + json.dumps(command) + "});")
        return {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec",
                "call_id": "example-exec", "input": "\n".join(body)}}

    @staticmethod
    def codex_completed(kind, **fields):
        return {"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": kind, **fields}}}

    def test_exec_records_literal_patch_paths_and_commits(self):
        row = self.codex_tool_session(self.codex_exec(
            patch_text="*** Begin Patch\n*** Update File: palette.mjs\n*** End Patch",
            command="git add palette.mjs && git commit -m 'Adjust colors'",
        ))
        self.assertEqual(row["files"], {"code": 1})
        self.assertEqual(row["commands"], {"commit": 1})
        self.assertEqual(sessions.local_label(row)[0], "B")

    def test_completed_items_record_edits_commands_and_read_tools(self):
        row = self.codex_tool_session(
            self.codex_completed("FileChange", changes={"palette.astro": {"type": "add"}}, status="completed"),
            self.codex_completed("CommandExecution", command=["/bin/zsh", "-lc", "git commit -m colors"], exit_code=0),
            self.codex_completed("McpToolCall", status="completed"), self.codex_completed("ImageView"),
        )
        self.assertEqual(row["tools"], {"edit": 1, "shell": 1, "other": 1, "read": 1})
        self.assertEqual(row["files"], {"ui": 1})
        self.assertEqual(row["commands"], {"commit": 1})
        self.assertEqual(sessions.local_label(row)[0], "B")

    def test_each_edit_and_commit_is_counted_once_across_log_forms(self):
        command = "git commit -m colors"
        row = self.codex_tool_session(
            self.codex_exec(patch_text="*** Begin Patch\n*** Add File: palette.mjs\n*** End Patch", command=command),
            self.codex_completed("FileChange", id="patch-result", changes={"/example/project/palette.mjs": {"type": "add"}}),
            self.codex_completed("CommandExecution", id="commit-result", command=["/bin/zsh", "-lc", command], exit_code=0),
        )
        self.assertEqual(row["tools"], {"edit": 1, "shell": 1})
        self.assertEqual(row["files"], {"code": 1})
        self.assertEqual(row["commands"], {"commit": 1})

    def test_read_only_exec_is_not_building(self):
        row = self.codex_tool_session(self.codex_exec(command="rg 'git commit|tools.apply_patch' palette.mjs"))
        self.assertEqual(row["files"], {})
        self.assertEqual(row["commands"], {"other": 1})
        self.assertEqual(sessions.local_label(row)[0], "E")
        self.assertEqual(sessions.local_label(self.codex_tool_session())[0], "-")

    def test_large_unterminated_exec_literal_finishes_promptly(self):
        program = r'''
from usagectl.persona_sessions import _codex_actions

prefix = 'tools.exec_command({cmd:"git status"}); tools.apply_patch("'
malformed = prefix + (r'\"' * (1024 * 1024))[:1024 * 1024 - len(prefix)]
assert list(_codex_actions("exec", malformed)) == [("shell", "git status")]
'''
        subprocess.run([sys.executable, "-c", program], check=True, timeout=5)

    def test_failed_or_rejected_actions_are_not_building(self):
        patch_text = "*** Begin Patch\n*** Update File: palette.mjs\n*** End Patch"
        command = "git commit -m colors"
        output = {"type": "response_item", "payload": {"type": "custom_tool_call_output", "call_id": "example-exec",
                  "output": [{"type": "input_text", "text": 'Output:\n{"status":"rejected"}\n{"exit_code":1}'}]}}
        for events in (
            (output,),
            (self.codex_completed("FileChange", changes={"palette.mjs": {"type": "update"}}, status="rejected"),
             self.codex_completed("CommandExecution", command=["git", "commit", "-m", "colors"], exit_code=1)),
        ):
            with self.subTest(events=events):
                row = self.codex_tool_session(self.codex_exec(patch_text=patch_text, command=command), *events)
                self.assertEqual((row["files"], row["commands"]), ({}, {}))
                self.assertEqual(sessions.local_label(row)[0], "E")

    def test_common_file_types_keep_docs_and_unknown_separate(self):
        groups = {
            "code": "mjs cjs mts cts cs php dart scala ex exs erl hs clj lua r jl zig cc cxx hpp hh m mm pl ps1 bash zsh gradle",
            "ui": "astro sass less",
            "data": "proto graphql gql xml",
            "infra": "ini cfg conf",
        }
        for kind, suffixes in groups.items():
            for suffix in suffixes.split():
                with self.subTest(suffix=suffix):
                    self.assertEqual(sessions._file_type("palette." + suffix), kind)
        for path, kind in ((".env.example", "infra"), ("docs/palette.mjs", "code"), ("README.md", "docs"),
                           ("/example/apps/docs/src/page.tsx", "ui"), ("docs/guide.md", "docs"),
                           ("LICENSE", "docs"), ("docs/CHANGELOG", "docs"),
                           ("scratch", "other"), ("palette.tmp", "other")):
            self.assertEqual(sessions._file_type(path), kind)

    def test_lock_files_do_not_count_as_building(self):
        for name in ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "composer.lock", "yarn.lock",
                     "uv.lock", "bun.lockb", "packages.lock.json", ".terraform.lock.hcl", "conda-lock.yml"):
            with self.subTest(name=name):
                self.assertEqual(sessions._file_type("/example/project/" + name), "other")

    def test_system_temporary_paths_do_not_count_as_building(self):
        for directory in ("/tmp", "/private/tmp", "/var/tmp", "/var/folders/demo", "/private/var/folders/demo",
                          r"C:\Windows\Temp", r"D:\Users\Demo\AppData\Local\Temp",
                          r"C:\Documents and Settings\Demo\Local Settings\Temp"):
            with self.subTest(directory=directory):
                self.assertIsNone(sessions._file_type(directory + "/palette.mjs"))
        self.assertEqual(sessions._file_type("/example/project/tmp/palette.mjs"), "code")
        self.assertEqual(sessions._file_type("/tmp-project/palette.mjs"), "code")

    def test_steering_uses_context_and_checks_both_harnesses(self):
        for agent in ("claude", "codex"):
            folder = self.home / (".claude/projects/test" if agent == "claude" else ".codex/sessions")
            user = claude_user if agent == "claude" else codex_user
            for name, reply, text, interrupted, expected in (
                ("redirect", "I tried the green option.", "Thanks, but that is not what I meant.", False, "C"),
                ("broken", "The change is there.", "Thanks for checking. It still doesn't work.", False, "C"),
                ("french", "I kept the selection.", "Merci, mais ça ne marche pas. Reviens en arrière.", False, "C"),
                ("refused", "I will try another edit.", "Stop before changing the switches.", False, "C"),
                ("interrupted", "I tried the green option.", "Use the blue one.", True, "C"),
                ("no-as-answer", "Would you prefer green?", "No, thanks.", False, "F"),
                ("full-width-question", "Would you prefer green？", "No, thanks.", False, "F"),
                ("no-as-refusal", "I will add more switches now.", "No.", False, "C"),
                ("no-with-instructions", "I will change the switches now.", "No, keep the switches as they are.", False, "C"),
                ("no-in-a-sentence", "I checked the switches.", "No new switches at my end either.", False, "F"),
                ("neutral", "I tried the green option.", "Actually, thanks, but I am reviewing it now.", False, "F"),
                ("late", "I tried the green option.", "One ordinary detail. " * 10 + "It doesn't work.", False, "F"),
            ):
                with self.subTest(agent=agent, name=name):
                    if agent == "claude":
                        answer = {"type": "assistant", "message": {"content": [{"type": "text", "text": reply}]}}
                        stop = claude_user("[Request interrupted by user]")
                    else:
                        answer = {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                  "content": [{"type": "output_text", "text": reply}]}}
                        stop = {"type": "event_msg", "payload": {"type": "turn_aborted"}}
                    path = folder / f"{name}.jsonl"
                    write(path, [user(f"Try the synthetic palette {name}."), answer,
                                 *([stop] if interrupted else []), user(text)])
                    rows, _ = sessions.collect(self.home, self.env, NOW)
                    row = next(row for row in rows if row["id"] == name and row["harness"].startswith(agent))
                    self.assertEqual(sessions.local_label(row)[2], expected)

    def test_stop_hook_feedback_is_not_a_typed_turn(self):
        for folder, user in ((".claude/projects/example", claude_user), (".codex/sessions", codex_user)):
            with self.subTest(folder=folder):
                write(self.home / folder / "palette.jsonl", [user("Show the synthetic palette."),
                      user("Stop hook feedback: lint the palette before finishing.")])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["turns"], 1)
            self.assertEqual(row["injected_turns"], 1)
            self.assertFalse(row["redirected"])

    def test_codex_followups_inside_an_open_turn_count_once(self):
        def event(kind, **payload):
            return {"type": "event_msg", "payload": {"type": kind, **payload}}

        write(self.home / ".codex/sessions/palette.jsonl", [
            event("task_started"), event("item_completed", item={"type": "UserMessage"}),
            codex_user("List the colors in the sample palette."),
            event("item_completed", item={"type": "Reasoning"}),
            codex_user("The sample chart is in the fixture."), event("item_completed", item={"type": "UserMessage"}),
            codex_user("Stop hook feedback: check the chart before finishing."),
            event("task_complete"), codex_user("The chart has a second page."), event("turn_started"),
            codex_user("List the shapes in the sample chart."), event("turn_aborted"),
            codex_user("The chart uses standard shapes."),
        ])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        row, = rows
        self.assertEqual((row["turns"], row["mid_turns"], row["injected_turns"]), (5, 1, 1))

    def test_queued_prompt_counts_for_steering_and_activity_at_its_timestamp(self):
        stamp = NOW - 1800
        path = self.home / ".claude/projects/example/palette.jsonl"
        reply = {"type": "assistant", "message": {"content": "Would you like switches?"}, "timestamp": stamp + 600}
        write(path, [claude_user("Show a synthetic palette."), reply,
                     {**claude_queued([{"type": "text", "text": "Undo that change."}], timestamp=stamp + 300),
                      "timestamp": stamp + 600}], stamp)
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["turns"], row["mid_turns"], row["active_seconds"]), (2, 1, 600))
        self.assertEqual(sessions.local_label(row)[2], "C")

    def test_queued_notifications_and_injected_text_do_not_count_as_typed(self):
        path = self.home / ".claude/projects/example/palette.jsonl"
        write(path, [claude_user("Show a synthetic palette."),
                     claude_queued("Stop changing the palette.", mode="task-notification"),
                     claude_queued("Undo the update.", mode="coordinator"),
                     claude_queued("Stop hook feedback: run the tests."),
                     claude_queued("Revert the changes.", origin={"kind": "automation"}),
                     claude_queued("Cancel the palette update.", rowSource="local")])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["turns"], row["mid_turns"], row["injected_turns"]), (1, 0, 3))
        self.assertFalse(row["redirected"])

    def test_queued_prompt_and_user_row_with_matching_ids_count_once(self):
        stamp = NOW - 1800
        for field, same_id in (("source_uuid", {"uuid": "example-source"}),
                               ("delivery_id", {"deliveryId": "example-delivery"})):
            for order in ("queued-first", "user-first"):
                with self.subTest(field=field, order=order):
                    identifier = f"{field}-{order}"
                    text = "Undo that change."
                    queued = {**claude_queued(text, source_uuid="example-source", delivery_id="example-delivery"),
                              "timestamp": stamp + 60}
                    user = claude_user(text, timestamp=stamp + 120, **same_id)
                    delivery = {"type": "queue-operation", "operation": "remove", "content": text,
                                "deliveryId": "example-delivery", "timestamp": stamp + 90}
                    ordered = [queued, user] if order == "queued-first" else [user, queued]
                    path = self.home / f".claude/projects/example/{identifier}.jsonl"
                    write(path, [claude_user(f"Show a fixture for {identifier}."), *ordered, delivery, queued], stamp)
                    rows, _ = sessions.collect(self.home, self.env, NOW)
                    row = next(row for row in rows if row["id"] == identifier)
                    self.assertEqual((row["turns"], row["mid_turns"], row["active_seconds"]), (2, 1, 60))
                    self.assertTrue(row["redirected"])

    def test_structured_question_and_tool_refusal(self):
        question = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "AskUserQuestion", "input": {}}]}}
        refused = {"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "The user rejected this tool use."}]}}
        folder = self.home / ".claude/projects/example"
        write(folder / "answer.jsonl", [claude_user("Show the palette."), question, claude_user("No, thanks.")])
        write(folder / "refusal.jsonl", [claude_user("Find the palette."), claude_user("Check one more."), refused])
        rows, _ = sessions.collect(self.home, self.env, NOW)
        self.assertEqual({row["id"]: sessions.local_label(row)[2] for row in rows}, {"answer": "F", "refusal": "C"})

    def test_svg_dots_and_shares_match_the_type_at_each_boundary(self):
        for index, (axis, line, sd) in enumerate(zip(card.AXES, card.REFERENCE_LINES, (.98, .37, 1.04, .39))):
            for score in (0, line - 1, line, line + 1, 100):
                with self.subTest(index=index, score=score):
                    scores = list(card.REFERENCE_LINES)
                    scores[index] = score
                    code = card.type_for(scores)
                    row = scale_rows(card.svg(code, scores=scores, method=card.METHOD))[index]
                    mark = float(row.find(f"{SVG_NS}line").get("x1"))
                    dot = float(row.find(f"{SVG_NS}circle").get("cx"))
                    expected = NormalDist(card.logit(line), sd).cdf(card.logit(score))
                    self.assertAlmostEqual(mark, 200, places=3)
                    self.assertAlmostEqual(dot, 114 + 172 * expected, places=3)
                    favored = score >= line
                    self.assertEqual(code[index], axis[0] if favored else axis[2])
                    verdict, caption, reference = [text.text for text in row.findall(f"{SVG_NS}g/{SVG_NS}text")]
                    self.assertIn(axis[1] if favored else axis[3], verdict)
                    self.assertIn(f"{score}%", caption)
                    expected_reference = f"{axis[1]}s: {line}% or more." if index in (0, 2) else f"A typical developer: {line}%."
                    self.assertEqual(reference, expected_reference)

    def test_rounded_session_share_at_a_limit_matches_the_inclusive_side(self):
        for index, limit in enumerate(card.REFERENCE_LINES):
            wins, total = 10 * limit - 1, 1000
            labels = ["BDCM"] * wins + ["EPFS"] * (total - wins)
            scores = card.percentages(card.shares(labels))
            self.assertEqual(scores[index], limit)
            code = card.type_for(scores)
            self.assertEqual(code[index], card.AXES[index][0])
            row = scale_rows(card.svg(code, scores=scores, method=card.METHOD))[index]
            self.assertEqual(row.find(f"{SVG_NS}line").get("x1"), row.find(f"{SVG_NS}circle").get("cx"))

    def test_packaged_pngs_match_their_current_types_and_have_no_metadata(self):
        digests = json.loads(Path(__file__).with_name("persona-card-digests.json").read_text(encoding="utf-8"))
        self.assertEqual(set(digests), set(card.THEMES))
        for theme in card.THEMES:
            theme_digests = digests[theme]
            self.assertEqual(set(theme_digests), set(card.TYPES))
            folder = card.DATA / "persona-cards" if theme == card.DEFAULT_THEME else card.DATA / "persona-cards" / theme
            self.assertEqual({path.stem for path in folder.glob("*.png")}, set(card.TYPES))
            size = 0
            for code, (name, _) in card.TYPES.items():
                with self.subTest(theme=theme, code=code):
                    public = card.svg(code, personal=False, theme=theme)
                    blank = card.svg(code, theme=theme)
                    for kind, svg in (("share_svg", public), ("personal_blank_svg", blank)):
                        graphic = ElementTree.fromstring(svg)
                        self.assertEqual(graphic.find(f"{SVG_NS}title").text, f"{name} — {code}")
                        self.assertEqual(graphic.get("viewBox"), "0 0 400 590")
                        self.assertFalse(re.search(r"\d|Local rank|On-device rules|Agent-labeled",
                                                   graphic.find(f"{SVG_NS}desc").text))
                        self.assertNotRegex(svg, r'<(?:style|script|filter)\b|\b(?:style|href)=|url\(')
                        if kind == "share_svg":
                            self.assertNotIn("<text", svg)
                        self.assertEqual(hashlib.sha256(svg.encode("utf-8")).hexdigest(), theme_digests[code][kind])
                    self.assertEqual(scale_rows(public), [None] * 4)
                    self.assertTrue(all(row.find(f"{SVG_NS}line") is not None and row.find(f"{SVG_NS}circle") is None
                                        for row in scale_rows(blank)))
                    png = card.png(code, theme=theme)
                    size += len(png)
                    self.assertEqual(hashlib.sha256(png).hexdigest(), theme_digests[code]["png"])
                    self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
                    self.assertEqual(struct.unpack(">II", png[16:24]), (800, 1180))
                    self.assertEqual(png[24:26], b"\x08\x03")
                    chunks = []
                    offset = 8
                    while offset < len(png):
                        length = struct.unpack_from(">I", png, offset)[0]
                        end = offset + 8 + length
                        chunk = png[offset + 4:end]
                        self.assertEqual(zlib.crc32(chunk), struct.unpack_from(">I", png, end)[0])
                        chunks.append((chunk[:4], chunk[4:]))
                        offset = end + 4
                    self.assertEqual(offset, len(png))
                    tags = [tag for tag, _ in chunks]
                    self.assertEqual(tags[0], b"IHDR")
                    self.assertEqual(tags[-1], b"IEND")
                    self.assertEqual(set(tags), {b"IHDR", b"PLTE", b"IDAT", b"IEND"})
                    palette = dict(chunks)[b"PLTE"]
                    pixels = zlib.decompress(b"".join(data for tag, data in chunks if tag == b"IDAT"))
                    self.assertEqual(set(pixels[::801]), {0})
                    for corner in (pixels[1], pixels[800], pixels[-800], pixels[-1]):
                        self.assertEqual(palette[corner * 3:corner * 3 + 3], b"\xff\xff\xff")
            self.assertLess(size, 1_000_000)

    def test_card_theme_option_renders_blue_default_and_white_variant(self):
        write_sessions(self.home, 20)
        # Default blue theme
        self.assertEqual(self.command(agent="claude")[0], 0)
        blue_svg = (self.location / "card.svg").read_text(encoding="utf-8")
        self.assertIn('fill="#19A9EB"', blue_svg)
        self.assertIn('<circle cx="200" cy="150" r="128" fill="#FFFFFF"/>', blue_svg)
        self.assertNotIn('stroke="#DDE1E7"', blue_svg)
        self.assertEqual((self.location / "card.png").read_bytes(), card.png("BPCS", theme="blue"))

        # White theme on main command, finish, report, and copy-card
        self.assertEqual(self.command("--card-theme", "white", agent="claude")[0], 0)
        white_svg = (self.location / "card.svg").read_text(encoding="utf-8")
        self.assertIn('fill="#FFFFFF"', white_svg)
        self.assertIn('stroke="#DDE1E7"', white_svg)
        self.assertIn('<circle cx="200" cy="150" r="128" fill="#19A9EB"/>', white_svg)
        self.assertEqual((self.location / "card.png").read_bytes(), card.png("BPCS", theme="white"))

        # Finish with white theme updates both card.png and card.svg without rescanning
        self.assertEqual(self.command(agent="claude")[0], 0)
        self.assertIn('fill="#19A9EB"', (self.location / "card.svg").read_text(encoding="utf-8"))
        self.assertNotIn('stroke="#DDE1E7"', (self.location / "card.svg").read_text(encoding="utf-8"))
        self.assertEqual((self.location / "card.png").read_bytes(), card.png("BPCS", theme="blue"))
        with patch.object(sessions, "collect", side_effect=AssertionError("rescan")):
            self.assertEqual(self.command("finish", "--card-theme", "white", agent="claude")[0], 0)
        self.assertEqual((self.location / "card.png").read_bytes(), card.png("BPCS", theme="white"))
        finished_white_svg = (self.location / "card.svg").read_text(encoding="utf-8")
        self.assertIn('fill="#FFFFFF"', finished_white_svg)
        self.assertIn('stroke="#DDE1E7"', finished_white_svg)
        self.assertIn('<circle cx="200" cy="150" r="128" fill="#19A9EB"/>', finished_white_svg)
        with patch.object(sessions, "collect", side_effect=AssertionError("rescan")):
            self.assertEqual(self.command("finish", "--card-theme", "blue", agent="claude")[0], 0)
        self.assertEqual((self.location / "card.png").read_bytes(), card.png("BPCS", theme="blue"))
        finished_blue_svg = (self.location / "card.svg").read_text(encoding="utf-8")
        self.assertIn('fill="#19A9EB"', finished_blue_svg)
        self.assertIn('<circle cx="200" cy="150" r="128" fill="#FFFFFF"/>', finished_blue_svg)
        self.assertNotIn('stroke="#DDE1E7"', finished_blue_svg)

        # HTML report supports white theme (both before and after subcommand)
        report_white = self.home / "white.html"
        report_white_pre = self.home / "white-pre.html"
        self.assertEqual(self.command("report", "--html", str(report_white), "--card-theme", "white", agent="claude")[0], 0)
        self.assertEqual(self.command("--card-theme", "white", "report", "--html", str(report_white_pre), agent="claude")[0], 0)
        html_white = report_white.read_text(encoding="utf-8")
        self.assertEqual(html_white, report_white_pre.read_text(encoding="utf-8"))
        self.assertIn('stroke="#DDE1E7"', html_white)
        self.assertIn('<circle cx="200" cy="150" r="128" fill="#19A9EB"/>', html_white)

        # LinkedIn post via CLI surfaces the selected theme PNG path without clobbering clipboard
        with patch.object(social.sys, "platform", "darwin"), patch.object(social.subprocess, "run") as run:
            for theme in card.THEMES:
                status, out, err = self.command("post", "--from", "claude", "--to", "linkedin",
                                                "--card-theme", theme)
                self.assertEqual(status, 0, err)
                self.assertIn(words.PNG_ATTACHMENT.format(path=card.png_path("BPCS", theme=theme)), out)
            self.assertEqual([call.args[0][0] for call in run.call_args_list], ["open", "open"])

        # Invalid theme is rejected
        with self.assertRaises(ValueError):
            card.svg("BPCS", theme="purple")
        with self.assertRaises(ValueError):
            card.png_path("BPCS", theme="purple")

    def test_usage_reports_do_not_access_typed_content(self):
        write_sessions(self.home, 20)
        folder = self.home / ".claude/projects/example"
        write(folder / "usage.jsonl", [claude_user("Unrelated synthetic user content"),
              {"type": "assistant", "message": {"model": "claude-haiku-4-5", "id": "example",
               "content": [{"type": "text", "text": "Unrelated synthetic reply"}],
               "usage": {"input_tokens": 123, "output_tokens": 42}}}])
        loads = json.loads

        class MetadataOnly(dict):
            def get(self, key, default=None):
                if key == "content":
                    raise AssertionError("Standard report accessed message content")
                return super().get(key, default)

            def __getitem__(self, key):
                if key == "content":
                    raise AssertionError("Standard report accessed message content")
                return super().__getitem__(key)

        def check(document, **kwargs):
            if kwargs.get("object_hook") is None:
                kwargs["object_hook"] = MetadataOnly
            return loads(document, **kwargs)

        for report in ("daily", "weekly", "monthly", "session", "blocks", "causes", "cache", "prs", "compare"):
            with self.subTest(report=report), patch.object(json, "loads", side_effect=check), \
                    patch.object(sessions, "collect", side_effect=AssertionError("Read Persona sessions")):
                out, err = io.StringIO(), io.StringIO()
                status = cli.main([report, "--dir", str(self.home), "--no-cache", "--json"],
                                  env=self.env, now=NOW, out=out, err=err)
                self.assertEqual(status, 0, err.getvalue())
                self.assertNotIn("Unrelated synthetic", out.getvalue())
