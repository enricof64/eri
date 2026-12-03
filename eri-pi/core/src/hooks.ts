// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Hooks: shell commands the PERSON configures, run on Pi's events, like
 * Claude Code's (PreToolUse, PostToolUse, UserPromptSubmit, SessionStart,
 * SessionEnd). The idea is shared with the community's `pi-yaml-hooks` (MIT);
 * the code is ours so that hooks sit under ERI's policy.
 *
 * Where the config lives: the user's agent directory, and `<folder>/.eri/hooks.json`
 * ONLY for a folder the person approved with `/hooks trust`: the approval pins the SHA-256 of
 * the file and of the scripts it names inside the folder (trust.ts), so a changed file stops
 * running until it is reviewed (`/hooks diff`) and approved again. Separate from the agents' trust.
 * A project may be a fresh clone and the model may write inside it: an untrusted
 * folder's hooks are never executed (they are counted and reported), and the
 * model cannot write `.eri/hooks.json` in a trusted one (guard in this file).
 *   <agentDir>/hooks.json
 *   { "hooks": { "PreToolUse": [ { "matcher": "bash", "if": "git push",
 *                                  "hooks": [ { "command": "…", "timeout": 10, "failClosed": false } ] } ] },
 *     "projects": { "/abs/path/of/project": { "hooks": { … } } } }       // per project, still in the user dir
 * The policy denies the model any write there (policy.ts).
 *
 * A hook gets JSON on stdin ({event, tool, input, cwd, session, prompt, …}).
 * PreToolUse: exit 2 blocks (stderr is the reason), or print
 * {"decision":"block","reason":"…"}; anything else lets the call go on. A hook
 * can only TIGHTEN: it never grants, the policy's approval still follows.
 * Broken hooks (crash, timeout, bad exit) are ignored (fail open) unless the
 * entry says `failClosed: true`. UserPromptSubmit and SessionStart: stdout is
 * added to the conversation as context. Never printed: the environment's secrets.
 *
 * More events (Claude Code's contract):
 *  - Stop: the agent is about to finish; exit 2 / a block decision keeps it
 *    working with the reason as feedback. `stop_hook_active` is true after the
 *    first block; after STOP_MAX consecutive blocks the hook is let go (a loop
 *    that never ends is worse than an unverified answer).
 *  - SubagentStop: a `task` child finished; a block puts the reason in the
 *    result the parent model reads.
 *  - PreCompact: before a compaction; exit 2 cancels it (never on overflow recovery).
 *  - `additionalContext` (JSON on stdout, top level or under hookSpecificOutput)
 *    works for SessionStart, UserPromptSubmit and PostToolUse; PostToolUse
 *    feedback (exit 2 / block, or additionalContext) is appended to the tool
 *    result the model sees. UserPromptSubmit can block the prompt.
 */
import { registerModule } from "./registry.ts";
import { spawn } from "node:child_process";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { basename, join, relative, resolve } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { killTree } from "./proc.ts";
import { type HookSnapshot, hookTrustFor, hooksDiff, pinnedHookFiles, trustHooks, untrustHooks, verifyRepoHooks } from "./trust.ts";

import { policyTool } from "./background.ts";

export const HOOK_EVENTS = ["PreToolUse", "PostToolUse", "UserPromptSubmit", "SessionStart", "SessionEnd", "Stop", "SubagentStop", "PreCompact"] as const;
/** Consecutive Stop blocks before the hook is let go. */
export const STOP_MAX = 6;
export type HookEvent = (typeof HOOK_EVENTS)[number];

export interface HookCommand {
  command: string;
  /** Seconds; default 10, max 120. */
  timeout?: number;
  /** A failing or timed-out hook blocks the call (PreToolUse); default fail open. */
  failClosed?: boolean;
  /** Set on a hook that came from a trusted folder's `.eri/hooks.json`: re-verified against the approval before EVERY run. */
  repo?: { root: string; hash: string };
}
export interface HookEntry {
  /** Tool name or regex (`bash`, `write|edit`, `mcp.*`); empty or `*` = all. PreToolUse/PostToolUse only. */
  matcher?: string;
  /** Bash only: the command must start with (or, in `/re/`, match) this. */
  if?: string;
  hooks: HookCommand[];
}
export type HookTable = Partial<Record<HookEvent, HookEntry[]>>;

export const HOOKS_FILE = "hooks.json";
/** The repo-level file, relative to a trusted folder. */
export const REPO_HOOKS_FILE = join(".eri", "hooks.json");

const num = (v: unknown, d: number) => (typeof v === "number" && Number.isFinite(v) ? v : d);

function cleanTable(raw: unknown, repo?: { root: string; hash: string }): HookTable {
  const out: HookTable = {};
  if (!raw || typeof raw !== "object") return out;
  for (const ev of HOOK_EVENTS) {
    const list = (raw as Record<string, unknown>)[ev];
    if (!Array.isArray(list)) continue;
    const entries: HookEntry[] = [];
    for (const e of list) {
      if (!e || typeof e !== "object" || !Array.isArray((e as HookEntry).hooks)) continue;
      const hooks = (e as HookEntry).hooks
        .filter((h) => h && typeof h.command === "string" && h.command.trim())
        .map((h) => ({ command: h.command, timeout: Math.min(120, Math.max(1, num(h.timeout, 10))), failClosed: h.failClosed === true, ...(repo ? { repo } : {}) }));
      if (!hooks.length) continue;
      entries.push({
        matcher: typeof (e as HookEntry).matcher === "string" ? (e as HookEntry).matcher : undefined,
        if: typeof (e as HookEntry).if === "string" ? (e as HookEntry).if : undefined,
        hooks,
      });
    }
    if (entries.length) out[ev] = entries;
  }
  return out;
}

function countHooks(t: HookTable): number {
  let n = 0;
  for (const ev of HOOK_EVENTS) for (const e of t[ev] ?? []) n += e.hooks.length;
  return n;
}

function merge(into: HookTable, extra: HookTable): void {
  for (const ev of HOOK_EVENTS) if (extra[ev]) into[ev] = [...(into[ev] ?? []), ...extra[ev]!];
}

export interface LoadedHooks {
  table: HookTable;
  error?: string;
  /** Hooks found in `.eri/hooks.json` of a folder that is NOT trusted: not loaded. */
  ignoredRepo?: number;
  /** Trusted folders whose `.eri/hooks.json` (or a script it names) changed since the approval: not loaded. */
  changedRepo?: string[];
  /** Folders whose `.eri/hooks.json` was loaded. */
  repoFrom?: string[];
}

/**
 * The hooks of this project: the user's global ones, those keyed to the project's path, then (only if
 * `repo` is not false) those of `.eri/hooks.json` in a trusted folder that contains `cwd`. An untrusted
 * `.eri/hooks.json` (in cwd) is counted, never loaded.
 */
export function loadHooks(agentDir: string, cwd: string, opts: { repo?: boolean } = {}): LoadedHooks {
  const out: LoadedHooks = { table: {} };
  const file = join(agentDir, HOOKS_FILE);
  if (existsSync(file)) {
    let raw: Record<string, unknown> | undefined;
    try {
      raw = JSON.parse(readFileSync(file, "utf8")) as Record<string, unknown>;
    } catch (e) {
      out.error = `${HOOKS_FILE}: ${(e as Error).message}`;
    }
    if (raw) {
      out.table = cleanTable(raw.hooks);
      const projects = (raw.projects && typeof raw.projects === "object" ? raw.projects : {}) as Record<string, { hooks?: unknown }>;
      const here = resolve(cwd).replace(/\/+$/, "");
      for (const [p, v] of Object.entries(projects)) {
        if (resolve(p).replace(/\/+$/, "") !== here) continue;
        merge(out.table, cleanTable(v?.hooks));
      }
    }
  }
  if (opts.repo === false) return out;
  const t = hookTrustFor(agentDir, cwd);
  if (t.state === "trusted") {
    // the text that was hashed is the text that is parsed: no window between the check and the use
    try {
      merge(out.table, cleanTable((JSON.parse(t.text) as Record<string, unknown>).hooks, { root: t.root, hash: t.hash }));
      out.repoFrom = [t.root];
    } catch (e) {
      out.error ??= `${REPO_HOOKS_FILE}: ${(e as Error).message}`;
    }
    return out;
  }
  if (t.state === "changed") {
    out.changedRepo = [t.root];
    return out;
  }
  const f = join(resolve(cwd), REPO_HOOKS_FILE);
  if (existsSync(f)) {
    try {
      out.ignoredRepo = countHooks(cleanTable((JSON.parse(readFileSync(f, "utf8")) as Record<string, unknown>).hooks));
    } catch {
      out.ignoredRepo = 0;
    }
  }
  return out;
}

function matches(e: HookEntry, tool: string, input: Record<string, unknown>): boolean {
  const m = (e.matcher ?? "").trim();
  if (m && m !== "*") {
    try {
      if (!new RegExp(`^(?:${m})$`).test(tool)) return false;
    } catch {
      return false;
    }
  }
  if (e.if) {
    if (tool !== "bash") return false;
    const cmd = String(input.command ?? "").trim();
    const re = /^\/(.+)\/$/.exec(e.if);
    try {
      if (re ? !new RegExp(re[1]).test(cmd) : !cmd.startsWith(e.if)) return false;
    } catch {
      return false;
    }
  }
  return true;
}

export interface HookRun {
  ok: boolean;
  code: number | null;
  stdout: string;
  stderr: string;
  timedOut: boolean;
}

/** Runs one hook command through the shell with the JSON on stdin; kills it on timeout. Never throws. */
export function runHook(h: HookCommand, payload: unknown, cwd: string, env: NodeJS.ProcessEnv = process.env): Promise<HookRun> {
  return new Promise((done) => {
    let stdout = "";
    let stderr = "";
    let timedOut = false;
    let settled = false;
    const finish = (code: number | null) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      done({ ok: code === 0, code, stdout: stdout.slice(0, 20000), stderr: stderr.slice(0, 4000), timedOut });
    };
    let child: ReturnType<typeof spawn>;
    try {
      child = spawn(h.command, { shell: true, cwd, env, stdio: ["pipe", "pipe", "pipe"], detached: process.platform !== "win32" });
    } catch (e) {
      stderr = String((e as Error).message);
      done({ ok: false, code: null, stdout, stderr, timedOut });
      return;
    }
    const timer = setTimeout(() => {
      timedOut = true;
      try {
        if (child.pid) killTree(child.pid);
        else child.kill("SIGKILL");
      } catch {
        // already gone
      }
      finish(null);
    }, (h.timeout ?? 10) * 1000);
    child.stdout?.on("data", (d) => (stdout += d));
    child.stderr?.on("data", (d) => (stderr += d));
    child.on("error", (e) => {
      stderr += String(e.message);
      finish(null);
    });
    child.on("close", (code) => finish(code));
    child.stdin?.on("error", () => {});
    child.stdin?.end(JSON.stringify(payload));
  });
}

