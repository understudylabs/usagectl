"""Synthetic trace builders. Every fixture is made up: no real traces,
paths, prompts or ids. Tests pin TZ=Europe/Paris and `now`."""
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time

SECRET = "sk-test-FAKE-SECRET-1234567890"   # planted in prompts and tool inputs
TZ = "Europe/Paris"


def pin_tz(tz=TZ):
    os.environ["TZ"] = tz
    time.tzset()


def iso(day, hh=12, mm=0, ss=0):
    """Local wall time (pinned TZ) -> ISO UTC string with Z."""
    y, mo, d = [int(x) for x in day.split("-")]
    t = time.mktime((y, mo, d, hh, mm, ss, 0, 0, -1))
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))


def epoch(day, hh=12, mm=0, ss=0):
    y, mo, d = [int(x) for x in day.split("-")]
    return time.mktime((y, mo, d, hh, mm, ss, 0, 0, -1))


def _pb_varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def pb(*items):
    """Protobuf message from (field number, value) pairs: int -> varint,
    str/bytes -> length-delimited. A field may repeat."""
    out = bytearray()
    for num, v in items:
        if v is None:
            continue
        if isinstance(v, int):
            out += _pb_varint(num << 3) + _pb_varint(v)
        else:
            b = v.encode("utf-8") if isinstance(v, str) else v
            out += _pb_varint(num << 3 | 2) + _pb_varint(len(b)) + b
    return bytes(out)


def pb_ts(epoch_s):
    return pb((1, int(epoch_s)), (2, int(round((epoch_s % 1) * 1e9))))


def ag_usage(model_enum=None, inp=0, total_out=0, cw=0, cr=0, reasoning=0, visible=0, provider=None,
             message_id=None, response_id=None, provider_id=None):
    return pb((1, model_enum), (2, inp), (3, total_out), (4, cw), (5, cr), (6, provider), (7, message_id),
              (9, reasoning), (10, visible), (11, response_id), (12, provider_id))


def ag_generation(usage=None, ts=None, model=None, display=None, model_enum=None, retries=(), steps=()):
    chat = [(1, SECRET), (3, model_enum), (4, usage)]
    chat += [(17, pb((1, 1), (2, r))) for r in retries]
    if ts is not None:
        chat.append((9, pb((1, "gen-info"), (4, pb_ts(ts)))))
    chat += [(19, model), (21, display)]
    root = [(1, pb(*chat))]
    if steps:
        root.append((2, b"".join(_pb_varint(s) for s in steps)))
    root.append((4, "uuid-" + SECRET))
    return pb(*root)


def ag_step(usage=None, ts=None, model=None, model_enum=None, provider=None, retries=()):
    items = [(4, pb((1, "call-1"), (2, "run_command"), (3, '{"cmd": "%s"}' % SECRET)))]
    if ts is not None:
        items.append((8, pb_ts(ts)))
    items.append((9, usage))
    if model or model_enum or provider:
        items.append((24, pb((1, model_enum), (7, provider), (12, model))))
    items += [(28, pb((2, r))) for r in retries]
    return pb(*items)


