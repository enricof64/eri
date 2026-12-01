// SPDX-License-Identifier: AGPL-3.0-only
/**
 * What the current model costs, in the status line (SPEC §776): QuERI also runs on a local model or on the
 * person's own API key, with no ERI server whose ledger could say it (budget.ts covers that case).
 *
 *   paid     a model with a catalog price: «≈ $0.0420 this session», the sum of what Pi computed per answer
 *   local    a model on this machine or network: nothing to pay
 *   unknown  an endpoint with no price: said so, never shown as «free»
 *   server   the ERI server's own models: its budget segment is the authority, nothing is added here
 *
 * Pi already computes each answer's cost from the model's price (`usage.cost.total`); this file only adds the
 * running total and the three honest labels. It never invents a price.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { PROVIDER_ID } from "./provider.ts";

export type CostKind = "server" | "local" | "unknown" | "paid";

export interface CostModel {
  provider?: string;
  baseUrl?: string;
  cost?: { input?: number; output?: number; cacheRead?: number; cacheWrite?: number };
}

const LOCAL_HOST = /^(localhost|127(?:\.\d{1,3}){3}|\[::1\]|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|[a-z0-9-]+\.local)$/i;

/** True for an endpoint on this machine or on a private network: llama.cpp, MLX, Ollama, LM Studio. */
export function isLocalUrl(baseUrl: string | undefined): boolean {
  if (!baseUrl) return false;
  try {
    return LOCAL_HOST.test(new URL(baseUrl).hostname);
  } catch {
    return false;
  }
}

export function costKind(m: CostModel | undefined): CostKind | null {
  if (!m?.provider) return null;
  if (m.provider === PROVIDER_ID) return "server";
  if (m.provider === "local" || isLocalUrl(m.baseUrl)) return "local";
  const c = m.cost;
  return c && ((c.input ?? 0) > 0 || (c.output ?? 0) > 0) ? "paid" : "unknown";
}

const T = {
  it: {
    local: "locale · nessun costo",
    unknown: "prezzo non noto",
    paid: "≈ {n} in questa sessione",
    desc: "Spesa della sessione: modello, token, consulti",
    server: "Modello del server ERI: la spesa è nel budget del server (/doctor).",
    report: "{model}: {label}\nRisposte: {turns} · token {input} in / {output} out\nConsulti al consulente a pagamento: {advisor} (il costo è del provider: lo conta il relay, non questo conteggio)",
  },
  en: {
    local: "local · no cost",
    unknown: "price unknown",
    paid: "≈ {n} this session",
    desc: "Session spend: model, tokens, advisor consultations",
    server: "ERI server model: the spend is in the server's budget (/doctor).",
    report: "{model}: {label}\nAnswers: {turns} · tokens {input} in / {output} out\nPaid advisor consultations: {advisor} (the cost is the provider's: the relay counts it, not this tally)",
  },
} as const;

/** The status segment, or null when there is nothing to say (the server's models, or no model yet). */
export function costLabel(kind: CostKind | null, spent: number, lang: Lang): string | null {
  if (!kind || kind === "server") return null;
  const s = T[lang];
  if (kind === "paid") return s.paid.replace("{n}", `$${spent.toFixed(spent < 1 ? 4 : 2)}`);
  return s[kind];
}

/** The `usage.cost.total` of an assistant message, 0 when it has none. */
export function messageCost(message: unknown): number {
  const m = message as { role?: unknown; usage?: { cost?: { total?: unknown } } } | null;
  const v = m?.role === "assistant" ? m.usage?.cost?.total : 0;
  return typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0;
}

/** `usage` of an assistant message: input and output tokens, 0 when absent. */
export function messageTokens(message: unknown): { input: number; output: number } {
  const m = message as { role?: unknown; usage?: { input?: unknown; output?: unknown } } | null;
  if (m?.role !== "assistant") return { input: 0, output: 0 };
  const n = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : 0);
  return { input: n(m.usage?.input), output: n(m.usage?.output) };
}

export function installSessionCost(pi: ExtensionAPI, o: { lang: Lang }): void {
  let spent = 0;
  let turns = 0;
  let tin = 0;
  let tout = 0;
  let advisor = 0;
  let modelName = "";
  let kind: CostKind | null = null;
  const show = (ctx: ExtensionContext) => {
    if (ctx.mode !== "tui") return;
    ctx.ui.setStatus("eri-cost", costLabel(kind, spent, o.lang) ?? undefined);
  };
  pi.on("session_start", (_e, ctx) => {
    spent = turns = tin = tout = advisor = 0;
    kind = costKind(ctx.model as CostModel | undefined);
    modelName = String((ctx.model as { id?: string } | undefined)?.id ?? "");
    show(ctx);
  });
  pi.on("model_select", (e, ctx) => {
    kind = costKind(e.model as CostModel);
    modelName = String((e.model as { id?: string } | undefined)?.id ?? modelName);
    show(ctx);
  });
  pi.on("message_end", (e, ctx) => {
    const t = messageTokens(e.message);
    if (t.input || t.output) turns++;
    tin += t.input;
    tout += t.output;
    const c = messageCost(e.message);
    if (!c) return;
    spent += c;
    show(ctx);
  });
  pi.on("tool_result", (e) => {
    if ((e as { toolName?: string }).toolName === "advisor" && !e.isError) advisor++;
    return undefined;
  });
  pi.registerCommand("cost", {
    description: T[o.lang].desc,
    handler: async (_args, ctx) => {
      const s = T[o.lang];
      const label = costLabel(kind, spent, o.lang);
      if (kind === "server" || !label) {
        ctx.ui.notify(`${s.server}\n${s.report.split("\n").slice(1).join("\n").replace("{turns}", String(turns)).replace("{input}", String(tin)).replace("{output}", String(tout)).replace("{advisor}", String(advisor))}`, "info");
        return;
      }
      ctx.ui.notify(s.report.replace("{model}", modelName || "-").replace("{label}", label).replace("{turns}", String(turns)).replace("{input}", String(tin)).replace("{output}", String(tout)).replace("{advisor}", String(advisor)), "info");
    },
  });
}