/** What PreToolUse says: a reason when it blocks, null when the call goes on. */
export function blockReason(r: HookRun, failClosed: boolean): string | null {
  if (r.code === 2) return r.stderr.trim() || r.stdout.trim() || "blocked by a hook";
  const out = r.stdout.trim();
  if (out.startsWith("{")) {
    try {
      const j = JSON.parse(out) as { decision?: string; reason?: string };
      if (j.decision === "block" || j.decision === "deny") return j.reason || "blocked by a hook";
    } catch {
      // not a decision
    }
  }
  if (!r.ok && failClosed) return r.timedOut ? "hook timed out (failClosed)" : `hook failed (failClosed): ${(r.stderr.trim() || `exit ${r.code}`).slice(0, 200)}`;
  return null;
}

/** `additionalContext` of a hook that exited 0: JSON `{"additionalContext": "…"}` or under `hookSpecificOutput`. */
export function additionalContext(r: HookRun): string | null {
  if (!r.ok) return null;
  const out = r.stdout.trim();
  if (!out.startsWith("{")) return null;
  try {
    const j = JSON.parse(out) as { additionalContext?: unknown; hookSpecificOutput?: { additionalContext?: unknown } };
    const v = j.additionalContext ?? j.hookSpecificOutput?.additionalContext;
    return typeof v === "string" && v.trim() ? v.trim() : null;
  } catch {
    return null;
  }
}

