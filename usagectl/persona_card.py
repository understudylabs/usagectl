"""Render the 16 instrument cards as self-contained SVG images."""

import html
import json
import re
from math import erfc, log, sqrt
from pathlib import Path

from . import persona_copy as words

DATA = Path(__file__).parent / "data"
V3_METHOD = "instrument-local-v3"
METHOD = "instrument-local-v4"
AXES = (("B", "Builder", "E", "Explorer"), ("D", "Delegator", "P", "Pair"),
        ("C", "Controller", "F", "Free spirit"), ("M", "Marathoner", "S", "Sprinter"))
AXIS_KEYS = tuple(axis[1].lower() for axis in AXES)
POPULATIONS = json.loads((DATA / "persona-populations.json").read_text(encoding="utf-8"))
METHOD_LINES = {V3_METHOD: (55, 25, 35, 55), **{
    method: tuple(population["axes"][axis]["line"] for axis in AXIS_KEYS)
    for method, population in POPULATIONS.items()
}}
REFERENCE_LINES = METHOD_LINES[METHOD]
WIDTH, HEIGHT = 400, 590
PERSONAL_SCORED_HEIGHT = 711
THEMES = ("blue", "white")
DEFAULT_THEME = "blue"
TYPES = words.INSTRUMENTS
FAMILIES = {"BD": "Percussion", "BP": "Strings", "ED": "Brass", "EP": "Woodwinds"}
SCALE_LABELS = tuple((axis[3], axis[1]) for axis in AXES)
SCALE_LEFT, SCALE_RIGHT = 114, 286
SCALE_TOP, SCALE_STEP = 493, 26
ART_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
ART_SHADOW = re.compile(r'<ellipse cx="200" cy="262"[^>]*/>')
ART_DISC = re.compile(r'^<circle cx="200" cy="150" r="128" fill="#[0-9A-Fa-f]{6}"/>')
LOGO_VIEW_BOX = "0 0 1350.0000 177.1414"


def shares(labels):
    labels = tuple(labels)
    return [axis_share(index, labels) for index in range(len(AXES))]


def axis_share(index, labels):
    positive, _, negative, _ = AXES[index]
    count, total = 0, 0
    for label in labels:
        letter = label[index]
        count += letter == positive
        total += letter in (positive, negative)
    return [count, total]


