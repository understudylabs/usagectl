"""Build Orchestra Persona card design data, packaged PNGs, blank personal SVGs and contact sheets.

Pass either an Inter variable TTF (`--font path/to/inter-latin-variable.ttf`) or a directory
with static `Inter-Regular.ttf`, `Inter-Medium.ttf`, and `Inter-Bold.ttf` (`--fonts FONT_DIR`),
plus the Orchestra card kit directory (`--kit path/to/orchestra-instrument-cards`) containing
`logos/`, `all-blue/`, and `all-white/`. See THIRD_PARTY_NOTICES for Inter license details.

    uv run --no-project --python 3.12 --with pillow==12.0.0 --with fonttools==4.60.1 \\
      --with uharfbuzz==0.52.0 python -m scripts.make_persona_cards \\
      --font INTER_VARIABLE_TTF --kit ORCHESTRA_KIT_DIR --out OUTPUT_DIR --update-package

Omit --update-package to build only the files in OUTPUT_DIR.
"""

import argparse
import hashlib
import io
import json
from importlib.metadata import version
from pathlib import Path

import uharfbuzz
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from PIL import Image

from usagectl import persona_card as card

LEFT, RIGHT = 26, 374
DESIGN_FILE = "persona-card-design.json"
WEIGHTS = (("regular", 400, "Inter-Regular.ttf"),
           ("medium", 500, "Inter-Medium.ttf"),
           ("bold", 700, "Inter-Bold.ttf"))
THEMES = {
    "blue": {
        "kit": "all-blue",
        "background": "#19A9EB",
        "text": "#FFFFFF",
        "secondary_text": "#E6F5FD",
        "disc": "#FFFFFF",
        "logo": "white",
    },
    "white": {
        "kit": "all-white",
        "background": "#FFFFFF",
        "text": "#13191D",
        "secondary_text": "#5A646D",
        "disc": "#19A9EB",
        "logo": "full-color",
        "edge": "#DDE1E7",
    },
}
LOGO_FILES = {
    "white": "orchestra-logo-white.svg",
    "full-color": "orchestra-logo-full-color.svg",
}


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

    def line(self, text, size, line_height, x, top, fill, *, right=False, tracking=0):
        width, glyphs = self.shape(text, size, tracking)
        scale = size / self.units
        baseline = top + (line_height + (self.ascent + self.descent) * scale) / 2
        return [self.key, round(scale, 8), round(x - width if right else x, 3), round(baseline, 3), fill, glyphs]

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


def load_fonts(variable_font, fonts_dir):
    fonts = {}
    if variable_font is not None:
        raw_var = variable_font.read_bytes()
        for key, weight, _ in WEIGHTS:
            instance = instantiateVariableFont(TTFont(io.BytesIO(raw_var)), {"wght": weight, "opsz": 14}, inplace=False)
            stream = io.BytesIO()
            instance.save(stream)
            fonts[key] = Font(key, stream.getvalue())
    else:
        for key, _, filename in WEIGHTS:
            path = fonts_dir / filename
            if not path.is_file():
                raise SystemExit(f"Missing font: {path}")
            fonts[key] = Font(key, path.read_bytes())
    return fonts


def logo_inner(path):
    raw = path.read_text(encoding="utf-8").strip()
    if "</title>" not in raw or not raw.endswith("</svg>"):
        raise ValueError(f"Unexpected logo SVG structure: {path}")
    return raw.split("</title>", 1)[1].rsplit("</svg>", 1)[0]


def layout_for(code, regular, medium, bold, personal):
    name, tagline = card.TYPES[code]
    name_words = name.split()
    two_word = len(name_words) == 2
    name_size = 52 if two_word else 64
    tag_lines = regular.wrap(tagline, 15)
    if len(tag_lines) > 2:
        raise ValueError(f"Tagline does not fit: {tagline}")
    if personal:
        art_height = 240 if two_word else 280
        name_top = 304 if two_word else 344
        tag_top = name_top + len(name_words) * name_size + 10
        divider = 473.5
    else:
        art_height = 256 if two_word else 288
        name_top = 320 if two_word else 352
        tag_top = name_top + len(name_words) * name_size + 10
        divider = 514.5
    text = [bold.line(word, name_size, name_size, LEFT, name_top + index * name_size, "text", tracking=-0.04)
            for index, word in enumerate(name_words)]
    text.extend(regular.line(line, 15, 21, LEFT, tag_top + index * 21, "secondary_text")
                for index, line in enumerate(tag_lines))
    if not personal:
        names = {letter: label for axis in card.AXES for letter, label in zip(axis[::2], axis[1::2])}
        for index, letter in enumerate(code):
            x = LEFT + 87 * index
            text.extend((bold.line(letter, 24, 24, x, 527, "text", tracking=-0.02),
                         medium.line(names[letter], 11, 14, x, 554, "secondary_text")))
    return {"art_height": art_height, "divider": divider, "text": text}


