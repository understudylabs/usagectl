<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo-light.svg" alt="usagectl" width="275" height="48">
  </picture>
</p>

<p align="center">
  <b>Tokens and dollars of Claude Code, Codex and 21 other coding agents on your machine,<br>
  plus the cost of each pull request and where the spend comes from.<br>
  23 agents, read from the logs they already keep. Nothing leaves your machine.</b>
</p>

<p align="center">
  <a href="https://github.com/understudylabs/usagectl/actions/workflows/test.yml"><img src="https://github.com/understudylabs/usagectl/actions/workflows/test.yml/badge.svg" alt="tests"></a>
  <img src="assets/badges/python.svg" alt="python 3.9+">
  <img src="assets/badges/deps.svg" alt="one dependency: rich">
  <img src="assets/badges/offline.svg" alt="offline, no telemetry">
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#install">Install</a> ·
  <a href="#persona-find-your-coding-instrument">Persona</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#reports">Reports</a> ·
  <a href="#supported-agents">Agents</a> ·
  <a href="#how-causes-are-computed">How it works</a> ·
  <a href="#accuracy">Accuracy</a> ·
  <a href="#faq">FAQ</a>
</p>

<p align="center">
  <img src="assets/hero.gif" alt="usagectl daily, causes and prs --stats in a terminal" width="800">
  <br>
  <sub>Recorded with <a href="https://github.com/charmbracelet/vhs">VHS</a> from <a href="demo/hero.tape"><code>demo/hero.tape</code></a> on synthetic demo data.</sub>
</p>

```sh
uvx usagectl daily
```

## Features

