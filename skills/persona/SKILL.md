---
name: persona
description: Find your coding instrument from local Claude Code and Codex sessions. Run only when asked.
disable-model-invocation: true
---

# Persona

Run only on the person's request. Substitute `claude` for `AGENT` in Claude
Code or `codex` in Codex. Both read both log sources. Do not inspect transcripts,
agent settings, the private SVG or saved JSON yourself.

Say exactly: **Okay, let's do it.** Then run `uvx usagectl@0.8.2 persona --agent AGENT` to score.

If `uvx` is missing, ask the person to install `uv`. If the sandbox blocks the
command, explain why and request tool approval. Do not ask for permission to
score after the person has already invoked Persona.

Only if the person asks what Persona reads, run the following and show its
notice. It neither reads logs nor scores them.

```sh
uvx usagectl@0.8.2 persona --agent AGENT notice
```

## Show the result

Show the completed progress lines. If there is no result, show the explanation
and stop. Show the report exactly as the CLI printed it, inside a code block,
character for character, including the final `persona … · report …` line.
Keep the `PNG:` path outside the code block. Never redraw, realign, translate,
or summarise the report. On the current scales the centre is the cutoff. The
dot compares the person's share with a fixed reference distribution. Show only
the real session shares printed by the report, never a numeric percentile.
Also show the HTML report or PNG card when the host can display it.

In Orca, check `ORCA_CHAT_SCRATCH_DIR` without printing its value. When set,
run the following (with `AGENT` substituted) to prepare the HTML report:

```sh
temp=$(mktemp "$ORCA_CHAT_SCRATCH_DIR/persona-XXXXXXXXXX") &&
  rm -f "$temp" &&
  uvx usagectl@0.8.2 persona --agent AGENT report --html "$temp.html" &&
  basename "$temp.html"
```

Show it by placing this line outside the code block, substituting the actual
bare file name (not a path):

::orca-visual{file="<file name>" title="Your instrument"}

For another host with a local HTML viewer, run `uvx usagectl@0.8.2 persona --agent AGENT report --html PATH`
with a fresh path for that viewer. Do not upload the HTML to a website.

If the chat cannot show HTML or the export fails, show the PNG from the printed
path as an inline image, or give that path if inline images are not supported.
Only open this PNG to display it. Do not substitute an instrument or make up scores.

Never ask for a publishing choice before the person has seen the result.

- **Orca and other chats that only show the final reply:** Put the progress,
  exact report, and card or HTML visual in your final reply. End it with
  **Want to publish it? Only the result is sent, never your sessions.**
  End the turn there. Do not call a question tool in that turn. On the person's
  next message, if they just say yes, ask **Publish your card?** with the
  choices below. If they already said anonymous, gave a name, or said no, skip
  that question and follow their choice.
- **Claude Code and Codex terminals where the result stays visible above a dialog:**
  Show the full result first, then ask **You're the {name} ({code}). Publish your card?**
  with the choices below. Replace `{name}` and `{code}` with the actual
  instrument and type. In the dialog include **Only the result is sent, never your sessions.**
  If unsure whether the result will stay visible, use the final-reply flow.

## Publish and share

Use the host's question tool with options whenever available: `AskUserQuestion`
in Claude Code or the user-input request tool in Codex. If no question tool is
available, ask the same questions and list the same options in plain text.
Wait for the person's choice at each step.

Offer **Publish anonymously**, **Publish with my name**, and **Don't publish**.
On **Don't publish**, stop. On **Publish anonymously**, omit the optional fields.
On **Publish with my name**, if they have not yet given a name, ask in the next message:
**What name should appear on your card? You can add a place, separated by a comma.**
Use only the name and optional place they gave, as literal argument values.
Do not guess them or use the machine's name, account, or location.

```sh
uvx usagectl@0.8.2 persona publish --from AGENT --preview
uvx usagectl@0.8.2 persona publish --from AGENT --name=NAME --location=PLACE --preview
```

Show the exact outgoing fields and the plain-language explanation under them.
Keep the `Preview receipt:` for the CLI; do not present it as a card field.
Ask exactly: **Publish exactly this?** Offer **Publish** and **Cancel**.
In a final-reply-only chat, put the preview and the question with its options
in the final reply as plain text so the preview is visible before they answer.
Only on **Publish** or an explicit yes to those fields, repeat the same
command with `--confirm RECEIPT` in place of `--preview`,
using the actual receipt. If fields change or the receipt expires, preview
again and ask again. For a rate limit, retry only when the person asks, with
the same receipt and fields while it is still valid. If the CLI cannot confirm
publication, do not publish again; show the printed `persona unpublish` command,
which holds no token.
Never open private publication receipts or read or send their deletion tokens.

Show the `Published card:` link and the removal command,
`uvx usagectl@0.8.2 persona unpublish ID`. The command holds no token: the CLI
reads the deletion token from the local receipt itself. Then ask exactly:
**Post it?** Offer **Post on X**, **Post on LinkedIn**, and **Skip**.
In a final-reply-only chat, put the link and options in the final reply so the
person can see the link before choosing.
Open the chosen editor directly with the actual publication ID. On **Skip**,
stop. Do not ask for a second confirmation or click Post.

```sh
uvx usagectl@0.8.2 persona post --from AGENT --to x --published=ID
uvx usagectl@0.8.2 persona post --from AGENT --to linkedin --published=ID
```

The person reviews the editor and clicks Post themselves. If the CLI reports a
successful PNG copy, tell the person to press Cmd+V to attach it in the
editor if necessary. Otherwise show any printed standard PNG path for manual
attachment. Do not claim the post or its preview is already visible.
