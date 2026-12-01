// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Context fit (SPEC §141): the ERI layer keeps every request Pi sends inside
 * the model's real context, in the eri CLI and in ERI Code alike (the runner
 * loads it from gate.ts, the CLI from index.ts).
 *
 *   - the window Pi believes is the backend's context minus a safety margin
 *     (ERI_CONTEXT_MARGIN, default 15%; provider.ts / engine.py apply it);
 *   - one tool result never takes more than ERI_TOOL_RESULT_MAX_CHARS of the
 *     history (head and tail kept, the cut is said);
 *   - compaction is ERI's own: the summary request is sized for the window
 *     (chunked when the history to summarize does not fit), thinking off when
 *     the route allows it, the summary bounded so it can always be re-emitted,
 *     the cumulative file lists kept out of the text the model has to rewrite,
 *     and, if the model still cannot produce it, a mechanical summary instead
 *     of a failed compaction — the session always gets its room back;
 *   - the server's «Context size has been exceeded.» (llama.cpp: the shared KV
 *     cache of the parallel slots is full) is read as an overflow when this
 *     session is the big one, so Pi compacts once and retries instead of
 *     re-sending the same request.
 *
 * Token counts: Pi trusts the provider's usage for everything up to the last
 * answer; only what came after is estimated. For sizing the summary request
 * this module uses a conservative chars-per-token (2.5, the Qwen tokenizer on
 * code, JSON and Italian is 2.5–3.5, dense documents ~1.8), calibrated down
 * from the session's own usage when there is enough of it.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { convertToLlm, serializeConversation } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";

export const DEFAULT_CONTEXT_MARGIN = 0.15;
export const MAX_CONTEXT_MARGIN = 0.5;
export const DEFAULT_TOOL_RESULT_MAX_CHARS = 24000;
export const DEFAULT_CHARS_PER_TOKEN = 2.5;
/** Room for the summarization instructions and the system prompt of that call. */
export const SUMMARY_PROMPT_OVERHEAD_TOKENS = 2048;
/** The summary's own size: what the next compaction must be able to re-emit. */
export const SUMMARY_TARGET_WORDS = 1200;
export const SUMMARY_MAX_CHARS = 16000;
/** Files listed after the summary (Pi keeps them cumulatively: they would grow without end). */
export const FILE_LIST_MAX = 60;
/** Own context share above which a full shared KV cache is this session's overflow. */
export const KV_FULL_SHARE = 0.5;

const num = (v: string | undefined): number | undefined => {
  if (v === undefined || v.trim() === "") return undefined;
  const n = Number(v);
  return Number.isFinite(n) ? n : undefined;
};

/** ERI_CONTEXT_MARGIN as a fraction (0.15) or a percentage (15), within [0, 0.5]. */
export function contextMargin(env: NodeJS.ProcessEnv = process.env): number {
  let m = num(env.ERI_CONTEXT_MARGIN);
  if (m === undefined) return DEFAULT_CONTEXT_MARGIN;
  if (m > 1) m = m / 100;
  return Math.min(MAX_CONTEXT_MARGIN, Math.max(0, m));
}

/** The window Pi is given: the backend's context minus the margin, never above it. */
export function effectiveWindow(backendCtx: number, margin: number = DEFAULT_CONTEXT_MARGIN): number {
  const ctx = Math.max(0, Math.floor(backendCtx));
  const m = Math.min(MAX_CONTEXT_MARGIN, Math.max(0, Number.isFinite(margin) ? margin : DEFAULT_CONTEXT_MARGIN));
  return Math.min(ctx, Math.floor(ctx * (1 - m)));
}

export function toolResultMaxChars(env: NodeJS.ProcessEnv = process.env): number {
  const n = num(env.ERI_TOOL_RESULT_MAX_CHARS);
  return n !== undefined && n >= 2000 ? Math.floor(n) : DEFAULT_TOOL_RESULT_MAX_CHARS;
}

/** Head (2/3) and tail (1/3) of an over-long text, with the cut said in between. */
export function capText(text: string, maxChars: number): string {
  if (text.length <= maxChars) return text;
  const note = `\n\n[… ${text.length - maxChars} characters cut by ERI to fit the model's context: read the rest in smaller pieces (offset/limit, head/tail, a narrower grep) …]\n\n`;
  const keep = Math.max(0, maxChars - note.length);
  const head = Math.ceil((keep * 2) / 3);
  return text.slice(0, head) + note + text.slice(text.length - (keep - head));
}

