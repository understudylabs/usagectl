"""Extract recorded session links without using message meaning or timing alone."""

import json
import os
import re
import shlex
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone

from .traces import sqlite_uri


LAUNCH_HEADER = re.compile(r"(?im)^Your (?:task ID|[\w-]+ session ID)\s*(?:is)?\s*:\s*([^\s]+)")
LAUNCH_RECEIPT = re.compile(r"(?im)^[ \t]*(?:task|dispatch|(?:agent )?session) id:[ \t]*(\S+)[ \t]*\r?$")
DISPATCH_ARGUMENT = re.compile(r"(?i)\B--dispatch-id\s+([a-z0-9_:-]{4,128})\b")
TASK_ID = re.compile(r"(?im)^(?:Your )?(?:task|dispatch)[ _-]ID[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
PARENT_TASK_ID = re.compile(
    r"(?im)^(?:Your )?(?:parent|coordinator)(?:['’]s)?[ _-](?:task|dispatch)(?:[ _-]ID)?"
    r"[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
PARENT_SESSION_ID = re.compile(
    r"(?im)^(?:Your )?(?:parent|coordinator)(?:['’]s)?[ _-](?:(codex|claude(?:[ _-]code)?)[ _-])?session[ _-]ID"
    r"[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
SESSION_NAMESPACE = re.compile(r"(?i)^(codex|claude(?:_code)?)_session_id:(.+)$")
WORKSPACE = re.compile(r'''Started[ \t]+workspace=(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\r\n]+?))'''
                       r"(?:[ \t]+status=ready)?")
FIELD = re.compile(r'([\w.]+)=("(?:\\.|[^"\\])*"|[^\s"=]+)')
FULL_LAUNCH = re.compile(r"Worker (\S+) \[ready\] for (\S+)")
IDENTIFIER = re.compile(r"[a-z0-9_:-]{4,128}", re.IGNORECASE)
LAUNCH_TOOLS = {"spawn_agent", "launch_agent", "start_agent"}
SHELL_TOOLS = {"Bash", "exec_command", "shell", "local_shell_call", "terminal"}
LAUNCH_COMMANDS = {("agent", "launch"), ("agent", "session-start"),
                   ("orca", "orchestration", "worker-start"), ("orca", "orchestration", "dispatch")}
VARIABLE_EXECUTABLE = re.compile(r'\$(?:[A-Za-z_]\w*|\{[A-Za-z_]\w*(?::-[\w./-]+)?\})(?:/[\w./-]+)?')
LINE_COUNT = re.compile(r"(?:-\d+|-n[+-]?\d+|--lines=[+-]?\d+)")
SED_PRINT = re.compile(r"(?:(?:\d+|\$)(?:,(?:\d+|\$))?|/[^/\\\r\n]+/)?p")
EXECUTABLE_VARIABLE = object()
SHELL_TOKEN = re.compile(r'''(?<![^\s;&|])\#[^\n]*|2>&1|2>/dev/null|(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s;&|<>`'"\\])+|'''
                         r'''[;&|<>]+|\n|[^ \t\r]''')
SHELL_FRAGMENT = re.compile(r'''('[^']*')|("(?:\\.|[^"\\])*")|(\\.)|([^'"\\]+)''')
SHELL_SUBSTITUTION = re.compile(r"\\.|\$\(|`")
FILTER_EXPANSION = re.compile(r"[\{\}*?\[\]~$]")
EXIT = re.compile(r"(?m)^Process exited with code (-?\d+)[ \t]*\r?$")
OUTPUT = re.compile(r"(?m)^(?:Final output|Output):[ \t]*\r?\n")
SHELL_HEADER = re.compile(r"(?m)^(?:(?:Chunk ID|Wall time|Original token count):[^\r\n]*\r?\n|"
                          r"Process exited with code 0[ \t]*\r?\n|[ \t]*\r?\n)+$")
FAILED_STATUS = {"failed", "error", "cancelled", "canceled", "interrupted", "timed_out"}
FAILED_OUTPUT = re.compile(r"(?i)\b(?:error|failed|failure|cancelled|canceled|interrupted|timed out|could not|unable to)\b")
RECEIPT_FIELD = re.compile(r"\b(?:dispatchId|taskId|state|workspace|terminal)=")


def identifier(value):
    return value.lower() if isinstance(value, str) and IDENTIFIER.fullmatch(value) else None


def launch_aliases(text):
    header, separator, _ = text.partition("=== TASK ===")
    if separator:
        values = {value for match in LAUNCH_HEADER.finditer(header) if (value := identifier(match[1]))}
        if values:
            values.update(match[1].lower() for match in DISPATCH_ARGUMENT.finditer(header))
        return values
    return set()


def _parent_session(match, harness):
    qualifier, value = match.groups()
    if qualifier and ("codex" if qualifier.lower() == "codex" else "claude_code") != harness:
        return None
    if namespace := SESSION_NAMESPACE.fullmatch(value):
        if ("codex" if namespace[1].lower() == "codex" else "claude_code") != harness:
            return None
        value = namespace[2]
    return identifier(value)


def prompt_links(text, harness):
    header, separator, _ = text.partition("=== TASK ===")
    own = {value for match in TASK_ID.finditer(header) if (value := identifier(match[1]))}
    parents = {value for match in PARENT_TASK_ID.finditer(header) if (value := identifier(match[1]))}
    if separator and own:
        own.update(match[1].lower() for match in DISPATCH_ARGUMENT.finditer(header))
    sessions = {value for match in PARENT_SESSION_ID.finditer(header) if (value := _parent_session(match, harness))}
    return own, parents, sessions


def _dispatch_stamp(value):
    if isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        try:
            stamp = datetime.fromisoformat(value)
            return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _in_dispatch_span(stamps, parent, child):
    start, end = parent["start"], parent["end"]
    if start is None:
        return False
    return any(start <= stamp <= end if stamp is not None else
               child["start"] is None or start <= child["start"] for stamp in stamps)


def orca_dispatch_parents(home, records):
    root = home / "Library" / "Application Support" / "orca"
    try:
        with closing(sqlite3.connect(sqlite_uri(str(root / "orchestration.db")), uri=True, timeout=0.1)) as db:
            columns = {column[1] for column in db.execute("PRAGMA table_info(dispatch_contexts)")}
            stamp_column = "dispatched_at" if "dispatched_at" in columns else "NULL"
            dispatches = db.execute(f"""
                SELECT DISTINCT assignee_orca_session_id, creator_orca_session_id, {stamp_column}
                FROM dispatch_contexts
                WHERE assignee_orca_session_id IS NOT NULL AND creator_orca_session_id IS NOT NULL
                      AND assignee_orca_session_id <> creator_orca_session_id
            """).fetchall()
        if not dispatches:
            return {}
        with closing(sqlite3.connect(sqlite_uri(str(root / "agent-session-domain.db")), uri=True, timeout=0.1)) as db:
            handles = db.execute("""
                SELECT r.session_id, json_extract(h.value, '$.handle.provider'),
                       json_extract(h.value, '$.handle.nativeId'), json_extract(h.value, '$.handle.threadId'),
                       json_extract(h.value, '$.handle.sessionId')
                FROM agent_session_records r
                JOIN json_each(CASE WHEN json_valid(r.record_json) THEN r.record_json END, '$.providerHandleChain') h
                  ON h.type = 'object'
            """).fetchall()
    except (OSError, sqlite3.Error):
        return {}

    providers = {"codex": "codex", "claude": "claude_code", "claude_code": "claude_code"}
    sessions, owners, creators = defaultdict(set), defaultdict(set), defaultdict(lambda: defaultdict(set))
    for owner, provider, *native_ids in handles:
        harness = providers.get(provider)
        if not harness:
            continue
        for identifier in native_ids:
            key = harness, identifier
            if isinstance(identifier, str) and key in records:
                sessions[owner].add(key)
                owners[key].add(owner)
    for assignee, creator, stamp in dispatches:
        if isinstance(assignee, str) and isinstance(creator, str):
            creators[assignee][creator].add(_dispatch_stamp(stamp))
    parents = {}
    for child, child_owners in owners.items():
        if len(child_owners) != 1:
            continue
        owner, = child_owners
        if len(creators[owner]) != 1:
            continue
        (creator, stamps), = creators[owner].items()
        if len(sessions[creator]) == 1:
            parent, = sessions[creator]
            if len(owners[parent]) == 1 and _in_dispatch_span(stamps, records[parent], records[child]):
                parents[child] = parent
    return parents


def _workspace(value):
    if isinstance(value, str):
        selector, delimiter, cwd = value.partition("::")
        if selector and delimiter and os.path.isabs(cwd) and not re.search(r"[\x00-\x1f]", cwd):
            return cwd
    return None


def _arguments(arguments):
    if isinstance(arguments, str):
        try:
            return json.loads(arguments)
        except (ValueError, RecursionError):
            return {}
    return arguments


def _output_filter(parts):
    if not parts:
        return False
    name, *args = parts
    if name in {"head", "tail"}:
        return (not args or (len(args) == 1 and LINE_COUNT.fullmatch(args[0]))
                or (len(args) == 2 and args[0] in {"-n", "--lines"} and re.fullmatch(r"[+-]?\d+", args[1])))
    if name == "grep":
        while args and args[0] in {"-E", "-F", "-i", "-v", "-x", "-e", "--"}:
            if args.pop(0) in {"-e", "--"}:
                return len(args) == 1
        return len(args) == 1 and not args[0].startswith("-") and args[0] != ""
    if name == "sed":
        return len(args) == 2 and args[0] == "-n" and SED_PRINT.fullmatch(args[1])
    return name == "cat" and args in ([], ["-"])


def _launch_command(command):
    filters = []
    if isinstance(command, str):
        launch, parts, redirected = [], [], False
        try:
            for token in SHELL_TOKEN.findall(command.strip()):
                if token.startswith("#"):
                    continue
                if token == "|" and parts:
                    if not launch:
                        launch = parts
                    else:
                        filters.append(parts)
                    parts = []
                    redirected = False
                elif token in {"2>&1", "2>/dev/null"} and parts and not launch and not redirected:
                    redirected = True
                elif redirected or token[0] in ";&|<>`\n" or any(
                        symbol[0] in ("$(", "`")
                        for fragment in SHELL_FRAGMENT.finditer(token) if not (fragment[1] or fragment[3])
                        for symbol in SHELL_SUBSTITUTION.finditer(fragment[0])):
                    return None
                else:
                    if launch and any(FILTER_EXPANSION.search(fragment[0]) for fragment in SHELL_FRAGMENT.finditer(token)
                                      if not (fragment[1] or fragment[3]) and
                                      (not fragment[2] or "$" in fragment[0])):
                        return None
                    variable = token[1:-1] if token.startswith('"') and token.endswith('"') else token
                    parts.extend([EXECUTABLE_VARIABLE] if not launch and VARIABLE_EXECUTABLE.fullmatch(variable)
                                 else shlex.split(token))
        except ValueError:
            return None
        if launch:
            filters.append(parts)
            parts = launch
            if not all(_output_filter(stage) for stage in filters):
                return None
    elif isinstance(command, list) and all(isinstance(part, str) for part in command):
        parts = command
    else:
        return None
    index = 0
    while index < len(parts) and isinstance(parts[index], str) and (
            parts[index] in {"env", "command", "exec"} or re.match(r"^[A-Za-z_]\w*=", parts[index])):
        index += 1
    if index == len(parts):
        return None
    if parts[index] is EXECUTABLE_VARIABLE:
        if any(parts[index + 1:index + len(prefix)] == list(prefix[1:]) for prefix in LAUNCH_COMMANDS):
            return "filtered shell"
        return None
    parts = [os.path.basename(parts[index]), *parts[index + 1:]]
    if any(tuple(parts[:len(prefix)]) == prefix for prefix in LAUNCH_COMMANDS):
        return "filtered shell" if filters else "shell"
    return None


def watched_call(name, arguments):
    if isinstance(name, str) and name in LAUNCH_TOOLS:
        return "native"
    if not isinstance(name, str) or name not in SHELL_TOOLS:
        return None
    args = _arguments(arguments)
    command = (args.get("command") or args.get("cmd")) if isinstance(args, dict) else None
    return _launch_command(command)


def successful(result):
    return not isinstance(result, dict) or not (
        result.get("ok") is False or result.get("success") is False or result.get("is_error")
        or result.get("interrupted") or result.get("error")
        or str(result.get("status", "")).lower() in FAILED_STATUS
        or result.get("state", "ready") not in ("ready", "started", "success", "completed", "ok")
        or any(result.get(key, 0) not in (0, "0") for key in ("exit_code", "exitCode", "returncode")))


def shell_output(result):
    if isinstance(result, dict):
        return result.get("stdout") if successful(result) and any(
            key in result for key in ("exit_code", "exitCode", "returncode")) else None
    if not isinstance(result, str):
        return None
    header = OUTPUT.search(result)
    if header:
        prelude = result[:header.start()]
        if SHELL_HEADER.fullmatch(prelude) and EXIT.findall(prelude) == ["0"]:
            return result[header.end():]
    return None


def _complete_receipt(fields):
    refs = {value for key in ("dispatchId", "dispatch_id", "taskId", "task_id")
            if (value := identifier(fields.get(key)))}
    cwd = _workspace(fields.get("workspace"))
    terminal = any(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", value)
                   for key in ("terminal", "terminalId", "terminal_id") if (value := fields.get(key)))
    if refs and (cwd or terminal) and successful(fields) and fields.get("state") in ("ready", "started"):
        return refs, {cwd} if cwd else set()
    return set(), set()


def shell_receipts(output):
    if not isinstance(output, str):
        return []
    text = output.strip()
    if text.startswith("{"):
        return [launch_result(text, complete=True)]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    receipts, cursor = [], 0
    while cursor < len(lines) and not lines[cursor].startswith(("dispatchId=", "taskId=", "Linked to item ")):
        if FAILED_OUTPUT.search(lines[cursor]) or RECEIPT_FIELD.search(lines[cursor]):
            return []
        cursor += 1
    while cursor < len(lines):
        if re.match(r"^Linked to item \d+ ", lines[cursor]):
            cursor += 1
        if cursor == len(lines):
            return []
        refs, workspaces = _text_receipt(lines[cursor], complete=True)
        if not refs:
            return []
        receipts.append((refs, workspaces))
        cursor += 1
        if cursor < len(lines) and lines[cursor].startswith("Next:"):
            cursor += 1
    return receipts


def _text_receipt(text, complete):
    lines = text.strip().splitlines()
    if not lines:
        return set(), set()
    if len(lines) > 1 and re.match(r"^Linked to item \d+ ", lines[0]):
        lines = lines[1:]
    head = lines[0]
    if not complete and (match := FULL_LAUNCH.fullmatch(head)):
        return {value for entry in match.groups() if (value := identifier(entry))}, set()
    if head.startswith(("dispatchId=", "taskId=") if complete else "dispatchId="):
        fields = {}
        cursor = 0
        for match in FIELD.finditer(head):
            if (fields and not head[cursor:match.start()].isspace()) or match[1] in fields:
                return set(), set()
            try:
                fields[match[1]] = json.loads(match[2]) if match[2].startswith('"') else match[2]
            except ValueError:
                return set(), set()
            cursor = match.end()
        if head[cursor:].strip():
            return set(), set()
        if complete:
            if any(line.strip() and not line.startswith("Next:") for line in lines[1:]):
                return set(), set()
            return _complete_receipt(fields)
        dispatch, task = identifier(fields.get("dispatchId")), identifier(fields.get("taskId"))
        if dispatch and task and successful(fields) and fields.get("state") == "ready":
            cwd = _workspace(fields.get("workspace"))
            return {dispatch, task}, {cwd} if cwd else set()
    elif not complete and (match := WORKSPACE.fullmatch(text.strip())):
        cwd = _workspace(next(value for value in match.groups() if value is not None))
        return set(), {cwd} if cwd else set()
    if complete:
        return set(), set()
    matches = [LAUNCH_RECEIPT.fullmatch(line) for line in lines]
    refs = {value for match in matches if match and (value := identifier(match[1]))} if all(matches) else set()
    return refs, set()


def launch_result(result, *, complete=False):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return _text_receipt(result, complete)
    if not isinstance(result, dict) or not successful(result):
        return set(), set()
    refs, workspaces = set(), set()
    for obj in (result, result.get("result")):
        if isinstance(obj, dict) and successful(obj):
            if complete:
                complete_refs, complete_workspaces = _complete_receipt(obj)
                refs.update(complete_refs)
                workspaces.update(complete_workspaces)
                continue
            for key in ("childSessionId", "child_session_id", "sessionId", "session_id", "threadId", "thread_id",
                        "agentSessionId", "agent_session_id", "agent_id", "taskId", "task_id", "dispatchId", "dispatch_id"):
                if value := identifier(obj.get(key)):
                    refs.add(value)
            if refs and (cwd := _workspace(obj.get("workspace"))):
                workspaces.add(cwd)
    return refs, workspaces
