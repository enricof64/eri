// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Sub-agents: the `task` tool hands a piece of work to a CHILD `eri` that runs
 * in its own process, its own context window and its own (unsaved) session,
 * and returns only its final answer. The parent's context stays small, and
 * several children can work in parallel (investigations, a review while the
 * parent keeps going).
 *
 * Adapted from the `subagent` example of Pi (MIT, earendil-works/pi, see
 * THIRD_PARTY_NOTICES.md): same idea (a child process in JSON mode, agents as
 * markdown files with frontmatter), rewritten around ERI's permissions:
 *
 *  - a child can never do more than the parent could. It starts with the
 *    parent's CURRENT mode (read-only agents: always Plan). It runs headless,
 *    so whatever would need a yes is refused and says so; it cannot ask;
 *  - a child starts with the exfiltration guard on when the parent has read
 *    the Brain's private data (ERI_STARTS_PRIVATE);
 *  - a child has no `task` tool (ERI_SUBAGENT_DEPTH), no mirror, no advisor;
 *  - agents of a project (`.eri/agents`) are prompts written by the repository:
 *    never loaded unless the person trusts that folder in `<agentDir>/subagents.json`.
 */
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { killTree } from "./proc.ts";
import { fireSubagentStop } from "./hooks.ts";
import { DEFAULT_MAX_MINUTES, JobRegistry, describeJob, resumeBrief, writeBackgroundSettings } from "./subagent-jobs.ts";
import { trustedProjects, trustedRootsFor } from "./trust.ts";
export { trustedProjects };
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { parseFrontmatter } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import type { PermissionMode } from "./policy.ts";
import { isRole, type RoleName, type Roles } from "./roles.ts";
import { createWorktree, finishWorktree } from "./worktree.ts";

export const MAX_PARALLEL = 8;
export const CONCURRENCY = 4;
export const OUTPUT_CAP = 50 * 1024;
// fileURLToPath, not `.pathname`: a folder with a space is `%20` there, and a Windows drive is `/C:/…`
export const BUILTIN_AGENTS_DIR = fileURLToPath(new URL("../agents", import.meta.url));

export interface AgentDef {
  name: string;
  description: string;
  tools: string[] | null;
  model?: string;
  /** The profile's model for this job (SPEC §670) when the agent names no `model` itself: plan, execute or review. */
  role?: RoleName;
  /** Only reads: runs in Plan mode whatever the parent's mode is. */
  readonly: boolean;
  prompt: string;
  source: "builtin" | "user" | "project" | "claude";
}

function parseAgent(file: string, source: AgentDef["source"]): AgentDef | null {
  try {
    const { frontmatter: f, body } = parseFrontmatter<Record<string, unknown>>(readFileSync(file, "utf8"));
    if (typeof f.name !== "string" || !/^[A-Za-z0-9_-]{1,40}$/.test(f.name) || typeof f.description !== "string") return null;
    const tools = typeof f.tools === "string" ? f.tools.split(",").map((s) => s.trim()).filter(Boolean) : Array.isArray(f.tools) ? f.tools.map(String) : null;
    return { name: f.name, description: f.description, tools: tools?.length ? tools : null, model: typeof f.model === "string" ? f.model : undefined, role: typeof f.role === "string" && isRole(f.role) ? f.role : undefined, readonly: f.readonly === true || f.readonly === "true", prompt: body.trim(), source };
  } catch {
    return null;
  }
}

function readDir(dir: string, source: AgentDef["source"]): AgentDef[] {
  try {
    return readdirSync(dir).filter((n) => n.endsWith(".md")).sort().map((n) => parseAgent(join(dir, n), source)).filter((a): a is AgentDef => !!a);
  } catch {
    return [];
  }
}

const CLAUDE_TOOLS: Record<string, string> = { read: "read", grep: "grep", glob: "find", ls: "ls", bash: "bash", edit: "edit", write: "write", multiedit: "edit" };

/**
 * A Claude Code agent file (`.claude/agents/*.md`): the same frontmatter, with Claude's own tool names (Read, Grep, Glob, Bash…)
 * mapped to eri's and the ones eri has no equivalent for dropped; its `model` (sonnet, opus, inherit…) names nothing in eri's
 * registry, so it is ignored: the child runs on the parent's model. An agent whose tools are all read-only is read-only.
 */
