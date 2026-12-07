"""Render terminal output (with ANSI colours) as an SVG terminal window.

Standard library only. Every text run is placed on an exact column grid
(`textLength`), so columns line up whatever monospace font the viewer has:
an SVG shown through <img> cannot load web fonts, so it uses the system
mono stack.

  python3 scripts/term_svg.py --theme dark --command "usagectl daily" < out.txt > daily-dark.svg
"""
import argparse
import re
import sys
from xml.sax.saxutils import escape

FONT = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace"
SIZE = 13
CW = 7.8          # column width (px)
LH = 20           # line height (px)
PAD = 22
BAR = 34

# Colours from the design tokens (ink, paper, harbor, signal, status colours).
THEMES = {
    "dark": {"bg": "#0C0E10", "bar": "#15181B", "border": "#2A2F34", "fg": "#ECEEF0", "muted": "#9AA6B2",
             "prompt": "#4FA6E5", "dot": "#3A4148", "33": "#FBBF24", "32": "#4ADE80", "31": "#F87171",
             "34": "#4FA6E5", "36": "#7FBFEC"},
    "light": {"bg": "#FFFDFA", "bar": "#ECEFF3", "border": "#DDE1E7", "fg": "#13191D", "muted": "#5A646D",
              "prompt": "#33566A", "dot": "#CDD3DC", "33": "#B45309", "32": "#15803D", "31": "#C23B2A",
              "34": "#1F6FB2", "36": "#0E7490"},
}

SGR = re.compile(r"\x1b\[([0-9;]*)m")


def BOX(ch):
    """Box-drawing and block characters: drawn as shapes, not glyphs, so table
    borders join up and bars are solid whatever the font and line height."""
    return 0x2500 <= ord(ch) <= 0x259F


# box-drawing character -> arms from the cell centre (up, down, left, right)
ARMS = {"─": "lr", "│": "ud", "┌": "dr", "┐": "dl", "└": "ur", "┘": "ul", "├": "udr", "┤": "udl",
        "┬": "dlr", "┴": "ulr", "┼": "udlr"}
ROUND = {"╭": "dr", "╮": "dl", "╰": "ur", "╯": "ul"}   # rounded corners (the daily chart)
LEFT_EIGHTHS = "▏▎▍▌▋▊▉"     # 1/8 .. 7/8 of a cell, from the left
LOWER_EIGHTHS = "▁▂▃▄▅▆▇█"   # 1/8 .. 8/8 of a cell, from the bottom
ASCENT = 14                   # baseline to the top of a cell (px)


def shapes(col, s, baseline, fill):
    """SVG for a run of box-drawing and block characters starting at `col`."""
    out, top = [], baseline - ASCENT
    for k, ch in enumerate(s):
        x = PAD + (col + k) * CW
        cx, cy = x + CW / 2, top + LH / 2
        if ch in ROUND:
            ends = [{"u": (cx, top), "d": (cx, top + LH), "l": (x, cy), "r": (x + CW, cy)}[a] for a in ROUND[ch]]
            out.append('<path d="M%.1f %.1fQ%.1f %.1f %.1f %.1f" stroke="%s" stroke-width="1.6" fill="none"/>'
                       % (ends[0][0], ends[0][1], cx, cy, ends[1][0], ends[1][1], fill))
        elif ch in ARMS:
            d = ""
            for arm in ARMS[ch]:
                end = {"u": (cx, top), "d": (cx, top + LH), "l": (x, cy), "r": (x + CW, cy)}[arm]
                d += "M%.1f %.1fL%.1f %.1f" % (cx, cy, end[0], end[1])
            out.append('<path d="%s" stroke="%s" stroke-width="1" fill="none" stroke-linecap="square"/>' % (d, fill))
        elif ch in LEFT_EIGHTHS or ch in LOWER_EIGHTHS:
            h = LH - 6
            if ch in LEFT_EIGHTHS:
                w, rh = CW * (LEFT_EIGHTHS.index(ch) + 1) / 8.0, h
            else:
                w, rh = CW, h * (LOWER_EIGHTHS.index(ch) + 1) / 8.0
            out.append('<rect x="%.1f" y="%.1f" width="%.2f" height="%.1f" fill="%s"/>'
                       % (x, top + 3 + h - rh, w + (0.4 if w == CW else 0), rh, fill))
        else:   # shading and the rest: a light full cell
            out.append('<rect x="%.1f" y="%.1f" width="%.2f" height="%d" fill="%s" opacity="0.35"/>'
                       % (x, top + 3, CW + 0.4, LH - 6, fill))
    return out


def parse(line):
    """[(text, bold, dim, colour)] runs of one line."""
    runs, bold, dim, color, pos = [], False, False, None, 0
    for m in SGR.finditer(line):
        if m.start() > pos:
            runs.append((line[pos:m.start()], bold, dim, color))
        for code in (m.group(1) or "0").split(";"):
            if code in ("0", ""):
                bold, dim, color = False, False, None
            elif code == "1":
                bold = True
            elif code == "2":
                dim = True
            elif code in ("31", "32", "33", "34", "36"):
                color = code
            elif code == "39":
                color = None
            elif code == "22":
                bold = dim = False
        pos = m.end()
    if pos < len(line):
        runs.append((line[pos:], bold, dim, color))
    return runs


