"""Local Persona scoring and explicit opt-in publication."""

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
from . import persona_copy as words
from . import persona_report as report
from . import persona_sessions as sessions
from . import persona_social as social

MIN_CARD = 20
PREVIEW_SECONDS = 600
PENDING_RECEIPT_GRACE_SECONDS = 600


def add_parser(sub):
    parser = sub.add_parser("persona", help=words.CLI_HELP, description=words.DESCRIPTION.format(days=sessions.HISTORY_DAYS))
    parser.add_argument("--agent", choices=("claude", "codex"), help=words.AGENT_HELP)
    parser.add_argument("--card-theme", choices=card.THEMES, default=None, help=words.CARD_THEME_HELP)
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("notice", help=words.NOTICE_HELP)
    finish = actions.add_parser("finish", help=words.FINISH_HELP)
    finish.add_argument("--card-theme", dest="action_card_theme", choices=card.THEMES, default=None, help=words.CARD_THEME_HELP)
    html_report = actions.add_parser("report", help=words.REPORT_HELP)
    html_report.add_argument("--html", required=True, type=Path, metavar="PATH", help=words.REPORT_HELP)
    html_report.add_argument("--card-theme", dest="action_card_theme", choices=card.THEMES, default=None, help=words.CARD_THEME_HELP)
    share = actions.add_parser("share", help=words.SHARE_HELP)
    share.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    post = actions.add_parser("post", help=words.POST_HELP)
    post.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    post.add_argument("--to", dest="destination", choices=("x", "linkedin"), required=True)
    post.add_argument("--image-only", action="store_true", help=words.IMAGE_HELP)
    post.add_argument("--published", help=words.PUBLISHED_HELP)
    post.add_argument("--linkedin-fallback", action="store_true", help=words.LINKEDIN_HELP)
    post.add_argument("--card-theme", dest="action_card_theme", choices=card.THEMES, default=None, help=words.CARD_THEME_HELP)
    clipboard = actions.add_parser("copy-card", help=words.CLIPBOARD_HELP)
    clipboard.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    clipboard.add_argument("--card-theme", dest="action_card_theme", choices=card.THEMES, default=None, help=words.CARD_THEME_HELP)
    publish = actions.add_parser("publish", help=words.PUBLISH_HELP)
    publish.add_argument("--from", dest="source", choices=("local", "claude", "codex"), default="local")
    publish.add_argument("--name", default="")
    publish.add_argument("--location", default="")
    publish.add_argument("--preview", action="store_true", help=words.PREVIEW_HELP)
    publish.add_argument("--confirm", metavar="RECEIPT", help=words.CONFIRM_HELP)
    unpublish = actions.add_parser("unpublish", help=words.UNPUBLISH_HELP)
    unpublish.add_argument("publication_id", nargs="?", help=words.UNPUBLISH_ID_HELP)


def _yes(stdin, err, text):
    if not stdin.isatty():
        err.write(words.NO_PIPED_APPROVAL + "\n")
        return False
    err.write(text)
    err.flush()
    return stdin.readline().strip().lower() in ("y", "yes")


def _choice(stdin, err, question, options, *, note=None, aliases=None):
    if not stdin.isatty():
        err.write(words.NO_PIPED_APPROVAL + "\n")
        return None
    lines = [question, *([note] if note else []),
             *(words.OPTION_LINE.format(number=index + 1, option=option) for index, option in enumerate(options))]
    prompt = words.OPTION_PROMPT.format(numbers=", ".join(str(n) for n in range(1, len(options))),
                                        last=len(options))
    err.write("\n".join(lines) + "\n")
    while True:
        err.write(prompt)
        err.flush()
        reply = stdin.readline().strip().casefold()
        if not reply:
            return None
        if aliases and reply in aliases:
            return aliases[reply]
        matches = [index for index, option in enumerate(options)
                   if reply == str(index + 1) or option.casefold().startswith(reply)]
        exact = [index for index in matches if reply in (str(index + 1), options[index].casefold())]
        if exact or len(matches) == 1:
            return (exact or matches)[0]
        err.write(words.OPTION_AGAIN + "\n")


