"""Bordered tables, bars and sparklines for the text reports, drawn with rich.

One table shape for every report: box borders, a bold header,
right-aligned numbers, dimmed breakdown rows and a highlighted Total row.
Colour only when the Style allows it (a terminal, no NO_COLOR, no
--no-color); ASCII borders and bars when the output cannot encode Unicode.

Width: columns keep their natural width when the table fits. When it does not,
bar and sparkline columns go first, then text columns are shortened with an
ellipsis, then the columns --compact hides go, then optional text columns.
Cells never wrap. --compact starts with the bar, sparkline and DETAIL columns hidden.
"""
import io
import math

# rich is imported on first use, so commands that print no table (the status
# line, which Claude Code runs after every reply) start without it.

HEAD = "bold blue"
TOTAL = "bold yellow"
SUB = "dim"
UP, DOWN = "red", "green"
BAR = "blue"

EIGHTHS = "▏▎▍▌▋▊▉█"
SPARK_CHARS = "▁▂▃▄▅▆▇█"
BAR_W = 10

# When a table is too wide, columns go by level: BARS first, then SPARKS,
# then DETAIL (the numbers --compact hides), then OPTIONAL. KEEP columns stay.
KEEP, BARS, SPARKS, DETAIL, OPTIONAL = 0, 1, 2, 3, 4
LABEL, ELASTIC = 1, 2


class Col(object):
    """head: header text; justify: left or right; drop: KEEP, BARS, SPARKS, DETAIL or OPTIONAL;
    shrink: 0 never shortened; ELASTIC (a trailing text column, such as models)
    shortened before any column is dropped; LABEL shortened only once the bars
    and sparklines are gone. min_width: the narrowest a shortened column gets."""

    def __init__(self, head, justify="right", drop=KEEP, shrink=0, min_width=8):
        self.head, self.justify, self.drop, self.shrink, self.min_width = head, justify, drop, shrink, min_width


class Row(object):
    """kind: row, sub (a breakdown row), total, or plain (a row below the total)."""

    def __init__(self, cells, kind="row"):
        self.cells, self.kind = cells, kind


def Text(s="", style=None):
    from rich.text import Text as RichText
    return RichText(s, style=style)


def cell_len(s):
    from rich.cells import cell_len as rich_cell_len
    return rich_cell_len(s)


def _console(**kw):
    from rich.console import Console
    return Console(highlight=False, markup=False, emoji=False, legacy_windows=False, _environ={}, **kw)


def _width(cell):
    text = cell.plain if hasattr(cell, "plain") else str(cell)
    return max(cell_len(line) for line in text.split("\n")) if text else 0


def _natural(cols, rows, idx):
    return [max([cell_len(cols[i].head)] + [_width(r.cells[i]) for r in rows]) for i in idx]


def _outer(widths):
    return sum(widths) + 2 * len(widths) + len(widths) + 1


def layout(cols, rows, width, compact=False):
    """(column indexes kept, their widths) for a table at most `width` wide."""
    idx = [i for i, c in enumerate(cols) if not (compact and c.drop in (BARS, SPARKS, DETAIL))]
    for level in (None, BARS, SPARKS, DETAIL, OPTIONAL):
        if level is not None:
            idx = [i for i in idx if cols[i].drop != level]
        widths = _natural(cols, rows, idx)
        excess = _outer(widths) - width
        if excess <= 0:
            return idx, widths
        least = ELASTIC if level in (None, BARS) else LABEL
        order = sorted((k for k, i in enumerate(idx) if cols[i].shrink >= least), key=lambda k: -cols[idx[k]].shrink)
        for k in order:
            give = min(excess, max(0, widths[k] - max(cols[idx[k]].min_width, cell_len(cols[idx[k]].head))))
            widths[k] -= give
            excess -= give
        if excess <= 0 or level == OPTIONAL:
            return idx, widths
    return idx, widths


