# QuERI: adding a command or a feature without touching the shared files

QuERI (`apps/eri-cli/`) has two registries (SPEC §791). Before them every new command edited `args.ts`, `run.ts`, `completion.ts`
and `subhelp.ts`, and every new feature added a line to `core/src/index.ts`, so parallel PRs conflicted on the same lines.

## A new `eri` command (CLI, `apps/eri-cli/cli/src`)

One module that calls `registerCommand` (`registry.ts`) with:

| Field | Used by |
|---|---|
| `name`, `order`, `desc` | `eri completion` (order = position in the scripts), the command word in `args.ts` |
| `subs`, `flags` | the three completion scripts; `completion.test.ts` checks them against the parser |
| `help: { it, en }` | `eri NAME --help` (`subhelp.ts`) |
| `parse(ctx)` | the arguments after the command word; returns the items it used (`ctx.valueOf("--flag")` reads `--flag v` / `--flag=v`) |
| `finish(out)` | defaults the command wants set even with no argument |

Then add ONE import line to `cli/src/commands.ts`, and a case in `run.ts` (`switch (a.command)`) to run it. `EriArgs.command`
accepts any registered name; command-specific results go in a field of `EriArgs` or, for a new command, in `ext`.
`args.ts` itself only knows what every run shares (`--color`, `--lang`, `--access`, `--profile`, `--no-anim`).

Non-regression: `cli/test/surface-golden.test.ts` snapshots what the parser makes of ~45 argv, the usage of every command
(it + en), `eri --help` and `eri COMMAND --help`, and the three completion scripts. A new command changes those snapshots on
purpose (`UPDATE_SNAPSHOTS=1`, review the diff); a refactor must not.

## A new extension feature (`apps/eri-cli/core/src`)

If it needs only `pi`, the language, the environment, the options and the agent directory, it is a module: a file that ends
with `registerModule({ name, phase, order, install })` (`registry.ts`), plus one import line in `core/src/modules.ts`.
`createEriExtension` runs the modules of each phase at one place and holds no line per feature. Today there is one phase,
`guards` (before the approvals: checkpoints 10, loop guard 20, hooks 30, tool-call repair 40). A feature that needs the shared
state of the extension (approvals, remote control, the brain) still lives in `index.ts`; add a phase only when a module truly
needs another place in the sequence.

## Rules

- A module never edits another module's file. If two modules need the same helper, it goes in its own file.
- Commands and modules register at import time and never twice (a duplicate name throws).
- Handlers of one event run in install order, so `order` is part of the behaviour: say why in a comment when it matters.
