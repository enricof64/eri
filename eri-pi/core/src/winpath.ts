// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Windows paths for the permission layer (SPEC §638).
 *
 * `Policy` (policy.ts) reasons about posix paths only, and its rules are shared
 * with the runner, so it is left alone: this layer sits above it and turns
 * what the person's machine spells (`C:\proj`, `c:/proj`, `\\?\C:\proj`,
 * `\\server\share`, `%USERPROFILE%\…`, `~\…`, mixed slashes) into ONE canonical
 * posix-like form before `Policy` sees it:
 *
 *   C:\Users\Ann\Proj\src\a.ts  →  /c/users/ann/proj/src/a.ts
 *   \\srv\share\x               →  /unc/srv/share/x
 *
 * Everything is lower-cased (NTFS and macOS volumes are case-insensitive, so
 * `C:\PROJ` and `c:\proj` are the same place). The tools still receive the
 * original path: only the decision uses the canonical one.
 *
 * Limits, on purpose: symlinks and junctions are not resolved in this form
 * (`resolveLinks: false`), and a bash command is only searched for the agent
 * directory's spellings (the token), not parsed for paths.
 *
 * Pure functions with an injectable platform and environment, so Linux CI runs
 * them; it has NOT been run on a real Windows machine.
 */
import { homedir, tmpdir } from "node:os";
import { Policy, normpath, type Decision, type PolicyConfig } from "./policy.ts";

export interface WinOptions {
  platform?: NodeJS.Platform;
  env?: Record<string, string | undefined>;
  /** The home directory, as the platform spells it. */
  home?: string;
  tmp?: string;
}

const DRIVE_RX = /^[A-Za-z]:(?:[\\/]|$)/;
const DRIVE_REL_RX = /^[A-Za-z]:(?![\\/])/;

/** A drive-letter, `\\?\` or UNC path. */
export function looksWindows(p: string): boolean {
  return DRIVE_RX.test(p) || DRIVE_REL_RX.test(p) || /^(?:\\\\|\/\/)[^\\/]/.test(p);
}

function envOf(o: WinOptions): Record<string, string | undefined> {
  return o.env ?? (process.env as Record<string, string | undefined>);
}

function homeOf(o: WinOptions): string {
  return o.home ?? envOf(o).USERPROFILE ?? envOf(o).HOME ?? homedir();
}

/** `~`, `%VAR%`, `$env:VAR`, `$VAR`, `${VAR}` at the start of a path or anywhere inside it. */
function expandVars(p: string, o: WinOptions): string {
  const env = envOf(o);
  const find = (name: string): string | undefined => {
    const u = name.toUpperCase();
    if (u === "HOME" || u === "USERPROFILE") return homeOf(o);
    if (u === "TEMP" || u === "TMP") return o.tmp ?? env.TEMP ?? env.TMP ?? tmpdir();
    for (const k of Object.keys(env)) if (k.toUpperCase() === u) return env[k];
    return undefined;
  };
  let s = p;
  if (/^~(?:[\\/]|$)/.test(s)) s = homeOf(o) + s.slice(1);
  s = s.replace(/%([A-Za-z_][A-Za-z0-9_]*)%/g, (m, n: string) => find(n) ?? m);
  s = s.replace(/\$env:([A-Za-z_][A-Za-z0-9_]*)/gi, (m, n: string) => find(n) ?? m);
  s = s.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)/g, (m, a: string, b: string) => find(a ?? b) ?? m);
  return s;
}

