"""Codex: ~/.codex/sessions/**/*.jsonl and *.jsonl.zst (and archived_sessions),
plus config folders nested one level inside ~/.codex that have their own
sessions/ (~/.codex/<name>/sessions). CODEX_HOME (comma-separated) replaces
all of these.

One call per `token_usage_record` (keyed by response id). Files without any such record
fall back to `event_msg/token_count` info.last_token_usage, skipping repeated
events whose running total did not change; those calls are keyed by time and
running total so a forked rollout's copied events are counted once. OpenAI-style input_tokens include
cached and cache-write tokens, so uncached input = input - cached - cache_write;
output_tokens already include reasoning tokens.

Compressed rollouts (`.jsonl.zst`) are read with Python 3.14's
`compression.zstd`, else the `zstd` command, else skipped and counted in the
footer. A rollout that ends in a partial zstd frame (still
being written, or cut by a crash) keeps the complete frames before the cut,
with a footer note.
"""
import glob
import json
import os
import shutil
import subprocess

from ..traces import Call, env_roots, normalize_model, profiles, unset, parse_file_cached, parse_ts

NAME = "codex"
ROOTS = ("sessions", "archived_sessions")
MARKS = ('"token_usage_record"', '"token_count"', '"session_meta"', '"turn_context"')


def roots(home, env=None):
    dirs = env_roots(home, "CODEX_HOME", [".codex"], env=env)
    if unset("CODEX_HOME", env):
        dirs += profiles(dirs[0], "sessions")  # ~/.codex/<name>/sessions
    return [os.path.join(d, r) for d in dirs for r in ROOTS]


def exists(home):
    return any(os.path.isdir(b) for b in roots(home))


def list_files(home, env=None):
    out = []
    for base in roots(home, env):
        out += glob.glob(os.path.join(base, "**", "*.jsonl"), recursive=True)
        out += glob.glob(os.path.join(base, "**", "*.jsonl.zst"), recursive=True)
    return out


# ------------------------------------------------------------ zstd readers

def _python_zstd():
    try:
        from compression import zstd  # Python 3.14+
        return zstd
    except ImportError:
        return None


def zstd_reader():
    """Name of the available reader: 'python', 'zstd command' or None."""
    if _python_zstd() is not None:
        return "python"
    if shutil.which("zstd"):
        return "zstd command"
    return None


_ZSTD_MAGIC = 0xFD2FB528


def complete_frames(data):
    """Length of the longest prefix of `data` made of whole zstd frames.

    A log that is still being written (or was cut by a crash) can end in a
    partial frame; the frames before it are complete and readable. Walks the
    frame and block headers only (RFC 8878), without decompressing.
    Skippable frames count as frames. Returns 0 when the first frame is
    already broken or `data` is not zstd at all."""
    n, pos, good = len(data), 0, 0
    while pos + 4 <= n:
        magic = int.from_bytes(data[pos:pos + 4], "little")
        if 0x184D2A50 <= magic <= 0x184D2A5F:            # skippable frame
            if pos + 8 > n:
                break
            end = pos + 8 + int.from_bytes(data[pos + 4:pos + 8], "little")
            if end > n:
                break
            pos = good = end
            continue
        if magic != _ZSTD_MAGIC or pos + 5 > n:
            break
        fhd = data[pos + 4]
        fcs_flag, single, checksum, dict_flag = fhd >> 6, (fhd >> 5) & 1, (fhd >> 2) & 1, fhd & 3
        hdr = 1 + (0 if single else 1) + (0, 1, 2, 4)[dict_flag] + \
            ((1 if single else 0), 2, 4, 8)[fcs_flag]
        p = pos + 4 + hdr
        last = False
        while not last:
            if p + 3 > n:
                return good
            bh = int.from_bytes(data[p:p + 3], "little")
            last, btype, size = bh & 1, (bh >> 1) & 3, bh >> 3
            if btype == 3:
                return good                                  # reserved block type: corrupt
            p += 3 + (1 if btype == 1 else size)
            if p > n:
                return good
        p += 4 if checksum else 0
        if p > n:
            break
        pos = good = p
    return good


def read_zst_frames(path, reader):
    """(text, torn) for a zstd file: the decompressed text of its complete
    frames, and whether a partial frame at the end was left out. text is None
    when nothing can be read (no complete frame, corrupt data, no reader)."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None, False
    good = complete_frames(data)
    torn = 0 < good < len(data)
    if good == 0:
        return None, False
    text = decompress(data[:good], reader)
    return (text, torn) if text is not None else (None, False)


def decompress(data, reader):
    """Text of zstd-compressed bytes (whole frames), or None."""
    mod = _python_zstd() if reader == "python" else None
    errors = (OSError, ValueError, subprocess.CalledProcessError)
    if mod is not None and hasattr(mod, "ZstdError"):
        errors = errors + (mod.ZstdError,)
    try:
        if mod is not None:
            return mod.decompress(data).decode("utf-8", errors="replace")
        if reader == "zstd command":
            exe = shutil.which("zstd")
            if not exe:
                return None
            res = subprocess.run([exe, "-dcq"], input=data,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
            return res.stdout.decode("utf-8", errors="replace")
    except errors:
        return None
    return None


def read_zst(path, reader):
    """Decompressed text of the file's complete frames, or None."""
    return read_zst_frames(path, reader)[0]


