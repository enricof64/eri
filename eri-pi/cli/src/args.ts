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
import type { ModelArgs } from "./model-cmd.ts";
import type { KeyArgs } from "./key-cmd.ts";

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
  command: "run" | "version" | "about" | "login" | "logout" | "update" | "sync" | "remote" | "doctor" | "brain" | "ask" | "task" | "note" | "agenda" | "profile" | "completion" | "acp" | "model" | "key";
  /** `eri model …` (SPEC §776): the sub-command words and its options. */
  modelArgs?: ModelArgs;
  /** `eri key set|rm|status` (SPEC §777). */
  keyArgs?: KeyArgs;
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
  if (rest[0] === "login" || rest[0] === "logout" || rest[0] === "update" || rest[0] === "sync" || rest[0] === "remote" || rest[0] === "doctor" || rest[0] === "about" || rest[0] === "brain" || rest[0] === "ask" || rest[0] === "task" || rest[0] === "note" || rest[0] === "agenda" || rest[0] === "profile" || rest[0] === "completion" || rest[0] === "acp" || rest[0] === "model" || rest[0] === "key") {
    out.command = rest.shift() as "login" | "logout" | "update" | "sync" | "remote" | "doctor" | "about" | "brain" | "ask" | "task" | "note" | "agenda" | "profile" | "completion" | "acp" | "model" | "key";
  }
  const login: LoginArgs = { tokenStdin: false, verify: true };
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
    if (out.command === "ask" || out.command === "task" || out.command === "note" || out.command === "agenda") {
      out.words ??= [];
      if (a === "--json") out.json = true;
      else if (a === "--personal") out.personal = true;
      else if (a === "--yes" || a === "-y") out.yes = true;
      else if (a === "--all") out.all = true;
      else {
        const opt = (["--space", "--due", "--when", "--title"] as const)
          .map((name) => [name, valueOf(rest, i, name)] as const)
          .find(([, v]) => v !== null);
        if (opt) {
          const [name, [v, n]] = opt as [string, [string | undefined, number]];
          if (!v) out.error ??= `${name} VALUE`;
          else if (name === "--space") out.space = v;
          else if (name === "--due") out.due = v;
          else if (name === "--when") {
            if (["today", "overdue", "week"].includes(v)) out.when = v;
            else out.error ??= "--when today|overdue|week";
          } else out.noteTitle = v;
          i += n;
          continue;
        }
        if (a.startsWith("-") && a !== "-") out.error ??= a;
        else if ((out.command === "task" || out.command === "note") && !out.sub) out.sub = a;
        else out.words.push(a);
      }
      i++;
      continue;
    }
    if (out.command === "model") {
      const m = (out.modelArgs ??= { words: [] });
      const opt = (["--base-url", "--model", "--key-env", "--context", "--price-in", "--price-out"] as const)
        .map((name) => [name, valueOf(rest, i, name)] as const)
        .find(([, v]) => v !== null);
      if (opt) {
        const [name, [v, n]] = opt as [string, [string | undefined, number]];
        if (!v) out.error ??= `${name} VALUE`;
        else if (name === "--base-url") m.baseUrl = v;
        else if (name === "--model") m.model = v;
        else if (name === "--key-env") m.keyEnv = v;
        else if (name === "--context") m.context = v;
        else if (name === "--price-in") m.priceIn = v;
        else m.priceOut = v;
        i += n;
        continue;
      }
      if (a === "--no-tools") m.noTools = true;
      else if (a.startsWith("-")) out.error ??= a;
      else if (!m.sub) m.sub = a;
      else m.words.push(a);
      i++;
      continue;
    }
    if (out.command === "key") {
      const k = (out.keyArgs ??= {});
      if (a === "--stdin") k.stdin = true;
      else if (a.startsWith("-")) out.error ??= a;
      else if (!k.sub) k.sub = a;
      else if (!k.provider) k.provider = a;
      else out.error ??= "eri key takes the provider and nothing else: a key is never an argument";
      i++;
      continue;
    }
    if (out.command === "completion") {
      if (!a.startsWith("-") && !out.sub) out.sub = a;
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "profile") {
      const opt = (["--server", "--space", "--model"] as const)
        .map((name) => [name, valueOf(rest, i, name)] as const)
        .find(([, v]) => v !== null);
      if (opt) {
        const [name, [v, n]] = opt as [string, [string | undefined, number]];
        if (!v) out.error ??= `${name} VALUE`;
        else if (name === "--server") out.profileServer = v;
        else if (name === "--space") out.space = v;
        else out.profileModel = v;
        i += n;
        continue;
      }
      if (a === "--yes" || a === "-y") out.yes = true;
      else if (!a.startsWith("-") && !out.sub) out.sub = a;
      else if (!a.startsWith("-") && (out.sub === "set-trailers" || out.sub === "set-role")) (out.words ??= []).push(a);
      else if (!a.startsWith("-") && !out.profileName) out.profileName = a;
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "brain") {
      if (a === "--yes" || a === "-y") out.yes = true;
      else if (!a.startsWith("-") && !out.sub) out.sub = a;
      else if (!a.startsWith("-") && !out.value) out.value = a;
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "remote") {
      // no flags at all: enabling is a typed confirmation, never `--yes`
      if (!a.startsWith("-") && !out.sub) out.sub = a;
      else if (!a.startsWith("-") && out.sub === "pair" && !out.words) out.words = [a];
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "sync") {
      if (a === "--here") out.here = true;
      else if (a === "--ci") out.ci = true;
      else if (!a.startsWith("-") && !out.sub) out.sub = a;
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "about") {
      if (a === "--license" || a === "--licence") out.license = true;
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "doctor") {
      out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "update") {
      if (a === "--check") out.check = true;
      else out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "logout") {
      out.error ??= a;
      i++;
      continue;
    }
    if (out.command === "login") {
      const opt = (["--base-url", "--model", "--pair", "--provider"] as const)
        .map((name) => [name, valueOf(rest, i, name)] as const)
        .find(([, v]) => v !== null);
      if (opt) {
        const [name, [v, n]] = opt as [string, [string | undefined, number]];
        if (!v) out.error ??= `${name} VALUE`;
        else if (name === "--base-url") login.baseUrl = v;
        else if (name === "--model") login.model = v;
        else if (name === "--provider") login.provider = v;
        else login.pair = v;
        i += n;
        continue;
      }
      if (a === "--token-stdin") login.tokenStdin = true;
      else if (a === "--no-verify") login.verify = false;
      else if (a === "--no-provider") login.noProvider = true;
      else if (a === "--local") login.local = true;
      else if (!a.startsWith("-") && !login.server) login.server = a;
      else out.error ??= a;
      i++;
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
  if (out.command === "login") out.login = login;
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
