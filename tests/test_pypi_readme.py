"""README.pypi.md (the PyPI project page) is generated from README.md and stays text only."""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import pypi_readme  # noqa: E402


class PypiReadmeTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            self.text = pypi_readme.build(fh.read())

    def test_committed_copy_is_up_to_date(self):
        with open(pypi_readme.OUT, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), self.text, "run python3 scripts/pypi_readme.py")

    def test_repository_links_keep_their_destinations(self):
        source = "[Pricing](docs/methodology.md#pricing) and [License](LICENSE)"
        expected = ("# usagectl\n\n"
                    "[Pricing](https://github.com/understudylabs/usagectl/blob/main/docs/methodology.md#pricing)"
                    " and [License](https://github.com/understudylabs/usagectl/blob/main/LICENSE)")
        self.assertEqual(pypi_readme.build(source), expected)

    def test_no_image_or_link_pypi_cannot_serve(self):
        for bad in ("<img", "<picture", "<source", "![", "```mermaid", "[!TIP]", "[!NOTE]"):
            self.assertNotIn(bad, self.text)
        for target in re.findall(r"\]\(([^)]*)\)", self.text) + re.findall(r'href="([^"]*)"', self.text):
            self.assertRegex(target, r"^https?://", target)

    def test_terminal_example_matches_the_daily_golden(self):
        with open(os.path.join(ROOT, "demo", "golden", "daily.txt"), encoding="utf-8") as fh:
            table = fh.read().split("\n┌", 1)[1]
        # Include the header and the first three dates, without the rest of the table.
        excerpt = "\n".join(("┌" + table).splitlines()[:8])
        self.assertEqual(re.findall(r"```text\n(.*?)\n```", self.text, re.S), [excerpt])

    def test_pyproject_uses_it(self):
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as fh:
            self.assertIn('readme = {file = "README.pypi.md", content-type = "text/markdown"}', fh.read())


if __name__ == "__main__":
    unittest.main()
