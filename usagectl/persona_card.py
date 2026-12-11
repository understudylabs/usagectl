"""Render the 16 instrument cards as self-contained SVG images."""

import html
import json
import os
import shutil
import subprocess
import sys
import re
from pathlib import Path

DATA = Path(__file__).parent / "data"
METHOD = "instrument-agent-v2"
REFERENCE_METHOD = "instrument-local-v2"
AXES = (("B", "Builder", "E", "Explorer"), ("D", "Delegator", "P", "Pair"),
        ("C", "Controller", "F", "Free spirit"), ("M", "Marathoner", "S", "Sprinter"))
PROVISIONAL_HAND_SET_LINES = dict.fromkeys((METHOD, REFERENCE_METHOD), (35, 55, 15, 40))
WIDTH, HEIGHT = 400, 590
TYPES = {
    "BDCS": ("Snare Drum", "Sets a crisp, steady beat and keeps every agent marching in step."),
    "BDCM": ("Piano", "Holds the whole score in mind and plays every part with care."),
    "BDFS": ("Bongos", "Light hands and quick rhythms: tosses out ideas and keeps the groove."),
    "BDFM": ("Drum Kit", "Four limbs, many agents, one long groove that never drops a beat."),
    "BPCS": ("Violin", "Close to the work, small precise strokes, every note placed by hand."),
    "BPCM": ("Cello", "Long, patient bows with the agent until the tone is exactly right."),
    "BPFS": ("Electric Guitar", "Fast riffs and quick takes: ships the track, then on to the next."),
    "BPFM": ("Bass Guitar", "Locks in with the agent and holds the groove steady for hours."),
    "EDCS": ("Trombone", "Slides through the options until it lands on exactly the right note."),
    "EDCM": ("French Horn", "Long, careful investigations with a warm tone and a steady method."),
    "EDFS": ("Trumpet", "Sends out a bright, quick call and acts on what comes back."),
    "EDFM": ("Tuba", "Big, deep explorations that carry far and give everyone solid ground."),
    "EPCS": ("Saxophone", "Trades phrases with the agent, call and response, until the idea sings."),
    "EPCM": ("Clarinet", "Long, thoughtful lines that turn hard questions into real understanding."),
    "EPFS": ("Harmonica", "Pocket-sized questions and quick bursts of ideas, wherever curiosity strikes."),
    "EPFM": ("Flute", "Long, airy lines that wander freely and give big ideas room to grow."),
}
FAMILIES = {"BD": "Percussion", "BP": "Strings", "ED": "Brass", "EP": "Woodwinds"}
SCALE_LABELS = tuple((axis[3], axis[1]) for axis in AXES)
SCALE_LEFT, SCALE_RIGHT = 114, 286
SCALE_TOP, SCALE_STEP = 493, 26
ART_COLOR = re.compile(r"#[0-9A-Fa-f]{6}")
ART_SHADOW = re.compile(r'<ellipse cx="200" cy="262"[^>]*/>')


def assess(labels):
    """Equal weight per eligible session, rounded to the nearest integer."""
    scores = []
    for index, axis in enumerate(AXES):
        eligible = [code[index] for code in labels if code[index] in (axis[0], axis[2])]
        scores.append((200 * eligible.count(axis[0]) + len(eligible)) // (2 * len(eligible))
                      if eligible else None if index == 0 else 0)
    return scores


def reference():
    return json.loads((DATA / "persona-reference.json").read_text(encoding="utf-8"))


