"""Where each session came from, why each dollar was spent, and which PR it built.

Public entry points:
- `Origins(home, orca_db=None)` tags every call with its origin:
  what started the session, as tool/role (terminal, orca/bot, subagent, ...).
- `attribute(loaded, origins) -> Breakdown` splits every priced call's $
  into exactly one cause per token class, so causes always sum to the total.
- `pr_costs(breakdown, prlinks) -> PrReport` joins calls to pull requests.

Cause IDs are defined once, in CAUSES below; reports read them from here.
Reports never recompute $: they only read the Breakdown.
"""
import json
import os
import re
import sqlite3

from .traces import DATA, local_day, sqlite_uri, tilde

# ------------------------------------------------------------------ causes

# (id, label). Order = tie-break order in reports. Every report shows these
# same labels (causes, compare, --by cause); each fits a 28-column label.
CAUSES = (
    ("idle_rebuild", "Cache rebuilt after idle"),
    ("context_reread", "Context re-read per call"),
    ("session_start", "Session and subagent starts"),
    ("cache_bust", "Cache lost mid-session"),
    ("context_growth", "New context written to cache"),
    ("output", "Output and thinking"),
    ("uncached_input", "Uncached input"),
    ("unattributed", "Unattributed"),
)
CAUSE_IDS = tuple(c[0] for c in CAUSES)
CAUSE_LABELS = dict(CAUSES)
TTL_SECONDS = {"1h": 3600, "5m": 300}
# The cache counts as lost when a call reads back less than this share of the
# previous call's prompt.
LOST_SHARE = 0.5


def _ttl_s(ttl):
    return TTL_SECONDS.get(ttl, 300)


def ttl_label(ttl):
    return "1 h" if ttl == "1h" else "5 min"


class _Prev(object):
    __slots__ = ("ts", "prompt", "model", "ttl")

    def __init__(self, c):
        self.ts = c.ts
        self.prompt = c.prompt_tokens
        self.model = c.model
        self.ttl = c.ttl


# Cache-write rules, an ordered table of small functions. Each returns
# (cause, detail) or None. The first rule that answers wins.

def _rule_totals(c, prev):
    # Session or interval totals (Droid, Hermes, Goose, Grok turns, Copilot
    # shutdowns) mix many calls' cache writes: no single cause explains them.
    if "per-call usage" in c.missing:
        return "unattributed", "session totals"


def _rule_start(c, prev):
    if prev is None:
        return "session_start", c.kind


def _cache_lost(c, prev):
    return c.cache_read < LOST_SHARE * prev.prompt


def _rule_idle(c, prev):
    if _cache_lost(c, prev) and c.ts - prev.ts > _ttl_s(prev.ttl or c.ttl):
        return "idle_rebuild", prev.ttl or c.ttl or "5m"


def _rule_bust(c, prev):
    if _cache_lost(c, prev):
        if c.compacted:
            return "cache_bust", "compaction"
        if c.model != prev.model:
            return "cache_bust", "model switch"
        if c.tools_changed:
            return "cache_bust", "tool list changed"
        return "cache_bust", "other"


def _rule_growth(c, prev):
    return "context_growth", None


WRITE_RULES = (_rule_totals, _rule_start, _rule_idle, _rule_bust, _rule_growth)


def classify_write(c, prev):
    for rule in WRITE_RULES:
        r = rule(c, prev)
        if r:
            return r
    return "unattributed", None


def _anthropic(c):
    return c.provider == "anthropic"


class Part(object):
    """One slice of one call's $: (call, cause, detail, usd)."""
    __slots__ = ("call", "cause", "detail", "usd")

    def __init__(self, call, cause, detail, usd):
        self.call = call
        self.cause = cause
        self.detail = detail
        self.usd = usd


