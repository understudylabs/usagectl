"""Write a synthetic home folder for demos, screenshots and golden tests.

Everything here is made up: one fictional developer, two weeks of work on a
fictional shop ("acme/storefront", "acme/checkout-api"), run through Claude
Code (with subagents and a workflow), Codex, opencode and pi, launched from a
terminal, Orca (bot homes, workers, an automation), and Conductor. No real
trace, path, id, prompt or number is used.

In the second week the nightly automation runs less often while bot home
chats still go idle for hours, so `compare` shows one cause down a lot and
one barely moving.

Usage:
  python3 demo/make_demo.py [--out DIR] [--end YYYY-MM-DD]
Then:
  python3 -m usagectl daily --dir DIR      (on the --end day; or pass --until)

Deterministic: the same --end gives byte-identical files. Times are UTC.
Standard library only.
"""
import argparse
import calendar
import json
import os
import random
import shutil
import sqlite3
import subprocess
import time

DEFAULT_END = "2026-12-04"
HOME = "/home/dev"   # the fictional user's home, as recorded inside the traces
SEED = 20261204
# Shape of the week (tuned so the top three causes come from three different origins).
TERM_CALLS, TERM_GROWTH = (330, 380), (350, 900)
BOT_CALLS, BOT_GROWTH, BOT_IDLES = (26, 34), (2500, 6000), 4
WORKER_SIZE, WORKER_GROWTH = (60, 48, 30), (6000, 14000)
PROMPT_TEXT = "(demo prompt text, never shown by usagectl)"
# PR work from 55 to 7 days before the last day, for `prs --stats`: six older weeks, then the
# PRs still open finish in the first detailed week (the last 7 days stay as they are).
HISTORY_DAYS, HISTORY_FIRST_PR = (55, 7), 352


def day_start(day):
    return calendar.timegm(time.strptime(day, "%Y-%m-%d"))


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + ".%03dZ" % int(round((ts % 1) * 1000) % 1000)