export function adaptClaudeAgent(a: AgentDef): AgentDef {
  const mapped = a.tools ? [...new Set(a.tools.map((t) => CLAUDE_TOOLS[t.toLowerCase()]).filter((t): t is string => !!t))] : null;
  const tools = mapped?.length ? mapped : null;
  const readonly = a.readonly || (!!tools && !tools.some((t) => ["bash", "edit", "write"].includes(t)));
  return { ...a, tools, model: undefined, readonly, source: "claude" };
}

/** Built-in agents, then the user's (same name replaces), then the project's only if trusted. */
export function loadAgents(agentDir: string, cwd: string, builtin = BUILTIN_AGENTS_DIR): AgentDef[] {
  const by = new Map<string, AgentDef>();
  for (const a of readDir(builtin, "builtin")) by.set(a.name, a);
  for (const a of readDir(join(agentDir, "agents"), "user")) by.set(a.name, a);
  const here = resolve(cwd);
  if (trustedRootsFor(agentDir, here).length) {
    // Claude Code's `.claude/agents` first, eri's own `.eri/agents` replace a same name; both only for a trusted folder
    for (const a of readDir(join(here, ".claude", "agents"), "project")) by.set(a.name, adaptClaudeAgent(a));
    for (const a of readDir(join(here, ".eri", "agents"), "project")) by.set(a.name, a);
  }
  return [...by.values()];
}

/** The mode a child starts with: never wider than the parent's current one. */
export function childAccess(parent: PermissionMode, agent: AgentDef): PermissionMode {
  return agent.readonly ? "plan" : parent;
}

interface TaskItem {
  agent?: string;
  task: string;
  /** Run in its own git worktree and branch (SPEC §669). */
  worktree?: boolean;
}

/** The parent's own gate for the `task` call: null = allowed, else the reason it is blocked. */
export function taskBlock(input: Record<string, unknown>, mode: PermissionMode, agents: readonly AgentDef[]): string | null {
  const items = taskItems(input);
  if (!items.length) return "task: give `task`, or `tasks`";
  for (const it of items) {
    const a = agents.find((x) => x.name === (it.agent ?? "worker"));
    if (!a) return `task: unknown agent "${it.agent}" (${agents.map((x) => x.name).join(", ")})`;
    if (mode === "plan" && !a.readonly) return `Plan mode: agent "${a.name}" can change things; use a read-only one (${agents.filter((x) => x.readonly).map((x) => x.name).join(", ")}) or switch the mode`;
  }
  return null;
}

export function taskItems(input: Record<string, unknown>): TaskItem[] {
  const one = (x: unknown): TaskItem | null => {
    const o = (x ?? {}) as Record<string, unknown>;
    return typeof o.task === "string" && o.task.trim() ? { agent: typeof o.agent === "string" && o.agent ? o.agent : undefined, task: o.task, worktree: o.worktree === true || (o.worktree === undefined && input.worktree === true) } : null;
  };
  if (Array.isArray(input.tasks) && input.tasks.length) return input.tasks.slice(0, MAX_PARALLEL).map(one).filter((x): x is TaskItem => !!x);
  const s = one(input);
  return s ? [s] : [];
}

/** The model a child starts with: the agent's own, else its role's in the profile, else the parent's current one. */
export function childModel(agent: AgentDef, parent: { provider: string; id: string } | undefined, roles?: Roles): { provider: string; id: string } | undefined {
  if (!parent) return undefined;
  const id = agent.model ? undefined : roles?.[agent.role ?? "execute"];
  return { provider: parent.provider, id: id ?? parent.id };
}

export interface ChildOptions {
  cwd: string;
  agent: AgentDef;
  task: string;
  access: PermissionMode;
  model?: { provider: string; id: string };
  env: NodeJS.ProcessEnv;
  profile?: string;
  private: boolean;
  signal?: AbortSignal;
  /** Called with the name of each tool the child starts. */
  onTool?: (name: string) => void;
  /** The program to run: default this very `eri` (node + argv[1]). */
  command?: { cmd: string; args: string[] };
}

export interface ChildResult {
  ok: boolean;
  text: string;
  turns: number;
  tools: number;
}