class Breakdown(object):
    def __init__(self, loaded, parts, total, origins, write_cause=None):
        self.loaded = loaded
        self.parts = parts
        self.total = total
        self.origins = origins
        self.calls = [c for c in loaded.calls if c.in_window]
        # id(call) -> (cause, detail) of its cache write, for every in-window
        # call, priced or not (token reports count unpriced calls too).
        self.write_cause = write_cause or {}

    def by_cause(self, parts=None):
        out = dict((cid, 0.0) for cid in CAUSE_IDS)
        for p in parts if parts is not None else self.parts:
            out[p.cause] += p.usd
        return out

    def group(self, key, parts=None):
        out = {}
        for p in parts if parts is not None else self.parts:
            k = key(p)
            out[k] = out.get(k, 0.0) + p.usd
        return out

    def filter(self, pred):
        return [p for p in self.parts if pred(p)]


def attribute(loaded, origins):
    """Split every priced in-window call into cause parts.

    Rules run per trace file (main or subagent) in timestamp order over all
    loaded calls, including look-back calls before the window, which set the
    state only and are never counted.
    """
    prev_by_file = {}
    parts = []
    write_cause = {}
    total = 0.0
    for c in loaded.calls:          # sorted by time
        if c.origin is None:
            c.origin = origins.tag(c)
        prev = prev_by_file.get(c.file_key)
        if _anthropic(c):
            wcause, wdetail = classify_write(c, prev)
        else:
            wcause, wdetail = "uncached_input", "cache write"
        prev_by_file[c.file_key] = _Prev(c)
        if c.in_window:
            write_cause[id(c)] = (wcause, wdetail)
        if not c.in_window or c.cost is None:
            continue
        cin, cout, cread, cw5, cw1h = c.cost
        total += c.usd
        parts.append(Part(c, "uncached_input", None, cin))
        parts.append(Part(c, "output", c.effort or "unknown", cout))
        parts.append(Part(c, "context_reread", None, cread))
        if cw5 or cw1h:
            parts.append(Part(c, wcause, wdetail, cw5 + cw1h))
    # Partition invariant: causes sum to the priced total; any float residue
    # is shown, never hidden.
    residue = total - sum(p.usd for p in parts)
    if abs(residue) > 1e-6:
        parts.append(Part(None, "unattributed", "residue", residue))
    return Breakdown(loaded, parts, total, origins, write_cause)


# ------------------------------------------------------------------ origins

