// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Pi session entries -> the mirror's events (design 2026-11-16 §3.2).
 *
 * Built from the session's ENTRIES, not from live events: the sequence of a
 * session's events is a pure function of its entries, so the same entry always
 * has the same `seq` and `id`, a restart or an offline period resumes from the
 * server's `last_seq`, and nothing is queued in a second place.
 *
 * Everything here is redacted (`Redactor`) before it leaves this function.
 */
import type { Redactor } from "./redact.ts";

export interface MirrorEvent {
  id: string;
  seq: number;
  ts: number;
  kind: "message" | "tool_call" | "tool_result" | "model" | "compaction" | "board";
  body: Record<string, unknown>;
}

/** The part of a Pi entry this module reads (kept structural: no Pi types leak into the wire format). */
export interface EntryLike {
  type: string;
  id: string;
  timestamp?: string;
  message?: Record<string, unknown>;
  provider?: string;
  modelId?: string;
  summary?: string;
  tokensBefore?: number;
  /** `custom` entries: the session board (SPEC §779) is the one the mirror reads. */
  customType?: string;
  data?: unknown;
}

/** The board as the mirror carries it (SPEC §779.4): trimmed, every free text through the redactor. */
export function boardBody(data: unknown, r: Redactor): Record<string, unknown> | null {
  const b = data as { rev?: unknown; state?: unknown; running_card?: unknown; review_each?: unknown; subagents?: unknown; cards?: unknown } | null;
  if (!b || typeof b !== "object" || !Array.isArray(b.cards) || typeof b.rev !== "number") return null;
  const t = (s: unknown, n: number) => r.text(String(s ?? "")).slice(0, n);
  const cards = (b.cards as Record<string, unknown>[]).slice(0, 60).map((c) => ({
    id: t(c.id, 40), n: c.n, title: t(c.title, 120), prompt: t(c.prompt, 2000), column: c.column, rank: c.rank, priority: c.priority,
    deps: Array.isArray(c.deps) ? c.deps.slice(0, 60).map((d) => t(d, 40)) : [], source: c.source, executor: c.executor, context: c.context,
    verify: c.verify, attempts: c.attempts, elapsed_s: c.elapsed_s, result: t(c.result, 600),
    blocked: c.blocked && typeof c.blocked === "object" ? { reason: (c.blocked as Record<string, unknown>).reason, text: t((c.blocked as Record<string, unknown>).text, 300) } : null,
  }));
  return { rev: b.rev, state: b.state, running_card: b.running_card ?? null, review_each: !!b.review_each, subagents: b.subagents, cards, order: cards.map((c) => c.id) };
}

export const MAX_TEXT = 24 * 1024;
export const MAX_EVENT_JSON = 56 * 1024;

const WITHHELD = (why: string) => `[withheld: ${why}]`;

function clip(s: string): { text: string; truncated?: true } {
  return s.length > MAX_TEXT ? { text: `${s.slice(0, MAX_TEXT)}…`, truncated: true } : { text: s };
}

function textOf(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  const out: string[] = [];
  for (const p of content as Record<string, unknown>[]) {
    if (p?.type === "text" && typeof p.text === "string") out.push(p.text);
    else if (p?.type === "image") out.push("[image]");
  }
  return out.join("\n");
}

const pathOf = (args: Record<string, unknown>): string => {
  for (const k of ["path", "file_path", "filePath", "file"]) if (typeof args[k] === "string") return args[k] as string;
  return "";
};

interface Call {
  name: string;
  args: Record<string, unknown>;
  withheld: string | null;
}

/**
 * The entries a session may mirror: everything up to (not including) the first turn that did NOT go through the `eri` provider.
 * Content that never reached the person's server (their own provider's turns) must not newly reach it through the mirror, and
 * the mirror does not resume after a switch back: the cut is final for that session.
 */
export function mirrorable(entries: readonly EntryLike[]): readonly EntryLike[] {
  let cut = entries.length;
  for (let i = 0; i < entries.length; i++) {
    const en = entries[i];
    const foreign =
      (en.type === "message" && en.message?.role === "assistant" && typeof en.message.provider === "string" && en.message.provider !== "eri") ||
      (en.type === "model_change" && typeof en.provider === "string" && en.provider !== "eri");
    if (!foreign) continue;
    cut = i;
    // the prompt that led to it never reached the server either
    if (en.type === "message") for (let j = i - 1; j >= 0; j--) if (entries[j].type === "message" && entries[j].message?.role === "user") { cut = j; break; }
    break;
  }
  return entries.slice(0, cut);
}

/** Incremental: entries are append-only, so each is redacted and converted once (a long session is not re-done every turn). */
export class EventBuilder {
  readonly events: MirrorEvent[] = [];
  private calls = new Map<string, Call>();
  private seen = 0;
  private r: Redactor;
  constructor(r: Redactor) {
    this.r = r;
  }

