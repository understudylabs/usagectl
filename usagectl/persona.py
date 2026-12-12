"""Local Persona workflows, with explicit consent before reading typed messages."""

import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from . import __version__
from . import persona_card as card
from . import persona_sessions as sessions
from . import persona_social as social

MIN_CARD = 20
NO_BUILD_EVIDENCE = "Builder: not enough to measure. No typed sessions recorded tool calls. No card made.\n"
MORE_FOLDERS = ("Sessions in other folders? Set CLAUDE_CONFIG_DIR or CODEX_HOME to a comma-separated list of "
                "folders, including the ones above, and run again.")
CONSENT_SECONDS = 600
PENDING_RECEIPT_GRACE_SECONDS = 600
BUSY = "A Persona command is still running. Wait for it before retrying."
FRESH_NOTICE = "This Persona run is from an earlier version. Start again with a fresh notice."
SHARE = "Print these scores for you to share yourself? Nothing will be sent. [y/N] "


def add_parser(sub):
    parser = sub.add_parser("persona", help="find your coding instrument; reads typed messages only after consent",
                            description=f"Score every typed session in the last {sessions.HISTORY_DAYS} days on this laptop.")
    parser.add_argument("--agent", choices=("claude", "codex"), help="agent hosting the Persona skill; both log sources are read")
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("notice", help="show the disclosure and create a one-time consent code; read no sessions")
    begin = actions.add_parser("begin", help="read sessions only after the person consents to a fresh notice")
    begin.add_argument("code")
    actions.add_parser("finish", help="show the saved result again without reading sessions")
    share = actions.add_parser("share", help="optionally print four on-device scores; run in your own terminal")
    share.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    post = actions.add_parser("post", help="open a post editor only after confirming sharing in the skill")
    post.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    post.add_argument("--to", dest="destination", choices=("x", "linkedin"), required=True)
    post.add_argument("--image-only", action="store_true", help="copy the standard PNG or print its path; open no browser")
    post.add_argument("--published", help="use the link of this saved publication instead of the fallback link")
    post.add_argument("--linkedin-fallback", action="store_true", help="try LinkedIn's share-offsite editor instead")
    clipboard = actions.add_parser("copy-card", help="copy the standard PNG on macOS, or print its path")
    clipboard.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    publish = actions.add_parser("publish", help="publish a card after approving the outgoing fields")
    publish.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    publish.add_argument("--name", default="")
    publish.add_argument("--location", default="")
    publish.add_argument("--preview", action="store_true", help="print the exact outgoing fields without sending")
    publish.add_argument("--confirm", metavar="RECEIPT", help="publish the exact preview approved in chat")
    unpublish = actions.add_parser("unpublish", help="remove a published card using its private deletion receipt")
    unpublish.add_argument("publication_id", nargs="?", help="defaults to the most recent saved publication")


def _yes(stdin, err, text):
    if not stdin.isatty():
        err.write("Run this yourself in a terminal; piped consent is not accepted.\n")
        return False
    err.write(text)
    err.flush()
    return stdin.readline().strip().lower() in ("y", "yes")


def _private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError("Persona needs a private output folder (permissions 0700).")


@contextmanager
def _run_lock(location):
    _private_dir(location.parent)
    _private_dir(location)
    flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(location / "run.lock", flags, 0o600), "wb") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError(BUSY) from None
        yield


def _write(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content.encode("utf-8") if isinstance(content, str) else content)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _save(path, document):
    _write(path, json.dumps(document, indent=2) + "\n")


def _load(path):
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise ValueError("Persona does not read saved data through a symbolic link.")
    return json.loads(path.read_text(encoding="utf-8"))


def _remove_legacy_runs(root):
    if root.is_symlink():
        return
    for host in ("claude", "codex", "local"):
        location = root / host
        if location.is_symlink() or not location.is_dir():
            continue
        for filename in ("run.json", "progress.json"):
            (location / filename).unlink(missing_ok=True)


def _path_text(path, home):
    path = Path(path)
    return ("~/" + str(path.relative_to(home)) if path.is_relative_to(home)
            else str(path).encode("unicode_escape").decode("ascii"))


def _folder_text(location):
    return f"~/.usagectl-persona/{location.name}"


