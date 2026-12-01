// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Secret redaction for the session mirror (design 2026-11-16 §3.5). Runs on
 * the machine, BEFORE anything is queued or sent. Three layers:
 *
 *   1. a value set: environment values whose names look secret, the device
 *      token, and the values of `.env*` files in the working directory chain,
 *      matched raw and in their base64 / URL / JSON-escaped forms;
 *   2. patterns for well-known secret shapes;
 *   3. a path rule: the whole result of reading a secret-bearing file (`.env`,
 *      keys, credentials, git-ignored files, an ERI exclude list) is withheld.
 *
 * Heuristic by nature. It is a seatbelt, not a proof: a secret the model
 * rephrases, or an unnamed low-entropy one, can pass. The first-run notice
 * says so.
 */
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { basename, dirname, join, relative, resolve, sep } from "node:path";

const SECRET_NAME = /(TOKEN|SECRET|KEY|PASS|CREDENTIAL|AUTH|COOKIE|SESSION)/i;
/** Names that match the above but hold paths and ids, not secrets (masking them would wreck every transcript). */
const BENIGN_NAME = /^(PWD|OLDPWD|XDG_SESSION_.*|DESKTOP_SESSION|SESSION_MANAGER|DBUS_SESSION_BUS_ADDRESS|SSH_AUTH_SOCK|GPG_AGENT_INFO|KEYBOARD.*|.*KEYMAP.*|TERM_SESSION_ID|ITERM_SESSION_ID|WINDOWID|SHELL_SESSIONS_DISABLE)$/i;
const MIN_VALUE = 6;

/** A value that looks like a credential rather than a word: long enough and mixed (digits, case, symbols). */
function looksSecret(v: string): boolean {
  if (v.length < 8 || v.startsWith("/") || /^(true|false|null|none|localhost|production|development)$/i.test(v)) return false;
  const classes = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/].filter((rx) => rx.test(v)).length;
  return classes >= 2;
}

