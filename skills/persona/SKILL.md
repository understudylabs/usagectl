---
name: persona
description: Find your coding instrument from local Claude Code and Codex sessions after you consent. Run only when asked.
disable-model-invocation: true
---

# Persona

Run only on the person's request. Use `AGENT=claude` in Claude Code or
`AGENT=codex` in Codex (substitute the word in each command). Do not inspect
transcripts or agent settings yourself. Only the shareable `card.png` may be
opened to display it in chat, as described below. Never open or read the private
SVG or JSON files. Use only the scores printed by the CLI.

## Run Persona

The `uvx` commands need network access to download the pinned package and write
files in your home folder. In Codex, if the sandbox blocks a command, explain
what it needs and ask the person for approval to run it outside the sandbox.
Tool approval does not grant consent to read sessions.

Persona uses the same fixed rules on this laptop for both log sources.
It compares your on-device shares with reference-group cutoffs to choose the letters and strengths.
`--agent` selects the host and where the result is saved, not which logs to read.

1. Check `command -v uvx`. If missing, ask the person to install `uv`. Use the
   pinned version even when `usagectl` is already installed:

   ```sh
   uvx usagectl@0.6.1 persona --agent AGENT notice
   ```

   Show the whole notice and ask its consent question. Keep the one-time code.
   Stop and wait for the person to say yes in a new message.
2. Only after yes, substitute the actual consent code and run:

   ```sh
   uvx usagectl@0.6.1 persona --agent AGENT begin CODE
   ```

   Wait for the result. If the code expires or the CLI asks for a fresh notice,
   start again at `notice` and ask for consent again. Do not run `begin` twice
   with the same code. To show a saved result again or restore a missing PNG,
   run `uvx usagectl@0.6.1 persona --agent AGENT finish` without reading logs again.
3. Repeat the instrument line and the four score lines exactly as printed.
   Display the PNG inline as described below. “Controller: not enough to measure”
   is not a numerical score. If no card was made, show the CLI's reason and stop.
   Otherwise, continue with the optional publication and sharing steps below.

## Displaying the result

Whenever `begin` or `finish` prints a `PNG:` path, display that PNG inline in
the conversation. Use only the PNG path printed by the latest completed command;
the CLI regenerates it from the validated packaged standard card before advertising
it. Never open a guessed path or a previously saved PNG on your own. Expand `~/` to the person's home folder for image tools.
In Claude Code, use the **Read** tool on that PNG so the image is included in
the transcript. In Codex, use **view_image** on that PNG. In the final reply,
embed it as `![Your coding instrument](<absolute PNG path>)` so chat clients
that render local Markdown images show the card beside your reply. Publication
and sharing require separate consent below. If the PNG cannot be displayed,
say so and give its saved path; do not claim it rendered.

## Optional publication and sharing

After displaying a card, ask: **Publish your card and get a link to share? [y/N]**
Stop and wait. On yes, ask for a name (optional, Enter to skip) and a location
(optional, Enter to skip). In chat, accept “skip” for either field. Never infer
these from a profile, machine settings, sessions or another source. They are
public text, each at most 40 characters; no URLs or markup.

Preview the exact outgoing card fields, substituting only the optional values the
person supplied (omit their flags when skipped; quote shell arguments safely):

```sh
uvx usagectl@0.6.1 persona publish --from AGENT --name NAME --location LOCATION --preview
```

