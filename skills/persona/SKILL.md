---
name: persona
description: Find your coding instrument from local Claude Code and Codex sessions. Run only when asked.
disable-model-invocation: true
---

# Persona

Run only on the person's request. Substitute `claude` for `AGENT` in Claude
Code or `codex` in Codex. Both read both log sources. Do not inspect transcripts,
agent settings, the private SVG or saved JSON yourself.

Say exactly: **Okay, let's do it.** Then run `uvx usagectl@0.7.0 persona --agent AGENT` to score.

If `uvx` is missing, ask the person to install `uv`. If the sandbox blocks the
command, explain why and request tool approval. Do not ask for permission to
score after the person has already invoked Persona.

Only if the person asks what Persona reads, run the following and show its
notice. It neither reads logs nor scores them.

```sh
uvx usagectl@0.7.0 persona --agent AGENT notice
```

## Show the result

Show the completed progress lines. If there is no result, show the explanation
and stop. In a chat that supports HTML reports, show the local HTML report.
In Orca, check `ORCA_CHAT_SCRATCH_DIR` without printing its value. When set,
run the following (with `AGENT` substituted):

```sh
temp=$(mktemp "$ORCA_CHAT_SCRATCH_DIR/persona-XXXXXXXXXX") &&
  rm -f "$temp" &&
  uvx usagectl@0.7.0 persona --agent AGENT report --html "$temp.html" &&
  basename "$temp.html"
```

Show it by placing this line outside the code block, substituting the actual
bare file name (not a path):

::orca-visual{file="<file name>" title="Your instrument"}

For another host with a local HTML viewer, run `uvx usagectl@0.7.0 persona --agent AGENT report --html PATH`
with a fresh path for that viewer. Do not upload the HTML to a website.

If the chat cannot show HTML or the export fails, show the full plain-text
report in a code block, excluding the `PNG:` line. Then show the PNG from the
printed path as an inline image, or give that path if inline images are not
supported. Only open this PNG to display it. Do not substitute an instrument
or make up scores.

## Publish and share

Use the host's question tool with options whenever available: `AskUserQuestion`
in Claude Code or the user-input request tool in Codex. If no question tool is
available, ask the same questions and list the same options in plain text.
Wait for the person's choice at each step.

Ask exactly: **Publish your card?** Include: **Only the result is sent, never your sessions.**
Offer **Publish anonymously**, **Publish with my name**, and **Don't publish**.
On **Don't publish**, stop. On **Publish anonymously**, omit the optional fields.
On **Publish with my name**, ask in the next message:
**What name should appear on your card? You can add a place, separated by a comma.**
Use only the name and optional place they gave, as literal argument values.
Do not guess them or use the machine's name, account, or location.

```sh
uvx usagectl@0.7.0 persona publish --from AGENT --preview
uvx usagectl@0.7.0 persona publish --from AGENT --name=NAME --location=PLACE --preview
```

Show the exact outgoing fields and the printed explanation of `midturn`.
Keep the `Preview receipt:` for the CLI; do not present it as a card field.
Ask exactly: **Publish exactly this?** Offer **Publish** and **Cancel**.
Only on **Publish**, repeat the same command with `--confirm RECEIPT` in place of `--preview`,
using the actual receipt. If fields change or the receipt expires, preview
again and ask again. For a rate limit, retry only when the person asks, with
the same receipt and fields while it is still valid. If the CLI cannot confirm
publication, do not publish again; show the printed removal instructions.
Never open private publication receipts or read or send their deletion tokens.

Show the `Published card:` link and the removal command. Then ask exactly:
**Post it?** Offer **Post on X**, **Post on LinkedIn**, and **Skip**.
Open the chosen editor directly with the actual publication ID. On **Skip**,
stop. Do not ask for a second confirmation or click Post.

```sh
uvx usagectl@0.7.0 persona post --from AGENT --to x --published=ID
uvx usagectl@0.7.0 persona post --from AGENT --to linkedin --published=ID
```

The person reviews the editor and clicks Post themselves. If the CLI reports a
successful PNG copy, tell the person to press Cmd+V to attach it in the
editor if necessary. Otherwise show any printed standard PNG path for manual
attachment. Do not claim the post or its preview is already visible.
For LinkedIn, say: **You can tag Orchestra in the LinkedIn editor if you like.**
