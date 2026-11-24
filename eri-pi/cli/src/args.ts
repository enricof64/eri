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
}

export interface EriArgs {
  command: "run" | "version" | "about" | "login" | "logout" | "update" | "sync" | "doctor";
  /** `eri --version --verbose`, `eri about --license`. */
  verbose?: boolean;
  license?: boolean;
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
  if (rest[0] === "login" || rest[0] === "logout" || rest[0] === "update" || rest[0] === "sync" || rest[0] === "doctor" || rest[0] === "about") {
    out.command = rest.shift() as "login" | "logout" | "update" | "sync" | "doctor" | "about";
  }
  const login: LoginArgs = { tokenStdin: false, verify: true };
  for (let i = 0; i < rest.length; ) {
    const a = rest[i];
    if (a === "--") {
      out.piArgs.push(...rest.slice(i));
      break;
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
