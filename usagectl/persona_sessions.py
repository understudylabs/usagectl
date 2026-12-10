"""Private typed-session detection and redaction for Persona only."""

import hashlib
import json
import os
import re
import shlex
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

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
# Context blocks that harnesses and orchestrators add around what the person typed. Codex Desktop
# prefixes typed messages with app, browser and plugin context; Orca wraps @-mentions in <orca_context>.
INJECTED = re.compile(r"<(system[_-]instruction|system-reminder|environment_context|user_instructions|"
                      r"permissions instructions|command-message|command-args|local-command-stdout|"
                      r"local-command-stderr|task-notification|in-app-browser-context|external_browser_tabs|"
                      r"recommended_plugins|external_codex_apps_\w+|codex_internal_context|orca_context)"
                      r"(?:\s[^>]*)?>.*?</\1\s*>", re.DOTALL | re.IGNORECASE)
# A typed reply to the agent's question, wrapped by Codex: keep what the person wrote.
UNWRAP = re.compile(r"<(send_user_message_question_reply)>(.*?)</\1\s*>", re.DOTALL)
INJECTED_PREFIXES = ("# AGENTS.md instructions", "<environment_context", "<user_instructions", "<permissions",
                     "<system-reminder", "<command-name", "<local-command", "<task-notification",
                     "<in-app-browser-context", "<external_browser_tabs", "<recommended_plugins",
                     "<external_codex_apps_", "<codex_internal_context", "<orca_context",
                     "Base directory for this skill", "This session is being continued", "[Image")
MACHINE_FIRST = re.compile(r'(?im)(^\s*\{\s*"|^name this chat\b|^resolve the merge conflicts reported\b|'
                           r'^\s*(?:─{2,}|-{3,}\s*From:|From: \S+ \([^\n]+\) \()|'
                           r'^\s*TASK[ _-]?ID\s*:|\byou are (?:a|an) (?:automated|dispatched)\b)')
# Messages that orchestrators and bots write into the user's side of a chat, anywhere in a session:
# Orca's bracketed notes and SOUL.md / MEMORY.md updates, its handoffs between chats, its dispatched-
# worker brief, its setup-card clicks and branch-name prompt, and Codex automation heartbeats.
MACHINE = re.compile(r"(?i)^\s*(?:\[(?:orca\b|your (?:soul|memory)\.md\b)|─{2,}\s*from:|"
                     r"you are working inside orca\b|you are (?:a|an) dispatched worker\b|"
                     r"card [\w-]+/[\w-]+ answered:|look around: find what is waiting on your owner\b|"
                     r"generate a short git branch name\b|<heartbeat>)")
# Codex Desktop puts attached files and response annotations first, then what was typed.
REQUEST = re.compile(r"(?m)^#{1,3} My request:[ \t]*")
INTERRUPT = re.compile(r"^\s*(?:\[Request interrupted|The user rejected|User rejected|The user doesn.t want|"
                       r"<turn_aborted>)", re.IGNORECASE)
