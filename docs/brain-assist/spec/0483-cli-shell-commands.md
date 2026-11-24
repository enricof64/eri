## 483. `eri ask`, `eri task`, `eri note` and `eri agenda`: the Brain from a shell (2026-11-24, branch `feat/cli-shell`, stacked on §482)

Design §5 item 7. No TUI, no new server code: the subcommands of the `eri` CLI call the routes the apps and ERI Chat already use, with the
login's token, so a terminal gets **no access the app does not have for the same person**.

| Command | Route | Notes |
|---|---|---|
| `eri ask "…" [--json]` | `POST /v1/assist` `{text}` | answer alone on stdout; with no words (or with a pipe) the stdin is the question / is appended to it; ≤ 8000 characters in all; each call is a new conversation, like any one-shot turn of the app |
| `eri task list [--when today\|overdue\|week] [--all]` | `GET /v1/app/tasks` | open tasks, due date first, 50 unless `--all`; the printed ref is the first 8 characters of the task's ref |
| `eri task add "title" [--due YYYY-MM-DD]` | `POST /v1/app/tasks` | |
| `eri task done REF` | `GET /v1/app/tasks` then `POST /v1/app/tasks/{ref}` `{done:true}` | REF is a unique prefix; an ambiguous one changes nothing |
| `eri note add "text" [--title T]` / stdin | `POST /v1/notes` | title defaults to the first line (≤ 80) |
| `eri note search WORDS` | `GET /v1/notes`, filtered on the client | title and text contain all the words; ≤ 10 |
| `eri agenda [today\|week]` | `GET /v1/app/calendar?from&to` | |

**Work by default (owner directive of 2026-11-24).** The space is the work space: `--space ID`, else `ERI_SPACE`, else `space` in `eri.json`, else
the only active work space `GET /v1/app/spaces` lists, sent as `X-Brain-Space` (the app's own selector, §50). No work space, or several without
a choice, is a usage error that names the way out: **there is no silent fallback to the personal space.** `--personal` addresses the personal
space (no header) and asks **once**: a `[s/N]` question on a terminal, `--yes` without one; the answer is kept as `personalConfirmed` in `eri.json`
(never in a CI run without `--yes`). The `eri brain personal` switch of §482 is about the *model's* tools and is independent: a person typing
`eri task list --personal` is the person asking.

**Output and exit codes.** Plain text on stdout; `--json` is one JSON document (`{space, text|tasks|task|notes|events…}`); problems go to stderr in
the person's language (Italian or English, as the rest of eri). No colour is ever printed, so `NO_COLOR` has nothing to turn off. Exit: **0** ok,
**1** usage, **2** nothing found (an empty list, an unknown ref, a missing task store), **3** server unreachable or failed, **4** not logged in or
the token refused, **5** the answer needs the app (a confirmation card or a question): the text is still printed, a note goes to stderr; device
actions asked by ERI are not run from a terminal and are said so. The token travels only in the `Authorization` header, redirects are refused,
and a timeout is 20 s (180 s for `ask`).

**Tests.** `eri-pi/cli/test/shell-cmd.test.ts` against a fake server that records the headers and bodies: parsing, the work space picked and sent,
`--personal` sending none and asking once, no fallback, `--space`/`ERI_SPACE`/`eri.json` and a bad id, stdin as question and as note, `--json`,
exit 5, every exit code, no colour and no token in the output, redirects refused. **Not verified:** a real server and a real task store; the
work space's task and note stores (they answer as the app's do for `X-Brain-Space`; the tests fake them); an interactive `[s/N]` prompt on a real
terminal.
