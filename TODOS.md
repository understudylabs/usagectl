# TODOS

Product work not in v0.1.

- **PyPI release (on hold)**: until usagectl is on PyPI, every install line points to
  GitHub (`uvx --from git+https://github.com/understudylabs/usagectl@v0.1.0 usagectl`,
  `uv tool install git+https://github.com/understudylabs/usagectl@v0.1.0`). Once it is published,
  switch them back to `uvx usagectl`, `uv tool install usagectl`, `pipx install usagectl`
  and `pip install usagectl` in README.md (then `python3 scripts/pypi_readme.py`),
  skills/usagectl/SKILL.md (steps and `allowed-tools`) and commands/causes.md
  (`allowed-tools`). `.github/workflows/release.yml` already publishes on a release.
- **Real traces for the new adapters**: Gemini CLI, Antigravity, Amp, Copilot CLI, Droid,
  Codebuff, Cline, Hermes Agent, Goose, OpenClaw, Kilo Code, Kimi CLI, Qwen Code, Grok
  Build, ZCode and DeepSeek Harness are checked against the reference tool on synthetic traces only.
  Snapshot the traces of someone who uses them and run `tests/oracle/make_expected.py`;
  `tests/test_oracle.py` then checks them.
- **Session-total sources**: Droid, Hermes Agent and Goose keep one usage row per session,
  Grok Build one per turn. Their cache writes get no cause; per-call rows would need a
  per-request log that carries model ids (Droid's JSONL transcript, Goose's messages) and
  a check that it adds up to the totals.
- **Junie and Auggie**: both appear to keep per-response token counts on disk
  (`~/.junie/sessions/*/events.jsonl` `LlmResponseMetadataEvent.modelUsage`;
  `~/.augment/sessions/*.json` per-turn `token_usage`), but both are closed source and do not
  document whether input includes cached tokens. Add an adapter once a real session (or
  vendor docs) settles the field meanings.
- **Roo Code and Kilo extension on real traces**: both adapters follow the extensions' source
  (Roo's `tokensIn` changed meaning in 3.29.5); check them on a real `ui_messages.json`.
- **Zed per request**: Zed keeps a running total per thread, so its cache writes get no cause.
  Per-request rows would need Zed to persist each request's usage.
- **Gemini CLI and Mistral Vibe over OTel**: built from their sources and docs; run each once
  against `usagectl otel serve` to confirm (Claude Code and Codex were run live).
- **`usagectl otel serve` as a service**: a launchd / systemd snippet so the receiver runs at
  login.
- **Cursor**: no adapter. Its local databases keep chats but no per-call token counts, and
  usage is counted and billed on Cursor's servers. Revisit if Cursor writes token counts locally. Importing Cursor's usage export
  (a CSV from its dashboard) would work offline, but it is a manual step per period.
- **Copilot CLI extras**: the opt-in OpenTelemetry file export (`~/.copilot/otel`) and
  Copilot's own credit totals are not read. Its OTLP exporter can point at `usagectl otel
  serve`, but its OTel session ids are not matched to its logs, so those calls are dropped
  whenever Copilot's own logs are on the machine. Sessions with neither usage records nor shutdowns (a
  process killed before it wrote one) have no tokens on disk at all.
- **Old-format sidechain lines**: older Claude Code versions wrote subagent lines into the
  main transcript; key their cache state per subagent. Needs a real example of the format
  first.
- **Repo from git config**: derive a session's repository from the clone's git remote
  instead of folder-layout rules, so `prs` matches clones in any folder.
