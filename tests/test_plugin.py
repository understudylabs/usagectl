"""The Claude Code plugin, its marketplace entry, the skill and the command stay in
step with the CLI: the manifests parse and point to files that exist, the names
match the package, and every `usagectl ...` command the skill or the command
tells an agent to run parses in the CLI's own parser."""
import glob
import json
import os
import re
import shlex
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from usagectl import cli  # noqa: E402

PLUGIN_JSON = os.path.join(ROOT, ".claude-plugin", "plugin.json")
MARKETPLACE_JSON = os.path.join(ROOT, ".claude-plugin", "marketplace.json")


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def frontmatter(path):
    """Top-level keys of a Markdown file's YAML frontmatter, enough for SKILL.md:
    `key: value`, folded `key: >-` blocks and `- item` lists. Standard library only."""
    text = read(path)
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise AssertionError("%s has no frontmatter" % path)
    out, key = {}, None
    for line in m.group(1).splitlines():
        top = re.match(r"([A-Za-z][\w-]*):\s*(.*)$", line)
        if top:
            key, value = top.group(1), top.group(2).strip()
            out[key] = [] if value == "" else ("" if value in (">", ">-", "|", "|-") else value.strip("\"'"))
        elif key is not None and line.strip().startswith("- ") and isinstance(out[key], list):
            out[key].append(line.strip()[2:])
        elif key is not None and isinstance(out[key], str):
            out[key] = (out[key] + " " + line.strip()).strip()
    return out


def project_name():
    return re.search(r'^name\s*=\s*"([^"]+)"', read(os.path.join(ROOT, "pyproject.toml")), re.M).group(1)


def plugin_dir():
    """The plugin folder the marketplace's first entry points to."""
    entry = json.loads(read(MARKETPLACE_JSON))["plugins"][0]
    return os.path.normpath(os.path.join(ROOT, entry["source"]))


