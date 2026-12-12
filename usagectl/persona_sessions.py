"""Private typed-session detection and activity scoring for Persona only."""

import hashlib
import json
import os
import re
import shlex
import sys
from collections import Counter, deque
from pathlib import Path

from . import persona_cache, persona_copy as words, persona_links as links
from .attribution import ACTIVE_GAP_S, Origins, tilde
from .harnesses import claude_code, codex
from .traces import Call, parse_ts

HISTORY_DAYS = 90
TEMPLATE_REPEATS = 5
MAX_ROW = 1024 * 1024
CLAUDE_BOOKKEEPING = (b'{"type":"file-history-snapshot",', b'{"type":"queue-operation",')
CLAUDE_RELEVANT = re.compile(rb'"(?:user|assistant|attachment|cwd|entrypoint|sessionId|isNonInteractive|source|'
                             rb'parentSessionId|parent_session_id|parent_thread_id)"|\\u')
QUEUED_IDS = ("source_uuid", "delivery_id")
TOOLS = {
    "edit": {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "edit_file", "create_file"},
    "read": {"Read", "Grep", "Glob", "LS", "read_file", "list_dir", "grep_files", "view_image"},
    "shell": {"Bash", "exec", "exec_command", "shell", "local_shell_call", "terminal"},
    "search": {"WebSearch", "WebFetch", "web_search", "web_fetch"},
    "plan": {"TodoWrite", "update_plan", "EnterPlanMode", "ExitPlanMode"},
}
FILE_TYPES = {
    "docs": {".md", ".mdx", ".txt", ".rst", ".adoc"},
    "code": {".py", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".rb", ".go", ".rs", ".java", ".kt",
             ".swift", ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".hh", ".m", ".mm", ".cs", ".php",
             ".dart", ".scala", ".ex", ".exs", ".erl", ".hs", ".clj", ".lua", ".r", ".jl", ".zig",
             ".pl", ".sh", ".ps1", ".bash", ".zsh", ".gradle"},
    "ui": {".tsx", ".jsx", ".html", ".css", ".scss", ".sass", ".less", ".vue", ".svelte", ".astro", ".svg"},
    "infra": {".tf", ".yaml", ".yml", ".toml", ".nix", ".hcl", ".ini", ".cfg", ".conf"},
    "data": {".sql", ".csv", ".json", ".jsonl", ".ipynb", ".parquet", ".proto", ".graphql", ".gql", ".xml"},
}
LOCK_FILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "bun.lockb", "packages.lock.json",
              ".terraform.lock.hcl", "conda-lock.yml", "conda-lock.yaml"}
TEMP_PATH = re.compile(r"^/(?:tmp|(?:private/)?var/(?:folders|tmp)|private/tmp)/|"
                       r"^[a-z]:/(?:temp/|windows/temp/|.*?/(?:appdata/local|local settings)/temp/)")
PATCH_PATH = re.compile(r"^\*\*\* (?:Add|Update|Delete|Move to)(?: File)?: (.+)$", re.MULTILINE)
JS_STRING_BODIES = [(quote, rf"{quote}(?:[^{quote}\\]|\\[\s\S])*") for quote in ('"', "'", "`")]
JS_STRING = "|".join(body + quote for quote, body in JS_STRING_BODIES)
JS_TOKEN = "|".join(body + rf"(?:{quote}|\\?\Z)" for quote, body in JS_STRING_BODIES)
EXEC_ARGUMENT = re.compile(
    r'''\btools\.(?:(apply_patch)\s*\(\s*|(exec_command)\s*\(\s*\{\s*["']?(?:cmd|command)["']?\s*:\s*)'''
    rf"({JS_STRING})(?=\s*[,\)}}])|{JS_TOKEN}|//[^\n]*|/\*[\s\S]*?(?:\*/|\Z)"
)
SHELL_ESCAPES = str.maketrans("", "", "\\\"'")
CODEX_TOOL_EVENTS = {"McpToolCall": "other", "DynamicToolCall": "other", "CollabToolCall": "other",
                     "ImageView": "read", "WebSearch": "search", "ImageGeneration": "other"}
COMMANDS = {
    "test": r"\b(?:pytest|vitest|jest|unittest|(?:npm|pnpm|yarn|go|cargo) (?:run )?test)\b",
    "infra": r"\b(?:docker|terraform|kubectl|helm|pulumi)\b",
    "data": r"\b(?:psql|sqlite3|duckdb|mysql)\b",
}
INJECTED = re.compile(r"<(system[_-]instruction|system-reminder|environment_context|user_instructions|"
                      r"permissions instructions|command-message|command-args|local-command-stdout|"
                      r"local-command-stderr|task-notification)>.*?</\1\s*>", re.DOTALL | re.IGNORECASE)
# Any other <snake_case> or <kebab-case> block: context that apps and orchestrators wrap around what
# the person typed (open browser tabs, attached files, plugin lists, ...). A block whose name says it
# holds a reply (<question_reply>, ...) keeps what the person wrote inside it.
TAGGED = re.compile(r"<([a-z][a-z0-9]*[_-][\w-]*)(?:\s[^>]*)?>(.*?)</\1\s*>", re.DOTALL | re.IGNORECASE)
REPLY_TAG = re.compile(r"(?i)(?:^|[_-])(?:reply|answer)(?:$|[_-])")
INJECTED_PREFIXES = ("# AGENTS.md instructions", "<environment_context", "<user_instructions", "<permissions",
                     "<system-reminder", "<command-name", "<local-command", "<task-notification",
                     "Base directory for this skill", "This session is being continued", "[Image", "Stop hook feedback:")
INJECTED_PREFIXES = tuple(prefix.lower() for prefix in INJECTED_PREFIXES)
MACHINE_FIRST = re.compile(r'(?im)(^\s*(?:\[\s*)?\{\s*"|^name this chat\b|^resolve the merge conflicts reported\b|'
                           r'^\s*(?:─{2,}|-{3,}\s*From:|From: \S+ \([^\n]+\) \()|'
                           r'^\s*TASK[ _-]?ID\s*:|\byou are (?:a|an) (?:automated|dispatched)\b)')
