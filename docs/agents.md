# Agent log paths

usagectl reads 23 agents directly and accepts other sources through [OpenTelemetry](commands.md#otel). This table shows what each source records and the data used to check it.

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
| OpenTelemetry | `~/.usagectl/otel/usage-*.jsonl`, written by `usagectl otel` | as each harness states them (see [OpenTelemetry](commands.md#otel)) | real Claude Code and Codex exports matched their own logs exactly; synthetic for the rest |

You can move a data folder with an environment variable (`CLAUDE_CONFIG_DIR`,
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

## Agents without a direct adapter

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
| Junie (JetBrains) | `~/.junie/sessions/*/events.jsonl` | Other tools read token counts from `LlmResponseMetadataEvent.modelUsage`, but Junie is closed source and whether its input count includes cached tokens is not documented. Needs a real sample first ([TODOs](../TODOS.md)). |
| Auggie (Augment CLI) | `~/.augment/sessions/*.json` | Augment's changelog says session files record per-exchange model ids; other tools read a per-turn `token_usage` there, but Augment does not document its fields. Needs a real sample first ([TODOs](../TODOS.md)). |
| Mistral Vibe | `~/.vibe/logs/session` | Vibe 2 kept one total per session; Vibe 3 keeps per-call usage only in a recovery journal with no per-call time. Vibe emits OpenTelemetry GenAI spans, so it is read through [`usagectl otel`](commands.md#otel). |
