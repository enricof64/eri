// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The session mirror (design 2026-11-16 §3; SPEC §253): the `eri` CLI uploads
 * its own sessions, READ-ONLY, so the person sees them in ERI Chat/Code.
 *
 * Installed ONLY by the CLI (`createEriExtension({ sync })`): the default
 * export and the runner's `pi -e` never mirror anything.
 *
 * Properties, each tested:
 *   - only sessions on the `eri` provider (their content already went through
 *     the person's own server); never print/json/rpc mode unless `--ci`;
 *   - opt-out per folder (`.eri/no-sync`), per machine (`eri sync pause|disable`),
 *     exclude globs in `sync.json`;
 *   - everything redacted before it is built into an event (redact.ts, events.ts);
 *   - the server's `last_seq` is the cursor: idempotent, resumable, offline-safe,
 *     with no second plaintext queue on disk;
 *   - a session that existed before sync started is not backfilled;
 *   - bounded timeouts, no redirects, failures are swallowed (a mirror must
 *     never break a session).
 */
import { randomUUID } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { hostname } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { gitInfo } from "../project.ts";
import { EventBuilder, mirrorable, type EntryLike, type MirrorEvent } from "./events.ts";
import { Redactor } from "./redact.ts";

export interface SyncState {
  machineId: string;
  machineName: string;
  /** The person ran `eri sync enable`: nothing is mirrored before (opt-in, owner decision 2026-11-16). */
  optedIn?: boolean;
  paused?: boolean;
  disabled?: boolean;
  noticeShown?: boolean;
  /** Folders (absolute, or `~/…`) whose sessions, and those under them, are never mirrored. */
  exclude?: string[];
  ci?: boolean;
  /** `eri sync purge` ran at this time (seconds): older events are never uploaded again. */
  purgedAt?: number;
}

const stateFile = (dir: string) => join(dir, "sync.json");

export function readSyncState(dir: string, env: NodeJS.ProcessEnv = process.env): SyncState {
  let raw: Partial<SyncState> = {};
  try {
    raw = JSON.parse(readFileSync(stateFile(dir), "utf8")) as Partial<SyncState>;
  } catch {
    // first run
  }
  return {
    machineId: typeof raw.machineId === "string" && raw.machineId ? raw.machineId : randomUUID(),
    machineName: typeof raw.machineName === "string" && raw.machineName ? raw.machineName : (env.ERI_DEVICE_NAME || hostname()).slice(0, 60),
    optedIn: raw.optedIn === true,
    paused: raw.paused === true,
    disabled: raw.disabled === true,
    noticeShown: raw.noticeShown === true,
    exclude: Array.isArray(raw.exclude) ? raw.exclude.filter((x): x is string => typeof x === "string").slice(0, 100) : [],
    ci: raw.ci === true,
    purgedAt: typeof raw.purgedAt === "number" ? raw.purgedAt : undefined,
  };
}

export function writeSyncState(dir: string, s: SyncState): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const tmp = `${stateFile(dir)}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(s, null, 2)}\n`, { mode: 0o600 });
  chmodSync(tmp, 0o600);
  renameSync(tmp, stateFile(dir));
}

export interface SyncOptions {
  server: string;
  token: string;
  /** The agent dir (state, baselines). */
  dir: string;
  env: NodeJS.ProcessEnv;
  /** The environment as it was BEFORE `ERI_TOKEN` was removed (secret values to redact). */
  secrets?: readonly string[];
  version: string;
  /** `eri --ticket ID`: labels the mirrored session (SPEC §482). */
  ticket?: string;
  lang?: "it" | "en";
  fetch?: typeof fetch;
  /** Wait for the first flush at shutdown at most this long. */
  shutdownMs?: number;
  /** Least gap between flushes at a turn's end (default 10 s); the end of the run and the shutdown always flush. */
  minIntervalMs?: number;
  /** SPEC §771: asked at every turn's end; a number (ms) overrides `minIntervalMs`, `undefined` leaves it. Remote control shortens it while someone watches. */
  gapMs?: () => number | undefined;
}

const BATCH = 100;
const TIMEOUT_MS = 8000;

/** Is this folder one the person opted out of? `.eri/no-sync` anywhere up to the git root, or an exclude glob. */
export function folderExcluded(cwd: string, state: SyncState, home: string): boolean {
  let d = resolve(cwd);
  for (let i = 0; i < 8; i++) {
    if (existsSync(join(d, ".eri", "no-sync"))) return true;
    if (existsSync(join(d, ".git"))) break;
    const up = dirname(d);
    if (up === d) break;
    d = up;
  }
  const abs = resolve(cwd);
  return (state.exclude ?? []).some((g) => {
    const p = resolve(g.startsWith("~/") ? join(home, g.slice(2)) : g);
    return abs === p || abs.startsWith(p + "/");
  });
}

export class SyncClient {
  private o: SyncOptions;
  constructor(o: SyncOptions) {
    this.o = o;
  }