REDIRECT_WINDOW = 160
REDIRECT_START = re.compile(r"^\W*(?:stop|undo|revert|hold on|wait|arr[êe]te(?:z)?|attends?|attendez|annule(?:z)?)\b",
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


def _session(path, harness, origins, cutoff, now, reader, include_excerpts):
    is_claude = harness == claude_code.NAME
    session_id = os.path.basename(path).removesuffix(".zst").removesuffix(".jsonl")
    meta = {}
    timestamps, later = [], []
    template = first = ""
    turns = 0
    redirected = False
    asked = False
    after_interrupt = False
    tools, files, commands = Counter(), Counter(), Counter()
    interrupts = 0
    machine_opened = False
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
        payload = row.get("message" if is_claude else "payload")
        payload = payload if isinstance(payload, dict) else {}
        content = payload.get("content")
        if is_claude:
            if row.get("isSidechain"):
                continue
            if row.get("isNonInteractive"):
                return "machine_started", None
            if not meta and (row.get("cwd") or row.get("entrypoint")):
                meta = row
            session_id = row.get("sessionId") or session_id
            user = kind == "user" and not row.get("isMeta")
            if kind == "assistant" and payload.get("model") != "<synthetic>":
                reply = _text(content).strip()
                if reply:
                    asked = reply.endswith("?")
                for block in _objects(content):
                    if block.get("type") == "tool_use":
                        asked |= block.get("name") == "AskUserQuestion"
                        _tool(tools, files, commands, block.get("name"), block.get("input"))
            if kind == "user":
                refusals = sum(bool(INTERRUPT.match(block["content"])) for block in _objects(content)
                               if block.get("type") == "tool_result" and isinstance(block.get("content"), str))
                interrupts += refusals
                after_interrupt |= bool(refusals)
        else:
            item = payload.get("type")
            if kind == "session_meta":
                meta = payload
                session_id = meta.get("id") or meta.get("session_id") or session_id
                source = meta.get("source")
                if source == "exec" or isinstance(source, dict) and "subagent" in source:
                    return "machine_started", None
            user = kind == "response_item" and item == "message" and payload.get("role") == "user"
            if kind == "response_item" and item == "message" and payload.get("role") == "assistant":
                reply = _text(content).strip()
                if reply:
                    asked = reply.endswith("?")
            if kind == "response_item" and item in ("function_call", "custom_tool_call", "local_shell_call"):
                asked |= payload.get("name") == "request_user_input"
                _tool(tools, files, commands, payload.get("name") or item,
                      payload.get("arguments") or payload.get("input") or payload.get("action"))
            if kind == "event_msg" and item == "turn_aborted":
                interrupts += 1
                after_interrupt = True
        if user:
            text = UNWRAP.sub(r"\2", INJECTED.sub("", _text(content)))
            request = REQUEST.search(text)
            text = (text[request.end():] if request else text).strip()
            if INTERRUPT.match(text):
                interrupts += 1
                after_interrupt = True
            elif text and not text.startswith(INJECTED_PREFIXES):
                if MACHINE.match(text) or not turns and MACHINE_FIRST.search(text[:4000]):
                    # Written by a bot or orchestrator, not typed: a session it opened still counts
                    # when the person types in it later.
                    machine_opened |= not turns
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
        if user or kind in ("assistant", "response_item", "event_msg"):
            stamp = parse_ts(row.get("timestamp"))
            if stamp is not None and stamp <= now:
                timestamps.append(stamp)
    metadata = {key: meta[key] for key in ("cwd", "entrypoint", "originator") if isinstance(meta.get(key), str)}
    origin, _ = origins.tag(Call(harness, None, 0, "?", session_id=str(session_id), **metadata))
    # Bots and automations (Orca, OpenHands, ...) count like any chat once the person types in them;
    # sessions that agents or scripts start on their own never do.
    if origin in ("workflow", "subagent", "codex/exec"):
        return "machine_started", None
    if not turns:
        return ("machine_started" if machine_opened or origin.endswith(("/automation", "/bot"))
                else "no_typed_text"), None
    if not timestamps or max(timestamps) < cutoff:
        return "outside_window", None
    times = sorted(set(timestamps))
    active = sum(min(ACTIVE_GAP_S, after - before) for before, after in zip(times, times[1:]))
    if len(later) > 4:
        later = [later[index * (len(later) - 1) // 3] for index in range(4)]
    return None, {"id": str(session_id), "harness": harness, "end": times[-1], "turns": turns,
                  "template": template, "first": first, "later": later, "redirected": redirected,
                  "active_seconds": active, "interrupts": interrupts,
                  "tools": dict(tools), "files": dict(files), "commands": dict(commands)}


def _template(text):
    normalized = re.sub(r"[0-9a-f]{6,}|\d+", "#", text.lower())
    return re.sub(r"\s+", " ", normalized).strip()[:80]


def collect(home, env, now, include_excerpts=True):
    cutoff = now - HISTORY_DAYS * 86400
    origins = Origins(str(home))
    stats = Counter()
    found = {}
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
            if {"subagents", "workflows"}.intersection(real.parts[:-1]):
                stats["machine_started"] += 1
                continue
            try:
                if os.path.getmtime(path) < cutoff:
                    stats["outside_window"] += 1
                    continue
                reason, session = _session(path, harness.NAME, origins, cutoff, now, reader, include_excerpts)
            except (OSError, TypeError, ValueError, RecursionError):
                stats["unreadable"] += 1
                continue
            if reason:
                stats[reason] += 1
                continue
            key = (session["harness"], session["id"])
            if key in found:
                stats["duplicate"] += 1
                if found[key]["end"] >= session["end"]:
                    continue
            found[key] = session
    firsts = Counter(row["template"] for row in found.values())
    typed = []
    for row in found.values():
        template = row.pop("template")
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
            "first": row["first"], "later": row["later"]}


def length_label(row):
    return "M" if row["active_seconds"] >= 600 or row["turns"] >= 8 else "S"


def local_label(row):
    turns = row["turns"]
    build = any(row["files"].get(kind) for kind in ("code", "ui", "infra", "data"))
    build |= bool(row["commands"].get("commit")) and set(row["files"]) != {"docs"}
    pair = turns > 1
    steered = row["interrupts"] or row["redirected"]
    return ("B" if build else "E") + ("P" if pair else "D") + ("-" if not pair else "C" if steered else "F") + (
        length_label(row))
