"""Rebuild every README asset from the synthetic demo data.

  python3 scripts/build_assets.py            goldens + screenshots (stdlib only)
  python3 scripts/build_assets.py --all      also the logo and the GIFs (Docker)

Steps:
1. demo data: demo/make_demo.py writes a fake home folder (nothing real);
2. goldens: demo/golden/* = the README commands' output on it;
3. screenshots: assets/screens/<command>-{light,dark}.svg from the same output;
4. --all: logo (fontTools in Docker) and the hero GIF (VHS in Docker), both run with
   --network none once their images are built from assets/docker/.
"""
import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from demo import goldens  # noqa: E402
import term_svg  # noqa: E402

SCREENS = tuple((name[:-4], command) for name, command in goldens.COMMANDS if name.endswith(".txt"))
TITLES = {"statusline": "Claude Code status line · usagectl statusline", "otel": "usagectl otel"}
IMAGES = {"fonts": ("usagectl-fonts:1", "Dockerfile.fonts"), "vhs": ("usagectl-vhs:3", "Dockerfile.vhs")}


def screenshots(home, end):
    out = os.path.join(ROOT, "assets", "screens")
    os.makedirs(out, exist_ok=True)
    for name, command in SCREENS:
        steps = goldens.steps(name + ".txt", command, home, end, color=True)
        title = TITLES.get(name, command)
        for theme in ("light", "dark"):
            with open(os.path.join(out, "%s-%s.svg" % (name, theme)), "w", encoding="utf-8") as fh:
                fh.write(term_svg.render_steps(steps, theme, title=title))
    print("wrote assets/screens/*.svg")


BADGES = (("python", "python", "3.9+", "#33566A"), ("deps", "dependencies", "rich", "#33566A"),
          ("offline", "network", "offline · no telemetry", "#33566A"))


def badges():
    """Self-hosted flat badges (no third-party badge service)."""
    out = os.path.join(ROOT, "assets", "badges")
    os.makedirs(out, exist_ok=True)
    for name, label, value, color in BADGES:
        lw, vw = 10 + 6.6 * len(label), 10 + 6.6 * len(value)
        w = lw + vw
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="20" role="img" aria-label="{l}: {v}">'
               '<title>{l}: {v}</title><clipPath id="r"><rect width="{w:.0f}" height="20" rx="3"/></clipPath>'
               '<g clip-path="url(#r)"><rect width="{lw:.0f}" height="20" fill="#5A646D"/>'
               '<rect x="{lw:.0f}" width="{vw:.0f}" height="20" fill="{c}"/></g>'
               '<g fill="#FFFDFA" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
               '<text x="{lx:.1f}" y="14">{l}</text><text x="{vx:.1f}" y="14">{v}</text></g></svg>\n').format(
            w=w, lw=lw, vw=vw, c=color, l=label, v=value, lx=lw / 2, vx=lw + vw / 2)
        with open(os.path.join(out, name + ".svg"), "w", encoding="utf-8") as fh:
            fh.write(svg)
    print("wrote assets/badges/*.svg")


def docker(image_key, *args):
    tag, dockerfile = IMAGES[image_key]
    if subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode != 0:
        subprocess.run(["docker", "build", "-t", tag, "-f", os.path.join("assets", "docker", dockerfile),
                        os.path.join("assets", "docker")], cwd=ROOT, check=True)
    subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", "%s:/w" % ROOT, "-w", "/w", tag] + list(args),
                   cwd=ROOT, check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--all", action="store_true", help="also rebuild the logo and the GIF (needs Docker)")
    a = p.parse_args()
    goldens.write_all()
    home, end = goldens.build_demo()
    try:
        screenshots(home, end)
        badges()
    finally:
        shutil.rmtree(os.path.dirname(home), ignore_errors=True)
    if a.all:
        docker("fonts", "python", "scripts/make_logo.py")
        docker("vhs", "demo/hero.tape")
        print("wrote assets/hero.gif")


if __name__ == "__main__":
    main()
