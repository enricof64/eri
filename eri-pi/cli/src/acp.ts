// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri acp`: eri as an agent for editors that speak the Agent Client Protocol (Zed, JetBrains IDEs, Neovim and VS Code
 * through their ACP clients): JSON-RPC 2.0 over stdin/stdout, one JSON object per line (SPEC §675).
 *
 * It is a translator, not a second agent. Each ACP session starts one `eri --mode rpc` child (the same permissions,
 * the same tools, the same profile, the same session files as a terminal run) and this file converts between the
 * two protocols:
 *
 *   session/prompt            -> rpc `prompt`            (text, resource links and embedded files become text; images stay images)
 *   message_update            -> session/update agent_message_chunk / agent_thought_chunk
 *   tool_execution_start/end  -> session/update tool_call / tool_call_update
 *   the approval question     -> session/request_permission (the editor's own dialog), never answered by this file
 *   session/cancel            -> rpc `abort`
 *   agent_settled             -> the answer to session/prompt (end_turn, or cancelled)
 *
 * The approval question of eri (core/src/approvals.ts) is the only dialog turned into a permission request; any other
 * dialog (a mode switch, a typed answer) is cancelled, which the tools already treat as «do not guess». A child that
 * dies fails the prompt that was waiting. stdout carries protocol records only: everything else goes to stderr.
 * Not done: loading a saved session (`loadSession`), modes, the editor's own MCP servers, audio, terminals, the
 * editor's file system (eri reads and writes the disk itself, with its own permissions).
 */
import { registerCommand } from "./registry.ts";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";

export type Rec = Record<string, any>;

/** One `eri --mode rpc` process, as this file sees it. */
export interface RpcChild {
  send(rec: Rec): void;
  onRecord(f: (r: Rec) => void): void;
  onExit(f: (code: number | null) => void): void;
  close(): void;
}

export interface AcpOptions {
  write: (obj: Rec) => void;
  spawnChild: (cwd: string) => RpcChild;
  version: string;
  newId?: () => string;
  log?: (s: string) => void;
}

const ERR = { parse: -32700, request: -32600, method: -32601, params: -32602, internal: -32603 } as const;

const KIND: Record<string, string> = { read: "read", grep: "search", find: "search", ls: "search", write: "edit", edit: "edit", bash: "execute", bash_bg: "execute", web_search: "fetch", fetch_content: "fetch", task: "think" };
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

/** The title the editor shows for a tool call. */
export function toolTitle(name: string, args: Rec | undefined): string {
  const a = args ?? {};
  if (name === "bash" || name === "bash_bg") return clip(String(a.command ?? name).replace(/\s+/g, " ").trim(), 160);
  const p = a.path ?? a.file_path;
  if (typeof p === "string" && p) return `${name} ${p}`;
  if (name === "task" && typeof a.task === "string") return `task: ${clip(a.task, 100)}`;
  return name;
}

/** ACP content blocks to what the model reads: text, and images as images. */
export function promptFromBlocks(blocks: unknown): { text: string; images: { type: "image"; data: string; mimeType: string }[] } {
  const parts: string[] = [];
  const images: { type: "image"; data: string; mimeType: string }[] = [];
  for (const b of Array.isArray(blocks) ? (blocks as Rec[]) : []) {
    if (!b || typeof b !== "object") continue;
    if (b.type === "text" && typeof b.text === "string") parts.push(b.text);
    else if (b.type === "image" && typeof b.data === "string" && typeof b.mimeType === "string") images.push({ type: "image", data: b.data, mimeType: b.mimeType });
    else if (b.type === "resource_link" && typeof b.uri === "string") parts.push(`[${b.name ?? "file"}: ${b.uri}]`);
    else if (b.type === "resource" && b.resource && typeof b.resource === "object") {
      const r = b.resource as Rec;
      if (typeof r.text === "string") parts.push(`[${r.uri ?? "file"}]\n${r.text}`);
      else if (typeof r.uri === "string") parts.push(`[${r.uri}]`);
    }
  }
  return { text: parts.join("\n\n"), images };
}

interface Session {
  id: string;
  cwd: string;
  child: RpcChild;
  exited: boolean;
  running: { reqId: unknown; cmdId: string; cancelled: boolean; started: boolean } | null;
  tools: Map<string, { name: string; args: Rec }>;
  lastTool: string | null;
}

export class AcpAgent {
  private sessions = new Map<string, Session>();
  private waiting = new Map<string | number, (r: Rec) => void>();
  private n = 0;
  private o: AcpOptions;
  constructor(o: AcpOptions) {
    this.o = o;
  }

  private reply(id: unknown, result: unknown): void {
    this.o.write({ jsonrpc: "2.0", id, result });
  }
  private fail(id: unknown, code: number, message: string): void {
    this.o.write({ jsonrpc: "2.0", id, error: { code, message } });
  }
  private update(s: Session, update: Rec): void {
    this.o.write({ jsonrpc: "2.0", method: "session/update", params: { sessionId: s.id, update } });
  }
  private ask(method: string, params: Rec): Promise<Rec> {
    const id = `a${++this.n}`;
    return new Promise((done) => {
      this.waiting.set(id, done);
      this.o.write({ jsonrpc: "2.0", id, method, params });
    });
  }

  /** One line from the editor. Never throws. */
  async handleLine(line: string): Promise<void> {
    const text = line.trim();
    if (!text) return;
    let msg: Rec;
    try {
      msg = JSON.parse(text);
    } catch {
      this.fail(null, ERR.parse, "parse error");
      return;
    }
    try {
      await this.handle(msg);
    } catch (e) {
      this.o.log?.(`acp: ${(e as Error).stack ?? e}`);
      if (msg && msg.id !== undefined && msg.method) this.fail(msg.id, ERR.internal, "internal error");
    }
  }

  private async handle(msg: Rec): Promise<void> {
    if (!msg || typeof msg !== "object" || Array.isArray(msg)) return this.fail(null, ERR.request, "invalid request");
    if (msg.method === undefined) {
      // an answer to something this side asked
      const f = this.waiting.get(msg.id);
      if (f) {
        this.waiting.delete(msg.id);
        f(msg);
      }
      return;
    }
    const { id, method } = msg;
    const params: Rec = msg.params && typeof msg.params === "object" ? msg.params : {};
    switch (method) {
      case "initialize":
        return this.reply(id, {
          protocolVersion: 1,
          agentCapabilities: { loadSession: false, promptCapabilities: { image: true, audio: false, embeddedContext: true }, mcpCapabilities: { http: false, sse: false } },
          agentInfo: { name: "eri", title: "QuERI", version: this.o.version },
          authMethods: [],
        });
      case "authenticate":
        return this.reply(id, null);
      case "session/new": {
        const cwd = typeof params.cwd === "string" && params.cwd ? params.cwd : process.cwd();
        const sid = `sess_${(this.o.newId ?? randomUUID)()}`;
        const s: Session = { id: sid, cwd, child: this.o.spawnChild(cwd), exited: false, running: null, tools: new Map(), lastTool: null };
        s.child.onRecord((r) => void this.fromChild(s, r));
        s.child.onExit((code) => this.childExited(s, code));
        this.sessions.set(sid, s);
        return this.reply(id, { sessionId: sid });
      }
      case "session/prompt":
        return this.prompt(id, params);
      case "session/cancel": {
        const s = this.sessions.get(String(params.sessionId));
        if (s?.running) {
          s.running.cancelled = true;
          s.child.send({ type: "abort" });
        }
        return;
      }
      default:
        // notifications (no id) are ignored; requests get a proper error
        if (id !== undefined) this.fail(id, ERR.method, `method not supported: ${method}`);
    }
  }

  private async prompt(reqId: unknown, params: Rec): Promise<void> {
    const s = this.sessions.get(String(params.sessionId));
    if (!s) return this.fail(reqId, ERR.params, "unknown session");
    if (s.exited) return this.fail(reqId, ERR.internal, "eri exited; start a new session");
    if (s.running) return this.fail(reqId, ERR.params, "a prompt is already running in this session");
    const { text, images } = promptFromBlocks(params.prompt);
    if (!text.trim() && !images.length) return this.fail(reqId, ERR.params, "empty prompt");
    const cmdId = `p${++this.n}`;
    s.running = { reqId, cmdId, cancelled: false, started: false };
    s.child.send({ id: cmdId, type: "prompt", message: text, ...(images.length ? { images } : {}) });
  }

  private finish(s: Session, stop: "end_turn" | "cancelled" | { error: string }): void {
    const r = s.running;
    if (!r) return;
    s.running = null;
    if (typeof stop === "object") this.fail(r.reqId, ERR.internal, stop.error);
    else this.reply(r.reqId, { stopReason: stop });
  }

  private childExited(s: Session, code: number | null): void {
    s.exited = true;
    this.finish(s, { error: `eri exited${code === null ? "" : ` (code ${code})`}: check \`eri doctor\` and that you are logged in` });
  }

  private async fromChild(s: Session, r: Rec): Promise<void> {
    switch (r.type) {
      case "response":
        if (s.running && r.id === s.running.cmdId) {
          if (r.success === false) this.finish(s, { error: String(r.error ?? "the prompt was refused") });
          else if (r.data?.disposition === "handled") this.finish(s, "end_turn");
          else s.running.started = true;
        }
        return;
      case "agent_settled":
        return this.finish(s, s.running?.cancelled || r.aborted === true ? "cancelled" : "end_turn");
      case "message_update": {
        const e = r.assistantMessageEvent;
        if (e?.type === "text_delta" && typeof e.delta === "string") this.update(s, { sessionUpdate: "agent_message_chunk", content: { type: "text", text: e.delta } });
        else if (e?.type === "thinking_delta" && typeof e.delta === "string") this.update(s, { sessionUpdate: "agent_thought_chunk", content: { type: "text", text: e.delta } });
        return;
      }
      case "message_end":
        if (r.message?.role === "assistant" && r.message.errorMessage) this.update(s, { sessionUpdate: "agent_message_chunk", content: { type: "text", text: `\n⚠ ${r.message.errorMessage}\n` } });
        return;
      case "tool_execution_start": {
        const id = String(r.toolCallId);
        const args = (r.args ?? {}) as Rec;
        s.tools.set(id, { name: String(r.toolName), args });
        s.lastTool = id;
        const p = args.path ?? args.file_path;
        this.update(s, {
          sessionUpdate: "tool_call",
          toolCallId: id,
          title: toolTitle(String(r.toolName), args),
          kind: KIND[String(r.toolName)] ?? "other",
          status: "in_progress",
          rawInput: args,
          ...(typeof p === "string" && p ? { locations: [{ path: p }] } : {}),
        });
        return;
      }
      case "tool_execution_end": {
        const id = String(r.toolCallId);
        const out = ((r.result?.content ?? []) as Rec[]).filter((c) => c.type === "text").map((c) => String(c.text)).join("\n");
        s.tools.delete(id);
        if (s.lastTool === id) s.lastTool = null;
        this.update(s, { sessionUpdate: "tool_call_update", toolCallId: id, status: r.isError ? "failed" : "completed", ...(out ? { content: [{ type: "content", content: { type: "text", text: clip(out, 20000) } }] } : {}) });
        return;
      }
      case "extension_ui_request":
        return this.dialog(s, r);
      default:
    }
  }

  /** The approval question becomes the editor's permission dialog; every other dialog is cancelled. */
  private async dialog(s: Session, r: Rec): Promise<void> {
    const cancel = () => s.child.send({ type: "extension_ui_response", id: r.id, cancelled: true });
    if (r.method === "notify") {
      if (r.notifyType === "warning" || r.notifyType === "error") this.update(s, { sessionUpdate: "agent_message_chunk", content: { type: "text", text: `\n⚠ ${r.message}\n` } });
      return;
    }
    const options: string[] = Array.isArray(r.options) ? r.options.map(String) : [];
    if (r.method !== "select" || typeof r.title !== "string" || !r.title.startsWith("⚠") || options.length < 2) {
      if (["select", "confirm", "input", "editor"].includes(r.method)) cancel();
      return;
    }
    const callId = s.lastTool ?? `perm_${++this.n}`;
    const known = s.tools.get(callId);
    const last = options.length - 1;
    const res = await this.ask("session/request_permission", {
      sessionId: s.id,
      toolCall: { toolCallId: callId, title: clip(r.title.split("\n")[0].replace(/^⚠\s*[^:]+:\s*/, ""), 200), status: "pending", ...(known ? { kind: KIND[known.name] ?? "other", rawInput: known.args } : {}), content: [{ type: "content", content: { type: "text", text: r.title } }] },
      // the first answer is «Yes», the last «No»; the ones between remember the answer (for the session, or saved)
      options: options.map((name, i) => ({ optionId: String(i), name, kind: i === 0 ? "allow_once" : i === last ? "reject_once" : "allow_always" })),
    });
    const out = res.result?.outcome;
    const picked = out?.outcome === "selected" ? options[Number(out.optionId)] : undefined;
    if (picked === undefined) cancel();
    else s.child.send({ type: "extension_ui_response", id: r.id, value: picked });
  }

  closeAll(): void {
    for (const s of this.sessions.values()) {
      s.exited = true;
      s.child.close();
    }
  }
}

/** `eri --mode rpc` as a child process (the same executable and script as this run). */
export function spawnRpcChild(cwd: string, args: readonly string[], env: NodeJS.ProcessEnv, command = { cmd: process.execPath, args: [process.argv[1]] }): RpcChild {
  const p = spawn(command.cmd, [...command.args, "--mode", "rpc", ...args], { cwd, env: { ...env, ERI_NO_UPDATE_CHECK: "1" }, stdio: ["pipe", "pipe", "inherit"], windowsHide: true });
  const recs: ((r: Rec) => void)[] = [];
  const exits: ((c: number | null) => void)[] = [];
  let buf = "";
  p.stdout.setEncoding("utf8");
  p.stdout.on("data", (d: string) => {
    buf += d;
    // split on LF only: U+2028/2029 are legal inside a JSON string
    for (let i = buf.indexOf("\n"); i >= 0; i = buf.indexOf("\n")) {
      const line = buf.slice(0, i).replace(/\r$/, "");
      buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      try {
        const r = JSON.parse(line) as Rec;
        for (const f of recs) f(r);
      } catch {
        // not a record
      }
    }
  });
  p.on("close", (code) => exits.forEach((f) => f(code)));
  p.on("error", () => exits.forEach((f) => f(null)));
  p.stdin.on("error", () => {});
  return {
    send: (rec) => void p.stdin.write(`${JSON.stringify(rec)}\n`),
    onRecord: (f) => void recs.push(f),
    onExit: (f) => void exits.push(f),
    close: () => {
      try {
        p.stdin.end();
        setTimeout(() => p.kill(), 3000).unref();
      } catch {
        // gone
      }
    },
  };
}

/** The `eri acp` command: reads the editor's lines until its stdin closes. */
export async function acpMain(o: { stdin: NodeJS.ReadableStream; stdout: NodeJS.WritableStream; stderr: NodeJS.WritableStream; env: NodeJS.ProcessEnv; version: string; childArgs: readonly string[]; spawnChild?: AcpOptions["spawnChild"] }): Promise<number> {
  const agent = new AcpAgent({
    write: (obj) => void o.stdout.write(`${JSON.stringify(obj)}\n`),
    spawnChild: o.spawnChild ?? ((cwd) => spawnRpcChild(cwd, o.childArgs, o.env)),
    version: o.version,
    log: (s) => void o.stderr.write(`${s}\n`),
  });
  let buf = "";
  const pending: Promise<void>[] = [];
  o.stdin.setEncoding?.("utf8");
  await new Promise<void>((done) => {
    o.stdin.on("data", (d: string | Buffer) => {
      buf += d.toString();
      for (let i = buf.indexOf("\n"); i >= 0; i = buf.indexOf("\n")) {
        const line = buf.slice(0, i);
        buf = buf.slice(i + 1);
        pending.push(agent.handleLine(line));
      }
    });
    o.stdin.on("end", () => done());
    o.stdin.on("close", () => done());
  });
  if (buf.trim()) pending.push(agent.handleLine(buf));
  await Promise.allSettled(pending);
  agent.closeAll();
  return 0;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "acp",
  order: 15,
  desc: "eri as an agent for editors (Agent Client Protocol)",
  flags: [{ name: "--access", value: ["ask", "auto", "plan"] }, { name: "--profile", value: true }],
  help: {
    it: `uso: eri acp [--access ask|auto|plan] [--profile NOME]
  eri come agente per gli editor che parlano l'Agent Client Protocol (Zed, JetBrains…): lo avvia l'editor, non si lancia a mano.
  Le richieste di permesso compaiono come finestra dell'editor. Serve prima \`eri login\`.`,
    en: `usage: eri acp [--access ask|auto|plan] [--profile NAME]
  eri as an agent for editors that speak the Agent Client Protocol (Zed, JetBrains…): the editor starts it, you do not run it by hand.
  Permission questions appear as the editor's own dialog. Needs \`eri login\` first.`,
  },
});