export const estimateTextTokens = (text: string, charsPerToken: number = DEFAULT_CHARS_PER_TOKEN): number =>
  Math.ceil(text.length / Math.max(1, charsPerToken));

interface UsageLike {
  input?: number;
  cacheRead?: number;
  cacheWrite?: number;
}

/** Characters of a message as Pi's estimator counts them (text, thinking, tool calls). */
function messageChars(m: any): number {
  const c = m?.content;
  if (typeof c === "string") return c.length;
  let n = 0;
  if (Array.isArray(c)) {
    for (const b of c) {
      if (b?.type === "text") n += String(b.text ?? "").length;
      else if (b?.type === "thinking") n += String(b.thinking ?? "").length;
      else if (b?.type === "toolCall") n += String(b.name ?? "").length + JSON.stringify(b.arguments ?? {}).length;
      else if (b?.type === "image") n += 4800;
    }
  }
  if (typeof m?.summary === "string") n += m.summary.length;
  if (typeof m?.output === "string") n += m.output.length + String(m.command ?? "").length;
  return n;
}

/**
 * Chars per token measured on this session: the characters sent before the
 * last answer against the prompt tokens the server reported for it. Only with
 * enough content (the system prompt and tool schemas, not counted here, would
 * otherwise dominate), never above the default and never below 1.5.
 */
export function calibratedCharsPerToken(messages: readonly any[]): number {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m?.role !== "assistant" || m.stopReason === "error" || m.stopReason === "aborted") continue;
    const u = (m.usage ?? {}) as UsageLike;
    const prompt = (u.input ?? 0) + (u.cacheRead ?? 0) + (u.cacheWrite ?? 0);
    if (prompt < 20000) return DEFAULT_CHARS_PER_TOKEN;
    let chars = 0;
    for (let j = 0; j < i; j++) chars += messageChars(messages[j]);
    return Math.min(DEFAULT_CHARS_PER_TOKEN, Math.max(1.5, chars / prompt));
  }
  return DEFAULT_CHARS_PER_TOKEN;
}

/**
 * Split serialized messages into chunks of at most `budgetChars`, in order.
 * A single item over the budget is cut to it (capText), never dropped.
 */
export function planChunks(items: readonly string[], budgetChars: number): string[][] {
  const budget = Math.max(1000, Math.floor(budgetChars));
  const out: string[][] = [];
  let cur: string[] = [];
  let size = 0;
  for (const raw of items) {
    const it = raw.length > budget ? capText(raw, budget) : raw;
    if (cur.length && size + it.length + 2 > budget) {
      out.push(cur);
      cur = [];
      size = 0;
    }
    cur.push(it);
    size += it.length + 2;
  }
  if (cur.length) out.push(cur);
  return out;
}

export interface SummaryBudget {
  /** max_tokens of the summarization call (reasoning, if any, included). */
  maxTokens: number;
  /** Characters of conversation one call may carry. */
  inputChars: number;
}

/**
 * The summarization call must fit the same window: prompt + previous summary +
 * conversation + answer <= window. The answer gets at least 16k tokens (the
 * server may reason first, up to its own budget) and at most a quarter of it.
 */
export function summaryBudget(
  window: number,
  modelMaxTokens: number,
  previousSummaryChars: number,
  charsPerToken: number = DEFAULT_CHARS_PER_TOKEN,
): SummaryBudget {
  const maxTokens = Math.max(1024, Math.min(Math.max(modelMaxTokens || 0, 16384), Math.floor(window / 4)));
  const prevTokens = Math.ceil(Math.min(previousSummaryChars, SUMMARY_MAX_CHARS * 2) / Math.max(1, charsPerToken));
  const inputTokens = Math.max(1024, window - maxTokens - SUMMARY_PROMPT_OVERHEAD_TOKENS - prevTokens);
  return { maxTokens, inputChars: Math.floor(inputTokens * charsPerToken) };
}

