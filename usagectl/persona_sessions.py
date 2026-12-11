"""Private typed-session detection and redaction for Persona only."""

import hashlib
import json
import os
import re
import shlex
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from . import persona_links as links
from .attribution import ACTIVE_GAP_S, Origins
from .harnesses import claude_code, codex
from .traces import Call, parse_ts

BATCH_SIZE = 30
MAX_SESSIONS = 150
HISTORY_DAYS = 90
TEMPLATE_REPEATS = 5
MAX_ROW = 1024 * 1024
TOOLS = {
    "edit": {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch", "edit_file", "create_file"},
    "read": {"Read", "Grep", "Glob", "LS", "read_file", "list_dir", "grep_files", "view_image"},
    "shell": {"Bash", "exec_command", "shell", "local_shell_call", "terminal"},
    "search": {"WebSearch", "WebFetch", "web_search", "web_fetch"},
    "plan": {"TodoWrite", "update_plan", "EnterPlanMode", "ExitPlanMode"},
}
FILE_TYPES = {
    "docs": {".md", ".mdx", ".txt", ".rst", ".adoc"},
    "code": {".py", ".js", ".ts", ".rb", ".go", ".rs", ".java", ".kt", ".swift", ".c", ".cpp", ".h", ".sh"},
    "ui": {".tsx", ".jsx", ".html", ".css", ".scss", ".vue", ".svelte", ".svg"},
    "infra": {".tf", ".yaml", ".yml", ".toml", ".nix", ".hcl"},
    "data": {".sql", ".csv", ".json", ".jsonl", ".ipynb", ".parquet"},
}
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
                     "Base directory for this skill", "This session is being continued", "[Image")
INJECTED_PREFIXES = tuple(prefix.lower() for prefix in INJECTED_PREFIXES)
MACHINE_FIRST = re.compile(r'(?im)(^\s*\{\s*"|^name this chat\b|^resolve the merge conflicts reported\b|'
                           r'^\s*(?:─{2,}|-{3,}\s*From:|From: \S+ \([^\n]+\) \()|'
                           r'^\s*TASK[ _-]?ID\s*:|\byou are (?:a|an) (?:automated|dispatched)\b)')
# Notes that tools write into the person's side of a chat at any point: a bracketed label first
# ("[Tool: ..." or "[Your notes changed; ...", unlike a typed "[BUG] ..." tag), a forwarded message that
# starts with its sender, or a message that is one <tag> block from start to end.
MACHINE = re.compile(r"^\s*(?:\[[A-Za-z][^\]\n]{0,120}?[:;]\s|[─—–-]{2,}\s*from:|from: \S"
                     r"|<([a-z]+)>.*</\1>\s*$)", re.IGNORECASE | re.DOTALL)
MACHINE_ENVELOPE = re.compile(r"(?im)^(?:Your (?:coordinator|task ID|[\w-]+ session ID)\s*(?:is)?\s*:|"
                              r"=== TASK ===|<tool[_-](?:result|output)\b|(?:stdout|stderr|tool output):\s*$|"
                              r"you are (?:an? )?(?:scheduled|automated)\b)")
INJECTED_ORIGINS = {"system", "tool", "automation", "task-notification", "agent-notification"}
# Codex Desktop puts attached files and response annotations first, then what was typed.
REQUEST = re.compile(r"(?m)^#{1,3} My request:[ \t]*")
INTERRUPT = re.compile(r"^\s*(?:\[Request interrupted|The user rejected|User rejected|The user doesn.t want|"
                       r"<turn_aborted>)", re.IGNORECASE)
REDIRECT_WINDOW = 160
REDIRECT_START = re.compile(
    r"^\W*(?:stop|undo|revert|hold on|wait|arr[êe]te(?:z)?|attends?|attendez|annule(?:z)?|"
    r"actually\b(?!\s*[,!]?[ \t]*(?:\?|thanks\b))|en fait\b(?!\s*[,!]?[ \t]*(?:\?|merci\b))|"
    r"rather\b(?!\s+(?:than|good|nice)\b)|plutôt|"
    r"wrong|faux|still not|toujours pas|try again|recommence|"
    r"(?:no|non)(?!\s*[,!:—.]?\s*(?:(?:no |pas de )?(?:problem|worries|souci|problème)|merci|thanks)\b)"
    r"\s*[,!:—.]\s*(?=\w))\b",
    re.IGNORECASE)