def optimize_png(source, destination):
    with Image.open(source) as image:
        palette = image.convert("RGB").quantize(colors=256)
    palette.info.clear()
    palette.save(destination, optimize=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    font_group = parser.add_mutually_exclusive_group(required=True)
    font_group.add_argument("--font", type=Path, help="Inter variable TTF")
    font_group.add_argument("--fonts", type=Path, help="Directory with Inter-{Regular,Medium,Bold}.ttf")
    parser.add_argument("--kit", type=Path, required=True, help="Orchestra instrument cards kit directory")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--update-package", action="store_true")
    args = parser.parse_args()
    for tool, pinned in (("pillow", "12.0.0"), ("fonttools", "4.60.1"), ("uharfbuzz", "0.52.0")):
        if version(tool) != pinned:
            parser.error(f"Use {tool} {pinned}")

    fonts = load_fonts(args.font, args.fonts)
    regular, medium, bold = fonts["regular"], fonts["medium"], fonts["bold"]
    existing_design = json.loads((card.DATA / DESIGN_FILE).read_text(encoding="utf-8"))
    kit_families = json.loads((args.kit / "all-blue" / "persona-card-families-orchestra.json").read_text(encoding="utf-8"))
    logos = {name: logo_inner(args.kit / "logos" / filename) for name, filename in LOGO_FILES.items()}
    themes = {name: {k: v for k, v in spec.items() if k != "kit"} for name, spec in THEMES.items()}

    design = {
        "types": {},
        "families": kit_families["families"],
        "themes": themes,
        "logos": logos,
        "glyphs": {key: font.paths for key, font in fonts.items()},
    }
    for code in card.TYPES:
        family = card.FAMILIES[code[:2]]
        design["types"][code] = {
            "header": [medium.line(f"{family} · {code}", 13, 18, RIGHT, 24, "secondary_text", right=True)],
            "share": layout_for(code, regular, medium, bold, False),
            "personal": layout_for(code, regular, medium, bold, True),
            "view_box": existing_design["types"][code]["view_box"],
        }

    digests = {}
    for theme, spec in THEMES.items():
        share = args.out / theme / "share"
        blank = args.out / theme / "personal-blank"
        for directory in (share, blank):
            directory.mkdir(parents=True, exist_ok=True)
        sheet = Image.new("RGB", (1056, 1520), "#F3EFE5")
        theme_digests = {}
        for index, (code, (name, _)) in enumerate(card.TYPES.items()):
            slug = name.lower().replace(" ", "-")
            public = card.svg(code, personal=False, data=design, theme=theme)
            (share / f"{slug}.svg").write_text(public, encoding="utf-8")
            personal = card.svg(code, data=design, theme=theme)
            (blank / f"{slug}.svg").write_text(personal, encoding="utf-8")
            png = share / f"{slug}.png"
            optimize_png(args.kit / spec["kit"] / "png" / f"{code}.png", png)
            with Image.open(png) as rendered:
                thumb = rendered.convert("RGB").resize((248, 366), Image.Resampling.LANCZOS)
            sheet.paste(thumb, (8 + index % 4 * 264, 8 + index // 4 * 380))
            theme_digests[code] = {
                "share_svg": hashlib.sha256(public.encode("utf-8")).hexdigest(),
                "personal_blank_svg": hashlib.sha256(personal.encode("utf-8")).hexdigest(),
                "png": hashlib.sha256(png.read_bytes()).hexdigest(),
            }
            if args.update_package:
                target_dir = card.DATA / "persona-cards" if theme == card.DEFAULT_THEME else card.DATA / "persona-cards" / theme
                target_dir.mkdir(parents=True, exist_ok=True)
                (target_dir / f"{code}.png").write_bytes(png.read_bytes())
        sheet.save(args.out / theme / "contact-sheet.png", optimize=True)
        digests[theme] = theme_digests

    generated = json.dumps(design, separators=(",", ":")) + "\n"
    checksums = json.dumps(digests, indent=2) + "\n"
    (args.out / DESIGN_FILE).write_text(generated, encoding="utf-8")
    (args.out / "persona-card-digests.json").write_text(checksums, encoding="utf-8")
    if args.update_package:
        (card.DATA / DESIGN_FILE).write_text(generated, encoding="utf-8")
        (card.DATA.parent.parent / "tests" / "persona-card-digests.json").write_text(checksums, encoding="utf-8")


if __name__ == "__main__":
    main()