class Demo(object):
    def __init__(self, out, end):
        self.out = out
        self.end = day_start(end)                # start of the last day
        self.rnd = random.Random(SEED)
        self.n = 0
        self.orca = []                           # (native session id, chat name)
        self.pr_last = {}                        # PR number -> start of its last working day (history PRs)

    # ------------------------------------------------------------ helpers
    def uid(self, prefix):
        self.n += 1
        return "%s-%06d" % (prefix, self.n)

    def day(self, offset):
        """Start of the day `offset` days before the last day (0 = last day)."""
        return self.end - offset * 86400

    def path(self, *parts):
        p = os.path.join(self.out, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p

    def write(self, path, records):
        with open(path, "a", encoding="utf-8") as fh:
            for r in records:
                fh.write(json.dumps(r, separators=(",", ":")) + "\n")

    def out_tokens(self, effort):
        lo, hi = {"low": (60, 300), "medium": (120, 700), "high": (240, 1300), "xhigh": (450, 2100)}[effort]
        return self.rnd.randint(lo, hi)

    # ------------------------------------------------------------ Claude Code
    def claude_session(self, start, calls, cwd, branch="main", model="claude-opus-5-5", effort="high",
                       ttl="1h", base=24000, growth=(1200, 4600), gaps=(20, 140), idle=(), entrypoint="cli",
                       sub=None, parent=None, project=None, prlinks=(), switch_at=None, switch_model=None,
                       tools_at=None, compact_over=170000, file_tag=None):
        """One trace file. `idle` = call indexes preceded by a long idle gap
        (seconds given as (index, gap)). Returns (session id, end time)."""
        sid = parent or self.uid("sess")
        project = project or "-" + cwd.strip("/").replace("/", "-").replace(".", "-")
        if sub == "subagent":
            f = self.path(".claude", "projects", project, sid, "subagents", "agent-%s.jsonl" % (file_tag or self.uid("a")))
        elif sub == "workflow":
            f = self.path(".claude", "projects", project, sid, "subagents", "workflows", "wf_%s" % (file_tag or "w"),
                          "agent-%s.jsonl" % self.uid("a"))
        else:
            f = self.path(".claude", "projects", project, sid + ".jsonl")
        idle = dict(idle)
        t = start
        context = 0
        recs = []
        cur_model = model
        for i in range(calls):
            if i:
                t += idle.get(i, self.rnd.randint(*gaps))
            if switch_at is not None and i == switch_at:
                cur_model = switch_model
            if tools_at is not None and i == tools_at:
                recs.append({"type": "attachment", "timestamp": iso(t - 1), "sessionId": sid,
                             "attachment": {"type": "deferred_tools_delta", "addedNames": ["browser_open"],
                                            "removedNames": []}})
            if i == 0:
                cr, cw = 0, base
                context = base
            else:
                prev = context
                add = self.rnd.randint(*growth)
                expired = i in idle and idle[i] > (3600 if ttl == "1h" else 300)
                if prev + add > compact_over:
                    recs.append({"type": "system", "subtype": "compact_boundary", "timestamp": iso(t - 2),
                                 "sessionId": sid, "content": "Conversation compacted"})
                    context = self.rnd.randint(26000, 34000)
                    cr, cw = 9000, context - 9000
                elif expired or (switch_at is not None and i == switch_at) or (tools_at is not None and i == tools_at):
                    context = prev + add
                    cr, cw = 9000 if not expired else 0, context - (9000 if not expired else 0)
                else:
                    cr, cw = prev, add
                    context = prev + add
            out = self.out_tokens(effort)
            inp = self.rnd.randint(3, 40)
            mid = self.uid("msg")
            cw5, cw1h = (cw, 0) if ttl == "5m" else (0, cw)
            usage = {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr,
                     "cache_creation_input_tokens": cw,
                     "cache_creation": {"ephemeral_5m_input_tokens": cw5, "ephemeral_1h_input_tokens": cw1h},
                     "output_tokens_details": {"thinking_tokens": out // 3}, "speed": "standard"}
            base_rec = {"sessionId": sid, "cwd": cwd, "gitBranch": branch, "isSidechain": sub is not None,
                        "entrypoint": entrypoint, "version": "2.1.0", "promptCacheRequested": ttl, "effort": effort}
            if i == 0 and sub is None:
                recs.append(dict(base_rec, type="user", timestamp=iso(t - 3), uuid=self.uid("u"),
                                 message={"role": "user", "content": PROMPT_TEXT}))
            # a reply streamed over two records: the first carries a partial output count
            for part, o in ((0, max(1, out // 9)), (1, out)):
                u = dict(usage, output_tokens=o)
                recs.append(dict(base_rec, type="assistant", timestamp=iso(t + part), uuid=self.uid("u"),
                                 requestId="req_" + mid, message={
                                     "id": mid, "model": cur_model, "role": "assistant", "usage": u,
                                     "content": [{"type": "text", "text": PROMPT_TEXT}]}))
            context += out // 2
        for k, (repo, number) in enumerate(prlinks):
            recs.append({"type": "pr-link", "sessionId": sid, "prNumber": number, "prRepository": repo,
                         "prUrl": "https://github.com/%s/pull/%d" % (repo, number), "timestamp": iso(t + 5 + k)})
        self.write(f, recs)
        return sid, t

    # ------------------------------------------------------------ Codex
    def codex_session(self, start, calls, cwd, branch, originator, model="gpt-6.1-sol", effort="medium"):
        thread = self.uid("thread")
        f = self.path(".codex", "sessions", time.strftime("%Y/%m/%d", time.gmtime(start)),
                      "rollout-%s.jsonl" % thread)
        recs = [{"timestamp": iso(start), "type": "session_meta", "ordinal": 0,
                 "payload": {"id": thread, "cwd": cwd, "originator": originator, "source": "cli",
                             "model_provider": "openai", "git": {"branch": branch}}},
                {"timestamp": iso(start), "type": "turn_context", "ordinal": 1,
                 "payload": {"model": model, "effort": effort, "cwd": cwd}}]
        t, context = start, 18000
        for i in range(calls):
            t += self.rnd.randint(15, 90)
            add = self.rnd.randint(1500, 6000)
            cached = context if i else 0
            context += add
            out = self.out_tokens(effort)
            recs.append({"timestamp": iso(t), "type": "token_usage_record", "ordinal": 2 + i,
                         "payload": {"thread_id": thread, "response_id": "resp_" + self.uid("r"),
                                     "usage": {"input_tokens": context, "cached_input_tokens": cached,
                                               "cache_write_input_tokens": 0, "output_tokens": out,
                                               "reasoning_output_tokens": out // 2, "total_tokens": context + out}}})
        self.write(f, recs)

    # ------------------------------------------------------------ pi and opencode
    def pi_session(self, start, calls, cwd, model="gpt-6.1-sol", level="high"):
        sid = self.uid("pi")
        f = self.path(".pi", "agent", "sessions", "--home-dev-code-storefront--", "%s.jsonl" % sid)
        recs = [{"type": "session", "id": sid, "cwd": cwd, "timestamp": iso(start), "version": 3},
                {"type": "thinking_level_change", "thinkingLevel": level, "timestamp": iso(start)}]
        t, context = start, 15000
        for i in range(calls):
            t += self.rnd.randint(20, 120)
            add = self.rnd.randint(1000, 5000)
            out = self.out_tokens(level)
            recs.append({"type": "message", "id": self.uid("m"), "timestamp": iso(t), "message": {
                "role": "assistant", "model": model, "provider": "openai", "responseId": self.uid("resp"),
                "content": [{"type": "text", "text": PROMPT_TEXT}],
                "usage": {"input": self.rnd.randint(50, 400), "output": out, "reasoning": out // 2,
                          "cacheRead": context if i else 0, "cacheWrite": add if i else context}}})
            context += add
        self.write(f, recs)

    def opencode(self, sessions):
        p = self.path(".local", "share", "opencode", "opencode.db")
        con = sqlite3.connect(p)
        con.execute("create table session_v2 (id text primary key, parent_id text, directory text, title text)")
        con.execute("create table session_message (id text primary key, session_id text, type text, seq integer,"
                    " time_created integer, time_updated integer, data text)")
        seq = 0
        for start, calls, cwd in sessions:
            sid = self.uid("ses")
            con.execute("insert into session_v2 values (?,?,?,?)", (sid, None, cwd, "demo session"))
            t, context = start, 12000
            for i in range(calls):
                t += self.rnd.randint(20, 100)
                add = self.rnd.randint(800, 4000)
                ms = int(t * 1000)
                data = {"model": {"id": "claude-sonnet-5-5", "providerID": "anthropic", "variant": "medium"},
                        "time": {"created": ms}, "tokens": {"input": self.rnd.randint(5, 50),
                                                             "output": self.out_tokens("medium"), "reasoning": 0,
                                                             "cache": {"read": context if i else 0,
                                                                       "write": add if i else context}}}
                seq += 1
                con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                            (self.uid("msg"), sid, "assistant", seq, ms, ms, json.dumps(data)))
                context += add
        con.commit()
        con.close()

    def orca_db(self):
        p = self.path("Library", "Application Support", "orca", "agent-session-domain.db")
        con = sqlite3.connect(p)
        con.execute("create table agent_session_records (session_id text primary key, record_json text not null)")
        for i, (native, name) in enumerate(self.orca):
            rec = {"sessionId": "orca-%04d" % i, "conversationName": name,
                   "providerHandleChain": [{"handle": {"provider": "claude", "sessionId": native}}]}
            con.execute("insert into agent_session_records values (?,?)", ("orca-%04d" % i, json.dumps(rec)))
        con.commit()
        con.close()

    # ------------------------------------------------------------ the story
    def build(self):
        bots = HOME + "/.orca/bots"
        store = HOME + "/orca/workspaces/storefront"
        checkout = HOME + "/conductor/workspaces/checkout-api"
        r = self.rnd
        run_no = 300
        for offset in range(13, -1, -1):              # two weeks, oldest first
            d = self.day(offset)
            after = offset < 7                         # second week: the automation fix landed
            weekday = time.gmtime(d).tm_wday
            busy = 0.45 if weekday >= 5 else 1.0

            # Orca bot homes: long-lived chats that sit idle for hours between pings
            for bot, chat in (("triage-bot", "Triage home"), ("release-bot", "Release desk")):
                n = int(r.randint(BOT_CALLS[0], BOT_CALLS[1]) * busy)
                gaps = [(k, r.randint(5400, 14000)) for k in sorted(r.sample(range(6, n), BOT_IDLES))]
                sid, _ = self.claude_session(d + 7 * 3600 + r.randint(0, 1800), n, bots + "/" + bot,
                                             entrypoint="orca", base=78000, growth=BOT_GROWTH, gaps=(15, 110),
                                             idle=gaps, compact_over=290000)
                self.orca.append((sid, chat))

            # Orca automation: "nightly dependency audit", every 2 h before the fix, twice a day after
            runs = (2 if after else 12) if busy == 1.0 else (1 if after else 6)
            for k in range(runs):
                run_no += 1
                start = d + (k * (22 // runs) + 1) * 3600 + r.randint(0, 600)
                sid, _ = self.claude_session(start, r.randint(5, 8), bots + "/release-bot", entrypoint="orca",
                                             base=r.randint(52000, 61000), growth=(1500, 4000), gaps=(15, 60),
                                             effort="medium")
                self.orca.append((sid, "dependency audit run %d" % run_no))

            if busy < 1.0:
                continue
            # Orca workers on storefront PR branches, with subagents
            for branch, pr, size in (("feat/cart-drawer", 412, WORKER_SIZE[0]), ("feat/promo-codes", 415, WORKER_SIZE[1]),
                                     ("fix/tax-rounding", 418, WORKER_SIZE[2])):
                if (pr == 418 and offset > 9) or (pr == 412 and offset < 4):
                    continue
                cwd = store + "/" + branch.split("/")[1]
                start = d + 9 * 3600 + r.randint(0, 3 * 3600)
                links = [("acme/storefront", pr)] if offset in (12, 8, 5) else []
                sid, end = self.claude_session(start, r.randint(size - 8, size + 8), cwd, branch=branch,
                                               entrypoint="orca", prlinks=links, effort="high", growth=WORKER_GROWTH,
                                               compact_over=210000)
                self.orca.append((sid, "build " + branch))
                for s in range(r.randint(1, 3)):
                    self.claude_session(start + 600 + s * 300, r.randint(6, 14), cwd, branch=branch, sub="subagent",
                                        parent=sid, ttl="5m", model="claude-haiku-5-5", effort="medium",
                                        base=r.randint(18000, 26000), gaps=(8, 40), entrypoint="orca")
            # a coordinator on main that links the PRs it reviews (coordination cost)
            if offset in (11, 6, 2):
                sid, _ = self.claude_session(d + 16 * 3600, 80, store + "/main", branch="main", entrypoint="orca",
                                             prlinks=[("acme/storefront", 412), ("acme/storefront", 415),
                                                      ("acme/storefront", 418)])
                self.orca.append((sid, "review queue"))

            # Conductor workspace on checkout-api, with a mid-session model switch
            city = ("lisbon", "osaka", "quito")[offset % 3]
            branch = "dev/" + city
            links = [("acme/checkout-api", 97 + (offset // 5) * 4)] if offset % 5 == 1 else []
            self.claude_session(d + 13 * 3600 + r.randint(0, 3600), r.randint(30, 45), checkout + "/" + city,
                                branch=branch, switch_at=14, switch_model="claude-sonnet-5-5", prlinks=links,
                                effort="high", tools_at=25)

            # terminal: the developer's own long chats, one per half day, rarely cleared; the
            # afternoon one pauses for a two-hour meeting between two tasks and carries on
            for half, hour in enumerate((9, 14)):
                calls = r.randint(TERM_CALLS[0], TERM_CALLS[1])
                sid, _ = self.claude_session(d + hour * 3600 + r.randint(0, 1800), calls,
                                             HOME + "/code/storefront", branch="main", effort="medium", base=36000,
                                             growth=TERM_GROWTH, gaps=(20, 75), compact_over=240000,
                                             idle=[(calls // 3, 2 * 3600)] if half else ())
            if offset % 4 == 0:
                for w in range(4):
                    self.claude_session(d + 19 * 3600 + w * 60, r.randint(5, 9), HOME + "/code/storefront",
                                        branch="main", sub="workflow", parent=sid, ttl="5m", effort="medium",
                                        file_tag="review%d" % offset, base=21000)

            # Codex: a scripted run on a PR branch, and interactive use in the terminal
            if offset % 2 == 0:
                self.codex_session(d + 11 * 3600, r.randint(12, 20), store + "/promo-codes", "feat/promo-codes",
                                   "codex_exec")
            self.codex_session(d + 15 * 3600, r.randint(6, 12), HOME + "/code/storefront", "main", "codex_cli_rs")
            if offset % 3 == 0:
                self.pi_session(d + 17 * 3600, r.randint(8, 14), HOME + "/code/storefront")
        self.opencode([(self.day(o) + 10 * 3600, 9 + o % 4, HOME + "/code/checkout-api") for o in (12, 9, 5, 3, 1)])
        self.history()
        self.orca_db()
        self.storefront_clone()

    def history(self, first=HISTORY_DAYS[0], last=HISTORY_DAYS[1]):
        """PR history for `prs --stats`: Orca workers each building a PR over
        one to four working days, a coordinator that links the open PRs twice
        a week and the developer's own chat on main; in the first detailed
        week, only the PRs still open are finished. Its own random stream, so the detailed weeks keep
        their calls and the last 7 days stay exactly as they are."""
        keep, self.rnd = self.rnd, random.Random(SEED + 2)
        r = self.rnd
        store = HOME + "/orca/workspaces/storefront"
        number, open_prs = HISTORY_FIRST_PR, []
        for offset in range(first, last - 1, -1):
            d = self.day(offset)
            if time.gmtime(d).tm_wday >= 5:
                continue
            older = offset > 13
            for _ in range(r.choice((1, 1, 2)) if older else 0):
                # [number, branch, working days left, calls per day, first day]
                open_prs.append([number, "feat/change-%d" % number, r.randint(1, 4), r.choice((14, 22, 30, 44)), True])
                number += 1
            for pr in open_prs:
                if pr[2] == 1:
                    self.pr_last[pr[0]] = d          # its last working day
                cwd = store + "/" + pr[1].split("/")[1]
                sid, _ = self.claude_session(d + 9 * 3600 + r.randint(0, 4 * 3600), r.randint(pr[3] - 6, pr[3] + 6), cwd,
                                             branch=pr[1], entrypoint="orca", effort="high", growth=WORKER_GROWTH,
                                             compact_over=210000,
                                             prlinks=[("acme/storefront", pr[0])] if pr[4] else ())
                self.orca.append((sid, "build " + pr[1]))
                pr[2], pr[4] = pr[2] - 1, False
            if older and time.gmtime(d).tm_wday in (1, 3) and open_prs:
                sid, _ = self.claude_session(d + 16 * 3600, 40, store + "/main", branch="main", entrypoint="orca",
                                             prlinks=[("acme/storefront", pr[0]) for pr in open_prs])
                self.orca.append((sid, "review queue"))
            open_prs = [pr for pr in open_prs if pr[2] > 0]
            if older:
                self.claude_session(d + 14 * 3600 + r.randint(0, 1800), r.randint(120, 180), HOME + "/code/storefront",
                                    branch="main", effort="medium", base=36000, growth=TERM_GROWTH,
                                    gaps=(20, 75), compact_over=240000)
        assert number <= 412, number        # the recent weeks start at #412
        self.rnd = keep


    # ------------------------------------------------------------ git
    def merges(self):
        """[(time, PR number, how)] for the storefront PRs that merged: most by a
        merge commit, some squashed, a few rebased (no PR number in the
        commit). #415, the history PRs still open and checkout-api (no clone
        here) are left to `prs --stats`'s fallback."""
        r = random.Random(SEED + 3)
        out = [(self.day(3) + 10 * 3600, 412, "merge"), (self.day(0) + 21 * 3600 + 1800, 418, "squash")]
        for number in sorted(self.pr_last):
            d = self.pr_last[number]
            when = d + 18 * 3600 + r.randint(0, 5400) if r.random() < 0.6 else d + (3 if time.gmtime(d).tm_wday == 4 else 1) * 86400 + 10 * 3600 + r.randint(0, 7200)
            how = r.choice(("merge", "merge", "merge", "squash", "squash", "rebase"))
            if when < self.end + 86400:
                out.append((when, number, how))
        return sorted(out)

    def storefront_clone(self):
        """~/code/storefront: a git clone whose main branch holds the merges,
        written with `git fast-import` at fixed dates (no working tree, no
        index, so the same --end gives the same repository)."""
        if shutil.which("git") is None:
            print("make_demo: git not found, no demo clone (prs --stats will fall back to last calls)")
            return
        repo = os.path.join(self.out, "code", "storefront")
        os.makedirs(repo, exist_ok=True)
        who = "Dev <dev@example.invalid>"
        lines, mark = [], [0]

        def commit(ref, ts, msg, frm=None, merge=None, path=None):
            mark[0] += 1
            body = msg.encode("utf-8")
            lines.append(b"commit %s\nmark :%d\ncommitter %s %d +0000\ndata %d\n%s\n"
                         % (ref.encode(), mark[0], who.encode(), ts, len(body), body))
            if frm:
                lines.append(b"from :%d\n" % frm)
            if merge:
                lines.append(b"merge :%d\n" % merge)
            if path:
                content = ("%s\n" % msg).encode("utf-8")
                lines.append(b"M 644 inline %s\ndata %d\n%s\n" % (path.encode(), len(content), content))
            return mark[0]

        tip = commit("refs/heads/main", self.day(60), "Initial commit", path="README.md")
        for ts, number, how in self.merges():
            title = "Change %d" % number
            if how == "merge":
                branch = commit("refs/heads/feat/change-%d" % number, ts - 3600, title, frm=tip,
                                path="changes/%d.txt" % number)
                tip = commit("refs/heads/main", ts, "Merge pull request #%d from acme/feat/change-%d" % (number, number),
                             frm=tip, merge=branch)
            else:
                tip = commit("refs/heads/main", ts, title + (" (#%d)" % number if how == "squash" else ""), frm=tip,
                             path="changes/%d.txt" % number)
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", HOME=self.out, GIT_TERMINAL_PROMPT="0")
        run = lambda *a, **kw: subprocess.run(["git", "-C", repo] + list(a), check=True, env=env,   # noqa: E731
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        run("init", "-q")
        run("symbolic-ref", "HEAD", "refs/heads/main")
        run("config", "remote.origin.url", "https://github.com/acme/storefront.git")
        run("fast-import", "--quiet", input=b"".join(lines) + b"done\n")


def vibe_otel_export(end=DEFAULT_END):
    """An OTLP JSON trace export, as an OpenTelemetry Collector's file exporter
    writes it: one fictional Mistral Vibe chat on the last afternoon, sent as
    GenAI spans. Not part of the home folder (the goldens import it into a copy)."""
    r = random.Random(SEED + 1)
    t = day_start(end) + 15 * 3600 + 20 * 60
    ctx, spans = 14000, []

    def attrs(d):
        return [{"key": k, "value": {"intValue": str(v)} if isinstance(v, int) else {"stringValue": v}}
                for k, v in d.items()]

    for i in range(24):
        t += r.randint(25, 140)
        out = r.randint(300, 2200)
        a = {"gen_ai.operation.name": "chat", "gen_ai.request.model": "mistral-vibe-cli-latest",
             "gen_ai.conversation.id": "vibe-demo-1", "gen_ai.usage.input_tokens": ctx,
             "gen_ai.usage.output_tokens": out}
        spans.append({"traceId": "%032x" % (i + 1), "spanId": "%016x" % (i + 1),
                      "name": "chat mistral-vibe-cli-latest", "startTimeUnixNano": str((t - 9) * 10 ** 9),
                      "endTimeUnixNano": str(t * 10 ** 9), "attributes": attrs(a)})
        ctx += out + r.randint(800, 6000)
    return {"resourceSpans": [{"resource": {"attributes": attrs({"service.name": "mistral-vibe"})},
                               "scopeSpans": [{"scope": {"name": "mistral-vibe"}, "spans": spans}]}]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "home"))
    p.add_argument("--end", default=DEFAULT_END, help="last day of the demo (UTC); default %s" % DEFAULT_END)
    args = p.parse_args(argv)
    if os.path.exists(args.out):
        shutil.rmtree(args.out)
    os.makedirs(args.out)
    Demo(args.out, args.end).build()
    return args.out


if __name__ == "__main__":
    print(main())
