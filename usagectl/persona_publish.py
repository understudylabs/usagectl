"""Explicitly opted-in publication of card fields; never session logs."""

import json
import re
import secrets
import unicodedata
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__, persona_social as social

RECEIPT_SAVED = " The deletion receipt is still saved."
PREVIEW_BASE = "https://orchestra-instrument-preview.vercel.app"
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{22,64}")
REQUEST_TOKEN = re.compile(r"[A-Za-z0-9._~-]{43,128}")


class RateLimited(ValueError):
    """The server rejected the request before publishing; its preview may be reused."""


class Unconfirmed(ValueError):
    """Publication may have succeeded; keep the pending receipt."""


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
              "from": social.SOURCES[source], "method": card.METHOD}
    if scores is not None:
        fields["scores"] = scores
    for key, value in (("name", name), ("location", location)):
        value = short_text(value)
        if value:
            fields[key] = value
    return fields


def _uncertain(status):
    detail = f"HTTP {status}" if status != "unknown" else "no HTTP response"
    return Unconfirmed(f"Could not confirm publication ({detail}). Your card may already be public. Do not publish it again.\n"
                       f"Run `uvx usagectl@{__version__} persona unpublish` to remove it using the saved receipt.")


def pending_receipt():
    return {"request_id": secrets.token_urlsafe(24), "delete_token": secrets.token_urlsafe(32),
            "origin": social.SHARE_BASE}


def publish(fields, pending):
    token = pending["delete_token"]
    body = {**fields, "request_id": pending["request_id"], "delete_token": token}
    request = Request(pending["origin"] + "/api/publish", data=json.dumps(body).encode("utf-8"),
                      headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
    try:
        return _publish_attempt(request, fields, token)
    except Unconfirmed as first:
        try:
            return _publish_attempt(request, fields, token)
        except Unconfirmed as error:
            raise error from None
        except ValueError:
            raise first from None


def _normalized_address(url):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        return None
    match = re.fullmatch(r"https://([A-Za-z0-9.-]+)(/[^?#]*)", url)
    if match:
        return "https://" + match[1].lower() + match[2].removesuffix("/")
    return None


def _publish_attempt(request, fields, token):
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
        elif error.code in (401, 403, 404, 405):
            action = "Keep your saved PNG and try again later with a new preview."
        else:
            raise _uncertain(error.code) from None
        raise ValueError(f"Could not publish this card (HTTP {error.code}). {action}") from None
    except (URLError, OSError, HTTPException, EOFError, ValueError):
        raise _uncertain(status) from None
    invalid = _uncertain(status)
    if status not in (200, 201) or not isinstance(result, dict):
        raise invalid
    identifier = result.get("id")
    try:
        social.publication_id(identifier)
    except ValueError:
        raise invalid from None
    url = result.get("url")
    normalized = _normalized_address(url)
    short_address = normalized == social.SHARE_BASE + "/" + identifier and re.fullmatch(r"[A-Za-z0-9]{5}", identifier)
    legacy_address = normalized == PREVIEW_BASE + "/p/" + identifier
    if result.get("delete_token") != token or token in identifier or not (short_address or legacy_address):
        raise invalid
    return {"id": identifier, "url": url, "delete_token": token, "card": fields}


def _https_origin(url):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\x7f\\]", url):
        raise ValueError("The saved publication URL is invalid.")
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError("The saved publication URL is invalid.") from None
    if parts.scheme != "https":
        raise ValueError("The saved publication URL must use HTTPS.")
    if parts.username is not None:
        raise ValueError("The saved publication URL must not include user information.")
    host = parts.hostname
    if not host:
        raise ValueError("The saved publication URL must include a host.")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("The saved publication URL has an invalid port.") from None
    if parts.netloc.endswith(":") or port == 0:
        raise ValueError("The saved publication URL has an invalid port.")
    authority = f"[{host}]" if ":" in host else host
    return "https://" + authority + (f":{port}" if port not in (None, 443) else "")


def publication_address(receipt):
    url = receipt.get("url") if isinstance(receipt, dict) else None
    try:
        return url, _https_origin(url)
    except ValueError as error:
        raise ValueError(str(error) + RECEIPT_SAVED) from None


def _same_origin(url, origin):
    try:
        return _https_origin(url) == origin
    except ValueError:
        return False


def unpublish(receipt, *, allow_missing_pending=False):
    if not isinstance(receipt, dict):
        raise ValueError("Invalid deletion receipt." + RECEIPT_SAVED)
    pending = "request_id" in receipt
    if pending:
        identifier = receipt["request_id"]
        if not isinstance(identifier, str) or not REQUEST_ID.fullmatch(identifier):
            raise ValueError("Invalid saved publication request ID." + RECEIPT_SAVED)
        _, origin = publication_address({"url": receipt.get("origin")})
        endpoint = "/api/publish/by-request/"
        token_pattern = REQUEST_TOKEN
    else:
        try:
            identifier = social.publication_id(receipt.get("id"))
        except ValueError as error:
            raise ValueError(str(error) + RECEIPT_SAVED) from None
        _, origin = publication_address(receipt)
        endpoint = "/api/publish/"
        token_pattern = re.compile(r"[A-Za-z0-9._~-]{16,512}")
    token = receipt.get("delete_token")
    if not isinstance(token, str) or not token_pattern.fullmatch(token):
        raise ValueError("Invalid saved deletion token." + RECEIPT_SAVED)
    request = Request(origin + endpoint + identifier,
                      headers={"Authorization": "Bearer " + token}, method="DELETE")
    try:
        with build_opener(_NoRedirect).open(request, timeout=20) as response:
            if (not _same_origin(response.geturl(), origin) or not isinstance(response.status, int)
                    or not 200 <= response.status < 300):
                raise ValueError("Could not confirm removal from the publication site." + RECEIPT_SAVED)
            response.read(8192)
    except HTTPError as error:
        if error.code != 404 or not _same_origin(error.filename, origin):
            raise ValueError(f"Could not remove the published card (HTTP {error.code})." + RECEIPT_SAVED) from None
        if pending:
            if allow_missing_pending:
                return False
            raise ValueError("No card found for this publication request yet." + RECEIPT_SAVED +
                             " Try unpublish again later.") from None
    except (URLError, OSError, HTTPException, EOFError):
        raise ValueError("Could not confirm removal. The deletion receipt is still saved; try unpublish again when online.") from None
    return True
