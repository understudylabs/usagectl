"""Public Persona links and opt-in post editors; never post or upload a card."""

import re
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from . import persona_card as card, persona_copy as words

SHARE_BASE = "https://instruments.orchestra.ai"
EMOJI = {
    "BDCS": "🥁", "BDCM": "🎹", "BDFS": "🪘", "BDFM": "🥁",
    "BPCS": "🎻", "BPCM": "🎻", "BPFS": "🎸", "BPFM": "🎸",
    "EDCS": "🎺", "EDCM": "📯", "EDFS": "🎺", "EDFM": "🎺",
    "EPCS": "🎷", "EPCM": "🎶", "EPFS": "🎶", "EPFM": "🪈",
}
SOURCES = {"claude": "claude-code", "codex": "codex", "local": "terminal"}


def publication_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError(words.INVALID_PUBLICATION_ID)
    return value


def slug(instrument):
    return re.sub(r"[^a-z0-9]+", "-", instrument.lower()).strip("-")


def share_url(code, source, scores=None, *, method=card.METHOD):
    if code not in card.TYPES or source not in SOURCES or method not in card.METHOD_LINES:
        raise ValueError(words.UNKNOWN_INSTRUMENT)
    fields = {"i": slug(card.TYPES[code][0]), "t": code, "from": SOURCES[source], "m": method}
    if scores is not None:
        card.validate_scores(scores)
        fields["s"] = ",".join("null" if n is None else str(n) for n in scores)
    return SHARE_BASE + "/c?" + urlencode(fields, safe=",")


def post_text(code, destination=None):
    instrument, punchline = card.TYPES[code]
    parts = [words.POST_TEXT.format(emoji=EMOJI[code], instrument=instrument, description=punchline.lower())]
    handle = words.ORCHESTRA_X_HANDLE
    hashtag = words.SHARE_HASHTAG
    if handle and destination == "x":
        parts.append(words.X_ATTRIBUTION.format(handle=handle.lstrip("@")))
    if hashtag and destination in ("x", "linkedin"):
        parts.append(words.HASHTAG.format(tag=hashtag.lstrip("#")))
    return " ".join(parts)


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
                                                              "text": (link + "\n\n" if link else "") + text})
    raise ValueError(words.INVALID_DESTINATION)


def copy_png(code, *, theme=card.DEFAULT_THEME):
    if sys.platform != "darwin":
        raise ValueError(words.CLIPBOARD_MAC)
    # The saved result can be replaced or symlinked. Copy only the packaged asset
    # into a new private directory and never read the saved PNG for the clipboard.
    asset = card.png(code, theme=theme)
    with tempfile.TemporaryDirectory(prefix="usagectl-card-") as directory:
        path = Path(directory) / "card.png"
        path.touch(mode=0o600)
        path.write_bytes(asset)
        subprocess.run(["osascript", "-e", "on run argv\nset the clipboard to (read (POSIX file "
                        "(item 1 of argv)) as «class PNGf»)\nend run", str(path)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def local_card(code, out, *, theme=card.DEFAULT_THEME):
    if sys.platform == "darwin":
        copy_png(code, theme=theme)
        out.write(words.STANDARD_COPIED + "\n")
    else:
        out.write(words.PNG_ATTACHMENT.format(path=card.png_path(code, theme=theme)) + "\n")


def open_editor(code, source, destination, png_path, out, *, scores=None, image_only=False, share_link=None,
                linkedin_fallback=False, method=card.METHOD, theme=card.DEFAULT_THEME):
    text = post_text(code, None if image_only else destination)
    if image_only:
        local_card(code, out, theme=theme)
        out.write(text + "\n" + words.NO_BROWSER + "\n")
        return 0
    link = share_link or share_url(code, source, scores, method=method)
    attach_image = False
    if destination == "x" and sys.platform == "darwin":
        try:
            copy_png(code, theme=theme)
        except (OSError, ValueError, subprocess.CalledProcessError):
            pass
        else:
            attach_image = True
    elif destination == "linkedin" and linkedin_fallback:
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
            out.write(words.LINKEDIN_TEXT_COPIED + "\n")
    url = editor_url(destination, text, link, linkedin_fallback=linkedin_fallback)
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    if sys.platform == "win32":
        os.startfile(url)
    else:
        subprocess.run([opener, url], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    out.write(text + "\n")
    if link:
        out.write(words.SHARE_LINK.format(url=link) + "\n")
    out.write(words.EDITOR_URL.format(url=url) + "\n")
    if attach_image:
        out.write(words.EDITOR_PNG_COPIED + "\n")
    elif destination in ("x", "linkedin"):
        out.write(words.PNG_ATTACHMENT.format(path=card.png_path(code, theme=theme)) + "\n")
    out.write(words.EDITOR_NOTE + "\n")
    if destination == "linkedin":
        out.write(words.LINKEDIN_TAG_NOTE + "\n")
    return 0
