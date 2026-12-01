// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Context fit (src/context.ts, SPEC §141): the window Pi believes, the
 * summary request that always fits, and no blind retry of a request the
 * server cannot hold.
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { isContextOverflow, isRetryableAssistantError } from "@earendil-works/pi-ai";
import {
  DEFAULT_CHARS_PER_TOKEN,
  DEFAULT_CONTEXT_MARGIN,
  SUMMARY_PROMPT_OVERHEAD_TOKENS,
  calibratedCharsPerToken,
  capText,
  contextMargin,
  effectiveWindow,
  fileListsBlock,
  installContextFit,
  isContextExceeded,
  isKvCacheFull,
  planChunks,
  stripFileLists,
  summaryBudget,
  toolResultMaxChars,
} from "../src/context.ts";
import { chatModel, DEFAULT_CONTEXT_WINDOW } from "../src/provider.ts";

function fakePi() {
  const on = new Map<string, (e: any, ctx?: any) => Promise<any>>();
  return { api: { on: (n: string, h: (e: any, ctx?: any) => Promise<any>) => on.set(n, h) } as any, on };
}

const KV_FULL = '500: {"message":"litellm.APIConnectionError: APIConnectionError: OpenAIException - Context size has been exceeded.","type":null,"param":null,"code":"500"}';
const TOO_BIG = "400 litellm.ContextWindowExceededError: OpenAIException - request (198706 tokens) exceeds the available context size (131072 tokens), try increasing it";

describe("the window Pi believes", () => {
  it("is the backend's context minus the margin, never above it", () => {
    assert.equal(effectiveWindow(131072, 0.15), 111411);
    assert.equal(effectiveWindow(131072, 0), 131072);
    assert.equal(effectiveWindow(131072, -1), 131072);
    assert.equal(effectiveWindow(131072, 0.9), 65536); // margin capped at 50%
    assert.ok(effectiveWindow(131072) <= 131072);
  });

  it("reads ERI_CONTEXT_MARGIN as a fraction or a percentage", () => {
    assert.equal(contextMargin({}), DEFAULT_CONTEXT_MARGIN);
    assert.equal(contextMargin({ ERI_CONTEXT_MARGIN: "0.2" }), 0.2);
    assert.equal(contextMargin({ ERI_CONTEXT_MARGIN: "10" }), 0.1);
    assert.equal(contextMargin({ ERI_CONTEXT_MARGIN: "nope" }), DEFAULT_CONTEXT_MARGIN);
    assert.equal(contextMargin({ ERI_CONTEXT_MARGIN: "0.8" }), 0.5);
  });

  it("is what the eri provider registers for a model", () => {
    assert.equal(chatModel({ id: "m", contextWindow: 131072 }).contextWindow, 111411);
    assert.equal(chatModel({ id: "m", contextWindow: 131072 }, 0).contextWindow, 131072);
    assert.equal(chatModel("m").contextWindow, effectiveWindow(DEFAULT_CONTEXT_WINDOW));
  });
});

describe("tool results kept in the history", () => {
  it("are cut to head and tail with the cut said", () => {
    const text = "A".repeat(30000) + "Z".repeat(30000);
    const out = capText(text, 24000);
    assert.ok(out.length <= 24000);
    assert.ok(out.startsWith("AAAA") && out.endsWith("ZZZZ"));
    assert.match(out, /characters cut by ERI/);
    assert.equal(capText("short", 10), "short");
  });

  it("are capped by the tool_result hook (ERI_TOOL_RESULT_MAX_CHARS)", async () => {
    assert.equal(toolResultMaxChars({ ERI_TOOL_RESULT_MAX_CHARS: "5000" }), 5000);
    assert.equal(toolResultMaxChars({ ERI_TOOL_RESULT_MAX_CHARS: "10" }), 24000);
    const pi = fakePi();
    installContextFit(pi.api, { env: { ERI_TOOL_RESULT_MAX_CHARS: "5000" } });
    const hook = pi.on.get("tool_result")!;
    const r = await hook({ content: [{ type: "text", text: "x".repeat(9000) }, { type: "image", data: "..." }] });
    assert.ok(r.content[0].text.length <= 5000);
    assert.equal(r.content[1].type, "image");
    assert.equal(await hook({ content: [{ type: "text", text: "small" }] }), undefined);
  });
});

