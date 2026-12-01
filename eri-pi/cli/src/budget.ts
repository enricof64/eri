// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Spending caps for the person's own API models (SPEC §789.7), shared with the ERI desktop apps.
 *
 * One file, `eri-budget.json` in the agent directory (`~/.eri/agent`, or ERI_CODING_AGENT_DIR), mode 0600, read and written by BOTH
 * `eri budget` and the desktop apps' «model on this computer» window, so a change in one is the value of the other:
 *
 *   { "version": 1, "per_conversation_usd": 2, "per_month_usd": 20, "providers": { "openrouter": { "per_month_usd": 50 } } }
 *
 * `providers` holds optional per-provider overrides (a source id: `openrouter`, an endpoint name); a cap of 0 is the person turning that
 * cap off. No secret in it. Pure logic plus two small file helpers.
 */
import { chmodSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";

export const DEFAULT_PER_CONVERSATION_USD = 2;
export const DEFAULT_PER_MONTH_USD = 20;
export const MAX_CAP_USD = 100_000;
export const BUDGET_FILE = "eri-budget.json";

export interface Caps {
  per_conversation_usd?: number;
  per_month_usd?: number;
}
export interface Budget {
  version: 1;
  per_conversation_usd: number;
  per_month_usd: number;
  providers: Record<string, Caps>;
}

const isCap = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v) && v >= 0 && v <= MAX_CAP_USD;
const isId = (s: string) => /^[a-z][a-z0-9-]{1,23}$/.test(s);

/** Anything unreadable or out of range falls back to the default for that field: a damaged file never removes the caps. */
export function parseBudget(raw: unknown): Budget {
  const o = raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as Record<string, unknown>) : {};
  const providers: Record<string, Caps> = {};
  const p = o.providers && typeof o.providers === "object" && !Array.isArray(o.providers) ? (o.providers as Record<string, unknown>) : {};
  for (const [id, v] of Object.entries(p)) {
    if (!isId(id) || !v || typeof v !== "object") continue;
    const c = v as Record<string, unknown>;
    const caps: Caps = {};
    if (isCap(c.per_conversation_usd)) caps.per_conversation_usd = c.per_conversation_usd;
    if (isCap(c.per_month_usd)) caps.per_month_usd = c.per_month_usd;
    if (Object.keys(caps).length) providers[id] = caps;
  }
  return {
    version: 1,
    per_conversation_usd: isCap(o.per_conversation_usd) ? o.per_conversation_usd : DEFAULT_PER_CONVERSATION_USD,
    per_month_usd: isCap(o.per_month_usd) ? o.per_month_usd : DEFAULT_PER_MONTH_USD,
    providers,
  };
}

/** The caps that apply to one source: its override, else the defaults. */
export function capsFor(b: Budget, id: string): { perConversation: number; perMonth: number } {
  const c = b.providers[id] ?? {};
  return { perConversation: c.per_conversation_usd ?? b.per_conversation_usd, perMonth: c.per_month_usd ?? b.per_month_usd };
}

/** Parses «5», «0.5», «5,50»: dollars, 0..100000. Null when it is not a cap. */
export function parseCap(s: string | undefined): number | null {
  if (s === undefined || !/^\d+([.,]\d+)?$/.test(s.trim())) return null;
  const n = Number(s.trim().replace(",", "."));
  return isCap(n) ? n : null;
}

export function setCaps(b: Budget, o: { provider?: string; perConversation?: number; perMonth?: number }): Budget {
  const next: Budget = { ...b, providers: { ...b.providers } };
  if (o.provider) {
    const c = { ...(next.providers[o.provider] ?? {}) };
    if (o.perConversation !== undefined) c.per_conversation_usd = o.perConversation;
    if (o.perMonth !== undefined) c.per_month_usd = o.perMonth;
    next.providers[o.provider] = c;
  } else {
    if (o.perConversation !== undefined) next.per_conversation_usd = o.perConversation;
    if (o.perMonth !== undefined) next.per_month_usd = o.perMonth;
  }
  return next;
}

export const budgetPath = (dir: string) => join(dir, BUDGET_FILE);

export function readBudget(dir: string): Budget {
  try {
    return parseBudget(JSON.parse(readFileSync(budgetPath(dir), "utf8")));
  } catch {
    return parseBudget(null);
  }
}

export function writeBudget(dir: string, b: Budget): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const path = budgetPath(dir);
  const tmp = `${path}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(b, null, 2)}\n`, { mode: 0o600 });
  chmodSync(tmp, 0o600);
  renameSync(tmp, path);
}
