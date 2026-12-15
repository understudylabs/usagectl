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

usagectl turns local agent logs into reports that show what each pull request cost and how much you spent on cache rebuilds, context and output.

Run `uvx usagectl daily` to see your last seven days. Here are the first three rows from the demo data.

```text
┌────────────┬───────┬────────┬─────────┬─────────┬───────┬────────┬────────────┬──────────────────────────────────────┐
│ Date       │ Input │ Output │ Cache w │ Cache r │ Total │      $ │            │ Models                               │
├────────────┼───────┼────────┼─────────┼─────────┼───────┼────────┼────────────┼──────────────────────────────────────┤
│ 2026-11-28 │   695 │    21k │   1.24M │   1.88M │ 3.14M │  10.72 │ █▋         │ Opus 5.5                             │
├────────────┼───────┼────────┼─────────┼─────────┼───────┼────────┼────────────┼──────────────────────────────────────┤
│ 2026-11-29 │   970 │    26k │   1.29M │   2.00M │ 3.32M │  10.99 │ █▊         │ Opus 5.5, Sonnet 5.5                 │
├────────────┼───────┼────────┼─────────┼─────────┼───────┼────────┼────────────┼──────────────────────────────────────┤
│ 2026-11-30 │  140k │   513k │   4.56M │    110M │  115M │  64.11 │ ██████████ │ Opus 5.5, Sonnet 5.5, GPT-6.1 Sol, … │
```

## Install

### CLI

usagectl runs on macOS and Linux with Python 3.9 or later. Each of these installs the CLI from [PyPI](https://pypi.org/project/usagectl/). Use a virtual environment with pip.

```sh
uv tool install usagectl
pipx install usagectl
pip install usagectl
```

### Claude Code plugin

The plugin adds the usagectl skill and `/usagectl:causes [days]`. Run these commands in a shell, then start a new Claude Code session.

```sh
claude plugin marketplace add understudylabs/usagectl
claude plugin install usagectl@understudylabs
```

To update the plugin, refresh the marketplace first, then restart Claude Code after the update.

```sh
claude plugin marketplace update understudylabs
claude plugin update usagectl@understudylabs
```

### Skill for Codex and other agents

Install the [usagectl skill](https://github.com/understudylabs/usagectl/blob/main/skills/usagectl/SKILL.md) with the command below. Replace `codex` with your agent’s name, for example `claude-code` to use the skill on its own in Claude Code. The skill uses your installed CLI or falls back to `uvx`.

```sh
DISABLE_TELEMETRY=1 npx --yes skills add understudylabs/usagectl --skill usagectl --agent codex --global --yes
```

Installed skills do not update themselves. Run this command to update the skill.

```sh
DISABLE_TELEMETRY=1 npx --yes skills update usagectl --global --yes
```

## Quick start

```sh
usagectl daily                    # See tokens and cost by day.
usagectl weekly --by harness      # See each agent’s weekly usage.
usagectl causes                   # See what drove the spend.
usagectl cache --period total     # See prompt cache hit rate and savings.
usagectl prs                      # See the cost of each pull request.
usagectl compare                  # Compare the last seven days with the seven before.
```

Dollars come from API list prices and give you a way to track usage on a subscription. See [how pricing works](https://github.com/understudylabs/usagectl/blob/main/docs/methodology.md#pricing).

## Supported agents

Claude Code, Codex, opencode, pi, Gemini CLI, Antigravity, Amp, Copilot CLI, Droid, Codebuff, Cline, Hermes Agent, Goose, OpenClaw, Kilo Code, Kimi CLI, Qwen Code, Grok Build, ZCode, DeepSeek Harness, Roo Code, OpenHands and Zed. The [agent reference](https://github.com/understudylabs/usagectl/blob/main/docs/agents.md) lists log paths and includes agents that send usage through OpenTelemetry.

## Persona

Persona gives you one of 16 instruments based on how you build or explore, delegate, steer a session and work in short or long stretches. It scores your Claude Code and Codex sessions on your machine. The [Persona guide](https://github.com/understudylabs/usagectl/blob/main/docs/persona.md) covers the scores, the skill and sharing a card.

```sh
uvx usagectl persona
```

## Privacy

Reports and Persona scoring run locally. Sharing is opt-in. The [privacy guide](https://github.com/understudylabs/usagectl/blob/main/docs/privacy.md) explains what publication sends and what appears in chat when you use the Persona skill.

## Documentation

- [Reports, flags and output formats](https://github.com/understudylabs/usagectl/blob/main/docs/reports.md)
- [Agent log paths and supported token classes](https://github.com/understudylabs/usagectl/blob/main/docs/agents.md)
- [Persona scoring, results and sharing](https://github.com/understudylabs/usagectl/blob/main/docs/persona.md)
- [Pricing, causes and accuracy](https://github.com/understudylabs/usagectl/blob/main/docs/methodology.md)
- [Privacy and local data](https://github.com/understudylabs/usagectl/blob/main/docs/privacy.md)
- [Install, troubleshooting and contributing](https://github.com/understudylabs/usagectl/blob/main/docs/support.md)

## License

usagectl is available under the [MIT License](https://github.com/understudylabs/usagectl/blob/main/LICENSE).