# Notes that tools write into the person's side of a chat at any point: a bracketed label first
# ("[Tool: ..." or "[Your notes changed; ...", unlike a typed "[BUG] ..." tag), a forwarded message that
# starts with its sender, or a message that is one <tag> block from start to end.
MACHINE = re.compile(r"^\s*(?:\[[A-Za-z][^\]\n]{0,120}?[:;]\s|[─—–-]{2,}\s*from:|from: \S"
                     r"|<([a-z]+)>.*</\1>\s*$)", re.IGNORECASE | re.DOTALL)
MACHINE_ENVELOPE = re.compile(r"(?im)^(?:Your (?:coordinator|task ID|[\w-]+ session ID)\s*(?:is)?\s*:|"
                              r"=== TASK ===|<tool[_-](?:result|output)\b|(?:stdout|stderr|tool output):\s*$|"
                              r"<(?:task-notification|command-(?:message|name|args)|local-command-\w+)\b|"
                              r"you are (?:an? )?(?:scheduled|automated)\b)")
INJECTED_ORIGINS = {"system", "tool", "automation", "task-notification", "agent-notification"}
# Codex Desktop puts attached files and response annotations first, then what was typed.
REQUEST = re.compile(r"(?m)^#{1,3} My request:[ \t]*")
INTERRUPT = re.compile(r"^\s*(?:\[Request interrupted|The user rejected|User rejected|The user doesn.t want|"
                       r"<turn_aborted>)", re.IGNORECASE)
REDIRECT_WINDOW = 160
STOP_START = re.compile(r"^\W*(?:"
    r"(?:(?:stop|cancel|abort|halt)\b(?!-)|undo\b)(?!\s+(?:buttons?|words?|controller|condition|(?:password\s+)?messages?|signal|hook|handler|flag|icon|link|state|sign|sequence)\b)|"
    r"(?:hold on|hang on|arr[êe]te[sz]?|stoppe|annule[sz]?)\b(?!-)|"
    r"(?:revert|roll ?back|put (?:it|that|this) back|remets|annule)\b|"
    r"(?:(?:sorry|oops|ah)\W+)?(?:wrong|faux|incorrect|you (?:didn['’]?t|did not|forgot|missed|broke)|it should (?:be(?!\s+possible\b)|have)|that should be|tu n['’]as pas|t['’]as pas)\b|"
    r"(?:(?:sorry|ah|oh|no|nah)\W+)?(?:i meant|i mean|to be clear|i['’]?m talking about|i was talking about|my question was|nah,? i['’]?m|nope,? i['’]?m|je parlais de)\b|"
    r"(?:(?:ok(?:ay)?|no|nah|please|pls|but|still|and|ah)\W+)?(?:don['’]?t|do not|never|ne)\s+(?:do (?!anything\b)|run|touch|change|commit|push|delete|remove|modify|edit|create|add|use|write|deploy|merge|install|rewrite|refactor|start|continue|proceed|implement|fais|touche|modifie|change|lance|pousse|supprime|ajoute|utilise)|"
    r"(?:still not|toujours pas|same (?:error|issue|problem)|m[êe]me (?:erreur|probl[èe]me))\b)", re.IGNORECASE)

REDIRECT_START = re.compile(r"^\W*(?:"
    r"(?:wait|attends?|attendez)\b|"
    r"(?:not yet|pas encore)\b|"
    r"(?:actually\b(?!\s*[,!]?[ \t]*(?:\?|thanks\b))|en fait\b(?!\s*[,!]?[ \t]*(?:\?|merci\b))|rather(?=\s*[,!:—.])|plutôt\b(?!\s+(?:que|bien|bon(?:ne)?|joli(?:e)?)\b))|"
    r"(?:(?:nope|nah)\b(?!\s*[,!:—.]?\s*(?:thanks|it['’]s (?:fine|ok|good)|that['’]s (?:fine|ok|good|it))\b)|(?:no|non)(?!\s*[,!:—.]?\s*(?:(?:no |pas de )?(?:problem|worries|souci|probl[èe]me)|merci|thanks)\b)\s*[,!:—.]\s*(?=\w)))", re.IGNORECASE)

REDIRECT = re.compile(
    r"\b(?:don['’]?t|do not) (?:do (?:that|this|it)|(?:\w+ )?(?:it|that|this) (?:yet|for now|anymore|any more))\b|\bne fais pas [çc]a\b|"
    r"\b(?:that['’]?s not (?:it|right|what|correct|how)|this is not (?:what|right|correct)|that is not (?:what|right|correct)|not what i|c['’]est pas (?:[çc]a|ce que|bon|correct)|ce n['’]est pas (?:[çc]a|ce que|bon|correct)|pas [çc]a\b)|"
    r"\b(?:i (?:already )?(?:said|told you)|i asked (?:you )?(?:to|for)|i meant|you forgot|you missed|you broke|that['’]?s wrong|this is wrong|it['’]?s wrong|should have been|j['’]ai dit|je t['’]ai dit|je voulais dire|tu as oubli[ée]|t['’]as oubli[ée])\b|"
    r"\b(?:undo (?:it|this|that|those|these|the change|your|what)|revert (?:it|this|that|those|these|the change|your)|put (?:it|that|this) back|reviens en arri[èe]re|annule (?:[çc]a|tes|les modifs))\b|"
    r"\b(?:(?:doesn['’]?t|does not|didn['’]?t|did not|still not|still doesn['’]?t) (?:work|working|fixed|fix it)|still (?:broken|failing|fails|the same|getting|seeing|happening|doesn['’]?t|does not|not)|same (?:error|issue|problem)|nothing (?:changed|happens|happened)|no change|(?:[çc]a )?(?:ne )?(?:marche|fonctionne) (?:toujours )?pas|toujours (?:pas|la m[êe]me|cass[ée])|m[êe]me erreur|rien n['’]a chang[ée])\b|"
    r"\b(?:why (?:did|are|would|do) you|what are you doing|who (?:asked|told) you|i didn['’]?t ask|i did not ask|i never (?:asked|said)|pourquoi (?:tu|as-tu|t['’]as|est-ce que tu)|j['’]ai (?:pas|jamais) demand[ée]|je (?:n['’]ai|t['’]ai) (?:pas|jamais) demand[ée])\b|"
    r"\b(?:still (?:happening|showing|the same|there|seeing|getting)|why (?:does|is|['’]s|do) (?:it|this|that) still|(?:in|to|the) wrong (?:place|file|folder|directory|branch|one)|toujours (?:le m[êe]me|l[àa])|au mauvais endroit)\b", re.IGNORECASE)

