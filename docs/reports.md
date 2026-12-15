# Reports

See the [command guide](commands.md) for examples and terminal output. This page covers report flags and the JSON and CSV formats.

## JSON and CSV

Every report prints a versioned JSON document with `--json` (`"schema": "usagectl.daily/2"`):
exact token counts, dollars, calls, harnesses, models and a data-quality block. One row of
`usagectl daily --json --days 2` on the demo data:

```json
{
 "schema": "usagectl.daily/2",
 "window": {"from": "2026-12-03", "to": "2026-12-04", "tz": "UTC"},
 "unit": "api_equivalent_usd",
 "rows": [
  {
   "date": "2026-12-04",
   "input_tokens": 156934,
   "output_tokens": 452225,
   "reasoning_tokens": 153278,
   "cache_write_tokens": 3806626,
   "cache_write_1h_tokens": 3519518,
   "cache_read_tokens": 103941337,
   "total_tokens": 108357122,
   "usd": 57.436064,
   "calls": 980,
   "unpriced_calls": 0,
   "harnesses": ["claude_code", "codex", "pi"],
   "models": ["claude-opus-5-5", "claude-sonnet-5-5", "gpt-6.1-sol", "claude-haiku-5-5"]
  }
 ]
}
```

`--csv` prints one row per period (or per period and `--by` key), for a spreadsheet:

```sh
usagectl daily --csv --days 3 --by harness > usage.csv
```

## Report flags

| Flag | Reports | |
|---|---|---|
| `--since DATE`, `--until DATE` | all | first and last day, `YYYY-MM-DD` or `YYYYMMDD` |
| `--days N` | all | the last N days, today included |
| `--tz ZONE` | all | time zone for days and hours, e.g. `Europe/Paris` (default: this machine's) |
| `--harness LIST`, `--project LIST` | all | only these harnesses or projects, comma separated |
| `--json`, `--csv` | all | versioned JSON or CSV instead of a table |
| `--dir PATH` | all | read the traces under PATH instead of your home folder |
| `--by DIM` | periods, `causes`, `cache`, `compare`, `prs` | split by `harness`, `model`, `origin`, `project` or `cause` (not `prs` or `cache`); one or two, e.g. `--by harness,model` |
| `--order asc\|desc` | periods, `cache`, `prs` | sort by date, or by cost for `session`, `prs` and `cache --period session` |
| `--compact` | periods, `causes`, `cache`, `compare`, `prs` | fewer columns and no bars, for narrow terminals |
| `--no-chart` | `daily` | no line chart of $ per day above the table (shown on a terminal, 3 days or more) |
| `--no-color` | all | no colours (also off with `NO_COLOR` set, or when the output is not a terminal) |
| `-v`, `--verbose` | all | show full data-quality diagnostics in the footer (files read, missing fields, notes) |
| `--no-cache` | all | bypass the local parse cache (also `USAGECTL_NO_CACHE=1`) |
| `--weekly` | `cache` | shorthand for `--period week` |
| `--all` | `session`, `cache` | show every session instead of the 20 most expensive (use `--period session` with `cache`) |
| `--after DATE`, `--before DATE` | `compare` | first day of each window |
| `--limit N` | `prs` | PRs to show (default 20) |
| `--stats` | `prs` | group PRs by week or month with `--period` |
| `--period P` | `prs`, `cache` | `prs --stats`: `week` or `month`; `cache`: `day`, `week`, `month`, `session` or `total` |
| `--wide` | `cache` | more columns: 5 min / 1 h writes, read share of input $, write premium, context per call, rebuilds, busts |

"Periods" are `daily`, `weekly`, `monthly`, `session` and `blocks`.

Run `usagectl --help` for the command list or pass `--help` after any command. `usagectl --version` prints the installed version.

For `otel serve`, use `--host` and `--port` to change the listener and `--dir` to store data in another home-like folder. `otel import` accepts one or more files, including gzip files, and also takes `--dir`. See [Persona options](persona.md#command-reference) for the Persona commands.
