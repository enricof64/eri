// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Folder trust: the person lists the folders whose project-level configuration
 * (`.eri/agents`, `.eri/hooks.json`) may be loaded. Stored in
 * `<agentDir>/subagents.json` as `{"trustedProjects": ["/abs/path"]}`; the policy
 * denies the model any write there, and only the person (`/hooks trust`, or by
 * hand) adds a folder. Never granted by an agent, never inferred.
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { isUnder } from "./proc.ts";

export const TRUST_FILE = "subagents.json";

export function trustedProjects(agentDir: string): string[] {
  try {
    const j = JSON.parse(readFileSync(join(agentDir, TRUST_FILE), "utf8")) as { trustedProjects?: unknown };
    return Array.isArray(j.trustedProjects) ? j.trustedProjects.filter((x): x is string => typeof x === "string").map((x) => resolve(x)) : [];
  } catch {
    return [];
  }
}

/** The trusted roots that contain `cwd` (nearest last). */
export function trustedRootsFor(agentDir: string, cwd: string): string[] {
  const here = resolve(cwd);
  return trustedProjects(agentDir).filter((p) => isUnder(here, p));
}

/** Adds or removes a folder; keeps the other keys of the file. Returns whether the list changed. */
export function setTrusted(agentDir: string, dir: string, trusted: boolean): boolean {
  const file = join(agentDir, TRUST_FILE);
  let raw: Record<string, unknown> = {};
  try {
    raw = JSON.parse(readFileSync(file, "utf8")) as Record<string, unknown>;
  } catch {
    raw = {};
  }
  const target = resolve(dir);
  const before = trustedProjects(agentDir);
  const after = trusted ? (before.includes(target) ? before : [...before, target]) : before.filter((p) => p !== target);
  if (after.length === before.length) return false;
  raw.trustedProjects = after;
  mkdirSync(dirname(file), { recursive: true });
  const tmp = `${file}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify(raw, null, 2)}\n`, { mode: 0o600 });
  renameSync(tmp, file);
  return true;
}

// ── Trust for repo HOOKS: separate from `trustedProjects` (agents) and bound to the CONTENT ─────────────
//
// `<agentDir>/hook-trust.json`: { "folders": { "/abs/root": { "hash": sha256, "file": "<hooks.json text>", "scripts": { "rel/path": sha256 } } } }
// The hash covers `.eri/hooks.json` and every file INSIDE the folder that a hook command names. A `git pull`
// that changes any of them makes the hooks stop running until the person reviews (`/hooks diff`) and
// approves again (`/hooks trust`). Being in `trustedProjects` (agents) never trusts hooks.
import { createHash } from "node:crypto";
import { existsSync, readFileSync as readF, statSync } from "node:fs";

export const HOOK_TRUST_FILE = "hook-trust.json";
export const REPO_HOOKS_REL = join(".eri", "hooks.json");

interface HookTrustEntry {
  hash: string;
  file: string;
  scripts: Record<string, string>;
}

const sha = (b: string | Buffer) => createHash("sha256").update(b).digest("hex");

function readHookTrust(agentDir: string): Record<string, HookTrustEntry> {
  try {
    const j = JSON.parse(readF(join(agentDir, HOOK_TRUST_FILE), "utf8")) as { folders?: Record<string, HookTrustEntry> };
    return j.folders && typeof j.folders === "object" ? j.folders : {};
  } catch {
    return {};
  }
}

function writeHookTrust(agentDir: string, folders: Record<string, HookTrustEntry>): void {
  const file = join(agentDir, HOOK_TRUST_FILE);
  mkdirSync(dirname(file), { recursive: true });
  const tmp = `${file}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify({ folders }, null, 2)}\n`, { mode: 0o600 });
  renameSync(tmp, file);
}

