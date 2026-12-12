"""Render Persona results as plain text or a self-contained HTML page."""

from html import escape
from time import monotonic

from . import persona_card as card
from . import persona_copy as words
from .persona_sessions import HISTORY_DAYS


class Progress:
    def __init__(self, err):
        self.err = err
        self.live = err.isatty()
        self.started = monotonic()
        self.last = float("-inf")
        self.width = self.total = 0
        if self.live:
            self._live(words.READ_STEP, "")

    def start(self, total):
        self.total = total
        self.update(0, force=True)

    def _live(self, step, progress, elapsed=0):
        spinner = "|/-\\"[int(elapsed * 8) % 4]
        line = words.STEP_PROGRESS.format(step=step, progress=progress, spinner=spinner).rstrip()
        self.err.write("\r" + line.ljust(self.width))
        self.err.flush()
        self.width = max(self.width, len(line))

    def update(self, done, *, force=False):
        if not self.live:
            return
        now = monotonic()
        if not force and now - self.last < .15:
            return
        filled = 20 * done // self.total if self.total else 0
        bar = "#" * filled + "-" * (20 - filled)
        elapsed = now - self.started
        self._live(words.READ_STEP, words.READING.format(bar=bar, done=done, total=self.total,
                                                        seconds=round(elapsed)), elapsed)
        self.last = now

    def end_line(self):
        if self.width:
            self.err.write("\n")
            self.err.flush()
            self.width = 0

    def complete(self, step, result):
        line = words.STEP_COMPLETE.format(step=step, result=result)
        self.err.write(("\r" + line.ljust(self.width) if self.width else line) + "\n")
        self.err.flush()
        self.width = 0

    def finish(self, logs, typed):
        seconds = round(monotonic() - self.started)
        self.update(self.total, force=True)
        self.complete(words.READ_STEP, words.READ_RESULT.format(logs=logs, typed=typed, seconds=seconds))
        return seconds

    def axis(self, index, labels):
        step = words.AXIS_STEPS[index]
        if self.live:
            self._live(step, "")
        share = card.axis_share(index, labels)
        self.complete(step, axis_result(index, share))
        return share


def axis_result(index, share):
    count, total = share
    if not total:
        return words.NOT_MEASURABLE
    score = card.percentages([share])[0]
    first, second = card.SCALE_LABELS[index]
    return words.AXIS_RESULT.format(counts=words.AXIS_PROGRESS[index].format(count=count, total=total),
                                   side=second if score >= card.REFERENCE_LINES[index] else first)


DRAWINGS = {
    "BDCS": r"""        \    /
         \  /
     .----\/----.
    (____________)
    | \/\/\/\/\/ |
    '------------'""",
    "BDCM": r"""          ______________
     ____/             /
    /_________________/
    | || ||| || ||| ||
    | ||||||||||||||||
    |_|____________|_|
     |      /_\     |""",
    "BDFS": r"""       ______    ____
     .'      '. /    \
    (__________|______)
    |\  /\  /\ |\ /\ |
     \ /  \/  / \   /
      '------'   '---'""",
    "BDFM": r"""      --o--           --o--
        |  ,---.,---.   |
     ,--|--\___/\___/---|-,
     \____/  .----.   \___/
       |    /      \    |
       |   |   ()   |   |
      /|\   \______/   /|\
""".rstrip(),
    "BPCS": r"""          _       /
         o|o     /
          |     /
        ,_|_,  /
        ) | ( /
       / f|f \/
       \__A__/
          '""",
    "BPCM": r"""          o|o
           |
           |       /
        .--|--.   /
        ) f|f (  /
       /   #   \/
       \_______/
           |""",
    "BPFS": r"""                 .oooooo
          ______/------'
     _/\_/ ======______
    /   [=] [=]  ____/
    \__ o  o  __/
       '-----'""",
    "BPFM": r"""                     .o.o.
        _   ________/----o|
     __/ \_/ ============o'
    /   [=] [=] ___/
    \         o/
     '--------'""",
    "EDCS": r"""                  _/
     ____________/ |
    '  __________  |
       |        |\_|
       |        |
       '========'""",
    "EDCM": r"""     __    .------.
    /  \  / .----. \
    |   \/ / | | |\ '--.
    |   /\ \_'_'_.'/   '
    \__/  \______./""",
    "EDFS": r"""          _ _ _       /
       __|_|_|_|_____/ |
    --'   | | |        |
       '-------------\_|
         '------'""",
    "EDFM": r"""     _________
    (_________)
      \     /    _
       |   |  __/o\
       |   | /     |
       |   ||-|-|-||
       \    \_____/
        '--------'""",
    "EPCS": r"""          ___
       --'   \
              |o
              |o  _
             /o  / )
            |o  / /
            \__/_/""",
    "EPCM": r"""    _
    \`-.__
     `-.o `--.__
        `-.o.o  `--.   /
           `--.o.o  `./
               `--.__/""",
    "EPFS": r"""       __________________
      /_________________/\
     |[][][][][][][][][]| |
     |__________________|/""",
    "EPFM": r"""     ____________________________
    |  ()   o o o  o o o   o o  |
    '------|------------------|-'""",
}


