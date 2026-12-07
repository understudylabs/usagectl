"""A line chart of $ per day, drawn with box characters (as asciichart does).

    $64.11 ┤      ╭──────────╮
           │     ╭╯          ╰───
    $32.06 ┤     │
           │    ╭╯
     $0.00 ┼────╯
           └┬──────┬──────┬──────┬
            Nov 28 Nov 29 Nov 30 Dec 1

Every day of the window is one point; points are joined by straight lines,
one character column at a time. The y-axis starts at $0.
"""
import time

HEIGHT = 8           # rows above the zero line
TICK_EVERY = 2       # a labelled tick every 2 rows: 5 ticks
MIN_DAYS = 3
MIN_WIDTH = 60
MAX_STEP = 14        # columns between two days, at most


def _label(v, top):
    return "$" + ("{:,.0f}" if top >= 100 else "{:,.2f}").format(v)


def _day_label(day):
    t = time.strptime(day, "%Y-%m-%d")
    return "%s %d" % (time.strftime("%b", t), t.tm_mday)


def render(days, values, width, color=None, dim=None):
    """Lines of the chart, or [] when there is nothing to draw. days: 'YYYY-MM-DD'
    in order; values: $ per day; color/dim: functions that wrap text in a style."""
    color = color or (lambda s: s)
    dim = dim or (lambda s: s)
    top = max(values) if values else 0
    if len(values) < MIN_DAYS or top <= 0 or width < MIN_WIDTH:
        return []
    labels = [_label(top * r / HEIGHT, top) for r in range(0, HEIGHT + 1, TICK_EVERY)]
    lw = max(len(x) for x in labels)
    room = width - lw - 2
    if len(values) > room:                       # more days than columns: the latest ones
        days, values = days[-room:], values[-room:]
    n = len(values)
    step = max(1, min(MAX_STEP, (room - 1) // (n - 1)))
    cols = step * (n - 1) + 1
    series = []
    for x in range(cols):
        i, f = divmod(x, step)
        v = values[i] if f == 0 else values[i] + (values[i + 1] - values[i]) * f / float(step)
        series.append(int(round(v / top * HEIGHT)))
    grid = [[" "] * cols for _ in range(HEIGHT + 1)]   # grid[0] is the top row
    for x in range(cols - 1):
        a, b = series[x], series[x + 1]
        if a == b:
            grid[HEIGHT - a][x] = "─"
            continue
        grid[HEIGHT - b][x] = "╰" if a > b else "╭"
        grid[HEIGHT - a][x] = "╮" if a > b else "╯"
        for y in range(min(a, b) + 1, max(a, b)):
            grid[HEIGHT - y][x] = "│"
    grid[HEIGHT - series[-1]][cols - 1] = "─"
    lines = []
    for row in range(HEIGHT + 1):
        level = HEIGHT - row
        if level % TICK_EVERY == 0:
            head = labels[level // TICK_EVERY].rjust(lw) + " " + ("┼" if level == 0 else "┤")
        else:
            head = " " * lw + " │"
        lines.append(dim(head) + color("".join(grid[row]).rstrip()))
    # x axis: a tick under each labelled day, labels that do not overlap
    names = [_day_label(d) for d in days]
    every = 1
    while every < n and step * every < max(len(x) for x in names) + 1:
        every += 1
    axis = [" "] * cols
    under = [" "] * room
    free = 0                                     # first column a label may start at
    for i in range(0, n, every):
        x = i * step
        start = min(x, room - len(names[i]))
        if start < free:
            continue
        axis[x] = "┬"
        for k, ch in enumerate(names[i]):
            under[start + k] = ch
        free = start + len(names[i]) + 1
    lines.append(dim(" " * lw + " └" + "".join(axis).replace(" ", "─")))
    lines.append(dim(" " * (lw + 2) + "".join(under).rstrip()))
    return lines
