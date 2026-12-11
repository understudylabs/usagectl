"""Explicitly opted-in publication of public card fields; never session data."""

import json
import re
import unicodedata
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import persona_social as social


class RateLimited(ValueError):
    """The server rejected the request before publishing; its preview may be reused."""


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


def _uncertain(status):
    detail = f"HTTP {status}" if status != "unknown" else "no HTTP response"
    return (f"Could not confirm publication ({detail}). Your card may already be public; do not retry automatically.\n"
            f"To check the wall, open {social.SHARE_BASE}/wall and look for your card. "
            "No delete key was saved for this attempt, so usagectl persona unpublish cannot remove it. "
            "If you find it, copy its page link and ask the share-site operator to remove it.")


def publish(fields):
    request = Request(social.SHARE_BASE + "/api/publish", data=json.dumps(fields).encode("utf-8"),
                      headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
    status = "unknown"
    try:
        with build_opener(_NoRedirect).open(request, timeout=20) as response:
            status = response.status if isinstance(response.status, int) else "unknown"
            result = json.loads(response.read(8192))
    except HTTPError as error:
        if error.code == 429:
            retry = (error.headers.get("Retry-After", "") if error.headers else "").strip()
            wait = "later"
            if re.fullmatch(r"[0-9]{1,8}", retry):
                minutes = max(1, (int(retry) + 59) // 60)
                wait = f"in {minutes} minute" + ("s" if minutes != 1 else "")
            raise RateLimited("Too many cards were published from this network in the last hour. "
                              f"Try again {wait}. (HTTP 429)") from None
        if error.code in (400, 422):
            action = "Check the previewed fields, then preview and approve again."
        elif error.code >= 500:
            raise ValueError(_uncertain(error.code)) from None
        else:
            action = "Keep your saved PNG and try again later with a new preview."
        raise ValueError(f"Could not publish this card (HTTP {error.code}). {action}") from None
    except (URLError, OSError, HTTPException, EOFError, ValueError):
        raise ValueError(_uncertain(status)) from None
    invalid = _uncertain(status)
    if not isinstance(result, dict):
        raise ValueError(invalid)
    identifier = result.get("id")
    token = result.get("delete_token")
    try:
        social.publication_id(identifier)
    except ValueError:
        raise ValueError(invalid) from None
    if (not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{16,512}", token)
            or result.get("url") != social.SHARE_BASE + "/p/" + identifier):
        raise ValueError(invalid)
    return {"id": identifier, "url": result["url"], "delete_token": token, "card": fields}


def unpublish(receipt):
    identifier = receipt["id"]
    social.publication_id(identifier)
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
