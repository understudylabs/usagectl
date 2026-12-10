"""Claude Code: ~/.claude/projects/**/*.jsonl and ~/.config/claude/projects
(${XDG_CONFIG_HOME}/claude), incl. subagents/ and subagents/workflows/
folders, plus config profiles nested in ~/.claude (~/.claude/<profile>/ with
its own projects/ and settings.json; Conductor and profile switchers set
CLAUDE_CONFIG_DIR to one). CLAUDE_CONFIG_DIR (comma-separated config folders,
or their projects/ folders) replaces all of these defaults.

One assistant reply is written on several lines with the same message.id
(one per content block); traces.load dedupes them globally. Kept records: assistant lines with
usage, `pr-link` records and tool-list change attachments (deferred tools or
MCP instructions delta) and compact boundaries, which the cache-bust rule uses
as reasons.
"""
import glob
import json
import os

from ..traces import Call, PrLink, env_roots, normalize_model, parse_file_cached, parse_ts, xdg_dir

NAME = "claude_code"
ROOT = ".claude/projects"

MARK_USAGE = '"usage"'
MARK_PR = '"pr-link"'
MARK_TOOLS = ('"deferred_tools_delta"', '"mcp_instructions_delta"')
MARK_COMPACT = '"compact_boundary"'


def roots(home, env=None, include_missing=False):
    """projects/ folders to read, each once."""
    out, seen = [], set()
    defaults = [os.path.join(xdg_dir(home, "XDG_CONFIG_HOME", ".config", env), "claude"), os.path.join(home, ".claude")]
    dirs = env_roots(home, "CLAUDE_CONFIG_DIR", defaults, env=env)
    if dirs == [os.path.join(home, d) for d in defaults]:
        dirs += profiles(os.path.join(home, ".claude"))
    for d in dirs:
        p = d if os.path.basename(d.rstrip(os.sep)) == "projects" and not os.path.isdir(os.path.join(d, "projects")) \
            else os.path.join(d, "projects")
        real = os.path.realpath(p)
        if (include_missing or os.path.isdir(p)) and real not in seen:
            seen.add(real)
            out.append(p)
    return out


def profiles(config):
    """Claude config folders nested one level inside `config`, e.g. ~/.claude/work/."""
    try:
        names = sorted(os.listdir(config))
    except OSError:
        return []
    return [os.path.join(config, n) for n in names if n != "projects"
            and os.path.isdir(os.path.join(config, n, "projects"))
            and os.path.isfile(os.path.join(config, n, "settings.json"))]


def exists(home):
    return bool(roots(home))


def list_files(home, env=None):
    out = []
    for r in roots(home, env):
        out += glob.glob(os.path.join(r, "**", "*.jsonl"), recursive=True)
    return out


def _kind(path, sidechain):
    p = path.replace(os.sep, "/")
    if "/subagents/workflows/" in p:
        return "workflow"
    if "/subagents/" in p or sidechain:
        return "subagent"
    return "main"


def _parse_file(path, quality):
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        quality.files_unreadable += 1
        return None
    quality.file_read(NAME)
    pending_tools = set()   # file keys with a tool-list change since their last call
    pending_compact = {}     # file key -> summary tokens, compacted since their last call
    records = []
    try:
        for line in fh:
            has_usage = MARK_USAGE in line
            has_pr = MARK_PR in line
            has_tools = (not has_usage) and (MARK_TOOLS[0] in line or MARK_TOOLS[1] in line)
            has_compact = (not has_usage) and MARK_COMPACT in line
            if not (has_usage or has_pr or has_tools or has_compact):
                continue
            quality.lines_seen += 1
            try:
                d = json.loads(line)
            except ValueError:
                quality.lines_skipped += 1
                continue
            if not isinstance(d, dict):
                quality.lines_skipped += 1
                continue
            t = d.get("type")
            side = bool(d.get("isSidechain"))
            fkey = path + ("#sidechain" if side and "/subagents/" not in path else "")
            if t == "pr-link":
                try:
                    records.append(PrLink(NAME, d.get("sessionId"), str(d["prRepository"]), int(d["prNumber"]),
                                          parse_ts(d.get("timestamp")), fkey))
                except (KeyError, TypeError, ValueError):
                    quality.skip("pr-link fields")
                continue
            if t == "system" and d.get("subtype") == "compact_boundary":
                meta = d.get("compactMetadata")
                post = meta.get("postTokens") if isinstance(meta, dict) else None
                ok = isinstance(post, int) and not isinstance(post, bool) and post > 0
                pending_compact[fkey] = post if ok else None
                continue
            if t == "attachment":
                a = d.get("attachment")
                if isinstance(a, dict) and a.get("type") in ("deferred_tools_delta", "mcp_instructions_delta"):
                    pending_tools.add(fkey)
                continue
            if t != "assistant":
                continue
            c = _call(d, path, fkey, quality)
            if c is None:
                continue
            if fkey in pending_tools:
                c.tools_changed = True
                pending_tools.discard(fkey)
            if fkey in pending_compact:
                c.compacted = True
                c.summary_tokens = pending_compact.pop(fkey)
            records.append(c)
    except OSError:
        quality.files_unreadable += 1
        return None
    finally:
        fh.close()
    return records, {}