UNPROMPTED_REFUSALS = (r"no(?:\W+thanks)?", r"non(?:\W+merci)?")
REFUSAL_ACTIONS = (r"use", r"keep", r"leave", r"change", r"skip", r"stop", r"undo", r"utilise", r"garde",
                   r"laisse", r"ignore", r"arr[êe]te", r"annule")
SHORT_ANSWER = re.compile(r"\W*(?:" + "|".join(UNPROMPTED_REFUSALS) + r")\W*", re.IGNORECASE)
REFUSAL = re.compile(r"^\W*(?:no|non)\s*[,!:—.]\s*(?:" + "|".join(REFUSAL_ACTIONS) + r")\b", re.IGNORECASE)


def roots(home, env):
    return [*claude_code.roots(home, env, include_missing=True), *codex.roots(home, env)]


def _rows(path, reader):
    if path.endswith(".zst"):
        if reader is None:
            raise OSError("No zstd reader")
        text = codex.read_zst(path, reader)
        if text is None:
            raise OSError("Unreadable compressed log")
        yield from text.splitlines()
        return
    with open(path, "rb") as stream:
        while True:
            line = stream.readline(MAX_ROW + 1)
            if not line:
                return
            if len(line) <= MAX_ROW:
                yield line
            else:
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_ROW + 1)


def _objects(value):
    return (block for block in value if isinstance(block, dict)) if isinstance(value, list) else ()


def _text(content):
    if isinstance(content, str):
        return content
    return "\n".join(block["text"] for block in _objects(content)
                     if block.get("type") in ("text", "input_text", "output_text") and isinstance(block.get("text"), str))


def _session_rows(path, reader, is_claude=False):
    for line in _rows(path, reader):
        if len(line) > MAX_ROW:
            continue
        if is_claude and line.startswith(CLAUDE_BOOKKEEPING) and not CLAUDE_RELEVANT.search(line):
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            yield row


def _queued_prompt(row):
    if row.get("type") == "attachment" and not row.get("isSidechain"):
        attachment = row.get("attachment")
        if (isinstance(attachment, dict) and attachment.get("type") == "queued_command"
                and attachment.get("commandMode") == "prompt" and _text(attachment.get("prompt")).strip()):
            return attachment
    return None


def _message_ids(record, keys):
    return {value for key in keys if isinstance(value := record.get(key), str) and value}


def _queued_prompt_ids(path, reader):
    return {identifier for row in _session_rows(path, reader, True) if (attachment := _queued_prompt(row))
            for identifier in _message_ids(attachment, QUEUED_IDS)}


def _file_type(path):
    normalized = path.lower().replace("\\", "/")
    if TEMP_PATH.match(normalized):
        return None
    filename = normalized.rsplit("/", 1)[-1]
    if filename in LOCK_FILES or filename.endswith((".lock", ".lockfile")):
        return "other"
    if filename in ("readme", "license", "changelog"):
        return "docs"
    if filename in ("dockerfile", "makefile", ".env") or filename.startswith(".env."):
        return "infra"
    suffix = filename if filename in (".bash", ".zsh") else os.path.splitext(filename)[1]
    return next((kind for kind, suffixes in FILE_TYPES.items() if suffix in suffixes), "other")


