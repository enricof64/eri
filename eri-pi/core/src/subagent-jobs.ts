// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Background sub-agents (SPEC §798): `task` with `background: true` returns at once with a job id and the child keeps running.
 *
 * OFF BY DEFAULT, opt-in by the person only, never by the model: `/subagents on` (this session), `/subagents default on`
 * (written to `<agentDir>/subagents.json`, which the policy keeps out of the model's reach) or `ERI_SUBAGENTS_BACKGROUND=1`.
 * The reason is the 14/09 episode, a delegation loop that ran for three hours: so there are hard caps, all of them here:
 *   - parallelism: `maxParallel` running jobs, default 2, configurable 1..8 (`/subagents max N`, the file, `ERI_SUBAGENTS_MAX`);
 *   - total: MAX_JOBS_PER_SESSION jobs started in one session;
 *   - time: a job is killed after `ERI_SUBAGENT_MAX_MIN` minutes (default 30);
 *   - depth: unchanged, a child never has the `task` tool (subagentsAvailable);
 *   - a session that ends kills every job (session_shutdown), so no orphan outlives it.
 * State of each job is kept on disk (`<agentDir>/subagent-jobs/<id>.json`, 0600, pruned after 7 days) so `task_result` and
 * `/agents` still answer after the tool call returned. A child session is not resumable (`--no-session`): «resume» starts a new
 * child with the previous brief, the previous answer and the follow-up.
 */
import { mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { randomBytes } from "node:crypto";

export const MAX_JOBS_PER_SESSION = 20;
export const DEFAULT_MAX_PARALLEL = 2;
export const DEFAULT_MAX_MINUTES = 30;
const KEEP_DAYS = 7;

export interface BackgroundSettings {
  enabled: boolean;
  maxParallel: number;
}

const clampN = (n: unknown, d: number) => (typeof n === "number" && Number.isFinite(n) ? Math.min(8, Math.max(1, Math.floor(n))) : d);

/** File + environment; the session override (`/subagents on|off|max N`) is applied by the caller on top. */
export function readBackgroundSettings(agentDir: string, env: NodeJS.ProcessEnv = process.env): BackgroundSettings {
  let enabled = false;
  let max = DEFAULT_MAX_PARALLEL;
  try {
    const j = JSON.parse(readFileSync(join(agentDir, "subagents.json"), "utf8")) as { background?: { enabled?: unknown; maxParallel?: unknown } };
    enabled = j.background?.enabled === true;
    max = clampN(j.background?.maxParallel, DEFAULT_MAX_PARALLEL);
  } catch {
    // no file: off, 2
  }
  if (env.ERI_SUBAGENTS_BACKGROUND === "1") enabled = true;
  if (env.ERI_SUBAGENTS_BACKGROUND === "0") enabled = false;
  if (env.ERI_SUBAGENTS_MAX) max = clampN(Number(env.ERI_SUBAGENTS_MAX), max);
  return { enabled, maxParallel: max };
}

/** `/subagents default on|off [N]`: persists the setting, keeping the other keys of the file. */
export function writeBackgroundSettings(agentDir: string, s: BackgroundSettings): void {
  const file = join(agentDir, "subagents.json");
  let raw: Record<string, unknown> = {};
  try {
    raw = JSON.parse(readFileSync(file, "utf8")) as Record<string, unknown>;
  } catch {
    raw = {};
  }
  raw.background = { enabled: s.enabled, maxParallel: clampN(s.maxParallel, DEFAULT_MAX_PARALLEL) };
  mkdirSync(agentDir, { recursive: true });
  const tmp = `${file}.tmp-${process.pid}`;
  writeFileSync(tmp, `${JSON.stringify(raw, null, 2)}\n`, { mode: 0o600 });
  renameSync(tmp, file);
}

export type JobStatus = "running" | "done" | "failed" | "killed";

export interface JobRecord {
  id: string;
  agent: string;
  task: string;
  status: JobStatus;
  startedAt: number;
  endedAt?: number;
  result?: string;
  turns?: number;
  tools?: number;
}

export interface StartedJob {
  id: string;
  /** Aborts the child. */
  abort: () => void;
}

export class JobRegistry {
  private jobs = new Map<string, JobRecord>();
  private aborts = new Map<string, () => void>();
  private timers = new Map<string, ReturnType<typeof setTimeout>>();
  private started = 0;
  /** The person's choice for this session; null = what the file and the environment say. */
  override: { enabled?: boolean; maxParallel?: number } = {};

  private readonly dir: string;
  private readonly now: () => number;

  constructor(dir: string, now: () => number = Date.now) {
    this.dir = dir;
    this.now = now;
    this.prune();
  }

  private file(id: string) {
    return join(this.dir, `${id}.json`);
  }

  private save(j: JobRecord): void {
    try {
      mkdirSync(this.dir, { recursive: true, mode: 0o700 });
      const tmp = `${this.file(j.id)}.tmp-${process.pid}`;
      writeFileSync(tmp, JSON.stringify(j), { mode: 0o600 });
      renameSync(tmp, this.file(j.id));
    } catch {
      // a read-only home: the job still runs and answers from memory
    }
  }

  private prune(): void {
    try {
      for (const f of readdirSync(this.dir)) {
        if (!f.endsWith(".json")) continue;
        const p = join(this.dir, f);
        if (this.now() - statSync(p).mtimeMs > KEEP_DAYS * 86400_000) rmSync(p, { force: true });
      }
    } catch {
      // no directory yet
    }
  }

  settings(agentDir: string, env: NodeJS.ProcessEnv): BackgroundSettings {
    const base = readBackgroundSettings(agentDir, env);
    return { enabled: this.override.enabled ?? base.enabled, maxParallel: this.override.maxParallel !== undefined ? clampN(this.override.maxParallel, base.maxParallel) : base.maxParallel };
  }

  running(): JobRecord[] {
    return [...this.jobs.values()].filter((j) => j.status === "running");
  }

  /** Null when one more job may start now, else why not. */
  canStart(s: BackgroundSettings): string | null {
    if (!s.enabled) return "background sub-agents are off: only the person turns them on (/subagents on)";
    if (this.running().length >= s.maxParallel) return `${this.running().length} background sub-agents already running (limit ${s.maxParallel}); wait for one to finish (task_result) or ask the person to raise it (/subagents max N)`;
    if (this.started >= MAX_JOBS_PER_SESSION) return `this session already started ${MAX_JOBS_PER_SESSION} background sub-agents`;
    return null;
  }

  start(agent: string, task: string, minutes: number, abort: () => void): StartedJob {
    const id = `j${randomBytes(3).toString("hex")}`;
    const rec: JobRecord = { id, agent, task, status: "running", startedAt: this.now() };
    this.jobs.set(id, rec);
    this.aborts.set(id, abort);
    this.started++;
    this.save(rec);
    // the wall clock: a job that never ends is killed, whatever it is doing
    const t = setTimeout(() => this.kill(id, `time limit of ${minutes} min`), minutes * 60_000);
    t.unref?.();
    this.timers.set(id, t);
    return { id, abort };
  }

  finish(id: string, r: { ok: boolean; text: string; turns: number; tools: number }): JobRecord | undefined {
    const j = this.jobs.get(id);
    if (!j) return undefined;
    clearTimeout(this.timers.get(id));
    this.timers.delete(id);
    this.aborts.delete(id);
    if (j.status === "running") j.status = r.ok ? "done" : "failed";
    j.endedAt = this.now();
    j.result = j.status === "killed" ? j.result : r.text;
    j.turns = r.turns;
    j.tools = r.tools;
    this.save(j);
    return j;
  }

  kill(id: string, why = "killed"): boolean {
    const j = this.jobs.get(id);
    if (!j || j.status !== "running") return false;
    j.status = "killed";
    j.result = `(${why})`;
    this.aborts.get(id)?.();
    return true;
  }

  killAll(): number {
    let n = 0;
    for (const j of this.running()) if (this.kill(j.id, "session ended")) n++;
    return n;
  }

  get(id: string): JobRecord | undefined {
    const m = this.jobs.get(id);
    if (m) return m;
    try {
      return JSON.parse(readFileSync(this.file(id), "utf8")) as JobRecord;
    } catch {
      return undefined;
    }
  }

  list(): JobRecord[] {
    return [...this.jobs.values()];
  }
}

export function describeJob(j: JobRecord, now = Date.now()): string {
  const secs = Math.round(((j.endedAt ?? now) - j.startedAt) / 1000);
  return `${j.id} ${j.agent} [${j.status}] ${secs}s${j.turns !== undefined ? ` · ${j.turns} turns, ${j.tools} tools` : ""} — ${j.task.replace(/\s+/g, " ").slice(0, 80)}`;
}

/** The brief of a «resume»: the child session is not kept, so the new one is told what happened. */
export function resumeBrief(prev: JobRecord, followUp: string): string {
  return `You continue a job that an earlier agent started and finished. You have no memory of it: this is all of it.\n\n## The earlier brief\n${prev.task}\n\n## The earlier answer (${prev.status})\n${(prev.result ?? "(none)").slice(0, 20000)}\n\n## Now\n${followUp}`;
}
