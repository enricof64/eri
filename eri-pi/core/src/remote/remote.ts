// SPDX-License-Identifier: MPL-2.0
/**
 * Remote control of this terminal session, phase 1 (SPEC §580; design `_plans/cli-remote-control-20261126.md`).
 *
 * Installed ONLY by the CLI (`createEriExtension({remote})`), like the mirror: the default export and the runner's
 * `pi -e` never poll anything. The connection is OUTBOUND (a long-poll to the person's own ERI server): no listener,
 * no port, no tunnel on this machine. It is on only after `eri remote enable` on THIS machine.
 *
 * What a message from the web can do here: start ONE turn, READ-ONLY. While that turn runs the approval gate
 * (`approvals.ts`, option `remoteTurn`) denies everything that is not allowed outright, in every mode, without asking
 * the terminal. Nothing the server sends can run a command or write a file. The mode can change ONLY through a SPEC 771 `mode`
 * message, which the phone confirmed first (`drive.setMode`, `confirmed: true`, wired in `index.ts`).
 */
import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { folderExcluded, readSyncState } from "../sync/sync.ts";
import type { Question, RemoteApprovals } from "./approval.ts";
import type { QuestionInfo, QuestionTransport, RemoteQuestions } from "./questions.ts";
import type { PermissionMode } from "../policy.ts";
import { appendRemoteLog } from "./log.ts";
import { boardBridge } from "../board/bridge.ts";
import type { Op } from "../board/model.ts";

