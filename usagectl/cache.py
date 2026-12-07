"""Local parse cache for trace files (stdlib sqlite3 only, zero network).

Keys each parsed trace file by (adapter, absolute path, mtime_ns, size) under
a schema version. Stores only Call / PrLink numeric/metadata fields and the
file's quality counter deltas — never prompts, replies or tool content.

The cache lives in `${XDG_CACHE_HOME:-~/.cache}/usagectl/parse-v1.sqlite`
(never inside `--dir` or trace folders) with 0700 dir / 0600 file permissions.
Any I/O, SQLite, permission or corruption error falls back silently to parsing.
"""
import json
import os
import sqlite3

from . import traces

SCHEMA_VERSION = 1

# Call fields serialized into the cache (every parsed field; seq/cost/usd/in_window/origin
# are recomputed on load).
_CALL_KEYS = (
    "harness", "msg_id", "ts", "model", "provider", "file_key", "session_id",
    "cwd", "branch", "kind", "effort", "ttl", "speed", "originator", "entrypoint",
    "input", "output", "reasoning", "cache_read", "cw5", "cw1h",
    "tools_changed", "compacted", "summary_tokens", "missing", "claimed_by", "via",
)


def _call_to_list(c):
    return [
        c.harness, c.msg_id, c.ts, c.model, c.provider, c.file_key, c.session_id,
        c.cwd, c.branch, c.kind, c.effort, c.ttl, c.speed, c.originator, c.entrypoint,
        c.input, c.output, c.reasoning, c.cache_read, c.cw5, c.cw1h,
        1 if c.tools_changed else 0, 1 if c.compacted else 0, c.summary_tokens,
        list(c.missing) if c.missing else None, c.claimed_by, c.via,
    ]


def _list_to_call(row):
    return traces.Call(
        row[0], row[1], row[2], row[3],
        provider=row[4], file_key=row[5], session_id=row[6],
        cwd=row[7], branch=row[8], kind=row[9], effort=row[10], ttl=row[11],
        speed=row[12], originator=row[13], entrypoint=row[14],
        input=row[15], output=row[16], reasoning=row[17], cache_read=row[18],
        cw5=row[19], cw1h=row[20],
        tools_changed=bool(row[21]), compacted=bool(row[22]),
        summary_tokens=row[23], missing=row[24] or (),
        claimed_by=row[25], via=row[26],
    )


def _prlink_to_list(p):
    return [p.harness, p.session_id, p.repo, p.number, p.ts, p.file_key]


def _list_to_prlink(row):
    return traces.PrLink(row[0], row[1], row[2], row[3], row[4], row[5])