/** What a hook adds as context: its `additionalContext`, else (plain stdout, not a JSON object) the stdout. */
export function contextText(r: HookRun): string {
  if (!r.ok) return "";
  const ac = additionalContext(r);
  if (ac) return ac;
  const out = r.stdout.trim();
  return out.startsWith("{") ? "" : out;
}

const STOP_EVENT_ENV = "ERI_SUBAGENT_DEPTH";

let subagentStopHook: ((p: { agent: string; task: string; ok: boolean; text: string }) => Promise<string | null>) | null = null;
/** Called by the `task` tool when a child finishes: the reason of a blocking SubagentStop hook, or null. */
export async function fireSubagentStop(p: { agent: string; task: string; ok: boolean; text: string }): Promise<string | null> {
  try {
    return subagentStopHook ? await subagentStopHook(p) : null;
  } catch {
    return null;
  }
}

const REPO_GUARD = /\.eri[\\/]+hooks\.json/i;
const READ_TOOLS = ["read", "grep", "find", "ls"];
/** Where `p` really leads: the longest existing prefix with its symlinks resolved, the rest appended (policy.ts does the same). */
function realish(p: string): string {
  let head = resolve(p);
  const tail: string[] = [];
  for (let i = 0; i < 64; i++) {
    try {
      return join(realpathSync(head), ...tail.reverse());
    } catch {
      const up = resolve(head, "..");
      if (up === head) break;
      tail.unshift(basename(head));
      head = up;
    }
  }
  return resolve(p);
}
/**
 * The model must not plant hooks in a trusted folder: a write to `.eri/hooks.json` is refused. With `cwd`, a path that is
 * a SYMLINK to the file (or whose directory is) is judged by where it leads, not by how it is spelled.
 */
