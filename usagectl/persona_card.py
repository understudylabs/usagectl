"""Render the 16 instrument cards as self-contained SVG images."""

import html
import json
import re
from pathlib import Path

from . import persona_copy as words

DATA = Path(__file__).parent / "data"
METHOD = "instrument-local-v3"
AXES = (("B", "Builder", "E", "Explorer"), ("D", "Delegator", "P", "Pair"),
        ("C", "Controller", "F", "Free spirit"), ("M", "Marathoner", "S", "Sprinter"))
# Use rounded reference group medians and revise the cutoffs as the group grows.
REFERENCE_LINES = (55, 25, 35, 55)
WIDTH, HEIGHT = 400, 590
TYPES = words.INSTRUMENTS
FAMILIES = {"BD": "Percussion", "BP": "Strings", "ED": "Brass", "EP": "Woodwinds"}
SCALE_LABELS = tuple((axis[3], axis[1]) for axis in AXES)
SCALE_LEFT, SCALE_RIGHT = 114, 286
SCALE_TOP, SCALE_STEP = 493, 26
ART_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
ART_SHADOW = re.compile(r'<ellipse cx="200" cy="262"[^>]*/>')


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


def type_for(scores):
    return "".join(axis[0] if score is not None and score >= line else axis[2]
                   for axis, score, line in zip(AXES, validate_scores(scores), REFERENCE_LINES))


def validate_scores(scores):
    if len(scores) != 4 or any(value is None and index != 2 or value is not None and
                             (type(value) is not int or not 0 <= value <= 100)
                             for index, value in enumerate(scores)):
        raise ValueError(words.INVALID_SCORES)
    return scores


def axis_result(index, score):
    if score is None:
        return words.NOT_MEASURABLE
    left, right = SCALE_LABELS[index]
    return words.AXIS_RESULT.format(side=right if score >= REFERENCE_LINES[index] else left)


def share_detail(index, score):
    if score is None:
        return words.NOT_MEASURABLE
    return words.AXIS_FIGURES.format(share=words.AXIS_SHARES[index].format(percent=score),
                                   right=SCALE_LABELS[index][1], line=REFERENCE_LINES[index])


def score_lines(scores):
    validate_scores(scores)
    return [f"{SCALE_LABELS[index][1]}: {words.NOT_MEASURABLE}" if score is None else
            words.SHARE_LINE.format(detail=share_detail(index, score), result=axis_result(index, score))
            for index, score in enumerate(scores)]


def artwork(shapes):
    return ART_SHADOW.sub("", shapes, count=1)


def _outline(lines, glyphs):
    groups = []
    for font, scale, x, y, fill, positions in lines:
        paths = []
        for glyph, dx, dy in positions:
            shift = f' transform="translate({dx} {dy})"' if dx or dy else ""
            paths.append(f'<path d="{glyphs[font][glyph]}"{shift}/>')
        groups.append(f'<g fill="{fill}" transform="translate({x} {y}) scale({scale} {-scale})">'
                      f'{"".join(paths)}</g>')
    return "".join(groups)


def scale_position(index, score):
    line = REFERENCE_LINES[index]
    return .5 * score / line if score < line else .5 + .5 * (score - line) / (100 - line)


def _scale_x(index, score):
    return SCALE_LEFT + (SCALE_RIGHT - SCALE_LEFT) * scale_position(index, score)


def _scales(scores, ink):
    rows = []
    for index, (line, score) in enumerate(zip(REFERENCE_LINES, scores)):
        row = SCALE_TOP + SCALE_STEP * index
        limit = (SCALE_LEFT + SCALE_RIGHT) / 2
        dot = "" if score is None else (
            f'<circle cx="{_scale_x(index, score):g}" cy="{row:g}" r="4.5" fill="{ink}"/>')
        left, right = SCALE_LABELS[index]
        caption = share_detail(index, score) if any(s is not None for s in scores) else ""
        rule = caption if score is None and caption else words.SCALE_RULE.format(right=right, line=line)
        rows.append(f'<g id="scale-{index + 1}">'
                    f'<title>{html.escape(rule)}</title>'
                    f'<text x="26" y="{row + 3:g}" fill="{ink}" font-family="Arial, sans-serif" font-size="10">{left}</text>'
                    f'<text x="374" y="{row + 3:g}" text-anchor="end" fill="{ink}" font-family="Arial, sans-serif" font-size="10">{right}</text>'
                    f'<path d="M{SCALE_LEFT} {row:g}H{SCALE_RIGHT}" stroke="{ink}" stroke-width="2"/>'
                    f'<line x1="{limit:g}" x2="{limit:g}" y1="{row - 4:g}" y2="{row + 4:g}" '
                    f'stroke="{ink}" stroke-width="2"/>{dot}'
                    f'<text x="200" y="{row - 9:g}" text-anchor="middle" fill="{ink}" font-family="Arial, sans-serif" font-size="10">{html.escape(caption)}</text></g>')
    return "".join(rows)


def svg(code, *, scores=None, personal=True, data=None):
    if data is None:
        data = json.loads((DATA / "persona-card-design.json").read_text(encoding="utf-8"))
    name, tagline = TYPES[code]
    family = FAMILIES[code[:2]]
    background, ink, palette = data["families"][code[:2]]
    design = data["types"][code]
    layout = design["personal" if personal else "share"]
    art = json.loads((DATA / "persona-instruments.json").read_text(encoding="utf-8"))[code]
    art = ART_COLOR.sub(lambda match: palette[match[0]], artwork(art))
    letters = {letter: label for axis in AXES for letter, label in zip(axis[::2], axis[1::2])}
    description = f'{family}. {tagline} ' + ", ".join(letters[letter] for letter in code) + "."
    footer = ""
    if personal:
        scores = (None,) * len(AXES) if scores is None else scores
        footer = _scales(scores, ink)
        description += words.SCALES_DESCRIPTION.format(scales="; ".join(
            words.SCALE_DESCRIPTION.format(left=left, right=right) for left, right in SCALE_LABELS))
        if scores[2] is None and any(score is not None for score in scores):
            description += words.NO_CONTROLLER_EVIDENCE
    text = layout['text'][:-8] if personal else layout['text']
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img">
<title>{name} — {code}</title>
<desc>{html.escape(description)}</desc>
<rect width="{WIDTH}" height="{HEIGHT}" rx="14" fill="{background}"/>
<svg x="14" y="39.2" width="372" height="{layout['art_height']}" viewBox="{design['view_box']}">{art}</svg>
<path d="M26 {layout['divider']}H374" stroke="{ink}" stroke-width="2"/>
{_outline(design['header'] + text, data['glyphs'])}
{footer}
</svg>
'''


def png_path(code):
    if code not in TYPES:
        raise ValueError(words.INVALID_INSTRUMENT)
    path = DATA / "persona-cards" / f"{code}.png"
    if path.is_symlink() or path.parent.is_symlink() or DATA.is_symlink():
        raise ValueError(words.PNG_SYMLINK)
    return path


def png(code):
    return png_path(code).read_bytes()
