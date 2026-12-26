// SPDX-License-Identifier: MPL-2.0
/**
 * The live activity line of a local session (plan §7.3, SPEC §90 for the
 * remote one): what the agent is doing right now, for how long, and its
 * numbers — `Scrivo · 7.2 s · 42 tok/s · 380 tok · ttft 0.8 s`.
 *
 * A pure reducer over Pi's events, so the same code can later feed the runner
 * (plan §6.4, M2). The wording and the number formats are the web's
 * (`tab.chat.code.activity.*`, `fmtElapsed`/`fmtTok`/`fmtRate` in
 * eri-brain-dashboard/js/chat/code.js): a test compares them.
 *
 * Tokens while streaming are counted per delta (≈ tokens, like the egress
 * proxy); the final `usage` of the message replaces the count.
 */
import type { Lang } from "./i18n.ts";

export type Phase = "idle" | "requesting" | "thinking" | "generating" | "tool" | "waiting_approval" | "compacting";

export interface Activity {
  phase: Phase;
  /** When the current phase started (ms). */
  since: number;
  /** When the current model call was sent (ms), for TTFT and tok/s. */
  callStart: number | null;
  firstTokenAt: number | null;
  /** Reasoning and answer deltas of the current call. */
  thinkTokens: number;
  tokens: number;
  ttftMs: number | null;
  tps: number | null;
  tool: string | null;
  /** Usage of the last finished call. */
  last: { input: number; output: number; cacheRead: number } | null;
}

export const IDLE: Activity = {
  phase: "idle",
  since: 0,
  callStart: null,
  firstTokenAt: null,
  thinkTokens: 0,
  tokens: 0,
  ttftMs: null,
  tps: null,
  tool: null,
  last: null,
};

/** The subset of Pi's extension events the line follows. */
export type ActivityEvent =
  | { type: "agent_start" }
  | { type: "agent_end" }
  | { type: "turn_start" }
  | { type: "message_update"; assistantMessageEvent?: { type?: string } }
  | { type: "message_end"; message?: { role?: string; usage?: { input?: number; output?: number; cacheRead?: number } } }
  | { type: "tool_execution_start"; toolName?: string; parentToolCallId?: string }
  | { type: "tool_execution_end"; parentToolCallId?: string }
  | { type: "approval"; waiting: boolean }
  | { type: "compaction"; running: boolean };

const go = (a: Activity, phase: Phase, now: number): Activity => (a.phase === phase ? a : { ...a, phase, since: now });

function speed(a: Activity, now: number): number | null {
  const n = a.tokens + a.thinkTokens;
  if (a.firstTokenAt === null || n < 2) return a.tps;
  const s = (now - a.firstTokenAt) / 1000;
  return s > 0.25 ? n / s : a.tps;
}

export function reduce(a: Activity, ev: ActivityEvent, now: number): Activity {
  switch (ev.type) {
    case "agent_start":
      return { ...IDLE, last: a.last, phase: "requesting", since: now, callStart: now };
    case "agent_end":
      return { ...go(a, "idle", now), tool: null };
    case "turn_start":
      return { ...go(a, "requesting", now), callStart: now, firstTokenAt: null, thinkTokens: 0, tokens: 0, ttftMs: null, tps: null };
    case "message_update": {
      const t = ev.assistantMessageEvent?.type ?? "";
      const thinking = t.startsWith("thinking");
      const answer = t === "text_delta" || t.startsWith("toolcall");
      if (!thinking && !answer) return a;
      const first = a.firstTokenAt === null;
      const callStart = a.callStart ?? now;
      const next: Activity = {
        ...go(a, thinking ? "thinking" : "generating", now),
        callStart,
        firstTokenAt: first ? now : a.firstTokenAt,
        ttftMs: first ? now - callStart : a.ttftMs,
        thinkTokens: a.thinkTokens + (t === "thinking_delta" ? 1 : 0),
        tokens: a.tokens + (t === "text_delta" || t === "toolcall_delta" ? 1 : 0),
      };
      return { ...next, tps: speed(next, now) };
    }
    case "message_end": {
      if (ev.message?.role !== "assistant") return a;
      const u = ev.message.usage ?? {};
      const out = Number(u.output) || 0;
      const tps = a.firstTokenAt !== null && out > 0 && now > a.firstTokenAt ? out / ((now - a.firstTokenAt) / 1000) : a.tps;
      return {
        ...a,
        tps,
        tokens: out || a.tokens,
        thinkTokens: out ? 0 : a.thinkTokens,
        last: { input: Number(u.input) || 0, output: out, cacheRead: Number(u.cacheRead) || 0 },
      };
    }
    case "tool_execution_start":
      if (ev.parentToolCallId) return a;
      return { ...go(a, "tool", now), tool: ev.toolName ?? "" };
    case "tool_execution_end":
      if (ev.parentToolCallId) return a;
      // the tool result goes back to the model: a new call starts now
      return { ...go(a, "requesting", now), tool: null, callStart: now, firstTokenAt: null, thinkTokens: 0, tokens: 0, ttftMs: null, tps: null };
    case "approval":
      return ev.waiting ? go(a, "waiting_approval", now) : go(a, a.tool ? "tool" : "requesting", now);
    case "compaction":
      return ev.running ? go(a, "compacting", now) : go(a, "idle", now);
  }
}

