"""Regenerate the demo output and compare with demo/golden/. Check that
the usage examples in the README and report reference still parse."""
import os
import re
import shlex
import shutil
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS = os.path.join(ROOT, "docs", "reports.md")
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


class DocumentedCommandsTest(unittest.TestCase):
    def test_json_excerpt_matches_golden(self):
        import json
        with open(REPORTS, encoding="utf-8") as fh:
            reports = fh.read()
        excerpt = json.loads(re.search(r"```json\n(.*?)```", reports, re.S).group(1))
        with open(os.path.join(goldens.GOLDEN, "daily.json"), encoding="utf-8") as fh:
            full = json.load(fh)
        for key in ("schema", "window", "unit"):
            self.assertEqual(excerpt[key], full[key], key)
        ex = excerpt["rows"][0]
        fr = [r for r in full["rows"] if r["date"] == ex["date"]][0]
        for key, value in ex.items():
            self.assertEqual(value, fr[key], key)

    def test_report_flags_table_matches_the_parser(self):
        with open(REPORTS, encoding="utf-8") as fh:
            reports_doc = fh.read()
        table = reports_doc[reports_doc.index("| Flag | Reports | |"):]
        table = table[:table.index("\n\n")]
        parser = cli.build_parser()
        sub = [a for a in parser._actions if a.dest == "command"][0].choices
        reports = [c for c in sub if c not in ("statusline", "otel", "persona")]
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

    def test_documented_commands_parse(self):
        parser = cli.build_parser()
        pages = ((os.path.join(ROOT, "README.md"), 6),
                 (os.path.join(ROOT, "docs", "commands.md"), 12),
                 (REPORTS, 1))
        for path, minimum in pages:
            with self.subTest(path=path), open(path, encoding="utf-8") as fh:
                blocks = re.findall(r"^```(?:sh|bash|shell|console)\n(.*?)^```", fh.read(), re.M | re.S)
                commands = []
                for block in blocks:
                    for line in block.replace("\\\n", " ").splitlines():
                        parts = re.split(r" \| | && ", line)
                        for part in parts:
                            words = shlex.split(part.split(" > ", 1)[0], comments=True)
                            if words[:1] == ["usagectl"]:
                                commands.append(words[1:])
                            elif words[:2] == ["uvx", "usagectl"]:
                                commands.append(words[2:])
                            elif words[:3] in (["uv", "run", "usagectl"], ["python3", "-m", "usagectl"]):
                                commands.append(words[3:])
                self.assertGreaterEqual(len(commands), minimum)
                for args in commands:
                    if args in (["--help"], ["--version"]):
                        continue
                    try:
                        ns = parser.parse_args(args)
                    except SystemExit:
                        self.fail("Documented command does not parse: usagectl %s" % shlex.join(args))
                    self.assertIsNotNone(ns.command, args)


if __name__ == "__main__":
    unittest.main()