REDIRECT = re.compile(
    r"\b(?:not what i|i meant|doesn['’]?t work|still broken|rather than|why did you|go back|never mind|"
    r"instead of|don['’]?t (?:do that|continue|proceed)|do not (?:do that|continue|proceed)|"
    r"pas ce que|je voulais dire|[çc]a ne marche pas|[çc]a marche pas|toujours cass[ée]|au lieu de|"
    r"pourquoi as-tu|pourquoi tu as|reviens en arri[èe]re|laisse tomber|ne fais pas [çc]a)\b", re.IGNORECASE)
SHORT_ANSWER = re.compile(r"\W*(?:no(?:\W+thanks)?|non(?:\W+merci)?)\W*", re.IGNORECASE)
REFUSAL = re.compile(r"^\W*(?:no|non)\s*[,!:—.]\s*(?:use|keep|leave|change|skip|stop|undo|"
                     r"utilise|garde|laisse|change|ignore|arr[êe]te|annule)\b", re.IGNORECASE)
URL = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>\"'`]+")
SECRET = re.compile(r"(?ix) -----BEGIN[^\n]*PRIVATE\ KEY-----.*?(?:-----END[^\n]*PRIVATE\ KEY-----|\Z)"
                    r"|\b(?:sk-(?:ant-|proj-)?|sk_|gh[pousr]_|github_pat_|xox[baprs]-|AIza|AKIA|ASIA|rk_live_|"
                    r"npm_|pypi-|hf_|glpat-|ya29\.)"
                    r"[a-z0-9_-]{8,}|\beyJ[a-z0-9_-]+\.[a-z0-9_-]+(?:\.[a-z0-9_-]+)?"
                    r"|\b(?:bearer\s+|(?:[\w-]*(?:token|secret|password|api[_-]?key))\s*[:=]\s*[\"']?)"
                    r"[a-z0-9_./+=-]{6,}|(?<![\w-])[a-z\d_+=/-]{40,}(?![\w-])", re.DOTALL)
EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[a-zA-Z]{2,}")
USER_PATH = re.compile(r"(?i)(?:/(?:Users|home)/|[a-z]:[\\/]Users[\\/]|%2f(?:users|home)%2f|(?:/mnt/[a-z]/Users/))"
                       r"[^/\\\s\"'`<>]+")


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


def _file_type(path):
    filename = os.path.basename(path).lower()
    if filename in ("readme", "license", "changelog") or "docs" in path.lower().replace("\\", "/").split("/")[:-1]:
        return "docs"
    if filename in ("dockerfile", "makefile"):
        return "infra"
    suffix = os.path.splitext(filename)[1]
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
    if REDIRECT_START.search(start) or REDIRECT.search(start):
        return True
    return not asked and bool(SHORT_ANSWER.fullmatch(text) or REFUSAL.search(start))


def _tool(counts, files, commands, name, arguments):
    if not isinstance(name, str):
        return
    kind = next((kind for kind, names in TOOLS.items() if name in names), "other")
    counts[kind] += 1
    if name == "apply_patch" and isinstance(arguments, str):
        for path in re.findall(r"^\*\*\* (?:Add|Update|Delete|Move to)(?: File)?: (.+)$", arguments, re.MULTILINE):
            files[_file_type(path)] += 1
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except (ValueError, RecursionError):
            return
    if not isinstance(arguments, dict):
        return
    path = arguments.get("file_path") or arguments.get("notebook_path") or arguments.get("path")
    if kind == "edit" and isinstance(path, str):
        files[_file_type(path)] += 1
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


def _parent_id(meta):
    source = meta.get("source")
    subagent = source.get("subagent") if isinstance(source, dict) else None
    spawn = subagent.get("thread_spawn") if isinstance(subagent, dict) else None
    if isinstance(spawn, dict) and isinstance(spawn.get("parent_thread_id"), str):
        return spawn["parent_thread_id"]
    return next((meta[key] for key in ("parentSessionId", "parent_session_id", "parent_thread_id")
                 if isinstance(meta.get(key), str) and meta[key]), None)