- 📊 **[Daily, weekly and monthly reports](#-daily)**: tokens by class and dollars per period, split by harness, model, origin, project or cause, with a line chart of $ per day, $ bars and day-by-day sparklines.
- 💬 **[Sessions](#-session)**: your 20 most expensive chats, named by project, bot or automation.
- 🎸 **[Persona](#persona-find-your-coding-instrument)**: get one of 16 instruments as a playful snapshot of how you code, in Claude Code, Codex or the terminal.
- ⏳ **[5-hour blocks](#-blocks)**: the windows Claude's usage limits count, with the time left in the current one.
- 🔍 **[Causes](#-causes)**: where the $ comes from. Every dollar lands in exactly one cause: session starts, a cache rebuilt after idle, context re-read, output...
- 💾 **[Prompt cache](#-cache)**: hit rate, cache reads and writes in tokens and $, what cache reads saved net of the write premium, writes by cause, per day, harness or model.
- 🆚 **[Compare](#-compare)**: before vs after a change, biggest move first, plus dollars per active hour.
- 🔀 **[Cost per pull request](#-prs)**: build vs coordination for each PR, and the median and p90 cost per PR week by week.
- 🧭 **[Origins](#origins)**: your terminal vs Orca bots, workers and automations, Conductor, OpenHands, Claude Code subagents and workflows, Codex exec.
- 🧩 **[23 agents](#supported-agents)**: Claude Code, Codex, opencode, pi, Gemini CLI, Copilot CLI, Amp, Cline, Roo Code, OpenHands, Zed and 12 more, side by side.
- 📡 **[OpenTelemetry intake](#-otel)**: a local OTLP receiver for agents that send usage as telemetry (Mistral Vibe, or any GenAI-instrumented agent).
- 🚦 **[Status line](#-statusline)**: Claude Code's status line tells you when the cache went cold and what the next message will cost.
- 📄 **[JSON and CSV](#-json-and-csv)**: every report as versioned JSON or CSV.
- 🔒 **[Offline and private](#privacy)**: offline reports, no telemetry; optional Persona publication. Python 3.9 or newer, one dependency ([rich](https://github.com/Textualize/rich), for the tables).
- 🎯 **[Exact token counts](#accuracy)**: token counts match what each agent logs, to the token, per day, week, month, harness and token class, checked on real and synthetic traces.

## Install

Python 3.9 or newer, on macOS or Linux. From [PyPI](https://pypi.org/project/usagectl/):

### CLI

```sh
uv tool install usagectl      # recommended
pipx install usagectl         # or pipx
pip install usagectl          # or pip, in a virtualenv
uvx usagectl daily            # one-off, installs nothing
```

`uv tool`, `pipx` and `pip` put `usagectl` on your PATH; the status line needs that.

### Claude Code plugin

The plugin adds a skill (ask Claude "why did I hit my limit this week?", "where did my
tokens go?" or "what did my last PR cost?" and it runs `usagectl` and explains the
numbers) and the `/usagectl:causes [days]` command (total, top cause, who spent it, in
one step). Inside Claude Code:

```text
/plugin marketplace add understudylabs/usagectl
/plugin install usagectl@understudylabs
```

Or from a shell: `claude plugin marketplace add understudylabs/usagectl`, then
`claude plugin install usagectl@understudylabs`. It applies from the next session. The
skill uses `usagectl` from your PATH if it is there, else runs it through `uvx`.

### Skill only

Install the [standalone skill](skills/usagectl/SKILL.md) without the plugin:

- **Claude Code:** `DISABLE_TELEMETRY=1 npx --yes skills add understudylabs/usagectl --skill usagectl --agent claude-code --global --yes`
- **Codex:** `DISABLE_TELEMETRY=1 npx --yes skills add understudylabs/usagectl --skill usagectl --agent codex --global --yes`

<details>
<summary><b>Update and uninstall</b></summary>

<br>

| Installed with | Update | Uninstall |
|---|---|---|
| `uv tool` | `uv tool upgrade usagectl` | `uv tool uninstall usagectl` |
| `pipx` | `pipx upgrade usagectl` | `pipx uninstall usagectl` |
| `pip` | add `--upgrade` to the install line | `pip uninstall usagectl` |
| `uvx` | add `--refresh` to the next run | `uv cache clean usagectl` |
| Plugin | `claude plugin marketplace update understudylabs`, then `claude plugin update usagectl@understudylabs` | `claude plugin uninstall usagectl@understudylabs`, then `claude plugin marketplace remove understudylabs` |
| Skill only | run the install command again | `DISABLE_TELEMETRY=1 npx --yes skills remove usagectl --global --yes` |

A plugin update applies in the next Claude Code session. `/plugin` inside Claude Code
offers the same from its menu.

</details>

### Persona: find your coding instrument

Persona gives you one of 16 instruments based on how you build or explore,
delegate or pair, guide a session, and work in short or long bursts. Read it as
a playful snapshot, not a personality test.

- **Claude Code:** run `/plugin marketplace add understudylabs/usagectl` and `/plugin install usagectl@understudylabs`. In a new session run `/usagectl:persona`.
- **Codex:** install the standalone skill with `DISABLE_TELEMETRY=1 npx --yes skills add understudylabs/usagectl --skill persona --agent codex --global --yes`, then pick `persona` in `/skills` or use `$persona`.
- **Terminal:** run `uvx usagectl persona`.

Starting Persona reads Claude Code and Codex messages, tool activity and
session metadata. Fixed rules score every typed session in the
last 90 days on your laptop; at least 20 are needed for a card. The same sessions
produce the same type and scores in the terminal and either skill. Persona sends
no session text to a model or to Orchestra. In the skill, the instrument and four
scores appear in the chat, where your agent's provider can see those results.
To see what Persona reads without opening any sessions, run `uvx usagectl persona notice`.
Card files and scores are saved under `~/.usagectl-persona/`.
Persona saves a private cache keyed by log file path. It stores session IDs, counts, categories,
timestamps, and short digests, but no message text. Delete `~/.usagectl-persona/session-summaries.cache` to clear it.
If Orca recorded which bot chat launched a worker, that worker's changes count toward the bot chat's Builder score.

Persona shows a plain-text report with an instrument drawing, the four scales,
counts, and cutoffs. The skill shows a self-contained HTML report in Orca or
the plain-text report and card image in other chats. To save an HTML copy of
your terminal result, run `uvx usagectl persona report --html my-instrument.html`.
Pass `--card-theme white` (default: `blue`) to `persona`, `persona finish`,
`persona report`, `persona copy-card`, or `persona post` for the white card variant.
Share `card.png`: it shows only your instrument type and its four letters. You can
optionally publish the card at `https://instruments.orchestra.ai`, adding a name and location
(each optional). Persona shows the exact fields and waits for your confirmation
before sending them and returns a short card address such as `https://instruments.orchestra.ai/tavok`.
The card fields are the instrument, type, source, scoring method, raw scores,
and optional name and location.
The locally computed `midturn` field is the share of multi-message sessions where you stepped in or typed during a response (null if none had multiple messages); it is stored to help set a future Controller cutoff and is never shown on the card.
It sends no sessions, excerpts or image. Remove a publication with
`uvx usagectl persona unpublish`; Persona saves a private removal receipt before sending the request,
so you can remove the card even if publication cannot be confirmed.

Then you can open an X or LinkedIn post editor. Nothing posts automatically.
On macOS, X also copies the standard instrument PNG: paste it with Cmd+V and
check that the card is visible before posting. LinkedIn may need the same
clipboard fallback. If you want to open a post editor later without publishing a
card, `uvx usagectl persona post --to x` uses a fallback link.
Persona never asks for an email address.
Keep `card.svg` private: its four scales show where your sessions fall and
the cutoff for each letter.
The report shows the share of sessions on each scale, the cutoff, and the side
that determines the type. With no multi-message sessions, Controller is
“Not enough to measure.” It has no percentage or dot and publishes as null.
Published shares are rounded to
whole percentages in Builder, Delegator, Controller, Marathoner order. You can
review the scores with `uvx usagectl persona share`.

## Quick start

```sh
usagectl daily                        # tokens and $ per day, last 7 days
usagectl causes                       # where the $ comes from
usagectl prs                          # what each pull request cost
usagectl compare --after 2026-11-28   # before vs after the day you changed something
```

> [!TIP]
> On a subscription plan the dollars are **API-equivalent**: tokens times list prices.
> They track how fast you use your quota, not what you pay. For your quota %, run
> `/usage` in Claude Code.

## Reports

Every report takes `--since DATE` / `--until DATE` or `--days N`, `--tz ZONE`,
`--harness LIST`, `--project LIST`, `--json` / `--csv` and `--dir PATH` (read a snapshot
instead of your home). All output below is the synthetic demo data in [`demo/`](demo), the
same data the tests check: one made-up developer, Orca bots and workers, a Conductor
workspace, Codex, opencode and pi. Token counts read k = thousand, M = million, B = billion.

### 📊 daily

How much did I spend each day, and on which models?

```sh
usagectl daily
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/daily-dark.svg">
  <img src="assets/screens/daily-light.svg" alt="usagectl daily output" width="980">
</picture>

- `--by harness|model|origin|project|cause` adds a row per key under each day (one or two, e.g. `--by harness,model`); the rows add up to the day.
- On a terminal, a line chart of $ per day sits above the table (3 days or more; `--no-chart` hides it). The bar after `$` is each day's spend against the most expensive day.
- `--order desc` puts the newest first; `--compact` drops the bars, the chart and the cache columns for narrow terminals. A narrow terminal drops the bars first, then shortens the text, then the cache columns; cells never wrap.
- Colours only on a terminal; `NO_COLOR` or `--no-color` turns them off. `--json` and `--csv` are plain data.

### 📅 weekly

The same per week, Monday first; last 4 weeks by default. Here split by harness:

```sh
usagectl weekly --by harness
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/weekly-dark.svg">
  <img src="assets/screens/weekly-light.svg" alt="usagectl weekly --by harness output" width="980">
</picture>

The header names the dates the rows cover: weeks or months with no calls are left out.
**Days** is a sparkline of the $ of each day in the week, on one scale for the whole table.

### 📆 monthly

The same per month; last 3 months by default, with a sparkline of the days of each month.
`--by origin` splits each month by what started each session (you, a bot, a worker, an
automation).

```sh
usagectl monthly
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/monthly-dark.svg">
  <img src="assets/screens/monthly-light.svg" alt="usagectl monthly output" width="980">
</picture>

### 💬 session

Which chats cost the most? One row per chat or session, most expensive first, named by
its project (or the bot or automation that ran it).

```sh
usagectl session --days 1
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/session-dark.svg">
  <img src="assets/screens/session-light.svg" alt="usagectl session output" width="980">
</picture>

- Shows the 20 most expensive; a line above the total counts the rest and their $. `--all` lists every session.
- `--order asc` lists the same 20 cheapest first. `--json` lists every session with its id, origin, first and last call.
- On a terminal wider than 80 columns, names get the extra room.

### ⏳ blocks

How close am I to a 5-hour limit window? One sequence of windows per
harness (each provider has its own limit), with the time left in the current one.

```sh
usagectl blocks --days 1
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/blocks-dark.svg">
  <img src="assets/screens/blocks-light.svg" alt="usagectl blocks output" width="980">
</picture>

A window starts at the hour of its first call and ends 5 hours later; the next call after
that, or after a 5-hour gap, starts a new one. All projects count toward it, as in a usage
limit, and `blocks` reads back as far as it needs (up to 35 days) to find where the current
chain of windows started.

### 🔍 causes

Where does the money come from? Each cause with its tokens, dollars and share, what it is
made of, the origins that spent on it and the projects, bots or automations behind the top
one. The causes add up to the total; [how they are computed](#how-causes-are-computed).

```sh
usagectl causes
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/causes-dark.svg">
  <img src="assets/screens/causes-light.svg" alt="usagectl causes output" width="980">
</picture>

- `--by harness|model|project` splits each cause another way (default: origin).
- `--by cause` on any other report gives each cause its own row, with the same names.

### 💾 cache

Is prompt caching working? Per row: the cache hit rate, uncached input, cache read and cache
write tokens and dollars, what the cache reads saved against the uncached input price, net
of the write premium (it can be negative), cache read tokens per write token, and below the
table the cache writes by [cause](#how-causes-are-computed).

```sh
usagectl cache --period total --by harness
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/cache-dark.svg">
  <img src="assets/screens/cache-light.svg" alt="usagectl cache output" width="980">
</picture>

- `--period day|week|month|session|total` (default `day`); `--weekly` is short for `--period week`. `--by harness|model|origin|project` adds rows, as in the other reports. The token and dollar totals are the same as `daily`'s.
- `--wide` adds the 5 min / 1 h write split, the read share of input $, the write premium, context tokens per call (average, p50, p90), rebuilds and busts. `--json` and `--csv` carry every metric.
- Providers that report only cached vs uncached input (OpenAI, Gemini and others) show `-` for cache writes and what depends on them, never a 0.

### 🆚 compare

Did my change help? The last 7 days against the 7 before, per cause by default, biggest
change first, plus dollars per active hour (time with calls under 5 minutes apart).

```sh
usagectl compare
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/compare-dark.svg">
  <img src="assets/screens/compare-light.svg" alt="usagectl compare output" width="980">
</picture>

- `--after DATE`: the day you changed something; `--before DATE`: the first day of the window to compare with. Both windows have the same length (`--days N`).
- `--by harness|model|origin|project` compares another breakdown, e.g. `usagectl compare --by origin`.

### 🔀 prs

What did each pull request cost? **build** is every call on the PR's branch, **coord** is
the rest of the sessions that opened or linked it (an orchestrator on main, for one).
Last 30 days by default.

```sh
usagectl prs
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/prs-dark.svg">
  <img src="assets/screens/prs-light.svg" alt="usagectl prs output" width="980">
</picture>

- `--by origin` (or harness, model, project) splits each PR's dollars under it: which bot, worker or person spent them.
- `--limit N` shows more PRs (default 20); `--order asc` the cheapest first; `--project` keeps one repository.

#### Cost per PR over time

Is a pull request getting cheaper or pricier? `--stats` gives one row per week (or
`--period month`): how many PRs, the median, average and p90 dollars per PR, their total,
and the share of all spend that week that went to a PR. Last 12 weeks by default.

```sh
usagectl prs --stats
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/prs-stats-dark.svg">
  <img src="assets/screens/prs-stats-light.svg" alt="usagectl prs --stats output" width="980">
</picture>

- A PR counts whole in the week it merged; its cost is never split across weeks. The merge date comes from your local git clone, offline: on the default branch, a merge commit "Merge pull request #N" or a squash commit whose subject ends in "(#N)", at its committer date. The clone is found from the folders the calls ran in (worktrees included) and matched by its `origin` name.
- Without such a commit (the PR is still open, was rebase-merged, merged after the window, or there is no clone on this machine) the PR counts in the week of its last call on its branch. The footer says how many PRs did, and `--json` gives `merged_prs` and `fallback_prs` per row.
- PR share counts each call in the week it ran: of all $ spent that week, the part linked to a PR.
- `--by origin` adds a row per origin under each week; `--project`, `--json` (with the build/coord split) and `--csv` work as everywhere.

> [!NOTE]
> History only goes back as far as your local logs. Claude Code deletes transcripts after
> 30 days by default; set `cleanupPeriodDays` higher in `~/.claude/settings.json` to keep
> more weeks for `--stats`.

### 🚦 statusline

When does my next message get expensive? The costliest moments are easy to miss: you step
away, the prompt cache expires, and the next message writes the whole chat to cache again.
`usagectl statusline` puts that in Claude Code's status line, at the moment you choose what
to type. Three moments of two demo chats:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/statusline-dark.svg">
  <img src="assets/screens/statusline-light.svg" alt="usagectl statusline in Claude Code" width="769">
</picture>

- **ctx** is the last call's prompt plus its reply: what the next message sends again.
- **warm till** is a clock time (the last call plus its cache lifetime, 5 min or 1 h), so the line stays true while Claude Code is idle.
- **rewrites ≈$** is ctx times the cache-write price of that model and lifetime, from [`prices.json`](usagectl/data/prices.json).

Print the snippet for this install and paste it into `~/.claude/settings.json` yourself
(the command never edits your settings):

```sh
usagectl statusline --print-config
```

```jsonc
{
  "statusLine": {
    "type": "command",
    "command": "/path/to/usagectl statusline",
    "padding": 0,
    "refreshInterval": 30
  }
}
```

<details>
<summary><b>Try it for one session, combine it with another status line, how fast it is</b></summary>

<br>

**One session first.** `--settings` loads extra settings for that session only, so your
`settings.json`, and a status line another tool manages there, stay as they are:

```sh
claude --settings '{"statusLine":{"type":"command","command":"usagectl statusline"}}'
```

The line appears after the first reply. If `usagectl` is not on the PATH Claude Code
sees, use the command that `--print-config` prints.

**Already have a status line?** Claude Code shows each printed line as its own row, so run
both from one small script and point `command` at it:

```sh
#!/bin/sh
# ~/.claude/statusline-combined.sh
input=$(cat)
printf '%s' "$input" | ~/.claude/statusline.sh            # your current command
printf '%s' "$input" | /path/to/usagectl statusline    # one more row
```

For one row instead, capture both outputs and join them with `printf '%s · %s\n'`.

**Speed.** It reads only the end of the session's transcript (at most 8 MB, usually
256 KB), runs in about 35 ms on a 50 MB transcript, prints numbers only, and prints nothing
rather than an error. Claude Code reruns it after each reply, after `/compact` and on a few
other events; `refreshInterval` (seconds) also reruns it while you are away, so the line
turns cold on time. Install it with `uv tool` or `pipx` rather than running it through
`uvx`, which resolves the package on every run and is too slow for a status line.

</details>

### 📡 otel

My agent sends OpenTelemetry instead of writing logs. `usagectl otel serve` receives OTLP
on this machine (or `otel import` reads a Collector's file export) and keeps the token
counts only; every report then includes those calls. Here a Mistral Vibe export joins the
demo day:

```sh
usagectl otel serve            # OTLP/HTTP on http://127.0.0.1:4318 (JSON or protobuf, gzip ok)
usagectl otel import otel.json # OTLP JSON from an OpenTelemetry Collector's file exporter
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screens/otel-dark.svg">
  <img src="assets/screens/otel-light.svg" alt="usagectl otel import, then usagectl daily" width="980">
</picture>

Each model call becomes one line in `~/.usagectl/otel/usage-YYYY-MM-DD.jsonl`: harness,
time, session and request ids, model and token counts. Prompts, replies, tool content,
e-mail addresses and every other attribute are dropped on arrival and never written. When
an agent's own logs are also on this machine, the logs win and each call counts once. Setup
per agent:

<details>
<summary><b>OpenTelemetry setup per agent, and how each call counts once</b></summary>

<br>

| Harness | Setup (verified with) | What is read |
|---|---|---|
| Claude Code | `CLAUDE_CODE_ENABLE_TELEMETRY=1 OTEL_LOGS_EXPORTER=otlp OTEL_METRICS_EXPORTER=none OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318` (Claude Code 2.1.337) | the `claude_code.api_request` event: `input_tokens` (uncached), `output_tokens`, `cache_read_tokens`, `cache_creation_tokens` with its 5-minute and 1-hour split, `model`, `request_id`, `session.id`. The `claude_code.llm_request` span, if traces are on, is the same request and counts once. |
| Codex | in `~/.codex/config.toml`: `[otel]` then `exporter = { otlp-http = { endpoint = "http://127.0.0.1:4318/v1/logs", protocol = "json" } }` (`"binary"` also works) (codex-cli 0.172.0) | the `codex.sse_event` event of kind `response.completed`: `input_token_count` (includes cached and cache-write tokens), `output_token_count` (includes reasoning), `cached_token_count`, `cache_write_token_count`, `reasoning_token_count`, `model`, `conversation.id` |
| Gemini CLI | `GEMINI_TELEMETRY_ENABLED=true GEMINI_TELEMETRY_OTLP_ENDPOINT=http://127.0.0.1:4318 GEMINI_TELEMETRY_OTLP_PROTOCOL=http GEMINI_TELEMETRY_LOG_PROMPTS=false` (from its docs and source; not run here) | the `gemini_cli.api_response` event: `input_token_count` (includes cached), `output_token_count`, `cached_content_token_count`, `thoughts_token_count` (billed as output), `model`, `session.id` |
| Mistral Vibe | in Vibe's `config.toml`: `enable_otel = true` and `otel_endpoint = "http://127.0.0.1:4318"` (from its source; not run here) | its GenAI spans: `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.request.model`, `gen_ai.conversation.id`. Vibe states no cache split, so all input is billed as input. |
| Anything else | point its OTLP/HTTP exporter at `http://127.0.0.1:4318` | spans or log records that follow the [GenAI conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/): `gen_ai.usage.input_tokens` (which includes cached tokens), `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.cache_creation.input_tokens`, `gen_ai.usage.output_tokens` (includes `gen_ai.usage.reasoning.output_tokens`), `gen_ai.response.model` or `gen_ai.request.model`, `gen_ai.conversation.id`. Agent and tool spans (`invoke_agent`, `execute_tool`) are skipped, since they sum their child calls. Calls show as "Other (OTel)" unless the service is one usagectl knows. |

A Collector works too: add a `file` exporter (`exporters: { file: { path: ./otel.json } }`)
to the pipelines that carry these logs and traces, then run `usagectl otel import otel.json`.
Importing the same file twice adds nothing.

**Each call counts once.** Inside OpenTelemetry data, a harness's own events win: Codex, for
one, also sends spans with the same usage but no conversation id, so when a harness's own
events are present, its GenAI spans are left out. Against the logs usagectl reads, **the
logs win**: when the same harness's logs are on this machine, an OTel call of a session those
logs hold is dropped (Claude Code `session.id`, Codex `conversation.id` and Gemini CLI
`session.id` are the logs' own session ids). An OTel call of a session the logs do not hold,
say from another machine, counts. For other harnesses whose logs usagectl reads, OTel calls
cannot be matched to a session and are dropped whenever their logs exist. The footer says
how many calls each rule removed. On a real Claude Code run and a real Codex run, the OTel
counts equalled the logs' counts for every class.

</details>

### 📄 JSON and CSV

Every report prints a versioned JSON document with `--json` (`"schema": "usagectl.daily/2"`):
exact token counts, dollars, calls, harnesses, models and a data-quality block. One row of
`usagectl daily --json --days 2` on the demo data:

```json
{
 "schema": "usagectl.daily/2",
 "window": {"from": "2026-12-03", "to": "2026-12-04", "tz": "UTC"},
 "unit": "api_equivalent_usd",
 "rows": [
  {
   "date": "2026-12-04",
   "input_tokens": 156934,
   "output_tokens": 452225,
   "reasoning_tokens": 153278,
   "cache_write_tokens": 3806626,
   "cache_write_1h_tokens": 3519518,
   "cache_read_tokens": 103941337,
   "total_tokens": 108357122,
   "usd": 57.436064,
   "calls": 980,
   "unpriced_calls": 0,
   "harnesses": ["claude_code", "codex", "pi"],
   "models": ["claude-opus-5-5", "claude-sonnet-5-5", "gpt-6.1-sol", "claude-haiku-5-5"]
  }
 ]
}
```

`--csv` prints one row per period (or per period and `--by` key), for a spreadsheet:

```sh
usagectl daily --csv --days 3 --by harness > usage.csv
```

<details>
<summary><b>Every flag</b></summary>

<br>

| Flag | Reports | |
|---|---|---|
| `--since DATE`, `--until DATE` | all | first and last day, `YYYY-MM-DD` or `YYYYMMDD` |
| `--days N` | all | the last N days, today included |
| `--tz ZONE` | all | time zone for days and hours, e.g. `Europe/Paris` (default: this machine's) |
| `--harness LIST`, `--project LIST` | all | only these harnesses or projects, comma separated |
| `--json`, `--csv` | all | versioned JSON or CSV instead of a table |
| `--dir PATH` | all | read the traces under PATH instead of your home folder |
| `--by DIM` | periods, `causes`, `cache`, `compare`, `prs` | split by `harness`, `model`, `origin`, `project` or `cause` (not `prs` or `cache`); one or two, e.g. `--by harness,model` |
| `--order asc\|desc` | periods, `cache`, `prs` | row order: oldest (or cheapest, for `session` and `prs`) first, or the reverse |
| `--compact` | periods, `causes`, `cache`, `compare`, `prs` | fewer columns and no bars, for narrow terminals |
| `--no-chart` | `daily` | no line chart of $ per day above the table (shown on a terminal, 3 days or more) |
| `--no-color` | all | no colours (also off with `NO_COLOR` set, or when the output is not a terminal) |
| `-v`, `--verbose` | all | show full data-quality diagnostics in the footer (files read, missing fields, notes) |
| `--no-cache` | all | bypass the local parse cache (also `USAGECTL_NO_CACHE=1`) |
| `--all` | `session`, `cache` | every session, not only the 20 most expensive |
| `--after DATE`, `--before DATE` | `compare` | first day of each window |
| `--limit N` | `prs` | PRs to show (default 20) |
| `--stats` | `prs` | one row per week or month instead of one per PR (`--period week\|month`) |
| `--period P` | `prs`, `cache` | `prs --stats`: `week` or `month`; `cache`: `day`, `week`, `month`, `session` or `total` |
| `--wide` | `cache` | more columns: 5 min / 1 h writes, read share of input $, write premium, context per call, rebuilds, busts |

"Periods" are `daily`, `weekly`, `monthly`, `session` and `blocks`. `statusline` and `otel`
take only their own flags; `usagectl <command> --help` lists them.

</details>

## Supported agents

23 agents, plus OpenTelemetry. Each data folder can be moved with an environment variable.

| Agent | Reads | Checked on |
|---|---|---|
| Claude Code | JSONL transcripts, with subagents and workflows | real traces: every token class, and dollars to the cent |
| Codex | JSONL sessions, `.jsonl.zst` included | real traces: every token class |
| opencode | SQLite database (and legacy JSON) | real traces: every token class |
| pi | JSONL sessions | real traces: every token class |
| Gemini CLI | JSONL chats (and legacy JSON) | synthetic traces: every token class |
| Antigravity | SQLite conversations | synthetic: every class and dollars |
| Amp | JSON threads | synthetic: every class and dollars |
| Copilot CLI | `events.jsonl` sessions | synthetic: every class and dollars |
| Droid (Factory) | session settings files | synthetic: every class and dollars |
| Codebuff | chat message files | synthetic: every class and dollars |
| Cline | task files (VS Code and forks) | synthetic: every class and dollars |
| Hermes Agent | SQLite state | synthetic: every class and dollars |
| Goose | SQLite sessions | synthetic: every class and dollars |
| OpenClaw | JSONL and SQLite | synthetic: every class and dollars |
| Kilo Code | SQLite database and extension tasks | synthetic: every class and dollars |
| Kimi CLI | `wire.jsonl` sessions | synthetic: every class |
| Qwen Code | JSONL chats | synthetic: every class |
| Grok Build | `updates.jsonl` sessions | synthetic: every class |
| ZCode | SQLite database | synthetic: every class |
| DeepSeek Harness | JSONL sessions, `.zstd` included | synthetic: every class |
| Roo Code | task files (VS Code and forks) | synthetic: fixtures built from Roo's source |
| OpenHands | conversation state and events | synthetic, and real totals equal OpenHands' own ledger |
| Zed | SQLite threads | synthetic: fixtures built from Zed's source |
| OpenTelemetry | `usagectl otel` store | real Claude Code and Codex exports matched their own logs |

Cursor, Aider, Continue, Crush, Kiro, Warp, Windsurf and a few more keep no usable token
counts on disk; usagectl never estimates tokens from text.

<details>
<summary><b>Paths, token classes and notes per agent</b></summary>

<br>

"Synthetic" means made-up traces in each agent's own format, checked against reference
counts (`tests/test_oracle_synthetic.py`, runs in CI): the reference snapshot holds no real
traces of those harnesses.

| Harness | What is read | Token classes | Checked on |
|---|---|---|---|
| Claude Code | `~/.claude/projects`, `~/.config/claude/projects` and `~/.claude/<name>/projects` (separate config folders), `**/*.jsonl` incl. subagents and workflows | input, output, cache read, 5-min and 1-h cache writes | real traces: every class and dollars |
| Codex | `~/.codex/sessions` and `archived_sessions` (also in `~/.codex/<name>/`, separate config folders), `*.jsonl` and `*.jsonl.zst` | input, output (incl. reasoning), cache read, cache write | real traces: every class |
| opencode | `~/.local/share/opencode/opencode.db` (or `opencode-<channel>.db`), legacy `storage/message/` | input, output, reasoning, cache read, cache write | real traces: every class |
| pi | `~/.pi/agent/sessions/**/*.jsonl` | input, output, cache read, cache write | real traces: every class |
| Gemini CLI | `~/.gemini/tmp/*/chats/**/*.jsonl` and legacy `*.json` | input, output, thoughts, cache read | synthetic: every class |
| Antigravity | `~/.gemini/antigravity*/conversations/*.db` (read-only) | input, output, reasoning, cache read, cache write | synthetic: every class and dollars |
| Amp | `~/.local/share/amp/threads/**/*.json` | input, output, cache read, cache write | synthetic: every class and dollars |
| Copilot CLI | `~/.copilot/session-state/*/events.jsonl` | input, output (incl. reasoning), cache read, cache write | synthetic: every class and dollars |
| Droid (Factory) | `~/.factory/sessions/**/*.settings.json` | input, output, thinking, cache read, cache write (per session¹) | synthetic: every class and dollars |
| Codebuff | `~/.config/manicode{,-dev,-staging}/projects/*/chats/*/chat-messages.json` | input, output, cache read, cache write | synthetic: every class and dollars |
| Cline | `~/.cline` and the extension's globalStorage² (`saoudrizwan.claude-dev`) | input, output, cache read, cache write | synthetic: every class and dollars |
| Hermes Agent | `~/.hermes/state.db` (read-only) | input, output (incl. reasoning), cache read, cache write (per session¹) | synthetic: every class and dollars |
| Goose | `~/.local/share/goose/sessions/sessions.db` (read-only) | input, output (per session¹; no cache classes recorded) | synthetic: every class and dollars |
| OpenClaw | `~/.openclaw/**/*.jsonl` (and `~/.clawdbot`, `~/.moltbot`, `~/.moldbot`), `agents/*/agent/openclaw-agent.sqlite` | input, output, cache read, cache write | synthetic: every class and dollars |
| Kilo Code | `~/.local/share/kilo/kilo.db` (read-only); the extension's globalStorage² (`kilocode.kilo-code`) | input, output, reasoning, cache read, cache write | synthetic: every class and dollars (database only³) |
| Kimi CLI | `~/.kimi/sessions/**/wire.jsonl` (and `~/.kimi-code`) | input, output, cache read, cache write | synthetic: every class |
| Qwen Code | `~/.qwen/projects/*/chats/*.jsonl` and `chats/archive/` | input, output, thoughts, cache read | synthetic: every class⁴ |
| Grok Build | `~/.grok/sessions/*/*/updates.jsonl` | input, output (incl. reasoning), cache read, cache write (per turn¹) | synthetic: every class |
| ZCode | `~/.zcode/cli/db/db.sqlite` (read-only) | input, output, cache read, cache write | synthetic: every class |
| DeepSeek Harness | `~/.dsh/sessions/*/*/session[.vN].jsonl[.zstd]` | input, output, cache read, cache write | synthetic: every class⁴ |
| Roo Code | the extension's globalStorage² (`rooveterinaryinc.roo-cline`): `tasks/*/ui_messages.json`, model from `api_conversation_history.json` | input, output, cache read, cache write | synthetic fixtures built from Roo's source⁶ |
| OpenHands | `~/.openhands/**/<conversation>/base_state.json` and its `events/` | input, output (incl. reasoning), cache read, cache write | synthetic fixtures, and on real conversations the totals equal OpenHands' own ledger⁷ |
| Zed | `threads/threads.db` in Zed's data folder (read-only) | input, output, cache read, cache write (per thread¹) | synthetic fixtures built from Zed's source⁸ |
| OpenTelemetry | `~/.usagectl/otel/usage-*.jsonl`, written by `usagectl otel` | as each harness states them (see [OpenTelemetry](#-otel)) | real Claude Code and Codex exports matched their own logs exactly; synthetic for the rest |
| Cursor | nothing: no adapter⁵ | none on disk | nothing to check |

Each data folder can be moved with an environment variable (`CLAUDE_CONFIG_DIR`,
`CODEX_HOME`, `OPENCODE_DATA_DIR`, `PI_AGENT_DIR`, `GEMINI_DATA_DIR`, `ANTIGRAVITY_DATA_DIR`,
`AMP_DATA_DIR`, `COPILOT_HOME`, `DROID_SESSIONS_DIR`, `CODEBUFF_DATA_DIR`, `CLINE_DATA_DIR`,
`HERMES_HOME`, `GOOSE_PATH_ROOT`, `OPENCLAW_DIR`, `KILO_DATA_DIR`, `KIMI_DATA_DIR`,
`QWEN_DATA_DIR`, `GROK_HOME`, `ZCODE_HOME`, `DSH_HOME`; `usagectl --help` lists them), or by
OpenHands' own `OPENHANDS_PERSISTENCE_DIR` and `OPENHANDS_CONVERSATIONS_DIR`. Roo Code, Zed and
the OpenTelemetry store have usagectl variables: `ROO_CODE_DATA_DIR` (for Roo's
`customStoragePath`), `ZED_DATA_DIR`, `USAGECTL_OTEL_DIR`. They apply to your own home only:
`--dir PATH` reads a snapshot as it is.

¹ These sources keep totals, not single calls: Droid, Hermes and Goose one row per session,
Zed one row per thread, Grok Build one row per completed turn (several requests). Those rows are dated by the
session start (or turn end), flagged "per-call usage" in the footer, and their cache writes
are not given a cause ("unattributed"), since no single call explains them.
² VS Code, VS Code Insiders, Cursor, Windsurf and VSCodium, on macOS
(`~/Library/Application Support/<editor>/User/globalStorage/`) and Linux
(`${XDG_CONFIG_HOME:-~/.config}/<editor>/User/globalStorage/`).
³ Only the CLI database is checked on synthetic traces. usagectl also reads the extension's tasks (a
Roo Code fork, same `ui_messages.json` format, read as Roo's: see ⁶); a request there without
a model id is counted as unpriced instead of dropped.
⁴ Output is never inferred by subtraction (a Qwen record without
`candidatesTokenCount`, a DeepSeek Harness event without `outputTokens` gets none): usagectl never
bills tokens a source does not state, so those calls get no output and are flagged
"token split". A total above the stated classes is never billed by any adapter.
⁵ Cursor's local databases keep chats but no per-call token counts; Cursor counts and bills
usage on its servers. Nothing is estimated from text length.
⁶ Roo writes `tokensIn` as the total input, cache included, since Roo 3.29.5 (2025-11-01);
before that it was uncached for the Anthropic protocol. usagectl takes the cache classes out
of requests dated from that release, or sent over the OpenAI protocol, and never when
`tokensIn` is below the request's own cache counts. Roo writes no model id per request: it
comes from the `<model>` tag of the request's environment details (only that tag is read).
⁷ One row per model call (`stats.usage_to_metrics.*.token_usages`), dated by the event that
carries its response id. OpenHands' prompt count includes both cache classes (litellm's
convention), so they are taken out of input. ACP conversations, where OpenHands drives
Claude Code, Codex or another agent, are not read: that agent logs the same usage itself.
⁸ Zed keeps a running total per thread (`cumulative_token_usage`, since Zed's June 2026
release), already split into uncached input, output and both cache classes. Older threads
have no total and are listed in the footer, not estimated.

</details>

<details>
<summary><b>Agents that keep no usable token counts on disk</b></summary>

<br>

Checked against each agent's source code where it is open, else its docs and the readers
other tools ship. None of these gets an adapter: usagectl never estimates tokens from text.

| Agent | What it keeps locally | Why there is no adapter |
|---|---|---|
| Aider | `.aider.chat.history.md`; with `--analytics-log`, `message_send` events | The chat history has rounded counts ("2.3k sent"). The opt-in analytics log has `prompt_tokens` and `completion_tokens` per message, but cache reads and writes are folded into `prompt_tokens`, and when the provider returns no usage the numbers are Aider's local tokenizer estimates. |
| Continue | `~/.continue/dev_data` (`tokensGenerated.jsonl`, `devdata.sqlite`); CLI sessions in `~/.continue/sessions` | `dev_data` counts come from Continue's own tokenizer, not the provider. CLI session files keep one total per session with no model id, and its input count is uncached for Anthropic but cache-inclusive for OpenAI-style providers, which the file does not record. |
| Crush (Charm) | `.crush/crush.db` | The session's `prompt_tokens` and `completion_tokens` are overwritten with the last request's context size on every step, not summed; only the cost accumulates. Per-request usage goes to Crush's remote telemetry only. |
| Cursor | `state.vscdb`, agent transcripts in `~/.cursor/projects` | Per-message `tokenCount` fields are written as 0 by current versions; transcripts carry no usage. Usage is on Cursor's dashboard. |
| Amazon Q Developer CLI (now Kiro CLI) | conversations in SQLite | Its streaming API returns no token counts to the client (metadata events carry only conversation and message ids; metering is in credits). |
| Kiro (IDE and CLI) | session files under `~/.kiro` | Billed in credits. Token fields in local session files are commonly 0; readers in other tools estimate from text length. Closed source, no documented token fields. |
| Warp | nothing usable | Closed source; usage is measured in credits on Warp's servers. |
| Trae | nothing usable | Closed source; usage is only in Trae's account usage API. |
| Windsurf | `~/.codeium/windsurf` (config) | Closed source; Cascade is billed in credits; no documented local token counts. |
| Junie (JetBrains) | `~/.junie/sessions/*/events.jsonl` | Other tools read token counts from `LlmResponseMetadataEvent.modelUsage`, but Junie is closed source and whether its input count includes cached tokens is not documented. Needs a real sample first (TODOS.md). |
| Auggie (Augment CLI) | `~/.augment/sessions/*.json` | Augment's changelog says session files record per-exchange model ids; other tools read a per-turn `token_usage` there, but Augment does not document its fields. Needs a real sample first (TODOS.md). |
| Mistral Vibe | `~/.vibe/logs/session` | Vibe 2 kept one total per session; Vibe 3 keeps per-call usage only in a recovery journal with no per-call time. Vibe emits OpenTelemetry GenAI spans, so it is read through [`usagectl otel`](#-otel). |

</details>

## How causes are computed

Each call's cost is split by token class, and each slice goes to exactly one cause, so the
causes always add up to the total. Causes are decided per trace file (the main session and
each subagent on their own), in time order, with the two days before the window read so the
first call knows what came before. `causes`, `compare` and `--by cause` use the same names.

| Cause | In plain words |
|---|---|
| Session and subagent starts | The first call writes the whole prompt (system prompt, CLAUDE.md, tools) to cache. |
| Cache rebuilt after idle | More time than the cache's lifetime (5 min or 1 h) passed, so the next call wrote the context again. |
| Cache lost mid-session | Same rewrite with no idle gap: compaction, a model switch, a tool-list change. |
| New context written to cache | Normal growth: new messages and tool results appended since the last call. |
| Context re-read per call | Every call reads the whole conversation so far back from cache. |
| Output and thinking | Output tokens, thinking included, split by reasoning effort. |
| Uncached input | Input neither read from nor written to cache (for OpenAI-style models, cache misses). |

The cache rules run per trace file, call by call: the first call is a **start**; after that,
if the call read back less than half of the previous prompt, the cache was lost, and it was
an **idle rebuild** when the gap was longer than the cache lifetime, else a **mid-session
bust**; otherwise the new write is **growth**. Reports only read the breakdown; they never
recompute a dollar.

```mermaid
flowchart TB
  CC["Claude Code · .jsonl"] --> AD
  CX["Codex · .jsonl, .jsonl.zst"] --> AD
  OC["opencode · SQLite"] --> AD
  PI["pi · .jsonl"] --> AD
  GM["Gemini CLI · .jsonl, .json"] --> AD
  AG["Antigravity · SQLite"] --> AD
  AM["Amp · .json"] --> AD
  CP["Copilot CLI · .jsonl"] --> AD
  MO["Droid, Codebuff, Cline, Hermes, Goose, OpenClaw,<br/>Kilo, Kimi, Qwen, Grok, ZCode, DeepSeek Harness,<br/>Roo Code, OpenHands, Zed"] --> AD
  OT["OpenTelemetry · usagectl otel serve / import"] --> AD
  AD["One adapter per harness → one Call record"] --> DP["Dedupe by message id (logs win over OTel), then price<br/>(1 h writes, long-context tiers, fast mode; unknown = unpriced)"]
  DP --> LC["Tag the origin, then apply the cause rules per trace file<br/>(start, growth, idle rebuild, bust)"]
  LC --> BR["Slices: each call's four token classes, each with its cause and $"]
  BR --> D["daily · weekly · monthly · session · blocks"]
  BR --> W["causes · cache · compare"]
  BR --> P["prs"]
```

### Origins

An origin says what started a session, as tool/role: `terminal`, `orca/bot`,
`orca/worker`, `orca/automation`, `conductor`, `openhands`, `openhands/automation`,
`subagent`, `workflow`, `codex/exec`, `codex/app`, `copilot/vscode`. The rules live in
[`usagectl/data/orchestrators.json`](usagectl/data/orchestrators.json); a new orchestrator
is a new rule, not new code. The first match wins.

<details>
<summary><b>How each origin is detected</b></summary>

<br>

1. **Orca** (when Orca's local session database exists): `orca/automation` if its Orca
   chat is named `<automation> run <N>`; otherwise `orca/bot` if it ran in
   `~/.orca/bots/<bot>/`, else `orca/worker`.
2. `conductor`: working directory under `~/conductor/`.
3. `openhands/automation` (`~/.openhands/agent-canvas/workspaces/automation-runs/`),
   then `openhands` (anything else under `~/.openhands/`).
4. **Orca without its database**: Codex originator `orca_desktop`, Claude Code entrypoint
   `orca`, or a folder under `~/.orca/bots/` or `~/orca/workspaces/` gives `orca/bot` or
   `orca/worker` only. When such sessions exist and Orca's session database could not be
   read (missing, locked, or an unknown schema), the footer says automation runs were not
   detected. Without Orca sessions there is no footer line; `--json` always reports
   the database status as `orca_db`.
5. `workflow` and `subagent`: Claude Code traces under `subagents/workflows/` and
   `subagents/`.
6. `codex/exec` (originator `codex_exec`) and `codex/app` (`Codex Desktop`, `T3 Code`).
7. `copilot/vscode`: a Copilot CLI session whose `workspace.yaml` names the client
   `vscode-agent-host`.
8. Anything else is `terminal`. Gemini CLI, Amp and the sources from Droid through
   DeepSeek Harness record no origin, so their sessions are tagged by
   folder rules only; Amp, Droid, Codebuff, Cline, Hermes, OpenClaw and Kimi record no
   folder either.

</details>

## Accuracy

Checkable claims, each covered by a test:

- **Each reply is counted once**, even when it is streamed over several lines or copied into a
  resumed or forked session: dedupe by message id, keeping the final record, timed at its
  first record (so a reply streamed across midnight lands on the day it started).
- **1-hour cache writes at their own price**, separate from 5-minute writes.
- **Long-context rate cards** (for example Haiku 5.5 above 100K prompt tokens) and fast mode.
- **Unknown models are shown as unpriced, never as $0**: their tokens count, a row with
  only unpriced calls shows `n/a` for `$`, and the footer lists them.
- **Compressed logs are read** (Codex `.jsonl.zst`, DeepSeek Harness `.zstd`, Zed's threads)
  with Python 3.14's zstd module or the `zstd` command, else skipped and counted. A log whose
  last zstd frame is cut (still being written) keeps every complete frame before the cut.
- **Rows add up**: periods to the total, `--by` rows to their period, causes to the total.

On a real month of traces (35 days, Europe/Paris), `usagectl daily`, `weekly` and
`monthly` token counts match what each agent logs, to the token, per period and per
harness, for every token class, on Claude Code, Codex, opencode and pi; Claude Code
dollars match to the cent. Every harness is priced from the same list prices in
[`prices.json`](usagectl/data/prices.json), never from a cost the agent stored, and a model
missing from it is unpriced rather than given a fallback rate. Reasoning tokens are counted
in output, as billed, and given as `reasoning_tokens` in `--json`. The oracle test that checks this runs locally against a
frozen snapshot of real traces (`tests/test_oracle.py`, pointed at it with
`USAGECTL_ORACLE_HOME`); it skips in CI, since real traces are never committed.

The other sixteen sources (Gemini CLI, Antigravity, Amp, Copilot CLI, Droid, Codebuff,
Cline, Hermes Agent, Goose, OpenClaw, Kilo Code, Kimi CLI, Qwen Code, Grok Build, ZCode and
DeepSeek Harness) match exactly on synthetic traces, every token class, and dollars match
list prices. A few rules are deliberate: a call that appears twice (a Gemini session
migrated from `.json` to `.jsonl`, an Amp ledger event replayed in its thread, a copied Amp
thread, a Cline task found under two data roots) is counted once; output a source does not
state is not inferred by subtraction (note ⁴ above); Copilot's optional OpenTelemetry export and every
recorded cost or credit (Copilot, Codebuff, Hermes, Grok, Cline, OpenClaw, Kilo) are not
read, since every harness is priced from the same list prices; Gemini 2.5 Pro is priced at
Google's list price ($1.25/$10 per 1M, more above 200K), and DeepSeek, Kimi, Qwen, GLM and
Grok models at OpenRouter's.

## Privacy

- **Offline reports, no telemetry.** Reports run with networking modules blocked in tests.
  `usagectl otel serve` only listens, on 127.0.0.1 by default, and keeps token counts only
  (see [OpenTelemetry](#-otel)). Persona scoring sends nothing off the laptop.
  Publishing is separate: `persona publish` sends only the result you approve,
  never sessions. `persona unpublish` contacts the share site to delete a card.
  A social-sharing command opens your browser; you choose whether to post.
- **Reports use token counts and metadata only.** The usage reports read usage numbers,
  model names, timestamps, directories and branches, not prompt, reply or tool text.
  [Persona](#persona-find-your-coding-instrument), and only Persona, reads the messages
  you typed along with tool activity and session metadata when you run it. Scoring
  is local; the skill displays only your result in chat, not session text.
- **Git, read-only and local.** Only `prs --stats` runs `git log` on the default branch of
  the clones your calls ran in, and keeps the PR number and date of merge and squash commits.
  It never fetches.
- **Orca's database is read-only.** Usage reports look up session IDs and chat names
  for origin attribution and keep only automation names (`<automation> run <N>`).
  Persona also uses local dispatch and session IDs and timestamps to link worker builds.
- **Side files, one field or three.** Antigravity's conversation summaries give only the
  workspace folder, the parent conversation and the source (never titles or previews);
  Copilot CLI's `workspace.yaml` gives only `client_name`; Grok Build's `summary.json` gives
  the session id, folder and current model; Kimi's `config.json` gives the model; a Droid
  transcript is searched only for its `Model:` line. SQLite databases are opened read-only and
  only usage columns are selected.
- Output names your projects, bots and branches. Check before you paste it somewhere public.

## Use it from your agent

In Claude Code, the [plugin](#install) does this for you. In another agent, paste this:

```text
Run `usagectl causes --json` (or `python3 -m usagectl causes --json` from a clone).
Tell me my total, my top cause in two sentences using its dollars and share, and the
origin and project that spent most on it. Then run `usagectl compare --json` and
name the rows that changed most since last week.
```

## FAQ

### What do the Persona scales show?

The raw Builder share is the percentage of typed sessions with recorded tool
calls that led to code, interface, infrastructure or data changes or commits.
Changes count whether your agent made them directly or an agent it started made
them, when the logs record the launch or parent session. Documentation-only
edits do not count. Sessions without tool-call records are not classified as
Explorer. If no typed session records tool calls, Persona cannot assign an
instrument.

Persona rounds each raw share to the nearest whole percent and compares it with
its method's cutoff. The `instrument-local-v4` cutoffs are 25% for Builder,
25% for Delegator, 10% for Controller, and 55% for Marathoner. A share at or
above the cutoff counts toward the right-hand side.

In v4 the cutoff is at the centre of the bar. The dot compares your share
with a fixed reference distribution centred on that cutoff, using the spread
observed in nine public reference participants. The verdict says “Leaning”
when your share is close to the line. The report shows your actual
session share, not the percentile. Builder and Controller cutoffs are
set by judgement; Delegator and Marathoner cutoffs are reference-group medians.

The saved result keeps the session counts and cutoffs used. The public card
uses the same shares, with an unmeasurable Controller as null. Old v3 reports
keep their original linear scales and cutoffs. Start a fresh run to use v4.

For maintainers, `python -m scripts.update_persona_population SHARES.csv`
proposes parameters for a future method. The population mean is the cutoff
in logit space, so adopting a new mean also moves the letter cutoff. The
spread output is `sqrt(E[sigma^2])`, the square root of the posterior expected
variance.


<details>
<summary><b>Is the dollar figure what I pay?</b></summary>

No. It is the API-equivalent cost: tokens times list prices from
[`prices.json`](usagectl/data/prices.json) (dated in every footer). On a subscription it is
a proxy for how fast you burn quota. `/usage` in Claude Code shows the quota itself.
</details>

<details>
<summary><b>Can I run it on someone else's traces?</b></summary>

Yes: `usagectl daily --dir PATH`, where PATH is a home-like folder holding any of the data
folders above (`.claude`, `.codex`, `.local/share/opencode`, `.factory`, `.qwen`, ...). Try it on the demo data:
`python3 demo/make_demo.py --out /tmp/demo` then `usagectl causes --dir /tmp/demo --until 2026-12-04`.
</details>

<details>
<summary><b>Why is a model "unpriced"?</b></summary>

It is not in the price table yet. Its tokens are still counted, but no dollar is made up.
Add it to `usagectl/data/prices.json`. A name that only stands for a model (a gateway alias
such as a bare `claude-sonnet`) gets an `alias` entry instead: its calls are reported under
that model, and when the logs do not say which model the alias ran, `-v` and the `--json`
`quality.priced_as` block mark the price as an assumption.
</details>

<details>
<summary><b>My harness is missing.</b></summary>

Each harness is one adapter in `usagectl/harnesses/` yielding the same `Call` record.
Adding one is a single file plus a test, checked on real data.
</details>

<details>
<summary><b>How long does it take?</b></summary>

About 10 s for a heavy week (about 3,000 trace files, 7 GB of Claude Code logs) on one
core with Python 3.9. A line on stderr shows progress after two seconds.
</details>

## Roadmap

- Check the sixteen synthetic-only sources on someone's real traces.
- Cursor, once it keeps token counts on disk.

## Contributing

```sh
pip install -e .                         # usagectl and rich, in a virtualenv
python3 -m unittest                      # all tests, synthetic data only
python3 scripts/build_assets.py          # demo data, goldens, screenshots, badges
python3 scripts/build_assets.py --all    # + logo and GIF (Docker, run with --network none)
```

Before merging a change, QA it on your own traces:

```sh
scripts/qa <PR number>                   # smoke suite: the PR's build vs main, last 7 full days
scripts/qa <PR number> daily --by model  # one command: the PR's output, then a diff vs main
```

`scripts/qa` runs both builds with `uvx` (nothing installed), each with its own parse cache,
and prints exit code, run time and $ and token totals per command, then a pass / changed /
new / fail table. It takes a branch or a local checkout instead of a PR number,
`--base pypi` to compare with the released version, and `--out DIR` to keep the outputs
(never inside the repository). It exits 1 when a command crashes on the branch.

- `demo/make_demo.py` writes the synthetic home folder; `demo/golden/` holds the README
  commands' output on it, and `tests/test_demo.py` fails when they drift.
- Screenshots are drawn from that output by `scripts/term_svg.py`; the GIF comes from
  `demo/hero.tape`; the logo from `scripts/make_logo.py`. The Docker
  images are in `assets/docker/`.
- Runtime code stays Python 3.9 with one dependency, rich (tables and colours). The
  status line imports only the standard library, so it stays fast.