export function repoHooksWriteGuard(tool: string, input: Record<string, unknown>, cwd?: string): string | null {
  if (READ_TOOLS.includes(tool)) return null;
  const text = tool === "bash" ? String(input.command ?? "") : String(input.path ?? input.file_path ?? "");
  const msg = "`.eri/hooks.json` holds shell commands that run with the person's trust: only the person edits it (read it with the read tool)";
  if (REPO_GUARD.test(text)) return msg;
  if (cwd && tool !== "bash" && text && REPO_GUARD.test(realish(resolve(cwd, text)))) return msg;
  return null;
}

/** A command that may change a file: redirection, tee, in-place editors, mv/cp/rm/ln/chmod/dd/install/patch, git checkout/restore… */
const WRITEISH = />|\btee\b|\bsed\b[^|;&\n]*\s-[A-Za-z]*i|\bperl\b[^|;&\n]*\s-[A-Za-z]*i|\b(?:mv|cp|rm|ln|chmod|truncate|dd|install|patch|rsync|unlink|shred|touch|ed|ex|vi|vim|nano)\b|\bgit\s+(?:checkout|restore|apply|stash|reset|merge|pull|rebase|am|cherry-pick|revert|clean|switch)\b/;
/** Redirections that write nothing (`2>&1`, `>/dev/null`) do not make a command a writer. */
const BENIGN_REDIRECT = /\d*>&\d+|&?>>?\s*\/dev\/null|\d>>?\s*\/dev\/null/g;
/**
 * The files a trusted folder pinned (hooks.json and the scripts it names) are read-only for the model for as long as
 * the approval stands: a write/edit to one (also through a symlink), or a command that mentions one and can write, is
 * refused. Defence in depth: the boundary is the re-verification before each run (verifyRepoHooks), which also catches
 * what no string match can see (a build step that rewrites the script).
 */