def cache_path(env=None):
    """Default cache database path under XDG_CACHE_HOME or ~/.cache."""
    e = os.environ if env is None else env
    base = (e.get("XDG_CACHE_HOME") or "").strip()
    if base:
        root = os.path.abspath(os.path.expanduser(base))
    else:
        home = (e.get("HOME") or os.environ.get("HOME") or "").strip()
        root = os.path.join(os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~"), ".cache")
    return os.path.join(root, "usagectl", "parse-v%d.sqlite" % SCHEMA_VERSION)


def _stat_key(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


class ParseCache(object):
    """SQLite-backed per-file parse cache. All failures degrade silently."""

    def __init__(self, path=None, env=None, disabled=False):
        self.path = path if path is not None else cache_path(env)
        self.disabled = bool(disabled)
        self._con = None
        self._pending = []       # (adapter, path, mtime_ns, size, payload_str)
        self._mem = {}           # (adapter, path, mtime_ns, size) -> (records, meta)
        self.hits = 0
        self.misses = 0
        if not self.disabled and self.path:
            self._open()

    def _open(self):
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, mode=0o700, exist_ok=True)
                try:
                    os.chmod(parent, 0o700)
                except OSError:
                    pass
            con = sqlite3.connect(self.path, timeout=0.5)
            try:
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
                con.execute("pragma journal_mode=WAL")
                con.execute("pragma synchronous=NORMAL")
                for suffix in ("-wal", "-shm"):
                    p = self.path + suffix
                    if os.path.exists(p):
                        try:
                            os.chmod(p, 0o600)
                        except OSError:
                            pass
                con.execute(
                    "create table if not exists parsed ("
                    "  adapter text not null,"
                    "  path text not null,"
                    "  mtime_ns integer not null,"
                    "  size integer not null,"
                    "  version integer not null,"
                    "  payload text not null,"
                    "  primary key (adapter, path)"
                    ")"
                )
                con.commit()
                self._con = con
            except (OSError, sqlite3.DatabaseError):
                try:
                    con.close()
                except sqlite3.DatabaseError:
                    pass
                self._con = None
        except (OSError, sqlite3.DatabaseError):
            self._con = None

    def get(self, adapter, path, extra_key=None):
        """Return (records, meta) on hit, else None."""
        if self.disabled:
            return None
        st = _stat_key(path)
        if st is None:
            return None
        mtime_ns, size = st
        apath = os.path.abspath(path)
        key_adapter = adapter if not extra_key else "%s:%s" % (adapter, extra_key)
        mkey = (key_adapter, apath, mtime_ns, size)
        mem = self._mem.get(mkey)
        if mem is not None:
            self.hits += 1
            return mem
        if self._con is None:
            return None
        try:
            row = self._con.execute(
                "select mtime_ns, size, version, payload from parsed where adapter=? and path=?",
                (key_adapter, apath),
            ).fetchone()
        except sqlite3.DatabaseError:
            self._recover()
            return None
        if not row or row[0] != mtime_ns or row[1] != size or row[2] != SCHEMA_VERSION:
            return None
        try:
            data = json.loads(row[3])
            calls = [_list_to_call(r) for r in data.get("c", ())]
            prlinks = [_list_to_prlink(r) for r in data.get("p", ())]
            meta = data.get("m") or {}
        except (ValueError, TypeError, IndexError, KeyError):
            return None
        res = (calls + prlinks, meta)
        self._mem[mkey] = res
        self.hits += 1
        return res

    def put(self, adapter, path, records, meta, extra_key=None):
        """Stage a parsed file entry for commit."""
        if self.disabled:
            return
        st = _stat_key(path)
        if st is None:
            return
        mtime_ns, size = st
        apath = os.path.abspath(path)
        key_adapter = adapter if not extra_key else "%s:%s" % (adapter, extra_key)
        self._mem[(key_adapter, apath, mtime_ns, size)] = (list(records), dict(meta or {}))
        self.misses += 1
        if self._con is None:
            return
        calls = [_call_to_list(r) for r in records if isinstance(r, traces.Call)]
        prlinks = [_prlink_to_list(r) for r in records if isinstance(r, traces.PrLink)]
        payload = json.dumps({"c": calls, "p": prlinks, "m": meta or {}}, separators=(",", ":"))
        self._pending.append((key_adapter, apath, mtime_ns, size, SCHEMA_VERSION, payload))
        if len(self._pending) >= 200:
            self.flush()

    def flush(self):
        if not self._pending or self._con is None:
            self._pending = []
            return
        batch, self._pending = self._pending, []
        try:
            self._con.executemany(
                "insert or replace into parsed (adapter, path, mtime_ns, size, version, payload) "
                "values (?, ?, ?, ?, ?, ?)",
                batch,
            )
            self._con.commit()
        except (OSError, sqlite3.DatabaseError):
            self._recover()

    def _recover(self):
        """On a corrupt cache database, close and unlink it so the next run rebuilds cleanly."""
        if self._con is not None:
            try:
                self._con.close()
            except sqlite3.DatabaseError:
                pass
            self._con = None
        if self.path:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.unlink(self.path + suffix)
                except OSError:
                    pass

    def close(self):
        self.flush()
        if self._con is not None:
            try:
                self._con.close()
            except sqlite3.DatabaseError:
                pass
            self._con = None
        if self.path:
            for suffix in ("", "-wal", "-shm"):
                p = self.path + suffix
                if os.path.exists(p):
                    try:
                        os.chmod(p, 0o600)
                    except OSError:
                        pass


def apply_file_meta(quality, meta):
    """Apply cached per-file Quality counter deltas back onto `quality`."""
    if not meta:
        return
    quality.lines_seen += meta.get("ls", 0)
    quality.lines_skipped += meta.get("lsk", 0)
    quality.synthetic_ignored += meta.get("syn", 0)
    for reason, count in (meta.get("rsk") or {}).items():
        quality.records_skipped[reason] = quality.records_skipped.get(reason, 0) + count
    if meta.get("zr"):
        quality.zst_read += meta["zr"]
    if meta.get("zrd"):
        quality.zst_reader = meta["zrd"]


def capture_file_meta(quality, before_ls, before_lsk, before_syn, before_rsk, zst_read=0, zst_reader=None, torn=0):
    """Compute per-file Quality counter deltas to store in the cache."""
    meta = {}
    d_ls = quality.lines_seen - before_ls
    d_lsk = quality.lines_skipped - before_lsk
    d_syn = quality.synthetic_ignored - before_syn
    if d_ls:
        meta["ls"] = d_ls
    if d_lsk:
        meta["lsk"] = d_lsk
    if d_syn:
        meta["syn"] = d_syn
    rsk = {}
    for k, v in quality.records_skipped.items():
        diff = v - before_rsk.get(k, 0)
        if diff:
            rsk[k] = diff
    if rsk:
        meta["rsk"] = rsk
    if zst_read:
        meta["zr"] = zst_read
    if zst_reader:
        meta["zrd"] = zst_reader
    if torn:
        meta["torn"] = torn
    return meta
