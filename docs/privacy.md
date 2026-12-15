# Privacy

- **Network.** Reports run offline, and tests verify that they run with networking blocked.
  The [OpenTelemetry receiver](commands.md#otel) listens on `127.0.0.1` by default
  and keeps usage data. Persona scores sessions locally. Publishing sends the approved
  result and `persona unpublish` contacts the sharing site to remove it. Social sharing
  opens a post editor for you to review.
- **Session data.** Reports read token counts, model names, timestamps, directories and
  branches. [Persona](persona.md) reads your typed messages, tool activity and session
  metadata when you run it. The skill displays the instrument and scores in chat.
- **Git.** The `prs --stats` report reads history from the default branch of local
  clones where calls ran. It keeps the PR number and date from merge and squash commits.
- **The local orchestration database is read-only.** Reports look up session IDs and chat names to attribute origins and keep only automation names (`<automation> run <N>`). Persona uses local dispatch and session IDs and timestamps to link delegated builds.
- **Other files.** Antigravity’s conversation summaries give the workspace folder,
  parent conversation and source. Copilot CLI’s `workspace.yaml` gives `client_name`.
  Grok Build’s `summary.json` gives the session ID, folder and current model.
  Kimi’s `config.json` and the `Model:` line in a Droid transcript give the model.
  usagectl opens SQLite databases read-only and selects usage columns.
- Output can name your projects, automations and branches. Check before you paste it somewhere public.
