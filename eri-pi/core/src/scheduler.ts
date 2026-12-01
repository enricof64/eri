// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `/loop` and `/schedule` inside a session (SPEC §802): run a prompt again on a timer, like Claude Code's `/loop`.
 *
 *   /loop 10m check the CI of the open PR and tell me when it is green
 *   /loop                       list what is active        /loop stop [ID|all]
 *   /schedule in 30m remind me to push     /schedule daily 09:00 summarise yesterday's commits
 *
 * What keeps it harmless (the 14/09 loop of three hours is the reason for every line):
 *   - the PERSON types it; the model has no tool to start one, so nothing schedules itself;
 *   - at most MAX_ACTIVE (3) at once, an interval of at least 1 minute (so a loop is one turn per minute at the most);
 *   - a run is skipped, not queued, while the agent is busy or the person has typed something waiting;
 *   - a loop stops after `ERI_LOOP_MAX_RUNS` runs (default 24); `/schedule in` runs once; `daily` is capped by the same limit;
 *   - never in Bypass mode (a run is refused and the schedule stopped) and never without a terminal;
 *   - everything ends with the session: nothing is stored, nothing is re-armed at the next start.
 * The prompt is sent as the person's own message, so it goes through the permissions like anything they type.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { registerModule } from "./registry.ts";

export const MAX_ACTIVE = 3;
export const MIN_INTERVAL_MS = 60_000;
export const MAX_INTERVAL_MS = 24 * 3600_000;
export const DEFAULT_MAX_RUNS = 24;

/** `90s`→refused (under a minute), `10m`, `2h`, `1d`; null when it is not an interval. */
export function parseInterval(s: string): number | null {
  const m = /^(\d{1,4})\s*(s|m|h|d)$/i.exec(s.trim());
  if (!m) return null;
  const n = Number(m[1]);
  const ms = n * { s: 1000, m: 60_000, h: 3600_000, d: 86400_000 }[m[2].toLowerCase() as "s" | "m" | "h" | "d"];
  return ms > 0 ? ms : null;
}

/** Milliseconds from `now` to the next HH:MM (today if still ahead, else tomorrow). */
export function msUntilDaily(hh: number, mm: number, now: Date): number {
  const t = new Date(now);
  t.setHours(hh, mm, 0, 0);
  if (t.getTime() <= now.getTime()) t.setDate(t.getDate() + 1);
  return t.getTime() - now.getTime();
}

export type Spec = { kind: "every"; ms: number; prompt: string } | { kind: "in"; ms: number; prompt: string } | { kind: "daily"; hh: number; mm: number; prompt: string };

export function parseLoop(args: string): Spec | string {
  const m = /^(\S+)\s+([\s\S]+)$/.exec(args.trim());
  if (!m) return "usage";
  const ms = parseInterval(m[1]);
  if (ms === null) return "interval";
  if (ms < MIN_INTERVAL_MS) return "tooShort";
  if (ms > MAX_INTERVAL_MS) return "tooLong";
  return { kind: "every", ms, prompt: m[2].trim() };
}

export function parseSchedule(args: string): Spec | string {
  const t = /^daily\s+(\d{1,2}):(\d{2})\s+([\s\S]+)$/i.exec(args.trim());
  if (t) {
    const hh = Number(t[1]);
    const mm = Number(t[2]);
    return hh > 23 || mm > 59 ? "time" : { kind: "daily", hh, mm, prompt: t[3].trim() };
  }
  const i = /^in\s+(\S+)\s+([\s\S]+)$/i.exec(args.trim());
  if (i) {
    const ms = parseInterval(i[1]);
    if (ms === null) return "interval";
    if (ms < MIN_INTERVAL_MS) return "tooShort";
    if (ms > MAX_INTERVAL_MS) return "tooLong";
    return { kind: "in", ms, prompt: i[2].trim() };
  }
  return "usage";
}

export interface Timers {
  set: (fn: () => void, ms: number) => unknown;
  clear: (h: unknown) => void;
  now: () => Date;
}
const realTimers: Timers = { set: (fn, ms) => { const t = setTimeout(fn, ms); t.unref?.(); return t; }, clear: (h) => clearTimeout(h as NodeJS.Timeout), now: () => new Date() };

export interface Job {
  id: string;
  spec: Spec;
  runs: number;
  handle: unknown;
}

export interface FireCtx {
  /** The agent has nothing running and nothing queued. */
  idle: () => boolean;
  /** The permission mode now. */
  mode: () => string;
  send: (prompt: string) => void;
  say: (text: string, level: "info" | "warning") => void;
}

