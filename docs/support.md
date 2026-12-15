# Install, troubleshoot and contribute

## Update or uninstall

The [README](../README.md#install) gives first-time installation commands. A persistent CLI install puts `usagectl` on your PATH, which lets Claude Code find it for the [status line](commands.md#statusline).

| Install method | Update | Uninstall |
|---|---|---|
| uv tool | `uv tool upgrade usagectl` | `uv tool uninstall usagectl` |
| pipx | `pipx upgrade usagectl` | `pipx uninstall usagectl` |
| pip | `pip install --upgrade usagectl` | `pip uninstall usagectl` |
| uvx | `uvx --refresh usagectl daily` | `uv cache clean usagectl` clears the cached copy. |
| Claude Code plugin | Follow the [plugin update steps](../README.md#claude-code-plugin). | Run `claude plugin uninstall usagectl@understudylabs`, followed by `claude plugin marketplace remove understudylabs`. |
| Standalone skill | Follow the [skill update steps](../README.md#skill-for-codex-and-other-agents). | `DISABLE_TELEMETRY=1 npx --yes skills remove usagectl --global --yes` |

You can also add the marketplace, install and manage the plugin in Claude Code through its `/plugin` menu. Plugin changes apply in the next session.

## Troubleshooting

### Read a snapshot or try the demo

Pass `--dir PATH` to any report to read a snapshot in the shape of a home directory. Keep the agent folders where they would normally be, for example `.claude`, `.codex` or `.local/share/opencode`. From a checkout you can make a synthetic snapshot and run a report on it.

```sh
python3 demo/make_demo.py --out /tmp/usagectl-demo
uv run usagectl causes --dir /tmp/usagectl-demo --until 2026-12-04
```

### Check missing usage or prices

Check the [paths and token classes](agents.md) for your agent, and use `-v` to see which files were read, missing fields and other data-quality notes. See [pricing](methodology.md#pricing) when the report lists a model as unpriced.

A heavy week of roughly 3,000 logs and 7 GB of Claude Code data took about ten seconds on one core with Python 3.9. Reports show progress on stderr after two seconds.

### Ask an agent for an explanation

The plugin and standalone skill can run the reports for you. You can also paste this prompt into an agent that has terminal access.

```text
Run usagectl causes --json. Give me the total, explain my top cause using its dollars and share, and name the origin and project that spent most on it. Then run usagectl compare --json and name the rows that changed most since last week.
```

## Contributing

Each source has an [adapter](../usagectl/harnesses/) that yields a shared `Call` record. When adding an adapter, cover it with a test and check it on real traces. The [project backlog](../TODOS.md) tracks remaining source checks, including validation on real traces and support for Cursor if its local logs report usage.

From a checkout, install the package, run the suite and rebuild the demo output.

```sh
pip install -e .
python3 -m unittest
python3 scripts/build_assets.py
```

Use `python3 scripts/build_assets.py --all` to rebuild the logo and GIF as well. Those steps use Docker with networking off after the images are built. The Docker definitions are in [assets/docker](../assets/docker). The demo generator writes the synthetic home directory, [the goldens](../demo/golden) hold the example output, and [the demo tests](../tests/test_demo.py) catch drift. The screenshots come from `scripts/term_svg.py`, the GIF from `demo/hero.tape`, and the logo from `scripts/make_logo.py`.

To compare a PR to main on your own traces, replace `PR_NUMBER` with its number.

```sh
scripts/qa PR_NUMBER
scripts/qa PR_NUMBER daily --by model
```

The suite compares the last seven full days. The second form runs one report, prints its output and diffs it against main. The script runs both builds with `uvx` and separate parse caches. It shows exit codes, runtimes, token and dollar totals and a pass, changed, new or fail summary. A branch or local checkout also works as the target. Use `--base pypi` to compare with the release and `--out DIR` to keep the results outside the repository. The script exits with status 1 when a report crashes in the target build.

The runtime stays compatible with Python 3.9. Rich provides the tables and colors, and Python versions before 3.11 use tomli to read TOML. The status line uses the standard library.