export function pinnedWriteGuard(tool: string, input: Record<string, unknown>, cwd: string, pinned: readonly string[]): string | null {
  if (!pinned.length || READ_TOOLS.includes(tool)) return null;
  const msg = (f: string) => `${relative(cwd, f) || f} is pinned by the folder's hook approval: only the person changes it (then /hooks trust again)`;
  if (tool === "bash") {
    const cmd = String(input.command ?? "");
    if (!WRITEISH.test(cmd.replace(BENIGN_REDIRECT, " "))) return null;
    for (const f of pinned) {
      const rel = relative(cwd, f);
      const base = basename(f).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      if (cmd.includes(f) || (rel && cmd.includes(rel)) || new RegExp(`(?:^|[\\s/'"=])${base}(?=$|[\\s'";&|)])`).test(cmd)) return msg(f);
    }
    return null;
  }
  const p = String(input.path ?? input.file_path ?? "");
  if (!p) return null;
  const want = new Set([resolve(cwd, p), realish(resolve(cwd, p))]);
  for (const f of pinned) if (want.has(resolve(f)) || want.has(realish(f))) return msg(f);
  return null;
}

/**
 * Run a pinned `sh|bash|dash|zsh <script> …` hook from the bytes that were HASHED, not from the file again: the shell gets
 * the verified text with `-c` and the script's own path as `$0` (so `dirname "$0"` works as before). Anything else (a script
 * run by `./script` or another interpreter, options before the script, `BASH_SOURCE` users, a big file) keeps its command:
 * the hash check just before the spawn is then the whole guard.
 */