def _notice(location, folders, agent=None):
    home = location.parent.parent
    notice = [f"Persona reads Claude Code and Codex messages, tool activity and session metadata from the last "
              f"{sessions.HISTORY_DAYS} days:"]
    notice.extend("  " + _path_text(path, home) for path in folders)
    notice.append(MORE_FOLDERS)
    notice.append("Fixed rules on this laptop score every typed session. Persona sends no session text to a model or to Orchestra.")
    notice.append("If available, Persona uses local Orca session and dispatch IDs to credit worker builds to their bot chat.")
    if agent:
        notice.append("Your agent shows the instrument and four scores in chat, so its provider sees those results.")
    notice.append(f"Card files and scores are saved under {_folder_text(location)}/")
    notice.append("The private cache uses log file paths as keys and stores session IDs, counts, categories, "
                  "timestamps, and short digests, but no message text.")
    notice.append("To clear it, delete ~/.usagectl-persona/session-summaries.cache.")
    return "\n".join(notice) + "\n"


def _fingerprint(folders):
    return hashlib.sha256(json.dumps(folders).encode()).hexdigest()


def _show_result(location, out):
    code, scores, _ = _card_result(location)
    name, _ = card.TYPES[code]
    lines = [f"The {name} · {code} · {card.FAMILIES[code[:2]]}", *card.score_lines(scores)]
    try:
        _write(location / "card.png", card.png(code))
    except (OSError, ValueError):
        lines.append("No PNG saved. The SVG is still available.")
    else:
        lines.append(f"PNG: {_folder_text(location)}/card.png")
    out.write("\n".join(lines) + "\n")
    out.flush()
    return 0


def _card_result(location):
    path = location / "card.json"
    if not path.is_file():
        if (location / "scores.json").is_file():
            raise ValueError(FRESH_NOTICE)
        raise ValueError("No saved Persona result. Start again with a fresh notice or run Persona in your terminal.")
    result = _load(path)
    if (not isinstance(result, dict) or result.get("method") != card.METHOD
            or result.get("lines") != list(card.REFERENCE_LINES)):
        raise ValueError(FRESH_NOTICE)
    shares = result.get("shares")
    if (not isinstance(shares, list) or len(shares) != len(card.AXES)
            or any(not isinstance(pair, list) or len(pair) != 2 or any(type(number) is not int for number in pair)
                   or not 0 <= pair[0] <= pair[1] for pair in shares)):
        raise ValueError("Invalid saved Persona shares. Run Persona again.")
    total = shares[1][1]
    if (total < MIN_CARD or shares[3][1] != total or not 0 < shares[0][1] <= total
            or shares[2][1] > total):
        raise ValueError("Invalid saved Persona session counts. Run Persona again.")
    scores = card.percentages(shares)
    code = card.type_for(scores)
    if code != result.get("type"):
        raise ValueError("The saved Persona type does not match its scores. Run Persona again.")
    return code, scores, result


def _publication_folder(home):
    return home / ".usagectl-persona" / "published"


def _publication_path(home, identifier):
    social.publication_id(identifier)
    return _publication_folder(home) / (identifier + ".json")


def _pending_publication_path(home, identifier):
    social.publication_id(identifier)
    return _publication_folder(home) / (identifier + ".pending")


def _remove_command(identifier):
    return f"uvx usagectl@{__version__} persona unpublish -- {identifier}"


def _publish_card(location, args, out, err, stdin):
    # Import the network client only for an explicit publish action.
    from . import persona_publish as publisher
    code, scores, result = _card_result(location)
    fields = publisher.payload(code, args.source, scores, args.name, args.location)
    if "midturn" in result:
        midturn = result["midturn"]
        if midturn is not None and (type(midturn) is not int or not 0 <= midturn <= 100):
            raise ValueError("Invalid saved Persona calibration. Run Persona again.")
        fields["midturn"] = midturn
    digest = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    preview_path = location / "publish-preview.json"
    if args.preview:
        code = secrets.token_hex(16)
        with _run_lock(_publication_folder(location.parent.parent)):
            _save(preview_path, {"code": code, "digest": digest, "expires": time.time() + CONSENT_SECONDS})
        out.write("Preview receipt: " + code + "\n")
    if args.source == "local" and "midturn" in fields:
        out.write("Midturn is the share of multi-message sessions where you stepped in or typed during a response "
                  "(null if none); it helps set a future Controller cutoff and is never shown on the card.\n")
    out.write("Exactly these card fields will be sent to " + social.SHARE_BASE + ":\n")
    out.write(json.dumps(fields, ensure_ascii=False, indent=2) + "\n")
    out.flush()
    if args.preview:
        return None
    if not args.confirm and not _yes(stdin, err, "OK to publish exactly these fields? [y/N] "):
        out.write("Nothing published. The fallback link and saved PNG are still available.\n")
        return None
    home = location.parent.parent
    with _run_lock(_publication_folder(home)):
        if args.confirm:
            if not preview_path.is_file():
                raise ValueError("No saved publication preview. Preview the fields and ask for confirmation again.")
            preview = _load(preview_path)
            if (not secrets.compare_digest(args.confirm, preview["code"]) or preview["digest"] != digest
                    or preview["expires"] < time.time()):
                raise ValueError("Publication preview expired or changed. Preview the new fields and ask for confirmation again.")
            preview_path.unlink()
        pending = publisher.pending_receipt()
        pending_path = _pending_publication_path(home, pending["request_id"])
        _save(pending_path, pending)
        try:
            receipt = publisher.publish(fields, pending)
        except publisher.Unconfirmed:
            raise
        except ValueError as error:
            pending_path.unlink()
            if args.confirm and isinstance(error, publisher.RateLimited):
                try:
                    _save(preview_path, preview)
                except OSError:
                    raise ValueError(str(error) + " Preview and approve again before retrying; the approval could not be saved.") from None
            raise
        try:
            _save(pending_path, receipt)
            pending_path.replace(_publication_path(home, receipt["id"]))
        except OSError:
            raise ValueError("The card was published, but its receipt could not be finalized. "
                             "The deletion receipt is still saved. Run: " + _remove_command(pending["request_id"])) from None
    out.write("Published card: " + receipt["url"] + "\n")
    out.write("Remove it with: " + _remove_command(receipt["id"]) + "\n")
    return receipt["id"]