def _private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError(words.PRIVATE_FOLDER)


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
            raise ValueError(words.BUSY) from None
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
        raise ValueError(words.SYMLINK)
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
    notice = [words.NOTICE_SOURCE.format(days=sessions.HISTORY_DAYS)]
    notice.extend("  " + _path_text(path, home) for path in folders)
    notice.extend((words.MORE_FOLDERS, words.NOTICE_LOCAL, words.NOTICE_ORCA))
    if agent:
        notice.append(words.NOTICE_CHAT)
    notice.extend((words.NOTICE_CARD.format(folder=_folder_text(location)), words.NOTICE_CACHE, words.CLEAR_CACHE))
    return "\n".join(notice) + "\n"


def _theme(args):
    return getattr(args, "action_card_theme", None) or getattr(args, "card_theme", None) or card.DEFAULT_THEME


def _show_result(location, out, *, theme=card.DEFAULT_THEME):
    code, scores, result = _card_result(location)
    out.write(report.plain(code, result["shares"], method=result["method"]))
    _write(location / "card.svg", card.svg(code, scores=scores, method=result["method"], theme=theme))
    try:
        _write(location / "card.png", card.png(code, theme=theme))
    except (OSError, ValueError):
        out.write(words.PNG_MISSING + "\n")
    else:
        out.write(words.PNG_SAVED.format(path=f"{_folder_text(location)}/card.png") + "\n")
    out.flush()
    return 0


def _card_result(location):
    path = location / "card.json"
    if not path.is_file():
        if (location / "scores.json").is_file():
            raise ValueError(words.OLD_RESULT)
        raise ValueError(words.NO_RESULT)
    result = _load(path)
    method = result.get("method") if isinstance(result, dict) else None
    if (not isinstance(method, str) or method not in card.METHOD_LINES
            or result.get("lines") != list(card.METHOD_LINES[method])):
        raise ValueError(words.OLD_RESULT)
    shares = result.get("shares")
    if (not isinstance(shares, list) or len(shares) != len(card.AXES)
            or any(not isinstance(pair, list) or len(pair) != 2 or any(type(number) is not int for number in pair)
                   or not 0 <= pair[0] <= pair[1] for pair in shares)):
        raise ValueError(words.INVALID_SHARES)
    total = shares[1][1]
    if (total < MIN_CARD or shares[3][1] != total or not 0 < shares[0][1] <= total
            or shares[2][1] > total):
        raise ValueError(words.INVALID_COUNTS)
    scores = card.percentages(shares)
    code = card.type_for(scores, method=method)
    if code != result.get("type"):
        raise ValueError(words.INVALID_TYPE)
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
    separator = "-- " if identifier.startswith("-") else ""
    return f"uvx usagectl@{__version__} persona unpublish {separator}{identifier}"


def _preview_text(fields):
    lines = [words.PREVIEW_HEADER.format(site=social.SHARE_BASE), json.dumps(fields, ensure_ascii=False, indent=2)]
    if "midturn" in fields:
        percent = fields["midturn"]
        lines.append(words.MIDTURN_UNMEASURABLE if percent is None else words.MIDTURN_NOTE.format(percent=percent))
    return "\n".join(lines) + "\n"


def _publish_card(location, args, out, err, stdin):
    # Import the network client only for an explicit publish action.
    from . import persona_publish as publisher
    code, scores, result = _card_result(location)
    fields = publisher.payload(code, args.source, scores, args.name, args.location, method=result["method"])
    if "midturn" in result:
        midturn = result["midturn"]
        if midturn is not None and (type(midturn) is not int or not 0 <= midturn <= 100):
            raise ValueError(words.INVALID_MIDTURN)
        fields["midturn"] = midturn
    digest = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    preview_path = location / "publish-preview.json"
    if args.preview:
        code = secrets.token_hex(16)
        with _run_lock(_publication_folder(location.parent.parent)):
            _save(preview_path, {"code": code, "digest": digest, "expires": time.time() + PREVIEW_SECONDS})
        out.write(words.PREVIEW_RECEIPT.format(code=code) + "\n")
    if not args.confirm:
        out.write(_preview_text(fields))
        out.flush()
    if args.preview:
        return None
    if not args.confirm and _choice(stdin, err, words.CONFIRM_QUESTION, words.CONFIRM_OPTIONS,
                                    aliases={"yes": 0, "y": 0}) != 0:
        out.write(words.PUBLISH_DECLINED + "\n")
        return None
    home = location.parent.parent
    with _run_lock(_publication_folder(home)):
        if args.confirm:
            if not preview_path.is_file():
                raise ValueError(words.PREVIEW_MISSING)
            preview = _load(preview_path)
            if (not secrets.compare_digest(args.confirm, preview["code"]) or preview["digest"] != digest
                    or preview["expires"] < time.time()):
                raise ValueError(words.PREVIEW_CHANGED)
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
                    raise ValueError(str(error) + words.APPROVAL_NOT_SAVED) from None
            raise
        try:
            _save(pending_path, receipt)
            pending_path.replace(_publication_path(home, receipt["id"]))
        except OSError:
            raise ValueError(words.PUBLISHED_UNFINALIZED.format(command=_remove_command(pending["request_id"]))) from None
    out.write(words.PUBLISHED.format(url=receipt["url"]) + "\n")
    out.write(words.REMOVE_WITH.format(command=_remove_command(receipt["id"])) + "\n")
    return receipt["id"]


