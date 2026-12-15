# Reports

The report examples use [synthetic data](../demo/). Token units are k for thousand, M for million, and B for billion. The [flag table](#report-flags) covers filters, output formats and layout.

## daily

See your usage and spend per day. The default window is seven days.

```sh
usagectl daily
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/daily-dark.svg">
  <img src="../assets/screens/daily-light.svg" alt="usagectl daily output" width="980">
</picture>

- `--by harness|model|origin|project|cause` splits each day into rows that add up to that day’s total. Pick one or two dimensions, such as `--by harness,model`.
- The terminal shows a daily spending chart for windows of three days or more. Hide it with `--no-chart`. Each bar in the table compares that row’s cost with the most expensive day.
- Use `--order desc` to show the newest day first. `--compact` drops the bars, chart and cache columns. On narrow terminals usagectl drops the bars, shortens text and then drops the cache columns to keep cells on one line.
- `NO_COLOR` or `--no-color` turns off terminal colors. The `--json` and `--csv` outputs contain plain data.

## weekly

Weekly reports show the last four weeks by default and start each week on Monday. This example splits spend by agent.

```sh
usagectl weekly --by harness
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/weekly-dark.svg">
  <img src="../assets/screens/weekly-light.svg" alt="usagectl weekly --by harness output" width="980">
</picture>

The header names the dates the rows cover: weeks or months with no calls are left out.
**Days** is a sparkline of the $ of each day in the week, on one scale for the whole table.

## monthly

Monthly reports show the last three months by default, with a sparkline for the days in each month. Use `--by origin` to group sessions by what started them.

```sh
usagectl monthly
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/monthly-dark.svg">
  <img src="../assets/screens/monthly-light.svg" alt="usagectl monthly output" width="980">
</picture>

## session

The session report shows the most expensive chats first and names them by project or origin.

```sh
usagectl session --days 1
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/session-dark.svg">
  <img src="../assets/screens/session-light.svg" alt="usagectl session output" width="980">
</picture>

The table shows the 20 most expensive sessions and summarizes the rest above the total. `--all` lists every session.

Use `--order asc` to show the same 20 cheapest first. The JSON output includes every session with its ID, origin, first and last call. On terminals wider than 80 columns, names get the extra room.

## blocks

The blocks report groups calls into five-hour usage windows by agent and shows how much time is left in the current one.

```sh
usagectl blocks --days 1
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/blocks-dark.svg">
  <img src="../assets/screens/blocks-light.svg" alt="usagectl blocks output" width="980">
</picture>

A window starts at the hour of its first call and ends five hours later. The next call
after that, or after a five-hour gap, starts a new one. All projects count toward it, as in a usage
limit, and `blocks` reads back as far as it needs (up to 35 days) to find where the current
chain of windows started.

## causes

The causes report gives each cause’s tokens, dollars, share and origins, and breaks down the top cause by project or origin. The [cause rules](methodology.md#how-causes-are-computed) assign each dollar once.

```sh
usagectl causes
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/causes-dark.svg">
  <img src="../assets/screens/causes-light.svg" alt="usagectl causes output" width="980">
</picture>

- `--by harness|model|project` splits each cause another way (default: origin).
Use `--by cause` in a period report or `compare` to see the same causes as separate rows.

## cache

The cache report shows hit rate, uncached input, and cache read and write tokens and dollars. It shows read tokens per write token and savings at the uncached input price after the write premium, which can be negative. Below the table it groups cache writes by [cause](methodology.md#how-causes-are-computed).

```sh
usagectl cache --period total --by harness
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/cache-dark.svg">
  <img src="../assets/screens/cache-light.svg" alt="usagectl cache output" width="980">
</picture>

- Use `--period day|week|month|session|total` to change the grouping from the default of `day`. `--weekly` is short for `--period week`. `--by harness|model|origin|project` adds rows. The token and dollar totals match `daily`.
- `--wide` adds the 5 min / 1 h write split, the read share of input $, the write premium, context tokens per call (average, p50, p90), rebuilds and busts. `--json` and `--csv` carry every metric.
- Providers that report only cached vs uncached input (OpenAI, Gemini and others) show `-` for cache writes and what depends on them, never a 0.

## compare

The compare report puts the last seven days alongside the seven before, grouped by cause by default. It shows the biggest change first and counts time between calls less than five minutes apart toward dollars per active hour.

```sh
usagectl compare
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/compare-dark.svg">
  <img src="../assets/screens/compare-light.svg" alt="usagectl compare output" width="980">
</picture>

- Use `--after DATE` to set the day you changed something and `--before DATE` to set the first day of the comparison window. Use `--days N` to set the length of both windows.
- `--by harness|model|origin|project` compares another breakdown, e.g. `usagectl compare --by origin`.

## prs

The PR report covers the last 30 days by default. **Build** covers every call on the PR’s branch. **Coord** covers the rest of the sessions that opened or linked it.

```sh
usagectl prs
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/prs-dark.svg">
  <img src="../assets/screens/prs-light.svg" alt="usagectl prs output" width="980">
</picture>

Use `--by origin`, `--by harness`, `--by model` or `--by project` to see where each PR’s calls came from.

Use `--limit N` to change the number of PRs from the default of 20, `--order asc` to show the cheapest first and `--project` to filter by repository.

### Cost per PR over time

For a trend over time, `--stats` gives one row per week (or
`--period month`): how many PRs, the median, average and p90 dollars per PR, their total,
and the share of all spend that week that went to a PR. The default is 12 weeks or 6 months, depending on the period.

```sh
usagectl prs --stats
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/prs-stats-dark.svg">
  <img src="../assets/screens/prs-stats-light.svg" alt="usagectl prs --stats output" width="980">
</picture>

- The full cost of a PR goes in the week it merged. usagectl uses the committer date of the local default branch’s merge commit ("Merge pull request #N") or squash commit (subject ending in "(#N)"). It locates the clone from the folders where calls ran, including worktrees, and matches it by its `origin` name.
- Without such a commit (the PR is still open, was rebase-merged, merged after the window, or there is no clone on this machine) the PR counts in the week of its last call on its branch. The footer says how many PRs did, and `--json` gives `merged_prs` and `fallback_prs` per row.
- PR share counts each call in the week it ran: of all $ spent that week, the part linked to a PR.
- `--by origin` adds a row per origin under each week. You can also filter by project or export CSV or JSON. JSON retains the build and coordination split.

> [!NOTE]
> Your local logs set the available history. Claude Code deletes transcripts after
> 30 days by default. Raise `cleanupPeriodDays` in `~/.claude/settings.json` to keep
> more weeks for `--stats`.

## statusline

The status line shows when the prompt cache expires and what the next message would cost to write the context again. The example shows two chats at three points in time.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/statusline-dark.svg">
  <img src="../assets/screens/statusline-light.svg" alt="usagectl statusline in Claude Code" width="769">
</picture>

- **ctx** is the last call's prompt plus its reply: what the next message sends again.
- **warm till** is a clock time (the last call plus its cache lifetime, 5 min or 1 h), so the line stays true while Claude Code is idle.
- **rewrites ≈$** is ctx times the cache-write price of that model and lifetime, from [`prices.json`](../usagectl/data/prices.json).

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

## otel

For agents that export OpenTelemetry, run the local OTLP receiver or import a Collector’s file export. The reports then include those token counts. The example adds Mistral Vibe to the demo data.

```sh
usagectl otel serve            # OTLP/HTTP on http://127.0.0.1:4318 (JSON or protobuf, gzip ok)
usagectl otel import otel.json # OTLP JSON from an OpenTelemetry Collector's file exporter
```

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/screens/otel-dark.svg">
  <img src="../assets/screens/otel-light.svg" alt="usagectl otel import, then usagectl daily" width="980">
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

## JSON and CSV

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

## Report flags

| Flag | Reports | |
|---|---|---|
| `--since DATE`, `--until DATE` | all | first and last day, `YYYY-MM-DD` or `YYYYMMDD` |
| `--days N` | all | the last N days, today included |
| `--tz ZONE` | all | time zone for days and hours, e.g. `Europe/Paris` (default: this machine's) |
| `--harness LIST`, `--project LIST` | all | only these harnesses or projects, comma separated |
| `--json`, `--csv` | all | versioned JSON or CSV instead of a table |
| `--dir PATH` | all | read the traces under PATH instead of your home folder |
| `--by DIM` | periods, `causes`, `cache`, `compare`, `prs` | split by `harness`, `model`, `origin`, `project` or `cause` (not `prs` or `cache`); one or two, e.g. `--by harness,model` |
| `--order asc\|desc` | periods, `cache`, `prs` | sort by date, or by cost for `session`, `prs` and `cache --period session` |
| `--compact` | periods, `causes`, `cache`, `compare`, `prs` | fewer columns and no bars, for narrow terminals |
| `--no-chart` | `daily` | no line chart of $ per day above the table (shown on a terminal, 3 days or more) |
| `--no-color` | all | no colours (also off with `NO_COLOR` set, or when the output is not a terminal) |
| `-v`, `--verbose` | all | show full data-quality diagnostics in the footer (files read, missing fields, notes) |
| `--no-cache` | all | bypass the local parse cache (also `USAGECTL_NO_CACHE=1`) |
| `--weekly` | `cache` | shorthand for `--period week` |
| `--all` | `session`, `cache` | show every session instead of the 20 most expensive (use `--period session` with `cache`) |
| `--after DATE`, `--before DATE` | `compare` | first day of each window |
| `--limit N` | `prs` | PRs to show (default 20) |
| `--stats` | `prs` | group PRs by week or month with `--period` |
| `--period P` | `prs`, `cache` | `prs --stats`: `week` or `month`; `cache`: `day`, `week`, `month`, `session` or `total` |
| `--wide` | `cache` | more columns: 5 min / 1 h writes, read share of input $, write premium, context per call, rebuilds, busts |

"Periods" are `daily`, `weekly`, `monthly`, `session` and `blocks`.

Run `usagectl --help` for the command list or pass `--help` after any command. `usagectl --version` prints the installed version.

For `otel serve`, use `--host` and `--port` to change the listener and `--dir` to store data in another home-like folder. `otel import` accepts one or more files, including gzip files, and also takes `--dir`. See [Persona options](persona.md#command-reference) for the Persona commands.
