// SPDX-License-Identifier: MPL-2.0
/**
 * Commands in the background (`bash_bg`, `bash_output`, `bash_stop`, `/jobs`): a dev server, a watcher, a long
 * build run while the model goes on; the model reads the output when it wants it, or waits for a line to appear.
 *
 *  - `bash_bg {command}` starts the command and returns at once with an id. For the person's permissions it IS
 *    `bash`: the policy, the saved rules, the Plan mode's read-only classifier and the hooks all see the command
 *    as a `bash` call (`policyTool`). A web turn can't start one (REMOTE_TURN_TOOLS).
 *  - `bash_output {id, wait_s?, until?}` returns what the command wrote since the last read (a cursor per job);
 *    with `wait_s` it waits up to that long for new output, with `until` (a regular expression) until a line
 *    matches or the command ends: that is the monitor, no polling loop needed.
 *  - `bash_stop {id}` ends the command and its children.
 *
 * The output is kept in a bounded buffer (the newest 256 KB); a read returns at most 30 KB and says when the
 * start was dropped. At most 8 jobs run; they all end with the session. The shell is Pi's own (Git Bash on
 * Windows), and the whole process tree is killed with Pi's `killProcessTree`.
 */
import { spawn, type ChildProcess } from "node:child_process";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { getShellConfig, SHELL_COMMAND_ENV_VAR } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";

export const BG_TOOL = "bash_bg";
export const BG_OUTPUT_TOOL = "bash_output";
export const BG_STOP_TOOL = "bash_stop";
export const BG_TOOLS: readonly string[] = [BG_TOOL, BG_OUTPUT_TOOL, BG_STOP_TOOL];
export const MAX_JOBS = 8;
export const KEEP_BYTES = 256 * 1024;
export const READ_CAP = 30 * 1024;
export const MAX_WAIT_S = 120;

/** The tool the permission layers evaluate: a background command is a `bash` command. */
export const policyTool = (tool: string): string => (tool === BG_TOOL ? "bash" : tool);

export interface ShellSpec {
  shell: string;
  args: string[];
  commandTransport?: "argv" | "stdin" | "env";
}

export type JobStatus = "running" | "exited" | "stopped";

export interface Job {
  id: string;
  command: string;
  pid: number | undefined;
  started: number;
  status: JobStatus;
  exitCode: number | null;
  signal: string | null;
  /** The newest bytes of output (stdout and stderr in order of arrival). */
  buf: string;
  /** Characters dropped from the front of `buf` so far. */
  dropped: number;
  /** Where the next `bash_output` starts, counted in all characters ever written. */
  cursor: number;
  ended?: number;
  error?: string;
}

export interface JobsOptions {
  cwd: string;
  env?: NodeJS.ProcessEnv;
  /** Replaced in tests (default: Pi's own shell, Git Bash on Windows). */
  shell?: () => ShellSpec;
  kill?: (pid: number) => void;
  max?: number;
  keep?: number;
  now?: () => number;
}

/** How the whole tree of a job is ended: a process group on POSIX, `taskkill /T` on Windows. */
export function killPlan(pid: number, platform: NodeJS.Platform = process.platform): { cmd: string; args: string[] } | { group: number } {
  return platform === "win32" ? { cmd: "taskkill", args: ["/pid", String(pid), "/T", "/F"] } : { group: -pid };
}

export function killTree(pid: number): void {
  const k = killPlan(pid);
  if ("group" in k) {
    try {
      process.kill(k.group, "SIGTERM");
    } catch {
      return;
    }
    // what ignores SIGTERM does not outlive it for long
    setTimeout(() => {
      try {
        process.kill(k.group, "SIGKILL");
      } catch {
        // already gone
      }
    }, 2000).unref();
  } else {
    spawn(k.cmd, k.args, { stdio: "ignore", windowsHide: true }).on("error", () => {}).unref();
  }
}

/**
 * The command line a job runs: `shell args… command`, or the command on stdin when the shell asks for it, or in the
 * environment variable `SHELL_COMMAND_ENV_VAR` (Git Bash on Windows: its argv parsing cuts long or multi-line
 * commands; the `args` of the spec already hold the runner that reads the variable, so nothing is appended).
 * `env` is what to add to the job's environment (null when nothing).
 */
export function jobCommand(spec: ShellSpec, command: string): { cmd: string; args: string[]; stdin: string | null; env: Record<string, string> | null } {
  switch (spec.commandTransport) {
    case "stdin":
      return { cmd: spec.shell, args: [...spec.args], stdin: command, env: null };
    case "env":
      return { cmd: spec.shell, args: [...spec.args], stdin: null, env: { [SHELL_COMMAND_ENV_VAR]: command } };
    default:
      return { cmd: spec.shell, args: [...spec.args, command], stdin: null, env: null };
  }
}

