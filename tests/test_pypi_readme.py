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

    def test_no_image_or_link_pypi_cannot_serve(self):
        for bad in ("<img", "<picture", "<source", "![", "```mermaid", "[!TIP]", "[!NOTE]"):
            self.assertNotIn(bad, self.text)
        for target in re.findall(r"\]\(([^)]*)\)", self.text) + re.findall(r'href="([^"]*)"', self.text):
            self.assertRegex(target, r"^https?://", target)

    def test_screenshots_become_their_output(self):
        with open(os.path.join(ROOT, "demo", "golden", "causes.txt"), encoding="utf-8") as fh:
            self.assertIn(fh.read().rstrip("\n"), self.text)

    def test_pyproject_uses_it(self):
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as fh:
            self.assertIn('readme = {file = "README.pypi.md", content-type = "text/markdown"}', fh.read())


if __name__ == "__main__":
    unittest.main()