def _unpublish(home, identifier, out):
    from . import persona_publish as publisher
    folder = _publication_folder(home)
    with _run_lock(folder):
        if identifier is None:
            path = max([*folder.glob("*.json"), *folder.glob("*.pending"), *folder.parent.glob("recovery-*.json")],
                       key=lambda receipt_path: (receipt_path.stat().st_mtime, receipt_path.name), default=None)
            if path is None:
                raise ValueError(words.NO_PUBLICATION)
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
                raise ValueError(words.NO_DELETION_RECEIPT.format(identifier=identifier)) from None
            raise
        except (OSError, ValueError):
            if path.is_file():
                raise ValueError(words.DELETION_RECEIPT_UNREADABLE + publisher.RECEIPT_SAVED) from None
            raise
        allow_missing_pending = path.stat().st_mtime < time.time() - PENDING_RECEIPT_GRACE_SECONDS
        removed = publisher.unpublish(receipt, allow_missing_pending=allow_missing_pending)
        try:
            path.unlink()
        except OSError:
            raise ValueError(words.REMOVED_RECEIPT_UNCLEARED) from None
        if not removed:
            if identifier is None:
                out.write(words.LAST_CARD_MISSING + "\n")
                out.write(words.REMOVE_EARLIER.format(command=_remove_command("<id>")) + "\n")
            else:
                out.write(words.PENDING_CLEARED + "\n")
        elif "request_id" in receipt:
            out.write(words.PENDING_REMOVED + "\n")
        else:
            out.write(words.REMOVED.format(url=receipt["url"]) + "\n")
    return 0


def _post(location, args, out, *, theme=card.DEFAULT_THEME):
    code, scores, result = _card_result(location)
    link = None
    if args.published and not args.image_only:
        from . import persona_publish as publisher
        receipt = _load(_publication_path(location.parent.parent, args.published))
        link, _ = publisher.publication_address(receipt)
        fields = receipt["card"]
        if (fields["type"] != code or fields["from"] != social.SOURCES[args.source]
                or fields.get("scores") != scores or fields.get("method") != result["method"]):
            raise ValueError(words.DIFFERENT_CARD)
    return social.open_editor(code, args.source, args.destination, location / "card.png", out,
                              scores=scores, image_only=args.image_only, share_link=link,
                              linkedin_fallback=getattr(args, "linkedin_fallback", False), method=result["method"],
                              theme=theme)


def _who(stdin, err, question):
    """Ask whether to publish anonymously or with a name: (name, place), or None to not publish."""
    choice = _choice(stdin, err, question, words.PUBLISH_OPTIONS, note=words.PUBLISH_NOTE,
                     aliases={"anonymous": 0})
    if choice not in (0, 1):
        return None
    if choice == 0:
        return "", ""
    err.write(words.PROFILE_QUESTION + " ")
    err.flush()
    name, _, place = stdin.readline().strip().partition(",")
    return (name, place) if name.strip() else None


def _terminal_followup(location, out, err, stdin, *, theme=card.DEFAULT_THEME):
    code, _, _ = _card_result(location)
    question = words.PUBLISH_RESULT_QUESTION.format(name=card.TYPES[code][0], code=code)
    who = _who(stdin, err, question)
    if who is None:
        return 0
    name, place = who
    options = SimpleNamespace(source="local", name=name, location=place, preview=False, confirm=False)
    try:
        identifier = _publish_card(location, options, out, err, stdin)
    except ValueError as error:
        err.write(str(error) + "\n" + words.USE_FALLBACK + "\n")
        return 0
    if not identifier:
        return 0
    out.flush()
    choice = _choice(stdin, err, words.POST_QUESTION, words.POST_OPTIONS, aliases={"x": 0, "l": 1})
    destination = {0: "x", 1: "linkedin"}.get(choice)
    if destination:
        options = SimpleNamespace(source="local", destination=destination, image_only=False, published=identifier)
        return _post(location, options, out, theme=theme)
    return 0