def render(style, cols, rows, compact=False):
    """The table as lines of text (ANSI styles only when style.enabled)."""
    from rich import box
    from rich.table import Table
    idx, widths = layout(cols, rows, style.width, compact)
    t = Table(box=box.SQUARE if style.unicode else box.ASCII2, show_edge=True, show_header=True,
              header_style=HEAD if style.enabled else None, border_style="dim" if style.enabled else None,
              pad_edge=True, padding=(0, 1), expand=False,
              highlight=False)
    for i, w in zip(idx, widths):
        c = cols[i]
        t.add_column(Text(c.head), justify=c.justify, width=w, no_wrap=True,
                     overflow="ellipsis" if style.unicode else "crop")
    groups = _groups(rows)
    for g, group in enumerate(groups):
        for k, r in enumerate(group):
            last = k == len(group) - 1 and g < len(groups) - 1
            cells = [r.cells[i] if hasattr(r.cells[i], "plain") else Text(str(r.cells[i])) for i in idx]
            st = {"sub": SUB, "total": TOTAL}.get(r.kind) if style.enabled else None
            t.add_row(*cells, style=st, end_section=last)
    buf = io.StringIO()
    console = _console(file=buf, width=_outer(widths), color_system="standard" if style.enabled else None,
                       force_terminal=style.enabled, no_color=not style.enabled, safe_box=False)
    console.print(t)
    return [line.rstrip() for line in buf.getvalue().rstrip("\n").split("\n")]


def _groups(rows):
    """A row and its breakdown rows form one group; the total and the rows after it one each."""
    out = []
    for r in rows:
        if r.kind == "sub" and out and out[-1][0].kind == "row":
            out[-1].append(r)
        else:
            out.append([r])
    return out


# ------------------------------------------------------------------ cells

def bar(frac, style, width=BAR_W, color=BAR):
    """A horizontal bar `frac` (0..1) of `width` cells, in eighths of a cell."""
    frac = max(0.0, min(1.0, frac or 0.0))
    if not style.unicode:
        return Text("#" * int(round(frac * width)))
    eighths = int(round(frac * width * 8))
    s = "█" * (eighths // 8) + (EIGHTHS[eighths % 8 - 1] if eighths % 8 else "")
    if not s and frac > 0:
        s = EIGHTHS[0]
    return Text(s, style=color if style.enabled else None)


def split_bar(a, b, style, width=BAR_W):
    """Two parts of one bar, `a` solid then `b` shaded; full width is a + b."""
    tot = a + b
    if tot <= 0:
        return Text("")
    na = int(round(width * a / tot))
    full, light = ("█", "░") if style.unicode else ("#", ".")
    t = Text(full * na, style=BAR if style.enabled else None)
    t.append(light * (width - na), style="dim" if style.enabled else None)
    return t


def spark(values, style, top=None):
    """One cell per value, ▁ to █ against `top` (default: the largest); blank for 0."""
    if not style.unicode:
        return Text("")
    top = top if top is not None else (max(values) if values else 0)
    out = ""
    for v in values:
        n = len(SPARK_CHARS)
        out += " " if v <= 0 or top <= 0 else SPARK_CHARS[max(0, min(n - 1, int(math.ceil(v / top * n)) - 1))]
    return Text(out, style=BAR if style.enabled else None)


def colored(s, color, style):
    return Text(s, style=color if style.enabled else None)


def room(style, cols, rows, i, compact=False):
    """The widest column `i` can be while the rest of the table keeps its layout."""
    idx, widths = layout(cols, rows, style.width, compact)
    others = sum(w for k, w in zip(idx, widths) if k != i)
    return max(cols[i].min_width, style.width - others - 3 * len(idx) - 1 - 2)


def ansi(text, style):
    """A Text as a plain string, with its colours when style.enabled."""
    if not style.enabled:
        return text.plain
    buf = io.StringIO()
    _console(file=buf, width=max(1, cell_len(text.plain)) + 1, color_system="standard",
             force_terminal=True).print(text, end="")
    return buf.getvalue()