def _git_commit(parts, unwrap=True):
    if not parts:
        return False
    if os.path.basename(parts[0]) in ("bash", "zsh", "sh"):
        return unwrap and len(parts) > 2 and parts[1] in ("-c", "-lc", "-cl") and _has_commit(parts[2], False)
    if os.path.basename(parts[0]) != "git":
        return False
    index = 1
    while index < len(parts) and parts[index].startswith("-"):
        index += 2 if parts[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return index < len(parts) and parts[index] == "commit" and "--dry-run" not in parts[index + 1:]


def _has_commit(command, unwrap=True):
    if "git" not in command or "commit" not in command:
        plain = command.translate(SHELL_ESCAPES)
        if "git" not in plain or "commit" not in plain:
            return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        parts = []
        for token in [*lexer, ";"]:
            if not token.strip(";&|\n"):
                if _git_commit(parts, unwrap):
                    return True
                parts = []
            else:
                parts.append(token)
    except ValueError:
        pass
    return False


def _redirected(text, asked):
    start = " ".join(text.split())[:REDIRECT_WINDOW]
    if STOP_START.search(start) or REDIRECT.search(start):
        return True
    return not asked and bool(REDIRECT_START.search(start) or SHORT_ANSWER.fullmatch(text) or REFUSAL.search(start))


def _tool(counts, files, commands, name, arguments):
    if not isinstance(name, str):
        return
    kind = next((kind for kind, names in TOOLS.items() if name in names), "other")
    counts[kind] += 1
    if name == "apply_patch" and isinstance(arguments, str):
        files.update(file_type for path in PATCH_PATH.findall(arguments) if (file_type := _file_type(path)) is not None)
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (ValueError, RecursionError):
            return
    if not isinstance(arguments, dict):
        return
    path = arguments.get("file_path") or arguments.get("notebook_path") or arguments.get("path")
    if kind == "edit" and isinstance(path, str) and (file_type := _file_type(path)) is not None:
        files[file_type] += 1
    if kind == "shell":
        command = arguments.get("command") or arguments.get("cmd")
        commit = False
        if isinstance(command, list):
            parts = [part for part in command if isinstance(part, str)]
            commit = _git_commit(parts)
            command = " ".join(parts)
        elif isinstance(command, str):
            commit = _has_commit(command)
        category = "commit" if commit else next((category for category, pattern in COMMANDS.items()
                                                 if isinstance(command, str) and re.search(pattern, command)), "other")
        commands[category] += 1


def _codex_actions(name, arguments):
    if name == "exec" and isinstance(arguments, str):
        for match in EXEC_ARGUMENT.finditer(arguments):
            patch, shell, literal = match.groups()
            if literal is None:
                continue
            if literal.startswith('"'):
                try:
                    value = json.loads(literal)
                except ValueError:
                    continue
            else:
                if literal.startswith("`") and re.search(r"(?<!\\)\$\{", literal):
                    continue
                value = re.sub(r"\\([\s\S])", lambda escape: {"n": "\n", "r": "\r", "t": "\t",
                               "\n": ""}.get(escape[1], escape[1]), literal[1:-1])
            if patch:
                yield "edit", PATCH_PATH.findall(value)
            elif shell:
                yield "shell", value
        if arguments.lstrip().startswith("*** Begin Patch"):
            yield "edit", PATCH_PATH.findall(arguments)
        elif "tools." not in arguments and _has_commit(arguments):
            yield "shell", arguments
    elif name == "apply_patch" and isinstance(arguments, str) and (paths := PATCH_PATH.findall(arguments)):
        yield "edit", paths
    elif isinstance(name, str) and name in TOOLS["shell"]:
        try:
            parsed = json.loads(arguments) if isinstance(arguments, str) else arguments
        except (ValueError, RecursionError):
            return
        if isinstance(parsed, dict) and isinstance(command := parsed.get("command") or parsed.get("cmd"), (str, list)):
            yield "shell", command


def _codex_event(item):
    kind = item.get("type")
    if kind in ("FileChange", "file_change"):
        changes = item.get("changes")
        if isinstance(changes, dict):
            paths = [path for path in changes if isinstance(path, str)]
            paths.extend(change["move_path"] for change in changes.values()
                         if isinstance(change, dict) and isinstance(change.get("move_path"), str) and change["move_path"])
        else:
            paths = [change["path"] for change in _objects(changes) if isinstance(change.get("path"), str)]
        return "edit", paths
    if kind in ("CommandExecution", "command_execution"):
        return "shell", item.get("command")
    if isinstance(kind, str) and kind in CODEX_TOOL_EVENTS:
        return CODEX_TOOL_EVENTS[kind], None
    return None


def _codex_failed(result):
    return (not links.successful(result) or isinstance(result, dict) and (
        result.get("isError") or str(result.get("status", "")).lower() in
        {"rejected", "denied", "aborted", "declined", "incomplete"}))


def _codex_output_status(payload):
    output = payload.get("output")
    if _codex_failed(payload) or _codex_failed(output):
        return True, []
    text = _text(output)
    header = re.split(r"(?m)^(?:Final output|Output):", text, maxsplit=1)[0]
    body = text.removeprefix("Output:\n").strip()
    if any(code != "0" for code in links.EXIT.findall(header)) or re.match(
            r"(?i)^(?:error:|failed to |patch (?:failed|rejected)\b|rejected\b|denied\b)", body):
        return True, []
    try:
        result = json.loads(body)
    except (ValueError, RecursionError):
        results = []
        for line in body.splitlines():
            if line.startswith("{"):
                try:
                    results.append(json.loads(line))
                except (ValueError, RecursionError):
                    pass
        return False, [_codex_failed(result) for result in results]
    return False, [_codex_failed(value) for value in (result if isinstance(result, list) else [result])]


def _action_key(kind, data, cwd):
    if kind == "edit" and data:
        return kind, tuple(sorted({os.path.normpath(os.path.join(cwd, path)) for path in data}))
    if kind == "shell":
        if isinstance(data, list) and all(isinstance(part, str) for part in data):
            if len(data) == 3 and os.path.basename(data[0]) in ("sh", "bash", "zsh") and data[1] in ("-c", "-lc", "-cl"):
                data = data[2]
            else:
                return kind, tuple(data)
        if isinstance(data, str):
            try:
                return kind, tuple(shlex.split(data))
            except ValueError:
                return kind, data
    return None


def _count_codex_actions(tools, files, commands, calls, outcomes, events, cwd):
    by_id, by_action = {}, {}
    call_kinds = {kind for _, actions, _ in calls for kind, _ in actions}

    def count(kind, data, failed):
        if kind == "shell" and not failed:
            _tool(tools, files, commands, "exec_command", {"command": data})
        else:
            tools[kind] += 1
            if kind == "edit" and not failed:
                files.update(file_type for path in dict.fromkeys(data) if (file_type := _file_type(path)) is not None)

    for index, (kind, data, identifier, failed) in enumerate(events):
        count(kind, data, failed)
        if kind not in call_kinds:
            continue
        if identifier is not None:
            by_id.setdefault((identifier, kind), deque()).append(index)
        if (key := _action_key(kind, data, cwd)) is not None:
            by_action.setdefault(key, deque()).append(index)

    matched = set()
    for identifier, actions, failed in calls:
        rejected, results = outcomes.get(identifier, (False, []))
        if len(actions) != len(results):
            rejected |= any(results)
        for index, (kind, data) in enumerate(actions):
            for matches in (by_id.get((identifier, kind)), by_action.get(_action_key(kind, data, cwd))):
                while matches and matches[0] in matched:
                    matches.popleft()
                if matches:
                    matched.add(matches.popleft())
                    break
            else:
                action_failed = len(results) == len(actions) and results[index]
                count(kind, data, failed or rejected or action_failed)


def _parent_id(meta):
    source = meta.get("source")
    subagent = source.get("subagent") if isinstance(source, dict) else None
    spawn = subagent.get("thread_spawn") if isinstance(subagent, dict) else None
    if isinstance(spawn, dict) and isinstance(spawn.get("parent_thread_id"), str):
        return spawn["parent_thread_id"]
    return next((meta[key] for key in ("parentSessionId", "parent_session_id", "parent_thread_id")
                 if isinstance(meta.get(key), str) and meta[key]), None)


def _session(path, harness, origins, now, reader, directory_parent=None, queued_user_ids=None):
    is_claude = harness == claude_code.NAME
    session_id = os.path.basename(path).removesuffix(".zst").removesuffix(".jsonl")
    if directory_parent:
        session_id = session_id.removeprefix("agent-")
    parents, children, task_calls = set(), set(), set()
    aliases, launches, watched = set(), [], {}
    prompt_ids, prompt_parents, prompt_sessions = set(), set(), set()
    first_injected_prompt_seen = False
    meta = {}
    timestamps = []
    future = None
    template = ""
    turns = 0
    mid_turns = 0
    redirected = False
    asked = False
    after_interrupt = False
    tools, files, commands = Counter(), Counter(), Counter()
    codex_calls, codex_outcomes, codex_events = [], {}, []
    completed_items, scored_calls = set(), set()
    seen_users, seen_queued = set(), set()
    inline = {"tools": Counter(), "files": Counter(), "commands": Counter()}
    interrupts = 0
    machine_opened = False
    machine_session = bool(directory_parent)
    injected_turns = 0
    codex_turn_open = codex_turn_has_input = False
    for row in _session_rows(path, reader, is_claude):
        kind = row.get("type")
        stamp = parse_ts(row.get("timestamp"))
        payload = row.get("message" if is_claude else "payload")
        payload = payload if isinstance(payload, dict) else {}
        content = payload.get("content")
        mid_turn = None
        if is_claude:
            sidechain = row.get("isSidechain")
            machine_session |= bool(row.get("isNonInteractive"))
            if not meta and (not sidechain or directory_parent) and (row.get("cwd") or row.get("entrypoint")):
                meta = row
            if not directory_parent and not sidechain:
                session_id = row.get("sessionId") or session_id
            if parent := _parent_id(row):
                parents.add(parent)
            user = kind == "user" and not sidechain and not directory_parent
            if not directory_parent and (mid_turn := _queued_prompt(row)):
                identifiers = _message_ids(mid_turn, QUEUED_IDS)
                if queued_user_ids is None and not identifiers.isdisjoint(seen_users):
                    return _session(path, harness, origins, now, reader, directory_parent,
                                    queued_user_ids=_queued_prompt_ids(path, reader))
                user = identifiers.isdisjoint(seen_queued)
                seen_queued.update(identifiers)
                payload, content = mid_turn, mid_turn["prompt"]
                if (queued_stamp := parse_ts(mid_turn.get("timestamp"))) is not None:
                    stamp = queued_stamp
            elif user:
                identifiers = _message_ids(row, ("uuid", "source_uuid", "delivery_id", "deliveryId"))
                user = identifiers.isdisjoint(seen_queued) and (queued_user_ids is None
                                                                or identifiers.isdisjoint(queued_user_ids))
                if user and queued_user_ids is None:
                    seen_users.update(identifiers)
            if kind == "assistant" and payload.get("model") != "<synthetic>":
                if not (machine_session or parents or sidechain or asked):
                    reply = _text(content)
                    asked = "?" in reply or "？" in reply
                for block in _objects(content):
                    if block.get("type") == "tool_use":
                        asked |= not sidechain and block.get("name") == "AskUserQuestion"
                        if block.get("name") in ("Task", "Agent") and isinstance(block.get("id"), str):
                            task_calls.add(block["id"])
                        if isinstance(block.get("id"), str):
                            watch = links.watched_call(block.get("name"), block.get("input"))
                            if watch:
                                watched[block["id"]] = (watch, stamp)
                        if sidechain and not directory_parent:
                            _tool(inline["tools"], inline["files"], inline["commands"], block.get("name"), block.get("input"))
                        else:
                            _tool(tools, files, commands, block.get("name"), block.get("input"))
            if kind == "user":
                for block in _objects(content):
                    call_id = block.get("tool_use_id")
                    if block.get("type") != "tool_result" or not isinstance(call_id, str) or block.get("is_error"):
                        continue
                    result = row.get("toolUseResult")
                    if not links.successful(result):
                        watched.pop(call_id, None)
                        continue
                    if call_id in watched:
                        watch, started = watched.pop(call_id)
                        output = result.get("stdout") if isinstance(result, dict) else None
                        output = output or _text(block.get("content"))
                        if watch == "filtered shell":
                            launches.extend((refs, paths, started) for refs, paths in links.shell_receipts(output) if refs)
                            continue
                        refs, workspaces = links.launch_result(output)
                        if watch == "native":
                            native_refs, native_workspaces = links.launch_result(result)
                            refs.update(native_refs)
                            workspaces.update(native_workspaces)
                        if refs or workspaces:
                            launches.append((refs, workspaces, started))
                    if call_id not in task_calls:
                        continue
                    if isinstance(result, dict) and isinstance(result.get("agentId"), str):
                        children.add(result["agentId"])
                    match = re.search(r"(?m)^agentId: ([a-zA-Z0-9_-]+) \(use |^agentId: ([a-zA-Z0-9_-]+) \(for resuming",
                                      _text(block.get("content")))
                    if match:
                        children.add(match[1] or match[2])
                if user and not (machine_session or parents):
                    refusals = sum(bool(INTERRUPT.match(block["content"])) for block in _objects(content)
                                   if block.get("type") == "tool_result" and isinstance(block.get("content"), str))
                    interrupts += refusals
                    after_interrupt |= bool(refusals)
        else:
            item = payload.get("type")
            if kind == "event_msg" and item in ("task_started", "turn_started"):
                codex_turn_open = True
                codex_turn_has_input = False
            elif kind == "event_msg" and item in ("task_complete", "turn_complete", "turn_aborted"):
                codex_turn_open = codex_turn_has_input = False
            if kind == "session_meta":
                meta = payload
                session_id = meta.get("id") or meta.get("session_id") or session_id
                source = meta.get("source")
                if source == "exec" or isinstance(source, dict) and "subagent" in source:
                    machine_session = True
                if parent := _parent_id(meta):
                    parents.add(parent)
            user = kind == "response_item" and item == "message" and payload.get("role") == "user"
            if (kind == "response_item" and item == "message" and payload.get("role") == "assistant"
                    and not (machine_session or parents or asked)):
                reply = _text(content)
                asked = "?" in reply or "？" in reply
            if kind == "response_item" and item in ("function_call", "custom_tool_call", "local_shell_call",
                                                     "web_search_call", "image_generation_call", "computer_call"):
                asked |= payload.get("name") == "request_user_input"
                name = payload.get("name") or item
                arguments = payload.get("arguments") or payload.get("input") or payload.get("action")
                identifier = payload.get("call_id")
                if isinstance(identifier, str):
                    watch = links.watched_call(name, arguments)
                    if watch:
                        watched[identifier] = (watch, stamp)
                else:
                    identifier = None
                actions = list(_codex_actions(name, arguments))
                if actions:
                    codex_calls.append((identifier, actions, _codex_failed(payload)))
                    if identifier is not None:
                        scored_calls.add(identifier)
                else:
                    _tool(tools, files, commands, name, arguments)
            if kind == "response_item" and item in ("function_call_output", "custom_tool_call_output"):
                call_id = payload.get("call_id")
                if isinstance(call_id, str) and call_id in scored_calls:
                    codex_outcomes[call_id] = _codex_output_status(payload)
                if isinstance(call_id, str) and call_id in watched:
                    watch, started = watched.pop(call_id)
                    output = payload.get("output") if links.successful(payload) else None
                    if isinstance(output, list):
                        output = _text(output)
                    if watch != "native":
                        output = links.shell_output(output)
                    elif isinstance(output, str) and links.EXIT.search(output):
                        output = links.shell_output(output)
                    if watch == "filtered shell":
                        launches.extend((refs, paths, started) for refs, paths in links.shell_receipts(output) if refs)
                        continue
                    refs, workspaces = links.launch_result(output)
                    if refs or workspaces:
                        launches.append((refs, workspaces, started))
            if kind == "event_msg" and item == "item_completed" and isinstance(completed := payload.get("item"), dict):
                item_id = completed.get("id")
                action = _codex_event(completed)
                if action and not (isinstance(item_id, str) and item_id in completed_items):
                    if isinstance(item_id, str):
                        completed_items.add(item_id)
                    identifier = completed.get("call_id") or payload.get("call_id") or item_id
                    codex_events.append((*action, identifier if isinstance(identifier, str) else None,
                                         _codex_failed(completed) or _codex_failed(payload)))
            if kind == "event_msg" and item == "turn_aborted":
                interrupts += 1
                after_interrupt = True
        if user:
            raw = _text(content)
            origin = row.get("origin")
            if mid_turn:
                origin = mid_turn.get("origin", origin)
            origin_kind = origin.get("kind") if isinstance(origin, dict) else origin
            synthetic = (row.get("isMeta") or row.get("isInjected") or payload.get("isInjected")
                         or mid_turn is not None and mid_turn.get("rowSource") == "local"
                         or isinstance(origin_kind, str) and origin_kind in INJECTED_ORIGINS)
            envelope = _injected(raw)
            context_stripped = _without_context(raw)
            injected = (synthetic or envelope or _injected(context_stripped)
                        or context_stripped.lower().startswith(INJECTED_PREFIXES))
            text = "" if injected else _typed(context_stripped)
            if injected:
                aliases.update(links.launch_aliases(raw))
            if context_stripped and injected and not first_injected_prompt_seen and not INTERRUPT.match(raw):
                first_injected_prompt_seen = True
                prompt_ids, prompt_parents, prompt_sessions = links.prompt_links(context_stripped, harness)
            if machine_session or parents:
                pass
            elif not synthetic and INTERRUPT.match(text):
                interrupts += 1
                after_interrupt = True
            elif injected or not text:
                injected_turns += bool(raw.strip())
                machine_opened |= bool(injected and raw.strip()) and not turns
            else:
                if not turns:
                    template = _template(text)
                else:
                    redirected |= after_interrupt or _redirected(text, asked)
                turns += 1
                mid_turns += mid_turn is not None or codex_turn_has_input
                codex_turn_has_input = codex_turn_open
                asked = after_interrupt = False
        if (not is_claude or not sidechain or directory_parent) and (user or kind in ("assistant", "response_item", "event_msg")):
            if stamp is not None:
                if stamp <= now:
                    timestamps.append(stamp)
                elif future is None or stamp < future:
                    future = stamp
    metadata = {key: meta[key] for key in ("cwd", "entrypoint", "originator") if isinstance(meta.get(key), str)}
    _count_codex_actions(tools, files, commands, codex_calls, codex_outcomes, codex_events, metadata.get("cwd", ""))
    origin, _ = origins.tag(Call(harness, None, 0, "?", session_id=str(session_id), **metadata))
    times = sorted(set(timestamps))
    active = (0 if machine_session or parents else
              sum(min(ACTIVE_GAP_S, after - before) for before, after in zip(times, times[1:])))
    if directory_parent:
        parents.add(directory_parent)
    cwd = metadata.get("cwd")
    return {"id": str(session_id), "harness": harness, "end": times[-1] if times else 0, "turns": turns,
                  "mid_turns": mid_turns,
                  "origin": origin, "injected_turns": injected_turns, "parents": sorted(parents), "children": sorted(children),
                  "aliases": sorted(aliases), "launches": [(sorted(refs), sorted(map(_digest, paths)), stamp)
                                                           for refs, paths, stamp in launches],
                  "workspace_id": _digest(cwd) if cwd else None,
                  "prompt_ids": sorted(prompt_ids), "prompt_parents": sorted(prompt_parents),
                  "prompt_sessions": sorted(prompt_sessions),
                  "start": times[0] if times else None,
                  "directory_parent": directory_parent, "inline": inline,
                  "template": _digest(template), "redirected": redirected,
                  "active_seconds": active, "interrupts": interrupts,
                  "machine_session": machine_session, "machine_opened": machine_opened, "future": future,
                  "orca_bot": bool(cwd and tilde(cwd, origins.home).startswith("~/.orca/bots/")),
                  "tools": dict(tools), "files": dict(files), "commands": dict(commands)}


def _digest(value):
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).hexdigest()


