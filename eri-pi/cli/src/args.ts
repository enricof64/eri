// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The few arguments `eri` handles itself; everything else goes to Pi as is.
 *
 *   eri --version | -v          eri, Pi and the licence credit (--verbose: the full credit, as `eri about`)
 *   eri about [--license]       what eri is built on, and the licence texts
 *   eri login [SERVER] [options]  log in to an ERI server (provider, pairing code or token)
 *   eri logout                  forget the token
 *   eri update [--check]        the latest eri of the ERI server
 *   eri [--color C] [--lang L] [Pi's options and messages]
 */
import type { DocsArgs } from "./docs-cmd.ts";
import "./commands.ts";
import { commandSpec, globalFlagSpecs, isCommandName } from "./registry.ts";
import type { ModelArgs } from "./model-cmd.ts";
import type { KeyArgs } from "./key-cmd.ts";
import type { BudgetArgs } from "./budget-cmd.ts";

export interface LoginArgs {
  /** The ERI server (brain-assist) URL: `eri login https://assist.example.com`. */
  server?: string;
  /** A pairing code, QR JSON or brain:// URI given on the command line (single use, 5 minutes). */
  pair?: string;
  /** A raw OpenAI-compatible endpoint instead of a server (M0, advanced). */
  baseUrl?: string;
  model?: string;
  tokenStdin: boolean;
  verify: boolean;
  /** `--provider ID`: sign in with that identity provider of the server (SPEC §94.6). */
  provider?: string;
  /** `--no-provider`: only the paste, never the provider. */
  noProvider?: boolean;
  /** `--local`: a model on this machine or network, no ERI server (`--base-url`, `--model` pick it). */
  local?: boolean;
}

export interface EriArgs {
  /** `run` (the default), `version`, or the name of a command registered in registry.ts. */
  command: "run" | "version" | (string & {});
  /** `eri model …` (SPEC §776): the sub-command words and its options. */
  modelArgs?: ModelArgs;
  /** `eri key set|rm|status` (SPEC §777). */
  keyArgs?: KeyArgs;
  /** `eri budget show|set` (SPEC §789.7). */
  budgetArgs?: BudgetArgs;
  /** `eri docs sync|status [--pack lite|full] [--url URL] [--prune]` (SPEC 781). */
  docsArgs?: DocsArgs;
  /** `eri profile add|use|list|rm NAME [--server URL] [--space ID] [--model M]`. */
  profileName?: string;
  profileServer?: string;
  profileModel?: string;
  /** `eri <command> --help` / `-h`: print that command's usage and exit 0. */
  help?: boolean;
  /** `--profile NAME` (SPEC §484): the profile this run uses. */
  profile?: string;
  /** `eri --version --verbose`, `eri about --license`. */
  verbose?: boolean;
  license?: boolean;
  /** `eri brain personal on|off|status [--yes]`: the value and the confirmation. */
  value?: string;
  yes?: boolean;
  /** `--ticket ID`: the work item this session is for (labels the mirrored session, steers the start recall). */
  ticket?: string;
  /** `eri ask|task|note|agenda …` (SPEC §483): the words after the sub-command, and their flags. */
  words?: string[];
  json?: boolean;
  personal?: boolean;
  space?: string;
  due?: string;
  when?: string;
  noteTitle?: string;
  all?: boolean;
  /** `eri sync SUB`: status, pause, resume, enable, disable, purge. */
  sub?: string;
  /** `eri sync … --here` (this folder) and `eri sync enable --ci`. */
  here?: boolean;
  ci?: boolean;
  /** `eri update --check`: only say whether there is a newer eri. */
  check?: boolean;
  /** `--color truecolor|256|none` (QuERI's colour level). */
  color?: string;
  /** `--lang it|en` (eri's own strings and the header). */
  lang?: string;
  /** `--no-anim`: QuERI stays still. */
  noAnim?: boolean;
  /** `--access ask|auto|plan|bypass`: the starting permission mode. */
  access?: "ask" | "auto" | "plan" | "bypass";
  /** What a command registered in registry.ts keeps for its own runner (new commands: no new field here). */
  ext?: Record<string, unknown>;
  /** `--output-format text|json|stream-json` for a headless run (output-format.ts). */
  outputFormat?: "text" | "json" | "stream-json";
  /** What Pi receives. */
  piArgs: string[];
  login?: LoginArgs;
  /** An argument eri owns but could not read. */
  error?: string;
}

const COLORS = ["truecolor", "256", "none"];

/** Reads `--name value` or `--name=value` at `argv[i]`; returns the value and how many items it used. */
function valueOf(argv: readonly string[], i: number, name: string): [string | undefined, number] | null {
  const a = argv[i];
  if (a === name) return [argv[i + 1], 2];
  if (a.startsWith(`${name}=`)) return [a.slice(name.length + 1), 1];
  return null;
}

export function parseEriArgs(argv: readonly string[]): EriArgs {
  const out: EriArgs = { command: "run", piArgs: [] };
  const rest = [...argv];
  if (isCommandName(rest[0])) out.command = rest.shift() as string;
  for (let i = 0; i < rest.length; ) {
    const a = rest[i];
    if (a === "--") {
      out.piArgs.push(...rest.slice(i));
      break;
    }
    if ((a === "--help" || a === "-h") && out.command !== "run") {
      out.help = true;
      i++;
      continue;
    }
    const color = valueOf(rest, i, "--color");
    if (color) {
      if (!color[0] || !COLORS.includes(color[0])) out.error ??= `--color ${COLORS.join("|")}`;
      else out.color = color[0];
      i += color[1];
      continue;
    }
    const access = valueOf(rest, i, "--access");
    if (access) {
      if (!["ask", "auto", "plan", "bypass"].includes(access[0] ?? "")) out.error ??= "--access ask|auto|plan|bypass";
      else out.access = access[0] as EriArgs["access"];
      i += access[1];
      continue;
    }
    const prof = valueOf(rest, i, "--profile");
    if (prof) {
      if (!prof[0] || !/^[a-z0-9][a-z0-9_-]{0,31}$/.test(prof[0])) out.error ??= "--profile NAME";
      else out.profile = prof[0];
      i += prof[1];
      continue;
    }
    const lang = valueOf(rest, i, "--lang");
    if (lang) {
      if (lang[0] !== "it" && lang[0] !== "en") out.error ??= "--lang it|en";
      else out.lang = lang[0];
      i += lang[1];
      continue;
    }
    const gflag = globalFlagSpecs().find((f) => a === f.name || a.startsWith(`${f.name}=`));
    if (gflag) {
      const v = valueOf(rest, i, gflag.name)!;
      if (out.command !== "run") out.error ??= a;
      else if (gflag.values && !gflag.values.includes(v[0] ?? "")) out.error ??= `${gflag.name} ${gflag.values.join("|")}`;
      else {
        const why = gflag.set(out, v[0]);
        if (why) out.error ??= why;
      }
      i += v[1];
      continue;
    }
    if (a === "--no-anim") {
      out.noAnim = true;
      i++;
      continue;
    }
    if (out.command === "run") {
      const tk = valueOf(rest, i, "--ticket");
      if (tk) {
        if (!tk[0] || !/^[A-Za-z0-9._#-]{1,64}$/.test(tk[0])) out.error ??= "--ticket ID";
        else out.ticket = tk[0];
        i += tk[1];
        continue;
      }
    }
    if (out.command === "run") {
      const sp = valueOf(rest, i, "--space");
      if (sp) {
        if (!sp[0] || !/^[A-Za-z0-9_:-]{1,80}$/.test(sp[0])) out.error ??= "--space ID";
        else out.space = sp[0];
        i += sp[1];
        continue;
      }
    }
    // a command's own arguments: its parser, registered by its module (registry.ts)
    const spec = commandSpec(out.command);
    if (spec?.parse) {
      i += spec.parse({ argv: rest, i, out, valueOf: (name) => valueOf(rest, i, name) });
      continue;
    }
    if (out.command === "run" && (a === "--version" || a === "-v")) out.command = "version";
    else out.piArgs.push(a);
    i++;
  }
  if (out.command === "version" && out.piArgs.includes("--verbose")) {
    out.verbose = true;
    out.piArgs = out.piArgs.filter((x) => x !== "--verbose");
  }
  commandSpec(out.command)?.finish?.(out);
  return out;
}

const RESUME_OR_MODEL_FLAGS = new Set([
  "--provider",
  "--model",
  "--models",
  "--api-key",
  "-c",
  "--continue",
  "-r",
  "--resume",
  "--session",
  "--fork",
]);

/**
 * True when `eri` may choose the starting model: the person did not pick one
 * (`--provider`, `--model`, `--models`) and is not resuming a session, whose
 * own model Pi restores.
 */
export function mayChooseModel(piArgs: readonly string[]): boolean {
  for (const a of piArgs) {
    if (a === "--") break;
    if (RESUME_OR_MODEL_FLAGS.has(a.split("=")[0])) return false;
  }
  return true;
}

/** Pi's own package/config subcommands and the flags that only print: they run no model, so they need no ERI login. */
const PI_UTILITY_COMMANDS = new Set(["install", "remove", "uninstall", "list", "config", "auth", "mcp"]);
const PI_UTILITY_FLAGS = new Set(["--list-models", "--export", "--help", "-h", "--version", "-v"]);
/** `eri mcp list`, `eri install …`: Pi's subcommand must stay the FIRST argument, so eri adds none of its own in front of it. */
export function isPiSubcommand(piArgs: readonly string[]): boolean {
  return piArgs.length > 0 && PI_UTILITY_COMMANDS.has(piArgs[0]);
}
export function isPiUtility(piArgs: readonly string[]): boolean {
  if (isPiSubcommand(piArgs)) return true;
  for (const a of piArgs) {
    if (a === "--") break;
    if (PI_UTILITY_FLAGS.has(a.split("=")[0])) return true;
  }
  return false;
}

/** Print, JSON or RPC mode: no terminal UI, so problems end the run with an exit code. */
export function isHeadless(piArgs: readonly string[], stdinIsTty: boolean, stdoutIsTty: boolean): boolean {
  for (let i = 0; i < piArgs.length; i++) {
    const a = piArgs[i];
    if (a === "--") break;
    if (a === "-p" || a === "--print") return true;
    if (a === "--mode" && piArgs[i + 1] !== "interactive" && piArgs[i + 1] !== undefined) return true;
    if (a.startsWith("--mode=") && a !== "--mode=interactive") return true;
  }
  return !stdinIsTty || !stdoutIsTty;
}
