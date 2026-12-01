// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Session capture for QuERI (SPEC §810): the same idea as `integrations/eri-capture`, native to the CLI.
 *
 * Prompts, assistant text and tool names (with in-project paths only, never tool output) are redacted ON THIS DEVICE and
 * sent in small batches to the server's narrow window `/v1/code/cli/capture/*`; at the end of the session one close
 * asks the server to summarise. Nothing is written to disk and nothing waits for the network: a failed batch is dropped,
 * never retried in a loop and never an exception for the CLI. Off when the server does not offer the window, when
 * `ERI_CAPTURE=off`, in a project with `.eri/no-capture` or `.nobrain`, and in a headless run unless asked for.
 */
import { createHash } from "node:crypto";
import { existsSync, realpathSync } from "node:fs";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
type Fetch = typeof fetch;
const normalizeBaseUrl = (u: string) => u.trim().replace(/\/+$/, "");

export interface CaptureOptions {
  server: string | null | undefined;
  token: string | null | undefined;
  fetch?: Fetch;
  timeoutMs?: number;
  env?: Record<string, string | undefined>;
}

export interface CaptureEvent { id: string; ts: string; kind: "prompt" | "assistant" | "tool"; text: string; tool?: string; files: string[] }

// the same classes as integrations/eri-capture/eri_capture/redact.py
const RULES: [string, RegExp][] = [
  ["private-key", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g],
  ["jwt", /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g],
  ["url-credentials", /\b([a-z][a-z0-9+.-]{0,20}:\/\/)[^\s/:@]{1,100}:[^\s]{1,200}@/gi],
  ["auth-header", /\b(authorization["']?\s*[:=]\s*["']?)(?:basic|token|bearer|digest)\s+[^\s"']{6,}/gi],
  ["api-key", /\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{20,}/g],
  ["sendgrid-key", /\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}/g],
  ["telegram-token", /\b\d{8,10}:[A-Za-z0-9_-]{35}\b/g],
  ["webhook-url", /https:\/\/(?:hooks\.slack\.com\/services|discord(?:app)?\.com\/api\/webhooks)\/[A-Za-z0-9/_-]{8,}/g],
  ["anthropic-key", /\bsk-ant-[A-Za-z0-9_-]{8,}/g],
  ["github-token", /\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})/g],
  ["gitlab-token", /\bglpat-[A-Za-z0-9_-]{8,}/g],
  ["hf-token", /\bhf_[A-Za-z0-9]{8,}/g],
  ["npm-token", /\bnpm_[A-Za-z0-9]{8,}/g],
  ["slack-token", /\bxox[abprs]-[A-Za-z0-9-]{10,}/g],
  ["aws-key", /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/g],
  ["google-key", /\bAIza[0-9A-Za-z_-]{35}\b/g],
  ["brain-token", /\b(?:sbmcp|ecm1|ecs1)[_.][A-Za-z0-9._-]{16,}/g],
  ["bearer", /\bBearer\s+[A-Za-z0-9._~+/=-]{20,}/gi],
  ["query-secret", /([?&](?:[a-z0-9_.-]*(?:key|token|password|passwd|secret|sig|signature))=)[^&\s"']+/gi],
  ["cli-password", /(\s(?:-p|--password|--passwd|--token|--api-key|--secret)(?:\s+|=))(?:"[^"\n]*"|'[^'\n]*'|\S+)/gi],
  ["secret-assignment", /((?:password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)[A-Za-z0-9_.-]{0,40})(["']?\s*[:=]\s*)(?:"[^"\n]+"|'[^'\n]+'|[^\s"',;]+)/gi],
  ["email", /(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,}\b/g],
  ["ipv4", /(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])/g],
];
const SECRET_PATH = /(^|\/)(\.env(\..*)?|.*\.(pem|key|p12|pfx|kdbx)|id_(rsa|ed25519|ecdsa|dsa)(\.pub)?|credentials(\..*)?|\.netrc|\.npmrc|auth\.json)$/i;

/** NFKC, no control/format/combining characters (newline kept): done BEFORE redacting. */
export function normalizeText(text: string): string {
  return (text || "").normalize("NFKC").replace(/[\p{Cc}\p{Cf}\p{Mn}\p{Me}\p{Zl}\p{Zp}]/gu, (m) => (m === "\n" ? m : "")).replace(/\p{Zs}/gu, " ");
}

export function redact(text: string): string {
  let t = text || "";
  for (const [name, rx] of RULES) {
    if (name === "secret-assignment") t = t.replace(rx, (_m, a, b) => `${a}${b}[redacted:${name}]`);
    else if (["query-secret", "cli-password", "auth-header"].includes(name)) t = t.replace(rx, (_m, a) => `${a}[redacted:${name}]`);
    else if (name === "url-credentials") t = t.replace(rx, (_m, a) => `${a}[redacted:${name}]@`);
    else t = t.replace(rx, `[redacted:${name}]`);
  }
  return t;
}

/** Shell commands are redacted harder: ENV=value assignments, `-psecret`, and long opaque blobs go. */
export function redactCommand(cmd: string): string {
  let t = redact(cmd || "");
  t = t.replace(/(\s-p)([^\s=-]\S{2,})/g, "$1[redacted:cli-password]");
  t = t.replace(/(?<![\w.-])([A-Z][A-Z0-9_]{2,}=)(?:"[^"\n]*"|'[^'\n]*'|\S+)/g, "$1[redacted:env]");
  return t.replace(/(?<![\w.-])[A-Za-z0-9+/_=-]{32,}(?![\w/.-])/g, "[redacted:blob]");
}

export function optedOut(cwd: string, env: Record<string, string | undefined>): boolean {
  if (["off", "0", "false", "no"].includes((env.ERI_CAPTURE ?? "").toLowerCase())) return true;
  let d = resolve(cwd);
  for (;;) {
    if (existsSync(join(d, ".eri", "no-capture")) || existsSync(join(d, ".nobrain"))) return true;
    const up = dirname(d);
    if (up === d) return false;
    d = up;
  }
}

export function scopedPath(p: string, root: string): string {
  if (!p) return "";
  try {
    const full = realpathSync.native(isAbsolute(p) ? p : resolve(root, p));
    const base = realpathSync.native(root);
    if (full === base || full.startsWith(base + sep)) return relative(base, full);
  } catch {
    /* fall through */
  }
  return "<outside>";
}

export function slugOf(cwd: string): string {
  // the repository, not the worktree: `<clone>/.git` or `<clone>.git` decide; a worktree lives elsewhere, so ask git's marker file
  let d = resolve(cwd);
  for (;;) {
    const g = join(d, ".git");
    if (existsSync(g)) return slug(basename(d));
    const up = dirname(d);
    if (up === d) return slug(basename(resolve(cwd)));
    d = up;
  }
}
const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-._]+|[-._]+$/g, "").slice(0, 64) || "unknown";