describe("context-exceeded answers", () => {
  it("are recognized, the KV-cache-full one apart", () => {
    assert.ok(isKvCacheFull(KV_FULL));
    assert.ok(!isKvCacheFull(TOO_BIG));
    assert.ok(isContextExceeded(KV_FULL) && isContextExceeded(TOO_BIG));
    assert.ok(!isContextExceeded("502 bad gateway"));
  });

  it("a request larger than the context is never retried as it is: Pi compacts instead", () => {
    const m = { role: "assistant", stopReason: "error", errorMessage: TOO_BIG, usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } } as any;
    assert.ok(isContextOverflow(m, 111411));
  });

  it("a full shared KV cache becomes an overflow when this session holds most of it", async () => {
    const pi = fakePi();
    installContextFit(pi.api);
    const hook = pi.on.get("message_end")!;
    const msg = { role: "assistant", stopReason: "error", errorMessage: KV_FULL, usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } } as any;
    // without ERI, Pi would retry it blindly (a 500)
    assert.ok(!isContextOverflow(msg, 111411) && isRetryableAssistantError(msg));
    const big = { getContextUsage: () => ({ tokens: 100000, contextWindow: 111411, percent: 90 }) };
    const r = await hook({ message: msg }, big);
    assert.ok(isContextOverflow(r.message, 111411), r.message.errorMessage);
    // another slot holds the cache: leave Pi's backoff retry alone
    const small = { getContextUsage: () => ({ tokens: 9000, contextWindow: 111411, percent: 8 }) };
    assert.equal(await hook({ message: msg }, small), undefined);
    assert.equal(await hook({ message: { ...msg, errorMessage: "500 internal error" } }, big), undefined);
  });
});

describe("the summary request", () => {
  it("always fits the window: answer + prompt + previous summary + conversation", () => {
    for (const [window, maxTok, prev] of [[111411, 32768, 30000], [111411, 16384, 0], [20000, 16384, 4000]] as const) {
      const b = summaryBudget(window, maxTok, prev);
      const total = b.maxTokens + SUMMARY_PROMPT_OVERHEAD_TOKENS + Math.ceil(prev / DEFAULT_CHARS_PER_TOKEN) + b.inputChars / DEFAULT_CHARS_PER_TOKEN;
      assert.ok(total <= window, `${window}: ${total}`);
      assert.ok(b.maxTokens >= Math.min(16384, Math.floor(window / 4)));
    }
  });

  it("is split into chunks under the budget, an oversized item cut rather than dropped", () => {
    const chunks = planChunks(["a".repeat(4000), "b".repeat(4000), "c".repeat(20000), "d".repeat(100)], 10000);
    assert.equal(chunks.length, 3);
    for (const c of chunks) assert.ok(c.join("\n\n").length <= 10000);
    assert.equal(chunks.flat().length, 4);
  });

  it("counts tokens conservatively, calibrated by the session's own usage", () => {
    assert.equal(calibratedCharsPerToken([]), DEFAULT_CHARS_PER_TOKEN);
    const dense = [
      { role: "user", content: [{ type: "text", text: "x".repeat(90000) }] },
      { role: "assistant", stopReason: "stop", content: [], usage: { input: 50000, cacheRead: 0, cacheWrite: 0 } },
    ];
    assert.equal(calibratedCharsPerToken(dense), 1.8);
    const sparse = [
      { role: "user", content: [{ type: "text", text: "x".repeat(400000) }] },
      { role: "assistant", stopReason: "stop", content: [], usage: { input: 40000, cacheRead: 0, cacheWrite: 0 } },
    ];
    assert.equal(calibratedCharsPerToken(sparse), DEFAULT_CHARS_PER_TOKEN);
  });

  it("keeps the cumulative file lists out of what the model rewrites, and bounded", () => {
    assert.equal(stripFileLists("## Goal\nx\n\n<read-files>\na\n</read-files>\n\n<modified-files>\nb\n</modified-files>"), "## Goal\nx");
    const ops = { read: new Set(Array.from({ length: 200 }, (_, i) => `r${i}`)), written: new Set(["w"]), edited: new Set(["r1"]) };
    const f = fileListsBlock(ops);
    assert.equal(f.readFiles.length, 60);
    assert.deepEqual(f.modifiedFiles, ["r1", "w"]);
    assert.ok(!f.readFiles.includes("r1"));
  });
});

function compactEvent(n: number, chars: number, extra: Record<string, unknown> = {}) {
  const messages = Array.from({ length: n }, (_, i) => ({ role: "user", content: [{ type: "text", text: `${i}:` + "w".repeat(chars) }], timestamp: 1 }));
  return {
    preparation: {
      firstKeptEntryId: "keep",
      tokensBefore: 99999,
      messagesToSummarize: messages,
      turnPrefixMessages: [],
      previousSummary: "## Goal\nold\n\n<read-files>\nold.ts\n</read-files>",
      fileOps: { read: new Set(["a.ts"]), written: new Set(["b.ts"]), edited: new Set<string>() },
      ...extra,
    },
    branchEntries: [],
    signal: new AbortController().signal,
  };
}

function ctxWith(answers: ((req: any) => any)[], window = 20000) {
  const calls: any[] = [];
  const notes: string[] = [];
  return {
    calls,
    notes,
    ctx: {
      model: { id: "eri-high", contextWindow: window, maxTokens: 16384 },
      ui: { notify: (m: string) => notes.push(m) },
      modelRegistry: {
        complete: async (_model: any, context: any, options: any) => {
          const req = { prompt: context.messages[0].content[0].text, options };
          calls.push(req);
          const a = answers[Math.min(calls.length - 1, answers.length - 1)];
          return a(req);
        },
      },
    },
  };
}

