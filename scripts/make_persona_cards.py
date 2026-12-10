"""Generate public type cards with resvg 0.51.0 and Pillow 12.0.0.

Pass a directory containing Inter-Regular.ttf, Inter-Medium.ttf and
Inter-SemiBold.ttf (Inter 4.1 extras/ttf) plus GeistMono-Regular.ttf
(Geist 1.7.0 fonts/GeistMono/ttf). Use the releases linked in THIRD_PARTY_NOTICES.

From the repository root, run `uv run --no-project --with pillow==12.0.0
python -m scripts.make_persona_cards --fonts FONT_DIR --out OUTPUT_DIR`.
Copy the PNGs to usagectl/data/persona-cards and the JSON to tests/.
"""

import argparse
import hashlib
import io
import json
import subprocess
from pathlib import Path

from PIL import Image

from usagectl import persona_card as card


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fonts", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resvg", default="resvg")
    args = parser.parse_args()
    fonts = ("Inter-Regular.ttf", "Inter-Medium.ttf", "Inter-SemiBold.ttf", "GeistMono-Regular.ttf")
    command = [args.resvg, "--width", str(2 * card.WIDTH), "--skip-system-fonts", "--resources-dir", str(args.fonts)]
    for font in fonts:
        path = args.fonts / font
        if not path.is_file():
            parser.error(f"Missing font: {path}")
        command.extend(["--use-font-file", str(path)])

    args.out.mkdir(parents=True, exist_ok=True)
    digests = {}
    for code in card.TYPES:
        svg = card.provisional_svg(code).encode("utf-8")
        raw = subprocess.run(command + ["-", "-c"], input=svg, capture_output=True, check=True)
        if raw.stderr:
            raise SystemExit(raw.stderr.decode("utf-8"))
        with Image.open(io.BytesIO(raw.stdout)) as image:
            indexed = image.convert("RGB").quantize(colors=256)
        indexed.info.clear()
        path = args.out / f"{code}.png"
        indexed.save(path, optimize=True)
        digests[code] = {"svg": hashlib.sha256(svg).hexdigest(), "png": hashlib.sha256(path.read_bytes()).hexdigest()}
    (args.out / "persona-card-digests.json").write_text(json.dumps(digests, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
