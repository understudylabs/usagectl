"""scripts/qa: the branch-vs-main QA runner, on the synthetic demo home (--dir).

The end-to-end tests build usagectl from local folders with uvx, so they need
uv (and the network, for the build backend); they are skipped without uvx.
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QA = os.path.join(ROOT, "scripts", "qa")
sys.path.insert(0, ROOT)


def load_qa():
    loader = importlib.machinery.SourceFileLoader("usagectl_qa", QA)
    spec = importlib.util.spec_from_loader("usagectl_qa", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


qa = load_qa()

HELP_312 = """usage: usagectl [-h] [--version] <command> ...

positional arguments:
  <command>
    daily       tokens and $ per day (default: last 7 days)
    session     tokens and $ per session, most expensive first (default: last
                7 days, top 20)
    cache       prompt-cache statistics

options:
  -h, --help    show this help message and exit
"""
HELP_39 = """positional arguments:
  <command>
    daily     tokens and $ per day (default: last 7 days)
    statusline
              one-line cache advisor for Claude Code's status line (reads its
              JSON on stdin)
    otel      take in OpenTelemetry usage

optional arguments:
"""


class HelpersTest(unittest.TestCase):
    def test_help_commands(self):
        self.assertEqual(qa.help_commands(HELP_312), ["daily", "session", "cache"])
        self.assertEqual(qa.help_commands(HELP_39), ["daily", "statusline", "otel"])
        self.assertEqual(qa.help_commands("no commands here"), [])

    def test_totals(self):
        daily = {"version": "1", "totals": {"usd": 1.2345678, "total_tokens": 99}, "rows": []}
        self.assertEqual(qa.totals(json.dumps(daily)), (1.234568, 99))
        self.assertEqual(qa.totals(json.dumps({"total_usd": 3.5, "prs": []})), (3.5, None))
        self.assertEqual(qa.totals(json.dumps({"rows": [{"total_tokens": 2}, {"total_tokens": 3}]})), (None, 5))
        self.assertIsNone(qa.totals("a table, not JSON"))

    def test_comparable_ignores_version(self):
        self.assertEqual(qa.comparable('{"version": "1", "a": 1}'), qa.comparable('{"a": 1, "version": "2"}'))

    def test_parse(self):
        self.assertIsNone(qa.parse([]))
        self.assertIsNone(qa.parse(["--help"]))
        self.assertEqual(qa.parse(["6"]), ("6", "main", None, []))
        self.assertEqual(qa.parse(["6", "cache", "--days", "7", "--base", "pypi", "--out=/x"]),
                         ("6", "pypi", "/x", ["cache", "--days", "7"]))
        with self.assertRaises(qa.UsageError):
            qa.parse(["6", "--base"])

    def test_period(self):
        self.assertTrue(qa.has_period(["--dir", "x", "--days", "3"]))
        self.assertTrue(qa.has_period(["--until=2026-12-04"]))
        self.assertFalse(qa.has_period(["--dir", "x"]))
        # 2026-12-07 noon UTC: the 7 full days before it
        win = qa.default_window(1796644800)
        self.assertEqual(win[0::2], ["--since", "--until"])
        self.assertTrue(all(re.match(r"\d{4}-\d\d-\d\d$", d) for d in win[1::2]))

    def test_out_never_inside_the_repo(self):
        for path in (ROOT, os.path.join(ROOT, "qa-out"), os.path.join(ROOT, "tests", "x")):
            with self.assertRaises(qa.UsageError):
                qa.Out(path)
        tmp = tempfile.mkdtemp()
        try:
            out = qa.Out(os.path.join(tmp, "o"))
            out.write("a.txt", "x")
            self.assertTrue(os.path.isfile(os.path.join(tmp, "o", "a.txt")))
        finally:
            shutil.rmtree(tmp)

    def test_missing_target_is_a_usage_error(self):
        r = subprocess.run([sys.executable, QA], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(r.returncode, 2)
        self.assertIn(b"scripts/qa <PR number", r.stderr)


def package_copy(dest):
    """The files a build needs, copied to dest."""
    os.makedirs(dest)
    for name in ("pyproject.toml", "MANIFEST.in", "LICENSE", "THIRD_PARTY_NOTICES", "README.md", "README.pypi.md"):
        shutil.copy(os.path.join(ROOT, name), dest)
    shutil.copytree(os.path.join(ROOT, "usagectl"), os.path.join(dest, "usagectl"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def patch(path, old, new):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    assert old in text, (path, old)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new, 1))


@unittest.skipUnless(shutil.which("uvx"), "needs uv")
class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from demo import goldens
        cls.tmp = tempfile.mkdtemp(prefix="usagectl-qa-test-")
        cls.home, cls.end = goldens.build_demo(os.path.join(cls.tmp, "demo"))
        # A branch that changes a price (totals move), breaks `session` and adds a `hello` command.
        cls.branch = package_copy(os.path.join(cls.tmp, "branch"))
        patch(os.path.join(cls.branch, "usagectl", "data", "prices.json"),
              '"input": 4.0, "output": 20.0', '"input": 4.0, "output": 40.0')
        patch(os.path.join(cls.branch, "usagectl", "cli.py"),
              '    s = sub.add_parser("statusline",',
              '    sub.add_parser("hello", help="say hello")\n    s = sub.add_parser("statusline",')
        patch(os.path.join(cls.branch, "usagectl", "cli.py"),
              "    parser = build_parser()\n",
              "    _argv = sys.argv[1:] if argv is None else argv\n"
              "    if _argv[:1] == ['hello']:\n"
              "        out.write('hello\\n')\n"
              "        return 0\n"
              "    if _argv[:1] == ['session']:\n"
              "        raise RuntimeError('broken on purpose')\n"
              "    parser = build_parser()\n")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def qa(self, *args):
        r = subprocess.run([sys.executable, QA] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           cwd=self.tmp, timeout=900)
        return r.returncode, r.stdout.decode(), r.stderr.decode()

    def test_same_build_passes(self):
        rc, out, err = self.qa(ROOT, "--base", ROOT, "--dir", self.home, "--until", self.end)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("5 pass, 0 changed, 0 new, 0 fail", out)
        self.assertRegex(out, r"\ndaily +pass +0 / [\d.]+s +0 / [\d.]+s +\$[\d,.]+ / \$[\d,.]+ ")

    def test_one_command_identical(self):
        out_dir = os.path.join(self.tmp, "out-same")
        rc, out, err = self.qa(ROOT, "daily", "--dir", self.home, "--until", self.end, "--base", ROOT,
                               "--out", out_dir)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("── branch: usagectl daily", out)
        self.assertIn("identical output", out)
        self.assertEqual(sorted(os.listdir(out_dir)), ["base.txt", "branch.txt", "diff.txt"])

    def test_branch_changes_are_reported(self):
        out_dir = os.path.join(self.tmp, "out-suite")
        rc, out, err = self.qa(self.branch, "--base", ROOT, "--dir", self.home, "--until", self.end,
                               "--out", out_dir)
        self.assertEqual(rc, 1, out + err)                       # session crashes on the branch
        rows = {line.split()[0]: line.split()[1] for line in out.splitlines()
                if line and line.split()[0] in ("daily", "weekly", "session", "causes", "prs", "hello")
                and len(line.split()) > 2 and "/" in line}
        self.assertEqual(rows, {"daily": "changed", "weekly": "changed", "session": "fail",
                                "causes": "changed", "prs": "changed", "hello": "new"})
        self.assertIn("broken on purpose", out)
        self.assertIn("0 pass, 4 changed, 1 new, 1 fail", out)
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "summary.txt")))
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "daily.diff")))

    def test_command_missing_on_base(self):
        rc, out, err = self.qa(self.branch, "hello", "--base", ROOT)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("hello\n", out)
        self.assertIn("has no `hello` command: nothing to diff against", out)

    def test_diff_against_base(self):
        rc, out, err = self.qa(self.branch, "daily", "--dir", self.home, "--until", self.end, "--base", ROOT)
        self.assertEqual(rc, 0, out + err)
        self.assertIn("── diff vs base", out)
        self.assertRegex(out, r"\n-.*\n\+")


if __name__ == "__main__":
    unittest.main()