const T = {
  it: {
    usageLoop: "uso: /loop 10m <richiesta> · /loop · /loop stop [ID|all]  (intervallo da 1m a 24h)",
    usageSchedule: "uso: /schedule in 30m <richiesta> · /schedule daily 09:00 <richiesta>",
    interval: "intervallo non valido: usa 10m, 2h, 1d",
    tooShort: "intervallo troppo corto: almeno 1m",
    tooLong: "intervallo troppo lungo: al massimo 24h",
    time: "orario non valido (HH:MM)",
    max: "Già {n} attivi: ferma uno con /loop stop ID.",
    started: "Avviato {what}. Massimo {runs} esecuzioni; finisce comunque con la sessione.",
    none: "Nessun loop attivo.",
    stopped: "Fermato {id}.",
    stoppedAll: "Fermati tutti ({n}).",
    nojob: "Nessun {id} attivo.",
    bypass: "{id} fermato: in modalità Bypass non parto da solo.",
    done: "{id} concluso dopo {runs} esecuzioni.",
    skipped: "{id}: salto questa volta, l'agente è occupato.",
    noTerminal: "Servono un terminale e una sessione interattiva.",
    every: "ogni {t}",
    in: "una volta tra {t}",
    daily: "ogni giorno alle {t}",
    descLoop: "Ripeti una richiesta ogni tot: /loop 10m <richiesta>",
    descSchedule: "Pianifica una richiesta: /schedule in 30m … · /schedule daily 09:00 …",
  },
  en: {
    usageLoop: "usage: /loop 10m <request> · /loop · /loop stop [ID|all]  (interval from 1m to 24h)",
    usageSchedule: "usage: /schedule in 30m <request> · /schedule daily 09:00 <request>",
    interval: "not a valid interval: use 10m, 2h, 1d",
    tooShort: "interval too short: at least 1m",
    tooLong: "interval too long: 24h at most",
    time: "not a valid time (HH:MM)",
    max: "{n} already active: stop one with /loop stop ID.",
    started: "Started {what}. At most {runs} runs; it also ends with the session.",
    none: "No loop active.",
    stopped: "Stopped {id}.",
    stoppedAll: "Stopped all ({n}).",
    nojob: "No active {id}.",
    bypass: "{id} stopped: I do not start by myself in Bypass mode.",
    done: "{id} finished after {runs} runs.",
    skipped: "{id}: skipping this time, the agent is busy.",
    noTerminal: "A terminal and an interactive session are needed.",
    every: "every {t}",
    in: "once in {t}",
    daily: "every day at {t}",
    descLoop: "Repeat a request on a timer: /loop 10m <request>",
    descSchedule: "Schedule a request: /schedule in 30m … · /schedule daily 09:00 …",
  },
} as const;

const fmt = (ms: number) => (ms % 86400_000 === 0 ? `${ms / 86400_000}d` : ms % 3600_000 === 0 ? `${ms / 3600_000}h` : `${Math.round(ms / 60_000)}m`);

export class Scheduler {
  private jobs = new Map<string, Job>();
  private seq = 0;
  readonly maxRuns: number;
  private readonly lang: Lang;
  private readonly fire: () => FireCtx;
  private readonly timers: Timers;
  constructor(lang: Lang, fire: () => FireCtx, env: NodeJS.ProcessEnv = process.env, timers: Timers = realTimers) {
    this.lang = lang;
    this.fire = fire;
    this.timers = timers;
    this.maxRuns = Math.max(1, Math.min(200, Number(env.ERI_LOOP_MAX_RUNS) || DEFAULT_MAX_RUNS));
  }

  list(): Job[] {
    return [...this.jobs.values()];
  }

  describe(j: Job): string {
    const s = T[this.lang];
    const when = j.spec.kind === "every" ? s.every.replace("{t}", fmt(j.spec.ms)) : j.spec.kind === "in" ? s.in.replace("{t}", fmt(j.spec.ms)) : s.daily.replace("{t}", `${String(j.spec.hh).padStart(2, "0")}:${String(j.spec.mm).padStart(2, "0")}`);
    return `${j.id} ${when}: ${j.spec.prompt.replace(/\s+/g, " ").slice(0, 70)} (${j.runs}/${j.spec.kind === "in" ? 1 : this.maxRuns})`;
  }

  /** Starts a job; a string is the refusal (already translated). */
  start(spec: Spec): Job | string {
    const s = T[this.lang];
    if (this.jobs.size >= MAX_ACTIVE) return s.max.replace("{n}", String(this.jobs.size));
    const job: Job = { id: `L${++this.seq}`, spec, runs: 0, handle: undefined };
    this.jobs.set(job.id, job);
    this.arm(job);
    return job;
  }