/** Shared with `installApprovals`: true from the moment a remote message starts a turn until that turn ends. */
export class RemoteGate {
  active = false;
  /**
   * SPEC §771: set from the poll answer, only when the SERVER proves it speaks the driven protocol (`flush_s` in the answer).
   * A server that does not (older, or another one) keeps every remote turn read-only, whatever this machine is set up for.
   */
  driven = false;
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

export type RemoteKind = "prompt" | "interrupt" | "mode" | "answer" | "board";

export interface RemoteMessage {
  id: string;
  session: string;
  /** A message of §580 has no kind: it is a prompt. */
  kind: RemoteKind;
  text: string;
  /** `mode`: ERI Code's mode name (classic, plan, semi_auto, full_auto). */
  mode?: string;
  /** `answer`. */
  requestId?: string;
  decision?: "allow" | "deny";
  remember?: boolean;
  /** `board` (SPEC §779.4): the board's revision the ops were made against, and the ops of the closed set. */
  rev?: number;
  ops?: Op[];
}

/** The keys an op of a `board` message may carry: ids and text, never a command, path or tool. */
const BOARD_OP_KEYS = ["op", "card", "title", "prompt", "after", "before", "column", "deps", "priority", "verify", "limits", "now", "continue", "note", "on", "cap", "to", "confirm", "confirm_swap", "parallel_ok", "clean"];
const MAX_BOARD_OPS = 20;

export function cleanBoardOps(raw: unknown): Op[] | null {
  if (!Array.isArray(raw) || !raw.length || raw.length > MAX_BOARD_OPS) return null;
  const out: Op[] = [];
  for (const o of raw) {
    if (!o || typeof o !== "object" || Array.isArray(o)) return null;
    const clean: Op = {};
    for (const k of BOARD_OP_KEYS) {
      const v = (o as Record<string, unknown>)[k];
      if (v === undefined) continue;
      clean[k] = typeof v === "string" ? v.replace(CTRL, "").slice(0, 8192) : v;
    }
    if (typeof clean.op !== "string") return null;
    out.push(clean);
  }
  return out;
}

/** What the server tells the machine next to the messages: someone is watching, so flush the mirror more often. */
export interface PollMeta {
  watch: boolean;
  flushS: number;
}

export type RemoteRunState = "running" | "idle" | "waiting";

/** ERI Code's four modes and the terminal's. */
export const CODE_MODE_TO_TERMINAL: Record<string, PermissionMode> = { classic: "ask", plan: "plan", semi_auto: "auto", full_auto: "bypass" };
export const TERMINAL_MODE_TO_CODE: Record<PermissionMode, string> = { ask: "classic", plan: "plan", auto: "semi_auto", bypass: "full_auto" };

const TIMEOUT_MS = 8000;
const POLL_WAIT_S = 20;
export const MAX_REMOTE_TEXT = 4000;
const CTRL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
const ID = /^r_[0-9a-f]{20}$/;
const QID = /^q_[0-9a-f]{20}$/;

/** What the server may hand us is DATA: bounded, stripped of control characters, ids checked, kinds closed. */
export function cleanMessage(m: unknown): RemoteMessage | null {
  if (!m || typeof m !== "object") return null;
  const { id, session, text, kind, mode, request_id, decision, remember, rev, ops } = m as Record<string, unknown>;
  if (typeof id !== "string" || !ID.test(id)) return null;
  const sess = typeof session === "string" ? session.slice(0, 80) : "";
  const k = kind === undefined ? "prompt" : kind;
  if (k === "prompt") {
    if (typeof text !== "string") return null;
    const t = text.replace(CTRL, "").trim().slice(0, MAX_REMOTE_TEXT);
    return t ? { id, session: sess, kind: "prompt", text: t } : null;
  }
  if (k === "interrupt") return { id, session: sess, kind: "interrupt", text: "" };
  if (k === "mode") return typeof mode === "string" && mode in CODE_MODE_TO_TERMINAL ? { id, session: sess, kind: "mode", text: "", mode } : null;
  if (k === "answer") {
    if (typeof request_id !== "string" || !QID.test(request_id) || (decision !== "allow" && decision !== "deny")) return null;
    return { id, session: sess, kind: "answer", text: "", requestId: request_id, decision, remember: remember === true };
  }
  if (k === "board") {
    const clean = cleanBoardOps(ops);
    return clean && typeof rev === "number" && Number.isInteger(rev) && rev >= 0 ? { id, session: sess, kind: "board", text: "", rev, ops: clean } : null;
  }
  return null;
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
  /**
   * SPEC §771: the session is DRIVEN from the phone/web like an ERI Code chat. The turn a message starts follows the
   * session's permission mode (Plan is the read-only one); approval questions go to the phone; interrupt and mode
   * changes work. Unset = the read-only turns of §580.
   */
  drive?: RemoteDrive;
  /** The mirror flushes more often while someone watches (`flush_s` of the poll answer). */
  onMeta?: (m: PollMeta) => void;
}

export interface RemoteDrive {
  mode: () => PermissionMode;
  /** The person on the phone already confirmed Semi-auto/Full-auto (the server insists on `auto_confirmed`). */
  setMode: (m: PermissionMode, ctx: ExtensionContext) => Promise<boolean>;
  questions: RemoteQuestions;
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
  async poll(
    secret: string,
    sid: string,
    waitS: number,
    signal?: AbortSignal,
    onFrames?: (frames: unknown[]) => void,
    report?: { state: RemoteRunState; mode?: string; onMeta?: (m: PollMeta) => void },
  ): Promise<RemoteMessage[] | "stop" | null> {
    try {
      // `proto=2`: this machine understands interrupt, mode and answer (SPEC §771); only a driven session says so
      const extra = report ? `&state=${report.state}${report.mode ? `&mode=${encodeURIComponent(report.mode)}` : ""}&proto=2` : "";
      const r = await this.call("GET", `/v1/code/cli/remote/poll?sid=${encodeURIComponent(sid)}&wait=${waitS}${extra}`, undefined, secret, signal ?? AbortSignal.timeout((waitS + 10) * 1000));
      if (r.status === 401 || r.status === 403 || r.status === 404) return "stop";
      if (!r.ok) return null;
      const d = (await r.json()) as { messages?: unknown; frames?: unknown; watch?: unknown; flush_s?: unknown };
      if (!Array.isArray(d.messages)) return null;
      if (onFrames && Array.isArray(d.frames)) onFrames(d.frames.slice(0, 5));
      // only a server that speaks §771 sends `flush_s`: that is the proof the driven protocol is understood on the other side
      if (report?.onMeta && typeof d.flush_s === "number") report.onMeta({ watch: d.watch === true, flushS: d.flush_s >= 1 && d.flush_s <= 60 ? d.flush_s : 10 });
      return d.messages.slice(0, 5).map(cleanMessage).filter((m): m is RemoteMessage => m !== null);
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

  /** SPEC §771: posts a question for the phone. null = the server did not take it (the terminal still asks). */
  async openRequest(secret: string, info: QuestionInfo): Promise<{ id: string; expiresInS: number } | null> {
    try {
      const r = await this.call("POST", "/v1/code/cli/remote/requests", info, secret);
      if (!r.ok) return null;
      const d = (await r.json()) as { id?: unknown; expires_in?: unknown };
      return typeof d.id === "string" && QID.test(d.id) ? { id: d.id, expiresInS: typeof d.expires_in === "number" ? d.expires_in : 45 } : null;
    } catch {
      return null;
    }
  }

  async resolveRequest(secret: string, id: string, decision: "allow" | "deny" | "expired"): Promise<void> {
    try {
      await this.call("POST", `/v1/code/cli/remote/requests/${encodeURIComponent(id)}/resolve`, { decision }, secret);
    } catch {
      // the card on the phone just stays until its own 45 s
    }
  }

  /** The transport the question broker needs, bound to this machine's secret (read fresh: it can be revoked). */
  questionTransport(secret: () => string | undefined, redact: (text: string, cwd: string) => string): QuestionTransport {
    return {
      open: async (info) => {
        const sec = secret();
        return sec ? this.openRequest(sec, { ...info, command: redact(info.command, info.cwd).slice(0, 1000), cwd: redact(info.cwd, info.cwd).slice(0, 300) }) : null;
      },
      resolve: async (id, decision) => {
        const sec = secret();
        if (sec) await this.resolveRequest(sec, id, decision);
      },
    };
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
    gotDriven: "Messaggio da ERI Chat/web, permessi: {mode}. Le richieste di approvazione arrivano qui e sul telefono (la prima risposta vale, 45 s senza risposta = no).",
    interrupted: "Interrotto dal telefono/web.",
    modeSet: "Modalità cambiata dal telefono/web: {mode}",
    busy: "busy",
    on: "remote ●",
    running: "remote ▶",
    waiting: "remote ?",
    off: "remote ○",
    stopped: "remote ✗ (revocato o spento sul server)",
  },
  en: {
    got: "Message from the web (ERI Chat/Code), READ-ONLY turn: no command and no edit will be run from it.",
    gotApprovals: "Message from the web (ERI Chat/Code): every command or edit runs ONLY with an approval signed by your phone; without one it stays read-only.",
    gotDriven: "Message from ERI Chat/web, permissions: {mode}. Approval questions arrive here and on the phone (the first answer wins; 45 s with none = no).",
    interrupted: "Interrupted from the phone/web.",
    modeSet: "Mode changed from the phone/web: {mode}",
    busy: "busy",
    on: "remote ●",
    running: "remote ▶",
    waiting: "remote ?",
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
  const drive = o.drive;
  let stop: AbortController | null = null;
  let pollKick: AbortController | null = null;
  let kicked = false;
  let inFlight: string | null = null;
  let ctxRef: ExtensionContext | null = null;
  let started = false;
  let sess = "";
  const log = (cmd: string, detail?: string, decision?: string, result?: string) => appendRemoteLog(o.dir, { ts: Date.now() / 1000, session: sess, cmd, detail, decision, result });

  const status = (ctx: ExtensionContext, t: string | undefined) => {
    if (ctx.mode === "tui") ctx.ui.setStatus("eri-remote", t);
  };
  const runState = (ctx: ExtensionContext): RemoteRunState => (drive?.questions.waiting() ? "waiting" : inFlight || !ctx.isIdle() ? "running" : "idle");
  const footer = (ctx: ExtensionContext) => status(ctx, { running: s.running, waiting: s.waiting, idle: s.on }[runState(ctx)]);
  /** Ends the wait of the poll in flight, so the server learns the new state (and mode) now, not in 20 s. */
  const kick = () => {
    kicked = true;
    pollKick?.abort();
  };
  if (drive) {
    // a question opening or closing changes the state the server shows
    drive.questions.onChange = kick;
  }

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
      sess = sid;
      pollKick = new AbortController();
      kicked = false;
      const one = AbortSignal.any([signal, pollKick.signal]);
      let proven = false;
      const report = drive ? { state: runState(ctx), mode: TERMINAL_MODE_TO_CODE[drive.mode()], onMeta: (m: PollMeta) => ((proven = true), o.onMeta?.(m)) } : undefined;
      const got = await client.poll(st.secret, sid, o.waitS ?? POLL_WAIT_S, one, o.approvals ? (fs) => fs.forEach((f) => o.approvals!.submit(f)) : undefined, report);
      if (signal.aborted) return;
      if (got === "stop") {
        writeRemoteState(o.dir, { ...st, enabled: false });
        log("revoked", undefined, undefined, "stopped");
        if (drive) {
          drive.questions.cancelAll();
          if (inFlight) ctx.abort();
        }
        return status(ctx, s.stopped);
      }
      if (got === null) {
        if (kicked) continue; // our own wake-up, not a failure
        status(ctx, s.off);
        failures = Math.min(failures + 1, 6);
        await sleep(Math.min(30_000, 1000 * 2 ** failures));
        continue;
      }
      failures = 0;
      if (drive && !inFlight) o.gate.driven = proven; // an older server (no `flush_s`) keeps the §580 read-only turns
      footer(ctx);
      for (const m of got) await handle(ctx, st.secret, m);
    }
  }

  async function handle(ctx: ExtensionContext, secret: string, m: RemoteMessage): Promise<void> {
    const wrongSession = !!m.session && m.session !== ctx.sessionManager.getSessionId();
    if (m.kind !== "prompt") return control(ctx, secret, m, wrongSession);
    // never steer, never queue: one remote turn at a time, only when the agent is idle and this is the live session
    if (inFlight || o.gate.active || !ctx.isIdle() || wrongSession) {
      log("prompt", `len=${m.text.length}`, undefined, "refused:busy");
      await client.ack(secret, m.id, "refused", s.busy);
      return;
    }
    inFlight = m.id;
    o.gate.active = true; // BEFORE the turn: in a §580 session every tool call goes through the read-only gate
    if (ctx.mode === "tui") {
      const head = drive && o.gate.driven ? s.gotDriven.replace("{mode}", drive.mode()) : o.approvals ? s.gotApprovals : s.got;
      ctx.ui.notify(`${head}\n› ${m.text.slice(0, 500)}`, "warning");
    }
    log("prompt", m.text, drive && o.gate.driven ? drive.mode() : "read-only", "accepted");
    await client.ack(secret, m.id, "accepted");
    started = false;
    try {
      pi.sendUserMessage(m.text);
      footer(ctx);
      kick();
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

  /** interrupt / mode / answer (SPEC §771). Only in a driven session; a §580 machine never advertises them. */
  async function control(ctx: ExtensionContext, secret: string, m: RemoteMessage, wrongSession: boolean): Promise<void> {
    if (!drive || !o.gate.driven || wrongSession) {
      log(m.kind, undefined, undefined, "refused");
      return client.ack(secret, m.id, "refused", wrongSession ? "session" : "unsupported");
    }
    if (m.kind === "interrupt") {
      drive.questions.cancelAll();
      if (!ctx.isIdle()) ctx.abort();
      if (ctx.mode === "tui") ctx.ui.notify(s.interrupted, "warning");
      log("interrupt", undefined, undefined, "done");
      return client.ack(secret, m.id, "done");
    }
    if (m.kind === "mode") {
      const next = CODE_MODE_TO_TERMINAL[m.mode ?? ""];
      if (!next) {
        log("mode", m.mode, undefined, "refused:unknown");
        return client.ack(secret, m.id, "refused", "mode");
      }
      // the phone already showed ERI Code's confirmation for Semi-auto and Full-auto (the server insists on it)
      const ok = await drive.setMode(next, ctx);
      log("mode", m.mode, m.mode, ok ? "done" : "refused");
      if (ok && ctx.mode === "tui") ctx.ui.notify(s.modeSet.replace("{mode}", next), "info");
      kick();
      return client.ack(secret, m.id, ok ? "done" : "refused", ok ? "" : "mode");
    }
    if (m.kind === "board") {
      // SPEC §779.4: the same ops the terminal's /board takes; the board module decides, the audit keeps kinds, not text
      const why = boardBridge.apply ? boardBridge.apply(m.rev ?? -1, m.ops ?? [], ctx) : "board.disabled";
      log("board", (m.ops ?? []).map((o) => o.op).join(","), undefined, why ?? "done");
      kick();
      return client.ack(secret, m.id, why ? "refused" : "done", why ?? "");
    }
    // answer: only a question THIS machine opened and that is still open can take it
    const took = drive.questions.answer(m.requestId ?? "", m.decision ?? "deny", m.remember === true);
    log("answer", m.requestId, m.decision, took ? "done" : "refused:closed");
    return client.ack(secret, m.id, took ? "done" : "refused", took ? "" : "closed");
  }

  pi.on("session_start", (_e, ctx) => {
    ctxRef = ctx;
    stop?.abort();
    stop = null;
    o.gate.active = false;
    inFlight = null;
    drive?.questions.cancelAll();
    if (ctx.mode !== "tui") return; // print, json, rpc: never
    const st = readRemoteState(o.dir);
    if (!st.enabled) return;
    stop = new AbortController();
    status(ctx, s.on);
    void loop(ctx, stop.signal).catch(() => undefined);
  });
  pi.on("agent_start", (_e, ctx) => {
    started = true;
    if (drive && ctx) footer(ctx);
  });
  pi.on("agent_end", async (_e, ctx) => {
    o.approvals?.cancelAll();
    drive?.questions.cancelAll();
    if (ctx && drive) {
      footer(ctx);
      kick();
    }
    if (!inFlight) return;
    const id = inFlight;
    inFlight = null;
    o.gate.active = false;
    const st = readRemoteState(o.dir);
    if (st.secret) await client.ack(st.secret, id, "done");
  });
  pi.on("session_shutdown", () => {
    stop?.abort();
    o.approvals?.cancelAll();
    drive?.questions.cancelAll();
    o.gate.active = false;
    if (ctxRef) status(ctxRef, undefined);
  });
}
