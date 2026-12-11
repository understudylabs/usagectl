"""Public Persona links and opt-in post editors; never post or upload a card."""

import re
import subprocess
import sys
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


def slug(instrument):
    return re.sub(r"[^a-z0-9]+", "-", instrument.lower()).strip("-")


def share_url(code, source, scores=None):
    if code not in card.TYPES or source not in SOURCES:
        raise ValueError("Unknown Persona instrument or source.")
    fields = {"i": slug(card.TYPES[code][0]), "t": code, "from": SOURCES[source]}
    if scores is not None:
        if len(scores) != 4 or any(type(n) is not int or not 0 <= n <= 100 for n in scores):
            raise ValueError("Share scores must be four integers from 0 to 100.")
        fields["s"] = ",".join(map(str, scores))
    return SHARE_BASE + "/c?" + urlencode(fields, safe=",")


def post_text(code):
    return f"I'm a {EMOJI[code]} {card.TYPES[code][0]} in the band. Which instrument are you?"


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


def copy_png(png_path):
    if sys.platform != "darwin":
        raise ValueError("Image clipboard sharing needs macOS; attach the saved PNG yourself.")
    if not png_path.is_file():
        raise ValueError("No PNG saved. Run finish again before sharing the image.")
    # Pass the standard card file as an argument, never interpolate it into AppleScript.
    subprocess.run(["osascript", "-e", "on run argv\nset the clipboard to (read (POSIX file "
                    "(item 1 of argv)) as «class PNGf»)\nend run", str(png_path)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_editor(code, source, destination, png_path, out, *, scores=None, image_only=False, share_link=None,
                linkedin_fallback=False):
    text = post_text(code)
    link = None if image_only else share_link or share_url(code, source, scores)
    attach_image = image_only or destination == "x"
    if attach_image:
        copy_png(png_path)
    elif destination == "linkedin" and linkedin_fallback:
        if sys.platform != "darwin":
            raise ValueError("Copy this post text yourself, then open the saved share link: " + text)
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        out.write("Post text copied to the clipboard; paste it into LinkedIn.\n")
    url = editor_url(destination, text, link, linkedin_fallback=linkedin_fallback)
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.run([opener, url], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out.write(text + "\n")
    if link:
        out.write("Share link: " + link + "\n")
    if attach_image:
        out.write("Card PNG copied to the clipboard. Press Cmd+V in the post editor to attach it.\n")
    out.write("Post editor opened. Check that the card is visible before clicking Post yourself; nothing has been posted.\n")
    return 0
