/**
 * Remote control of this terminal session, phase 1 (SPEC §580; design `_plans/cli-remote-control-20261126.md`).
 *
 * Installed ONLY by the CLI (`createEriExtension({remote})`), like the mirror: the default export and the runner's
 * `pi -e` never poll anything. The connection is OUTBOUND (a long-poll to the person's own ERI server): no listener,
 * no port, no tunnel on this machine. It is on only after `eri remote enable` on THIS machine.
 *
 * What a message from the web can do here: start ONE turn, READ-ONLY. While that turn runs the approval gate
 * (`approvals.ts`, option `remoteTurn`) denies everything that is not allowed outright, in every mode, without asking
 * the terminal. Nothing the server sends can run a command, write a file or change the mode.
 */
import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { folderExcluded, readSyncState } from "../sync/sync.ts";
import type { Question, RemoteApprovals } from "./approval.ts";

/** Shared with `installApprovals`: true from the moment a remote message starts a turn until that turn ends. */
export class RemoteGate {
  active = false;
}

export interface RemoteState {
  enabled: boolean;
  machineId?: string;
  /** The machine secret the server showed ONCE. 0600. Never printed, never mirrored. */
  secret?: string;
  enabledAt?: number;
}

const file = (dir: string) => join(dir, "remote.json");

export function readRemoteState(dir: string): RemoteState {
  try {
    const raw = JSON.parse(readFileSync(file(dir), "utf8")) as Partial<RemoteState>;
    return {
      enabled: raw.enabled === true && typeof raw.secret === "string" && raw.secret.length > 8,
      machineId: typeof raw.machineId === "string" ? raw.machineId : undefined,
      secret: typeof raw.secret === "string" ? raw.secret : undefined,
      enabledAt: typeof raw.enabledAt === "number" ? raw.enabledAt : undefined,
    };
  } catch {
    return { enabled: false };
  }
}

export function writeRemoteState(dir: string, s: RemoteState): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const tmp = `${file(dir)}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(s, null, 2)}\n`, { mode: 0o600 });
  chmodSync(tmp, 0o600);
  renameSync(tmp, file(dir));
}

export interface RemoteMessage {
  id: string;
  session: string;
  text: string;
}

const TIMEOUT_MS = 8000;
const POLL_WAIT_S = 20;
export const MAX_REMOTE_TEXT = 4000;
const CTRL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
const ID = /^r_[0-9a-f]{20}$/;

/** What the server may hand us is DATA: bounded, stripped of control characters, ids checked. */
export function cleanMessage(m: unknown): RemoteMessage | null {
  if (!m || typeof m !== "object") return null;
  const { id, session, text } = m as Record<string, unknown>;
  if (typeof id !== "string" || !ID.test(id) || typeof text !== "string") return null;
  const t = text.replace(CTRL, "").trim().slice(0, MAX_REMOTE_TEXT);
  if (!t) return null;
  return { id, session: typeof session === "string" ? session.slice(0, 80) : "", text: t };
}

export interface RemoteOptions {
  server: string;
  token: string;
  /** The agent dir (`remote.json`, `sync.json`). */
  dir: string;
  env: NodeJS.ProcessEnv;
  lang?: "it" | "en";
  fetch?: typeof fetch;
  gate: RemoteGate;
  /** Pause between failed polls (tests replace it). */
  sleep?: (ms: number) => Promise<void>;
  /** Long-poll wait in seconds (tests use 0). */
  waitS?: number;
  /** Phase 2 (SPEC §677): signed approval frames that come back with a poll go here. Unset = phase 1. */
  approvals?: RemoteApprovals;
}

export class RemoteClient {
  private o: Pick<RemoteOptions, "server" | "token" | "fetch">;
  constructor(o: Pick<RemoteOptions, "server" | "token" | "fetch">) {
    this.o = o;
  }