def _classify(session, cutoff, orca):
    session = session.copy()
    bot = session.pop("orca_bot")
    identifier = session["id"]
    if identifier in orca:
        session["origin"] = "orca/automation" if orca[identifier] else "orca/bot" if bot else "orca/worker"
    origin = session["origin"]
    machine_session = session.pop("machine_session")
    machine_opened = session.pop("machine_opened")
    session.pop("future")
    if machine_session or session["parents"] or origin in ("workflow", "subagent", "codex/exec"):
        return "machine_started", session
    if not session["turns"]:
        return ("machine_started" if machine_opened or origin.endswith(("/automation", "/bot")) else "no_typed_text"), session
    if session["start"] is None or session["end"] < cutoff:
        return "outside_window", session
    return None, session


def _injected(text):
    return (MACHINE.match(text) or MACHINE_FIRST.search(text[:4000]) or MACHINE_ENVELOPE.search(text)
            or links.TASK_ID.match(text) or links.PARENT_TASK_ID.match(text) or links.PARENT_SESSION_ID.match(text))


def _without_context(text):
    text = INJECTED.sub("", text).strip()
    if INTERRUPT.match(text):
        return text
    return TAGGED.sub(lambda block: block[2] if REPLY_TAG.search(block[1]) else "", text).strip()