  private get f(): typeof fetch {
    return this.o.fetch ?? fetch;
  }

  private async call(method: string, path: string, body?: unknown): Promise<Response> {
    return this.f(`${this.o.server.replace(/\/+$/, "")}${path}`, {
      method,
      headers: { authorization: `Bearer ${this.o.token}`, "content-type": "application/json", accept: "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(TIMEOUT_MS),
      redirect: "error",
    });
  }

  /** Does the server mirror sessions at all? null = could not tell. */
  async enabled(): Promise<boolean | null> {
    try {
      const r = await this.call("GET", "/v1/code/cli/sync/config");
      if (r.status === 404) return false;
      if (!r.ok) return null;
      const d = (await r.json()) as { enabled?: unknown };
      return d.enabled === true;
    } catch {
      return null;
    }
  }

  async lastSeq(sid: string): Promise<number | null> {
    try {
      const r = await this.call("GET", `/v1/code/cli/ingest/${encodeURIComponent(sid)}`);
      if (!r.ok) return null;
      const d = (await r.json()) as { last_seq?: unknown };
      return typeof d.last_seq === "number" && Number.isFinite(d.last_seq) ? d.last_seq : null;
    } catch {
      return null;
    }
  }

  async upload(sid: string, session: Record<string, unknown>, events: unknown[]): Promise<{ lastSeq: number } | "paused" | null> {
    try {
      const r = await this.call("POST", `/v1/code/cli/ingest/${encodeURIComponent(sid)}`, { session, events });
      if (r.status === 401 || r.status === 403 || r.status === 404) return "paused";
      if (!r.ok) return null;
      const d = (await r.json()) as { last_seq?: unknown };
      // a hostile answer: never trust a cursor that goes weird (non-number)
      return typeof d.last_seq === "number" && Number.isFinite(d.last_seq) ? { lastSeq: d.last_seq } : null;
    } catch {
      return null;
    }
  }

  async purge(): Promise<number | null> {
    try {
      const r = await this.call("DELETE", "/v1/code/cli/ingest");
      if (!r.ok) return null;
      const d = (await r.json()) as { deleted?: unknown };
      return typeof d.deleted === "number" ? d.deleted : 0;
    } catch {
      return null;
    }
  }
}

const NOTICE = {
  it: "ERI mirror: le sessioni di questo terminale sono copiate in sola lettura sul tuo server ERI, cosi' le vedi in ERI Chat. I segreti noti sono oscurati qui prima dell'invio (e' un controllo euristico, non una garanzia). Spegni: `eri sync disable`, `eri sync pause`, o un file `.eri/no-sync` nella cartella. Cancella tutto: `eri sync purge`.",
  en: "ERI mirror: this terminal's sessions are copied read-only to your ERI server so you see them in ERI Chat. Known secrets are masked here before sending (a heuristic, not a guarantee). Turn off: `eri sync disable`, `eri sync pause`, or a `.eri/no-sync` file in the folder. Delete everything: `eri sync purge`.",
};

export function installSync(pi: ExtensionAPI, o: SyncOptions): { idle: () => Promise<void> } {
  const client = new SyncClient(o);
  const home = o.env.HOME || "";
  const minGap = () => o.gapMs?.() ?? o.minIntervalMs ?? 10_000;
  let serverOn: boolean | null | undefined;
  let busy: Promise<void> = Promise.resolve();
  let sid = "";
  let sentSeq: number | null = null;
  let stopped = false;
  let preexisting = 0;
  let lastAt = 0;
  let builder: EventBuilder | null = null;
  let noticed = false;

  const status = (ctx: ExtensionContext, text: string | undefined) => {
    if (ctx.mode === "tui") ctx.ui.setStatus("eri-sync", text);
  };

  const newBuilder = (ctx: ExtensionContext) =>
    new EventBuilder(new Redactor({ cwd: ctx.cwd, env: o.env, secrets: [o.token, ...(o.secrets ?? [])], agentDir: o.dir, home }));

  /** The consent notice: shown once, in the terminal, just before the first thing is ever uploaded. */
  function notice(ctx: ExtensionContext, state: SyncState): boolean {
    if (noticed || state.noticeShown) return false;
    noticed = true;
    if (ctx.mode === "tui") ctx.ui.notify(NOTICE[o.lang ?? "en"], "info");
    writeSyncState(o.dir, { ...state, noticeShown: true });
    return ctx.mode === "tui";
  }

  async function flush(ctx: ExtensionContext, final = false): Promise<void> {
    if (stopped) return;
    const state = readSyncState(o.dir, o.env);
    if (!state.optedIn || state.disabled) return status(ctx, undefined);      // opt-in: nothing without `eri sync enable`
    if (state.paused) return status(ctx, "sync ◌ (paused)");
    if (ctx.mode !== "tui" && !state.ci) return;
    if (ctx.model?.provider !== "eri") return;
    if (folderExcluded(ctx.cwd, state, home)) return status(ctx, "sync ◌ (folder opted out)");
    serverOn ??= await client.enabled();
    if (serverOn !== true) {
      if (serverOn === null) serverOn = undefined; // could not tell: try again next time
      return;
    }
    const sm = ctx.sessionManager;
    const id = sm.getSessionId();
    if (id !== sid || !builder) {
      sid = id;
      sentSeq = null;
      builder = newBuilder(ctx);
    }
    builder.add(mirrorable(sm.getEntries() as unknown as EntryLike[]));
    if (sentSeq === null) {
      const remote = await client.lastSeq(sid);
      if (remote === null) return status(ctx, "sync ○");
      if (remote >= 0) sentSeq = remote;
      else {
        // first sight of this session: what it already held was never mirrored (no backfill)
        let b = readBaseline(o.dir, sid);
        if (b === null) {
          b = preexisting;
          mkdirSync(join(o.dir, "sync"), { recursive: true, mode: 0o700 });
          writeFileSync(join(o.dir, "sync", `${sid}.json`), JSON.stringify({ baseline: b }), { mode: 0o600 });
        }
        sentSeq = b - 1;
      }
    }
    const from = sentSeq ?? -1;
    let pending = builder.events.filter((e) => e.seq > from && e.ts >= (state.purgedAt ?? 0));
    if (pending.length === 0 && !final) return;
    if (notice(ctx, state)) return; // first time: the notice comes first, the first upload at the next flush
    const header = sm.getHeader?.() as { timestamp?: string } | undefined;
    const rd = builder.redactor;
    const meta = {
      machine_name: o.env.ERI_DEVICE_NAME || state.machineName,
      title: rd.text(sm.getSessionName?.() ?? "") || undefined,
      cwd: rd.path(ctx.cwd),
      project: projectOf(ctx.cwd, rd),
      model: ctx.model?.id ? rd.text(ctx.model.id) : undefined,
      eri_version: o.version,
      ticket: o.ticket,
      started: header?.timestamp ? Date.parse(header.timestamp) / 1000 : undefined,
      ended: final ? Date.now() / 1000 : undefined,
    };
    do {
      const batch = takeBatch(pending);
      const r = await client.upload(sid, meta, batch);
      if (r === "paused") {
        stopped = true;
        return status(ctx, "sync ✗ (server refused; run `eri login`)");
      }
      if (r === null) return status(ctx, "sync ○");
      sentSeq = Math.max(sentSeq ?? -1, batch.length ? batch[batch.length - 1].seq : r.lastSeq);
      pending = pending.slice(batch.length);
    } while (pending.length > 0);
    status(ctx, "sync ●");
  }

  const run = (ctx: ExtensionContext, final = false) => {
    lastAt = Date.now();
    busy = busy.then(() => flush(ctx, final)).catch(() => undefined);
    return busy;
  };

  pi.on("session_start", (_e, ctx) => {
    sid = "";
    sentSeq = null;
    builder = null;
    serverOn = undefined;
    // whatever the session holds NOW (a `-c`/`-r` start reports reason "startup" too) was never mirrored:
    // remember how many events it makes. A truly new session holds nothing.
    try {
      const b = newBuilder(ctx);
      b.add(mirrorable(ctx.sessionManager.getEntries() as unknown as EntryLike[]));
      preexisting = b.events.length;
      builder = b;
      sid = ctx.sessionManager.getSessionId();
    } catch {
      preexisting = 0;
    }
  });
  // debounced: not on every tool round; the end of the run and the shutdown always flush
  pi.on("turn_end", (_e, ctx) => {
    if (Date.now() - lastAt >= minGap()) void run(ctx);
  });
  pi.on("agent_end", (_e, ctx) => void run(ctx));
  pi.on("session_shutdown", async (_e, ctx) => {
    await Promise.race([run(ctx, true), new Promise((r) => setTimeout(r, o.shutdownMs ?? 3000))]);
  });
  return { idle: () => busy };
}

/** About 1 MB or 100 events per request, whichever first (never an empty batch). */
function takeBatch(pending: MirrorEvent[]): MirrorEvent[] {
  const out: MirrorEvent[] = [];
  let bytes = 0;
  for (const e of pending) {
    const n = JSON.stringify(e).length;
    if (out.length > 0 && (out.length >= BATCH || bytes + n > 900_000)) break;
    out.push(e);
    bytes += n;
  }
  return out;
}

function readBaseline(dir: string, sid: string): number | null {
  try {
    const b = (JSON.parse(readFileSync(join(dir, "sync", `${sid}.json`), "utf8")) as { baseline?: unknown }).baseline;
    return typeof b === "number" && b >= 0 ? b : null;
  } catch {
    return null;
  }
}

function projectOf(cwd: string, r: Redactor): string {
  try {
    const g = gitInfo(cwd);
    return g ? r.text(g.branch ? `${basename(g.root)}@${g.branch}` : basename(g.root)) : "";
  } catch {
    return "";
  }
}
