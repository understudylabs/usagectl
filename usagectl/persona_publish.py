"""Explicitly opted-in publication of public card fields; never session data."""

import json
import re
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import persona_social as social


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        # Never forward a deletion token or a POST body to another destination.
        return None


def short_text(value):
    value = "".join(c for c in value if not unicodedata.category(c).startswith("C")).strip()
    if len(value) > 40:
        raise ValueError("Name and location must each be at most 40 characters.")
    if re.search(r"https?://|www\.|\b[a-z0-9-]+\.[a-z]{2,}\b|[<>]", value, re.I):
        raise ValueError("Name and location must be plain text without URLs or markup.")
    return value


def payload(code, source, scores=None, name="", location=""):
    # Reuse the fixed instrument, source and score validation of fallback links.
    social.share_url(code, source, scores)
    from . import persona_card as card
    fields = {"instrument": social.slug(card.TYPES[code][0]), "type": code,
              "from": social.SOURCES[source]}
    if scores is not None:
        fields["scores"] = scores
    for key, value in (("name", name), ("location", location)):
        value = short_text(value)
        if value:
            fields[key] = value
    return fields


def publish(fields):
    request = Request(social.SHARE_BASE + "/api/publish", data=json.dumps(fields).encode("utf-8"),
                      headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
    try:
        with build_opener(_NoRedirect).open(request, timeout=20) as response:
            result = json.loads(response.read(8192))
    except HTTPError as error:
        raise ValueError(f"The publish service rejected this card (HTTP {error.code}). Nothing was posted to social media.") from None
    except (URLError, OSError, ValueError):
        raise ValueError("Could not confirm publication. Keep the saved PNG or use its fallback share link; do not retry automatically.") from None
    if not isinstance(result, dict):
        raise ValueError("The publish service returned an invalid receipt. Do not retry automatically.")
    identifier = result.get("id")
    token = result.get("delete_token")
    if (not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
            or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{16,512}", token)
            or result.get("url") != social.SHARE_BASE + "/p/" + identifier):
        raise ValueError("The publish service returned an invalid receipt. Do not retry automatically.")
    return {"id": identifier, "url": result["url"], "delete_token": token, "card": fields}


def unpublish(receipt):
    identifier = receipt["id"]
    if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier):
        raise ValueError("Invalid saved publication ID.")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{16,512}", receipt["delete_token"]):
        raise ValueError("Invalid saved deletion token.")
    request = Request(social.SHARE_BASE + "/api/publish/" + identifier,
                      headers={"Authorization": "Bearer " + receipt["delete_token"]}, method="DELETE")
    try:
        with build_opener(_NoRedirect).open(request, timeout=20) as response:
            response.read(8192)
    except HTTPError as error:
        if error.code != 404:
            raise ValueError(f"Could not remove the published card (HTTP {error.code}). The deletion receipt is still saved.") from None
    except (URLError, OSError):
        raise ValueError("Could not confirm removal. The deletion receipt is still saved; try unpublish again when online.") from None