export class BackgroundJobs {
  readonly jobs = new Map<string, Job>();
  private procs = new Map<string, ChildProcess>();
  private waiters = new Set<() => void>();
  private n = 0;
  private listeners: ((j: Job) => void)[] = [];
  private o: JobsOptions;
  constructor(o: JobsOptions) {
    this.o = o;
  }

  /** Called when a job ends (the TUI shows a line). */
  onEnd(f: (j: Job) => void): void {
    this.listeners.push(f);
  }

  running(): Job[] {
    return [...this.jobs.values()].filter((j) => j.status === "running");
  }

  start(command: string): Job {
    const max = this.o.max ?? MAX_JOBS;
    if (this.running().length >= max) throw new Error(`already ${max} commands running in the background: stop one (bash_stop) first`);
    const now = this.o.now ?? Date.now;
    const spec = (this.o.shell ?? (() => getShellConfig()))();
    const { cmd, args, stdin, env } = jobCommand(spec, command);
    const job: Job = { id: `j${++this.n}`, command, pid: undefined, started: now(), status: "running", exitCode: null, signal: null, buf: "", dropped: 0, cursor: 0 };
    const p = spawn(cmd, args, {
      cwd: this.o.cwd,
      env: env ? { ...(this.o.env ?? process.env), ...env } : (this.o.env ?? process.env),
      shell: false,
      // its own process group on POSIX so the whole tree can be signalled; Windows kills the tree by pid
      detached: process.platform !== "win32",
      windowsHide: true,
      stdio: [stdin === null ? "ignore" : "pipe", "pipe", "pipe"],
    });
    job.pid = p.pid;
    if (stdin !== null && p.stdin) p.stdin.end(stdin);
    const keep = this.o.keep ?? KEEP_BYTES;
    const add = (d: Buffer) => {
      job.buf += d.toString("utf8");
      if (job.buf.length > keep) {
        const cut = job.buf.length - keep;
        job.buf = job.buf.slice(cut);
        job.dropped += cut;
      }
      this.wake();
    };
    p.stdout?.on("data", add);
    p.stderr?.on("data", add);
    const finish = (code: number | null, signal: string | null, error?: string) => {
      if (job.status !== "running") return;
      job.status = this.stopping.has(job.id) ? "stopped" : "exited";
      job.exitCode = code;
      job.signal = signal;
      job.ended = now();
      if (error) job.error = error;
      this.procs.delete(job.id);
      this.wake();
      for (const f of this.listeners) f(job);
    };
    p.on("error", (e) => finish(null, null, String(e.message)));
    p.on("close", (code, signal) => finish(code, signal));
    this.jobs.set(job.id, job);
    this.procs.set(job.id, p);
    return job;
  }

  private stopping = new Set<string>();

  stop(id: string): Job | null {
    const j = this.jobs.get(id);
    if (!j) return null;
    if (j.status === "running" && j.pid !== undefined) {
      this.stopping.add(id);
      try {
        (this.o.kill ?? killTree)(j.pid);
      } catch {
        this.procs.get(id)?.kill("SIGKILL");
      }
    }
    return j;
  }

  stopAll(): void {
    for (const j of this.running()) this.stop(j.id);
  }

  private wake(): void {
    for (const w of [...this.waiters]) w();
  }

  /** What the job wrote since the last read. `fromStart` re-reads the whole kept buffer. */
  read(id: string, fromStart = false): { text: string; lostBefore: number; job: Job } | null {
    const j = this.jobs.get(id);
    if (!j) return null;
    const total = j.dropped + j.buf.length;
    let from = fromStart ? j.dropped : j.cursor;
    let lost = 0;
    if (from < j.dropped) {
      lost = j.dropped - from;
      from = j.dropped;
    }
    let text = j.buf.slice(from - j.dropped);
    if (text.length > READ_CAP) {
      lost += text.length - READ_CAP;
      text = text.slice(text.length - READ_CAP);
    }
    j.cursor = total;
    return { text, lostBefore: lost, job: j };
  }

