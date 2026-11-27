/**
 * Hooks: shell commands the PERSON configures, run on Pi's events, like
 * Claude Code's (PreToolUse, PostToolUse, UserPromptSubmit, SessionStart,
 * SessionEnd). The idea is shared with the community's `pi-yaml-hooks` (MIT);
 * the code is ours so that hooks sit under ERI's policy.
 *
 * Where the config lives: ONLY in the user's agent directory, never in the
 * workspace. A project may be a fresh clone and the model may write inside it:
 * hooks read from the project would be arbitrary shell without an approval.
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
 */
import { spawn } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { policyTool } from "./background.ts";

export const HOOK_EVENTS = ["PreToolUse", "PostToolUse", "UserPromptSubmit", "SessionStart", "SessionEnd"] as const;
export type HookEvent = (typeof HOOK_EVENTS)[number];

export interface HookCommand {
  command: string;
  /** Seconds; default 10, max 120. */
  timeout?: number;
  /** A failing or timed-out hook blocks the call (PreToolUse); default fail open. */
  failClosed?: boolean;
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

const num = (v: unknown, d: number) => (typeof v === "number" && Number.isFinite(v) ? v : d);

function cleanTable(raw: unknown): HookTable {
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
        .map((h) => ({ command: h.command, timeout: Math.min(120, Math.max(1, num(h.timeout, 10))), failClosed: h.failClosed === true }));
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

/** The hooks of this project: the user's global ones, then those keyed to the project's path. Never reads the workspace. */
export function loadHooks(agentDir: string, cwd: string): { table: HookTable; error?: string } {
  const file = join(agentDir, HOOKS_FILE);
  if (!existsSync(file)) return { table: {} };
  let raw: Record<string, unknown>;
  try {
    raw = JSON.parse(readFileSync(file, "utf8")) as Record<string, unknown>;
  } catch (e) {
    return { table: {}, error: `${HOOKS_FILE}: ${(e as Error).message}` };
  }
  const table = cleanTable(raw.hooks);
  const projects = (raw.projects && typeof raw.projects === "object" ? raw.projects : {}) as Record<string, { hooks?: unknown }>;
  const here = resolve(cwd).replace(/\/+$/, "");
  for (const [p, v] of Object.entries(projects)) {
    if (resolve(p).replace(/\/+$/, "") !== here) continue;
    const extra = cleanTable(v?.hooks);
    for (const ev of HOOK_EVENTS) if (extra[ev]) table[ev] = [...(table[ev] ?? []), ...extra[ev]!];
  }
  return { table };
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
        if (child.pid && process.platform !== "win32") process.kill(-child.pid, "SIGKILL");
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

const T = {
  it: { desc: "Hook: elenco (e /hooks reload)", none: "Nessun hook. Si configurano in {file} (vedi README).", header: "Hook attivi:", reloaded: "Hook ricaricati.", bad: "hooks.json non valido: {e}" },
  en: { desc: "Hooks: list (and /hooks reload)", none: "No hooks. Configure them in {file} (see the README).", header: "Active hooks:", reloaded: "Hooks reloaded.", bad: "Invalid hooks.json: {e}" },
} as const;

export interface HooksOptions {
  lang: Lang;
  agentDir: string;
  env?: NodeJS.ProcessEnv;
}

export function installHooks(pi: ExtensionAPI, o: HooksOptions): void {
  const s = T[o.lang];
  const env = o.env ?? process.env;
  let table: HookTable = {};
  let cwd = process.cwd();
  let sessionId = "";
  const sessionOf = (ctx: ExtensionContext) => {
    try {
      return ctx.sessionManager.getSessionId();
    } catch {
      return sessionId;
    }
  };
  const reload = (c: string, ctx?: ExtensionContext): string | undefined => {
    cwd = c;
    const r = loadHooks(o.agentDir, c);
    table = r.table;
    if (r.error && ctx?.hasUI) ctx.ui.notify(s.bad.replace("{e}", r.error), "warning");
    return r.error;
  };
  const runAll = async (ev: HookEvent, entries: HookEntry[], payload: Record<string, unknown>): Promise<HookRun[]> => {
    const runs: HookRun[] = [];
    for (const e of entries) for (const h of e.hooks) runs.push(await runHook(h, { event: ev, cwd, ...payload }, cwd, env));
    return runs;
  };
  const select = (ev: HookEvent, tool = "", input: Record<string, unknown> = {}) =>
    (table[ev] ?? []).filter((e) => (ev === "PreToolUse" || ev === "PostToolUse" ? matches(e, tool, input) : true));

  // before the approvals: a hook that blocks spares the person the question; it never answers it
  pi.on("session_start", async (_e, ctx) => {
    reload(ctx.cwd, ctx);
    sessionId = sessionOf(ctx);
    const entries = select("SessionStart");
    if (!entries.length) return;
    const runs = await runAll("SessionStart", entries, { session: sessionId });
    const text = runs.filter((r) => r.ok).map((r) => r.stdout.trim()).filter(Boolean).join("\n");
    if (text) pendingContext.push(text);
  });
  const pendingContext: string[] = [];

  pi.on("before_agent_start", async (e, ctx) => {
    const prompt = (e as { prompt?: string }).prompt;
    const parts = pendingContext.splice(0);
    const entries = prompt === undefined ? [] : select("UserPromptSubmit");
    if (entries.length) {
      const runs = await runAll("UserPromptSubmit", entries, { session: sessionOf(ctx), prompt });
      for (const r of runs) if (r.ok && r.stdout.trim()) parts.push(r.stdout.trim());
    }
    if (!parts.length) return undefined;
    return { message: { customType: "eri-hook", content: parts.join("\n\n"), display: false } };
  });

  pi.on("tool_call", async (e, ctx) => {
    const input = (e.input ?? {}) as Record<string, unknown>;
    const entries = select("PreToolUse", policyTool(e.toolName), input);
    for (const entry of entries) {
      for (const h of entry.hooks) {
        const r = await runHook(h, { event: "PreToolUse", cwd, session: sessionOf(ctx), tool: e.toolName, input }, cwd, env);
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
    await runAll("PostToolUse", entries, { session: sessionOf(ctx), tool: toolName, input, isError: e.isError, output: text });
    return undefined;
  });

  pi.on("session_shutdown", async (_e, ctx) => {
    const entries = select("SessionEnd");
    if (entries.length) await runAll("SessionEnd", entries, { session: sessionOf(ctx) });
  });

  pi.registerCommand("hooks", {
    description: s.desc,
    handler: async (args, ctx) => {
      if (args.trim() === "reload") {
        const err = reload(ctx.cwd, ctx);
        if (!err) ctx.ui.notify(s.reloaded, "info");
        return;
      }
      const lines: string[] = [];
      for (const ev of HOOK_EVENTS) for (const e of table[ev] ?? []) for (const h of e.hooks) lines.push(`${ev}${e.matcher ? ` [${e.matcher}${e.if ? ` if ${e.if}` : ""}]` : ""}: ${h.command}${h.failClosed ? " (failClosed)" : ""}`);
      ctx.ui.notify(lines.length ? `${s.header}\n${lines.join("\n")}` : s.none.replace("{file}", join(o.agentDir, HOOKS_FILE)), "info");
    },
  });
}
