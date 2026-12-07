---
description: Where did my coding-agent money go? Spend by cause and origin for the last 7 days, from usagectl.
argument-hint: "[days]"
disable-model-invocation: true
allowed-tools:
  - Bash(command -v usagectl)
  - Bash(command -v uvx)
  - Bash(usagectl causes *)
  - Bash(uvx --from git+https://github.com/understudylabs/usagectl@v0.1.0 usagectl *)
---

Answer "where did my money go?" with the usagectl CLI.

Days to cover: $ARGUMENTS (a whole number; 7 when empty). Find the CLI, one
check per command: if `command -v usagectl` prints a path, run
`usagectl causes --json --days <days>`; else if `command -v uvx` prints a path,
run `uvx --from git+https://github.com/understudylabs/usagectl@v0.1.0 usagectl causes --json --days <days>`;
else tell the user to install it with
`uv tool install git+https://github.com/understudylabs/usagectl@v0.1.0` and stop. Install nothing
yourself. Then answer in at most four lines:

1. The total in dollars and the harness that spent most.
2. The top cause, its dollars and its share of the total, in one plain sentence.
3. The origin (terminal, a bot, an automation, a subagent) that spent most on it,
   with the names the output gives.
4. The `usagectl compare` command that shows how it moves next week.

Report only; suggest no fix. Change no settings and post the output nowhere.