/** The canonical posix-like, lower-case form of a Windows path (see the file comment). */
export function canonPath(p: string, o: WinOptions = {}): string {
  let s = expandVars(p.trim(), o);
  s = s.replace(/^\\\\[?.]\\UNC\\/i, "\\\\").replace(/^\\\\[?.]\\/, "").replace(/^\/\/[?.]\/UNC\//i, "//").replace(/^\/\/[?.]\//, "");
  s = s.replace(/\\/g, "/");
  const drive = /^([A-Za-z]):\/?(.*)$/.exec(s);
  if (drive) s = `/${drive[1]}/${drive[2]}`;
  else if (s.startsWith("//") && !s.startsWith("///")) s = `/unc/${s.slice(2)}`;
  return normpath(s.toLowerCase());
}

/** Is the layer on for this machine/workspace? */
export function windowsMode(workspace: string, o: WinOptions = {}): boolean {
  return (o.platform ?? process.platform) === "win32" || looksWindows(workspace);
}

/** A regex source matching a path segment in any letter case. */
function ci(s: string): string {
  return [...s].map((c) => (/[A-Za-z]/.test(c) ? `[${c.toLowerCase()}${c.toUpperCase()}]` : /[.*+?^${}()|[\]\\\-]/.test(c) ? `\\${c}` : c)).join("");
}

const SEP = "[\\\\/]+";

/**
 * Every way a command can name the agent directory on Windows: the absolute
 * path with either slash (`C:\…`, `C:/…`, `/c/…` of Git Bash), and, when it
 * sits under the home directory, `~`, `$HOME`, `%USERPROFILE%`, `$env:USERPROFILE`
 * — in any letter case, with `\`, `\\` or `/`. Regex sources for `agentDirRefs`.
 */
export function agentDirRefsWin(agentDir: string, o: WinOptions = {}): string[] {
  const abs = canonPath(agentDir, o);
  const segs = (x: string) => x.split("/").filter(Boolean);
  const a = segs(abs);
  const out: string[] = [];
  const isDrive = a.length > 0 && /^[a-z]$/.test(a[0]);
  const body = (list: string[]) => list.map((x) => ci(x)).join(SEP);
  if (isDrive) {
    const d = a[0];
    out.push(`(?:${ci(d)}:|/${ci(d)})${SEP}${body(a.slice(1))}`);
  } else {
    out.push(`/?${body(a)}`);
  }
  const h = segs(canonPath(homeOf(o), o));
  if (h.length && a.length > h.length && h.every((x, i) => a[i] === x)) {
    const rel = body(a.slice(h.length));
    out.push(`(?:~|\\$\\{?[hH][oO][mM][eE]\\}?|%[a-zA-Z]+%|\\$[eE][nN][vV]:[a-zA-Z]+|\\$[uU][sS][eE][rR][pP][rR][oO][fF][iI][lL][eE])${SEP}${rel}`);
  }
  return out;
}

const PATH_KEYS = ["path", "file_path"] as const;

/** The tool's input with its path argument in canonical form (a copy; others untouched). */
export function canonInput(input: Record<string, unknown>, active: boolean, o: WinOptions = {}): Record<string, unknown> {
  let out = input;
  for (const k of PATH_KEYS) {
    const v = input[k];
    if (typeof v === "string" && v && (active || looksWindows(v))) {
      if (out === input) out = { ...input };
      out[k] = canonPath(v, o);
    }
  }
  return out;
}

/** `PolicyConfig` for a Windows workspace: canonical paths, case-insensitive spellings, no symlink resolution. */
export function canonConfig(c: PolicyConfig, o: WinOptions = {}): PolicyConfig {
  return {
    ...c,
    workspace: canonPath(c.workspace, o),
    agentDir: canonPath(c.agentDir, o),
    agentDirRefs: [...agentDirRefsWin(c.agentDir, o), ...(c.agentDirRefs ?? [])],
    writableExtra: (c.writableExtra ?? [o.tmp ?? tmpdir()]).map((x) => canonPath(x, o)),
    resolveLinks: false,
  };
}

/** `Policy`, with the Windows layer on when the workspace or the machine is Windows. Same `decide` / `readsPrivate`. */
export class LocalPolicy {
  private readonly inner: Policy;
  private readonly active: boolean;
  private readonly o: WinOptions;
  constructor(c: PolicyConfig, o: WinOptions = {}) {
    this.o = o;
    this.active = windowsMode(c.workspace, o);
    this.inner = new Policy(this.active ? canonConfig(c, o) : c);
  }
  decide(tool: string, args: Record<string, unknown> | null | undefined, privateRead = false): Decision {
    return this.inner.decide(tool, this.map(args), privateRead);
  }
  readsPrivate(tool: string, args: Record<string, unknown> | null | undefined): boolean {
    return this.inner.readsPrivate(tool, this.map(args));
  }
  private map(args: Record<string, unknown> | null | undefined): Record<string, unknown> {
    return canonInput(args ?? {}, this.active, this.o);
  }
}

