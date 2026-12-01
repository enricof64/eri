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

/** The fingerprint of `<root>/.eri/hooks.json` and the files it names, or null when there is no hooks file. */
export function hooksFingerprint(root: string, cwd: string = root): HookFingerprint | null {
  const f = join(root, REPO_HOOKS_REL);
  if (!existsSync(f)) return null;
  let text: string;
  try {
    text = readF(f, "utf8");
  } catch {
    return null;
  }
  const scripts: Record<string, string> = {};
  for (const rel of referencedScripts(text, root, cwd)) {
    try {
      scripts[rel] = sha(readF(join(root, rel)));
    } catch {
      // unreadable: left out, which changes nothing worse than a missing file
    }
  }
  return { hash: sha(JSON.stringify([sha(text), scripts])), file: text, scripts };
}

export type HookTrustState = { state: "none" } | { state: "trusted"; root: string; text: string } | { state: "changed"; root: string };

/** For a session in `cwd`: the nearest folder trusted for hooks that contains it, and whether its hooks are unchanged. */
export function hookTrustFor(agentDir: string, cwd: string): HookTrustState {
  const here = resolve(cwd);
  const folders = readHookTrust(agentDir);
  const roots = Object.keys(folders).filter((r) => isUnder(here, r)).sort((a, b) => b.length - a.length);
  for (const root of roots) {
    const fp = hooksFingerprint(root, here);
    if (!fp) continue; // trusted folder without a hooks file (any more): nothing to run
    return fp.hash === folders[root].hash ? { state: "trusted", root, text: fp.file } : { state: "changed", root };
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
