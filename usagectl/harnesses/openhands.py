"""OpenHands: conversations saved by the OpenHands Software Agent SDK (the
OpenHands CLI, the local GUI / agent canvas and the agent server).

Format read from OpenHands/software-agent-sdk (openhands-sdk/openhands/sdk:
conversation/state.py, conversation/conversation_stats.py,
llm/utils/metrics.py, llm/utils/telemetry.py, event/). Each conversation is a
folder <id>/ with base_state.json and events/event-NNNNN-<id>.json. Roots:
~/.openhands (OPENHANDS_PERSISTENCE_DIR replaces it), searched two and three
levels deep (conversations/<id>, agent-canvas/dev_conversations/<id>, ...),
and OPENHANDS_CONVERSATIONS_DIR when set.

base_state.json `stats.usage_to_metrics` maps each LLM role (default,
condenser, ...) to its metrics; `token_usages` holds one record per model
call: model, prompt_tokens, completion_tokens, cache_read_tokens,
cache_write_tokens, reasoning_tokens, response_id. The SDK fills them from
litellm's usage, where prompt_tokens includes both cache classes (OpenAI
convention, also for Anthropic: litellm adds cache reads and writes into
prompt_tokens) and completion_tokens includes reasoning. So uncached input =
prompt - cache read - cache write; a record whose prompt is below its own
cache counts cannot include them and is read as uncached.

A call is dated by the earliest event of the same conversation whose
`llm_response_id` is its response id (event timestamps are local time,
without offset). A record with no such event is not counted (records
skipped: timestamp); this is also what drops a sub-conversation's calls that
the parent's ledger repeats. Calls are keyed by response id, so a copy in a
forked conversation counts once.

ACP conversations (agent.kind ACPAgent, role `acp-managed`) run another
harness (Claude Code, Codex, ...) that logs its own usage; they are not read
here, and the footer says how many were left out. No message, tool or
prompt content is kept: only the numbers, ids, model, working folder and
times.
"""
import glob
import json
import os

from ..traces import Call, env_roots, mtime_ok, normalize_model, parse_ts

NAME = "openhands"


def roots(home):
    return env_roots(home, "OPENHANDS_PERSISTENCE_DIR", [".openhands"], single=True)


def conversation_dirs(home):
    from ..traces import _ENV
    pats = []
    for r in roots(home):
        pats += [os.path.join(r, "*", "*", "base_state.json"), os.path.join(r, "*", "*", "*", "base_state.json")]
    extra = (_ENV.get("OPENHANDS_CONVERSATIONS_DIR") or "").strip()
    if extra:
        pats.append(os.path.join(os.path.abspath(os.path.expanduser(extra)), "*", "base_state.json"))
    out, seen = [], set()
    for pat in pats:
        for p in sorted(glob.glob(pat)):
            d = os.path.dirname(p)
            real = os.path.realpath(d)
            if real not in seen and os.path.isdir(os.path.join(d, "events")):
                seen.add(real)
                out.append(d)
    return out


def exists(home):
    return bool(conversation_dirs(home))


def _n(d, k):
    v = d.get(k) if isinstance(d, dict) else None
    return max(int(v), 0) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def response_times(folder, wanted):
    """{response id: earliest event time} for the ids in `wanted`."""
    out = {}
    for p in glob.glob(os.path.join(folder, "events", "*.json")):
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if "llm_response_id" not in text:
            continue
        try:
            e = json.loads(text)
        except ValueError:
            continue
        rid = e.get("llm_response_id") if isinstance(e, dict) else None
        if rid not in wanted:
            continue
        ts = parse_ts(e.get("timestamp"))
        if ts is not None and (rid not in out or ts < out[rid]):
            out[rid] = ts
    return out


def _meta(folder):
    try:
        with open(os.path.join(folder, "meta.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def scan(home, read_from, quality, progress=None):
    folders = [d for d in conversation_dirs(home) if mtime_ok(os.path.join(d, "base_state.json"), read_from, quality)]
    if progress:
        progress("OpenHands", len(folders))
    acp = 0
    for folder in folders:
        try:
            with open(os.path.join(folder, "base_state.json"), encoding="utf-8", errors="replace") as fh:
                state = json.load(fh)
        except OSError:
            quality.files_unreadable += 1
            continue
        except ValueError:
            quality.lines_seen += 1
            quality.lines_skipped += 1
            continue
        if not isinstance(state, dict):
            continue
        quality.file_read(NAME)
        agent = state.get("agent") if isinstance(state.get("agent"), dict) else {}
        stats = state.get("stats") if isinstance(state.get("stats"), dict) else {}
        roles = stats.get("usage_to_metrics") if isinstance(stats.get("usage_to_metrics"), dict) else {}
        if agent.get("kind") == "ACPAgent" or "acp-managed" in roles:
            if any(isinstance(m, dict) and m.get("token_usages") for m in roles.values()):
                acp += 1
            continue
        records = []
        for role, metrics in sorted(roles.items()):
            usages = metrics.get("token_usages") if isinstance(metrics, dict) else None
            if not isinstance(usages, list):
                continue
            for i, u in enumerate(usages):
                if isinstance(u, dict):
                    records.append((role, i, u))
        if not records:
            continue
        times = response_times(folder, set(u.get("response_id") for _r, _i, u in records if u.get("response_id")))
        conv = state.get("id") if isinstance(state.get("id"), str) and state.get("id") else os.path.basename(folder)
        ws = state.get("workspace") if isinstance(state.get("workspace"), dict) else {}
        cwd = ws.get("working_dir") if isinstance(ws.get("working_dir"), str) and ws.get("working_dir") else None
        meta = _meta(folder)
        parent = meta.get("parent_conversation_id")
        for role, i, u in records:
            quality.lines_seen += 1
            prompt, out, reasoning = _n(u, "prompt_tokens"), _n(u, "completion_tokens"), _n(u, "reasoning_tokens")
            cr, cw = _n(u, "cache_read_tokens"), _n(u, "cache_write_tokens")
            inp = prompt - cr - cw if prompt >= cr + cw else prompt
            if not (inp or out or cr or cw):
                continue
            rid = u.get("response_id") if isinstance(u.get("response_id"), str) and u.get("response_id") else None
            ts = times.get(rid) if rid else None
            if ts is None:
                quality.skip("timestamp")
                continue
            raw = u.get("model") if isinstance(u.get("model"), str) and u.get("model").strip() else None
            raw = raw or (metrics_model(roles.get(role)))
            missing = ["effort"] + ([] if cwd else ["cwd"])
            model = normalize_model(raw) if raw else None
            if not model:
                missing.append("model")
                model = "?"
            kind = "subagent" if parent else "main"
            yield Call(NAME, rid or "%s:%s:%d" % (conv, role, i), ts, model, file_key=folder,
                       session_id=parent or conv, cwd=cwd, kind=kind,
                       input=inp, output=out, reasoning=min(reasoning, out), cache_read=cr, cw5=cw,
                       missing=missing)
    if acp:
        quality.note("OpenHands: %d ACP conversation%s not read here; the agent %s ran logs its own usage"
                     % (acp, "" if acp == 1 else "s", "it" if acp == 1 else "they"))


def metrics_model(metrics):
    m = metrics.get("model_name") if isinstance(metrics, dict) else None
    return m if isinstance(m, str) and m.strip() and m != "default" else None
