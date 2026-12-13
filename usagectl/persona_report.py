"""Render Persona results as plain text or a self-contained HTML page."""

import json
from hashlib import sha256
from html import escape
from importlib.resources import files
from textwrap import wrap
from time import monotonic

from . import __version__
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

    def finish(self, logs):
        seconds = round(monotonic() - self.started)
        self.update(self.total, force=True)
        self.complete(words.READ_STEP, words.READ_RESULT.format(logs=logs, seconds=seconds))

    def axis(self, index, labels):
        step = words.AXIS_STEPS[index]
        if self.live:
            self._live(step, "")
        share = card.axis_share(index, labels)
        self.complete(step, words.AXIS_COMPLETE)
        return share


DRAWINGS = {code: "\n".join(lines) for code, lines in json.loads(
    (files("usagectl") / "data" / "persona-drawings.json").read_text(encoding="utf-8")
).items()}


def axes(shares, limits, method):
    for index, (counts, score, (left, right), limit) in enumerate(zip(
            shares, card.percentages(shares), card.SCALE_LABELS, limits)):
        detail = card.share_detail(index, score, limit, method, counts=counts)
        heading = words.NOT_MEASURABLE if score is None else card.axis_side(index, score, limit)
        yield (left, right, score, card.axis_position(index, score, method), limit,
               heading, detail, words.AXIS_EXPLANATIONS[index])


def summary(shares):
    return words.SESSION_SUMMARY.format(total=shares[1][1], days=HISTORY_DAYS)


def _wrapped(text, spaces):
    indent = " " * spaces
    return wrap(text, width=78, initial_indent=indent, subsequent_indent=indent)


def plain(code, shares, *, method=None, limits=None):
    name, description = card.TYPES[code]
    title = words.TITLE.format(name=name, code=code, family=card.FAMILIES[code[:2]])
    lines = [DRAWINGS[code], "", *_wrapped(title, 2), *_wrapped(description, 2)]
    limits = card.reference_lines(method, limits)
    population = method in card.POPULATIONS
    label_width = max(len(left) for left, _ in card.SCALE_LABELS)
    for left, right, score, position, limit, heading, detail, explanation in axes(shares, limits, method):
        lines.extend(("", *_wrapped(heading, 2)))
        for sentence in (*detail, explanation):
            lines.extend(_wrapped(sentence, 4))
        bar = list("─" * 21)
        tick = None if population else (limit + 2) // 5
        dot = None if position is None else int((position + 2.5) / 5)
        if population and dot == 10:
            dot = 9 if score < limit else 11
        if tick is not None:
            bar[tick] = "┼"
        if dot is not None:
            bar[dot] = "●"
        lines.append(f"  {left:>{label_width}} {''.join(bar)} {right}")
        if tick is not None and dot == tick:
            lines.append(" " * (label_width + 3 + tick) + "┼")
    lines.append("")
    lines.extend(_wrapped(summary(shares), 2))
    body = "\n".join(lines) + "\n"
    digest = sha256(body.encode("utf-8")).hexdigest()[:6]
    return body + words.REPORT_INTEGRITY.format(version=__version__, digest=digest) + "\n"


def html(code, shares, *, method=None, limits=None, theme=card.DEFAULT_THEME):
    name, description = card.TYPES[code]
    family = card.FAMILIES[code[:2]]
    title = words.TITLE.format(name=name, code=code, family=family)
    cards = []
    limits = card.reference_lines(method, limits)
    population = method in card.POPULATIONS
    for left, right, _, position, limit, heading, detail, explanation in axes(shares, limits, method):
        if population:
            dot = "" if position is None else (
                '<svg viewBox="0 0 240 8" preserveAspectRatio="none">'
                f'<path d="M{position * 2.4:g} 4h.01"/></svg>')
            track = f'<div class="track population">{dot}</div>'
        else:
            dot = "" if position is None else f'<i style="left:{position}%"></i>'
            track = f'<div class="track" style="--line:{limit}%">{dot}</div>'
        sentence = f'<p>{escape(detail[0])} <span class="reference">{escape(detail[1])}</span></p>' if detail else ""
        cards.append(f'<li><strong>{escape(heading)}</strong>{sentence}<p>{escape(explanation)}</p>'
                     '<div class="scale" aria-hidden="true">'
                     f'<span>{escape(left)}</span>{track}'
                     f'<span>{escape(right)}</span></div></li>')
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
.description,footer{{color:var(--muted-foreground,var(--muted))}} .description{{margin:0 0 22px}}
ul{{list-style:none;margin:0;padding:0;border-top:1px solid var(--border,var(--rule))}}
li{{padding:9px 0 10px;border-bottom:1px solid var(--border,var(--rule))}}
li strong{{font-size:14px}} li p{{font-size:13px;margin:2px 0}}
.reference{{display:inline-block}}
.scale{{display:grid;grid-template-columns:75px 1fr 75px;align-items:center;gap:10px;font:11px ui-monospace,monospace;margin:7px 0 3px}}
.scale span:last-child{{text-align:right}} .track{{position:relative;height:4px;background:var(--secondary,var(--track));border-radius:4px}}
.track::before,.track i{{position:absolute;top:50%;transform:translate(-50%,-50%);background:var(--accent-ink,var(--accent))}}
.track:not(.population)::before{{content:"";left:var(--line);height:14px;width:1px}} .track i{{height:8px;width:8px;border-radius:50%}}
.population>svg{{display:block;width:100%;height:8px;position:absolute;top:-2px;overflow:visible}}
.population path{{stroke:var(--accent-ink,var(--accent));stroke-width:8;stroke-linecap:round;vector-effect:non-scaling-stroke}}
footer{{font-size:12px;margin-top:15px}} figure{{margin:0;min-width:0}}
figure>svg{{display:block;height:auto;width:100%;max-width:400px;margin-inline:auto;box-shadow:0 12px 34px #13191d23;border-radius:14px}}
@media(max-width:550px){{main{{grid-template-columns:1fr}}figure>svg{{max-width:250px}}}}
</style>
<main><article><p class="eyebrow">{escape(family)} <span>{code}</span></p>
<h1>{escape(words.INSTRUMENT_NAME.format(name=name))}</h1><p class="description">{escape(description)}</p>
<ul>{''.join(cards)}</ul><footer>{escape(summary(shares))}</footer></article>
<figure>{card.svg(code, personal=False, theme=theme)}</figure></main>
</html>
'''
