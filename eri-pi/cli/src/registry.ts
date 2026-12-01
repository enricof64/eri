// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The command registry (SPEC §791): every `eri` sub-command is ONE module that registers itself here with its name,
 * description, sub-commands and flags (for `eri completion`), its usage text (for `eri COMMAND --help`) and, if it takes
 * arguments, its own parser. `args.ts`, `completion.ts` and `subhelp.ts` read the registry and hold no per-command code,
 * so a new command adds a file (and one import line in `commands.ts`) instead of editing four shared files.
 *
 * What stays in `args.ts` is only what is common to all runs: `--color`, `--lang`, `--access`, `--profile`, `--no-anim`.
 */
import type { Lang } from "@enricof64/eri-pi";
import type { EriArgs } from "./args.ts";

export interface Flag {
  name: string;
  /** Takes a value: free text, or one of these words. */
  value?: true | readonly string[];
}

/** What a command's parser sees at `argv[i]` (the global flags were handled before). */
export interface ParseCtx {
  argv: readonly string[];
  i: number;
  out: EriArgs;
  /** `--name value` / `--name=value` at `argv[i]`: the value and the number of items used, or null. */
  valueOf: (name: string) => [string | undefined, number] | null;
}

export interface CommandSpec {
  name: string;
  /** Position in `eri completion` and in the golden of the surface; lower first. */
  order: number;
  desc: string;
  subs?: readonly string[];
  flags?: readonly Flag[];
  /** `eri NAME --help`, per language. */
  help: Record<Lang, string>;
  /** Reads `argv[i]`; returns the items it used. Every argument after the command's name comes here. */
  parse?: (c: ParseCtx) => number;
  /** Runs once after the last argument (defaults the command wants set even with no argument). */
  finish?: (out: EriArgs) => void;
}

const specs = new Map<string, CommandSpec>();

export function registerCommand(spec: CommandSpec): void {
  if (specs.has(spec.name)) throw new Error(`command ${spec.name} registered twice`);
  specs.set(spec.name, spec);
}

/** All commands in `order` (ties: name). */
export function commands(): CommandSpec[] {
  return [...specs.values()].sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
}

export const commandSpec = (name: string): CommandSpec | undefined => specs.get(name);
export const isCommandName = (name: string | undefined): boolean => !!name && specs.has(name);

/** A flag every run takes, owned by one module (like `--output-format`): the parser, `eri completion` and the help read it here. */
export interface GlobalFlagSpec {
  name: string;
  /** The words it accepts (completion and validation); a flag with no `values` takes any text. */
  values?: readonly string[];
  /** Stores the value in `out`; returns an error text (shown as «unknown argument») or null. */
  set: (out: EriArgs, value: string | undefined) => string | null;
}

const flagSpecs = new Map<string, GlobalFlagSpec>();
export function registerGlobalFlag(spec: GlobalFlagSpec): void {
  if (flagSpecs.has(spec.name)) throw new Error(`flag ${spec.name} registered twice`);
  flagSpecs.set(spec.name, spec);
}
export const globalFlagSpecs = (): GlobalFlagSpec[] => [...flagSpecs.values()];
