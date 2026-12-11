"""Extract recorded session links without using message meaning or timing alone."""

import json
import os
import re
import shlex


LAUNCH_HEADER = re.compile(r"(?im)^Your (?:task ID|[\w-]+ session ID)\s*(?:is)?\s*:\s*([^\s]+)")
LAUNCH_RECEIPT = re.compile(r"(?im)^\s*(?:task|dispatch|(?:agent )?session)(?: id)?\s*:\s*([^\s]+)\s*$")
DISPATCH_ARGUMENT = re.compile(r"(?i)\B--dispatch-id\s+([a-z0-9_:-]{4,128})\b")
TASK_ID = re.compile(r"(?im)^(?:Your )?(?:task|dispatch)[ _-]ID[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
PARENT_TASK_ID = re.compile(
    r"(?im)^(?:Your )?(?:parent|coordinator)(?:['’]s)?[ _-](?:task|dispatch)(?:[ _-]ID)?"
    r"[ \t]*(?:is[ \t]*)?[:=][ \t]*(\S+)")
WORKSPACE = re.compile(r'''(?m)(?:^|[ \t])workspace=(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\r\n]+?))'''
                       r"(?=[ \t]+(?:[\w-]+=|\|)|[ \t]*\r?$)")
IDENTIFIER = re.compile(r"[a-z0-9_:-]{4,128}", re.IGNORECASE)
RECEIPT_ID = re.compile(r"(?<![a-z0-9_:-])[a-z0-9_:-]{10,128}(?![a-z0-9_:-])", re.IGNORECASE)
LAUNCH = re.compile(r"(?:^|[-_])(?:spawn|launch|start)(?:$|[-_])")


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


def prompt_task_links(text):
    header, separator, _ = text.partition("=== TASK ===")
    own = {value for match in TASK_ID.finditer(header) if (value := identifier(match[1]))}
    parents = {value for match in PARENT_TASK_ID.finditer(header) if (value := identifier(match[1]))}
    if separator and own:
        own.update(match[1].lower() for match in DISPATCH_ARGUMENT.finditer(header))
    return own, parents


def receipt_workspaces(text):
    if not isinstance(text, str):
        return set()
    paths = set()
    for match in WORKSPACE.finditer(text):
        selector, delimiter, cwd = next(value for value in match.groups() if value is not None).partition("::")
        if selector and delimiter and os.path.isabs(cwd):
            paths.add(cwd)
    return paths


def _arguments(arguments):
    if isinstance(arguments, str):
        try:
            return json.loads(arguments)
        except (ValueError, RecursionError):
            return {}
    return arguments


def _command_parts(arguments):
    args = _arguments(arguments)
    command = args.get("command") or args.get("cmd") if isinstance(args, dict) else None
    if isinstance(command, str):
        try:
            return shlex.split(command)
        except ValueError:
            pass
    if isinstance(command, list) and all(isinstance(part, str) for part in command):
        if len(command) == 3 and os.path.basename(command[0]) in ("sh", "bash", "zsh") and command[1] in ("-c", "-lc"):
            return _command_parts({"cmd": command[2]})
        return command
    return []


def _launch_command(command, unwrap=True):
    if isinstance(command, str):
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
    elif isinstance(command, list) and all(isinstance(part, str) for part in command):
        lexer = iter(command)
    else:
        return False

    def is_launch(parts):
        index = 0
        while index < len(parts) and (parts[index] in {"env", "command", "exec", "then", "do"}
                                      or re.match(r"^[A-Za-z_]\w*=", parts[index])):
            index += 1
        parts = parts[index:]
        if not parts:
            return False
        executable = os.path.basename(parts[0])
        if unwrap and executable in {"sh", "bash", "zsh"} and len(parts) == 3 and parts[1] in {"-c", "-lc"}:
            return _launch_command(parts[2], False)
        return executable not in {"cat", "echo", "git", "grep", "printf", "rg", "sed"} and any(
            LAUNCH.search(part) for part in parts[:3] if not re.search(r"\s", part))

    parts = []
    try:
        for token in lexer:
            if not token.strip(";&|\n"):
                if is_launch(parts):
                    return True
                if any(part.startswith("<<") for part in parts):
                    return False
                parts = []
            else:
                parts.append(token)
    except ValueError:
        return False
    return is_launch(parts)


def watched_call(name, arguments, cwd):
    if not isinstance(name, str):
        return None
    if LAUNCH.search(name):
        return "launch", None
    if name not in ("Bash", "exec_command", "shell", "local_shell_call", "terminal"):
        return None
    args = _arguments(arguments)
    if isinstance(args, dict) and isinstance(args.get("workdir"), str):
        cwd = args["workdir"]
    command = (args.get("command") or args.get("cmd")) if isinstance(args, dict) else None
    if _launch_command(command):
        return "launch", None
    parts = _command_parts(args)
    if not parts:
        return None
    if os.path.basename(parts[0]) != "git" or not isinstance(cwd, str) or not os.path.isabs(cwd):
        return None
    if any(re.search(r"[;&|<>$`\n]", part) for part in parts):
        return None
    if parts[1:3] == ["worktree", "add"]:
        rest = parts[3:]
        if len(rest) >= 3 and rest[0] in ("-b", "-B"):
            rest = rest[2:]
        if rest and all(not part.startswith("-") for part in rest) and len(rest) <= 2:
            return "worktree", os.path.normpath(os.path.join(cwd, rest[0]))
    if (parts[1:3] in (["switch", "-c"], ["checkout", "-b"]) and 4 <= len(parts) <= 5
            or len(parts) == 3 and parts[1] == "branch"):
        branch = parts[3] if len(parts) >= 4 else parts[2]
        if not branch.startswith("-"):
            return "branch", (os.path.normpath(cwd), branch)
    return None


def launch_result(result):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return {value for match in LAUNCH_RECEIPT.finditer(result) if (value := identifier(match[1]))}
    if not isinstance(result, dict) or result.get("ok") is False:
        return set()
    refs = set()
    for obj in (result, result.get("result")):
        if isinstance(obj, dict):
            for key in ("childSessionId", "child_session_id", "sessionId", "session_id", "threadId", "thread_id",
                        "agentSessionId", "agent_session_id", "agent_id", "taskId", "task_id", "dispatchId", "dispatch_id"):
                if value := identifier(obj.get(key)):
                    refs.add(value)
    return refs


def receipt_ids(text):
    if not isinstance(text, str):
        return set()
    return {token.lower() for token in RECEIPT_ID.findall(text[:65536])
            if any(char.isdigit() for char in token) and any(char in "_:-" for char in token)}