/** Well-known shapes. Mirrors the server's second check (`cli_sync.py`) and adds softer ones. */
const PATTERNS: [string, RegExp][] = [
  ["eri", /\b(?:sbmcp|sbpair)_[A-Za-z0-9_-]{8,}/g],
  ["eri", /\becs1\.[A-Za-z0-9_.-]{8,}/g],
  ["github", /\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})/g],
  ["apikey", /\bsk-[A-Za-z0-9_-]{20,}/g],
  ["aws", /\bAKIA[0-9A-Z]{16}\b/g],
  ["slack", /\bxox[abp]-[A-Za-z0-9-]{10,}/g],
  ["key", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g],
  ["jwt", /\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}/g],
  ["bearer", /\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{12,}/gi],
  ["userinfo", /(\b[a-z][a-z0-9+.-]*:\/\/)[^\s/:@]+:[^\s/@]+@/gi],
  ["pair", /\b([A-Za-z0-9_.-]*(?:pass(?:word)?|passwd|secret|token|api[_-]?key)[A-Za-z0-9_.-]*)\s*[=:]\s*["']?[^\s"',;]{6,}/gi],
];

const mark = (kind: string) => `[redacted:${kind}]`;

/** Files whose content must never be mirrored, by base name. */
const SECRET_FILE = [
  /^\.env(\..+)?$/i,
  /\.(pem|key|p12|pfx|jks|keystore|ppk)$/i,
  /^id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$/i,
  /^(\.netrc|\.npmrc|\.pypirc|\.pgpass|\.git-credentials|\.git-creds|credentials|credentials\.json|secrets?\.(json|ya?ml|toml)|auth\.json|eri-credentials\.json)$/i,
];
const TEMPLATE_FILE = /\.(example|sample|template|dist)$/i;

const READERS = /\b(cat|less|more|head|tail|bat|nl|tac|strings|xxd|od|grep|rg|awk|sed|source|\.)\b/;
const ENV_DUMPERS = /(^|[\s;&|(])(printenv|env|set|export\s+-p|declare\s+-x|compgen\s+-e)(\s|$|[;&|)])/;

function globToRegex(glob: string): RegExp {
  let g = glob.trim();
  const dirOnly = g.endsWith("/");
  if (dirOnly) g = g.slice(0, -1);
  const anchored = g.startsWith("/") || g.slice(0, -1).includes("/");
  if (g.startsWith("/")) g = g.slice(1);
  let re = "";
  for (let i = 0; i < g.length; i++) {
    const c = g[i];
    if (c === "*") {
      if (g[i + 1] === "*") {
        i++;
        if (g[i + 1] === "/") {
          i++;
          re += "(?:.*/)?";
        } else re += ".*";
      } else re += "[^/]*";
    } else if (c === "?") re += "[^/]";
    else re += c.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  }
  const prefix = anchored ? "^" : "^(?:.*/)?";
  return new RegExp(`${prefix}${re}${dirOnly ? "/.*" : "(?:/.*)?"}$`);
}

/** A documented SUBSET of .gitignore: globs, `**`, anchoring and directory patterns; negations are ignored (more is withheld, never less). */
export function ignoreMatchers(text: string): RegExp[] {
  const out: RegExp[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.replace(/\r$/, "").trim();
    if (!line || line.startsWith("#") || line.startsWith("!")) continue;
    try {
      out.push(globToRegex(line));
    } catch {
      // an odd pattern is skipped
    }
  }
  return out;
}

function readIfFile(path: string): string {
  try {
    return readFileSync(path, "utf8");
  } catch {
    return "";
  }
}

/** The directories from `cwd` up to the git root (or 6 levels), nearest first. */
function chain(cwd: string): string[] {
  const out: string[] = [];
  let d = resolve(cwd);
  for (let i = 0; i < 6; i++) {
    out.push(d);
    if (existsSync(join(d, ".git"))) break;
    const up = dirname(d);
    if (up === d) break;
    d = up;
  }
  return out;
}

export interface RedactorOptions {
  cwd: string;
  /** The process environment, snapshotted BEFORE `ERI_TOKEN` was removed. */
  env: NodeJS.ProcessEnv;
  /** Secrets known by name: the device token, `ERI_TOKEN`. */
  secrets?: readonly string[];
  /** Pi's agent dir (holds the token): everything under it is withheld. */
  agentDir?: string;
  home?: string;
}

export class Redactor {
  private values = new Set<string>();
  private ignores: { base: string; rx: RegExp[] }[] = [];
  readonly cwd: string;
  private agentDir: string;
  private home: string;
  /** How many replacements this redactor made (a count only, never a value). */
  hits = 0;

  constructor(o: RedactorOptions) {
    this.cwd = resolve(o.cwd);
    this.agentDir = o.agentDir ? resolve(o.agentDir) : "";
    this.home = o.home ?? o.env.HOME ?? "";
    for (const [k, v] of Object.entries(o.env)) if (v && SECRET_NAME.test(k) && !BENIGN_NAME.test(k) && !v.startsWith("/")) this.add(v);
    for (const s of o.secrets ?? []) this.add(s);
    for (const dir of chain(this.cwd)) {
      let names: string[] = [];
      try {
        names = readdirSync(dir).filter((n) => SECRET_FILE[0].test(n) && !TEMPLATE_FILE.test(n));
      } catch {
        // unreadable directory
      }
      for (const n of names)
        for (const [k, v] of parseEnvPairs(readIfFile(join(dir, n)))) {
          // a secret-named key: its value whatever it is; any other key: only a value that looks like a credential
          if ((SECRET_NAME.test(k) && !BENIGN_NAME.test(k) && !v.startsWith("/")) || looksSecret(v)) this.add(v);
          const pw = /^[a-z][a-z0-9+.-]*:\/\/[^\s/:@]+:([^\s/@]+)@/i.exec(v);
          if (pw) this.add(decodeURIComponent(pw[1]));
        }
      const gi = readIfFile(join(dir, ".gitignore"));
      const ex = readIfFile(join(dir, ".eri", "exclude"));
      if (gi || ex) this.ignores.push({ base: dir, rx: [...ignoreMatchers(gi), ...ignoreMatchers(ex)] });
    }
    const homeEx = this.home ? readIfFile(join(this.home, ".eri", "exclude")) : "";
    if (homeEx) this.ignores.push({ base: this.home, rx: ignoreMatchers(homeEx) });
  }

  private add(v: string): void {
    const s = v.trim();
    if (s.length < MIN_VALUE || s.length > 4096) return;
    for (const form of [s, Buffer.from(s).toString("base64"), encodeURIComponent(s), JSON.stringify(s).slice(1, -1)]) {
      if (form.length >= MIN_VALUE) this.values.add(form);
    }
  }

  /** Values to look for, longest first (a long secret before a shorter one inside it). */
  private ordered(): string[] {
    return [...this.values].sort((a, b) => b.length - a.length);
  }

  text(s: string): string {
    if (!s) return s;
    let out = s;
    for (const v of this.ordered()) {
      if (out.includes(v)) {
        out = out.split(v).join(mark("value"));
        this.hits++;
      }
    }
    for (const [kind, rx] of PATTERNS) {
      out = out.replace(rx, (m: string, g1?: string) => {
        this.hits++;
        if (kind === "bearer") return `${m.split(/\s+/)[0]} ${mark(kind)}`;
        if (kind === "userinfo") return `${g1}${mark(kind)}@`;
        if (kind === "pair") return `${m.split(/[=:]/)[0].trim()}=${mark(kind)}`;
        return mark(kind);
      });
    }
    return out;
  }

  /** The path with the home directory as `~` and every secret removed. */
  path(p: string): string {
    let out = p;
    if (this.home && (out === this.home || out.startsWith(this.home + sep))) out = `~${out.slice(this.home.length)}`;
    return this.text(out);
  }

  /** Why this file's content must be withheld, or null. */
  withheldPath(p: string): string | null {
    if (!p) return null;
    const abs = resolve(this.cwd, p);
    const base = basename(abs);
    if (this.agentDir && (abs === this.agentDir || abs.startsWith(this.agentDir + sep))) return "agent-dir";
    if (!TEMPLATE_FILE.test(base) && SECRET_FILE.some((rx) => rx.test(base))) return "secret-file";
    for (const { base: root, rx } of this.ignores) {
      const rel = relative(root, abs);
      if (!rel || rel.startsWith("..")) continue;
      if (rx.some((r) => r.test(rel))) return "ignored";
    }
    return null;
  }

  /** Why the result of a shell command must be withheld, or null: it names a withheld file and reads it, or dumps the environment. */
  withheldCommand(cmd: string): string | null {
    if (ENV_DUMPERS.test(cmd)) return "environment";
    if (!READERS.test(cmd)) return null;
    for (const tok of cmd.split(/[\s;&|<>()"'`]+/)) {
      if (tok && !tok.startsWith("-") && this.withheldPath(tok)) return "secret-file";
    }
    return null;
  }

  /** Deep copy of a JSON value with every string redacted. */
  json(v: unknown, depth = 0): unknown {
    if (typeof v === "string") return this.text(v);
    if (depth > 8 || v === null || typeof v !== "object") return v;
    if (Array.isArray(v)) return v.slice(0, 200).map((x) => this.json(x, depth + 1));
    const out: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(v as Record<string, unknown>).slice(0, 200)) out[this.text(k)] = this.json(x, depth + 1);
    return out;
  }
}

/** `KEY=value` pairs of a dotenv file: quotes stripped, comments ignored. */
export function parseEnvPairs(text: string): [string, string][] {
  const out: [string, string][] = [];
  for (const line of text.split("\n")) {
    const m = /^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.-]*)\s*=\s*(.*)$/.exec(line);
    if (!m) continue;
    let v = m[2].trim();
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) v = v.slice(1, -1);
    else v = v.replace(/\s+#.*$/, "");
    if (v.length >= MIN_VALUE) out.push([m[1], v]);
  }
  return out;
}

/** Values of a dotenv file. */
export const parseEnvFile = (text: string): string[] => parseEnvPairs(text).map(([, v]) => v);