Show the complete preview and explain that it sends those fields to
`https://instruments.orchestra.ai` to create a card at a short address such as
`https://instruments.orchestra.ai/tavok`. It sends no sessions, excerpts or image. Blank name is Anonymous.
The locally computed `midturn` field is the share of multi-message sessions where you stepped in or typed during a response (null if none had multiple messages); it is stored to help set a future Controller cutoff and is never shown on the card.
Ask **OK to publish exactly these fields?** Stop and wait for a new
message. Keep the `Preview receipt:` printed by the CLI. Only on yes, repeat
that exact command with `--confirm RECEIPT` instead of `--preview`, using that
actual receipt. If the preview changed or expired, preview again and ask again. The CLI prints the public link and the removal command. Show both.
On HTTP 429, the CLI keeps that receipt and explains when to try again. Retry
only when the person asks, with the same fields and receipt while unexpired;
otherwise preview again and ask again. If publication still cannot be confirmed
after the CLI retries, do not publish again; use the printed `unpublish` command.
Keep the publication ID for sharing; never open its private deletion receipt,
print its delete token, or send that token yourself. The CLI manages the private
removal key and request ID separately from the previewed card fields.
The person can remove their most recent publication with
`uvx usagectl@0.6.1 persona unpublish`, or use the printed
`uvx usagectl@0.6.1 persona unpublish -- ID` command for a specific publication.
On no, or if publication fails/offline, keep the saved PNG and the fallback /c
link.

Then ask: **Share your card on X or LinkedIn? [x/l/skip]** Stop and wait.
On skip, stop the sharing flow. On x or l, explain that this opens an editor;
they click Post themselves. The link contains only the instrument, type,
source, scoring method and the raw shares behind the displayed strengths (Controller is null
when not measurable). A published page also contains the name and location they approved. Ask exactly:
**This shares only what's on your card. OK?** Stop and wait.
Only on yes, run the chosen command (`AGENT` is still claude or codex):

```sh
uvx usagectl@0.6.1 persona post --from AGENT --to x
uvx usagectl@0.6.1 persona post --from AGENT --to linkedin
```

If publication succeeded, add `--published=PUBLICATION_ID` to use its saved card link.
Otherwise the command uses the /c fallback. Repeat only the `Share link:` URL
printed by the CLI; never guess its source or query fields. The CLI opens the
default browser through the OS and never clicks Post.

**Make the card visible in the editor before saying it is ready.** An X intent
can contain the correct URL without showing its image. First verify the editor
opened with the printed text and link. If X leaves the new tab on Home, navigate
that same tab once to the exact `Post editor URL:` printed by the CLI, then
verify the composer. On macOS the X command
therefore copies the standard instrument PNG to the clipboard too. With an
available browser tool, focus the chosen editor's post-text field and press
Cmd+V only if the CLI reported a successful PNG copy and the browser shares
that clipboard, then wait until its image thumbnail appears. Otherwise give the
printed standard asset path for manual attachment; never paste a stale clipboard. Attach only the standard
card PNG; never the private SVG, scores file or a screenshot of personal data.
If no browser tool is available and a copy succeeded, tell the person to press
Cmd+V there and wait for confirmation. If no copy succeeded, give the printed
asset path for manual attachment instead. Do not claim the card is visible without observing it.

The LinkedIn command opens its composer with the post text and complete link
prefilled. Verify that the composer actually opened: LinkedIn can leave a new
tab on the feed on its first load. With a browser tool, navigate that same tab
to the exact `Post editor URL:` printed by the CLI once more after the page loads; this opens the
composer without asking the person to click “Start a post” or paste a link.
Wait for the card preview. If the composer still does not open, retry the
chosen command with `--linkedin-fallback`; that uses share-offsite and copies
the post text for pasting. Inspect only this editor. If a card preview still
does not appear, run:

```sh
uvx usagectl@0.6.1 persona copy-card --from AGENT
```

Only when copy-card reports a successful copy and the browser shares that
clipboard, paste the standard PNG into the same editor with Cmd+V and wait
for its thumbnail. Otherwise use the printed asset path for manual attachment;
never paste a stale clipboard. With no browser tool, guide the person through those steps and wait
for confirmation. They review the editor and click Post themselves. Never
click Post, Sign in, Send or any equivalent publishing control.

If offline or the person declines a share link, offer the standard PNG clipboard
option and wait for yes. Use `uvx --offline usagectl@0.6.1 persona copy-card --from AGENT`,
or give the local PNG path already printed if the offline package is unavailable.
Only suggest Cmd+V after a successful copy; otherwise give the printed standard
asset path for manual attachment. Open no browser and
make no network request in this offline path. Never read the saved PNG for
clipboard copying yourself: the CLI uses only the packaged standard asset.