const FILE_TAGS = /\n*<(read-files|modified-files)>[\s\S]*?<\/\1>/g;

/** The summary without Pi's cumulative file lists (they are re-added from the session's file operations). */
export const stripFileLists = (summary: string): string => summary.replace(FILE_TAGS, "").trimEnd();

export interface FileOps {
  read: Set<string>;
  written: Set<string>;
  edited: Set<string>;
}

/** Pi's `<read-files>` / `<modified-files>` blocks, at most FILE_LIST_MAX each (the most recent). */
export function fileListsBlock(ops: FileOps | undefined): { text: string; readFiles: string[]; modifiedFiles: string[] } {
  if (!ops) return { text: "", readFiles: [], modifiedFiles: [] };
  const modifiedAll = [...new Set([...ops.edited, ...ops.written])];
  const readAll = [...ops.read].filter((f) => !modifiedAll.includes(f));
  const modifiedFiles = modifiedAll.slice(-FILE_LIST_MAX).sort();
  const readFiles = readAll.slice(-FILE_LIST_MAX).sort();
  const parts: string[] = [];
  if (readFiles.length) parts.push(`<read-files>\n${readFiles.join("\n")}\n</read-files>`);
  if (modifiedFiles.length) parts.push(`<modified-files>\n${modifiedFiles.join("\n")}\n</modified-files>`);
  return { text: parts.length ? `\n\n${parts.join("\n\n")}` : "", readFiles, modifiedFiles };
}

/** llama.cpp's «the shared KV cache is full» (mid-stream, every slot loses its request). */
export const isKvCacheFull = (msg: string | undefined): boolean => !!msg && /context size has been exceeded/i.test(msg);

/** Any «this request is larger than the context» answer (llama.cpp, LiteLLM, OpenAI-style). */
export function isContextExceeded(msg: string | undefined): boolean {
  if (!msg) return false;
  return (
    isKvCacheFull(msg) ||
    /exceeds the available context size|maximum context length|context ?window ?exceeded|context_length_exceeded|prompt is too long/i.test(msg)
  );
}

/** The marker Pi's overflow detection reads (pi-ai OVERFLOW_PATTERNS: llama.cpp server). */
const OVERFLOW_NOTE = " (the request exceeds the available context size: the server's shared context is full)";

const SYSTEM = [
  "You are a context summarization assistant. You read part of a conversation between a person and an AI coding agent",
  "and write the structured summary the agent will continue from. Do NOT continue the conversation, do NOT answer",
  "questions in it, do NOT call tools: ONLY output the summary.",
].join(" ");

function instructions(previous: boolean, words: number, extra?: string): string {
  const head = previous
    ? "The messages above are NEW messages of the conversation. Update the summary in <previous-summary> with them: keep what still matters, drop what is obsolete or resolved, add what is new."
    : "Summarize the conversation above.";
  return `${head}

Use exactly these sections:
## Goal
## Constraints & Preferences
## Progress
### Done
### In Progress
### Blocked
## Key Decisions
## Next Steps
## Critical Context

Keep exact file paths, function names, commands and error messages that are still relevant. Do not list every file read: a list is appended separately.
HARD LIMIT: at most ${words} words in total. Older details go first when space is short.${extra ? `\n\nAdditional focus: ${extra}` : ""}`;
}

/** The mechanical summary used when the model cannot write one: the session still gets its room back. */
export function fallbackSummary(previous: string | undefined, userTexts: readonly string[], reason: string): string {
  const lines = ["## Goal", "(summary written by ERI without the model: " + reason + ")", ""];
  if (previous) lines.push("## Earlier summary", capText(previous, Math.floor(SUMMARY_MAX_CHARS / 2)), "");
  const asks = userTexts.filter((t) => t.trim()).slice(-8);
  if (asks.length) {
    lines.push("## Requests of the person (most recent last)");
    for (const a of asks) lines.push(`- ${capText(a.replace(/\s+/g, " ").trim(), 600)}`);
    lines.push("");
  }
  lines.push("## Critical Context", "- The older part of this session was dropped to fit the model's context: re-read the files you need.");
  return lines.join("\n");
}

