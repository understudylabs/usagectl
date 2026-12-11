import io
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synth import Home, build_sample, epoch, iso, pin_tz  # noqa: E402

from usagectl import cli, traces  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "usagectl")


def setUpModule():
    pin_tz()


def run(argv, now=None):
    out, err = io.StringIO(), io.StringIO()
    rc = cli.main(argv, now=now or epoch("2026-12-05", 9), out=out, err=err, env={})
    return rc, out.getvalue(), err.getvalue()


class ExitCodeTest(unittest.TestCase):
    def setUp(self):
        self.h = Home()

    def tearDown(self):
        self.h.cleanup()

    def test_no_traces_exits_1_with_fix(self):
        rc, out, err = run(["causes", "--dir", self.h.root])
        self.assertEqual(rc, 1)
        self.assertIn("No coding-agent traces under", err)
        self.assertIn("Use --dir PATH.", err)
        self.assertEqual(out, "")

    def test_bad_arguments_exit_2(self):
        for argv in (["causes", "--days", "0"], ["causes", "--days", "-3"], ["causes", "--since", "2026-13-40"],
                     ["daily", "--compare"], ["causes", "--since", "2026-12-05", "--until", "2026-12-01"],
                     ["daily", "--fix", "nope"], ["why"], ["daily", "--by", "launcher"], ["daily", "--json", "--csv"],
                     ["daily", "--order", "up"], ["daily", "--tz", "Nowhere/City"], ["prs", "--by", "cause"],
                     ["statusline", "--compact"]):
            with mock.patch("sys.stderr", new=io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    run(argv + ["--dir", self.h.root])
            self.assertEqual(cm.exception.code, 2, argv)

    def test_unknown_harness_exit_2(self):
        os.makedirs(self.h.path(".claude", "projects"))
        with mock.patch("sys.stderr", new=io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                run(["causes", "--harness", "cursor", "--dir", self.h.root])
        self.assertEqual(cm.exception.code, 2)

    def test_empty_window_message_exit_0(self):
        os.makedirs(self.h.path(".claude", "projects"))
        for cmd in ("causes", "daily", "session", "compare", "prs"):
            rc, out, err = run([cmd, "--dir", self.h.root])
            self.assertEqual(rc, 0)
            self.assertTrue(out.startswith("No model calls between "), (cmd, out))
        rc, out, err = run(["causes", "--dir", self.h.root])
        self.assertEqual(out, "No model calls between 2026-11-29 and 2026-12-05\n")
        rc, out, err = run(["causes", "--json", "--dir", self.h.root])
        d = json.loads(out)
        self.assertTrue(d["empty"])
        self.assertEqual(d["schema"], "usagectl.causes/2")
        rc, out, err = run(["daily", "--csv", "--dir", self.h.root])
        self.assertEqual(out.splitlines()[0].split(",")[:2], ["date", "input_tokens"])
        self.assertEqual(len(out.splitlines()), 1)

    def test_ctrl_c_exits_130_without_partial_output(self):
        os.makedirs(self.h.path(".claude", "projects"))
        with mock.patch.object(traces, "load", side_effect=KeyboardInterrupt):
            rc, out, err = run(["causes", "--dir", self.h.root])
        self.assertEqual(rc, 130)
        self.assertEqual(out, "")

    def test_default_window_is_last_7_local_days(self):
        f = self.h.cc_file()
        self.h.write_lines(f, [Home.cc_assistant(iso("2026-11-28", 23, 59), "old", out=1000000),
                               Home.cc_assistant(iso("2026-11-29", 0, 1), "new", out=1000000)])
        rc, out, err = run(["causes", "--json", "--dir", self.h.root])
        d = json.loads(out)
        self.assertEqual(d["window"]["from"], "2026-11-29")
        self.assertEqual(d["window"]["to"], "2026-12-05")
        self.assertAlmostEqual(d["total_usd"], 20.0, places=6)

    def test_harness_filter(self):
        build_sample(self.h)
        rc, out, err = run(["causes", "--json", "--harness", "codex,pi", "--dir", self.h.root,
                            "--since", "2026-11-28", "--until", "2026-12-04"])
        self.assertEqual(set(json.loads(out)["by_harness"]), {"codex", "pi"})

    def test_debug_goes_to_stderr(self):
        build_sample(self.h)
        rc, out, err = run(["causes", "--debug", "--dir", self.h.root])
        self.assertIn("debug: read", err)
        self.assertNotIn("debug", out)


class NoNetworkTest(unittest.TestCase):
    NET = re.compile(r"^\s*(?:import|from)\s+(?!urllib\.parse import (?:urlsplit|urlencode)$)"
                     r"(socket|urllib|http|ssl|requests|ftplib|smtplib|xmlrpc|asyncio)\b", re.M)

    # The `usagectl otel serve` receiver listens on loopback; it is the only
    # module allowed the http server, and it may never import a client.
    LISTENER = "otel_server.py"
    CLIENT = re.compile(r"^\s*(?:import|from)\s+(urllib|http\.client|ssl|requests|ftplib|smtplib|xmlrpc)\b", re.M)

    def test_package_imports_no_network_module(self):
        for dirpath, _, files in os.walk(PKG):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(dirpath, name)) as fh:
                        text = fh.read()
                    if name == self.LISTENER:
                        self.assertIsNone(self.CLIENT.search(text), name)
                        self.assertEqual(re.findall(r"^\s*(?:import|from)\s+(\S+)", text, re.M),
                                         ["sys", "threading", "http.server", ".otel"])
                    elif name == "persona_publish.py":
                        # The explicit publish/unpublish commands are the only
                        # opt-in network client; normal reports never import it.
                        self.assertEqual(re.findall(r"^\s*(from urllib\.\w+ import [^\n]+)$", text, re.M),
                                         ["from urllib.error import HTTPError, URLError", "from urllib.parse import urlsplit",
                                          "from urllib.request import HTTPRedirectHandler, Request, build_opener"])
                        self.assertNotRegex(text, r"^\s*(?:import|from) (?:socket|http|requests|ssl)\b")
                    else:
                        self.assertIsNone(self.NET.search(text), name)

    def test_only_otel_serve_imports_the_listener(self):
        for dirpath, _, files in os.walk(PKG):
            for name in files:
                if name.endswith(".py") and name != "cli.py":
                    with open(os.path.join(dirpath, name)) as fh:
                        self.assertNotIn("otel_server", fh.read(), name)

    def test_runs_with_networking_modules_blocked(self):
        h = Home()
        try:
            build_sample(h)
            code = ("import sys\n"
                    "for m in ('socket', '_socket', 'ssl', 'urllib.request', 'http.client'):\n"
                    "    sys.modules[m] = None\n"
                    "from usagectl import cli\n"
                    "sys.exit(cli.main(['causes', '--dir', sys.argv[1], '--since', '2026-11-28', '--until', '2026-12-04']))\n")
            res = subprocess.run([sys.executable, "-c", code, h.root], cwd=ROOT, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=dict(os.environ, TZ="Europe/Paris"))
            self.assertEqual(res.returncode, 0, res.stderr.decode())
            self.assertIn(b"API-equivalent", res.stdout)
        finally:
            h.cleanup()

    def test_module_help_runs(self):
        res = subprocess.run([sys.executable, "-m", "usagectl", "--help"], cwd=ROOT, stdout=subprocess.PIPE)
        self.assertEqual(res.returncode, 0)
        for cmd in (b"daily", b"weekly", b"monthly", b"session", b"blocks", b"causes", b"compare", b"prs"):
            self.assertIn(cmd, res.stdout)


if __name__ == "__main__":
    unittest.main()