def _pieces(text):
    """(column offset, piece) for each word; non-ASCII characters get their own
    cell. Spaces are never drawn, so whitespace handling cannot shift columns."""
    out = []
    for m in re.finditer(r"\S+", text):
        word, start, buf, bstart = m.group(0), m.start(), "", m.start()
        for i, ch in enumerate(word):
            if ord(ch) < 128:
                if not buf:
                    bstart = start + i
                buf += ch
            elif BOX(ch) and out and BOX(out[-1][1][-1]) and out[-1][0] + len(out[-1][1]) == start + i and not buf:
                out[-1] = (out[-1][0], out[-1][1] + ch)     # one continuous run for a border or a bar
            else:
                if buf:
                    out.append((bstart, buf))
                    buf = ""
                out.append((start + i, ch))
        if buf:
            out.append((bstart, buf))
    return out


def render(text, command, theme="dark", cols=80, title=None):
    """`command` may hold several lines (a shell continuation with " \\");
    `title` is the window title (default: the command)."""
    return render_steps([(command, text)], theme, cols, title or command.split("\n")[0])


def render_steps(steps, theme="dark", cols=80, title=None):
    """One terminal window for several commands: steps = [(command or None,
    output)]. A None command shows its output with no prompt line (e.g. a
    status line, which has no command of its own). The window widens to the
    longest line when that is over `cols`."""
    t = THEMES[theme]
    title = title or next(c for c, _ in steps if c).split("\n")[0]
    blocks = []
    for command, text in steps:
        prompt = command.split("\n") if command else []
        blocks.append((prompt, text.rstrip("\n").split("\n")))
    longest = max([len(SGR.sub("", line)) for _, lines in blocks for line in lines] +
                  [len(p) + 2 for prompt, _ in blocks for p in prompt])
    cols = max(cols, longest)
    rows = sum(len(prompt) + (1 if prompt else 0) + len(lines) for prompt, lines in blocks) + len(blocks) - 1
    width = int(PAD * 2 + cols * CW)
    height = int(BAR + PAD + rows * LH + PAD - LH)
    o = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" '
         'aria-label="%s">' % (width, height, width, height, escape(title + " output"))]
    o.append('<rect x="0.5" y="0.5" width="%d" height="%d" rx="12" fill="%s" stroke="%s"/>'
             % (width - 1, height - 1, t["bg"], t["border"]))
    o.append('<path d="M0.5 12.5a12 12 0 0 1 12-12h%d a12 12 0 0 1 12 12v%dh-%dz" fill="%s"/>'
             % (width - 25, BAR - 12, width - 1, t["bar"]))
    o.append('<line x1="0.5" y1="%d.5" x2="%d" y2="%d.5" stroke="%s"/>' % (BAR, width - 1, BAR, t["border"]))
    for i in range(3):
        o.append('<circle cx="%d" cy="%d" r="5.5" fill="%s"/>' % (20 + i * 18, BAR // 2, t["dot"]))
    o.append('<text x="%d" y="%d" text-anchor="middle" font-family="%s" font-size="12" fill="%s">%s</text>'
             % (width // 2, BAR // 2 + 4, FONT, t["muted"], escape(title)))
    o.append('<g font-family="%s" font-size="%d">' % (FONT, SIZE))
    y = [BAR + PAD + 10]

    def cell_text(col, s, fill, weight):
        w = ' font-weight="600"' if weight else ""
        return ('<text x="%.1f" y="%d" fill="%s"%s textLength="%.1f" lengthAdjust="spacingAndGlyphs">%s</text>'
                % (PAD + col * CW, y[0], fill, w, len(s) * CW, escape(s)))

    for n, (prompt, lines) in enumerate(blocks):
        if n:
            y[0] += LH
        for k, pline in enumerate(prompt):
            if k == 0:
                o.append(cell_text(0, "$", t["prompt"], True))
            for off, piece in _pieces(pline):
                o.append(cell_text(2 + off, piece, t["fg"], True))
            y[0] += LH
        if prompt:
            y[0] += LH
        for line in lines:
            col = 0
            for s, bold, dim, color in parse(line):
                fill = t[color] if color else (t["muted"] if dim else t["fg"])
                for off, piece in _pieces(s):
                    if BOX(piece[0]):
                        o.extend(shapes(col + off, piece, y[0], fill))
                    else:
                        o.append(cell_text(col + off, piece, fill, bold))
                col += len(s)
            y[0] += LH
    o.append("</g></svg>")
    return "\n".join(o) + "\n"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--theme", choices=sorted(THEMES), default="dark")
    p.add_argument("--command", required=True)
    a = p.parse_args()
    sys.stdout.write(render(sys.stdin.read(), a.command, a.theme))


if __name__ == "__main__":
    main()