const ok = (text: string) => () => ({ role: "assistant", stopReason: "stop", content: [{ type: "text", text }], usage: { input: 10, output: 5, cacheRead: 0, cacheWrite: 0, totalTokens: 15 } });

describe("ERI's compaction", () => {
  it("summarizes a history larger than the window in chunks, each request inside the budget", async () => {
    const pi = fakePi();
    installContextFit(pi.api);
    const { ctx, calls } = ctxWith([ok("## Goal\nsummary")]);
    const r = await pi.on.get("session_before_compact")!(compactEvent(6, 15000), ctx);
    const budget = summaryBudget(20000, 16384, "## Goal\nold".length);
    assert.ok(calls.length >= 3, `calls: ${calls.length}`);
    for (const c of calls) {
      assert.ok(c.prompt.length <= budget.inputChars + 4000, `${c.prompt.length}`);
      assert.equal(c.options.maxTokens, budget.maxTokens);
      // thinking off where the route allows it
      assert.deepEqual(c.options.onPayload({ model: "x", chat_template_kwargs: { a: 1 } }).chat_template_kwargs, { a: 1, enable_thinking: false });
    }
    // the previous summary goes in without its file list; the lists are appended once
    assert.ok(!calls[0].prompt.includes("<read-files>"));
    assert.ok(calls[1].prompt.includes("<previous-summary>\n## Goal\nsummary"));
    const s: string = r.compaction.summary;
    assert.equal((s.match(/<read-files>/g) ?? []).length, 1);
    assert.match(s, /<modified-files>\nb\.ts\n<\/modified-files>/);
    assert.equal(r.compaction.firstKeptEntryId, "keep");
    assert.deepEqual(r.compaction.details, { readFiles: ["a.ts"], modifiedFiles: ["b.ts"] });
  });

  it("asks for a shorter summary when the answer hits the token cap", async () => {
    const pi = fakePi();
    installContextFit(pi.api);
    const { ctx, calls } = ctxWith([() => ({ role: "assistant", stopReason: "length", content: [{ type: "text", text: "partial" }] }), ok("short")]);
    const r = await pi.on.get("session_before_compact")!(compactEvent(1, 100), ctx);
    assert.equal(calls.length, 2);
    assert.match(calls[0].prompt, /at most 1200 words/);
    assert.match(calls[1].prompt, /at most 600 words/);
    assert.ok(r.compaction.summary.startsWith("short"));
  });

  it("re-plans with smaller chunks when the server says the request is too big", async () => {
    const pi = fakePi();
    installContextFit(pi.api);
    const { ctx, calls } = ctxWith([() => ({ role: "assistant", stopReason: "error", errorMessage: TOO_BIG, content: [] }), ok("fits")]);
    const r = await pi.on.get("session_before_compact")!(compactEvent(2, 15000), ctx);
    assert.ok(calls.length >= 2);
    assert.ok(calls[1].prompt.length < calls[0].prompt.length);
    assert.ok(r.compaction.summary.startsWith("fits"));
  });

  it("never fails for size: a minimal summary frees the context when the model cannot write one", async () => {
    const pi = fakePi();
    installContextFit(pi.api, { kvRetryDelayMs: 0 });
    const { ctx, notes } = ctxWith([() => ({ role: "assistant", stopReason: "error", errorMessage: "400 bad request", content: [] })]);
    const r = await pi.on.get("session_before_compact")!(compactEvent(2, 100), ctx);
    assert.match(r.compaction.summary, /summary written by ERI without the model/);
    assert.match(r.compaction.summary, /## Earlier summary\n## Goal\nold/);
    assert.equal(r.compaction.firstKeptEntryId, "keep");
    assert.equal(notes.length, 1);
  });

  it("retries once after a full shared KV cache, then goes on", async () => {
    const pi = fakePi();
    installContextFit(pi.api, { kvRetryDelayMs: 0 });
    const { ctx, calls } = ctxWith([() => ({ role: "assistant", stopReason: "error", errorMessage: KV_FULL, content: [] }), ok("after wait")]);
    const r = await pi.on.get("session_before_compact")!(compactEvent(1, 100), ctx);
    assert.equal(calls.length, 2);
    assert.ok(r.compaction.summary.startsWith("after wait"));
  });

  it("tells the person what to do when a compaction fails anyway", async () => {
    const pi = fakePi();
    installContextFit(pi.api, { lang: "it" });
    const notes: string[] = [];
    await pi.on.get("session_compact_failed")!({ errorMessage: "boom", aborted: false }, { ui: { notify: (m: string) => notes.push(m) } });
    assert.match(notes[0], /\/compact o apri una nuova sessione/);
  });

  it("says nothing more when /compact finds nothing to compact (the context is not full)", async () => {
    const pi = fakePi();
    installContextFit(pi.api, { lang: "en" });
    const notes: string[] = [];
    const ctx = { ui: { notify: (m: string) => notes.push(m) } };
    for (const errorMessage of ["Nothing to compact (session too small)", "Already compacted"]) {
      await pi.on.get("session_compact_failed")!({ errorMessage, aborted: false }, ctx);
    }
    assert.deepEqual(notes, []);
  });
});
