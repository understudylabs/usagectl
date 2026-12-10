"""Build Persona artwork, public cards, blank personal cards and a contact sheet.

Put Inter-Medium.ttf (Inter v4.1, extras/ttf) and BowlbyOne-Regular.ttf
(Google Fonts commit 5df13fc147bd59c2bef2746ae1707fcfe058fd4e, ofl/bowlbyone)
in FONT_DIR. See THIRD_PARTY_NOTICES for the sources. Install resvg 0.51.0,
then run from the repository root:

    uv run --no-project --python 3.12 --with pillow==12.0.0 --with fonttools==4.60.1 \
      --with uharfbuzz==0.52.0 python -m scripts.make_persona_cards \
      --fonts FONT_DIR --out OUTPUT_DIR --update-package

Omit --update-package to build only the files in OUTPUT_DIR.
"""

import argparse
import hashlib
import io
import json
import math
import subprocess
from importlib.metadata import version
from pathlib import Path

import uharfbuzz
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from PIL import Image

from usagectl import persona_card as card

FONTS = {
    "body": ("Inter-Medium.ttf", "97ad806f526e41546d46365bb3a393145f75b7b1568913db74549ad8b8dba872"),
    "display": ("BowlbyOne-Regular.ttf", "c46a806d7b51fd4987e5f0be449fe40a944cb407e43290ce1cdeed029a8cdc1d"),
}
COLORS = {
    "BD": ("#FF5A36", "#FFE9C9", "#2B0620", "#3A0B2E", "#FFE3B3"),
    "BP": ("#1F35C7", "#FFD84D", "#FFD84D", "#0B1458", "#F7A8D0"),
    "ED": ("#17120F", "#FFD84D", "#FFD84D", "#4A2418", "#FFD84D"),
    "EP": ("#C9F05A", "#12402B", "#12402B", "#12402B", "#FBFFE4"),
}
LEFT, RIGHT = 26, 374
DESIGN_FILE = "persona-card-design.json"


class Font:
    def __init__(self, key, raw):
        font = TTFont(io.BytesIO(raw))
        self.key = key
        self.units = font["head"].unitsPerEm
        self.ascent = font["hhea"].ascent
        self.descent = font["hhea"].descent
        self.glyph_names = font.getGlyphOrder()
        self.glyph_set = font.getGlyphSet()
        self.font = uharfbuzz.Font(uharfbuzz.Face(raw))
        self.paths = {}

    def shape(self, text, size, tracking=0):
        buffer = uharfbuzz.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        uharfbuzz.shape(self.font, buffer)
        offset, glyphs = 0, []
        for info, pos in zip(buffer.glyph_infos, buffer.glyph_positions):
            glyph = str(info.codepoint)
            if glyph not in self.paths:
                pen = SVGPathPen(self.glyph_set)
                self.glyph_set[self.glyph_names[info.codepoint]].draw(pen)
                self.paths[glyph] = pen.getCommands()
            if self.paths[glyph]:
                glyphs.append([glyph, round(offset + pos.x_offset, 2), pos.y_offset])
            offset += pos.x_advance + tracking * self.units
        return round(offset * size / self.units, 4), glyphs

    def width(self, text, size, tracking=0):
        return self.shape(text, size, tracking)[0]

    def line(self, text, size, line_height, x, top, ink, *, right=False, tracking=0):
        width, glyphs = self.shape(text, size, tracking)
        scale = size / self.units
        baseline = top + (line_height + (self.ascent + self.descent) * scale) / 2
        return [self.key, round(scale, 8), round(x - width if right else x, 3), round(baseline, 3), ink, glyphs]

    def wrap(self, text, size, tracking=0):
        lines = []
        for word in text.split():
            if lines and self.width(f"{lines[-1]} {word}", size, tracking) <= RIGHT - LEFT:
                lines[-1] += f" {word}"
            else:
                lines.append(word)
        if any(self.width(line, size, tracking) > RIGHT - LEFT for line in lines):
            raise ValueError(f"Text does not fit: {text}")
        return lines


def rgb(color):
    return [int(color[index:index + 2], 16) for index in (1, 3, 5)]


def shade(color, dark, light):
    red, green, blue = rgb(color)
    luminance = (30 * red + 59 * green + 11 * blue) / 25500
    mix = (0, .06, .24, .52, 1)[min(int(5 * luminance), 4)]
    return "#" + "".join(f"{round(near + (far - near) * mix):02X}" for near, far in zip(rgb(dark), rgb(light)))


def render(resvg, svg, width):
    result = subprocess.run([resvg, "--width", str(width), "--skip-system-fonts", "--resources-dir", ".", "-", "-c"],
                            input=svg.encode("utf-8"), capture_output=True, check=True)
    if result.stderr:
        raise SystemExit(result.stderr.decode("utf-8"))
    with Image.open(io.BytesIO(result.stdout)) as image:
        return image.convert("RGBA")


def view_box(code, shapes, resvg):
    art = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-100 -100 600 500">{shapes}</svg>'
    left, top, right, bottom = render(resvg, art, 1200).getbbox()
    left, top, right, bottom = [edge / 2 - 100 for edge in (left, top, right, bottom)]
    center_y, half_width, half_height = (136, 178, 150) if code == "BPFS" else (150, 160, 130)
    half_width = max(half_width, math.ceil(max(200 - left, right - 200) + 2))
    half_height = max(half_height, math.ceil(max(center_y - top, bottom - center_y) + 2))
    return f"{200 - half_width} {center_y - half_height} {2 * half_width} {2 * half_height}"


