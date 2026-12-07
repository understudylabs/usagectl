"""Draw the usagectl logo: the CLI's spend bar as the mark (one rounded bar
split into four cause segments) next to the wordmark in Geist Mono, with the
text converted to outlines so it looks the same on every OS.

Runs inside the fonts image (needs fontTools and Geist Mono):
  docker run --rm --network none -v "$PWD:/w" -w /w usagectl-fonts:1 python scripts/make_logo.py
Writes assets/logo-light.svg, assets/logo-dark.svg and assets/mark.svg.
"""
import os

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

FONT = "/fonts/GeistMono-Medium.ttf"
WORD = "usagectl"
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")

# Four cause segments, widths in the proportions of a typical week
# (re-read, cache rebuilt after idle, new context, output).
SEGMENTS = (0.34, 0.24, 0.22, 0.20)
THEMES = {
    "light": {"word": "#13191D", "seg": ("#33566A", "#4FA6E5", "#9AA6B2", "#CDD3DC")},
    "dark": {"word": "#FFFDFA", "seg": ("#4FA6E5", "#7FBFEC", "#9AA6B2", "#5A646D")},
}


def wordmark(size):
    """(svg path data, advance width) for WORD at `size` px, baseline at y=0."""
    font = TTFont(FONT)
    gs = font.getGlyphSet()
    cmap = font.getBestCmap()
    scale = size / float(font["head"].unitsPerEm)
    pen = SVGPathPen(gs)
    x = 0.0
    for ch in WORD:
        g = cmap[ord(ch)]
        tp = TransformPen(pen, (scale, 0, 0, -scale, x, 0))
        gs[g].draw(tp)
        x += gs[g].width * scale
    return pen.getCommands(), x


def bar(x0, y0, w, h, colors, gap=3.0):
    r = h / 2.0
    parts = ['<clipPath id="b"><rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" rx="%.2f"/></clipPath>'
             % (x0, y0, w, h, r), '<g clip-path="url(#b)">']
    x = x0
    usable = w - gap * (len(SEGMENTS) - 1)
    for share, c in zip(SEGMENTS, colors):
        sw = usable * share
        parts.append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s"/>' % (x, y0, sw, h, c))
        x += sw + gap
    parts.append("</g>")
    return "".join(parts)


def logo(theme):
    t = THEMES[theme]
    size = 34.0
    path, adv = wordmark(size)
    bar_w, bar_h, gap = 92.0, 22.0, 18.0
    height = 48.0
    base = 34.0                       # wordmark baseline
    width = bar_w + gap + adv + 2
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %.2f %.2f" '
           'role="img" aria-label="usagectl">' % (round(width), height, width, height),
           "<title>usagectl</title>",
           bar(1, base - 11 - bar_h / 2.0 + 0.5, bar_w, bar_h, t["seg"]),
           '<path transform="translate(%.2f %.2f)" fill="%s" d="%s"/>' % (bar_w + gap, base, t["word"], path),
           "</svg>\n"]
    return "\n".join(svg)


def mark():
    t = THEMES["light"]
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64" role="img" '
            'aria-label="usagectl"><rect width="64" height="64" rx="14" fill="#13191D"/>%s</svg>\n'
            % bar(10, 25, 44, 14, THEMES["dark"]["seg"], gap=2))


def main():
    for theme in THEMES:
        with open(os.path.join(OUT, "logo-%s.svg" % theme), "w") as fh:
            fh.write(logo(theme))
    with open(os.path.join(OUT, "mark.svg"), "w") as fh:
        fh.write(mark())
    print("wrote assets/logo-light.svg, assets/logo-dark.svg, assets/mark.svg")


if __name__ == "__main__":
    main()