const NOTES = {
  it: {
    fallback: "ERI: il modello non è riuscito a riassumere la sessione; ho tenuto un riassunto essenziale per liberare il contesto.",
    failed: "ERI: compattazione non riuscita ({error}). Il contesto del modello è pieno: usa /compact o apri una nuova sessione.",
  },
  en: {
    fallback: "ERI: the model could not summarize the session; a minimal summary was kept to free the context.",
    failed: "ERI: compaction failed ({error}). The model's context is full: run /compact or start a new session.",
  },
} as const;

export interface ContextFitOptions {
  env?: NodeJS.ProcessEnv;
  lang?: Lang;
  /** Pause before the one retry after a full shared KV cache (tests: 0). */
  kvRetryDelayMs?: number;
}

/** The messages after the last compaction: about what the last answer's prompt held (fewer chars = a lower, safer ratio). */
function sinceLastCompaction(entries: unknown): any[] | undefined {
  if (!Array.isArray(entries)) return undefined;
  let from = 0;
  for (let i = entries.length - 1; i >= 0; i--) {
    if (entries[i]?.type === "compaction") {
      from = i + 1;
      break;
    }
  }
  return entries.slice(from).filter((e: any) => e?.type === "message" && e.message).map((e: any) => e.message);
}

const textOf = (content: any): string =>
  Array.isArray(content) ? content.filter((b: any) => b?.type === "text").map((b: any) => b.text ?? "").join("\n") : typeof content === "string" ? content : "";

/** Thinking off for the summarization call where the route lets the client choose it. */
function thinkingOff(payload: unknown): unknown {
  if (!payload || typeof payload !== "object") return undefined;
  const p = payload as Record<string, any>;
  const kw = p.chat_template_kwargs && typeof p.chat_template_kwargs === "object" ? p.chat_template_kwargs : {};
  return { ...p, chat_template_kwargs: { ...kw, enable_thinking: false } };
}