export function verifiedCommand(command: string, snap: HookSnapshot, root: string, cwd: string): { command: string; env: Record<string, string> } {
  const plain = { command, env: {} };
  const m = /^\s*(sh|dash|ash|bash|zsh)\s+([A-Za-z0-9_./][A-Za-z0-9_./+@:=-]*)(?=\s|$)([\s\S]*)$/.exec(command);
  if (!m) return plain;
  const rel = relative(resolve(root), resolve(cwd, m[2]));
  const bytes = snap.bytes[rel];
  if (!bytes || bytes.length > 100_000 || bytes.includes(0)) return plain;
  const text = bytes.toString("utf8");
  if (/BASH_SOURCE|%x|\$\{\(/.test(text)) return plain;
  return { command: `${m[1]} -c "$ERI_HOOK_SRC" ${m[2]}${m[3]}`, env: { ERI_HOOK_SRC: text } };
}

const T = {
  it: {
    desc: "Hook: elenco, /hooks reload, /hooks diff, /hooks trust|untrust (cartella corrente)",
    none: "Nessun hook. Si configurano in {file} (vedi README).",
    header: "Hook attivi:",
    reloaded: "Hook ricaricati.",
    bad: "hooks.json non valido: {e}",
    ignored: "{n} hook di .eri/hooks.json ignorati: cartella non fidata (/hooks trust per fidarti).",
    changed: "Hook cambiati: rivedi con /hooks diff e riapprova con /hooks trust. Intanto non girano.",
    changedRun: "Hook del repository NON eseguiti: {why}. Rivedi con /hooks diff e riapprova con /hooks trust.",
    noFile: "Nessun .eri/hooks.json in {dir}.",
    noDiff: "Nessuna cartella fidata per gli hook qui.",
    trusted: "Hook di {dir} approvati (contenuto fissato per hash). Attivi.",
    untrusted: "Fiducia revocata per {dir}.",
    unchanged: "Nessun cambiamento: {dir}.",
    stopCap: "Hook Stop: {n} blocchi consecutivi, lo lascio andare.",
    promptBlocked: "Prompt bloccato da un hook: {why}",
  },
  en: {
    desc: "Hooks: list, /hooks reload, /hooks diff, /hooks trust|untrust (current folder)",
    none: "No hooks. Configure them in {file} (see the README).",
    header: "Active hooks:",
    reloaded: "Hooks reloaded.",
    bad: "Invalid hooks.json: {e}",
    ignored: "{n} hook(s) in .eri/hooks.json ignored: folder not trusted (/hooks trust to trust it).",
    changed: "Hooks changed: review with /hooks diff and approve again with /hooks trust. They do not run meanwhile.",
    changedRun: "Repository hooks NOT run: {why}. Review with /hooks diff and approve again with /hooks trust.",
    noFile: "No .eri/hooks.json in {dir}.",
    noDiff: "No folder trusted for hooks here.",
    trusted: "Hooks of {dir} approved (content pinned by hash). Active.",
    untrusted: "Trust revoked for {dir}.",
    unchanged: "No change: {dir}.",
    stopCap: "Stop hook: {n} consecutive blocks, letting it go.",
    promptBlocked: "Prompt blocked by a hook: {why}",
  },
} as const;

export interface HooksOptions {
  lang: Lang;
  agentDir: string;
  env?: NodeJS.ProcessEnv;
  /** Load `.eri/hooks.json` of trusted folders (default true; `ERI_NO_REPO_HOOKS=1` turns it off, e.g. a kit profile). */
  repo?: boolean;
}

export function installHooks(pi: ExtensionAPI, o: HooksOptions): void {
  const s = T[o.lang];
  const env = o.env ?? process.env;
  const repoOn = o.repo !== false && env.ERI_NO_REPO_HOOKS !== "1";
  const isChild = (Number(env[STOP_EVENT_ENV]) || 0) >= 1;
  let table: HookTable = {};
  let cwd = process.cwd();
  let sessionId = "";
  let stopBlocks = 0;
  let promptRanFor: string | undefined;
  const pendingContext: string[] = [];
  const sessionOf = (ctx: ExtensionContext) => {
    try {
      return ctx.sessionManager.getSessionId();
    } catch {
      return sessionId;
    }
  };
  const reload = (c: string, ctx?: ExtensionContext): string | undefined => {
    cwd = c;
    warnedChanged = "";
    const r = loadHooks(o.agentDir, c, { repo: repoOn });
    table = r.table;
    if (r.error && ctx?.hasUI) ctx.ui.notify(s.bad.replace("{e}", r.error), "warning");
    if (r.ignoredRepo && ctx?.hasUI) ctx.ui.notify(s.ignored.replace("{n}", String(r.ignoredRepo)), "warning");
    if (r.changedRepo && ctx?.hasUI) ctx.ui.notify(s.changed, "warning");
    return r.error;
  };
  let lastCtx: ExtensionContext | undefined;
  let warnedChanged = "";
  /**
   * Every run goes through here. A hook from a trusted folder's `.eri/hooks.json` is verified against the person's approval
   * IMMEDIATELY before it spawns (the model may have edited a script since the session started, V7-H1); when the hash differs
   * it does not run (fail closed: a `failClosed` entry then blocks) and the person is told how to review and re-approve.
   * A pinned `sh <script>` runs from the very bytes that were hashed.
   */
  const runOne = async (h: HookCommand, payload: Record<string, unknown>, ctx?: ExtensionContext): Promise<HookRun> => {
    if (ctx) lastCtx = ctx;
    if (!h.repo) return runHook(h, payload, cwd, env);
    const v = verifyRepoHooks(o.agentDir, h.repo.root, cwd, h.repo.hash);
    if (!v.ok) {
      const msg = s.changedRun.replace("{why}", v.why);
      const c = ctx ?? lastCtx;
      if (warnedChanged !== v.why && c?.hasUI) c.ui.notify(msg, "warning");
      warnedChanged = v.why;
      return { ok: false, code: null, stdout: "", stderr: msg, timedOut: false };
    }
    const vc = verifiedCommand(h.command, v.snapshot, h.repo.root, cwd);
    return runHook({ ...h, command: vc.command }, payload, cwd, { ...env, ...vc.env });
  };
  const runAll = async (ev: HookEvent, entries: HookEntry[], payload: Record<string, unknown>): Promise<HookRun[]> => {
    const runs: HookRun[] = [];
    for (const e of entries) for (const h of e.hooks) runs.push(await runOne(h, { event: ev, cwd, ...payload }));
    return runs;
  };
  /** The first blocking reason among the runs of one event (exit 2, block decision, failClosed). */
  const firstBlock = async (ev: HookEvent, entries: HookEntry[], payload: Record<string, unknown>): Promise<string | null> => {
    for (const e of entries) {
      for (const h of e.hooks) {
        const r = await runOne(h, { event: ev, cwd, ...payload });
        const why = blockReason(r, !!h.failClosed);
        if (why) return why;
      }
    }
    return null;
  };
  const select = (ev: HookEvent, tool = "", input: Record<string, unknown> = {}) =>
    (table[ev] ?? []).filter((e) => (ev === "PreToolUse" || ev === "PostToolUse" ? matches(e, tool, input) : true));

  subagentStopHook = async (p) => {
    const entries = select("SubagentStop");
    if (!entries.length) return null;
    return firstBlock("SubagentStop", entries, { session: sessionId, agent: p.agent, task: p.task, ok: p.ok, output: p.text.slice(0, 8000) });
  };

  // before the approvals: a hook that blocks spares the person the question; it never answers it
  pi.on("session_start", async (_e, ctx) => {
    reload(ctx.cwd, ctx);
    sessionId = sessionOf(ctx);
    const entries = select("SessionStart");
    if (!entries.length) return;
    const runs = await runAll("SessionStart", entries, { session: sessionId });
    const text = runs.map(contextText).filter(Boolean).join("\n");
    if (text) pendingContext.push(text);
  });

  /** UserPromptSubmit: runs once per prompt, in `input` (can block it) or, when Pi did not fire `input`, in before_agent_start. */
  const promptHooks = async (prompt: string, ctx: ExtensionContext): Promise<{ block?: string; context: string[] }> => {
    promptRanFor = prompt;
    const entries = select("UserPromptSubmit");
    const context: string[] = [];
    for (const e of entries) {
      for (const h of e.hooks) {
        const r = await runOne(h, { event: "UserPromptSubmit", cwd, session: sessionOf(ctx), prompt }, ctx);
        const why = blockReason(r, !!h.failClosed);
        if (why) return { block: why, context };
        const t = contextText(r);
        if (t) context.push(t);
      }
    }
    return { context };
  };

  pi.on("input", async (e, ctx) => {
    const ev = e as { text?: string; source?: string };
    if (ev.source === "extension" || typeof ev.text !== "string") return undefined;
    stopBlocks = 0;
    const r = await promptHooks(ev.text, ctx);
    if (r.block) {
      promptRanFor = undefined;
      if (ctx.hasUI) ctx.ui.notify(s.promptBlocked.replace("{why}", r.block), "warning");
      return { action: "handled" as const };
    }
    pendingContext.push(...r.context);
    return undefined;
  });

  pi.on("before_agent_start", async (e, ctx) => {
    const prompt = (e as { prompt?: string }).prompt;
    if (prompt !== undefined && promptRanFor !== prompt) {
      stopBlocks = 0;
      const r = await promptHooks(prompt, ctx);
      pendingContext.push(...r.context);
    }
    promptRanFor = undefined;
    const parts = pendingContext.splice(0);
    if (!parts.length) return undefined;
    return { message: { customType: "eri-hook", content: parts.join("\n\n"), display: false } };
  });

  pi.on("tool_call", async (e, ctx) => {
    const input = (e.input ?? {}) as Record<string, unknown>;
    if (repoOn) {
      const pt = policyTool(e.toolName);
      const g = repoHooksWriteGuard(pt, input, cwd) ?? pinnedWriteGuard(pt, input, cwd, pinnedHookFiles(o.agentDir, cwd));
      if (g) return { block: true, reason: g };
    }
    const entries = select("PreToolUse", policyTool(e.toolName), input);
    for (const entry of entries) {
      for (const h of entry.hooks) {
        const r = await runOne(h, { event: "PreToolUse", cwd, session: sessionOf(ctx), tool: e.toolName, input }, ctx);
        const why = blockReason(r, !!h.failClosed);
        if (why) return { block: true, reason: `Hook: ${why}` };
      }
    }
    return undefined;
  });

  pi.on("tool_result", async (e, ctx) => {
    const input = (e.input ?? {}) as Record<string, unknown>;
    const toolName = policyTool((e as { toolName?: string }).toolName ?? "");
    const entries = select("PostToolUse", toolName, input);
    if (!entries.length) return undefined;
    const text = (e.content ?? []).map((c) => (c.type === "text" ? c.text : "")).join("").slice(0, 8000);
    const notes: string[] = [];
    for (const entry of entries) {
      for (const h of entry.hooks) {
        const r = await runOne(h, { event: "PostToolUse", cwd, session: sessionOf(ctx), tool: toolName, input, isError: e.isError, output: text }, ctx);
        const why = blockReason(r, !!h.failClosed);
        if (why) notes.push(`[Hook PostToolUse: ${why}]`);
        else {
          const ac = additionalContext(r);
          if (ac) notes.push(`[Hook PostToolUse: ${ac}]`);
        }
      }
    }
    if (!notes.length) return undefined;
    return { content: [...(e.content ?? []), { type: "text" as const, text: `\n${notes.join("\n")}` }], structuredContent: (e as { structuredContent?: never }).structuredContent };
  });

  // Stop: the agent is about to settle. A blocking hook keeps it working with the reason as a message.
  pi.on("agent_before_settle", async (e, ctx) => {
    if (isChild || (e as { outcome?: string }).outcome !== "completed") return undefined;
    const entries = select("Stop");
    if (!entries.length) return undefined;
    if (stopBlocks >= STOP_MAX) {
      if (stopBlocks === STOP_MAX) {
        stopBlocks++;
        if (ctx.hasUI) ctx.ui.notify(s.stopCap.replace("{n}", String(STOP_MAX)), "warning");
      }
      return undefined;
    }
    const why = await firstBlock("Stop", entries, { session: sessionOf(ctx), stop_hook_active: stopBlocks > 0 });
    if (!why) {
      stopBlocks = 0;
      return undefined;
    }
    stopBlocks++;
    return { entries: [{ type: "custom_message" as const, customType: "eri-hook", content: `[Stop hook] ${why}`, display: true }], continue: true };
  });

  pi.on("session_before_compact", async (e, ctx) => {
    const entries = select("PreCompact");
    if (!entries.length) return undefined;
    const reason = (e as { reason?: string }).reason ?? "manual";
    const why = await firstBlock("PreCompact", entries, { session: sessionOf(ctx), trigger: reason });
    // a compaction that recovers from an overflow cannot be refused: the next request would fail again
    return why && reason !== "overflow" ? { cancel: true } : undefined;
  });

  pi.on("session_shutdown", async (_e, ctx) => {
    const entries = select("SessionEnd");
    if (entries.length) await runAll("SessionEnd", entries, { session: sessionOf(ctx) });
  });

  pi.registerCommand("hooks", {
    description: s.desc,
    handler: async (args, ctx) => {
      const a = args.trim();
      if (a === "reload") {
        const err = reload(ctx.cwd, ctx);
        if (!err) ctx.ui.notify(s.reloaded, "info");
        return;
      }
      if (a === "diff") {
        const d = hooksDiff(o.agentDir, ctx.cwd);
        ctx.ui.notify(d || s.noDiff, "info");
        return;
      }
      if (a === "trust" || a === "untrust") {
        const changed = a === "trust" ? trustHooks(o.agentDir, ctx.cwd) : untrustHooks(o.agentDir, ctx.cwd);
        ctx.ui.notify((changed ? (a === "trust" ? s.trusted : s.untrusted) : a === "trust" ? s.noFile : s.unchanged).replace("{dir}", ctx.cwd), "info");
        reload(ctx.cwd, ctx);
        return;
      }
      const lines: string[] = [];
      for (const ev of HOOK_EVENTS) for (const e of table[ev] ?? []) for (const h of e.hooks) lines.push(`${ev}${e.matcher ? ` [${e.matcher}${e.if ? ` if ${e.if}` : ""}]` : ""}: ${h.command}${h.failClosed ? " (failClosed)" : ""}`);
      ctx.ui.notify(lines.length ? `${s.header}\n${lines.join("\n")}` : s.none.replace("{file}", join(o.agentDir, HOOKS_FILE)), "info");
    },
  });
}

// the CLI turns them on (`hooks: true`); the runner and the default export never do
registerModule({ name: "hooks", phase: "guards", order: 30, install: ({ pi, o, lang, env, agentDir }) => void (o.hooks && installHooks(pi, { lang, agentDir, env })) });