def _session(path, harness, origins, cutoff, now, reader, include_excerpts, directory_parent=None):
    is_claude = harness == claude_code.NAME
    session_id = os.path.basename(path).removesuffix(".zst").removesuffix(".jsonl")
    if directory_parent:
        session_id = session_id.removeprefix("agent-")
    parents, children, task_calls = set(), set(), set()
    aliases, launches, receipts, creations, watched = set(), set(), [], [], {}
    prompt_ids, prompt_parents, launched_workspaces = set(), set(), []
    first_injected_prompt_seen = False
    meta = {}
    timestamps, later = [], []
    template = first = ""
    turns = 0
    redirected = False
    asked = False
    after_interrupt = False
    tools, files, commands = Counter(), Counter(), Counter()
    inline = {"tools": Counter(), "files": Counter(), "commands": Counter()}
    interrupts = 0
    machine_opened = False
    machine_session = bool(directory_parent)
    injected_turns = 0
    for line in _rows(path, reader):
        if len(line) > MAX_ROW:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(row, dict):
            continue
        kind = row.get("type")
        stamp = parse_ts(row.get("timestamp"))
        payload = row.get("message" if is_claude else "payload")
        payload = payload if isinstance(payload, dict) else {}
        content = payload.get("content")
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
            if kind == "assistant" and payload.get("model") != "<synthetic>":
                reply = _text(content).strip()
                if reply and not sidechain:
                    asked = reply.endswith("?")
                for block in _objects(content):
                    if block.get("type") == "tool_use":
                        asked |= not sidechain and block.get("name") == "AskUserQuestion"
                        if block.get("name") in ("Task", "Agent") and isinstance(block.get("id"), str):
                            task_calls.add(block["id"])
                        if isinstance(block.get("id"), str):
                            watch = links.watched_call(block.get("name"), block.get("input"), row.get("cwd"))
                            if watch:
                                watched[block["id"]] = (*watch, stamp)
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
                    if call_id in watched:
                        category, value, started = watched.pop(call_id)
                        if category == "launch":
                            launches.update(links.launch_result(result))
                            output = result.get("stdout") if isinstance(result, dict) else None
                            output = output or _text(block.get("content"))
                            launches.update(links.launch_result(output))
                            receipts.append(links.receipt_ids(output))
                            if started is not None and not (isinstance(result, dict) and result.get("interrupted")):
                                launched_workspaces.extend((cwd, started) for cwd in links.receipt_workspaces(output))
                        elif stamp is not None and isinstance(result, dict) and not result.get("interrupted"):
                            creations.append((category, value, stamp))
                    if call_id not in task_calls:
                        continue
                    if isinstance(result, dict) and isinstance(result.get("agentId"), str):
                        children.add(result["agentId"])
                    match = re.search(r"(?m)^agentId: ([a-zA-Z0-9_-]+) \(use |^agentId: ([a-zA-Z0-9_-]+) \(for resuming",
                                      _text(block.get("content")))
                    if match:
                        children.add(match[1] or match[2])
                refusals = sum(bool(INTERRUPT.match(block["content"])) for block in _objects(content)
                               if user and block.get("type") == "tool_result" and isinstance(block.get("content"), str))
                interrupts += refusals
                after_interrupt |= bool(refusals)
        else:
            item = payload.get("type")
            if kind == "session_meta":
                meta = payload
                session_id = meta.get("id") or meta.get("session_id") or session_id
                source = meta.get("source")
                if source == "exec" or isinstance(source, dict) and "subagent" in source:
                    machine_session = True
                if parent := _parent_id(meta):
                    parents.add(parent)
            user = kind == "response_item" and item == "message" and payload.get("role") == "user"
            if kind == "response_item" and item == "message" and payload.get("role") == "assistant":
                reply = _text(content).strip()
                if reply:
                    asked = reply.endswith("?")
            if kind == "response_item" and item in ("function_call", "custom_tool_call", "local_shell_call",
                                                     "web_search_call", "image_generation_call", "computer_call"):
                asked |= payload.get("name") == "request_user_input"
                name = payload.get("name") or item
                arguments = payload.get("arguments") or payload.get("input") or payload.get("action")
                if isinstance(payload.get("call_id"), str):
                    watch = links.watched_call(name, arguments, meta.get("cwd"))
                    if watch:
                        watched[payload["call_id"]] = (*watch, stamp)
                _tool(tools, files, commands, name, arguments)
            if kind == "response_item" and item in ("function_call_output", "custom_tool_call_output"):
                call_id = payload.get("call_id")
                if isinstance(call_id, str) and call_id in watched:
                    category, value, started = watched.pop(call_id)
                    output = payload.get("output")
                    if isinstance(output, list):
                        output = _text(output)
                    if category == "launch":
                        launches.update(links.launch_result(output))
                        if isinstance(output, str):
                            launches.update(links.launch_result(re.split(r"\n(?:Final output|Output):\s*\n", output)[-1]))
                            if not re.search(r"(?m)^Process exited with code (?!0\b)\d+", output):
                                receipts.append(links.receipt_ids(output))
                                if started is not None:
                                    launched_workspaces.extend((cwd, started) for cwd in links.receipt_workspaces(output))
                    elif stamp is not None and isinstance(output, str) and "Process exited with code 0" in output:
                        creations.append((category, value, stamp))
            if kind == "event_msg" and item == "turn_aborted":
                interrupts += 1
                after_interrupt = True
        if user:
            raw = _text(content)
            if "=== TASK ===" in raw:
                aliases.update(links.launch_aliases(raw))
            text = _typed(raw)
            origin = row.get("origin")
            origin_kind = origin.get("kind") if isinstance(origin, dict) else origin
            synthetic = (row.get("isMeta") or row.get("isInjected") or payload.get("isInjected")
                         or isinstance(origin_kind, str) and origin_kind in INJECTED_ORIGINS)
            injected = (synthetic or text.lower().startswith(INJECTED_PREFIXES) or MACHINE.match(text)
                        or MACHINE_FIRST.search(text[:4000]) or MACHINE_ENVELOPE.search(text[:4000])
                        or links.TASK_ID.match(text) or links.PARENT_TASK_ID.match(text))
            if text and injected and not first_injected_prompt_seen and not INTERRUPT.match(text):
                first_injected_prompt_seen = True
                prompt_ids, prompt_parents = links.prompt_task_links(text)
            if not synthetic and INTERRUPT.match(text):
                interrupts += 1
                after_interrupt = True
            elif injected or not text:
                injected_turns += bool(raw.strip())
                machine_opened |= bool(injected and raw.strip()) and not turns
            else:
                if not turns:
                    template = _template(text)
                    if include_excerpts:
                        first = _short(text, 240)
                else:
                    redirected |= after_interrupt or _redirected(text, asked)
                    if include_excerpts:
                        later.append(_short(text, 80))
                turns += 1
                asked = after_interrupt = False
        if (not is_claude or not sidechain or directory_parent) and (user or kind in ("assistant", "response_item", "event_msg")):
            if stamp is not None and stamp <= now:
                timestamps.append(stamp)
    metadata = {key: meta[key] for key in ("cwd", "entrypoint", "originator") if isinstance(meta.get(key), str)}
    origin, _ = origins.tag(Call(harness, None, 0, "?", session_id=str(session_id), **metadata))
    reason = None
    if machine_session or parents or origin in ("workflow", "subagent", "codex/exec"):
        reason = "machine_started"
    elif not turns:
        reason = "machine_started" if machine_opened or origin.endswith(("/automation", "/bot")) else "no_typed_text"
    elif not timestamps or max(timestamps) < cutoff:
        reason = "outside_window"
    times = sorted(set(timestamps))
    active = sum(min(ACTIVE_GAP_S, after - before) for before, after in zip(times, times[1:]))
    if len(later) > 4:
        later = [later[index * (len(later) - 1) // 3] for index in range(4)]
    if directory_parent:
        parents.add(directory_parent)
    cwd = os.path.normpath(metadata["cwd"]) if "cwd" in metadata else None
    git = meta.get("git")
    branch = git.get("branch") if isinstance(git, dict) else meta.get("gitBranch")
    return reason, {"id": str(session_id), "harness": harness, "end": times[-1] if times else 0, "turns": turns,
                  "origin": origin, "injected_turns": injected_turns, "parents": parents, "children": children,
                  "aliases": aliases, "launches": launches, "receipts": receipts, "creations": creations, "cwd": cwd,
                  "raw_cwd": metadata.get("cwd"), "launched_workspaces": launched_workspaces,
                  "prompt_ids": prompt_ids, "prompt_parents": prompt_parents,
                  "branch": branch if isinstance(branch, str) else None, "start": times[0] if times else None,
                  "directory_parent": directory_parent, "inline": inline,
                  "template": template, "first": first, "later": later, "redirected": redirected,
                  "active_seconds": active, "interrupts": interrupts,
                  "tools": dict(tools), "files": dict(files), "commands": dict(commands)}


def _typed(text):
    """What the person typed in one user message, without the context blocks around it."""
    text = INJECTED.sub("", text)
    if INTERRUPT.match(text):
        return text.strip()
    text = TAGGED.sub(lambda block: block[2] if REPLY_TAG.search(block[1]) else "", text)
    request = REQUEST.search(text)
    return (text[request.end():] if request else text).strip()


def _template(text):
    normalized = re.sub(r"[0-9a-f]{6,}|\d+", "#", text.lower())
    return re.sub(r"\s+", " ", normalized).strip()[:80]


def _build(row):
    return (any(row["files"].get(kind) for kind in ("code", "ui", "infra", "data"))
            or bool(row["commands"].get("commit")) and set(row["files"]) != {"docs"})


def _credit_children(found, records):
    explicit, workspace, contextual = {}, {}, {}
    aliases, envelope_aliases, locations, workspaces, prompt_ids = {}, {}, {}, {}, {}

    def claim(target, child, parent, method):
        if child != parent and child in records and parent in records:
            target.setdefault(child, {}).setdefault(parent, set()).add(method)

    for (harness, identifier), row in records.items():
        key = harness, identifier
        for alias in row["aliases"] | {identifier.lower()}:
            aliases.setdefault(alias, set()).add(key)
        for alias in row["aliases"]:
            envelope_aliases.setdefault(alias, set()).add(key)
        for reference in row["prompt_ids"]:
            prompt_ids.setdefault(reference, set()).add(key)
        if row["raw_cwd"] and row["start"] is not None:
            workspaces.setdefault(row["raw_cwd"], []).append(key)
        if row["cwd"] and row["start"] is not None:
            locations.setdefault(("worktree", row["cwd"]), []).append(key)
            if row["branch"]:
                locations.setdefault(("branch", (row["cwd"], row["branch"])), []).append(key)
        for parent in row["parents"]:
            claim(explicit, key, (harness, parent), "sidechain" if parent == row["directory_parent"] else "parent metadata")
        for child in row["children"]:
            claim(explicit, (harness, child), key, "task result")
    for key, row in records.items():
        for reference in row["prompt_parents"]:
            matches = prompt_ids.get(reference, ())
            if len(matches) == 1:
                parent, = matches
                claim(explicit, key, parent, "parent prompt")
        for reference in row["launches"]:
            matches = aliases.get(reference, ())
            if len(matches) == 1:
                child, = matches
                claim(explicit, child, key, "spawn result")
        for receipt in row["receipts"]:
            matches = {child for reference in receipt for child in envelope_aliases.get(reference, ()) if child != key}
            if len(matches) == 1:
                child, = matches
                claim(explicit, child, key, "spawn result")
        for category, value, stamp in row["creations"]:
            for child in locations.get((category, value), ()):
                if records[child]["start"] >= stamp:
                    claim(contextual, child, key, category)
    for key, row in records.items():
        for cwd, started in row["launched_workspaces"]:
            matches = [child for child in workspaces.get(cwd, ()) if child != key
                       and records[child]["start"] >= started and child not in explicit]
            if len(matches) == 1:
                claim(workspace, matches[0], key, "launch workspace")
    linked = {}
    for child, parents in {**contextual, **workspace, **explicit}.items():
        if len(parents) == 1:
            (parent, methods), = parents.items()
            linked.setdefault(parent, []).append((child, methods))
            if child in explicit or child in workspace:
                found.pop(child, None)
    for key, row in found.items():
        todo = list(linked.get(key, ()))
        seen = {key}
        edits = Counter(row["files"]) + row["inline"]["files"]
        child_tools = Counter(row["inline"]["tools"])
        builder_links = {"sidechain"} if _build(row["inline"]) else set()
        while todo:
            child, methods = todo.pop()
            if child in seen:
                continue
            seen.add(child)
            evidence = records[child]
            edits.update(evidence["files"])
            edits.update(evidence["inline"]["files"])
            child_tools["edit"] += evidence["tools"].get("edit", 0) + evidence["inline"]["tools"].get("edit", 0)
            if _build(evidence) or _build(evidence["inline"]):
                builder_links.update(methods)
                if evidence["commands"].get("commit") or evidence["inline"]["commands"].get("commit"):
                    child_tools["shell"] += 1
            todo.extend((grandchild, methods) for grandchild, _ in linked.get(child, ()))
        row["linked_build"] = sorted(builder_links)
        row["builder_gain"] = bool(builder_links) and not _build(row)
        if any(child_tools.values()):
            row["files"] = dict(edits)
            row["tools"] = dict(Counter(row["tools"]) + child_tools)


def collect(home, env, now, include_excerpts=True):
    cutoff = now - HISTORY_DAYS * 86400
    origins = Origins(str(home))
    stats = Counter()
    found, records = {}, {}
    reader = codex.zstd_reader()
    for harness in (claude_code, codex):
        paths = sorted(set(harness.list_files(home, env)), key=lambda path: (path.endswith(".zst"), path))
        allowed = [Path(root).resolve() for root in harness.roots(home, env)]
        for path in paths:
            stats["files_seen"] += 1
            real = Path(path).resolve()
            if os.path.islink(path) or not any(real.is_relative_to(root) for root in allowed):
                stats["linked_file"] += 1
                continue
            directory_parent = (real.parent.parent.name if harness == claude_code and
                                real.parent.name == "subagents" and real.name.startswith("agent-") else None)
            if "workflows" in real.parts[:-1] or ("subagents" in real.parts[:-1] and not directory_parent):
                stats["machine_started"] += 1
                continue
            try:
                if os.path.getmtime(path) < cutoff:
                    stats["outside_window"] += 1
                    continue
                reason, session = _session(path, harness.NAME, origins, cutoff, now, reader,
                                           include_excerpts, directory_parent)
            except (OSError, TypeError, ValueError, RecursionError):
                stats["unreadable"] += 1
                continue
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
    _credit_children(found, records)
    firsts = Counter(row["template"] for row in found.values())
    typed = []
    for row in found.values():
        template = row.pop("template")
        for key in ("parents", "children", "aliases", "launches", "receipts", "creations", "cwd", "branch", "start",
                    "directory_parent", "inline", "raw_cwd", "launched_workspaces", "prompt_ids", "prompt_parents"):
            row.pop(key)
        if firsts[template] >= TEMPLATE_REPEATS:
            stats["repeated_template"] += 1
        else:
            typed.append(row)
    stats["typed"] = len(typed)
    return typed, stats


def sample(rows, limit=MAX_SESSIONS):
    ordered = sorted(rows, key=lambda row: (row["end"], hashlib.sha256(row["id"].encode()).digest()))
    count = min(len(ordered), limit)
    return [ordered[(2 * index + 1) * len(ordered) // (2 * count)] for index in range(count)]


def _domain(match):
    value = match[0]
    try:
        host = urlsplit(value if "://" in value else "//" + value).hostname
    except ValueError:
        host = None
    if host and re.fullmatch(r"[a-z0-9.-]{1,253}", host) and not SECRET.search(host):
        return "[link: " + host + "]"
    return "[link]"


def redact(text):
    text = URL.sub(_domain, text)
    text = SECRET.sub("[secret]", text)
    return USER_PATH.sub("~", EMAIL.sub("[email]", text))


def _short(text, size):
    text = " ".join(redact(text).split())
    if len(text) <= size:
        return text
    return text[:size // 2] + " … " + text[-(size - size // 2 - 3):]


def digest(row):
    return {"turns": row["turns"], "minutes": round(row["active_seconds"] / 60, 1),
            "interruptions": row["interrupts"],
            "tools": row["tools"], "files": row["files"], "commands": row["commands"],
            "linked_build": bool(row["linked_build"]),
            "first": row["first"], "later": row["later"]}


def length_label(row):
    return "M" if row["active_seconds"] >= 600 or row["turns"] >= 8 else "S"


def local_label(row):
    turns = row["turns"]
    build = bool(row.get("linked_build")) or _build(row)
    pair = turns > 1
    steered = row["interrupts"] or row["redirected"]
    return ("B" if build else "E" if row["tools"] else "-") + ("P" if pair else "D") + ("-" if not pair else "C" if steered else "F") + (
        length_label(row))