  /** Waits until new output, a line matching `until`, the end of the job, `ms` or the signal; returns why. */
  async wait(id: string, ms: number, until?: RegExp, signal?: AbortSignal): Promise<"output" | "match" | "ended" | "timeout" | "aborted"> {
    const j = this.jobs.get(id);
    if (!j) return "ended";
    const start = j.cursor;
    const seen = () => j.dropped + j.buf.length;
    const matched = () => !!until && until.test(j.buf.slice(Math.max(0, start - j.dropped)));
    const state = (): "output" | "match" | "ended" | null => (until ? (matched() ? "match" : j.status !== "running" ? "ended" : null) : seen() > start ? "output" : j.status !== "running" ? "ended" : null);
    const first = state();
    if (first) return first;
    return await new Promise((done) => {
      const finish = (r: "output" | "match" | "ended" | "timeout" | "aborted") => {
        clearTimeout(timer);
        this.waiters.delete(check);
        signal?.removeEventListener("abort", onAbort);
        done(r);
      };
      const check = () => {
        const s = state();
        if (s) finish(s);
      };
      const onAbort = () => finish("aborted");
      const timer = setTimeout(() => finish("timeout"), Math.max(0, ms));
      this.waiters.add(check);
      signal?.addEventListener("abort", onAbort, { once: true });
      if (signal?.aborted) onAbort();
    });
  }
}

const D = {
  it: { bg: "Avvia un comando in background", out: "Output di un comando in background", stop: "Ferma un comando in background", jobs: "Comandi in background: elenco, /jobs kill ID, /jobs out ID" },
  en: { bg: "Start a command in the background", out: "Output of a background command", stop: "Stop a background command", jobs: "Background commands: list, /jobs kill ID, /jobs out ID" },
} as const;

const S = {
  it: { none: "Nessun comando in background.", ended: "Comando in background finito: {id} (codice {code}) {cmd}", unknown: "nessun comando {id}", running: "in corso", exited: "finito (codice {code})", stopped: "fermato" },
  en: { none: "No background commands.", ended: "Background command finished: {id} (exit {code}) {cmd}", unknown: "no command {id}", running: "running", exited: "exited (code {code})", stopped: "stopped" },
} as const;

const fill = (s: string, p: Record<string, string | number | null>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));
const clip = (s: string, n = 80) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

export function jobLine(j: Job, lang: Lang, now = Date.now()): string {
  const s = S[lang];
  const st = j.status === "running" ? s.running : j.status === "stopped" ? s.stopped : fill(s.exited, { code: j.exitCode ?? j.signal ?? "?" });
  const secs = Math.round(((j.ended ?? now) - j.started) / 1000);
  return `${j.id}  ${st}  ${secs}s  ${clip(j.command.replace(/\s+/g, " "))}`;
}