def _glob_to_regex(glob):
    """`*` = one path segment, `**` = any depth; a trailing `/**` also
    matches the folder itself."""
    tail = ""
    if glob.endswith("/**"):
        glob, tail = glob[:-3], "(?:/.*)?"
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**", i):
            out += ".*"
            i += 2
        elif glob[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(glob[i])
            i += 1
    return re.compile("^" + out + tail + "$")


RUN_NAME = re.compile(r"^(.*\S)\s+run\s+(\d+)$")

_REPO_PATTERNS = [
    re.compile(r"^~/(?:orca|conductor|superset|\.paradev)/(?:workspaces|worktrees|repos)/([^/]+)"),
    re.compile(r"^~/\.paradev/worktrees/([^/]+)"),
]

_SCRATCH_PATTERNS = (
    re.compile(r"^~/Library/Application Support/orca/chat-scratch(?:/|$)"),
    re.compile(r"^~/\.openhands/agent-canvas/workspaces/automation-runs(?:/|$)"),
    re.compile(r"^(?:/private)?/(?:tmp|var/folders)(?:/|$)"),
)


def project_of(cwd_tilde):
    """Repository or folder name of a working directory (in ~ form)."""
    p = cwd_tilde or ""
    if not p:
        return None
    for rx in _REPO_PATTERNS:
        m = rx.match(p)
        if m:
            return m.group(1)
    if p.startswith("~/.orca/bots/"):
        return None
    if any(rx.match(p) for rx in _SCRATCH_PATTERNS):
        return None
    parts = [x for x in p.split("/") if x and x != "~"]
    return parts[-1] if parts else None


def origin_ids(rules_path=None):
    with open(rules_path or os.path.join(DATA, "orchestrators.json")) as fh:
        return tuple(json.load(fh)["origins"])


class Origins(object):
    """Origin tag per session.

    Orca's agent-session-domain.db is opened read-only; only the native
    session id and the chat name are read, and only automation names
    ("<automation> run <N>") are ever kept or printed.
    """

    def __init__(self, home, orca_db=None, rules_path=None):
        self.home = home
        with open(rules_path or os.path.join(DATA, "orchestrators.json")) as fh:
            raw = json.load(fh)
        self.labels = raw["origins"]
        self.rules = []
        for r in raw["rules"]:
            self.rules.append({
                "origin": r["origin"],
                "orca": bool(r.get("orca")),
                "cwd": [_glob_to_regex(g) for g in r.get("cwd", [])],
                "kind": r.get("kind"),
                "harness": r.get("harness"),
                "originator": r.get("originator"),
                "entrypoint": r.get("entrypoint"),
            })
        self.orca = {}            # native session id -> automation name or None
        self.orca_status = "missing"
        self.orca_fallback_sessions = 0   # sessions tagged Orca by the folder/originator rules
        path = orca_db if orca_db is not None else os.path.join(
            home, "Library", "Application Support", "orca", "agent-session-domain.db")
        if path and os.path.exists(path):
            self._load_orca(path)
        self._cache = {}

    def _load_orca(self, path):
        try:
            con = sqlite3.connect(sqlite_uri(path), uri=True, timeout=1.0)
            try:
                rows = con.execute(
                    "select json_extract(h.value, '$.handle.sessionId'), "
                    "json_extract(h.value, '$.handle.threadId'), "
                    "json_extract(r.record_json, '$.conversationName') "
                    "from agent_session_records r join json_each("
                    "case when json_valid(r.record_json) then r.record_json end, '$.providerHandleChain') h "
                    "on h.type = 'object'"
                ).fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError:
            self.orca_status = "unreadable"
            self.orca = {}
            return
        for sid, tid, name in rows:
            auto = None
            if isinstance(name, str):
                m = RUN_NAME.match(name.strip())
                if m:
                    auto = m.group(1)
            for k in (sid, tid):
                if k:
                    # An id seen once as an automation run stays one.
                    self.orca[k] = self.orca.get(k) or auto
        self.orca_status = "ok"

    @property
    def footer_note(self):
        """Shown only when it matters: Orca sessions were found by the fallback
        rules but Orca's session database could not be read (missing, locked,
        unknown schema), so automation runs could not be told apart. People
        without Orca never see it; --json always carries `orca_db`."""
        if self.orca_status == "ok" or not self.orca_fallback_sessions:
            return None
        return "Orca automation runs not detected (Orca session database %s)" % self.orca_status

    def label(self, origin_id):
        return self.labels.get(origin_id, origin_id)

    def _orca_split(self, cwd_t):
        if cwd_t and cwd_t.startswith("~/.orca/bots/"):
            bot = cwd_t[len("~/.orca/bots/"):].split("/", 1)[0]
            return "orca/bot", bot or None
        return "orca/worker", project_of(cwd_t)

    def tag(self, c):
        key = (c.harness, c.session_id, c.cwd, c.kind, c.originator, c.entrypoint)  # every rule input
        hit = self._cache.get(key)
        if hit is None:
            hit = self._cache[key] = self._tag(c)
        return hit

    def _tag(self, c):
        cwd_t = tilde(c.cwd, self.home) if c.cwd else None
        if c.session_id and c.session_id in self.orca:
            auto = self.orca[c.session_id]
            if auto:
                return "orca/automation", auto
            return self._orca_split(cwd_t)
        for r in self.rules:
            if r["cwd"] and not (cwd_t and any(rx.match(cwd_t) for rx in r["cwd"])):
                continue
            if r["harness"] and c.harness not in r["harness"]:
                continue
            if r["kind"] and c.kind not in r["kind"]:
                continue
            if r["originator"] and c.originator not in r["originator"]:
                continue
            if r["entrypoint"] and c.entrypoint not in r["entrypoint"]:
                continue
            if r["orca"]:
                self.orca_fallback_sessions += 1
                return self._orca_split(cwd_t)
            return r["origin"], project_of(cwd_t)
        return "terminal", project_of(cwd_t)


# ------------------------------------------------------------------ active time

ACTIVE_GAP_S = 300


def active_seconds(calls):
    """Wall-clock time with calls less than 5 minutes apart (all sessions merged)."""
    ts = sorted(c.ts for c in calls)
    total = 0.0
    for a, b in zip(ts, ts[1:]):
        if b - a < ACTIVE_GAP_S:
            total += b - a
    return total


# ------------------------------------------------------------------ PR join

class AmbiguousPR(object):
    """A branch that more than one PR was opened from."""

    def __init__(self, prs):
        self.prs = tuple(sorted(prs))

    def __eq__(self, other):
        return isinstance(other, AmbiguousPR) and self.prs == other.prs

    def __hash__(self):
        return hash(self.prs)

    def __repr__(self):
        return "AmbiguousPR(%s)" % pr_label(self)


def pr_label(key):
    """'repo#7', or 'repo#7 / repo#9' for an ambiguous branch (stable sort key)."""
    prs = key.prs if isinstance(key, AmbiguousPR) else (key,)
    return " / ".join("%s#%d" % (r, n) for r, n in prs)


MAIN_BRANCHES = ("main", "master", "HEAD", "trunk", "develop")


class PrRow(object):
    __slots__ = ("key", "build", "coordination", "sessions", "harnesses", "split", "last_build", "last")

    def __init__(self, key):
        self.key = key            # (repo, number) or AmbiguousPR
        self.build = 0.0
        self.coordination = 0.0
        self.sessions = set()
        self.harnesses = set()
        self.split = {}           # --by key -> [build $, coordination $]
        self.last_build = None    # time of the last call on the PR's branch
        self.last = None          # time of the last call counted for the PR

    @property
    def total(self):
        return self.build + self.coordination

    @property
    def when(self):
        """When the PR counts in `prs --stats`: its last call on its branch,
        else (a PR with coordination only) its last linked call. Merge times
        are not in local logs."""
        return self.last_build if self.last_build is not None else self.last

    def _add(self, c, usd, kind, keyf):
        if kind == 0:
            self.build += usd
            self.last_build = c.ts if self.last_build is None else max(self.last_build, c.ts)
        else:
            self.coordination += usd
        self.last = c.ts if self.last is None else max(self.last, c.ts)
        self.sessions.add(c.session_id)
        self.harnesses.add(c.harness)
        if keyf is not None:
            self.split.setdefault(keyf(c), [0.0, 0.0])[kind] += usd


class PrReport(object):
    def __init__(self, rows, no_pr, no_pr_sessions, total, linked_calls=()):
        self.rows = rows
        self.no_pr = no_pr
        self.no_pr_sessions = no_pr_sessions
        self.total = total
        self.linked_calls = list(linked_calls)   # calls whose $ went to a PR (build or coordination)


def pr_costs(breakdown, prlinks, counted=None, keyf=None):
    """Cost per PR. Build = calls on the PR's branch (any session, any
    harness that records the branch). Coordination = calls of a session that
    linked the PR but ran on another branch (e.g. an orchestrator on main).
    A branch linked to several PRs gives an ambiguous row naming them all.
    `counted`: the in-window calls to count (default: all of the breakdown's).
    `keyf`: call -> --by key; each row then keeps its $ per key in `split`."""
    home = breakdown.origins.home
    all_calls = breakdown.loaded.calls

    def known_repo(cwd):
        """Repo name from a known workspace layout (Orca, Conductor, ...), else None."""
        p = tilde(cwd, home) if cwd else None
        if not p:
            return None
        for rx in _REPO_PATTERNS:
            m = rx.match(p)
            if m:
                return m.group(1).lower()
        return None

    def in_repo(c, repo):
        known = known_repo(c.cwd)
        if known:
            return known == repo
        # Unknown layout: the repo must be one of the folders on the path
        # (e.g. ~/code/usagectl/sub). A clone under another name stays "No PR".
        p = tilde(c.cwd, home) if c.cwd else ""
        return repo in [x.lower() for x in p.split("/")]

    # Branch of each session at a given time: nearest call of that session.
    by_session = {}
    for c in all_calls:
        if c.session_id:
            by_session.setdefault(c.session_id, []).append(c)

    branch_prs = {}          # branch -> set of (repo, number) opened from it
    session_prs = {}         # session id -> set of (repo, number)
    session_pr_links = {}    # session id -> [(ts, (repo, number))]
    session_branch_repo = {} # (session id, branch) -> set of (repo, number) for locally renamed clones
    for link in prlinks:
        pr = (link.repo.split("/")[-1], link.number)
        if link.session_id:
            session_prs.setdefault(link.session_id, set()).add(pr)
            if link.ts is not None:
                session_pr_links.setdefault(link.session_id, []).append((link.ts, pr))
        calls = by_session.get(link.session_id) or []
        if not calls:
            continue
        ts = link.ts if link.ts is not None else calls[-1].ts
        near = min(calls, key=lambda c: abs(c.ts - ts))
        if not near.branch or near.branch in MAIN_BRANCHES:
            continue
        here = known_repo(near.cwd)
        if here and here != pr[0].lower():
            # Either an orchestrator in another repo linked it, or the local checkout
            # folder has a different name (e.g. `app-v1` for repo `app`).
            # Only the linking session itself can build-match its own branch when the
            # local folder name is a prefix/suffix variant of the repo name.
            if here.startswith(pr[0].lower() + "-") or pr[0].lower().startswith(here + "-"):
                session_branch_repo.setdefault((link.session_id, near.branch), set()).add(pr)
            continue   # an orchestrator in another repo linked it: coordination only
        branch_prs.setdefault(near.branch, set()).add(pr)

    def build_target(c):
        if not c.branch or c.branch in MAIN_BRANCHES:
            return None
        prs = [pr for pr in branch_prs.get(c.branch, ()) if in_repo(c, pr[0].lower())]
        if not prs and c.session_id:
            prs = sorted(session_branch_repo.get((c.session_id, c.branch), ()))
        if not prs:
            return None
        return prs[0] if len(prs) == 1 else AmbiguousPR(prs)

    # Split long-running sessions (e.g. multi-day bot chats) into activity bursts separated
    # by > 4 h of idle time, so a pr-link only attributes the burst around it rather than
    # unrelated conversations from days earlier or later.
    BURST_GAP_S = 4 * 3600
    call_burst_prs = {}      # id(call) -> set of (repo, number)
    for sid, calls in by_session.items():
        links = session_pr_links.get(sid)
        if not links or not calls:
            continue
        bursts = [[calls[0]]]
        for c in calls[1:]:
            if c.ts - bursts[-1][-1].ts > BURST_GAP_S:
                bursts.append([c])
            else:
                bursts[-1].append(c)
        if len(bursts) <= 1:
            continue
        for b_calls in bursts:
            b_lo, b_hi = b_calls[0].ts - BURST_GAP_S, b_calls[-1].ts + BURST_GAP_S
            matched = set(pr for ts, pr in links if b_lo <= ts <= b_hi)
            for c in b_calls:
                call_burst_prs[id(c)] = matched

    rows = {}
    no_pr, no_pr_sessions, linked_calls = 0.0, set(), []
    filtered = counted is not None
    counted = breakdown.calls if counted is None else counted
    for c in counted:
        if c.usd is None:
            continue
        target = build_target(c)
        if target is not None:
            rows.setdefault(target, PrRow(target))._add(c, c.usd, 0, keyf)
            linked_calls.append(c)
            continue
        linked = call_burst_prs[id(c)] if id(c) in call_burst_prs else session_prs.get(c.session_id)
        if linked:
            share = c.usd / len(linked)
            for pr in sorted(linked):
                rows.setdefault(pr, PrRow(pr))._add(c, share, 1, keyf)
            linked_calls.append(c)
            continue
        no_pr += c.usd
        no_pr_sessions.add(c.session_id)
    ordered = sorted(rows.values(), key=lambda r: (-round(r.total, 9), pr_label(r.key)))
    total = breakdown.total if not filtered else sum(c.usd for c in counted if c.usd is not None)
    return PrReport(ordered, no_pr, no_pr_sessions, total, linked_calls)


def day_of(part):
    return local_day(part.call.ts) if part.call is not None else None
