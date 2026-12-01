// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The ERI connection and the spend, in the terminal's status line (SPEC §480;
 * items 1 and 3 of the QuERI review):
 *
 *     ● eri.example.org · oggi 0,42 · mese 3,10/5,00 USD
 *
 * Every figure is the SERVER's: `GET {relay}/budget` reads the same ledger and
 * the same caps (the key's monthly budget, the person's own share of a shared
 * key) that make the relay answer 402. The client adds no price table and no
 * counter of its own; a server without the route (or without paid models)
 * shows the connection only. It refreshes at the start of a session and after
 * a run (driven by what the person does, never a timer), at most every 10 s,
 * and never in print/JSON/RPC mode.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { normalizeBaseUrl, type EriEndpoint } from "./provider.ts";

export interface BudgetSummary {
  currency: string;
  today: number;
  month: number;
  used: number;
  limit: number;
  label?: string;
}

export type BudgetResult =
  | { reachable: true; summary: BudgetSummary | null }
  | { reachable: false }
  | { reachable: true; rejected: true; summary: null };

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null);

/** `GET {baseUrl}/budget`: the person's spend and cap, or the reason there is none. Never throws. */
export async function fetchBudget(ep: EriEndpoint, opts: { fetch?: typeof fetch; timeoutMs?: number } = {}): Promise<BudgetResult> {
  try {
    const res = await (opts.fetch ?? fetch)(`${normalizeBaseUrl(ep.baseUrl)}/budget`, {
      headers: { authorization: `Bearer ${ep.token}`, accept: "application/json" },
      signal: AbortSignal.timeout(opts.timeoutMs ?? 4000),
      redirect: "error",
    });
    if (res.status === 401 || res.status === 403) return { reachable: true, rejected: true, summary: null };
    if (!res.ok) return { reachable: true, summary: null };
    const s = ((await res.json()) as { summary?: Record<string, unknown> | null } | null)?.summary;
    if (!s || typeof s !== "object") return { reachable: true, summary: null };
    const [today, month, used, limit] = [num(s.today), num(s.month), num(s.used), num(s.limit)];
    if (today === null || month === null || used === null || limit === null) return { reachable: true, summary: null };
    const cur = typeof s.currency === "string" && /^[A-Za-z]{3}$/.test(s.currency) ? s.currency.toUpperCase() : "";
    return { reachable: true, summary: { currency: cur, today, month, used, limit, label: typeof s.label === "string" ? s.label.slice(0, 40) : undefined } };
  } catch {
    return { reachable: false };
  }
}

const S = {
  it: { today: "oggi", month: "mese" },
  en: { today: "today", month: "month" },
} as const;

const money = (n: number, lang: Lang) => n.toLocaleString(lang === "it" ? "it-IT" : "en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** `today 0.42 · month 3.10/5.00 USD`, the server's figures only (also the `/doctor` line). */
export function spendText(b: BudgetSummary, lang: Lang): string {
  const s = S[lang];
  const warn = b.limit <= 0 || b.used / b.limit >= 0.8 ? " ⚠" : "";
  const cur = b.currency ? ` ${b.currency}` : "";
  return `${s.today} ${money(b.today, lang)} · ${s.month} ${money(b.used, lang)}/${money(b.limit, lang)}${cur}${warn}`;
}

/** The segment's text. A cap of 0 reads «finished»; ≥ 80 % of the cap gets a mark. */
export function statusText(host: string, r: BudgetResult, lang: Lang): string {
  if (!r.reachable) return `○ ${host}`;
  if ("rejected" in r) return `✗ ${host} · eri login`;
  if (!r.summary) return `● ${host}`;
  return `● ${host} · ${spendText(r.summary, lang)}`;
}

export interface BudgetOptions {
  lang: Lang;
  server: string;
  endpoint: EriEndpoint;
  /** Minimum gap between two server calls (ms); default 10 s. */
  minGapMs?: number;
  fetch?: typeof fetch;
  now?: () => number;
}

export function installBudget(pi: ExtensionAPI, o: BudgetOptions): { refresh: (ctx: ExtensionContext, force?: boolean) => Promise<void> } {
  let host = o.server;
  try {
    host = new URL(o.server).host;
  } catch {
    // keep the raw text
  }
  const now = o.now ?? Date.now;
  const gap = o.minGapMs ?? 10_000;
  let last = -Infinity;
  let busy = false;

  async function refresh(ctx: ExtensionContext, force = false): Promise<void> {
    if (ctx.mode !== "tui" || busy || (!force && now() - last < gap)) return;
    busy = true;
    last = now();
    try {
      const r = await fetchBudget(o.endpoint, { fetch: o.fetch });
      ctx.ui.setStatus("eri-server", statusText(host, r, o.lang));
    } finally {
      busy = false;
    }
  }

  pi.on("session_start", (_e, ctx) => {
    void refresh(ctx, true);
  });
  // a run may have spent: look again (the gap keeps this to once a minute)
  pi.on("agent_end", (_e, ctx) => {
    void refresh(ctx);
  });
  pi.on("session_shutdown", () => {
    last = Infinity; // nothing after the session is over
  });
  return { refresh };
}