def _typed(text):
    if INTERRUPT.match(text):
        return text
    request = REQUEST.search(text)
    return (text[request.end():] if request else text).strip()


def _template(text):
    normalized = re.sub(r"[0-9a-f]{6,}|\d+", "#", text.lower())
    return re.sub(r"\s+", " ", normalized).strip()[:80]


def _build(row):
    return (any(row["files"].get(kind) for kind in ("code", "ui", "infra", "data"))
            or bool(row["commands"].get("commit")) and set(row["files"]) != {"docs"})


def _credit_children(found, records, dispatch_parents=None):
    explicit, workspace, fallback = {}, {}, []
    aliases, native_ids, workspaces, prompt_ids = {}, {}, {}, {}

    def claim(target, child, parent, method):
        if child != parent and child in records and parent in records:
            target.setdefault(child, {}).setdefault(parent, set()).add(method)

    for child, parent in (dispatch_parents or {}).items():
        if records[child]["origin"] == "orca/worker" and records[parent]["origin"] == "orca/bot":
            claim(explicit, child, parent, "orca dispatch")

    for (harness, identifier), row in records.items():
        key = harness, identifier
        for alias in (*row["aliases"], identifier.lower()):
            aliases.setdefault(alias, set()).add(key)
        native_ids.setdefault((harness, identifier.lower()), set()).add(key)
        for reference in row["prompt_ids"]:
            prompt_ids.setdefault(reference, set()).add(key)
        if row["workspace_id"] and row["start"] is not None:
            workspaces.setdefault(row["workspace_id"], []).append(key)
        for parent in row["parents"]:
            claim(explicit, key, (harness, parent), "sidechain" if parent == row["directory_parent"] else "parent metadata")
        for child in row["children"]:
            claim(explicit, (harness, child), key, "task result")
    for key, row in records.items():
        for reference in row["prompt_sessions"]:
            matches = native_ids.get((key[0], reference), ())
            if len(matches) == 1:
                parent, = matches
                claim(explicit, key, parent, "parent session prompt")
        for reference in row["prompt_parents"]:
            matches = prompt_ids.get(reference, ())
            if len(matches) == 1:
                parent, = matches
                claim(explicit, key, parent, "parent prompt")
        for references, paths, started in row["launches"]:
            matches = {child for ref in references for child in aliases.get(ref, ()) if child != key}
            if len(matches) == 1:
                child, = matches
                claim(explicit, child, key, "spawn result")
            elif not matches and len(paths) == 1 and started is not None:
                fallback.append((key, next(iter(paths)), started))
    for key, cwd, started in fallback:
        matches = [child for child in workspaces.get(cwd, ()) if child != key and records[child]["start"] >= started]
        if len(matches) == 1 and matches[0] not in explicit:
            claim(workspace, matches[0], key, "launch workspace")
    linked = {}
    for child, parents in {**workspace, **explicit}.items():
        if len(parents) == 1:
            (parent, methods), = parents.items()
            linked.setdefault(parent, []).append((child, methods))
            found.pop(child, None)
    for key, row in found.items():
        todo = list(linked.get(key, ()))
        seen = {key}
        builder_links = {"sidechain"} if _build(row["inline"]) else set()
        while todo:
            child, methods = todo.pop()
            if child in seen:
                continue
            seen.add(child)
            evidence = records[child]
            if _build(evidence) or _build(evidence["inline"]):
                builder_links.update(methods)
            todo.extend((grandchild, methods) for grandchild, _ in linked.get(child, ()))
        row["linked_build"] = sorted(builder_links)
        row["builder_gain"] = bool(builder_links) and not _build(row)