def axes(shares):
    for index, ((count, total), score, line, (left, right)) in enumerate(zip(
            shares, card.percentages(shares), card.REFERENCE_LINES, card.SCALE_LABELS)):
        counts = words.AXIS_COUNTS[index].format(count=count, total=total)
        detail = (words.AXIS_NO_SAMPLE if score is None else words.AXIS_FIGURES).format(
            counts=counts, percent=score, line=line)
        position = None if score is None else card.scale_position(index, score)
        strength = words.NOT_MEASURABLE if score is None else card.score_display(index, score)
        yield left, right, position, strength, detail


def summary(shares, seconds):
    timing = "" if seconds is None else words.SCORE_TIME.format(seconds=seconds)
    return words.SESSION_SUMMARY.format(total=shares[1][1], days=HISTORY_DAYS, timing=timing)


def plain(code, shares, seconds):
    name, description = card.TYPES[code]
    title = words.TITLE.format(name=name, code=code, family=card.FAMILIES[code[:2]])
    lines = [*("  " + line.rstrip() for line in DRAWINGS[code].splitlines()), "", f"  {title}",
             f"  {description}", ""]
    label_width = max(len(left) for left, _ in card.SCALE_LABELS)
    end_width = max(len(right) for _, right in card.SCALE_LABELS)
    for left, right, position, strength, detail in axes(shares):
        bar = list("──────────┼──────────")
        if position is not None:
            bar[int(20 * position + .5)] = "●"
        lines.extend((f"  {left:>{label_width}} {''.join(bar)} {right:<{end_width}}  {strength}",
                      " " * (label_width + 3) + detail))
    lines.extend(("", "  " + summary(shares, seconds)))
    return "\n".join(lines) + "\n"


def html(code, shares, seconds):
    name, description = card.TYPES[code]
    family = card.FAMILIES[code[:2]]
    title = words.TITLE.format(name=name, code=code, family=family)
    cards = []
    for left, right, position, strength, detail in axes(shares):
        dot = "" if position is None else f'<i style="left:{position * 100:g}%"></i>'
        cards.append(f'<li><strong>{escape(strength)}</strong><div class="scale" aria-hidden="true">'
                     f'<span>{escape(left)}</span><div class="track">{dot}</div><span>{escape(right)}</span>'
                     f'</div><small>{escape(detail)}</small></li>')
    return f'''<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>{escape(title)}</title>
<style>
:root {{color-scheme:light dark;--paper:#fffdfa;--ink:#13191d;--muted:#5a646d;--rule:#dde1e7;--track:#eceff3;--accent:#33566a}}
@media(prefers-color-scheme:dark){{:root{{--paper:#0e1316;--ink:#f4f2ee;--muted:#aab3bb;--rule:#263038;--track:#1f282e;--accent:#80c5ed}}}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--background,var(--paper));color:var(--foreground,var(--ink));font:16px/1.55 system-ui,sans-serif}}
main{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,.76fr);align-items:start;gap:clamp(16px,4vw,56px);padding:clamp(16px,4vw,64px)}}
.eyebrow{{display:flex;gap:12px;align-items:center;color:var(--accent-ink,var(--accent));font:600 12px ui-monospace,monospace;text-transform:uppercase;letter-spacing:.12em;margin:0}}
.eyebrow span{{border:1px solid var(--border,var(--rule));border-radius:7px;padding:4px 7px}}
h1{{font-size:clamp(34px,7vw,72px);letter-spacing:-.06em;line-height:1.02;margin:13px 0 12px}}
.description,small,footer{{color:var(--muted-foreground,var(--muted))}} .description{{margin:0 0 22px}}
ul{{list-style:none;margin:0;padding:0;border-top:1px solid var(--border,var(--rule))}}
li{{padding:9px 0 10px;border-bottom:1px solid var(--border,var(--rule))}}
li strong{{font-size:14px}} small{{font-size:12px}}
.scale{{display:grid;grid-template-columns:75px 1fr 75px;align-items:center;gap:10px;font:11px ui-monospace,monospace;margin:7px 0 3px}}
.scale span:last-child{{text-align:right}} .track{{position:relative;height:4px;background:var(--secondary,var(--track));border-radius:4px}}
.track::before,.track i{{position:absolute;top:50%;transform:translate(-50%,-50%);background:var(--accent-ink,var(--accent))}}
.track::before{{content:"";left:50%;height:10px;width:1px}} .track i{{height:10px;width:10px;border-radius:50%}}
footer{{font-size:12px;margin-top:15px}} figure{{margin:0;min-width:0}}
figure>svg{{display:block;height:auto;width:100%;max-width:400px;margin-inline:auto;box-shadow:0 12px 34px #13191d23;border-radius:14px}}
@media(max-width:550px){{main{{grid-template-columns:1fr}}figure>svg{{max-width:250px}}}}
</style>
<main><article><p class="eyebrow">{escape(family)} <span>{code}</span></p>
<h1>{escape(words.INSTRUMENT_NAME.format(name=name))}</h1><p class="description">{escape(description)}</p>
<ul>{''.join(cards)}</ul><footer>{escape(summary(shares, seconds))}</footer></article>
<figure>{card.svg(code, personal=False)}</figure></main>
</html>
'''
