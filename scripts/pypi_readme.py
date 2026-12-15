"""Write README.pypi.md, the project description shown on PyPI, from README.md.

PyPI needs absolute URLs for images and links:
- each screenshot (<picture> of assets/screens/<name>-light.svg) becomes the
  same command's output as a text block, from demo/golden/<name>.txt;
- the hero GIF uses an absolute GitHub URL, and the logo, badges and
  section links are left out;
- mermaid diagrams are left out; GitHub alerts (> [!TIP]) become plain quotes;
- repository-relative links point to the files on GitHub's main branch;
- links to headings in the README become plain text.

  python3 scripts/pypi_readme.py          rewrite README.pypi.md
  python3 -m unittest tests.test_pypi_readme   fail when it drifts
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "README.pypi.md")
GITHUB_MAIN = "https://github.com/understudylabs/usagectl/blob/main/"
HERO_URL = "https://raw.githubusercontent.com/understudylabs/usagectl/main/assets/hero.gif"
SCREEN = re.compile(r"<picture>.*?assets/screens/([a-z-]+)-light\.svg.*?</picture>", re.S)
CENTER = re.compile(r'<p align="center">\s*(.*?)\s*</p>\n*', re.S)
LINK = re.compile(r"\[([^\]]+)\]\((?!https?://)([^)]*)\)")


def _center(m):
    body = m.group(1)
    if "<b>" in body:                  # the tagline: keep it as bold text
        text = re.sub(r"<br>\s*", " ", re.sub(r"</?b>", "", body))
        return "**%s**\n\n" % " ".join(text.split())
    hero = re.search(r'<img\b[^>]*\bsrc="assets/hero\.gif"[^>]*>', body)
    if hero:
        return hero.group().replace('src="assets/hero.gif"', 'src="%s"' % HERO_URL) + "\n\n"
    return ""                          # logo, badges, section links


def _screen(m):
    with open(os.path.join(ROOT, "demo", "golden", m.group(1) + ".txt"), encoding="utf-8") as fh:
        out = fh.read().rstrip("\n")
    return "```text\n%s\n```" % out


def _link(m):
    label, target = m.groups()
    if not target or target.startswith("#"):
        return label
    return "[%s](%s%s)" % (label, GITHUB_MAIN, target)


def build(readme):
    text = CENTER.sub(_center, readme)
    text = SCREEN.sub(_screen, text)
    text = re.sub(r"```mermaid\n.*?```\n\n?", "", text, flags=re.S)
    text = re.sub(r"^> \[!(\w+)\]$", lambda m: "> **%s**" % m.group(1).capitalize(), text, flags=re.M)
    text = LINK.sub(_link, text)
    return "# usagectl\n\n" + text.lstrip()


def main():
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
        text = build(fh.read())
    if "--check" in sys.argv:
        with open(OUT, encoding="utf-8") as fh:
            sys.exit(0 if fh.read() == text else "README.pypi.md is out of date: python3 scripts/pypi_readme.py")
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(text)
    print("wrote README.pypi.md")


if __name__ == "__main__":
    main()