def percentages(shares):
    return [(200 * count + total) // (2 * total) if total else None for count, total in shares]


def type_for(scores, *, method=METHOD):
    return "".join(axis[0] if score is not None and score >= line else axis[2]
                   for axis, score, line in zip(AXES, validate_scores(scores), METHOD_LINES[method]))


def validate_scores(scores):
    if len(scores) != 4 or any(value is None and index != 2 or value is not None and
                             (type(value) is not int or not 0 <= value <= 100)
                             for index, value in enumerate(scores)):
        raise ValueError(words.INVALID_SCORES)
    return scores


def axis_side(index, score, line):
    left, right = SCALE_LABELS[index]
    return right if score >= line else left


def logit(percentage):
    clamped = min(99.5, max(0.5, percentage))
    return log(clamped / (100 - clamped))


def axis_percentile(index, score, method):
    if score is None or method not in POPULATIONS:
        return None
    axis = POPULATIONS[method]["axes"][AXIS_KEYS[index]]
    distance = logit(axis["line"]) - logit(score)
    return erfc(distance / (axis["sd"] * sqrt(2))) / 2


def axis_position(index, score, method):
    percentile = axis_percentile(index, score, method)
    return score if percentile is None else 100 * percentile


def axis_verdict(index, score, line, method):
    if score is None:
        return words.NOT_MEASURABLE
    side = axis_side(index, score, line)
    percentile = axis_percentile(index, score, method)
    near = abs(score - line) <= 5 if percentile is None else .4 <= percentile <= .6
    if method in METHOD_LINES:
        template = words.AXIS_NEAR_VERDICT if near else words.AXIS_VERDICT
        return template.format(side=side, article="an" if side == "Explorer" else "a")
    template = words.AXIS_NEAR_LINE_VERDICT if near else words.AXIS_LINE_VERDICT
    return template.format(side=side)


def share_detail(index, score, line, method, *, counts=None):
    if score is None:
        return ()
    reference = words.AXIS_TYPICAL if method in METHOD_LINES else words.AXIS_LINE
    if method in POPULATIONS and POPULATIONS[method]["axes"][AXIS_KEYS[index]].get("judgement"):
        reference = words.AXIS_CUTOFF
    sample = "" if counts is None else words.AXIS_COUNT.format(count=counts[0], total=counts[1])
    share = words.AXIS_SHARES[index].format(percent=score, sample=sample,
                                           tools=words.AXIS_WITH_TOOLS if counts is not None else "")
    return share, reference.format(line=line, side=AXES[index][1])


def reference_lines(method, custom=None):
    return METHOD_LINES.get(method, REFERENCE_LINES if custom is None else custom)


def score_lines(scores, *, method=None, lines=None):
    validate_scores(scores)
    lines = reference_lines(method, lines)
    return [words.NOT_MEASURABLE if score is None else
            words.SHARE_LINE.format(verdict=axis_verdict(index, score, line, method),
                                    detail=" ".join(share_detail(index, score, line, method)))
            for index, (score, line) in enumerate(zip(scores, lines))]


def validate_theme(theme):
    if theme not in THEMES:
        raise ValueError(words.INVALID_THEME)
    return theme


def artwork(shapes):
    return ART_SHADOW.sub("", shapes, count=1)


def _outline(lines, glyphs, colors):
    groups = []
    for font, scale, x, y, fill, positions in lines:
        fill = colors.get(fill, fill)
        paths = []
        for glyph, dx, dy in positions:
            shift = f' transform="translate({dx} {dy})"' if dx or dy else ""
            paths.append(f'<path d="{glyphs[font][glyph]}"{shift}/>')
        groups.append(f'<g fill="{fill}" transform="translate({x} {y}) scale({scale} {-scale})">'
                      f'{"".join(paths)}</g>')
    return "".join(groups)


def _scale_x(percentage):
    return SCALE_LEFT + (SCALE_RIGHT - SCALE_LEFT) * percentage / 100


def _scales(scores, ink, lines, method):
    rows = []
    measured = scores is not None
    if not measured:
        scores = (None,) * len(AXES)
    for index, (line, score) in enumerate(zip(lines, scores)):
        row = (525 + 56 * index) if measured else SCALE_TOP + SCALE_STEP * index
        limit = _scale_x(50 if method in POPULATIONS else line)
        dot = "" if score is None else (
            f'<circle cx="{_scale_x(axis_position(index, score, method)):g}" cy="{row:g}" r="3.5" fill="{ink}"/>')
        left, right = SCALE_LABELS[index]
        captions = ""
        if measured:
            verdict = axis_verdict(index, score, line, method)
            captions = (f'<text x="26" y="{row - 37:g}" fill="{ink}" font-size="12" font-weight="700">'
                        f'{html.escape(verdict)}</text>')
            captions += "".join(f'<text x="26" y="{row - offset:g}" fill="{ink}" font-size="10">'
                                f'{html.escape(detail)}</text>' for offset, detail in
                                zip((24, 12), share_detail(index, score, line, method)))
        rows.append(f'<g id="scale-{index + 1}">'
                    f'<title>{html.escape(words.SCALE_DESCRIPTION.format(left=left, right=right))}</title>'
                    f'<g font-family="Inter, system-ui, sans-serif">{captions}</g>'
                    f'<text x="26" y="{row + 3:g}" fill="{ink}" font-family="Inter, system-ui, sans-serif" font-size="10">{left}</text>'
                    f'<text x="374" y="{row + 3:g}" text-anchor="end" fill="{ink}" font-family="Inter, system-ui, sans-serif" font-size="10">{right}</text>'
                    f'<path d="M{SCALE_LEFT} {row:g}H{SCALE_RIGHT}" stroke="{ink}" stroke-width="2"/>'
                    f'<line x1="{limit:g}" x2="{limit:g}" y1="{row - 6:g}" y2="{row + 6:g}" '
                    f'stroke="{ink}" stroke-width="2"/>{dot}</g>')
    return "".join(rows)


def svg(code, *, scores=None, personal=True, data=None, method=None, lines=None, theme=DEFAULT_THEME):
    validate_theme(theme)
    if data is None:
        data = json.loads((DATA / "persona-card-design.json").read_text(encoding="utf-8"))
    name, tagline = TYPES[code]
    family = FAMILIES[code[:2]]
    palette = data["families"][code[:2]][2]
    style = data["themes"][theme]
    background = style["background"]
    ink = style["text"]
    secondary = style["secondary_text"]
    disc = style["disc"]
    edge = style.get("edge")
    logo = data["logos"][style["logo"]]
    design = data["types"][code]
    layout = design["personal" if personal else "share"]
    art = json.loads((DATA / "persona-instruments.json").read_text(encoding="utf-8"))[code]
    art = ART_COLOR.sub(lambda match: palette[match[0]], artwork(art))
    art = ART_DISC.sub(f'<circle cx="200" cy="150" r="128" fill="{disc}"/>', art, count=1)
    letters = {letter: label for axis in AXES for letter, label in zip(axis[::2], axis[1::2])}
    description = f'{family}. {tagline} ' + ", ".join(letters[letter] for letter in code) + "."
    footer = ""
    height = HEIGHT
    if personal:
        if scores is not None:
            height = PERSONAL_SCORED_HEIGHT
        footer = _scales(scores, ink, reference_lines(method, lines), method)
        description += words.SCALES_DESCRIPTION.format(scales="; ".join(
            words.SCALE_DESCRIPTION.format(left=left, right=right) for left, right in SCALE_LABELS))
        if scores is not None and scores[2] is None:
            description += words.NO_CONTROLLER_EVIDENCE
    frame = (f'\n<rect x="0.5" y="0.5" width="{WIDTH - 1}" height="{height - 1}" rx="13.5" '
             f'fill="none" stroke="{edge}" stroke-width="1"/>') if edge else ""
    text = layout["text"]
    colors = {"text": ink, "secondary_text": secondary}
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" viewBox="0 0 {WIDTH} {height}" role="img">
<title>{name} — {code}</title>
<desc>{html.escape(description)}</desc>
<rect width="{WIDTH}" height="{height}" rx="14" fill="{background}"/>{frame}
<svg x="26" y="24" width="137" height="18" viewBox="{LOGO_VIEW_BOX}">{logo}</svg>
<svg x="14" y="54" width="372" height="{layout['art_height']}" viewBox="{design['view_box']}">{art}</svg>
<path d="M26 {layout['divider']}H374" stroke="{ink}" stroke-width="1"/>
{_outline(design['header'] + text, data['glyphs'], colors)}
{footer}
</svg>
'''


def png_path(code, *, theme=DEFAULT_THEME):
    if code not in TYPES:
        raise ValueError(words.INVALID_INSTRUMENT)
    validate_theme(theme)
    folder = DATA / "persona-cards" if theme == DEFAULT_THEME else DATA / "persona-cards" / theme
    path = folder / f"{code}.png"
    checks = (path, path.parent, DATA) if theme == DEFAULT_THEME else (path, path.parent, path.parent.parent, DATA)
    if any(candidate.is_symlink() for candidate in checks):
        raise ValueError(words.PNG_SYMLINK)
    return path


def png(code, *, theme=DEFAULT_THEME):
    return png_path(code, theme=theme).read_bytes()