export function makeEvent(kind: CaptureEvent["kind"], text: string, tool = "", files: string[] = [], ts = new Date().toISOString()): CaptureEvent {
  const t = redact(normalizeText((text ?? "").slice(0, 8000))).slice(0, 4000);
  const id = createHash("sha1").update(`${kind}|${ts}|${tool}|${t}|${files.join(",")}`).digest("hex").slice(0, 20);
  const tl = redact(normalizeText(tool.slice(0, 64))).slice(0, 64);
  const fl = files.slice(0, 20).map((f) => redact(normalizeText(f.slice(0, 300))).slice(0, 300));
  return { id, ts, kind, text: t, ...(tl ? { tool: tl } : {}), files: fl };
}

export class Capture {
  private queue: CaptureEvent[] = [];
  private turns = 0;
  private o: CaptureOptions;
  readonly sessionId: string;
  readonly project: string;
  readonly cwd: string;
  constructor(o: CaptureOptions, sessionId: string, project: string, cwd: string) {
    this.o = o;
    this.sessionId = sessionId;
    this.project = project;
    this.cwd = cwd;
  }

  private async post(path: string, body: unknown): Promise<boolean> {
    const f = this.o.fetch ?? fetch;
    try {
      const r = await f(`${normalizeBaseUrl(String(this.o.server))}/v1/code/cli/capture/${path}`, {
        method: "POST",
        headers: { authorization: `Bearer ${this.o.token}`, "content-type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(this.o.timeoutMs ?? 4000),
      });
      return r.ok;
    } catch {
      return false;
    }
  }

  add(e: CaptureEvent): void {
    this.queue.push(e);
    if (e.kind !== "tool") this.turns++;
  }

  addTool(name: string, input: Record<string, unknown> | undefined): void {
    const raw = ["file_path", "path", "notebook_path"].map((k) => input?.[k]).filter((v): v is string => typeof v === "string");
    const files = raw.map((p) => scopedPath(p, this.cwd)).filter(Boolean);
    const isShell = /^(bash|shell)$/i.test(name) && typeof input?.command === "string";
    this.add(makeEvent("tool", raw.some((p) => SECRET_PATH.test(p)) || !isShell ? "" : redactCommand(String(input?.command).slice(0, 300)), name, files));
  }

  /** Send what is queued; never throws, never retries. */
  async flush(): Promise<void> {
    while (this.queue.length) {
      const batch = this.queue.splice(0, 100);
      await this.post("events", { session_id: this.sessionId, project: this.project, events: batch });
    }
  }

  async end(reason = "exit", minTurns = 6): Promise<void> {
    await this.flush();
    if (this.turns >= minTurns) await this.post("end", { session_id: this.sessionId, project: this.project, reason });
  }
}

export function installCapture(pi: ExtensionAPI, o: CaptureOptions): void {
  const env = o.env ?? process.env;
  if (!o.server || !o.token) return;
  let cap: Capture | null = null;
  // loose typing on purpose: this module only needs `on(name, handler)`, and the end-of-session event name is not in every Pi version
  const api = pi as unknown as { on: (name: string, h: (e: any, c: any) => unknown) => void };
  api.on("session_start", async (_e, ctx) => {
    const cwd = (ctx as { cwd?: string } | undefined)?.cwd ?? process.cwd();
    if (optedOut(cwd, env)) return;
    const f = o.fetch ?? fetch;
    try {
      const r = await f(`${normalizeBaseUrl(o.server as string)}/v1/code/cli/capture`, { headers: { authorization: `Bearer ${o.token}` }, signal: AbortSignal.timeout(o.timeoutMs ?? 2500) });
      if (!r.ok) return; // the server does not offer the window: capture stays off
    } catch {
      return;
    }
    const file = (ctx as { sessionManager?: { getSessionFile?: () => string | undefined } }).sessionManager?.getSessionFile?.();
    const id = file ? basename(file).replace(/\.[^.]+$/, "") : `queri-${createHash("sha1").update(String(Date.now()) + cwd).digest("hex").slice(0, 12)}`;
    cap = new Capture(o, id, slugOf(cwd), cwd);
  });
  api.on("before_agent_start", (e: { prompt?: string }) => {
    if (cap && e.prompt?.trim()) cap.add(makeEvent("prompt", e.prompt));
    return undefined;
  });
  api.on("tool_call", (e: { toolName: string; input?: Record<string, unknown> }) => {
    cap?.addTool(e.toolName, e.input);
    return undefined;
  });
  api.on("agent_end", async (e: { messages?: unknown[] }) => {
    if (!cap) return;
    const msgs = (e.messages ?? []) as { role?: string; content?: unknown }[];
    const last = [...msgs].reverse().find((m) => m?.role === "assistant");
    const text = typeof last?.content === "string" ? last.content : Array.isArray(last?.content) ? (last!.content as { type?: string; text?: string }[]).map((p) => (p?.type === "text" ? p.text ?? "" : "")).join("\n") : "";
    if (text.trim()) cap.add(makeEvent("assistant", text.slice(0, 1500)));
    await cap.flush();
  });
  api.on("session_shutdown", async () => {
    await cap?.end("shutdown");
    cap = null;
  });
}