export function childArgs(o: Pick<ChildOptions, "agent" | "access" | "model" | "task">, promptFile: string | null): string[] {
  const a = ["-p", "--mode", "json", "--no-session", "--access", o.access];
  const m = o.agent.model ? { provider: o.model?.provider, id: o.agent.model } : o.model;
  if (m?.provider) a.push("--provider", m.provider);
  if (m?.id) a.push("--model", m.id);
  if (o.agent.tools) a.push("--tools", o.agent.tools.join(","));
  if (promptFile) a.push("--append-system-prompt", promptFile);
  a.push(`Task: ${o.task}`);
  return a;
}

export function childEnv(o: Pick<ChildOptions, "env" | "profile" | "private">): NodeJS.ProcessEnv {
  const e: NodeJS.ProcessEnv = { ...o.env, ERI_NO_SYNC: "1", ERI_NO_ADVISOR: "1", ERI_SUBAGENT_DEPTH: "1", ERI_NO_UPDATE_CHECK: "1" };
  delete e.ERI_STARTS_PRIVATE;
  if (o.private) e.ERI_STARTS_PRIVATE = "1";
  // never the token: the child reads the 0600 credentials file itself (same agent dir and profile); an ERI_TOKEN already in the parent's env is inherited as is
  if (o.profile) e.ERI_PROFILE = o.profile;
  return e;
}

export async function runChild(o: ChildOptions): Promise<ChildResult> {
  let dir: string | null = null;
  let promptFile: string | null = null;
  if (o.agent.prompt) {
    dir = mkdtempSync(join(tmpdir(), "eri-agent-"));
    promptFile = join(dir, `${basename(o.agent.name)}.md`);
    writeFileSync(promptFile, o.agent.prompt, { mode: 0o600 });
  }
  try {
    const cmd = o.command ?? { cmd: process.execPath, args: [process.argv[1]] };
    const args = [...cmd.args, ...childArgs(o, promptFile)];
    return await new Promise<ChildResult>((done) => {
      const res: ChildResult = { ok: true, text: "", turns: 0, tools: 0 };
      let err = "";
      let stop = "";
      const p = spawn(cmd.cmd, args, { cwd: o.cwd, shell: false, stdio: ["ignore", "pipe", "pipe"], env: childEnv(o) });
      let buf = "";
      const line = (l: string) => {
        let ev: any;
        try {
          ev = JSON.parse(l);
        } catch {
          return;
        }
        if (ev.type === "tool_execution_start" && ev.toolName) {
          res.tools++;
          o.onTool?.(String(ev.toolName));
        }
        if (ev.type === "message_end" && ev.message?.role === "assistant") {
          res.turns++;
          const t = (ev.message.content ?? []).filter((c: any) => c.type === "text").map((c: any) => c.text).join("\n");
          if (t.trim()) res.text = t;
          stop = ev.message.stopReason ?? "";
          if (ev.message.errorMessage) err = ev.message.errorMessage;
        }
      };
      p.stdout.on("data", (d) => {
        buf += d.toString();
        const ls = buf.split("\n");
        buf = ls.pop() ?? "";
        ls.forEach(line);
      });
      p.stderr.on("data", (d) => {
        if (err.length < 4000) err += d.toString();
      });
      let aborted = false;
      const kill = () => {
        aborted = true;
        p.kill("SIGTERM");
        // on Windows SIGTERM is a hard kill of the child only: its own shell commands go with taskkill /T
        if (p.pid && process.platform === "win32") killTree(p.pid);
        else setTimeout(() => p.kill("SIGKILL"), 5000).unref();
      };
      if (o.signal) o.signal.aborted ? kill() : o.signal.addEventListener("abort", kill, { once: true });
      p.on("error", (e) => {
        res.ok = false;
        res.text = String(e.message);
        done(res);
      });
      p.on("close", (code) => {
        if (buf.trim()) line(buf);
        res.ok = code === 0 && !aborted && stop !== "error" && stop !== "aborted";
        if (aborted) res.text = "(stopped)";
        else if (!res.ok || !res.text) res.text = (res.text || err.trim() || "(no output)").slice(0, 2000);
        done(res);
      });
    });
  } finally {
    if (dir) rmSync(dir, { recursive: true, force: true });
  }
}