def _share(location, stdin, out, err):
    if not stdin.isatty():
        raise ValueError(words.NO_PIPED_SHARING)
    _, scores, result = _card_result(location)
    line = "\n".join(card.score_lines(scores, method=result["method"])) + "\n"
    err.write(line)
    if _yes(stdin, err, words.SHARE):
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


def _collect(location, home, env, now, out, err, *, theme=card.DEFAULT_THEME):
    for filename in ("card.svg", "card.png", "card.json", "scores.json", "status.txt"):
        (location / filename).unlink(missing_ok=True)
    progress = report.Progress(err)
    try:
        rows, stats = sessions.collect(home, env, now, cache_path=location.parent / "session-summaries.cache", err=err,
                                       progress=progress)
        progress.finish(stats.get("files_seen", 0))
        labels = [sessions.local_label(row) for row in rows]
        shares = [progress.axis(index, labels) for index in range(len(card.AXES))] if len(rows) >= MIN_CARD else None
    finally:
        progress.end_line()
    if shares is None:
        message = words.TOO_FEW.format(count=len(rows), minimum=MIN_CARD)
    elif not shares[0][1]:
        message = words.NO_BUILD_EVIDENCE
    else:
        scores = card.percentages(shares)
        code = card.type_for(scores)
        _save(location / "card.json", {"method": card.METHOD, "type": code, "shares": shares,
                                      "lines": list(card.REFERENCE_LINES), "midturn": _midturn_percentage(rows)})
        return _show_result(location, out, theme=theme)
    folders = [path for path in sessions.roots(home, env) if os.path.isdir(path)]
    err.write(message + "\n" + words.READ_FOLDERS.format(folders=", ".join(
        _path_text(path, home) for path in folders)) + "\n" + words.MORE_FOLDERS + "\n")
    err.flush()
    return 1


def run(args, now, out, err, env, stdin):
    action = args.action
    home = Path(env.get("HOME") or str(Path.home())).absolute()
    agent = args.agent
    theme = _theme(args)
    root = home / ".usagectl-persona"
    location = root / (args.source if action in ("share", "post", "publish", "copy-card") else agent or "local")
    try:
        if action == "notice":
            out.write(_notice(location, sessions.roots(home, env), agent))
            return 0
        if action == "report":
            code, _, result = _card_result(location)
            _write(args.html, report.html(code, result["shares"], method=result["method"], theme=theme))
            out.write(words.HTML_SAVED.format(path=args.html) + "\n")
            return 0
        _remove_legacy_runs(root)
        if action == "share":
            return _share(location, stdin, out, err)
        if action == "post":
            return _post(location, args, out, theme=theme)
        if action == "copy-card":
            code, _, _ = _card_result(location)
            social.local_card(code, out, theme=theme)
            return 0
        if action == "publish":
            if not (args.name or args.location or args.preview or args.confirm) and stdin.isatty():
                code, _, _ = _card_result(location)
                who = _who(stdin, err, words.PUBLISH_RESULT_QUESTION.format(name=card.TYPES[code][0], code=code))
                if who is None:
                    out.write(words.PUBLISH_DECLINED + "\n")
                    return 0
                args.name, args.location = who
            _publish_card(location, args, out, err, stdin)
            return 0
        if action == "unpublish":
            return _unpublish(home, args.publication_id, out)
        with _run_lock(location):
            if action == "finish":
                return _show_result(location, out, theme=theme)
            status = _collect(location, home, env, now, out, err, theme=theme)
        return _terminal_followup(location, out, err, stdin, theme=theme) if status == 0 and not agent and stdin.isatty() else status
    except (OSError, KeyError, TypeError, json.JSONDecodeError):
        err.write(words.LOCAL_DATA_ERROR + "\n")
        return 1
    except ValueError as error:
        err.write(str(error) + "\n")
        return 1
    except subprocess.CalledProcessError:
        err.write(words.EDITOR_ERROR + "\n")
        return 1