export function installContextFit(pi: ExtensionAPI, o: ContextFitOptions = {}): void {
  const env = o.env ?? process.env;
  const lang: Lang = o.lang ?? "en";
  const maxTool = toolResultMaxChars(env);
  const kvDelay = o.kvRetryDelayMs ?? 5000;

  // 1. one tool result never floods the history
  pi.on("tool_result", async (event: any) => {
    const content = event?.content;
    if (!Array.isArray(content)) return undefined;
    let changed = false;
    const out = content.map((b: any) => {
      if (b?.type === "text" && typeof b.text === "string" && b.text.length > maxTool) {
        changed = true;
        return { ...b, text: capText(b.text, maxTool) };
      }
      return b;
    });
    return changed ? { content: out } : undefined;
  });

  // 2. a full shared KV cache is this session's overflow when it holds most of it
  pi.on("message_end", async (event: any, ctx: any) => {
    const m = event?.message;
    if (m?.role !== "assistant" || m.stopReason !== "error" || !isKvCacheFull(m.errorMessage)) return undefined;
    if (/exceeds the available context size/i.test(m.errorMessage)) return undefined;
    const usage = ctx?.getContextUsage?.();
    const window = usage?.contextWindow || ctx?.model?.contextWindow || 0;
    const share = window && usage?.tokens ? usage.tokens / window : 0;
    if (share < KV_FULL_SHARE) return undefined; // another slot holds the cache: Pi's backoff retry is right
    return { message: { ...m, errorMessage: `${m.errorMessage}${OVERFLOW_NOTE}` } };
  });

  // 3. ERI's compaction: always fits, always ends with room
  pi.on("session_before_compact", async (event: any, ctx: any): Promise<any> => {
    const model = ctx?.model;
    const prep = event?.preparation;
    if (!model || !prep || !ctx?.modelRegistry?.complete) return undefined;
    const signal: AbortSignal | undefined = event.signal;
    const messages = [...(prep.messagesToSummarize ?? []), ...(prep.turnPrefixMessages ?? [])];
    const previous = prep.previousSummary ? stripFileLists(String(prep.previousSummary)) : undefined;
    const files = fileListsBlock(prep.fileOps);
    const done = (summary: string, usage?: unknown) => ({
      compaction: {
        summary: summary.trim() + files.text,
        firstKeptEntryId: prep.firstKeptEntryId,
        tokensBefore: prep.tokensBefore,
        ...(usage ? { usage } : {}),
        details: { readFiles: files.readFiles, modifiedFiles: files.modifiedFiles },
      },
    });
    const userTexts = messages.filter((m: any) => m?.role === "user").map((m: any) => textOf(m.content));
    let cpt = calibratedCharsPerToken(sinceLastCompaction(event.branchEntries) ?? messages);
    const window = Number(model.contextWindow) || 0;
    const items = messages.map((m: any) => serializeConversation(convertToLlm([m])));
    let summary = previous;
    let usage: any;
    const addUsage = (u: any) => {
      if (!u) return;
      if (!usage) usage = { ...u };
      else for (const k of ["input", "output", "cacheRead", "cacheWrite", "totalTokens"]) usage[k] = (usage[k] ?? 0) + (u[k] ?? 0);
    };
    try {
      let shrinks = 0;
      let queue = items;
      while (queue.length) {
        const budget = summaryBudget(window, Number(model.maxTokens) || 0, summary?.length ?? 0, cpt);
        const [chunk] = planChunks(queue, budget.inputChars);
        const text = await summarizeChunk(chunk, summary, budget.maxTokens);
        if (text === "overflow") {
          // the server counted more than the estimate: assume denser text and re-plan, once or twice
          if (++shrinks > 2) throw new Error("the summary request does not fit the context");
          cpt = Math.max(1, cpt / 1.6);
          continue;
        }
        summary = text;
        queue = queue.slice(chunk.length);
      }
      return done(summary ?? "");
    } catch (e) {
      if (signal?.aborted) return undefined;
      const reason = e instanceof Error ? e.message : String(e);
      ctx.ui?.notify?.(NOTES[lang].fallback, "warning");
      return done(fallbackSummary(summary ?? previous, userTexts, reason.slice(0, 160)), usage);
    }

    async function summarizeChunk(chunk: string[], prev: string | undefined, maxTokens: number): Promise<string> {
      let words = SUMMARY_TARGET_WORDS;
      let prevText = prev && prev.length > SUMMARY_MAX_CHARS ? capText(prev, SUMMARY_MAX_CHARS) : prev;
      for (let attempt = 0; attempt < 3; attempt++) {
        let prompt = `<conversation>\n${chunk.join("\n\n")}\n</conversation>\n\n`;
        if (prevText) prompt += `<previous-summary>\n${prevText}\n</previous-summary>\n\n`;
        prompt += instructions(!!prevText, words, event.customInstructions);
        const r = await ctx.modelRegistry.complete(
          model,
          { systemPrompt: SYSTEM, messages: [{ role: "user", content: [{ type: "text", text: prompt }], timestamp: Date.now() }] },
          { maxTokens, signal, cacheRetention: "none", onPayload: thinkingOff },
        );
        addUsage(r?.usage);
        if (r?.stopReason === "aborted") throw new Error("aborted");
        if (r?.stopReason === "error") {
          const err = String(r.errorMessage ?? "");
          if (isKvCacheFull(err) && attempt === 0) {
            await new Promise((res) => setTimeout(res, kvDelay));
            continue;
          }
          if (isContextExceeded(err)) return "overflow";
          throw new Error(err || "summarization failed");
        }
        const out = textOf(r?.content).trim();
        if (r?.stopReason === "length" || !out) {
          // too long to re-emit: ask for a shorter one and cut the previous summary further
          words = Math.floor(words / 2);
          if (prevText) prevText = capText(prevText, Math.floor(SUMMARY_MAX_CHARS / 2));
          continue;
        }
        return out.length > SUMMARY_MAX_CHARS ? capText(out, SUMMARY_MAX_CHARS) : out;
      }
      throw new Error("generation hit the token cap");
    }
  });

  pi.on("session_compact_failed", async (event: any, ctx: any) => {
    if (event?.aborted || !event?.errorMessage) return;
    // «Nothing to compact» / «Already compacted»: Pi already said so, and the context is NOT full: do not add «run /compact»
    if (/nothing to compact|already compacted|too small/i.test(String(event.errorMessage))) return;
    ctx?.ui?.notify?.(NOTES[lang].failed.replace("{error}", String(event.errorMessage).slice(0, 160)), "error");
  });
}