export function installBackground(pi: ExtensionAPI, o: { lang: Lang; jobs?: (cwd: string) => BackgroundJobs }): void {
  const s = S[o.lang];
  const d = D[o.lang];
  let jobs: BackgroundJobs | null = null;
  const get = (ctx: ExtensionContext): BackgroundJobs => {
    if (jobs) return jobs;
    jobs = o.jobs ? o.jobs(ctx.cwd) : new BackgroundJobs({ cwd: ctx.cwd });
    jobs.onEnd((j) => {
      if (ctx.mode === "tui") ctx.ui.notify(fill(s.ended, { id: j.id, code: j.exitCode ?? j.signal ?? "?", cmd: clip(j.command, 60) }), "info");
      status(ctx);
    });
    return jobs;
  };
  const status = (ctx: ExtensionContext) => {
    if (ctx.mode !== "tui" || !jobs) return;
    const n = jobs.running().length;
    ctx.ui.setStatus("eri.jobs", n ? `bg: ${n}` : undefined);
  };
  const text = (t: string, isError = false, details: Record<string, unknown> = {}) => ({ content: [{ type: "text" as const, text: t }], details, ...(isError ? { isError: true } : {}) });
  const report = (j: Job, out: string, lost: number, why: string) => {
    const head = j.status === "running" ? `[${j.id} running]` : `[${j.id} ${j.status === "stopped" ? "stopped" : `exited with code ${j.exitCode ?? j.signal ?? "?"}`}${j.error ? `: ${j.error}` : ""}]`;
    const cut = lost ? `[${lost} characters of older output not shown]\n` : "";
    return `${head}${why === "timeout" ? " (no new output in time)" : ""}\n${cut}${out || "(no new output)"}`;
  };

  pi.on("session_shutdown", () => {
    jobs?.stopAll();
  });

  pi.registerTool({
    name: BG_TOOL,
    label: "Bash (background)",
    description: `${d.bg}: a dev server, a watcher, a long build, anything you do not want to wait for. Returns an id at once; read the output with ${BG_OUTPUT_TOOL}, end it with ${BG_STOP_TOOL}. It has the same permissions as bash. For a command that finishes quickly use bash.`,
    promptSnippet: `${BG_TOOL}: run a long or never-ending command in the background; ${BG_OUTPUT_TOOL} reads it, ${BG_STOP_TOOL} ends it`,
    parameters: { type: "object", properties: { command: { type: "string", description: "The shell command" } }, required: ["command"], additionalProperties: false } as never,
    executionMode: "sequential",
    async execute(_id: string, params: unknown, _signal: unknown, _u: unknown, ctx: ExtensionContext) {
      const command = String((params as { command?: unknown })?.command ?? "").trim();
      if (!command) return text("command is required", true);
      try {
        const j = get(ctx).start(command);
        status(ctx);
        return text(`Started ${j.id}${j.pid ? ` (pid ${j.pid})` : ""}. Read it with ${BG_OUTPUT_TOOL} {id:"${j.id}"} (wait_s / until to wait for a line), end it with ${BG_STOP_TOOL}.`, false, { id: j.id });
      } catch (e) {
        return text(String((e as Error).message ?? e), true);
      }
    },
  } as never);

  pi.registerTool({
    name: BG_OUTPUT_TOOL,
    label: "Background output",
    description: `${d.out}: what it wrote since your last read, and whether it is still running. wait_s (up to ${MAX_WAIT_S}) waits for new output; until (a regular expression, e.g. "listening on|ready|error") waits until a line matches or the command ends. Without them it returns at once.`,
    promptSnippet: `${BG_OUTPUT_TOOL}: read a background command's new output (wait_s, until to wait for it)`,
    parameters: {
      type: "object",
      properties: {
        id: { type: "string", description: "The id from bash_bg (omit to list the commands)" },
        wait_s: { type: "number", description: `Seconds to wait for new output, 0-${MAX_WAIT_S}` },
        until: { type: "string", description: "Regular expression: wait until the output matches it or the command ends" },
        all: { type: "boolean", description: "Re-read everything still kept, not only the new output" },
      },
      additionalProperties: false,
    } as never,
    executionMode: "sequential",
    async execute(_id: string, params: unknown, signal: AbortSignal | undefined, _u: unknown, ctx: ExtensionContext) {
      const p = (params ?? {}) as { id?: string; wait_s?: number; until?: string; all?: boolean };
      const js = get(ctx);
      if (!p.id) return text(js.jobs.size ? [...js.jobs.values()].map((j) => jobLine(j, o.lang)).join("\n") : s.none);
      if (!js.jobs.has(p.id)) return text(fill(s.unknown, { id: p.id }), true);
      let re: RegExp | undefined;
      if (p.until) {
        try {
          re = new RegExp(p.until, "m");
        } catch {
          return text(`until: not a valid regular expression: ${p.until}`, true);
        }
      }
      const ms = Math.min(Math.max(Number(p.wait_s) || (re ? 30 : 0), 0), MAX_WAIT_S) * 1000;
      const why = ms ? await js.wait(p.id, ms, re, signal) : "output";
      const r = js.read(p.id, !!p.all)!;
      status(ctx);
      return text(report(r.job, r.text, r.lostBefore, why), false, { id: p.id, status: r.job.status, why });
    },
  } as never);

  pi.registerTool({
    name: BG_STOP_TOOL,
    label: "Stop background command",
    description: `${d.stop} and everything it started. Returns its last output.`,
    promptSnippet: `${BG_STOP_TOOL}: end a background command`,
    parameters: { type: "object", properties: { id: { type: "string" } }, required: ["id"], additionalProperties: false } as never,
    executionMode: "sequential",
    async execute(_id: string, params: unknown, _signal: unknown, _u: unknown, ctx: ExtensionContext) {
      const id = String((params as { id?: unknown })?.id ?? "");
      const js = get(ctx);
      const j = js.stop(id);
      if (!j) return text(fill(s.unknown, { id }), true);
      await js.wait(id, 3000, undefined);
      const r = js.read(id)!;
      status(ctx);
      return text(report(r.job, r.text, r.lostBefore, "ended"), false, { id, status: r.job.status });
    },
  } as never);

  pi.registerCommand("jobs", {
    description: d.jobs,
    handler: async (args, ctx) => {
      const js = get(ctx);
      const [verb, id] = args.trim().split(/\s+/);
      if (verb === "kill" && id) {
        ctx.ui.notify(js.stop(id) ? `${id}: stop` : fill(s.unknown, { id }), "info");
        return;
      }
      if (verb === "out" && id) {
        const r = js.read(id, true);
        ctx.ui.notify(r ? `${jobLine(r.job, o.lang)}\n${r.text.slice(-4000)}` : fill(s.unknown, { id }), "info");
        return;
      }
      ctx.ui.notify(js.jobs.size ? [...js.jobs.values()].map((j) => jobLine(j, o.lang)).join("\n") : s.none, "info");
    },
  });
}