class ManifestTest(unittest.TestCase):
    def test_plugin_json(self):
        manifest = json.loads(read(PLUGIN_JSON))
        self.assertEqual(manifest["name"], project_name())
        self.assertTrue(manifest["description"])
        for key in ("homepage", "repository"):
            self.assertRegex(manifest[key], r"^https://github\.com/[\w.-]+/[\w.-]+$")
        for key in ("skills", "commands", "agents", "hooks", "mcpServers"):
            for path in ([manifest[key]] if isinstance(manifest.get(key), str) else manifest.get(key) or []):
                self.assertTrue(path.startswith("./"), path)
                self.assertTrue(os.path.exists(os.path.join(ROOT, path)), path)

    def test_marketplace_json(self):
        market = json.loads(read(MARKETPLACE_JSON))
        self.assertRegex(market["name"], r"^[A-Za-z0-9._-]+$")
        self.assertTrue(market["owner"]["name"])
        names = [p["name"] for p in market["plugins"]]
        self.assertIn(project_name(), names)
        for entry in market["plugins"]:
            self.assertTrue(entry["source"].startswith("./"), entry["source"])
            target = os.path.normpath(os.path.join(ROOT, entry["source"]))
            manifest = os.path.join(target, ".claude-plugin", "plugin.json")
            self.assertTrue(os.path.isfile(manifest), manifest)
            self.assertEqual(json.loads(read(manifest))["name"], entry["name"])

    def test_plugin_has_the_skill_and_the_command(self):
        name = json.loads(read(PLUGIN_JSON))["name"]
        self.assertTrue(os.path.isfile(os.path.join(plugin_dir(), "skills", name, "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(plugin_dir(), "skills", "persona", "SKILL.md")))
        # /usagectl:causes, named after the CLI command it runs; never "usage", which
        # Claude Code's built-in /usage already means.
        commands = sorted(os.path.basename(p) for p in glob.glob(os.path.join(plugin_dir(), "commands", "*.md")))
        self.assertEqual(commands, ["causes.md"])
        self.assertIn("/%s:causes" % name, read(os.path.join(ROOT, "README.md")))
        self.assertIn("/%s:causes" % name, read(os.path.join(plugin_dir(), "skills", name, "SKILL.md")))

    def test_one_repository_url(self):
        """Every GitHub URL of this project in the plugin files and the README is the one
        in plugin.json, so a rename of the repository is a search and replace."""
        repo = json.loads(read(PLUGIN_JSON))["repository"]
        owner = repo.split("/")[3]
        files = [PLUGIN_JSON, MARKETPLACE_JSON, os.path.join(ROOT, "README.md")]
        files += glob.glob(os.path.join(plugin_dir(), "skills", "*", "SKILL.md"))
        files += glob.glob(os.path.join(plugin_dir(), "commands", "*.md"))
        for path in files:
            for url in re.findall(r"github\.com[/:]%s/([\w.-]+)" % re.escape(owner), read(path)):
                self.assertEqual(url.rstrip("."), repo.split("/")[4], path)

    def test_install_lines_pin_the_release(self):
        """The skill's and the command's `uvx usagectl@<version>` runs and pre-approved
        rules name this package version, never an unpinned latest."""
        from usagectl import __version__
        files = glob.glob(os.path.join(plugin_dir(), "skills", "*", "SKILL.md"))
        files += glob.glob(os.path.join(plugin_dir(), "commands", "*.md"))
        seen = 0
        for path in files:
            text = read(path)
            self.assertNotRegex(text, r"uvx(?: --offline)? usagectl(?!@)", path)
            for version in re.findall(r"uvx(?: --offline)? usagectl@(\S+?)[\s`)]", text):
                seen += 1
                self.assertEqual(version, __version__, path)
        self.assertGreater(seen, 3)

    def test_installs_come_from_pypi(self):
        """No install line in the shipped or user-facing files points at a git URL."""
        skip = {".git", "tests", "build", "dist", "node_modules", "__pycache__", ".venv", "venv"}
        seen = 0
        for top, dirs, names in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in skip and not d.endswith(".egg-info")]
            for name in names:
                path = os.path.join(top, name)
                try:
                    text = read(path)
                except (UnicodeDecodeError, OSError):
                    continue
                seen += 1
                self.assertNotIn("git+https://", text, path)
                self.assertNotIn("git+ssh://", text, path)
        self.assertGreater(seen, 10)


class SkillTest(unittest.TestCase):
    def setUp(self):
        self.paths = glob.glob(os.path.join(plugin_dir(), "skills", "*", "SKILL.md"))
        self.assertTrue(self.paths)

    def test_frontmatter(self):
        for path in self.paths:
            meta = frontmatter(path)
            # Agent Skills spec: name 1-64 lowercase letters, digits and hyphens, equal to
            # the folder name; description 1-1024 characters.
            self.assertRegex(meta.get("name", ""), r"^[a-z0-9]+(-[a-z0-9]+)*$", path)
            self.assertLessEqual(len(meta["name"]), 64)
            self.assertEqual(meta["name"], os.path.basename(os.path.dirname(path)))
            self.assertTrue(meta.get("description"), path)
            self.assertLessEqual(len(meta["description"]), 1024)

    def test_skill_triggers(self):
        description = frontmatter(os.path.join(plugin_dir(), "skills", "usagectl", "SKILL.md"))["description"].lower()
        for phrase in ("limit", "tokens", "money", "change", "pull request", "over time", "cache"):
            self.assertIn(phrase, description)

    def test_command_frontmatter(self):
        for path in glob.glob(os.path.join(plugin_dir(), "commands", "*.md")):
            self.assertTrue(frontmatter(path).get("description"), path)


class CommandsParseTest(unittest.TestCase):
    """Each `usagectl ...` in the skill and the command parses in the CLI."""

    PLACEHOLDERS = {"N": "7", "<days>": "7", "YYYY-MM-DD": "2026-11-28", "AGENT": "claude"}

    def test_persona_pin_targets_the_release_with_html_and_publish_commands(self):
        from usagectl import __version__
        self.assertGreaterEqual(tuple(map(int, __version__.split("."))), (0, 7, 0))
        parser = cli.build_parser()
        for words in (("notice",), ("report", "--html", "card.html"),
                      ("publish", "--preview"), ("publish", "--confirm", "receipt"),
                      ("post", "--to", "x"), ("copy-card",), ("unpublish",)):
            self.assertEqual(parser.parse_args(["persona", *words]).action, words[0])

    def commands(self):
        files = glob.glob(os.path.join(plugin_dir(), "skills", "*", "SKILL.md"))
        files += glob.glob(os.path.join(plugin_dir(), "commands", "*.md"))
        found = []
        for path in files:
            for span in re.findall(r"`([^`\n]+)`", read(path)):
                m = re.search(r"(?:^|\s)usagectl(?:@[\w.]+)?\s+(\w.*)$", span)
                if m:
                    found.append((path, m.group(1)))
        return found

    def test_named_commands_parse(self):
        found = self.commands()
        subcommands = set()
        parser = cli.build_parser()
        for path, args in found:
            words = [self.PLACEHOLDERS.get(w, w) for w in shlex.split(args) if w != "*"]
            try:
                ns = parser.parse_args(words)
            except SystemExit:
                self.fail("%s: usagectl %s does not parse" % (os.path.basename(path), args))
            subcommands.add(ns.command)
        self.assertLessEqual(set(cli.PERIODS) | {"causes", "cache", "compare", "prs", "statusline", "persona"}, subcommands)
        flat = " ".join(a for _, a in found)
        for needed in ("causes --json", "daily --json --days", "cache --json", "compare --json", "prs --json"):
            self.assertIn(needed, flat)
        for gone in ("why", "--fix", "--explain"):
            self.assertNotIn(gone, flat.split())

    def test_allowed_tools_name_real_commands(self):
        for path in glob.glob(os.path.join(plugin_dir(), "skills", "*", "SKILL.md")) + \
                glob.glob(os.path.join(plugin_dir(), "commands", "*.md")):
            for rule in frontmatter(path).get("allowed-tools", []):
                m = re.match(r"Bash\((?:.* )?usagectl(?:@[\w.]+)? (\w+)", rule)
                if m:
                    self.assertIn(m.group(1), cli.PERIODS + ("causes", "cache", "compare", "prs", "statusline"), rule)


if __name__ == "__main__":
    unittest.main()
