// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `/secret` and the `request_secret` tool: configure a connector without the model ever holding the key
 * (docs/design/2026-11-17-conversational-setup.md §13.1; server: SPEC §838.6, `/v1/code/cli/secret/*`).
 *
 * The terminal has no card to draw, so the person types into a MASKED prompt that this module reads itself through Pi's raw
 * terminal listener (`onTerminalInput`, which consumes every key, so the TUI editor never sees them): the value goes
 * straight to the server's card route and is wiped. The model's tool receives ONE line, the closed outcome the server
 * returned («paperless: connected, 412 items found»), never a value, never the server's text.
 *
 * Honest limit (the same boundary as the credential hand-off): software running as the person can read the device token and
 * call the route; this protects the key from the model's tools and transcript, not from malware on the machine.
 */
import type { ExtensionAPI, ExtensionContext, ToolDefinition } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { MaskedLine } from "./secret-input.ts";
import { normalizeBaseUrl, type Fetch } from "./provider.ts";

export interface SecretOptions {
  server: string;
  token: string;
  lang: Lang;
  fetch?: Fetch;
  timeoutMs?: number;
}

interface CardField { key: string; label?: string; type?: string; required?: boolean; secret?: boolean; value?: string; is_set?: boolean; placeholder?: string }
interface CardView { id: string; connector: string; label?: string; fields: CardField[]; state: string; outcome?: { status?: string; count?: number } | null }

const S = {
  it: {
    cmd: "Collega un servizio con una chiave scritta qui, mai vista dal modello",
    usage: "Uso: /secret <servizio> (es. /secret paperless)",
    prompt: "{label} · {field} (nascosto, Invio per salvare, Esc annulla): ",
    plain: "{label} · {field}",
    cancelled: "annullato",
    off: "Le schede segrete non sono attive su questo server.",
    refused: "Non posso aprire la scheda per «{c}».",
    needsUi: "serve un terminale interattivo: la chiave non si può chiedere qui",
    outcome: { connected: "collegato", auth_failed: "il servizio ha rifiutato le credenziali", unreachable: "servizio non raggiungibile", wrong_url: "indirizzo sbagliato", blocked: "indirizzo non consentito", timeout: "nessuna risposta in tempo", failed: "verifica non riuscita", saved_unverified: "salvato, non verificabile" },
    items: "{n} elementi trovati",
  },
  en: {
    cmd: "Connect a service with a key typed here, never seen by the model",
    usage: "Usage: /secret <service> (e.g. /secret paperless)",
    prompt: "{label} · {field} (hidden, Enter to save, Esc to cancel): ",
    plain: "{label} · {field}",
    cancelled: "cancelled",
    off: "Secret cards are not enabled on this server.",
    refused: "Cannot open a card for \"{c}\".",
    needsUi: "an interactive terminal is needed: the key cannot be asked here",
    outcome: { connected: "connected", auth_failed: "the service refused the credentials", unreachable: "service unreachable", wrong_url: "wrong address", blocked: "address not allowed", timeout: "no answer in time", failed: "check failed", saved_unverified: "saved, cannot be verified" },
    items: "{n} items found",
  },
} as const;

const fill = (s: string, p: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));
const CONNECTOR = /^[a-z][a-z0-9_-]{0,40}$/;

export function outcomeLine(lang: Lang, connector: string, o: { status?: string; count?: number } | null | undefined): string {
  const s = S[lang];
  const st = (o?.status ?? "failed") as keyof typeof s.outcome;
  let line = `${connector}: ${s.outcome[st] ?? s.outcome.failed}`;
  if (st === "connected" && typeof o?.count === "number" && Number.isFinite(o.count) && o.count >= 0) line += `, ${fill(s.items, { n: Math.floor(o.count) })}`;
  return line;
}

async function call(o: SecretOptions, method: "GET" | "POST", path: string, body?: unknown): Promise<{ ok: boolean; status: number; json: unknown }> {
  try {
    const res = await (o.fetch ?? fetch)(`${normalizeBaseUrl(o.server)}/v1/code/cli/secret${path}`, {
      method,
      headers: { authorization: `Bearer ${o.token}`, accept: "application/json", ...(body !== undefined ? { "content-type": "application/json" } : {}) },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(o.timeoutMs ?? 45000),
      redirect: "error",
    });
    let json: unknown = null;
    try { json = await res.json(); } catch { /* no body */ }
    return { ok: res.ok, status: res.status, json };
  } catch {
    return { ok: false, status: 0, json: null };
  }
}