def scan(home, read_from, quality, progress=None):
    files = []
    for f in list_files(home):
        try:
            if os.path.getmtime(f) < read_from:
                continue
        except OSError:
            quality.files_unreadable += 1
            continue
        files.append(f)
    if progress:
        progress("Claude Code", len(files))
    step = getattr(progress, "step", None)
    for path in files:
        res = parse_file_cached(NAME, path, quality, _parse_file)
        if step:
            step()
        if res is None:
            continue
        for rec in res[0]:
            yield rec


def _call(d, path, fkey, quality):
    m = d.get("message")
    if not isinstance(m, dict):
        return None
    u = m.get("usage")
    if not isinstance(u, dict):
        return None
    raw_model = m.get("model")
    if raw_model == "<synthetic>":
        quality.synthetic_ignored += 1
        return None
    missing = []
    ts = parse_ts(d.get("timestamp"))
    if ts is None:
        quality.skip("timestamp")
        return None
    model = normalize_model(raw_model)
    if not model:
        missing.append("model")
        model = "?"
    try:
        cc = u.get("cache_creation")
        total_w = int(u.get("cache_creation_input_tokens") or 0)
        if isinstance(cc, dict) and ("ephemeral_5m_input_tokens" in cc or "ephemeral_1h_input_tokens" in cc):
            cw5 = int(cc.get("ephemeral_5m_input_tokens") or 0)
            cw1h = int(cc.get("ephemeral_1h_input_tokens") or 0)
        else:
            cw5, cw1h = total_w, 0
        inp = int(u.get("input_tokens") or 0)
        out = int(u.get("output_tokens") or 0)
        cr = int(u.get("cache_read_input_tokens") or 0)
        det = u.get("output_tokens_details") or {}
        reasoning = int(det.get("thinking_tokens") or 0) if isinstance(det, dict) else 0
    except (TypeError, ValueError):
        quality.skip("usage")
        return None
    ttl = d.get("promptCacheRequested")
    if ttl not in ("1h", "5m"):
        missing.append("cache TTL")
        ttl = "1h" if cw1h else ("5m" if cw5 else None)
    effort = d.get("effort") or d.get("perTurnEffort")
    if effort not in ("low", "medium", "high", "xhigh", "max"):
        missing.append("effort")
        effort = None
    if not d.get("gitBranch"):
        missing.append("branch")
    if not d.get("cwd"):
        missing.append("cwd")
    mid = m.get("id") or d.get("requestId") or d.get("uuid")
    return Call(NAME, mid, ts, model,
                file_key=fkey, session_id=d.get("sessionId"), cwd=d.get("cwd"),
                branch=d.get("gitBranch"), kind=_kind(path, bool(d.get("isSidechain"))),
                effort=effort, ttl=ttl, speed=u.get("speed"), entrypoint=d.get("entrypoint"),
                input=inp, output=out, reasoning=reasoning, cache_read=cr, cw5=cw5, cw1h=cw1h,
                missing=missing)