def _candidates(home, env, cutoff, stats):
    for harness in (claude_code, codex):
        paths = sorted(set(harness.list_files(home, env)), key=lambda path: (path.endswith(".zst"), path))
        allowed = [Path(root).resolve() for root in harness.roots(home, env)]
        directories = {}
        for path in paths:
            stats["files_seen"] += 1
            parent, name = os.path.split(path)
            if parent not in directories:
                directory = Path(parent).resolve()
                directories[parent] = directory if any(directory.is_relative_to(root) for root in allowed) else None
            directory = directories[parent]
            if directory is None or os.path.islink(path):
                stats["linked_file"] += 1
                continue
            directory_parent = (directory.parent.name if harness == claude_code and
                                directory.name == "subagents" and name.startswith("agent-") else None)
            if "workflows" in directory.parts or ("subagents" in directory.parts and not directory_parent):
                stats["machine_started"] += 1
                continue
            try:
                stat = os.stat(path)
                if stat.st_mtime < cutoff:
                    stats["outside_window"] += 1
                    continue
            except (OSError, TypeError, ValueError, RecursionError):
                stats["unreadable"] += 1
                continue
            yield (path, harness.NAME, directory_parent, stat.st_size, stat.st_mtime_ns)


def _parse(candidate, origins, now, reader):
    path, harness, directory_parent, _, _ = candidate
    try:
        return _session(path, harness, origins, now, reader, directory_parent)
    except (OSError, TypeError, ValueError, RecursionError):
        return None