def layout_for(code, body, display, personal):
    name, tagline = card.TYPES[code]
    _, title_ink, ink, _, _ = COLORS[code[:2]]
    title_size = 4 * float(f"{min(17.5, 108 / max(5, *(len(word) for word in name.split())) * 1.02):.1f}")
    title_lines = display.wrap(name.upper(), title_size, -.02)
    tag_lines = body.wrap(tagline, 16.6)
    if len(tag_lines) > 2:
        raise ValueError(f"Tagline does not fit: {tagline}")
    title_height, tag_height = title_size * .9, 16.6 * 1.35
    divider = 472.6 if personal else 507.2
    tag_top = divider - (12.8 if personal else 14.4) - 2 * tag_height
    title_top = tag_top - 12 - title_height * len(title_lines)
    text = [display.line(line, title_size, title_height, LEFT, title_top + index * title_height, title_ink,
                         tracking=-.02) for index, line in enumerate(title_lines)]
    text.extend(body.line(line, 16.6, tag_height, LEFT, tag_top + index * tag_height, ink)
                for index, line in enumerate(tag_lines))
    if personal:
        for index, (left, right) in enumerate(card.SCALE_LABELS):
            top = card.SCALE_TOP + index * card.SCALE_STEP - 7.92
            text.extend((body.line(left, 13.2, 15.84, LEFT, top, ink),
                         body.line(right, 13.2, 15.84, RIGHT, top, ink, right=True)))
    else:
        names = {letter: label for axis in card.AXES for letter, label in zip(axis[::2], axis[1::2])}
        widths = [max(display.width(letter, 30.4), body.width(names[letter], 13.4)) for letter in code]
        gap = (RIGHT - LEFT - sum(widths)) / 3
        x = LEFT
        for letter, width in zip(code, widths):
            text.extend((display.line(letter, 30.4, 30.4, x, 521.2, ink),
                         body.line(names[letter], 13.4, 16.75, x, 551.6, ink)))
            x += width + gap
    return {"art_height": round(title_top - 39.2, 3), "divider": divider, "text": text}


def write_png(image, path, background):
    flat = Image.alpha_composite(Image.new("RGBA", image.size, background), image)
    palette = flat.convert("RGB").quantize(colors=256)
    palette.info.clear()
    palette.save(path, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fonts", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resvg", default="resvg")
    parser.add_argument("--update-package", action="store_true")
    args = parser.parse_args()
    for tool, pinned in (("pillow", "12.0.0"), ("fonttools", "4.60.1"), ("uharfbuzz", "0.52.0")):
        if version(tool) != pinned:
            parser.error(f"Use {tool} {pinned}")
    if subprocess.check_output([args.resvg, "--version"], text=True).strip() != "0.51.0":
        parser.error("Use resvg 0.51.0")
    fonts = {}
    for key, (filename, digest) in FONTS.items():
        path = args.fonts / filename
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            parser.error(f"Missing or different font: {path}")
        fonts[key] = Font(key, path.read_bytes())

    art = json.loads((card.DATA / "persona-instruments.json").read_text(encoding="utf-8"))
    design = {"types": {}, "families": {}, "glyphs": {key: font.paths for key, font in fonts.items()}}
    body, display = fonts["body"], fonts["display"]
    for prefix, (background, _, ink, dark, light) in COLORS.items():
        colors = set(color for code, shapes in art.items() if code.startswith(prefix)
                     for color in card.ART_COLOR.findall(card.artwork(shapes)))
        design["families"][prefix] = [background, ink, {value: shade(value, dark, light) for value in sorted(colors)}]
    for code in card.TYPES:
        family = card.FAMILIES[code[:2]]
        ink = COLORS[code[:2]][2]
        design["types"][code] = {
            "header": [body.line(family, 16, 19.2, LEFT, 24, ink), body.line(code, 16, 19.2, RIGHT, 24, ink, right=True)],
            "share": layout_for(code, body, display, False), "personal": layout_for(code, body, display, True),
            "view_box": view_box(code, card.artwork(art[code]), args.resvg),
        }

    share, blank = args.out / "share", args.out / "personal-blank"
    for directory in (share, blank):
        directory.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGB", (1056, 1520), "#F3EFE5")
    digests = {}
    for index, (code, (name, _)) in enumerate(card.TYPES.items()):
        slug = name.lower().replace(" ", "-")
        public = card.svg(code, personal=False, data=design)
        (share / f"{slug}.svg").write_text(public, encoding="utf-8")
        personal = card.svg(code, data=design)
        (blank / f"{slug}.svg").write_text(personal, encoding="utf-8")
        image = render(args.resvg, public, 2 * card.WIDTH)
        png = share / f"{slug}.png"
        write_png(image, png, COLORS[code[:2]][0])
        thumb = image.resize((248, 366), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (8 + index % 4 * 264, 8 + index // 4 * 380), thumb)
        digests[code] = {"share_svg": hashlib.sha256(public.encode()).hexdigest(),
                         "personal_blank_svg": hashlib.sha256(personal.encode()).hexdigest(),
                         "png": hashlib.sha256(png.read_bytes()).hexdigest()}
        if args.update_package:
            (card.DATA / "persona-cards" / f"{code}.png").write_bytes(png.read_bytes())
    sheet.save(args.out / "contact-sheet.png", optimize=True)
    generated = json.dumps(design, separators=(",", ":")) + "\n"
    checksums = json.dumps(digests, indent=2) + "\n"
    (args.out / DESIGN_FILE).write_text(generated, encoding="utf-8")
    (args.out / "persona-card-digests.json").write_text(checksums, encoding="utf-8")
    if args.update_package:
        (card.DATA / DESIGN_FILE).write_text(generated, encoding="utf-8")
        (card.DATA.parent.parent / "tests" / "persona-card-digests.json").write_text(checksums, encoding="utf-8")


if __name__ == "__main__":
    main()
