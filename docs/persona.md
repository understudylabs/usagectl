# Persona

Persona assigns one of 16 instruments using the way you work in Claude Code and Codex. It scores typed sessions from the last 90 days and needs at least 20 to make a card. The terminal and both skills use the same local rules, so the same sessions produce the same scores.

## Run Persona

In Claude Code, install the [plugin](../README.md#claude-code-plugin) and run `/usagectl:persona` in a new session. In Codex, install the Persona skill, then pick `persona` in `/skills` or type `$persona`.

```sh
DISABLE_TELEMETRY=1 npx --yes skills add understudylabs/usagectl --skill persona --agent codex --global --yes
```

To run Persona in a terminal, use `uvx usagectl persona`. Run `uvx usagectl persona notice` to see which data it reads before opening any sessions. Persona reads your typed messages, tool activity and session metadata, and scores them locally. In the skill, your agent’s provider can see the instrument and scores displayed in chat. See [Privacy](privacy.md).

## Read your result

The terminal gives you a text report with an instrument drawing, four scales, counts and cutoffs. The skill shows an HTML report where the host supports it, or the text report and card image. To save the HTML report yourself, run:

```sh
uvx usagectl persona report --html my-instrument.html
```

Each scale names your side, shows the share of sessions and the cutoff, and explains what it measures. The current method, `instrument-local-v4`, uses these cutoffs.

| Scale | Cutoff |
|---|---:|
| Builder | 25% |
| Delegator | 25% |
| Controller | 10% |
| Marathoner | 55% |

The raw Builder share counts typed sessions with recorded tool calls that led to code, interface, infrastructure or data changes or commits. It includes delegated changes when the logs or local orchestration records identify the launch or parent session. Documentation edits are excluded. Persona leaves sessions without tool records out of the Explorer count and needs some recorded tool calls to assign an instrument.

The method rounds shares to the nearest whole percent and places a share at or above the cutoff on the right. The cutoff sits in the middle of the bar. The dot shows your position in a fixed reference distribution centered on that cutoff, with the spread observed across nine public reference participants. The printed percentage is your session share. Builder and Controller cutoffs come from judgment, and the other two are reference-group medians.

Controller is unmeasurable when you have no multi-message sessions, so it has no dot or percentage. Saved results retain their counts and cutoffs. Older v3 results keep their linear scales. Run Persona again for the current method.

Persona saves scores and cards in `~/.usagectl-persona/`. Its private `session-summaries.cache` is keyed by log file path and contains session IDs, counts, categories, timestamps and short digests. Delete the file to clear it. The cache keeps no message text.

## Share a card

Share `card.png` to show just your instrument and four letters. Keep `card.svg` private if you want to keep the detailed scales and cutoffs private. Use `--card-theme white` with `persona`, `finish`, `report`, `copy-card` or `post` for the white version. The default is blue.

You can also publish to [the instruments site](https://instruments.orchestra.ai). Publishing shows the exact fields and asks for confirmation, then returns a short URL. It sends the instrument, type, source, scoring method and scores, plus a name and location if you provide them. It sends no email address, sessions, excerpts or images. Public scores use whole percentages in Builder, Delegator, Controller, Marathoner order, with an unmeasurable Controller stored as null. The site stores the share of multi-message sessions where you typed during a response as `midturn` for future cutoff work and leaves it off the card.

Review your saved scores with `uvx usagectl persona share` and preview the outgoing fields with `uvx usagectl persona publish --preview`. To delete a publication, run `uvx usagectl persona unpublish`. Persona saves a private deletion receipt before publishing so deletion is possible even if publication could not be confirmed.

Use `uvx usagectl persona post --to x` to open a post editor with a fallback link if you have no public card. On macOS, the X flow also copies the PNG to the clipboard. Paste it with Cmd+V and check the image before posting. LinkedIn can also use the clipboard fallback. You decide whether to post.

## Command reference

| Command | Options |
|---|---|
| `persona` | `--agent {claude,codex}` identifies the host. Both log sources are read. `--card-theme {blue,white}` sets the card style. |
| `persona notice` | Shows what Persona reads before opening sessions. |
| `persona finish` | Shows a saved result and takes `--card-theme`. |
| `persona report` | Requires `--html PATH` and takes `--card-theme`. |
| `persona share` | Takes `--from {local,claude,codex}` to choose the saved result. |
| `persona post` | Takes `--from`, `--card-theme`, `--image-only`, `--published CODE`, and `--linkedin-fallback`. Requires `--to {x,linkedin}`. |
| `persona copy-card` | Copies the PNG on macOS or prints its path. Takes `--from` and `--card-theme`. |
| `persona publish` | Takes `--from`, `--name`, `--location`, `--preview` and `--confirm RECEIPT`. |
| `persona unpublish` | Optionally takes a publication ID to pick a receipt. |

For a future scoring method, maintainers can run `python3 -m scripts.update_persona_population SHARES.csv`. The fitted mean is the cutoff in logit space, so changing it moves the letter cutoff. The spread is `sqrt(E[sigma^2])`, the square root of the posterior expected variance.
