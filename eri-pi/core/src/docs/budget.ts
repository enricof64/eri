// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Per-turn budget, result text and Sources footer of the docs tools (port of eri-coding-mcp/docs_tools.py: the same
 * numbers and the same text, so the server and the pack behave alike). 4 searches, 3 opens, 4000 tokens of docs per
 * turn; 60 calls per session. Enforced here, not by the model.
 */
import type { Hit, OpenResult, SearchResult } from "./pack.ts";

export const MAX_SEARCHES = 4;
export const MAX_OPENS = 3;
export const MAX_TOKENS = 4000;
export const MAX_SESSION_CALLS = 60;
export const REFUSED = "docs budget for this turn used; answer from what you have or say what is missing";
export const NO_PACK = "no offline docs index on this machine";
const COPY_HINT: Record<string, string> = {
  ok: "copy: ok",
  ask: "copy: ask (<=6 lines of code, say where it comes from)",
  no: "copy: no (explain the idea, do not paste code)",
};

export const estTokens = (t: string): number => Math.max(1, Math.floor((t.length + 3) / 4));

export interface Source { id: string; attribution: string; opened: boolean }
export class Turn {
  searches = 0;
  opens = 0;
  tokens = 0;
  sources: Source[] = [];
}

export class DocsBudget {
  private turn = new Turn();
  private calls = 0;

  /** A new prompt run: fresh counters; the footer ledger is the caller's to read before this. */
  newTurn(): void {
    this.turn = new Turn();
  }
  get current(): Turn {
    return this.turn;
  }
  header(): string {
    const left = Math.max(0, MAX_TOKENS - this.turn.tokens);
    return `budget: ${this.turn.searches}/${MAX_SEARCHES} searches, ${this.turn.opens}/${MAX_OPENS} opens, ~${(left / 1000).toFixed(1)}k/${MAX_TOKENS / 1000}k tokens left this turn`;
  }
  /** null = go on (and the call is charged); otherwise the one-line refusal. */
  admit(kind: "search" | "open"): string | null {
    if (this.calls >= MAX_SESSION_CALLS) return "docs call limit for this session reached; answer from what you have";
    const t = this.turn;
    if (t.tokens >= MAX_TOKENS || (kind === "search" && t.searches >= MAX_SEARCHES) || (kind === "open" && t.opens >= MAX_OPENS)) return REFUSED;
    this.calls++;
    if (kind === "search") t.searches++;
    else t.opens++;
    return null;
  }
  refund(kind: "search" | "open"): void {
    this.calls = Math.max(0, this.calls - 1);
    if (kind === "search") this.turn.searches--;
    else this.turn.opens--;
  }
  charge(text: string): void {
    this.turn.tokens += estTokens(text);
  }
  record(entries: { id: string; attribution: string }[], opened: boolean): void {
    for (const e of entries) {
      const s = this.turn.sources.find((x) => x.id === e.id);
      if (s) s.opened = s.opened || opened;
      else this.turn.sources.push({ id: e.id, attribution: e.attribution, opened });
    }
  }
  /** Deterministic: opened units first, then the shown ones, at most 6 lines; "" when nothing was used. */
  footer(): string {
    const s = this.turn.sources;
    if (!s.length) return "";
    const ordered = [...s.filter((x) => x.opened), ...s.filter((x) => !x.opened)];
    return `Sources:\n${ordered.slice(0, 6).map((x) => `- ${x.attribution}`).join("\n")}`;
  }
}

type Meta = { source_label?: string; source: string; kind: string; accepted: boolean; score: number | null; year: number | null; licence: string | null; author: string | null };
function metaLine(r: Meta): string {
  const bits = [r.source_label || r.source, r.kind];
  if (r.kind === "qa") {
    bits.push(r.accepted ? "answer, accepted" : "answer");
    const sc = Math.trunc(r.score ?? 0);
    bits.push(`${sc >= 0 ? "+" : ""}${sc}`);
  }
  if (r.year) bits.push(String(r.year));
  bits.push(r.licence || "unknown licence");
  if (r.author) bits.push(`by ${r.author}`);
  return bits.filter(Boolean).join(", ");
}

export function formatSearch(query: string, data: SearchResult, budgetHeader: string): string {
  const res: Hit[] = data.results;
  const lines = [`docs_search "${query.slice(0, 80)}" -> ${res.length} result${res.length !== 1 ? "s" : ""} [mode: ${data.mode}; ${budgetHeader}]`];
  if (!res.length) lines.push(data.note || "no match; try other key terms, a `source`, or say what is missing");
  res.forEach((r, i) => {
    lines.push(`${i + 1}. id=${r.id}  ${metaLine(r)}  [${COPY_HINT[r.copy] ?? COPY_HINT.no}]`);
    lines.push(`   ${r.url}`);
    for (const l of r.excerpt.slice(0, 550).split("\n")) lines.push(`   ${l}`);
  });
  return lines.join("\n");
}

export function formatOpen(d: OpenResult, budgetHeader: string): string {
  return `docs_open id=${d.id} [${metaLine(d)}] [${COPY_HINT[d.copy] ?? COPY_HINT.no}; ${budgetHeader}]\n${d.url}\n${d.text}`;
}
