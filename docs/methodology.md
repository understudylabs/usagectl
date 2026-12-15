# How usagectl counts and prices calls

## Pricing

Dollars are API-equivalent. usagectl multiplies logged tokens by the list prices in [`prices.json`](../usagectl/data/prices.json), and each report footer gives the price table’s date. On a subscription this tracks quota use. Run `/usage` in Claude Code to see the quota itself.

Calls to unknown models still count toward token totals. A row with only unpriced calls shows `n/a` for dollars, and the footer lists those models. Add a missing model to the price table. A name that stands for a model, such as a gateway alias like `claude-sonnet`, gets an `alias` entry. If the log only gives the alias, `-v` and the JSON `quality.priced_as` block identify the price assumption.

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

An origin says what started a session, as a tool and role. The rules live in
[`usagectl/data/orchestrators.json`](../usagectl/data/orchestrators.json) and apply in order. Exact matches and fallback rules for local orchestration are in the [origin detector](../usagectl/attribution.py).

1. When a local orchestration database is available, usagectl looks for a scheduled run by chat name, then checks the session’s working directory to distinguish the other roles.
2. `conductor` matches a working directory under `~/conductor/`.
3. `openhands/automation` matches `~/.openhands/agent-canvas/workspaces/automation-runs/`. Other directories under `~/.openhands/` match `openhands`.
4. Without the database, usagectl falls back to the launcher or working directory. When it sees those sessions but cannot read the database, the footer says it could not detect automation runs. The JSON diagnostics include the database status.
5. `workflow` and `subagent` match Claude Code traces under `subagents/workflows/` and `subagents/`.
6. `codex/exec` matches the originator `codex_exec`. `codex/app` matches `Codex Desktop` or `T3 Code`.
7. `copilot/vscode` matches Copilot CLI sessions whose `workspace.yaml` names the client `vscode-agent-host`.
8. Anything else is `terminal`. Gemini CLI, Amp and the sources from Droid through DeepSeek Harness rely on folder rules because they record no origin. Amp, Droid, Codebuff, Cline, Hermes, OpenClaw and Kimi also lack a recorded folder.

## Accuracy

Checkable claims, each covered by a test:

- **Each reply is counted once**, even when it is streamed over several lines or copied into a
  resumed or forked session: dedupe by message id, keeping the final record, timed at its
  first record (so a reply streamed across midnight lands on the day it started).
- **1-hour cache writes at their own price**, separate from 5-minute writes.
- **Long-context rate cards** (for example Haiku 5.5 above 100K prompt tokens) and fast mode.
- **Compressed logs are read** (Codex `.jsonl.zst`, DeepSeek Harness `.zstd`, Zed's threads)
  with Python 3.14's zstd module or the `zstd` command, else skipped and counted. A log whose
  last zstd frame is cut (still being written) keeps every complete frame before the cut.
- **Rows add up**: periods to the total, `--by` rows to their period, causes to the total.

On a real month of traces (35 days, Europe/Paris), `usagectl daily`, `weekly` and
`monthly` token counts match what each agent logs, to the token, per period and per
harness, for every token class, on Claude Code, Codex, opencode and pi; Claude Code
dollars match to the cent. Every harness is priced from the same list prices in
[`prices.json`](../usagectl/data/prices.json), never from a cost the agent stored, and a model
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
state is not inferred by subtraction ([agent notes](agents.md)); Copilot's optional OpenTelemetry export and every
recorded cost or credit (Copilot, Codebuff, Hermes, Grok, Cline, OpenClaw, Kilo) are not
read, since every harness is priced from the same list prices; Gemini 2.5 Pro is priced at
Google's list price ($1.25/$10 per 1M, more above 200K), and DeepSeek, Kimi, Qwen, GLM and
Grok models at OpenRouter's.