def _unpublish(home, identifier, out):
    from . import persona_publish as publisher
    folder = _publication_folder(home)
    with _run_lock(folder):
        if identifier is None:
            path = max([*folder.glob("*.json"), *folder.glob("*.pending"), *folder.parent.glob("recovery-*.json")],
                       key=lambda receipt_path: (receipt_path.stat().st_mtime, receipt_path.name), default=None)
            if path is None:
                raise ValueError("No saved publication found.")
        else:
            path = _publication_path(home, identifier)
            if not path.is_file():
                path = _pending_publication_path(home, identifier)
            if not path.is_file():
                path = folder.parent / ("recovery-" + identifier + ".json")
        try:
            receipt = _load(path)
        except FileNotFoundError:
            if identifier is not None:
                raise ValueError(f"No saved deletion receipt exists for publication ID {identifier}.") from None
            raise
        except (OSError, ValueError):
            if path.is_file():
                raise ValueError("Could not read the deletion receipt." + publisher.RECEIPT_SAVED) from None
            raise
        allow_missing_pending = path.stat().st_mtime < time.time() - PENDING_RECEIPT_GRACE_SECONDS
        removed = publisher.unpublish(receipt, allow_missing_pending=allow_missing_pending)
        try:
            path.unlink()
        except OSError:
            raise ValueError("The published card is gone, but the local deletion receipt could not be removed.") from None
        if not removed:
            if identifier is None:
                out.write("No card was found for the last publication. Nothing else was removed.\n")
                out.write("To remove an earlier card, run: " + _remove_command("<id>") + "\n")
            else:
                out.write("Cleared a pending publication receipt: no card was found.\n")
        elif "request_id" in receipt:
            out.write("Removed pending publication.\n")
        else:
            out.write("Removed published card: " + receipt["url"] + "\n")
    return 0


def _post(location, args, out):
    code, scores, _ = _card_result(location)
    link = None
    if args.published and not args.image_only:
        from . import persona_publish as publisher
        receipt = _load(_publication_path(location.parent.parent, args.published))
        link, _ = publisher.publication_address(receipt)
        fields = receipt["card"]
        if (fields["type"] != code or fields["from"] != social.SOURCES[args.source]
                or fields.get("scores") != scores):
            raise ValueError("That published link is for a different card. Publish this card or use the fallback link.")
    return social.open_editor(code, args.source, args.destination, location / "card.png", out,
                              scores=scores, image_only=args.image_only, share_link=link,
                              linkedin_fallback=getattr(args, "linkedin_fallback", False))


def _terminal_followup(location, out, err, stdin):
    identifier = None
    if _yes(stdin, err, "Publish your card and get a link to share? [y/N] "):
        err.write("Name (optional, Enter to skip): ")
        err.flush()
        name = stdin.readline().strip()
        err.write("Location (optional, Enter to skip): ")
        err.flush()
        city = stdin.readline().strip()
        options = SimpleNamespace(source="local", name=name, location=city, preview=False, confirm=False)
        try:
            identifier = _publish_card(location, options, out, err, stdin)
        except ValueError as error:
            err.write(str(error) + "\nUsing the fallback link and saved PNG instead.\n")
    err.write("Share your card on X or LinkedIn? [x/l/skip] ")
    err.flush()
    destination = {"x": "x", "l": "linkedin"}.get(stdin.readline().strip().lower())
    if destination and _yes(stdin, err, "This shares only what's on your card. OK? [y/N] "):
        options = SimpleNamespace(source="local", destination=destination, image_only=False, published=identifier)
        return _post(location, options, out)
    return 0