export function capOutput(s: string): string {
  return Buffer.byteLength(s) <= OUTPUT_CAP ? s : `${Buffer.from(s).subarray(0, OUTPUT_CAP).toString("utf8")}\n[output cut at ${OUTPUT_CAP / 1024} KB]`;
}

async function pool<T, R>(items: T[], n: number, fn: (x: T, i: number) => Promise<R>): Promise<R[]> {
  const out = new Array<R>(items.length);
  let next = 0;
  await Promise.all(
    Array.from({ length: Math.min(n, items.length) }, async () => {
      for (;;) {
        const i = next++;
        if (i >= items.length) return;
        out[i] = await fn(items[i], i);
      }
    }),
  );
  return out;
}

const D = {
  it: "Delega un lavoro a un agente figlio, in una sessione separata con il suo contesto; torna solo la sua risposta finale.",
  en: "Delegate a self-contained piece of work to a child agent in a separate session with its own context; only its final answer comes back.",
};

export interface SubagentOptions {
  lang: Lang;
  agentDir: string;
  /** The parent's current permission mode. */
  mode: () => PermissionMode;
  /** The parent has read private Brain data in this session. */
  isPrivate: () => boolean;
  profile?: string;
  env?: NodeJS.ProcessEnv;
  /** Models by role from the profile. */
  roles?: Roles;
  /** The person's own commit trailers (profile): put on the commit of a worktree's leftovers. */
  commitTrailers?: readonly string[];
  /** Replaced in tests. */
  run?: typeof runChild;
}

