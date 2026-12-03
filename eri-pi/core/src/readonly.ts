// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Read-only shell commands: does this command only READ? (ADR 0004.)
 *
 * A port, line for line where it matters, of the SANDBOX flavour of
 * `code-runner/code_runner/readonly.py` (`classify(cmd)`), with the same
 * verdicts (`policy/readonly_golden.jsonl`, run by this package's tests AND
 * by code-runner's pytest, so the two cannot drift). The host flavour
 * (`host_exec` on the server: secrets denylist, docker, ss, ip, systemctl,
 * journalctl, hardened git) is NOT ported: the CLI never runs on that host.
 *
 * Deny by default. The command is tokenised with a small, strict model of
 * the POSIX shell grammar; anything outside it is "not read-only", which only
 * means "ask the person", never "refuse". A false "no" costs a tap; a false
 * "yes" runs something nobody approved, so every rule errs towards "no".
 * It does not run anything and has no dependency.
 *
 * Used by Plan mode (`applyMode`): a command classified read-only passes,
 * every other command still asks.
 */

class Unsafe extends Error {}
const unsafe = (why: string): never => {
  throw new Unsafe(why);
};

interface Word {
  text: string;
  glob: boolean;
  quoted: boolean;
}
interface Simple {
  words: Word[];
  op: string;
}

const OPS = ["&&", "||", "|&", ";;", "<<<", "<<", ">>", "&>>", "&>", ">&", "<&", "<>", ">|", "|", ";", "&", "<", ">", "(", ")", "\n"];
const ASSIGN_RX = /^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=/;
const DOLLAR_SAFE = new Set(" \t\n|&;<>)".split(""));

// Python's str.isdigit / isalpha (Unicode aware)
const isDigits = (s: string): boolean => s.length > 0 && /^[\p{Nd}\p{No}]+$/u.test(s);
const isAlpha = (s: string): boolean => s.length > 0 && /^\p{L}+$/u.test(s);

function checkDollar(cmd: string, i: number, inDq = false): void {
  const nxt = i + 1 < cmd.length ? cmd[i + 1] : "";
  if (nxt === "" || DOLLAR_SAFE.has(nxt) || (inDq && (nxt === '"' || nxt === "'"))) return;
  unsafe("shell expansion ($)");
}

function tokenize(cmd: string): Simple[] {
  // eslint-disable-next-line no-control-regex
  if (/[\x00-\x08\x0b-\x1f\x7f]/.test(cmd)) unsafe("control characters");
  const out: Simple[] = [{ words: [], op: "" }];
  let pending: string | null = null;
  let i = 0;
  const n = cmd.length;
  const finishWord = (w: Word): void => {
    const cur = out[out.length - 1];
    if (pending !== null) {
      const op = pending;
      pending = null;
      redirect(op, w);
      return;
    }
    cur.words.push(w);
  };
  while (i < n) {
    let c = cmd[i];
    if (c === " " || c === "\t") {
      i++;
      continue;
    }
    if (c === "\\" && cmd.slice(i, i + 2) === "\\\n") {
      i += 2;
      continue;
    }
    if (c === "#") {
      const j = cmd.indexOf("\n", i);
      i = j < 0 ? n : j;
      continue;
    }
    const op = OPS.find((o) => cmd.startsWith(o, i));
    if (op !== undefined) {
      if (["\n", ";", "&&", "||", "|", "|&"].includes(op)) {
        if (pending !== null) unsafe("redirection without a target");
        if (!out[out.length - 1].words.length) unsafe("empty command");
        out[out.length - 1].op = op === "\n" ? ";" : op;
        out.push({ words: [], op: "" });
        i += op.length;
        continue;
      }
      if (op === "(" || op === ")") unsafe("subshell or group");
      if (op === "&" || op === ";;") unsafe(op === "&" ? "background job" : "case syntax");
      if (op === "<<" || op === "<<<") unsafe("here-document");
      if (op === "<>") unsafe("read-write redirection");
      if ((op === "<" || op === ">") && cmd.startsWith("(", i + 1)) unsafe("process substitution");
      if (pending !== null) unsafe("redirection without a target");
      pending = op;
      i += op.length;
      continue;
    }
    // a word
    const buf: string[] = [];
    let glob = false;
    let quoted = false;
    while (i < n) {
      c = cmd[i];
      if (c === " " || c === "\t" || c === "\n" || OPS.some((o) => o !== "\n" && cmd.startsWith(o, i))) break;
      if (c === "'") {
        const j = cmd.indexOf("'", i + 1);
        if (j < 0) unsafe("unterminated quote");
        buf.push(cmd.slice(i + 1, j));
        quoted = true;
        i = j + 1;
        continue;
      }
      if (c === '"') {
        i++;
        quoted = true;
        for (;;) {
          if (i >= n) unsafe("unterminated quote");
          c = cmd[i];
          if (c === '"') {
            i++;
            break;
          }
          if (c === "`") unsafe("command substitution");
          if (c === "$") checkDollar(cmd, i, true);
          if (c === "\\" && i + 1 < n && '$`"\\\n'.includes(cmd[i + 1])) {
            if (cmd[i + 1] !== "\n") buf.push(cmd[i + 1]);
            i += 2;
            continue;
          }
          buf.push(c);
          i++;
        }
        continue;
      }
      if (c === "\\") {
        if (i + 1 >= n) unsafe("trailing backslash");
        if (cmd[i + 1] !== "\n") buf.push(cmd[i + 1]);
        quoted = true;
        i += 2;
        continue;
      }
      if (c === "`") unsafe("command substitution");
      if (c === "$") checkDollar(cmd, i);
      if (c === "{" || c === "}") unsafe("brace expansion or group");
      if (c === "*" || c === "?" || c === "[") glob = true;
      buf.push(c);
      i++;
    }
    const text = buf.join("");
    // an fd number right before a redirection operator (`2>`, `1>&2`)
    if (!quoted && isDigits(text) && i < n && (cmd[i] === "<" || cmd[i] === ">") && pending === null) continue;
    finishWord({ text, glob, quoted });
  }
  if (pending !== null) unsafe("redirection without a target");
  if (!out[out.length - 1].words.length) {
    if (out.length === 1) unsafe("empty command");
    if (["&&", "||", "|", "|&"].includes(out[out.length - 2].op)) unsafe("dangling operator");
    out.pop();
    out[out.length - 1].op = "";
  }
  return out;
}

function redirect(op: string, target: Word): void {
  const t = target.text;
  if (op === ">&" || op === "<&") {
    if (["0", "1", "2", "-"].includes(t) && !target.glob) {
      if (t === "-") unsafe("closing a file descriptor");
      return; // 2>&1, >&2
    }
    if (op === "<&") unsafe("input fd redirection");
    op = ">"; // `>& file` = `&> file`
  }
  if (op === "<") {
    if (target.glob) unsafe("glob in a redirection");
    // bash opens a TCP/UDP connection for these: a network operation, not a read of a file
    if (/^\/dev\/(?:tcp|udp)(?:\/|$)/.test(t)) unsafe("network redirection (/dev/tcp)");
    return; // a read
  }
  if (t !== "/dev/null" || target.glob) unsafe("redirection to a file");
}

// ── per-program validators ──────────────────────────────────────────────────

type Validator = (words: Word[]) => void;

function longHits(arg: string, forbidden: readonly string[]): boolean {
  if (!arg.startsWith("--") || arg === "--") return false;
  const name = arg.slice(2).split("=")[0];
  return !!name && forbidden.some((f) => f.startsWith(name));
}

function shortHits(arg: string, letters: string): boolean {
  if (!arg.startsWith("-") || arg.startsWith("--") || arg.length < 2) return false;
  const body = arg.slice(1);
  if (isDigits(body.replace(/^-+/, ""))) return false;
  return [...body].some((ch) => letters.includes(ch));
}

function positionals(args: string[], takesValue: readonly string[] = []): string[] {
  const out: string[] = [];
  let skip = false;
  let dashdash = false;
  for (const a of args) {
    if (skip) {
      skip = false;
      continue;
    }
    if (dashdash || !a.startsWith("-") || a === "-") {
      out.push(a);
      continue;
    }
    if (a === "--") {
      dashdash = true;
      continue;
    }
    if (takesValue.includes(a)) skip = true;
  }
  return out;
}

const plain: Validator = () => {};

const forbid =
  (short = "", long: readonly string[] = [], exact: readonly string[] = []): Validator =>
  (words) => {
    for (const w of words.slice(1)) {
      const a = w.text;
      if (exact.includes(a) || shortHits(a, short) || longHits(a, long)) unsafe(`${words[0].text} ${a}: writes, follows or runs something`);
    }
  };

const find: Validator = (words) => {
  const bad = ["-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"];
  for (const w of words.slice(1)) if (bad.includes(w.text)) unsafe(`find ${w.text}`);
};

const date: Validator = (words) => {
  let skip = false;
  for (const a of words.slice(1).map((w) => w.text)) {
    if (skip) {
      skip = false;
      continue;
    }
    if (a === "-s" || a === "--set" || shortHits(a, "s") || longHits(a, ["set"])) unsafe("date --set");
    if (a === "-d" || a === "-f" || a === "-r") {
      skip = true;
      continue;
    }
    if (!a.startsWith("-") && !a.startsWith("+")) unsafe("date with an operand (sets the clock)");
  }
};

const uniq: Validator = (words) => {
  if (positionals(words.slice(1).map((w) => w.text), ["-f", "-s", "-w"]).length > 1) unsafe("uniq INPUT OUTPUT writes a file");
};

const ps: Validator = (words) => {
  for (const w of words.slice(1)) {
    const a = w.text;
    if (!a.startsWith("-") && isAlpha(a) && a.includes("e")) unsafe("ps e: shows environments");
  }
};

const AWK_BAD = /system|getline|[|<>@]|\bclose\b|fflush|PROCINFO|ENVIRON/;

const awk: Validator = (words) => {
  const args = words.slice(1).map((w) => w.text);
  let i = 0;
  while (i < args.length) {
    const a = args[i];
    if (a === "--") {
      i++;
      break;
    }
    if (a === "-F" || a === "-v") {
      i += 2;
      continue;
    }
    if ((a.startsWith("-F") || a.startsWith("-v")) && a.length > 2) {
      i++;
      continue;
    }
    if (a.startsWith("-") && a !== "-") unsafe(`awk option ${a}`);
    break;
  }
  if (i >= args.length) unsafe("awk without a program");
  if (AWK_BAD.test(args[i])) unsafe("awk program runs commands or writes");
};

// sed: a small parser of the safe subset (GNU sed's own scan of `s` and addresses)
const SED_CMDS = new Set("pPdDnNgGhHxz=".split(""));
const SED_FLAGS = "gpiImM0123456789";

function sedDelim(s: string, i: number, d: string): number {
  const n = s.length;
  while (i < n) {
    const c = s[i];
    if (c === "\\") {
      i += 2;
      continue;
    }
    if (c === "\n") unsafe("newline inside a sed regex");
    if (c === d) return i + 1;
    i++;
  }
  return unsafe("unterminated sed regex");
}

const digitAt = (s: string, i: number): boolean => i < s.length && isDigits(s[i]);

function sedAddr(s: string, i: number): number {
  const n = s.length;
  if (digitAt(s, i)) {
    while (digitAt(s, i)) i++;
    if (i < n && s[i] === "~") {
      i++;
      while (digitAt(s, i)) i++;
    }
    return i;
  }
  if (i < n && s[i] === "$") return i + 1;
  if (i < n && s[i] === "/") i = sedDelim(s, i + 1, "/");
  else if (i + 1 < n && s[i] === "\\" && s[i + 1] !== "\n" && s[i + 1] !== "\\") i = sedDelim(s, i + 2, s[i + 1]);
  else return i;
  while (i < n && "IM".includes(s[i])) i++;
  return i;
}

export function sedScriptOk(s: string): void {
  let i = 0;
  const n = s.length;
  let depth = 0;
  const blanks = () => {
    while (i < n && (s[i] === " " || s[i] === "\t")) i++;
  };
  while (i < n) {
    let c = s[i];
    if (" \t\n;".includes(c)) {
      i++;
      continue;
    }
    if (c === "}") {
      depth--;
      if (depth < 0) unsafe("sed: unbalanced }");
      i++;
      continue;
    }
    let j = sedAddr(s, i);
    if (j !== i) {
      i = j;
      blanks();
      if (i < n && s[i] === ",") {
        i++;
        if (i < n && s[i] === "+") {
          i++;
          while (digitAt(s, i)) i++;
        } else {
          j = sedAddr(s, i);
          if (j === i) unsafe("sed: bad address range");
          i = j;
        }
      }
    }
    blanks();
    if (i < n && s[i] === "!") {
      i++;
      blanks();
    }
    if (i >= n) unsafe("sed: address without a command");
    c = s[i];
    if (c === "{") {
      depth++;
      i++;
      continue;
    }
    if (SED_CMDS.has(c)) {
      i++;
    } else if ("qQl".includes(c)) {
      i++;
      blanks();
      while (digitAt(s, i)) i++;
    } else if (c === "s" || c === "y") {
      if (i + 1 >= n || s[i + 1] === "\\" || s[i + 1] === "\n") unsafe("sed: bad delimiter");
      const d = s[i + 1];
      i = sedDelim(s, i + 2, d);
      i = sedDelim(s, i, d);
      if (c === "s") {
        while (i < n && !" \t\n;}".includes(s[i])) {
          if (!SED_FLAGS.includes(s[i])) unsafe(`sed: s flag ${JSON.stringify(s[i])}`);
          i++;
        }
      }
    } else {
      unsafe(`sed command ${c}`);
    }
    blanks();
    if (i < n && !";\n}".includes(s[i])) unsafe("sed: junk after a command");
  }
  if (depth) unsafe("sed: unbalanced {");
}

const sed: Validator = (words) => {
  const args = words.slice(1).map((w) => w.text);
  const scripts: string[] = [];
  let i = 0;
  let explicit = false;
  while (i < args.length) {
    const a = args[i];
    if (a === "--") {
      i++;
      break;
    }
    if (a === "-e" || a === "--expression") {
      if (i + 1 >= args.length) unsafe("sed -e without a script");
      scripts.push(args[i + 1]);
      explicit = true;
      i += 2;
      continue;
    }
    if (a.startsWith("--expression=")) {
      scripts.push(a.slice(a.indexOf("=") + 1));
      explicit = true;
      i++;
      continue;
    }
    if (a === "-l") {
      i += 2;
      continue;
    }
    if (a.startsWith("--")) {
      if (["--quiet", "--silent", "--regexp-extended", "--separate", "--unbuffered", "--null-data", "--posix", "--sandbox", "--debug", "--zero-terminated"].includes(a)) {
        i++;
        continue;
      }
      unsafe(`sed option ${a}`);
    }
    if (a.startsWith("-") && a !== "-") {
      if ([...a.slice(1)].some((ch) => !"nErsuz".includes(ch))) unsafe(`sed option ${a}`);
      i++;
      continue;
    }
    break;
  }
  if (!explicit) {
    if (i >= args.length) unsafe("sed without a script");
    scripts.push(args[i]);
  }
  for (const s of scripts) sedScriptOk(s);
};

const rg: Validator = (words) => {
  const badLong = ["pre", "pre-glob", "search-zip", "hostname-bin", "follow"];
  for (const w of words.slice(1)) if (longHits(w.text, badLong) || shortHits(w.text, "zL")) unsafe(`rg ${w.text}`);
};

const tail: Validator = (words) => {
  for (const w of words.slice(1)) if (shortHits(w.text, "fF") || longHits(w.text, ["follow", "retry"])) unsafe("tail -f never ends");
};

const JQ_OK = new Set(["-r", "-c", "-S", "-e", "-s", "-n", "-j", "-a", "-M", "-C", "--raw-output", "--compact-output", "--sort-keys", "--exit-status", "--slurp", "--null-input", "--join-output", "--ascii-output", "--monochrome-output", "--color-output", "--tab", "--raw-input", "-R"]);

const JQ_ENV = /\benv\b|\$ENV\b|\binput_filename\b/;

const jq: Validator = (words) => {
  const args = words.slice(1).map((w) => w.text);
  let i = 0;
  let program = false;
  while (i < args.length) {
    const a = args[i];
    if (a === "--arg" || a === "--argjson") {
      i += 3;
      continue;
    }
    if (a === "--indent") {
      i += 2;
      continue;
    }
    if (a.startsWith("-") && a !== "-" && !JQ_OK.has(a)) {
      if (!(a[0] === "-" && a.slice(1, 2) !== "-" && [...a.slice(1)].every((ch) => JQ_OK.has(`-${ch}`)))) unsafe(`jq option ${a}`);
    }
    // the first operand is the program: `env` / `$ENV` hand the process environment (API keys) to the transcript
    if (!program && (!a.startsWith("-") || a === "-")) {
      program = true;
      if (JQ_ENV.test(a)) unsafe("jq program reads the environment");
    }
    i++;
  }
};

const GIT_READ = new Set(["status", "diff", "log", "show", "ls-files", "grep", "blame", "rev-parse", "describe", "shortlog", "ls-tree", "cat-file", "branch", "tag", "remote"]);

const git: Validator = (words) => {
  const args = words.slice(1).map((w) => w.text);
  for (const a of args) {
    // -O / --open-files-in-pager (`git grep -O<cmd>`) runs a program
    if (a === "-c" || longHits(a, ["output", "ext-diff", "exec-path", "config-env", "upload-pack", "receive-pack", "exec", "open-files-in-pager"]) || a.startsWith("-c") || a.startsWith("-O")) unsafe(`git ${a}`);
  }
  const sub = args.find((a) => !a.startsWith("-")) ?? "";
  if (!GIT_READ.has(sub)) unsafe(`git ${sub || "(no subcommand)"}`);
  const rest = args.slice(args.indexOf(sub) + 1);
  if (["branch", "tag", "remote"].includes(sub) && rest.some((a) => !a.startsWith("-")) && !(sub === "remote" && ["-v", "show", "get-url"].includes(rest[0] ?? "\0"))) {
    unsafe(`git ${sub} creates something`);
  }
  if (sub === "remote" && rest[0] === "show") unsafe("git remote show contacts the remote");
  if (["branch", "tag"].includes(sub) && rest.some((a) => ["-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "-f", "--force", "--set-upstream-to", "-u", "--edit-description"].includes(a))) {
    unsafe(`git ${sub} changes something`);
  }
};

const OPENSPEC_READ = new Set(["list", "show", "status", "instructions", "validate", "context", "schemas", "templates", "spec", "--version", "-V", "version", "--help", "help"]);

const openspec: Validator = (words) => {
  const args = words.slice(1).map((w) => w.text);
  const sub = args.find((a) => !a.startsWith("--") || a === "--version" || a === "--help") ?? "";
  if (!OPENSPEC_READ.has(sub)) unsafe(`openspec ${sub}`);
  if (sub === "spec" && !(args.length > 1 && ["show", "list", "validate"].includes(args[1]))) unsafe("openspec spec");
};

interface Prog {
  check: Validator;
  globOk: boolean;
}
const P = (check: Validator = plain, globOk = false): Prog => ({ check, globOk });

const PROGRAMS: Record<string, Prog> = {
  ls: P(plain, true), stat: P(plain, true), file: P(forbid("C", ["compile"])), find: P(find), du: P(plain, true), df: P(plain, true), wc: P(plain, true),
  pwd: P(), uptime: P(), which: P(plain, true), whoami: P(), id: P(), uname: P(), free: P(), true: P(),
  date: P(date), ps: P(ps), echo: P(plain, true), printf: P(plain, true), basename: P(plain, true), dirname: P(plain, true),
  realpath: P(plain, true), readlink: P(plain, true), cd: P(),
  cat: P(plain, true), head: P(plain, true), tail: P(tail), grep: P(plain, true), egrep: P(plain, true), fgrep: P(plain, true), rg: P(rg),
  sort: P(forbid("oT", ["output", "compress-program", "temporary-directory", "random-source"])), uniq: P(uniq),
  cut: P(), tr: P(), nl: P(), column: P(), awk: P(awk), gawk: P(awk), mawk: P(awk), sed: P(sed), jq: P(jq),
  git: P(git), openspec: P(openspec),
  fd: P(forbid("xX", ["exec", "exec-batch"])), fdfind: P(forbid("xX", ["exec", "exec-batch"])), tree: P(forbid("o", ["fromfile"])), diff: P(),
};

function checkSimple(sc: Simple): void {
  if (!sc.words.length) unsafe("empty command");
  const first = sc.words[0];
  if (ASSIGN_RX.test(first.text) && !first.quoted) unsafe("variable assignment");
  const name = first.text;
  if (first.glob || name.includes("/") || !name) unsafe("program given by path or pattern");
  const prog = Object.prototype.hasOwnProperty.call(PROGRAMS, name) ? PROGRAMS[name] : undefined;
  if (!prog) unsafe(`${name}: not a known read-only program`);
  for (const w of sc.words.slice(1)) {
    if (w.glob && !prog!.globOk) unsafe(`${name}: unquoted glob`);
    if (w.text.startsWith("~") && !(w.text === "~" || w.text.startsWith("~/"))) unsafe("~user expansion");
  }
  prog!.check(sc.words);
}

export interface Verdict {
  readonly: boolean;
  /** Why not (logs, tests). */
  reason: string;
}

/** Is `cmd` read-only? Deny by default. */
export function classify(cmd: string): Verdict {
  cmd = cmd ?? "";
  if (!cmd.trim()) return { readonly: false, reason: "empty command" };
  if ([...cmd].length > 4000) return { readonly: false, reason: "command too long" };
  try {
    for (const sc of tokenize(cmd)) checkSimple(sc);
  } catch (e) {
    if (e instanceof Unsafe) return { readonly: false, reason: e.message };
    throw e;
  }
  return { readonly: true, reason: "" };
}

export const readonlyCommand = (cmd: string): boolean => classify(cmd).readonly;