def _share(location, stdin, out, err):
    if not stdin.isatty():
        raise ValueError("Review scores yourself in a terminal; piped sharing is not accepted.")
    _, scores, _ = _card_result(location)
    line = "\n".join(card.score_lines(scores)) + "\n"
    err.write(line)
    if _yes(stdin, err, SHARE):
        out.write(line)
    return 0


def _midturn_percentage(rows):
    paired = 0
    stepped_in = 0
    for row in rows:
        if row["turns"] > 1:
            paired += 1
            stepped_in += bool(sessions.steered(row) or row.get("mid_turns", 0))
    return card.percentages([(stepped_in, paired)])[0]


def _collect(location, home, env, now, out, err):
    for filename in ("card.svg", "card.png", "card.json", "scores.json", "status.txt"):
        (location / filename).unlink(missing_ok=True)
    rows, _ = sessions.collect(home, env, now, cache_path=location.parent / "session-summaries.cache", err=err)
    shares = card.shares(sessions.local_label(row) for row in rows)
    if len(rows) < MIN_CARD:
        message = f"Only {len(rows)} typed sessions found; need at least {MIN_CARD}. No card made.\n"
    elif not shares[0][1]:
        message = NO_BUILD_EVIDENCE
    else:
        scores = card.percentages(shares)
        code = card.type_for(scores)
        _write(location / "card.svg", card.svg(code, scores=scores))
        _save(location / "card.json", {"method": card.METHOD, "type": code, "shares": shares,
                                      "lines": list(card.REFERENCE_LINES), "midturn": _midturn_percentage(rows)})
        return _show_result(location, out)
    folders = [path for path in sessions.roots(home, env) if os.path.isdir(path)]
    err.write(message + "Read: " + ", ".join(_path_text(path, home) for path in folders) + "\n" + MORE_FOLDERS + "\n")
    err.flush()
    return 1


def _agent_run(args, home, location, folders, env, now, out, err):
    consent_path = location / "consent.json"
    if args.action == "finish":
        return _show_result(location, out)
    fingerprint = _fingerprint(folders)
    if args.action == "notice":
        code = secrets.token_hex(5)
        _save(consent_path, {"code": code, "expires": now + CONSENT_SECONDS, "folders": fingerprint, "method": card.METHOD})
        out.write(_notice(location, folders, args.agent))
        out.write(f"Consent code: {code}\nRead logs and score on this laptop? Say yes to continue.\n")
        return 0
    if not consent_path.is_file():
        raise ValueError("No fresh consent code. Start again with a fresh notice.")
    consent = _load(consent_path)
    if not isinstance(consent, dict) or consent.get("method") != card.METHOD:
        raise ValueError(FRESH_NOTICE)
    if (consent["expires"] < now or consent["folders"] != fingerprint
            or not args.code.isascii() or not secrets.compare_digest(consent["code"], args.code)):
        raise ValueError("Consent expired, did not match, or the log folders changed. Start again with a fresh notice.")
    consent_path.unlink()
    return _collect(location, home, env, now, out, err)


def run(args, now, out, err, env, stdin):
    home = Path(env.get("HOME") or str(Path.home())).absolute()
    agent = args.agent
    action = args.action
    root = home / ".usagectl-persona"
    location = root / (args.source if action in ("share", "post", "publish", "copy-card") else agent or "local")
    try:
        _remove_legacy_runs(root)
        if action == "share":
            return _share(location, stdin, out, err)
        if action == "post":
            return _post(location, args, out)
        if action == "copy-card":
            code, _, _ = _card_result(location)
            social.local_card(code, out)
            return 0
        if action == "publish":
            _publish_card(location, args, out, err, stdin)
            return 0
        if action == "unpublish":
            return _unpublish(home, args.publication_id, out)
        if bool(action) != bool(agent):
            raise ValueError("Use 'persona' for a terminal run or select --agent for the skill workflow.")
        folders = sessions.roots(home, env)
        if not agent:
            err.write(_notice(location, folders))
            if not _yes(stdin, err, "Read logs and continue? [y/N] "):
                err.write("No logs read.\n")
                return 1
            with _run_lock(location):
                status = _collect(location, home, env, now, out, err)
            return _terminal_followup(location, out, err, stdin) if status == 0 else status
        with _run_lock(location):
            return _agent_run(args, home, location, folders, env, now, out, err)
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        err.write("Persona could not read or save local data. Check file permissions and start again.\n")
        return 1
    except ValueError as error:
        err.write(str(error) + "\n")
        return 1
    except subprocess.CalledProcessError:
        err.write("Could not open the post editor or copy to the clipboard. Your saved card is unchanged.\n")
        return 1