  private delay(j: Job): number {
    return j.spec.kind === "daily" ? msUntilDaily(j.spec.hh, j.spec.mm, this.timers.now()) : j.spec.ms;
  }

  private arm(j: Job): void {
    j.handle = this.timers.set(() => this.tick(j), this.delay(j));
  }

  private tick(j: Job): void {
    if (!this.jobs.has(j.id)) return;
    const f = this.fire();
    const s = T[this.lang];
    if (f.mode() === "bypass") {
      this.stop(j.id);
      f.say(s.bypass.replace("{id}", j.id), "warning");
      return;
    }
    if (!f.idle()) {
      f.say(s.skipped.replace("{id}", j.id), "info");
      // a one-shot is not lost: it tries again in a minute; a repeating one just waits for its next turn
      if (j.spec.kind === "in") j.handle = this.timers.set(() => this.tick(j), MIN_INTERVAL_MS);
      else this.arm(j);
      return;
    }
    j.runs++;
    f.send(j.spec.prompt);
    if (j.spec.kind === "in" || j.runs >= this.maxRuns) {
      if (j.spec.kind !== "in" || j.runs > 0) f.say(s.done.replace("{id}", j.id).replace("{runs}", String(j.runs)), "info");
      this.stop(j.id);
      return;
    }
    this.arm(j);
  }

  stop(id: string): boolean {
    const j = this.jobs.get(id);
    if (!j) return false;
    this.timers.clear(j.handle);
    this.jobs.delete(id);
    return true;
  }

  stopAll(): number {
    const n = this.jobs.size;
    for (const id of [...this.jobs.keys()]) this.stop(id);
    return n;
  }
}

export function installScheduler(pi: ExtensionAPI, o: { lang: Lang; mode?: () => string; env?: NodeJS.ProcessEnv; timers?: Timers }): Scheduler {
  const s = T[o.lang];
  let last: ExtensionContext | undefined;
  const sched = new Scheduler(
    o.lang,
    () => ({
      idle: () => !!last && last.isIdle() && !last.hasPendingMessages(),
      mode: () => o.mode?.() ?? "ask",
      send: (p) => pi.sendUserMessage(p),
      say: (t, l) => last?.ui.notify(t, l),
    }),
    o.env,
    o.timers,
  );
  const guard = (ctx: ExtensionContext): boolean => {
    last = ctx;
    if (ctx.mode !== "tui" || !ctx.hasUI) {
      ctx.ui.notify(s.noTerminal, "warning");
      return false;
    }
    return true;
  };
  const begin = (spec: Spec | string, ctx: ExtensionContext, usage: string) => {
    if (typeof spec === "string") {
      ctx.ui.notify(spec === "usage" ? usage : s[spec as "interval" | "tooShort" | "tooLong" | "time"], "warning");
      return;
    }
    if (o.mode?.() === "bypass") {
      ctx.ui.notify(s.bypass.replace("{id}", "/loop"), "warning");
      return;
    }
    const j = sched.start(spec);
    if (typeof j === "string") ctx.ui.notify(j, "warning");
    else ctx.ui.notify(s.started.replace("{what}", sched.describe(j)).replace("{runs}", String(j.spec.kind === "in" ? 1 : sched.maxRuns)), "info");
  };
  pi.registerCommand("loop", {
    description: s.descLoop,
    handler: async (args, ctx) => {
      if (!guard(ctx)) return;
      const a = args.trim();
      if (!a) {
        ctx.ui.notify(sched.list().length ? sched.list().map((j) => sched.describe(j)).join("\n") : s.none, "info");
        return;
      }
      const stop = /^stop(?:\s+(\S+))?$/i.exec(a);
      if (stop) {
        const id = stop[1];
        if (!id || id === "all") ctx.ui.notify(s.stoppedAll.replace("{n}", String(sched.stopAll())), "info");
        else ctx.ui.notify((sched.stop(id) ? s.stopped : s.nojob).replace("{id}", id), "info");
        return;
      }
      begin(parseLoop(a), ctx, s.usageLoop);
    },
  });
  pi.registerCommand("schedule", {
    description: s.descSchedule,
    handler: async (args, ctx) => {
      if (!guard(ctx)) return;
      begin(parseSchedule(args), ctx, s.usageSchedule);
    },
  });
  pi.on("session_shutdown", () => {
    sched.stopAll();
  });
  return sched;
}

registerModule({ name: "scheduler", phase: "session", order: 50, install: ({ pi, lang, env, mode }) => void installScheduler(pi, { lang, env, mode }) });