// ── formats: the web's (eri-brain-dashboard/js/chat/code.js) ──────────────────────

export function fmtDuration(seconds: number): string {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

export function fmtElapsed(ms: number): string {
  const v = Math.max(0, Number(ms) || 0);
  if (v < 10000) return `${(Math.round(v / 100) / 10).toString()} s`;
  if (v < 60000) return `${Math.floor(v / 1000)} s`;
  return fmtDuration(v / 1000);
}

export function fmtTokens(n: number): string {
  const v = Math.max(0, Number(n) || 0);
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1).replace(/\.0$/, "")}M`;
  if (v >= 1000) return `${Math.round(v / 1000)}k`;
  return String(Math.round(v));
}

export function fmtTok(n: number): string {
  const v = Math.max(0, Number(n) || 0);
  if (v >= 1000 && v < 10000) return `${(Math.round(v / 100) / 10).toString()}k`;
  return fmtTokens(v);
}

export function fmtRate(tps: number): string {
  const v = Number(tps) || 0;
  return `${v < 10 ? Math.round(v * 10) / 10 : Math.round(v)} tok/s`;
}

/** The web's `tab.chat.code.activity.*` strings this line uses (a test keeps them equal). */
export const ACTIVITY_STRINGS: Record<Lang, Record<string, string>> = {
  it: {
    requesting: "Aspetto il modello",
    thinking: "Ragiono",
    generating: "Scrivo",
    tool: "Eseguo {tool}",
    compacting: "Compatto il contesto",
  },
  en: {
    requesting: "Waiting for the model",
    thinking: "Thinking",
    generating: "Writing",
    tool: "Running {tool}",
    compacting: "Compacting the context",
  },
};

const LOCAL_STRINGS: Record<Lang, Record<string, string>> = {
  // the web's says «on the phone»: here the approval is in this terminal
  it: { waiting_approval: "Aspetto la tua approvazione" },
  en: { waiting_approval: "Waiting for your approval" },
};

/** The line's text, or null when idle. */
export function activityText(a: Activity, now: number, lang: Lang): string | null {
  if (a.phase === "idle") return null;
  const s = { ...ACTIVITY_STRINGS[lang], ...LOCAL_STRINGS[lang] };
  const title = (s[a.phase] ?? a.phase).replace("{tool}", a.tool ?? "");
  const parts = [title, fmtElapsed(now - a.since)];
  if (a.phase === "thinking" || a.phase === "generating") {
    const tps = speed(a, now);
    if (tps !== null && Number.isFinite(tps)) parts.push(fmtRate(tps));
    const n = a.tokens + a.thinkTokens;
    if (n > 0) parts.push(`${fmtTok(n)} tok`);
    if (a.ttftMs !== null) parts.push(`ttft ${fmtElapsed(a.ttftMs)}`);
  }
  return parts.join(" · ");
}