/** Files inside `root` that the hook commands name (tokens that resolve, from the root or `cwd`, to a regular file under root). */
export function referencedScripts(text: string, root: string, cwd: string): string[] {
  let commands: string[] = [];
  try {
    const hooks = (JSON.parse(text) as { hooks?: Record<string, Array<{ hooks?: Array<{ command?: unknown }> }>> }).hooks ?? {};
    for (const list of Object.values(hooks)) for (const e of list ?? []) for (const h of e.hooks ?? []) if (typeof h.command === "string") commands.push(h.command);
  } catch {
    commands = [];
  }
  const found = new Set<string>();
  for (const c of commands) {
    for (const raw of c.split(/[\s;&|<>()]+/)) {
      const tok = raw.replace(/^['"`]+|['"`]+$/g, "");
      if (!tok || tok.startsWith("-") || tok.includes("$") || tok.startsWith("~")) continue;
      for (const base of [root, cwd]) {
        const p = resolve(base, tok);
        try {
          if (isUnder(p, root) && statSync(p).isFile()) found.add(p.slice(resolve(root).length + 1));
        } catch {
          // not a file
        }
      }
    }
  }
  return [...found].sort();
}

export interface HookFingerprint {
  hash: string;
  file: string;
  scripts: Record<string, string>;
}

/** What `hooksSnapshot` read: the fingerprint AND the exact bytes of every pinned script (hashed from these very bytes). */
export interface HookSnapshot {
  fp: HookFingerprint;
  bytes: Record<string, Buffer>;
}

/** Reads `<root>/.eri/hooks.json` and the files it names ONCE; every hash is computed from the bytes returned with it. */
export function hooksSnapshot(root: string, cwd: string = root): HookSnapshot | null {
  const f = join(root, REPO_HOOKS_REL);
  if (!existsSync(f)) return null;
  let text: string;
  try {
    text = readF(f, "utf8");
  } catch {
    return null;
  }
  const scripts: Record<string, string> = {};
  const bytes: Record<string, Buffer> = {};
  for (const rel of referencedScripts(text, root, cwd)) {
    try {
      const b = readF(join(root, rel));
      bytes[rel] = b;
      scripts[rel] = sha(b);
    } catch {
      // unreadable: left out, which changes nothing worse than a missing file
    }
  }
  return { fp: { hash: sha(JSON.stringify([sha(text), scripts])), file: text, scripts }, bytes };
}

/** The fingerprint of `<root>/.eri/hooks.json` and the files it names, or null when there is no hooks file. */
export function hooksFingerprint(root: string, cwd: string = root): HookFingerprint | null {
  return hooksSnapshot(root, cwd)?.fp ?? null;
}

/**
 * The check done IMMEDIATELY BEFORE each run of a repo hook (V7-H1): the approval pinned the hash of hooks.json and of the
 * scripts it names, and the model can write inside a trusted folder, so "unchanged at session start" is not enough. Re-reads
 * everything now; ok only when the hash is the one the person approved (`pinned`) AND the one the session loaded (`loaded`).
 * The returned bytes are the ones that were hashed: run THOSE, not the file again.
 */
export function verifyRepoHooks(agentDir: string, root: string, cwd: string, loaded: string): { ok: true; snapshot: HookSnapshot } | { ok: false; why: string } {
  const pinned = readHookTrust(agentDir)[root];
  if (!pinned) return { ok: false, why: "the folder is no longer trusted for hooks" };
  if (pinned.hash !== loaded) return { ok: false, why: "the approval was replaced during the session" };
  const snap = hooksSnapshot(root, cwd);
  if (!snap) return { ok: false, why: `${REPO_HOOKS_REL} is gone` };
  const changed: string[] = [];
  if (snap.fp.file !== pinned.file) changed.push(REPO_HOOKS_REL);
  for (const [rel, h] of Object.entries(pinned.scripts)) if (snap.fp.scripts[rel] !== h) changed.push(rel);
  // a file that was not there at the approval and now sits where a command runs a program (`sh scripts/later.sh`) is new,
  // unapproved code; a data file the hook itself created (`touch out.log`) is not
  const positions = scriptPositions(snap.fp.file, root, cwd);
  for (const rel of Object.keys(snap.fp.scripts)) if (!(rel in pinned.scripts) && positions.has(rel)) changed.push(rel);
  if (changed.length) return { ok: false, why: `changed since the approval: ${changed.slice(0, 5).join(", ")}${changed.length > 5 ? ", …" : ""}` };
  return { ok: true, snapshot: snap };
}

const INTERPRETERS = new Set(["sh", "bash", "zsh", "dash", "ash", "ksh", "fish", "python", "python3", "node", "deno", "bun", "ruby", "perl", "php", "lua", "source", ".", "env", "npx", "tsx", "ts-node", "uv", "uvx", "pwsh", "powershell"]);

/** Files (relative to `root`) that a hook command RUNS: the command word, or the first non-option word after an interpreter. */
export function scriptPositions(text: string, root: string, cwd: string): Set<string> {
  const out = new Set<string>();
  let commands: string[] = [];
  try {
    const hooks = (JSON.parse(text) as { hooks?: Record<string, Array<{ hooks?: Array<{ command?: unknown }> }>> }).hooks ?? {};
    for (const list of Object.values(hooks)) for (const e of list ?? []) for (const h of e.hooks ?? []) if (typeof h.command === "string") commands.push(h.command);
  } catch {
    commands = [];
  }
  for (const c of commands) {
    for (const seg of c.split(/&&|\|\||[;&|\n()]/)) {
      const words = seg.trim().split(/\s+/).map((w) => w.replace(/^['"`]+|['"`]+$/g, "")).filter(Boolean);
      while (words.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[0])) words.shift();
      const cands: string[] = [];
      if (words[0]) {
        cands.push(words[0]);
        if (INTERPRETERS.has(words[0].split("/").pop() ?? "")) {
          const arg = words.slice(1).find((w) => !w.startsWith("-"));
          if (arg) cands.push(arg);
        }
      }
      for (const tok of cands) {
        if (!tok || tok.includes("$") || tok.startsWith("~")) continue;
        for (const base of [root, cwd]) {
          const p = resolve(base, tok);
          try {
            if (isUnder(p, root) && statSync(p).isFile()) out.add(p.slice(resolve(root).length + 1));
          } catch {
            // not a file
          }
        }
      }
    }
  }
  return out;
}

/** The files a trusted folder pins (hooks.json and its scripts), absolute: what the model must never be allowed to write. */
export function pinnedHookFiles(agentDir: string, cwd: string): string[] {
  const here = resolve(cwd);
  const folders = readHookTrust(agentDir);
  const out: string[] = [];
  for (const root of Object.keys(folders)) {
    if (!isUnder(here, root) && !isUnder(root, here)) continue;
    out.push(join(root, REPO_HOOKS_REL), ...Object.keys(folders[root].scripts ?? {}).map((rel) => join(root, rel)));
  }
  return out;
}

export type HookTrustState = { state: "none" } | { state: "trusted"; root: string; text: string; hash: string } | { state: "changed"; root: string };

/** For a session in `cwd`: the nearest folder trusted for hooks that contains it, and whether its hooks are unchanged. */
export function hookTrustFor(agentDir: string, cwd: string): HookTrustState {
  const here = resolve(cwd);
  const folders = readHookTrust(agentDir);
  const roots = Object.keys(folders).filter((r) => isUnder(here, r)).sort((a, b) => b.length - a.length);
  for (const root of roots) {
    const fp = hooksFingerprint(root, here);
    if (!fp) continue; // trusted folder without a hooks file (any more): nothing to run
    return fp.hash === folders[root].hash ? { state: "trusted", root, text: fp.file, hash: fp.hash } : { state: "changed", root };
  }
  return { state: "none" };
}

/** `/hooks trust`: records the current content of `<dir>/.eri/hooks.json` (and its scripts). False when there is no file. */
export function trustHooks(agentDir: string, dir: string): boolean {
  const root = resolve(dir);
  const fp = hooksFingerprint(root);
  if (!fp) return false;
  writeHookTrust(agentDir, { ...readHookTrust(agentDir), [root]: fp });
  return true;
}

/** `/hooks untrust`: forgets the folder containing `dir` (nearest). True when something was removed. */
export function untrustHooks(agentDir: string, dir: string): boolean {
  const folders = readHookTrust(agentDir);
  const here = resolve(dir);
  const root = Object.keys(folders).filter((r) => isUnder(here, r)).sort((a, b) => b.length - a.length)[0];
  if (!root) return false;
  delete folders[root];
  writeHookTrust(agentDir, folders);
  return true;
}

/** `/hooks diff`: what changed since the approval, as short text. */
export function hooksDiff(agentDir: string, cwd: string): string {
  const here = resolve(cwd);
  const folders = readHookTrust(agentDir);
  const root = Object.keys(folders).filter((r) => isUnder(here, r)).sort((a, b) => b.length - a.length)[0];
  if (!root) return "";
  const old = folders[root];
  const now = hooksFingerprint(root, here);
  if (!now) return `${REPO_HOOKS_REL}: removed`;
  const out: string[] = [];
  if (now.file !== old.file) {
    const a = old.file.split("\n");
    const b = now.file.split("\n");
    for (const l of a) if (!b.includes(l) && l.trim()) out.push(`- ${l}`);
    for (const l of b) if (!a.includes(l) && l.trim()) out.push(`+ ${l}`);
  }
  for (const k of new Set([...Object.keys(old.scripts), ...Object.keys(now.scripts)])) {
    if (old.scripts[k] !== now.scripts[k]) out.push(`script ${k}: ${old.scripts[k] ? (now.scripts[k] ? "changed" : "removed") : "new"}`);
  }
  return out.join("\n");
}
