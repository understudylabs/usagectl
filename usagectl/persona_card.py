"""Render the 16 instrument cards as self-contained SVG images."""

import html
import json
import os
import shutil
import subprocess
import sys
import textwrap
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
FAMILIES = {
    "BD": ("Percussion", "build by delegating", "#33566A", "#E3EBEF"),
    "BP": ("Strings", "build hands-on", "#0B7A5E", "#E2F1EA"),
    "ED": ("Brass", "explore by delegating", "#806510", "#F7F0D9"),
    "EP": ("Woodwinds", "explore side by side", "#7C4DEB", "#EFE9FE"),
}


def assess(labels):
    """Equal weight per eligible session, rounded to the nearest integer."""
    scores = []
    for index, axis in enumerate(AXES):
        eligible = [code[index] for code in labels if code[index] in (axis[0], axis[2])]
        scores.append((200 * eligible.count(axis[0]) + len(eligible)) // (2 * len(eligible)) if eligible else 0)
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
            "section": FAMILIES[code[:2]][0], "tagline": tagline, "provisional": bands is None, "axes": details}


def band_text(item):
    if "reference_band" not in item:
        return ""
    low, high = item["reference_band"]
    return f"Local rank {low}%" if low == high else f"Local rank {low}–{high}%"


def provisional_svg(code):
    return svg(_profile(code, None, None))


def svg(card):
    code = card["type"]
    family, about, ink, tint = FAMILIES[code[:2]]
    art = json.loads((DATA / "persona-instruments.json").read_text(encoding="utf-8"))[code]
    number = list(TYPES).index(code) + 1
    tagline = textwrap.wrap(card["tagline"], width=44)
    caption = "Provisional type" if card["provisional"] else "Local reference ranks"
    method = card["method"]
    label = "On-device rules" if method == REFERENCE_METHOD else "Agent-labeled"
    method_text = f'<text x="24" y="574" class="meta">{label}</text>' if method else ""
    rows = []
    for index, item in enumerate(card["axes"]):
        top = 432 + 27 * index
        left = item["side"] == item["left"]
        rows.append(f'<text x="119" y="{top + 4}" class="right axis {"on" if left else ""}">{item["left"]}</text>'
                    f'<rect x="130" y="{top - 4}" width="140" height="8" rx="4" fill="#ECEFF3"/>'
                    f'<rect x="{152 if left else 200}" y="{top - 4}" width="48" height="8" rx="4" fill="{tint}"/>'
                    f'<path d="M200 {top - 7}v14" stroke="#13191D" stroke-opacity=".12"/>'
                    f'<circle cx="{152 if left else 248}" cy="{top}" r="7" fill="{ink}" stroke="white" stroke-width="2"/>'
                    f'<text x="281" y="{top + (0 if band_text(item) else 4)}" class="axis {"" if left else "on"}">'
                    f'{item["right"]}</text><text x="281" y="{top + 12}" class="rank">{band_text(item)}</text>')
    tags = "".join(f'<text x="200" y="{381 + index * 20}" class="tag">{html.escape(line)}</text>'
                   for index, line in enumerate(tagline))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img">
<title>The {card['instrument']} — {code}</title>
<desc>{caption}. {', '.join(item['side'] for item in card['axes'])}.</desc>
<style>
text {{font-family: Inter, system-ui, sans-serif; fill: #13191D;}}
.center {{text-anchor: middle;}}
.right {{text-anchor: end;}}
.name {{font-size: 36px; font-weight: 500; letter-spacing: -1px;}}
.code {{font-size: 14px; font-weight: 600; letter-spacing: 4px; fill: {ink};}}
.tag {{font-size: 15px; fill: #5A646D;}}
.meta {{font-family: 'Geist Mono', ui-monospace, monospace; font-size: 12px; fill: #68737D;}}
.chip {{font-size: 12px;}}
.axis {{font-size: 12px; fill: #68737D;}}
.axis.on {{font-weight: 600; fill: #13191D;}}
.rank {{font-size: 9px; fill: #5A646D;}}
</style>
<rect width="{WIDTH}" height="{HEIGHT}" fill="#FFFDFA"/>
<rect x="1" y="1" width="398" height="588" rx="12" fill="#fff" stroke="#E3E5E7"/>
<text x="24" y="34" class="meta">TYPE {number:02d} / 16</text>
<text x="376" y="34" class="meta right">{family.upper()}</text>
<svg x="40" y="48" width="320" height="231" viewBox="40 20 320 260">{art}</svg>
<g class="center">
<text x="202" y="294" class="code">{code}</text>
<text x="200" y="329" class="name">The {card['instrument']}</text>
<rect x="87" y="340" width="226" height="24" rx="12" fill="{tint}"/>
<circle cx="103" cy="352" r="4" fill="{ink}"/>
<text x="206" y="356" class="chip">{family} · {about}</text>
{tags}
</g>
{''.join(rows)}
<path d="M24 536h352" stroke="#ECEFF3"/>
<text x="24" y="557" class="meta">usagectl persona</text>
<text x="376" y="557" class="meta right">{caption}</text>
{method_text}
</svg>
'''


def png(code):
    if code not in TYPES:
        raise ValueError("Invalid instrument type")
    return (DATA / "persona-cards" / f"{code}.png").read_bytes()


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