class Home(object):
    """A temporary HOME-like folder with synthetic traces."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="usagectl-test-")
        self.user_home = "/Users/tester"

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    # -------------------------------------------------- Claude Code
    def cc_file(self, project="-Users-tester-repo", session="sess-1", sub=None):
        d = self.path(".claude", "projects", project)
        if sub == "subagent":
            d = os.path.join(d, session, "subagents")
            name = "agent-a1.jsonl"
        elif sub == "workflow":
            d = os.path.join(d, session, "subagents", "workflows", "wf_1")
            name = "agent-w1.jsonl"
        else:
            name = session + ".jsonl"
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    def write_lines(self, path, lines, mode="a"):
        with open(path, mode, encoding="utf-8") as fh:
            for ln in lines:
                fh.write((ln if isinstance(ln, str) else json.dumps(ln)) + "\n")

    @staticmethod
    def cc_assistant(ts, mid, model="claude-opus-5-5", inp=0, out=0, cr=0, cw5=0, cw1h=0,
                     session="sess-1", cwd="/Users/tester/repo", branch="feat/x", effort="high",
                     ttl="1h", sidechain=False, speed="standard", entrypoint="cli", text=None):
        content = [{"type": "text", "text": text or ("answer " + SECRET)},
                   {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "echo " + SECRET}}]
        rec = {"type": "assistant", "timestamp": ts, "sessionId": session, "cwd": cwd, "gitBranch": branch,
               "isSidechain": sidechain, "entrypoint": entrypoint, "version": "2.1.99", "uuid": mid + "-u",
               "requestId": "req-" + mid, "message": {
                   "id": mid, "model": model, "role": "assistant", "content": content,
                   "usage": {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": cr,
                             "cache_creation_input_tokens": cw5 + cw1h,
                             "cache_creation": {"ephemeral_5m_input_tokens": cw5, "ephemeral_1h_input_tokens": cw1h},
                             "speed": speed}}}
        if effort:
            rec["effort"] = effort
        if ttl:
            rec["promptCacheRequested"] = ttl
        return rec

    @staticmethod
    def cc_user(ts, session="sess-1", text=None):
        return {"type": "user", "timestamp": ts, "sessionId": session,
                "message": {"role": "user", "content": text or ("please use key " + SECRET)}}

    @staticmethod
    def cc_prlink(ts, repo="acme/repo", number=7, session="sess-1"):
        return {"type": "pr-link", "sessionId": session, "prNumber": number,
                "prUrl": "https://example.invalid/%s/pull/%d" % (repo, number), "prRepository": repo, "timestamp": ts}

    @staticmethod
    def cc_tools_delta(ts, session="sess-1"):
        return {"type": "attachment", "timestamp": ts, "sessionId": session,
                "attachment": {"type": "deferred_tools_delta", "addedNames": ["NewTool"], "removedNames": []}}

    # -------------------------------------------------- Codex
    def codex_lines(self, thread="thr-1", model="gpt-6.1-sol", effort="high", cwd="/Users/tester/repo",
                    branch="feat/x", originator="codex_cli_rs", records=(), parent=None):
        src = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}} if parent else "cli"
        lines = [{"timestamp": records[0][0] if records else iso("2026-12-01"), "type": "session_meta", "ordinal": 0,
                  "payload": {"id": thread, "cwd": cwd, "originator": originator, "source": src,
                              "model_provider": "openai", "git": {"branch": branch},
                              "base_instructions": "secret " + SECRET}},
                 {"timestamp": records[0][0] if records else iso("2026-12-01"), "type": "turn_context",
                  "ordinal": 1, "payload": {"model": model, "effort": effort, "cwd": cwd}}]
        for i, (ts, rid, inp, cached, cw, out, reasoning) in enumerate(records):
            lines.append({"timestamp": ts, "type": "response_item", "ordinal": 2 + 2 * i,
                          "payload": {"type": "message", "role": "user",
                                      "content": [{"type": "input_text", "text": "hi " + SECRET}]}})
            lines.append({"timestamp": ts, "type": "token_usage_record", "ordinal": 3 + 2 * i,
                          "payload": {"thread_id": thread, "response_id": rid,
                                      "usage": {"input_tokens": inp, "cached_input_tokens": cached,
                                                "cache_write_input_tokens": cw, "output_tokens": out,
                                                "reasoning_output_tokens": reasoning,
                                                "total_tokens": inp + out}}})
        return lines

    def codex_file(self, name="rollout-1.jsonl", day="2026/12/01"):
        d = self.path(".codex", "sessions", *day.split("/"))
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, name)

    # -------------------------------------------------- opencode
    def opencode_db(self, messages, sessions=(("ses-1", None, "/Users/tester/repo"),), schema="v2"):
        d = self.path(".local", "share", "opencode")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "opencode.db")
        con = sqlite3.connect(p)
        if schema == "v2":
            con.execute("create table session_v2 (id text primary key, parent_id text, directory text, title text)")
            con.execute("create table session_message (id text primary key, session_id text, type text, seq integer,"
                        " time_created integer, time_updated integer, data text)")
            for sid, parent, directory in sessions:
                con.execute("insert into session_v2 values (?,?,?,?)", (sid, parent, directory, "title " + SECRET))
            for i, (mid, sid, ts_ms, data) in enumerate(messages):
                con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                            (mid, sid, "assistant", i, ts_ms, ts_ms, json.dumps(data)))
            con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                        ("u1", sessions[0][0], "user", 999, 0, 0, json.dumps({"text": SECRET})))
        else:
            con.execute("create table something_else (x)")
        con.commit()
        con.close()
        return p

    # -------------------------------------------------- pi
    def pi_file(self, lines, name="2026-12-01_sess.jsonl"):
        d = self.path(".pi", "agent", "sessions", "--Users-tester-repo--")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        self.write_lines(p, lines, mode="w")
        return p

    # -------------------------------------------------- Gemini CLI
    def gemini_file(self, records, project="repo-1", name="session-2026-12-01T10-00-abcd1234.jsonl",
                    root="/Users/tester/repo", parent=None):
        """records: dicts written as lines (.jsonl) or one document (.json)."""
        base = self.path(".gemini", "tmp", project)
        d = os.path.join(base, "chats", parent) if parent else os.path.join(base, "chats")
        os.makedirs(d, exist_ok=True)
        if root:
            with open(os.path.join(base, ".project_root"), "w") as fh:
                fh.write(root)
        p = os.path.join(d, name)
        if name.endswith(".json"):
            with open(p, "w") as fh:
                json.dump(records, fh)
        else:
            self.write_lines(p, records, mode="w")
        return p

    @staticmethod
    def gemini_meta(session="gem-1", kind="main", ts=None):
        return {"sessionId": session, "projectHash": "f" * 64, "startTime": ts or iso("2026-12-01"),
                "lastUpdated": ts or iso("2026-12-01"), "kind": kind}

    @staticmethod
    def gemini_msg(ts, mid, model="gemini-3.1-pro-preview", inp=0, out=0, cached=0, thoughts=0, tool=0,
                   total=None):
        tokens = {"input": inp, "output": out, "cached": cached, "thoughts": thoughts, "tool": tool,
                  "total": inp + out + thoughts + tool if total is None else total}
        return {"id": mid, "timestamp": ts, "type": "gemini", "model": model,
                "content": [{"text": "answer " + SECRET}],
                "thoughts": [{"subject": "plan", "description": SECRET, "timestamp": ts}],
                "toolCalls": [{"id": "t1", "name": "run_shell_command", "args": {"command": "echo " + SECRET},
                               "status": "success", "timestamp": ts}],
                "tokens": tokens}

    # -------------------------------------------------- Antigravity
    def antigravity_db(self, conversation="conv-1", gens=(), steps=(), trajectory_ts=None,
                       root=".gemini/antigravity-cli"):
        """gens: (idx, blob) rows of gen_metadata; steps: (idx, blob) rows of steps."""
        d = self.path(*root.split("/") + ["conversations"])
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, conversation + ".db")
        con = sqlite3.connect(p)
        con.execute("create table gen_metadata (idx integer primary key, data blob)")
        con.execute("create table steps (idx integer primary key, step_type integer, status integer, metadata blob)")
        con.execute("create table trajectory_metadata_blob (data blob)")
        for idx, blob in gens:
            con.execute("insert into gen_metadata values (?, ?)", (idx, blob))
        for idx, blob in steps:
            con.execute("insert into steps values (?, 1, 1, ?)", (idx, blob))
        if trajectory_ts is not None:
            con.execute("insert into trajectory_metadata_blob values (?)",
                        (pb((1, SECRET), (2, pb_ts(trajectory_ts))),))
        con.commit()
        con.close()
        return p

    def antigravity_summaries(self, rows, root=".gemini/antigravity-cli"):
        """rows: (conversation id, workspace folder or None, parent id, source)."""
        d = self.path(*root.split("/"))
        os.makedirs(d, exist_ok=True)
        con = sqlite3.connect(os.path.join(d, "conversation_summaries.db"))
        con.execute("create table conversation_summaries (conversation_id text primary key, title text, "
                    "preview text, workspace_uris text, parent_conversation_id text, source text)")
        for cid, folder, parent, source in rows:
            uris = json.dumps(["file://" + folder] if folder else [])
            con.execute("insert into conversation_summaries values (?,?,?,?,?,?)",
                        (cid, "title " + SECRET, "preview " + SECRET, uris, parent or "", source or ""))
        con.commit()
        con.close()

    # -------------------------------------------------- Amp
    def amp_thread(self, thread, name=None):
        d = self.path(".local", "share", "amp", "threads")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, (name or thread.get("id", "T-x")) + ".json")
        with open(p, "w") as fh:
            json.dump(thread, fh)
        return p

    @staticmethod
    def amp_event(eid, ts, model="claude-opus-5-5", inp=0, out=0, total=None, to=None):
        tokens = {"input": inp, "output": out}
        if total is not None:
            tokens["total"] = total
        return {"id": eid, "timestamp": ts, "model": model, "tokens": tokens, "toMessageId": to, "credits": 1.5}

    @staticmethod
    def amp_message(mid, usage=None, role="assistant", **kw):
        m = {"role": role, "messageId": mid, "content": [{"type": "text", "text": SECRET}]}
        if usage is not None:
            m["usage"] = usage
        m.update(kw)
        return m

    # -------------------------------------------------- Copilot CLI
    def copilot_session(self, session, events, client=None):
        d = self.path(".copilot", "session-state", session)
        os.makedirs(d, exist_ok=True)
        if client:
            with open(os.path.join(d, "workspace.yaml"), "w") as fh:
                fh.write("id: %s\nname: %s\nclient_name: %s\n" % (session, SECRET, client))
        p = os.path.join(d, "events.jsonl")
        self.write_lines(p, events, mode="w")
        return p

    @staticmethod
    def copilot_start(ts, session, cwd="/Users/tester/repo", branch="feat/x"):
        return {"type": "session.start", "id": "start-" + session, "timestamp": ts,
                "data": {"sessionId": session, "context": {"cwd": cwd, "branch": branch}, "prompt": SECRET}}

    @staticmethod
    def copilot_record(ts, eid, model="claude-sonnet-4.6", inp=0, out=0, cr=0, cw=0, reasoning=0,
                       source=None, seq=0, sub=False):
        usage = {"model": model, "interactionType": "conversation-subagent" if sub else "conversation-agent",
                 "inputTokens": inp, "outputTokens": out, "cacheReadTokens": cr, "cacheWriteTokens": cw,
                 "reasoningTokens": reasoning, "apiCallId": "chatcmpl-" + eid,
                 "copilotUsage": {"totalNanoAiu": 1000000000}}
        if source:
            usage["accounting"] = {"sourceSessionId": source, "sequence": seq, "usageId": "call-" + eid}
        return {"type": "session.usage_record", "id": eid, "timestamp": ts, "data": {"usage": usage}}

    @staticmethod
    def copilot_shutdown(ts, eid, metrics, watermarks=None):
        data = {"modelMetrics": dict((m, {"usage": {"inputTokens": u[0], "outputTokens": u[1],
                                                    "cacheReadTokens": u[2], "cacheWriteTokens": u[3],
                                                    "reasoningTokens": u[4]},
                                          "requests": {"count": u[5], "cost": 1}})
                                     for m, u in metrics.items()),
                "privatePrompt": SECRET}
        if watermarks:
            data["usageAccountingWatermarks"] = watermarks
        return {"type": "session.shutdown", "id": eid, "timestamp": ts, "data": data}

    # -------------------------------------------------- Orca
    def orca_db(self, records):
        """records: list of (native session id, conversation name)."""
        d = self.path("Library", "Application Support", "orca")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "agent-session-domain.db")
        con = sqlite3.connect(p)
        con.execute("create table agent_session_records (session_id text primary key, record_json text not null)")
        for i, (native, name) in enumerate(records):
            rec = {"sessionId": "orca-%d" % i, "conversationName": name,
                   "lastTurn": {"prompt": "private " + SECRET},
                   "providerHandleChain": [{"handle": {"provider": "claude", "sessionId": native}}]}
            con.execute("insert into agent_session_records values (?,?)", ("orca-%d" % i, json.dumps(rec)))
        con.commit()
        con.close()
        return p


def build_sample(h):
    """A synthetic week (2026-11-28..12-04) touching every harness, origin
    and cause. Returns the Orca DB path."""
    bots = "/Users/tester/.orca/bots"
    # Orca bot home with an idle rebuild, a hostile folder name and a secret prompt
    f = h.cc_file(project="-bot-home", session="home-1")
    h.write_lines(f, [
        Home.cc_user(iso("2026-12-01", 9)),
        Home.cc_assistant(iso("2026-12-01", 9), "h1", session="home-1", cwd=bots + "/alice", branch="main",
                          inp=10, out=20000, cw1h=200000, entrypoint="orca"),
        Home.cc_assistant(iso("2026-12-01", 9, 5), "h2", session="home-1", cwd=bots + "/alice", branch="main",
                          cr=200000, out=5000, cw1h=20000, entrypoint="orca"),
        Home.cc_assistant(iso("2026-12-01", 14), "h3", session="home-1", cwd=bots + "/alice", branch="main",
                          cr=0, out=3000, cw1h=230000, entrypoint="orca"),
    ])
    g = h.cc_file(project="-evil", session="evil-1")
    h.write_lines(g, [Home.cc_assistant(iso("2026-12-02", 9), "e1", session="evil-1",
                                        cwd=bots + "/evil\x1b[2J\u2066bot\u2069", branch="feat/\x1b[31m\u202ered",
                                        out=1000, cw1h=50000, entrypoint="orca")])
    # Orca automation run (named in the Orca DB)
    a = h.cc_file(project="-auto", session="auto-1")
    h.write_lines(a, [Home.cc_assistant(iso("2026-12-03", 8), "a1", session="auto-1", cwd=bots + "/bob",
                                        branch="main", out=2000, cw1h=150000, entrypoint="orca")])
    # Orca worker on a PR branch, with a subagent and a pr-link
    w = h.cc_file(project="-worker", session="work-1")
    repo = "/Users/tester/orca/workspaces/widget/ws1"
    h.write_lines(w, [
        Home.cc_assistant(iso("2026-11-29", 10), "w1", session="work-1", cwd=repo, branch="feat/widget",
                          out=8000, cw1h=100000, effort="medium"),
        Home.cc_assistant(iso("2026-11-29", 10, 2), "w2", session="work-1", cwd=repo, branch="feat/widget",
                          cr=100000, out=8000, cw1h=10000, effort="medium"),
        Home.cc_prlink(iso("2026-11-29", 10, 3), repo="acme/widget", number=42, session="work-1"),
    ])
    s = h.cc_file(project="-worker", session="work-1", sub="subagent")
    h.write_lines(s, [Home.cc_assistant(iso("2026-11-29", 10, 1), "ws1", session="work-1", cwd=repo,
                                        branch="feat/widget", out=500, cw5=30000, ttl="5m", sidechain=True,
                                        model="claude-haiku-5-5")])
    # Conductor workspace with a model switch bust
    c = h.cc_file(project="-conductor", session="cond-1")
    cdir = "/Users/tester/conductor/workspaces/widget/lima"
    h.write_lines(c, [
        Home.cc_assistant(iso("2026-11-30", 15), "c1", session="cond-1", cwd=cdir, branch="lima", cw1h=80000, out=100),
        Home.cc_assistant(iso("2026-11-30", 15, 1), "c2", session="cond-1", cwd=cdir, branch="lima",
                          model="claude-sonnet-5-5", cw1h=80000, out=100),
    ])
    # Terminal session with an unpriced model
    t = h.cc_file(project="-term", session="term-1")
    h.write_lines(t, [Home.cc_assistant(iso("2026-12-04", 20), "t1", session="term-1", cwd="/Users/tester/code/tool",
                                        branch="main", model="claude-mystery-9", out=100)])
    # Codex exec script
    x = h.codex_file()
    h.write_lines(x, h.codex_lines(thread="thr-x", originator="codex_exec", cwd=repo, branch="feat/widget",
                                   records=[(iso("2026-12-01", 16), "resp_x1", 300000, 250000, 0, 4000, 1000)]))
    # opencode and pi
    ms = int(epoch("2026-12-02", 11) * 1000)
    h.opencode_db([("oc1", "ses-1", ms, {"model": {"id": "gpt-6.1-sol", "providerID": "openai", "variant": "low"},
                                         "time": {"created": ms}, "tokens": {"input": 5000, "output": 200,
                                                                             "reasoning": 50,
                                                                             "cache": {"read": 10000, "write": 0}}})])
    h.pi_file([{"type": "session", "id": "pi-1", "cwd": "/Users/tester/code/tool", "timestamp": iso("2026-12-03", 9)},
               {"type": "message", "id": "p1", "timestamp": iso("2026-12-03", 9, 1),
                "message": {"role": "assistant", "model": "gpt-6.1-sol", "provider": "openai", "responseId": "pr1",
                            "thinkingLevel": "high", "content": [{"type": "text", "text": SECRET}],
                            "usage": {"input": 100, "output": 3000, "cacheRead": 40000, "cacheWrite": 1000}}}])
    return h.orca_db([("auto-1", "nightly sweep run 466"), ("home-1", "Alice home " + SECRET),
                      ("work-1", "build the widget")])


WEEK = ["--since", "2026-11-28", "--until", "2026-12-04"]


def render(home_root, argv, env=None, out=None, now=None):
    """Run the CLI in-process on a synthetic home; returns (rc, stdout, stderr)."""
    import io
    from usagectl import cli
    out = out if out is not None else io.StringIO()
    err = io.StringIO()
    rc = cli.main(argv + ["--dir", home_root], now=now or epoch("2026-12-05", 9), out=out, err=err,
                  env=env if env is not None else {})
    return rc, out.getvalue(), err.getvalue()


def cells(out):
    """The rows of the bordered tables in `out`, each as its stripped cell texts."""
    rows = []
    for line in out.splitlines():
        if line.startswith(("│", "|")):
            rows.append([c.strip() for c in re.split(r"[│|]", line.rstrip()[1:-1])])
    return rows


def check_golden(test, name, text):
    """Compare with tests/golden/<name>; UPDATE_GOLDEN=1 rewrites it."""
    golden = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", name)
    if os.environ.get("UPDATE_GOLDEN"):
        os.makedirs(os.path.dirname(golden), exist_ok=True)
        with open(golden, "w", encoding="utf-8") as fh:
            fh.write(text)
    with open(golden, encoding="utf-8") as fh:
        test.assertEqual(text, fh.read())