def torn_note(quality, label, n):
    if n:
        quality.note("%s: %d compressed log%s end%s in a partial frame (still being written or cut); "
                     "the complete frames before it were read" % (label, n, "" if n == 1 else "s", "s" if n == 1 else ""))


# ------------------------------------------------------------ parsing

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
        progress("Codex", len(files))
    step = getattr(progress, "step", None)
    reader = zstd_reader()
    torn = 0

    def _parse(path, q):
        extra = {}
        if path.endswith(".zst"):
            if reader is None:
                q.zst_skipped += 1
                return None
            text, cut = read_zst_frames(path, reader)
            if text is None:
                q.zst_skipped += 1
                return None
            q.zst_read += 1
            q.zst_reader = reader
            extra = {"zr": 1, "zrd": reader, "torn": 1 if cut else 0}
            lines = text.splitlines()
        else:
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                q.files_unreadable += 1
                return None
        q.file_read(NAME)
        return list(parse_lines(lines, path, q)), extra

    for path in files:
        extra_key = (reader or "none") if path.endswith(".zst") else None
        res = parse_file_cached(NAME, path, quality, _parse, extra_key=extra_key)
        if step:
            step()
        if res is None:
            continue
        records, meta = res
        torn += meta.get("torn", 0)
        for c in records:
            yield c
    torn_note(quality, "Codex", torn)


def _usage(u):
    inp = int(u.get("input_tokens") or 0)
    cr = int(u.get("cached_input_tokens") or 0)
    cw = int(u.get("cache_write_input_tokens") or 0)
    return {"input": max(inp - cr - cw, 0), "cache_read": cr, "cw5": cw,
            "output": int(u.get("output_tokens") or 0),
            "reasoning": int(u.get("reasoning_output_tokens") or 0)}


def parse_lines(lines, path, quality):
    rows = []
    for line in lines:
        if not any(m in line for m in MARKS):
            continue
        quality.lines_seen += 1
        try:
            d = json.loads(line)
        except ValueError:
            quality.lines_skipped += 1
            continue
        if isinstance(d, dict):
            rows.append(d)
    meta = {}
    for d in rows:
        if d.get("type") == "session_meta" and isinstance(d.get("payload"), dict):
            meta = d["payload"]
            break
    thread = meta.get("id") or meta.get("session_id") or os.path.basename(path)
    src = meta.get("source")
    parent = None
    if isinstance(src, dict):
        sub = src.get("subagent")
        if isinstance(sub, dict):
            parent = (sub.get("thread_spawn") or {}).get("parent_thread_id")
    git = meta.get("git") if isinstance(meta.get("git"), dict) else {}
    cwd = meta.get("cwd")
    has_records = any(d.get("type") == "token_usage_record" for d in rows)
    model, effort = None, None
    last_total = None
    for d in rows:
        t = d.get("type")
        p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        if t == "turn_context":
            model = p.get("model") or model
            effort = p.get("effort") or effort
            cwd = cwd or p.get("cwd")
            continue
        usage, key = None, None
        if t == "token_usage_record":
            usage = p.get("usage")
            key = p.get("response_id") or "%s:%s" % (thread, d.get("ordinal"))
        elif not has_records and t == "event_msg" and p.get("type") == "token_count":
            info = p.get("info") if isinstance(p.get("info"), dict) else {}
            if not isinstance(info.get("total_token_usage"), dict):
                continue   # e.g. a rate-limit-only event: no usage, and no new running total
            total = json.dumps(info["total_token_usage"], sort_keys=True)
            if total == last_total:
                continue
            last_total = total
            usage = info.get("last_token_usage")
            # No response id here: key on time + running total, not the thread id, so the
            # copy of this event in a forked or resumed rollout dedupes against the original.
            key = "token_count:%s:%s" % (d.get("timestamp"), total)
        if not isinstance(usage, dict):
            continue
        ts = parse_ts(d.get("timestamp"))
        if ts is None:
            quality.skip("timestamp")
            continue
        missing = []
        norm = normalize_model(model)
        if not norm:
            missing.append("model")
            norm = "?"
        eff = effort if effort in ("low", "medium", "high", "xhigh", "max") else None
        if eff is None:
            missing.append("effort")
        try:
            u = _usage(usage)
        except (TypeError, ValueError):
            quality.skip("usage")
            continue
        yield Call(NAME, key, ts, norm, file_key=path, session_id=parent or thread, cwd=cwd,
                   branch=git.get("branch"), kind="subagent" if parent else "main", effort=eff,
                   originator=meta.get("originator"), missing=missing, **u)