/** The agents of this install, for the approvals gate (same discovery as the tool). */
export function installSubagents(pi: ExtensionAPI, o: SubagentOptions): { gate: (input: Record<string, unknown>, cwd: string) => string | null } {
  const env = o.env ?? process.env;
  const run = o.run ?? runChild;
  const agents = (cwd: string) => loadAgents(o.agentDir, cwd);
  const jobs = new JobRegistry(join(o.agentDir, "subagent-jobs"));
  pi.registerTool({
    name: "task",
    label: "Task",
    description: `${D.en} One call: {agent, task}; several at once: {tasks:[{agent, task}]} (they run in parallel, up to ${MAX_PARALLEL}). The child sees nothing of this conversation: write a complete brief (goal, files, what to return). It has the permissions you have now and cannot ask for more. Agents: ${agents(process.cwd()).map((a) => `${a.name} (${a.description})`).join("; ")}. Default agent: worker.`,
    parameters: {
      type: "object",
      properties: {
        agent: { type: "string", description: "Agent name (default worker)" },
        task: { type: "string", description: "A complete, self-contained brief" },
        tasks: { type: "array", description: "Several independent briefs, run in parallel", items: { type: "object", properties: { agent: { type: "string" }, task: { type: "string" }, worktree: { type: "boolean" } }, required: ["task"] } },
        background: { type: "boolean", description: "Start the job(s) and return at once with ids; read them later with task_result. Works only when the person turned background sub-agents on (/subagents on); otherwise the call says so." },
        resume: { type: "string", description: "The id of a FINISHED background job: a new agent gets its brief and answer plus your `task` as the follow-up." },
        worktree: { type: "boolean", description: "Give each agent that changes files its own git worktree and branch (from HEAD, without your uncommitted changes); you merge the branch afterwards. Use it when several agents edit the same repository at once." },
      },
    } as never,
    async execute(_id: string, params: Record<string, unknown>, signal: AbortSignal | undefined, onUpdate: any, ctx: any) {
      const list = agents(ctx.cwd);
      const mode = o.mode();
      const why = taskBlock(params, mode, list);
      if (why) return { content: [{ type: "text", text: why }], details: {}, isError: true } as never;
      let items = taskItems(params);
      const bg = params.background === true;
      const resumeId = typeof params.resume === "string" ? params.resume : "";
      if (resumeId) {
        const prev = jobs.get(resumeId);
        if (!prev || prev.status === "running") return { content: [{ type: "text", text: `task: no finished job ${resumeId}` }], details: {}, isError: true } as never;
        if (items.length !== 1) return { content: [{ type: "text", text: "task: resume takes one `task` (the follow-up)" }], details: {}, isError: true } as never;
        items = [{ agent: items[0].agent ?? prev.agent, task: resumeBrief(prev, items[0].task), worktree: items[0].worktree }];
      }
      // every item names an agent that exists (also after a resume, whose agent comes from the job)
      const why2 = taskBlock({ tasks: items }, mode, list);
      if (why2) return { content: [{ type: "text", text: why2 }], details: {}, isError: true } as never;
      const runItem = async (it: TaskItem, tag: string, signal: AbortSignal | undefined, onTool: (n: string) => void) => {
        const agent = list.find((x) => x.name === (it.agent ?? "worker"))!;
        let wt: ReturnType<typeof createWorktree> | null = null;
        if (it.worktree && !agent.readonly) {
          wt = createWorktree(ctx.cwd, agent.name, { agentDir: o.agentDir, env });
          if (typeof wt === "string") return { tag, r: { ok: false, text: `worktree: ${wt}`, turns: 0, tools: 0 } as ChildResult, wtText: "" };
        }
        const r = await run({
          cwd: wt ? wt.dir : ctx.cwd,
          agent,
          task: it.task,
          access: childAccess(o.mode(), agent),
          model: childModel(agent, ctx.model, o.roles),
          env,
          profile: o.profile,
          private: o.isPrivate(),
          signal,
          onTool,
        });
        const stopWhy = await fireSubagentStop({ agent: agent.name, task: it.task, ok: r.ok, text: r.text });
        if (stopWhy) r.text = `${r.text}\n[SubagentStop hook] ${stopWhy}`;
        const wtText = wt ? finishWorktree(wt, { task: it.task, trailers: o.commitTrailers, env }).text : "";
        return { tag, r, wtText };
      };
      if (bg) {
        const settings = jobs.settings(o.agentDir, env);
        const blocked = jobs.canStart(settings);
        if (blocked) return { content: [{ type: "text", text: `task: ${blocked}` }], details: {}, isError: true } as never;
        // never more jobs in one call than the limit leaves room for
        const room = settings.maxParallel - jobs.running().length;
        if (items.length > room) return { content: [{ type: "text", text: `task: ${items.length} jobs asked, room for ${room} (limit ${settings.maxParallel})` }], details: {}, isError: true } as never;
        const minutes = Math.max(1, Number(env.ERI_SUBAGENT_MAX_MIN) || DEFAULT_MAX_MINUTES);
        const started: string[] = [];
        for (const it of items) {
          const ac = new AbortController();
          const agentName = it.agent ?? "worker";
          const job = jobs.start(agentName, it.task, minutes, () => ac.abort());
          started.push(`${job.id} (${agentName})`);
          void runItem(it, job.id, ac.signal, () => {}).then(({ r, wtText }) => {
            const rec = jobs.finish(job.id, { ok: r.ok, text: `${capOutput(r.text)}${wtText ? `\n${wtText}` : ""}`, turns: r.turns, tools: r.tools });
            if (rec && rec.status !== "killed") {
              ctx.ui?.notify?.(`Background sub-agent ${rec.id} ${rec.status}: ${describeJob(rec)}`, rec.status === "done" ? "info" : "warning");
              // the model sees it on its next turn; nothing is started by it
              try {
                void pi.sendMessage({ customType: "eri-subagent", content: `[background sub-agent ${rec.id} ${rec.status}] Read it with task_result {id: "${rec.id}"}.`, display: false }, { deliverAs: "nextTurn" });
              } catch {
                // no way to queue a message: task_result still answers
              }
            }
          });
        }
        return { content: [{ type: "text", text: `Started in the background: ${started.join(", ")}. They keep running while you work; read each with task_result {id}. Do not wait for them in a loop: finish other work first, then collect. At most ${settings.maxParallel} run at once.` }], details: { summary: `${started.length} background` } } as never;
      }
      const running = new Map<number, string>();
      const show = () => onUpdate?.({ content: [{ type: "text", text: [...running.values()].join("\n") || "…" }], details: {} });
      const results = await pool(items, CONCURRENCY, async (it, i) => {
        const agent = list.find((x) => x.name === (it.agent ?? "worker"))!;
        const tag = `${agent.name}${items.length > 1 ? ` #${i + 1}` : ""}`;
        running.set(i, `${tag}: starting`);
        show();
        return runItem(it, tag, signal, (n) => {
          running.set(i, `${tag}: ${n}`);
          show();
        });
      });
      const text = results.map(({ tag, r, wtText }) => `${items.length > 1 || !r.ok ? `## ${tag}${r.ok ? "" : " (failed)"}\n` : ""}${capOutput(r.text)}${wtText ? `\n${wtText}` : ""}`).join("\n\n");
      const done = results.map(({ tag, r }) => `${tag}: ${r.turns} turns, ${r.tools} tools`).join(" · ");
      return { content: [{ type: "text", text }], details: { summary: done }, isError: results.every(({ r }) => !r.ok) } as never;
    },
  });
  // the results of background jobs
  pi.registerTool({
    name: "task_result",
    label: "Task result",
    description: "The state and final answer of a background sub-agent started with task {background: true} (or the list of them with no id). It never waits: a job still running says so.",
    parameters: { type: "object", properties: { id: { type: "string", description: "Job id; omit to list" } } } as never,
    async execute(_id: string, params: Record<string, unknown>) {
      const id = typeof params.id === "string" ? params.id : "";
      if (!id) {
        const all = jobs.list();
        return { content: [{ type: "text", text: all.length ? all.map((j) => describeJob(j)).join("\n") : "no background jobs in this session" }], details: {} } as never;
      }
      const j = jobs.get(id);
      if (!j) return { content: [{ type: "text", text: `task_result: no job ${id}` }], details: {}, isError: true } as never;
      const head = describeJob(j);
      return { content: [{ type: "text", text: j.status === "running" ? `${head}\nstill running: do other work first, check again later (do not poll in a loop)` : `${head}\n\n${j.result ?? "(no output)"}` }], details: {} } as never;
    },
  });
  pi.on("session_shutdown", () => {
    jobs.killAll();
  });
  const T = {
    it: { desc: "Sub-agenti in background: /subagents [on|off|max N|default on|off [N]], /agents [kill ID]", status: "Sub-agenti in background: {s}, massimo {n} insieme. Job: {j}.", on: "acceso", off: "spento", saved: "Salvato come predefinito: {s}, massimo {n}.", killed: "Fermato {id}.", nojob: "Nessun job {id} in corso." },
    en: { desc: "Background sub-agents: /subagents [on|off|max N|default on|off [N]], /agents [kill ID]", status: "Background sub-agents: {s}, at most {n} at once. Jobs: {j}.", on: "on", off: "off", saved: "Saved as the default: {s}, at most {n}.", killed: "Stopped {id}.", nojob: "No running job {id}." },
  }[o.lang];
  pi.registerCommand("subagents", {
    description: T.desc,
    handler: async (args, ctx) => {
      const [w, x, y] = args.trim().split(/\s+/);
      const cur = jobs.settings(o.agentDir, env);
      if (w === "on" || w === "off") jobs.override.enabled = w === "on";
      else if (w === "max" && Number(x) >= 1) jobs.override.maxParallel = Number(x);
      else if (w === "default" && (x === "on" || x === "off")) {
        const n = y ? Number(y) : cur.maxParallel;
        writeBackgroundSettings(o.agentDir, { enabled: x === "on", maxParallel: n });
        ctx.ui.notify(T.saved.replace("{s}", x === "on" ? T.on : T.off).replace("{n}", String(Math.min(8, Math.max(1, n || 2)))), "info");
        return;
      }
      const now = jobs.settings(o.agentDir, env);
      ctx.ui.notify(T.status.replace("{s}", now.enabled ? T.on : T.off).replace("{n}", String(now.maxParallel)).replace("{j}", String(jobs.running().length)), "info");
    },
  });
  pi.registerCommand("agents", {
    description: T.desc,
    handler: async (args, ctx) => {
      const [w, id] = args.trim().split(/\s+/);
      if (w === "kill" && id) {
        ctx.ui.notify((jobs.kill(id, "stopped by the person") ? T.killed : T.nojob).replace("{id}", id), "info");
        return;
      }
      const all = jobs.list();
      ctx.ui.notify(all.length ? all.map((j) => describeJob(j)).join("\n") : "—", "info");
    },
  });
  return { gate: (input, cwd) => taskBlock(input, o.mode(), agents(cwd)) };
}

export function subagentsAvailable(env: NodeJS.ProcessEnv): boolean {
  return !((Number(env.ERI_SUBAGENT_DEPTH) || 0) >= 1) && existsSync(BUILTIN_AGENTS_DIR);
}