  private call(method: string, path: string, body?: unknown, secret?: string, signal?: AbortSignal): Promise<Response> {
    const f = this.o.fetch ?? fetch;
    return f(`${this.o.server.replace(/\/+$/, "")}${path}`, {
      method,
      headers: {
        authorization: `Bearer ${this.o.token}`,
        "content-type": "application/json",
        accept: "application/json",
        ...(secret ? { "x-eri-machine": secret } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ?? AbortSignal.timeout(TIMEOUT_MS),
      redirect: "error",
    });
  }

  /** null = could not tell. */
  async enabled(): Promise<boolean | null> {
    try {
      const r = await this.call("GET", "/v1/code/cli/remote/config");
      if (r.status === 404) return false;
      if (!r.ok) return null;
      return ((await r.json()) as { enabled?: unknown }).enabled === true;
    } catch {
      return null;
    }
  }

  async arm(name: string): Promise<{ machineId: string; secret: string } | "revoked" | "off" | null> {
    try {
      const r = await this.call("POST", "/v1/code/cli/remote/arm", { name });
      if (r.status === 404) return "off";
      if (r.status === 403) return "revoked";
      if (!r.ok) return null;
      const d = (await r.json()) as { machine_id?: unknown; secret?: unknown };
      return typeof d.machine_id === "string" && typeof d.secret === "string" && d.secret.startsWith("ecm1.") ? { machineId: d.machine_id, secret: d.secret } : null;
    } catch {
      return null;
    }
  }

  async disarm(secret: string): Promise<boolean> {
    try {
      return (await this.call("POST", "/v1/code/cli/remote/disarm", undefined, secret)).ok;
    } catch {
      return false;
    }
  }

  /** The heartbeat and the wait. "stop" = the server says this machine is not armed (revoked, disarmed, token refused). */
  async poll(secret: string, sid: string, waitS: number, signal?: AbortSignal, onFrames?: (frames: unknown[]) => void): Promise<RemoteMessage[] | "stop" | null> {
    try {
      const r = await this.call("GET", `/v1/code/cli/remote/poll?sid=${encodeURIComponent(sid)}&wait=${waitS}`, undefined, secret, signal ?? AbortSignal.timeout((waitS + 10) * 1000));
      if (r.status === 401 || r.status === 403 || r.status === 404) return "stop";
      if (!r.ok) return null;
      const d = (await r.json()) as { messages?: unknown; frames?: unknown };
      if (!Array.isArray(d.messages)) return null;
      if (onFrames && Array.isArray(d.frames)) onFrames(d.frames.slice(0, 5));
      return d.messages.slice(0, 3).map(cleanMessage).filter((m): m is RemoteMessage => m !== null);
    } catch {
      return null;
    }
  }

  /** Phase 2: hands the question to the server for the phone to show. Failure is just a question nobody answers. */
  async publishQuestion(secret: string, q: Question): Promise<void> {
    try {
      await this.call("POST", "/v1/code/cli/remote/questions", q, secret);
    } catch {
      // unanswered = a No
    }
  }

  async ack(secret: string, id: string, status: "accepted" | "refused" | "done", why = ""): Promise<void> {
    try {
      await this.call("POST", `/v1/code/cli/remote/messages/${encodeURIComponent(id)}/ack`, { status, why }, secret);
    } catch {
      // the answer is a courtesy; the turn already ran or was refused
    }
  }
}

const S = {
  it: {
    got: "Messaggio dal web (ERI Chat/Code), turno in SOLA LETTURA: nessun comando e nessuna modifica verranno eseguiti da qui.",
    gotApprovals: "Messaggio dal web (ERI Chat/Code): ogni comando o modifica parte SOLO con l'approvazione firmata dal tuo telefono; senza, resta in sola lettura.",
    busy: "busy",
    on: "remote ●",
    off: "remote ○",
    stopped: "remote ✗ (revocato o spento sul server)",
  },
  en: {
    got: "Message from the web (ERI Chat/Code), READ-ONLY turn: no command and no edit will be run from it.",
    gotApprovals: "Message from the web (ERI Chat/Code): every command or edit runs ONLY with an approval signed by your phone; without one it stays read-only.",
    busy: "busy",
    on: "remote ●",
    off: "remote ○",
    stopped: "remote ✗ (revoked or turned off on the server)",
  },
} as const;

/**
 * Starts the poll loop in a TUI session on the `eri` provider when this machine enabled remote control and the folder
 * is not opted out (`.eri/no-sync`). Any other mode (print, json, rpc, CI) never polls.
 */
export function installRemote(pi: ExtensionAPI, o: RemoteOptions): void {
  const s = S[o.lang ?? "en"];
  const client = new RemoteClient(o);
  const sleep = o.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  let stop: AbortController | null = null;
  let inFlight: string | null = null;
  let ctxRef: ExtensionContext | null = null;
  let started = false;

  const status = (ctx: ExtensionContext, t: string | undefined) => {
    if (ctx.mode === "tui") ctx.ui.setStatus("eri-remote", t);
  };

  async function loop(ctx: ExtensionContext, signal: AbortSignal): Promise<void> {
    let failures = 0;
    while (!signal.aborted) {
      const st = readRemoteState(o.dir);
      if (!st.enabled || !st.secret) return status(ctx, undefined);
      if (ctx.model?.provider !== "eri" || folderExcluded(ctx.cwd, readSyncState(o.dir, o.env), o.env.HOME || "")) {
        status(ctx, s.off);
        await sleep(15_000);
        continue;
      }
      let sid = "";
      try {
        sid = ctx.sessionManager.getSessionId();
      } catch {
        // no session yet
      }
      const got = await client.poll(st.secret, sid, o.waitS ?? POLL_WAIT_S, signal, o.approvals ? (fs) => fs.forEach((f) => o.approvals!.submit(f)) : undefined);
      if (signal.aborted) return;
      if (got === "stop") {
        writeRemoteState(o.dir, { ...st, enabled: false });
        return status(ctx, s.stopped);
      }
      if (got === null) {
        status(ctx, s.off);
        failures = Math.min(failures + 1, 6);
        await sleep(Math.min(30_000, 1000 * 2 ** failures));
        continue;
      }
      failures = 0;
      status(ctx, s.on);
      for (const m of got) await handle(ctx, st.secret, m);
    }
  }

  async function handle(ctx: ExtensionContext, secret: string, m: RemoteMessage): Promise<void> {
    // never steer, never queue: one remote turn at a time, only when the agent is idle and this is the live session
    if (inFlight || o.gate.active || !ctx.isIdle() || (m.session && m.session !== ctx.sessionManager.getSessionId())) {
      await client.ack(secret, m.id, "refused", s.busy);
      return;
    }
    inFlight = m.id;
    o.gate.active = true; // BEFORE the turn: from here every tool call goes through the read-only gate
    if (ctx.mode === "tui") ctx.ui.notify(`${o.approvals ? s.gotApprovals : s.got}\n› ${m.text.slice(0, 500)}`, "warning");
    await client.ack(secret, m.id, "accepted");
    started = false;
    try {
      pi.sendUserMessage(m.text);
      // a turn that never starts must not leave the gate shut for the whole session
      setTimeout(() => {
        if (inFlight === m.id && !started && ctx.isIdle()) {
          o.gate.active = false;
          inFlight = null;
        }
      }, 30_000).unref?.();
    } catch {
      o.gate.active = false;
      inFlight = null;
      await client.ack(secret, m.id, "refused", "failed");
    }
  }

  pi.on("session_start", (_e, ctx) => {
    ctxRef = ctx;
    stop?.abort();
    stop = null;
    o.gate.active = false;
    inFlight = null;
    if (ctx.mode !== "tui") return; // print, json, rpc: never
    const st = readRemoteState(o.dir);
    if (!st.enabled) return;
    stop = new AbortController();
    status(ctx, s.on);
    void loop(ctx, stop.signal).catch(() => undefined);
  });
  pi.on("agent_start", () => {
    started = true;
  });
  pi.on("agent_end", async () => {
    if (!inFlight) return;
    const id = inFlight;
    inFlight = null;
    o.gate.active = false;
    o.approvals?.cancelAll();
    const st = readRemoteState(o.dir);
    if (st.secret) await client.ack(st.secret, id, "done");
  });
  pi.on("session_shutdown", () => {
    stop?.abort();
    o.approvals?.cancelAll();
    o.gate.active = false;
    if (ctxRef) status(ctxRef, undefined);
  });
}