def _init_worker(home, now, reader):
    global _worker_args
    _worker_args = Origins(home, orca_db=""), now, reader


def _parse_worker(candidate):
    return _parse(candidate, *_worker_args)


def _parse_files(candidates, home, now, reader, workers, err=None, *, progress=None, offset=0):
    if workers is None:
        workers = min(os.cpu_count() or 1, 8) if sum(job[3] for job in candidates) >= 64 * 1024**2 else 1
    if workers <= 1 or len(candidates) <= 1:
        origins = Origins(str(home), orca_db="")
        results = []
        for job in candidates:
            results.append(_parse(job, origins, now, reader))
            if progress is not None:
                progress.update(offset + len(results))
        return results
    try:
        from concurrent.futures.process import BrokenProcessPool, ProcessPoolExecutor
    except ImportError:
        return _parse_files(candidates, home, now, reader, 1, progress=progress, offset=offset)
    order = sorted(range(len(candidates)), key=lambda index: -candidates[index][3])
    results = [None] * len(order)
    try:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                 initargs=(str(home), now, reader)) as pool:
            jobs = (candidates[index] for index in order)
            for count, (index, result) in enumerate(zip(order, pool.map(_parse_worker, jobs, chunksize=4)), 1):
                results[index] = result
                if progress is not None:
                    progress.update(offset + count)
    except BrokenProcessPool:
        if progress is not None:
            progress.end_line()
        print(words.PARALLEL_FALLBACK,
              file=sys.stderr if err is None else err, flush=True)
        return _parse_files(candidates, home, now, reader, 1, progress=progress, offset=offset)
    except OSError:
        return _parse_files(candidates, home, now, reader, 1, progress=progress, offset=offset)
    return results


def _summaries(candidates, home, now, reader, workers, cache_path, err, progress):
    if cache_path is None:
        return _parse_files(candidates, home, now, reader, workers, err, progress=progress)
    previous = persona_cache.load(cache_path)
    entries, missing, pending, summaries = {}, [], [], {}
    for job in candidates:
        path, harness, parent, size, mtime = job
        key = harness + ":" + path
        signature = [size, mtime, parent, reader if path.endswith(".zst") else None]
        fingerprint, summary = previous.get(key, (None, None))
        if (fingerprint == signature and (summary["start"] is None or summary["end"] <= now)
                and (summary["future"] is None or now < summary["future"])):
            summaries[key] = summary
            entries[key] = signature, summary
        else:
            missing.append(job)
            pending.append((key, signature))
    offset = len(entries)
    if progress is not None:
        progress.update(offset)
    parsed = _parse_files(missing, home, now, reader, workers, err, progress=progress, offset=offset)
    for (key, signature), summary in zip(pending, parsed):
        summaries[key] = summary
        if summary is not None:
            entries[key] = signature, summary
    if missing or len(entries) != len(previous):
        persona_cache.save(cache_path, entries)
    return (summaries[harness + ":" + path] for path, harness, *_ in candidates)


def collect(home, env, now, *, workers=None, cache_path=None, err=None, progress=None):
    cutoff = now - HISTORY_DAYS * 86400
    stats = Counter()
    found, records = {}, {}
    reader = codex.zstd_reader()
    orca = Origins(str(home)).orca
    candidates = list(_candidates(home, env, cutoff, stats))
    if progress is not None:
        progress.start(len(candidates))
    for summary in _summaries(candidates, home, now, reader, workers, cache_path, err, progress):
        if summary is None:
            stats["unreadable"] += 1
            continue
        reason, session = _classify(summary, cutoff, orca)
        key = (session["harness"], session["id"])
        if key not in records or records[key]["end"] < session["end"]:
            records[key] = session
        if reason:
            stats[reason] += 1
            continue
        if key in found:
            stats["duplicate"] += 1
            if found[key]["end"] >= session["end"]:
                continue
        found[key] = session
    dispatch_parents = links.orca_dispatch_parents(Path(home), records)
    if dispatch_parents:
        without_dispatches = found.copy()
        _credit_children(without_dispatches, records)
        template_counts = Counter(row["template"] for row in without_dispatches.values())
        typed_bots = {key for key, row in without_dispatches.items()
                      if row["origin"] == "orca/bot" and template_counts[row["template"]] < TEMPLATE_REPEATS}
        dispatch_parents = {child: parent for child, parent in dispatch_parents.items() if parent in typed_bots}
    _credit_children(found, records, dispatch_parents)
    firsts = Counter(row["template"] for row in found.values())
    typed = []
    for row in found.values():
        template = row.pop("template")
        for key in ("parents", "children", "aliases", "launches", "start", "directory_parent", "inline", "workspace_id",
                    "prompt_ids", "prompt_parents", "prompt_sessions"):
            row.pop(key)
        if firsts[template] >= TEMPLATE_REPEATS:
            stats["repeated_template"] += 1
        else:
            typed.append(row)
    stats["typed"] = len(typed)
    return typed, stats


def length_label(row):
    return "M" if row["active_seconds"] >= 600 or row["turns"] >= 8 else "S"


def steered(row):
    return bool(row["interrupts"] or row["redirected"])


def local_label(row):
    turns = row["turns"]
    build = bool(row.get("linked_build")) or _build(row)
    pair = turns > 1
    steering = "-" if not pair else "C" if steered(row) else "F"
    return ("B" if build else "E" if row["tools"] else "-") + ("P" if pair else "D") + steering + length_label(row)