/** Ask for one masked value through Pi's raw terminal listener. Resolves to null when cancelled. */
export function askMasked(ctx: ExtensionContext, label: string): Promise<string | null> {
  return new Promise((resolve) => {
    const line = new MaskedLine();
    const show = () => ctx.ui.setStatus("eri.secret", `${label}${line.masked}`);
    show();
    const off = ctx.ui.onTerminalInput((data: string) => {
      line.feed(data);
      if (line.done) {
        off();
        ctx.ui.setStatus("eri.secret", undefined);
        const v = line.cancelled ? null : line.take();
        line.clear();
        resolve(v);
      } else show();
      return { consume: true };            // the editor underneath never sees a key of the value
    });
  });
}

/** The whole flow for one connector. Returns the ONE line the model may read. */
export async function runCard(o: SecretOptions, ctx: ExtensionContext, connector: string, prefill: Record<string, string> = {}): Promise<{ ok: boolean; text: string }> {
  const s = S[o.lang];
  const c = String(connector || "").trim().toLowerCase();
  if (!CONNECTOR.test(c)) return { ok: false, text: fill(s.refused, { c: c.slice(0, 40) }) };
  if (ctx.mode !== "tui" || !ctx.hasUI) return { ok: false, text: `${c}: ${s.needsUi}` };
  const made = await call(o, "POST", "/cards", { connector: c, prefill });
  if (made.status === 404) return { ok: false, text: s.off };
  const m = made.json as { id?: string; nonce?: string; card?: CardView } | null;
  if (!made.ok || !m?.id || !m.nonce || !m.card) return { ok: false, text: fill(s.refused, { c }) };
  const card = m.card;
  let values: Record<string, string> = {};
  try {
    for (const f of card.fields) {
      const label = fill(S[o.lang].plain, { label: card.label || c, field: f.label || f.key });
      let v: string | null | undefined;
      if (f.secret) v = await askMasked(ctx, fill(s.prompt, { label: card.label || c, field: f.label || f.key }));
      else v = await ctx.ui.input(label, f.value || f.placeholder || "");
      if (v == null) return { ok: false, text: `${c}: ${s.cancelled}` };
      if (v.trim()) values[f.key] = v.trim();
    }
    const saved = await call(o, "POST", `/cards/${encodeURIComponent(m.id)}/save`, { nonce: m.nonce, values });
    const out = (saved.json as { card?: CardView } | null)?.card;
    return { ok: !!out?.outcome && (out.outcome.status === "connected" || out.outcome.status === "saved_unverified"), text: outcomeLine(o.lang, c, saved.ok ? out?.outcome : { status: "failed" }) };
  } finally {
    values = {};                            // dropped on every path
  }
}

export function installSecrets(pi: ExtensionAPI, o: SecretOptions): void {
  const s = S[o.lang];
  pi.registerCommand("secret", {
    description: s.cmd,
    handler: async (args: string, ctx: ExtensionContext) => {
      const name = String(args || "").trim().split(/\s+/)[0] ?? "";
      if (!name) { ctx.ui.notify(s.usage, "info"); return; }
      const r = await runCard(o, ctx, name);
      ctx.ui.notify(r.text, r.ok ? "info" : "warning");
    },
  });
  let offered = false;
  pi.on("session_start", async (_e: unknown, ctx: ExtensionContext) => {
    if (offered || ctx.mode !== "tui") return;
    const probe = await call({ ...o, timeoutMs: 1500 }, "GET", "");
    if (!probe.ok) return;                  // the server has it off: the tool is never described to the model
    offered = true;
    const def = {
      name: "request_secret",
      label: "Ask for a secret",
      description: "Ask the PERSON to connect a service (paperless, immich...). They type the URL and key into a hidden prompt; you NEVER see them. Returns one line with the outcome. Never ask for a key in the chat. The person is asked before each call.",
      promptSnippet: "request_secret: connect a service through a hidden prompt (asks the person first)",
      parameters: {
        type: "object",
        properties: {
          connector: { type: "string", description: "The connector key, e.g. paperless." },
          prefill: { type: "object", additionalProperties: { type: "string" }, description: "Non-secret fields only, e.g. {\"url\": \"https://...\"}." },
        },
        required: ["connector"],
        additionalProperties: false,
      },
      async execute(_id: string, params: unknown, _signal: unknown, _upd: unknown, tctx: ExtensionContext) {
        const p = (params ?? {}) as { connector?: unknown; prefill?: unknown };
        const pre: Record<string, string> = {};
        if (p.prefill && typeof p.prefill === "object") for (const [k, v] of Object.entries(p.prefill as Record<string, unknown>)) if (typeof v === "string") pre[k] = v.slice(0, 500);
        const r = await runCard(o, tctx, String(p.connector ?? ""), pre);
        return { content: [{ type: "text" as const, text: r.text }], details: { ok: r.ok } };
      },
    } as unknown as ToolDefinition;
    pi.registerTool(def);
  });
}
