// SPDX-License-Identifier: MPL-2.0
/**
 * Loop guard (port of code-runner's loopguard.py): a repetition counts only
 * when the workspace has not changed in between, so `npm test` after every
 * edit is fine but the same call on an untouched tree is not.
 *  - 3rd identical call on an unchanged tree: blocked, with a note to the model;
 *  - 4th: blocked and the turn is terminated.
 * Useful above all with small local models, which like to repeat themselves.
 *
 * The tree fingerprint is `git status` + `git diff HEAD` (config that could
 * run programs switched off for this call), plus a counter of the session's own
 * write/edit calls (covers non-git folders and ignored files). It runs once per
 * call, with a short timeout; any failure falls back to the counter alone.
 * `ERI_NO_LOOPGUARD=1` turns the guard off.
 */
import { registerModule } from "./registry.ts";
import { safeEnv } from "./checkpoints.ts";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";

export const NOTE_AT = 3;
export const STOP_AT = 4;

export interface LoopVerdict {
  action: "allow" | "note" | "stop";
  count: number;
  reason?: string;
}

function norm(v: unknown): unknown {
  if (typeof v === "string") return v.split(/\s+/).filter(Boolean).join(" ");
  if (Array.isArray(v)) return v.map(norm);
  if (v && typeof v === "object") {
    const o: Record<string, unknown> = {};
    for (const k of Object.keys(v).sort()) if (k !== "timeout") o[k] = norm((v as Record<string, unknown>)[k]);
    return o;
  }
  return v;
}

export class LoopGuard {
  private counts = new Map<string, number>();
  readonly noteAt: number;
  readonly stopAt: number;
  constructor(noteAt = NOTE_AT, stopAt = STOP_AT) {
    this.noteAt = noteAt;
    this.stopAt = stopAt;
  }

  key(tool: string, args: Record<string, unknown> | null | undefined, tree: string): string {
    return `${tool}\0${JSON.stringify(norm(args ?? {}))}\0${tree}`;
  }

  check(tool: string, args: Record<string, unknown> | null | undefined, tree: string): LoopVerdict {
    const k = this.key(tool, args, tree);
    const n = (this.counts.get(k) ?? 0) + 1;
    this.counts.set(k, n);
    const note = (): string => `[System note: you already ran this exact ${tool} call ${n - 1} times and the workspace has not changed since. Its output would be identical. Do something different, or stop and report.]`;
    if (n >= this.stopAt) return { action: "stop", count: n, reason: note() };
    if (n >= this.noteAt) return { action: "note", count: n, reason: note() };
    return { action: "allow", count: n };
  }

  reset(): void {
    this.counts.clear();
  }
}

/** The same command-scope hardening the checkpoints use: a repository's own config must not run programs here. */
const GIT_ENV = (cwd: string, env: NodeJS.ProcessEnv): NodeJS.ProcessEnv => safeEnv(cwd, env);

/** Hash of the git state of `cwd` (status + diff vs HEAD), or "" when there is none. */
export function gitFingerprint(cwd: string, env: NodeJS.ProcessEnv = process.env): string {
  const h = createHash("sha1");
  let any = false;
  const genv = GIT_ENV(cwd, env);
  for (const args of [["status", "--porcelain=v1", "-uall"], ["diff", "--no-ext-diff", "--no-textconv", "HEAD"]]) {
    const r = spawnSync("git", args, { cwd, env: genv, encoding: "buffer", timeout: 3000, maxBuffer: 64 * 1024 * 1024, stdio: ["ignore", "pipe", "ignore"] });
    if (r.error || r.status === null) return "";
    if (r.status === 0) any = true;
    h.update(r.stdout);
  }
  return any ? h.digest("hex").slice(0, 16) : "";
}

const SAYS = {
  it: "Ripetizione bloccata: {tool} identico su una cartella invariata ({n} volte). Il turno si ferma.",
  en: "Loop stopped: the same {tool} call on an unchanged folder ({n} times). The turn ends here.",
} as const;

export function installLoopGuard(pi: ExtensionAPI, o: { lang: Lang; env?: NodeJS.ProcessEnv; fingerprint?: (cwd: string) => string }): void {
  const env = o.env ?? process.env;
  if (env.ERI_NO_LOOPGUARD === "1") return;
  const guard = new LoopGuard();
  let edits = 0;
  const fp = o.fingerprint ?? ((cwd: string) => gitFingerprint(cwd, env));
  pi.on("session_start", () => {
    guard.reset();
    edits = 0;
  });
  pi.on("tool_result", (e: { toolName?: string; isError?: boolean }) => {
    if ((e.toolName === "write" || e.toolName === "edit") && !e.isError) edits++;
    return undefined;
  });
  pi.on("tool_call", (e, ctx) => {
    let tree = "";
    try {
      tree = fp(ctx.cwd ?? process.cwd());
    } catch {
      tree = "";
    }
    const v = guard.check(e.toolName, (e.input ?? {}) as Record<string, unknown>, `${tree}#${edits}`);
    if (v.action === "allow") return undefined;
    pi.events?.emit("eri:loopguard", { tool: e.toolName, count: v.count, action: v.action });
    if (v.action === "stop" && ctx.hasUI) ctx.ui.notify(SAYS[o.lang].replace("{tool}", e.toolName).replace("{n}", String(v.count)), "warning");
    return { block: true, reason: v.reason, terminate: v.action === "stop" } as { block: boolean; reason: string };
  });
}

registerModule({ name: "loopguard", phase: "guards", order: 20, install: ({ pi, lang, env }) => installLoopGuard(pi, { lang, env }) });