  /** The redactor that built these events: title, folder and project go through the SAME value set. */
  get redactor(): Redactor {
    return this.r;
  }

  /** Adds the entries not seen yet (the array is the session's whole, mirrorable list). */
  add(entries: readonly EntryLike[]): void {
    for (; this.seen < entries.length; this.seen++) this.one(entries[this.seen]);
  }

  private one(en: EntryLike): void {
    const r = this.r;
    const out = this.events;
    const calls = this.calls;
    const push = (e: Omit<MirrorEvent, "seq">) => {
      let ev: MirrorEvent = { ...e, seq: out.length };
      if (JSON.stringify(ev.body).length > MAX_EVENT_JSON) ev = { ...ev, body: { ...ev.body, text: "[too large]", args: undefined, truncated: true } };
      out.push(ev);
    };
    {
    const ts = en.timestamp ? Date.parse(en.timestamp) / 1000 : Date.now() / 1000;
    const m = en.message;
    if (en.type === "message" && m) {
      const role = m.role;
      if (role === "user") {
        const c = clip(r.text(textOf(m.content)));
        push({ id: en.id, ts, kind: "message", body: { role: "user", ...c } });
      } else if (role === "assistant") {
        const parts = Array.isArray(m.content) ? (m.content as Record<string, unknown>[]) : [];
        const text = parts.filter((p) => p.type === "text" && typeof p.text === "string").map((p) => p.text as string).join("\n");
        const usage = m.usage as Record<string, unknown> | undefined;
        const body: Record<string, unknown> = { role: "assistant", ...clip(r.text(text)), model: typeof m.model === "string" ? r.text(m.model) : undefined };
        if (usage) body.usage = { input: Number(usage.input) || 0, output: Number(usage.output) || 0, model: body.model };
        if (text || !parts.some((p) => p.type === "toolCall")) push({ id: en.id, ts, kind: "message", body });
        parts.filter((p) => p.type === "toolCall").forEach((p, i) => {
          const args = (p.arguments as Record<string, unknown>) ?? {};
          const name = String(p.name ?? "");
          const path = pathOf(args);
          const withheld =
            name === "bash" && typeof args.command === "string"
              ? r.withheldCommand(args.command)
              : name === "read" || path ? r.withheldPath(path) : null;
          calls.set(String(p.id), { name, args, withheld });
          const clean = r.json(args) as Record<string, unknown>;
          // never mirror what a write/edit puts into a withheld file
          if (path && r.withheldPath(path) && ("content" in clean || "newText" in clean || "oldText" in clean)) {
            for (const k of ["content", "newText", "oldText"]) if (k in clean) clean[k] = WITHHELD("secret-file");
          }
          push({ id: `${en.id}:c${i}`, ts, kind: "tool_call", body: { tool: r.text(name), call: r.text(String(p.id)), args: clean } });
        });
      } else if (role === "toolResult") {
        const call = calls.get(String(m.toolCallId));
        const withheld = call?.withheld ?? null;
        const raw = withheld ? WITHHELD(withheld) : r.text(textOf(m.content));
        push({
          id: en.id,
          ts,
          kind: "tool_result",
          body: { tool: r.text(String(m.toolName ?? call?.name ?? "")), call: r.text(String(m.toolCallId ?? "")), ok: m.isError !== true, ...clip(raw) },
        });
      } else if (role === "bashExecution") {
        const cmd = String(m.command ?? "");
        const withheld = r.withheldCommand(cmd);
        push({
          id: en.id,
          ts,
          kind: "tool_result",
          body: { tool: "user_bash", command: r.text(cmd), ok: m.exitCode === 0, exit: m.exitCode ?? null, ...clip(withheld ? WITHHELD(withheld) : r.text(String(m.output ?? ""))) },
        });
      }
    } else if (en.type === "model_change") {
      push({ id: en.id, ts, kind: "model", body: { provider: r.text(String(en.provider ?? "")), model: r.text(String(en.modelId ?? "")) } });
    } else if (en.type === "compaction") {
      push({ id: en.id, ts, kind: "compaction", body: { tokens_before: en.tokensBefore ?? null, ...clip(r.text(String(en.summary ?? ""))) } });
    } else if (en.type === "custom" && en.customType === "eri.board") {
      const body = boardBody(en.data, r);
      if (body) push({ id: en.id, ts, kind: "board", body });
    }
    // everything else (thinking levels, labels, other custom entries, usage) is not mirrored
    }
  }
}

export function toEvents(entries: readonly EntryLike[], r: Redactor): MirrorEvent[] {
  const b = new EventBuilder(r);
  b.add(mirrorable(entries));
  return b.events;
}
