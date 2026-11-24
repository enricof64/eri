## 485. `eri completion bash|zsh|fish` (2026-11-24, branch `feat/cli-completion`, stacked on §484)

Design §5 item 11. `eri completion SHELL` prints a **static** completion script (nothing is run when Tab is pressed) for **eri's own** commands, sub-commands
and flags only: `login logout update doctor sync about ask task note agenda profile brain completion`, their sub-commands (`sync pause`, `task add|list|done`,
`profile add|use|list|rm`, …), their flags and the closed values of a flag (`--color`, `--lang`, `--access`, `--when`, `brain personal on|off|status`), plus
eri's global flags (`--color --lang --no-anim --access --profile --ticket`). **Pi's flags are left out on purpose**: they change with the engine's version and are in
`eri --help`; a prompt typed after `eri` (`eri "fix the bug"`) is never completed, and a free value (`--server`, `--space`, a note's text) is left alone.
Install: `source <(eri completion bash)`, `source <(eri completion zsh)` (or save as `_eri` on the `$fpath`), `eri completion fish | source`. An unknown shell
is a usage error (exit 1).

**One table** (`cli/src/completion.ts`, commands, sub-commands, flags, values) generates the three scripts. `completion.test.ts` checks it against the argument
parser (every command, sub-command and flag of the table is accepted by `parseEriArgs`; every global flag too) and against `eri --help` (every command appears),
so a command or flag added to the CLI without a line in the table fails a test. Dynamic completion (profile names, task refs) is not offered: it would run eri
on Tab.

**Tests.** The bash script is syntax-checked with `bash -n` and **exercised**: a fake `COMP_WORDS` is completed for commands, sub-commands, flags, closed values,
`brain personal`, a non-command and a free value. **Not verified:** zsh and fish were not installed where this was built: their scripts are checked for structure
only (`#compdef`, `compdef`, the `__fish_use_subcommand` lines), not parsed or run by those shells.
