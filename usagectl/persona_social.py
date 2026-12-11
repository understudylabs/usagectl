"""Public Persona links and opt-in post editors; never post or upload a card."""

import re
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from . import persona_card as card

# Temporary preview domain. Replace here when the final domain is chosen.
SHARE_BASE = "https://orchestra-instrument-preview.vercel.app"
EMOJI = {
    "BDCS": "🥁", "BDCM": "🎹", "BDFS": "🪘", "BDFM": "🥁",
    "BPCS": "🎻", "BPCM": "🎻", "BPFS": "🎸", "BPFM": "🎸",
    "EDCS": "🎺", "EDCM": "📯", "EDFS": "🎺", "EDFM": "🎺",
    "EPCS": "🎷", "EPCM": "🎶", "EPFS": "🎶", "EPFM": "🪈",
}
SOURCES = {"claude": "claude-code", "codex": "codex", "local": "terminal"}


def publication_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError("Invalid publication ID.")
    return value


def slug(instrument):
    return re.sub(r"[^a-z0-9]+", "-", instrument.lower()).strip("-")


def share_url(code, source, scores=None):
    if code not in card.TYPES or source not in SOURCES:
        raise ValueError("Unknown Persona instrument or source.")
    fields = {"i": slug(card.TYPES[code][0]), "t": code, "from": SOURCES[source], "m": card.METHOD}
    if scores is not None:
        card.validate_scores(scores)
        fields["s"] = ",".join("null" if n is None else str(n) for n in scores)
    return SHARE_BASE + "/c?" + urlencode(fields, safe=",")


def post_text(code):
    instrument, punchline = card.TYPES[code]
    return f"I'm the {EMOJI[code]} {instrument}: {punchline.lower()} Which instrument are you?"


def editor_url(destination, text, link=None, *, linkedin_fallback=False):
    if destination == "x":
        fields = {"text": text}
        if link:
            fields["url"] = link
        return "https://x.com/intent/post?" + urlencode(fields)
    if destination == "linkedin":
        if linkedin_fallback and link:
            return "https://www.linkedin.com/sharing/share-offsite/?" + urlencode({"url": link})
        return "https://www.linkedin.com/feed/?" + urlencode({"shareActive": "true",
                                                              "text": text + (" " + link if link else "")})
    raise ValueError("Choose x or linkedin.")


def copy_png(code):
    if sys.platform != "darwin":
        raise ValueError("Image clipboard sharing needs macOS; attach the saved PNG yourself.")
    # The saved result can be replaced or symlinked. Copy only the packaged asset
    # into a new private directory and never read the saved PNG for the clipboard.
    asset = card.png(code)
    with tempfile.TemporaryDirectory(prefix="usagectl-card-") as directory:
        path = Path(directory) / "card.png"
        path.touch(mode=0o600)
        path.write_bytes(asset)
        subprocess.run(["osascript", "-e", "on run argv\nset the clipboard to (read (POSIX file "
                        "(item 1 of argv)) as «class PNGf»)\nend run", str(path)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def local_card(code, out):
    if sys.platform == "darwin":
        copy_png(code)
        out.write("Standard card PNG copied to the clipboard. Press Cmd+V in your editor to attach it.\n")
    else:
        out.write("Standard PNG for manual attachment: " + str(card.png_path(code)) + "\n")


def open_editor(code, source, destination, png_path, out, *, scores=None, image_only=False, share_link=None,
                linkedin_fallback=False):
    text = post_text(code)
    if image_only:
        local_card(code, out)
        out.write(text + "\nNo browser opened.\n")
        return 0
    link = None if image_only else share_link or share_url(code, source, scores)
    attach_image = destination == "x" and sys.platform == "darwin"
    if attach_image:
        copy_png(code)
    elif destination == "linkedin" and linkedin_fallback:
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
            out.write("Post text copied to the clipboard; paste it into LinkedIn.\n")
    url = editor_url(destination, text, link, linkedin_fallback=linkedin_fallback)
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    if sys.platform == "win32":
        os.startfile(url)
    else:
        subprocess.run([opener, url], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out.write(text + "\n")
    if link:
        out.write("Share link: " + link + "\n")
    out.write("Post editor URL: " + url + "\n")
    if attach_image:
        out.write("Card PNG copied to the clipboard. Press Cmd+V in the post editor to attach it.\n")
    elif destination == "x":
        out.write("Standard PNG for manual attachment: " + str(card.png_path(code)) + "\n")
    out.write("Post editor opened. Check that the card is visible before clicking Post yourself; nothing has been posted.\n")
    return 0