def _bands(scores, summary):
    count = summary["count"]
    buckets = summary["buckets"]
    if count < 10 or summary["method"] != REFERENCE_METHOD:
        return None
    if len(buckets) != len(AXES) or any(len(axis) != 4 or any(type(n) is not int or n < 0 for n in axis)
                                       or sum(axis) != count for axis in buckets):
        raise ValueError("Invalid reference summary")
    bands = []
    for score, axis in zip(scores, buckets):
        bucket = min(score // 25, 3)
        below = sum(axis[:bucket])
        through = below + axis[bucket]
        bands.append([25 * (4 * below // count), 25 * ((4 * through + count - 1) // count)])
    return bands


def profile(scores, summary, method=REFERENCE_METHOD, local_scores=None):
    bands = _bands(scores if local_scores is None else local_scores, summary)
    code = "".join(axis[0] if score >= line else axis[2]
                   for axis, score, line in zip(AXES, scores, PROVISIONAL_HAND_SET_LINES[method]))
    return _profile(code, method, bands)


def _profile(code, method, bands):
    name, tagline = TYPES[code]
    details = []
    for index, (axis, letter) in enumerate(zip(AXES, code)):
        item = {"left": axis[3], "right": axis[1], "side": axis[1] if letter == axis[0] else axis[3]}
        if bands:
            item["reference_band"] = bands[index]
        details.append(item)
    return {"method": method, "reference_method": REFERENCE_METHOD, "type": code, "instrument": name,
            "section": FAMILIES[code[:2]], "tagline": tagline, "provisional": bands is None, "axes": details}


def band_text(item):
    if "reference_band" not in item:
        return ""
    low, high = item["reference_band"]
    return f"Local rank {low}%" if low == high else f"Local rank {low}–{high}%"


def validate_scores(scores):
    if len(scores) != 4 or any(value is None and index != 2 or value is not None and
                             (type(value) is not int or not 0 <= value <= 100)
                             for index, value in enumerate(scores)):
        raise ValueError("Scores must be four integers from 0 to 100; only Controller may be null.")
    return scores


def score_display(index, share):
    if share is None:
        return "Controller: not enough to measure"
    line = PROVISIONAL_HAND_SET_LINES[REFERENCE_METHOD][index]
    right = share >= line
    distance, span = (share - line, 100 - line) if right else (line - share, line)
    strength = 50 + (100 * distance + span) // (2 * span)
    side = AXES[index][1 if right else 3]
    return f"{side} {strength}%" + (" (close call)" if strength < 55 else "")


def score_lines(scores):
    validate_scores(scores)
    return [score_display(index, share) for index, share in enumerate(scores)]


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


def _scale_x(index, score, lines=None):
    line = (lines or PROVISIONAL_HAND_SET_LINES[REFERENCE_METHOD])[index]
    position = .5 * score / line if score < line else .5 + .5 * (score - line) / (100 - line)
    return SCALE_LEFT + (SCALE_RIGHT - SCALE_LEFT) * position


def _scales(lines, scores, ink):
    rows = []
    for index, (line, score) in enumerate(zip(lines, scores)):
        row = SCALE_TOP + SCALE_STEP * index
        limit = (SCALE_LEFT + SCALE_RIGHT) / 2
        dot = "" if score is None else (
            f'<circle cx="{_scale_x(index, score, lines):g}" cy="{row:g}" r="4.5" fill="{ink}"/>')
        left, right = SCALE_LABELS[index]
        caption = score_display(index, score) if score is not None or any(s is not None for s in scores) else ""
        rule = caption if score is None and caption else f"{right} from {line}% of sessions"
        rows.append(f'<g id="scale-{index + 1}">'
                    f'<title>{html.escape(rule)}</title>'
                    f'<text x="26" y="{row + 3:g}" fill="{ink}" font-family="Arial, sans-serif" font-size="10">{left}</text>'
                    f'<text x="374" y="{row + 3:g}" text-anchor="end" fill="{ink}" font-family="Arial, sans-serif" font-size="10">{right}</text>'
                    f'<path d="M{SCALE_LEFT} {row:g}H{SCALE_RIGHT}" stroke="{ink}" stroke-width="2"/>'
                    f'<line x1="{limit:g}" x2="{limit:g}" y1="{row - 4:g}" y2="{row + 4:g}" '
                    f'stroke="{ink}" stroke-width="2"/>{dot}'
                    f'<text x="200" y="{row - 9:g}" text-anchor="middle" fill="{ink}" font-family="Arial, sans-serif" font-size="10">{html.escape(caption)}</text></g>')
    return "".join(rows)


def svg(code, *, scores=None, method=REFERENCE_METHOD, personal=True, data=None):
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
        footer = _scales(PROVISIONAL_HAND_SET_LINES[method], scores, ink)
        description += " Scales: " + "; ".join(f"{left} to {right}" for left, right in SCALE_LABELS) + "."
        if scores[2] is None and any(score is not None for score in scores):
            description += " No Controller or Free spirit evidence."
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
        raise ValueError("Invalid instrument type")
    path = DATA / "persona-cards" / f"{code}.png"
    if path.is_symlink() or path.parent.is_symlink() or DATA.is_symlink():
        raise ValueError("The standard card asset must not be a symbolic link.")
    return path


def png(code):
    return png_path(code).read_bytes()


def open_local(path, env):
    try:
        if os.name == "nt":
            os.startfile(str(path))
        elif sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
            command = shutil.which("xdg-open", path=env.get("PATH", os.defpath))
            if command:
                subprocess.Popen([command, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
