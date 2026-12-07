"""The README never shows stale output: regenerate the demo data, rerun every
README command on it and compare with demo/golden/. Also checks that every
`usagectl` / `python3 -m usagectl` line in the README still parses."""
import os
import re
import shlex
import shutil
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from demo import goldens  # noqa: E402

from usagectl import cli  # noqa: E402


class DemoGoldenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tz = os.environ.get("TZ")
        goldens.pin_utc()
        cls.home, cls.end = goldens.build_demo()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(os.path.dirname(cls.home), ignore_errors=True)
        if cls._tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = cls._tz
        import time
        time.tzset()

    def test_demo_is_deterministic(self):
        again, _ = goldens.build_demo()
        try:
            for dirpath, dirs, files in os.walk(self.home):
                dirs[:] = [d for d in dirs if d != ".git"]   # the demo clone: checked through its log below
                for name in files:
                    a = os.path.join(dirpath, name)
                    b = os.path.join(again, os.path.relpath(a, self.home))
                    if name.endswith(".db"):
                        continue   # SQLite pages may differ; their rows are checked via the goldens
                    with open(a, "rb") as fa, open(b, "rb") as fb:
                        self.assertEqual(fa.read(), fb.read(), name)
        finally:
            shutil.rmtree(os.path.dirname(again), ignore_errors=True)

    def test_outputs_match_goldens(self):
        for name, command in goldens.COMMANDS:
            text = goldens.golden_text(name, command, self.home, self.end)
            with open(os.path.join(goldens.GOLDEN, name), encoding="utf-8") as fh:
                self.assertEqual(text, fh.read(), "%s drifted: run python3 demo/goldens.py" % name)

    def test_demo_clone_is_deterministic(self):
        import subprocess
        if not shutil.which("git"):
            self.skipTest("needs git")
        again, _ = goldens.build_demo()
        try:
            logs = [subprocess.run(["git", "--git-dir", os.path.join(h, "code", "storefront", ".git"), "log",
                                    "--format=%H %ct %s", "main"], stdout=subprocess.PIPE, check=True).stdout
                    for h in (self.home, again)]
            self.assertEqual(logs[0], logs[1])
            self.assertIn(b"Merge pull request #412 from", logs[0])
        finally:
            shutil.rmtree(os.path.dirname(again), ignore_errors=True)

    def test_demo_has_no_real_paths(self):
        for dirpath, dirs, files in os.walk(self.home):
            dirs[:] = [d for d in dirs if d != ".git"]
            for name in files:
                if name.endswith(".db"):
                    continue
                with open(os.path.join(dirpath, name), encoding="utf-8") as fh:
                    text = fh.read()
                self.assertNotIn("/Users/", text, name)


class ReadmeCommandsTest(unittest.TestCase):
    def test_json_excerpt_matches_golden(self):
        import json
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        excerpt = json.loads(re.search(r"```json\n(.*?)```", readme, re.S).group(1))
        with open(os.path.join(goldens.GOLDEN, "daily.json"), encoding="utf-8") as fh:
            full = json.load(fh)
        for key in ("schema", "window", "unit"):
            self.assertEqual(excerpt[key], full[key], key)
        ex = excerpt["rows"][0]
        fr = [r for r in full["rows"] if r["date"] == ex["date"]][0]
        for key, value in ex.items():
            self.assertEqual(value, fr[key], key)

    def test_readme_flags_table_matches_the_parser(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        table = readme[readme.index("| Flag | Reports | |"):]
        table = table[:table.index("\n\n")]
        parser = cli.build_parser()
        sub = [a for a in parser._actions if a.dest == "command"][0].choices
        reports = [c for c in sub if c not in ("statusline", "otel")]   # not reports
        groups = {"all": reports, "periods": list(cli.PERIODS)}
        rows = 0
        for line in table.splitlines()[2:]:
            cells = [c.strip() for c in line.replace("\\|", "/").strip("|").split("|")]
            flags = re.findall(r"`(--[\w-]+)", cells[0])
            names = []
            for part in cells[1].split(","):
                part = part.strip().strip("`")
                names += groups.get(part, [part])
            for cmd in reports:
                opts = sub[cmd]._option_string_actions
                for flag in flags:
                    self.assertEqual(flag in opts, cmd in names, (flag, cmd))
            rows += 1
        self.assertGreaterEqual(rows, 10)

    def test_every_readme_command_parses(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        lines, lang = [], None
        for raw in readme.replace("\\\n", " ").splitlines():
            if raw.startswith("```"):
                lang = None if lang is not None else (raw[3:].strip() or "plain")
                continue
            if lang not in ("sh", "bash", "shell", "console"):
                continue
            for part in raw.split("#")[0].split(" | ")[0].split(" > ")[0].split("&&"):
                # "usagectl ARGS", "python3 -m usagectl ARGS", or uvx/pipx "... usagectl ARGS"
                m = re.search(r"(?:^|\s)(?:usagectl|-m usagectl)((?:\s+[^\s]+)*)\s*$", part.strip())
                if m and not part.strip().startswith(("pipx", "pip ", "uv tool ", "git ", "cd ")):
                    lines.append(m.group(1).strip())
        self.assertGreater(len(lines), 5)
        parser = cli.build_parser()
        for args in lines:
            words = shlex.split(args)
            if words in (["--help"], ["--version"]):
                continue
            try:
                ns = parser.parse_args(words)
            except SystemExit:
                self.fail("README command does not parse: usagectl %s" % args)
            self.assertIsNotNone(ns.command, args)


if __name__ == "__main__":
    unittest.main()
