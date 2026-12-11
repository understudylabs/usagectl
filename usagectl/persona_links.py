"""Extract recorded session links without using message meaning or timing alone."""

import json
import os
import re
import shlex


LAUNCH_HEADER = re.compile(r"(?im)^Your (?:task ID|[\w-]+ session ID)\s*(?:is)?\s*:\s*([^\s]+)")
LAUNCH_RECEIPT = re.compile(r"(?im)^[ \t]*(?:task|dispatch|(?:agent )?session) id:[ \t]*(\S+)[ \t]*\r?$")
DISPATCH_ARGUMENT = re.compile(r"(?i)\B--dispatch-id\s+([a-z0-9_:-]{4,128})\b")
TASK_ID = re.compile(r"(?im)^(?:Your )?(?:task|dispatch)[ _-]ID[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
PARENT_TASK_ID = re.compile(
    r"(?im)^(?:Your )?(?:parent|coordinator)(?:['’]s)?[ _-](?:task|dispatch)(?:[ _-]ID)?"
    r"[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
PARENT_SESSION_ID = re.compile(
    r"(?im)^(?:Your )?(?:parent|coordinator)(?:['’]s)?[ _-]session[ _-]ID"
    r"[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
WORKSPACE = re.compile(r'''Started[ \t]+workspace=(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\r\n]+?))'''
                       r"(?:[ \t]+status=ready)?")
FIELD = re.compile(r'([\w.]+)=("(?:\\.|[^"\\])*"|[^\s"=]+)')
FULL_LAUNCH = re.compile(r"Worker (\S+) \[ready\] for (\S+)")
IDENTIFIER = re.compile(r"[a-z0-9_:-]{4,128}", re.IGNORECASE)
LAUNCH_TOOLS = {"spawn_agent", "launch_agent", "start_agent"}
SHELL_TOOLS = {"Bash", "exec_command", "shell", "local_shell_call", "terminal"}
LAUNCH_COMMANDS = {("agent", "launch"), ("agent", "session-start"),
                   ("orca", "orchestration", "worker-start"), ("orca", "orchestration", "dispatch")}
SHELL_TOKEN = re.compile(r'''2>&1|2>/dev/null|(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s;&|<>`'"\\])+|'''
                         r'''[;&|<>]+|\n|[^ \t\r]''')
SHELL_FRAGMENT = re.compile(r'''('[^']*')|("(?:\\.|[^"\\])*")|(\\.)|([^'"\\]+)''')
SHELL_SUBSTITUTION = re.compile(r"\\.|\$\(|`")
EXIT = re.compile(r"(?m)^Process exited with code (-?\d+)[ \t]*\r?$")
OUTPUT = re.compile(r"(?m)^(?:Final output|Output):[ \t]*\r?\n")
SHELL_HEADER = re.compile(r"(?m)^(?:(?:Chunk ID|Wall time|Original token count):[^\r\n]*\r?\n|"
                          r"Process exited with code 0[ \t]*\r?\n|[ \t]*\r?\n)+$")
FAILED_STATUS = {"failed", "error", "cancelled", "canceled", "interrupted", "timed_out"}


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


def prompt_links(text):
    header, separator, _ = text.partition("=== TASK ===")
    own = {value for match in TASK_ID.finditer(header) if (value := identifier(match[1]))}
    parents = {value for match in PARENT_TASK_ID.finditer(header) if (value := identifier(match[1]))}
    if separator and own:
        own.update(match[1].lower() for match in DISPATCH_ARGUMENT.finditer(header))
    sessions = {value for match in PARENT_SESSION_ID.finditer(header) if (value := identifier(match[1]))}
    return own, parents, sessions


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


def _launch_command(command, unwrap=True):
    if isinstance(command, str):
        groups, parts, redirected = [], [], False
        try:
            for token in SHELL_TOKEN.findall(command):
                if token in {";", "&&", "\n"}:
                    if parts:
                        groups.append(parts)
                        parts = []
                    redirected = False
                elif token in {"2>&1", "2>/dev/null"} and parts and not redirected:
                    redirected = True
                elif redirected:
                    return False
                elif token[0] in ";&|<>`" or any(
                        symbol[0] in ("$(", "`")
                        for fragment in SHELL_FRAGMENT.finditer(token) if not (fragment[1] or fragment[3])
                        for symbol in SHELL_SUBSTITUTION.finditer(fragment[0])):
                    return False
                else:
                    parts.extend(shlex.split(token))
        except ValueError:
            return False
        if not parts and groups:
            parts = groups.pop()
        if any(group[:1] != ["cd"] and group not in (["set", "-e"], ["set", "-euo", "pipefail"])
               for group in groups):
            return False
    elif isinstance(command, list) and all(isinstance(part, str) for part in command):
        parts = command
    else:
        return False
    index = 0
    while index < len(parts) and (parts[index] in {"env", "command", "exec"}
                                  or re.match(r"^[A-Za-z_]\w*=", parts[index])):
        index += 1
    if index == len(parts):
        return False
    parts = [os.path.basename(parts[index]), *parts[index + 1:]]
    if unwrap and parts[0] in {"sh", "bash", "zsh"} and len(parts) == 3 and parts[1] in {"-c", "-lc", "-cl"}:
        return _launch_command(parts[2], False)
    return any(tuple(parts[:len(prefix)]) == prefix for prefix in LAUNCH_COMMANDS)


def watched_call(name, arguments):
    if isinstance(name, str) and name in LAUNCH_TOOLS:
        return "native"
    if not isinstance(name, str) or name not in SHELL_TOOLS:
        return None
    args = _arguments(arguments)
    command = (args.get("command") or args.get("cmd")) if isinstance(args, dict) else None
    return "shell" if _launch_command(command) else None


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


def _text_receipt(text):
    lines = text.strip().splitlines()
    if not lines:
        return set(), set()
    head = lines[1] if len(lines) > 1 and re.match(r"^Linked to item \d+ ", lines[0]) else lines[0]
    if match := FULL_LAUNCH.fullmatch(head):
        return {value for entry in match.groups() if (value := identifier(entry))}, set()
    if head.startswith("dispatchId="):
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
        dispatch, task = identifier(fields.get("dispatchId")), identifier(fields.get("taskId"))
        if not head[cursor:].strip() and dispatch and task and successful(fields) and fields.get("state") == "ready":
            cwd = _workspace(fields.get("workspace"))
            return {dispatch, task}, {cwd} if cwd else set()
    elif match := WORKSPACE.fullmatch(text.strip()):
        cwd = _workspace(next(value for value in match.groups() if value is not None))
        return set(), {cwd} if cwd else set()
    matches = [LAUNCH_RECEIPT.fullmatch(line) for line in lines]
    refs = {value for match in matches if match and (value := identifier(match[1]))} if all(matches) else set()
    return refs, set()


def launch_result(result):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return _text_receipt(result)
    if not isinstance(result, dict) or not successful(result):
        return set(), set()
    refs, workspaces = set(), set()
    for obj in (result, result.get("result")):
        if isinstance(obj, dict) and successful(obj):
            for key in ("childSessionId", "child_session_id", "sessionId", "session_id", "threadId", "thread_id",
                        "agentSessionId", "agent_session_id", "agent_id", "taskId", "task_id", "dispatchId", "dispatch_id"):
                if value := identifier(obj.get(key)):
                    refs.add(value)
            if refs and (cwd := _workspace(obj.get("workspace"))):
                workspaces.add(cwd)
    return refs, workspaces
