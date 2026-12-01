// SPDX-License-Identifier: AGPL-3.0-only
/** `todo` and `ask_user_question`: state in the session, the question never blocks without a terminal. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createEriExtension } from "../src/index.ts";
import { restoreTodos } from "../src/worktools.ts";

type Tool = { name: string; execute: (id: string, p: unknown, s: unknown, u: unknown, ctx: unknown) => Promise<{ content: { text: string }[]; details: Record<string, unknown> }> };

function setup(mode: "tui" | "print", opts: { workTools?: boolean; env?: Record<string, string>; answers?: (string | undefined)[]; inputs?: string[]; branch?: unknown[] } = {}) {
  const handlers = new Map<string, ((e: unknown, c: unknown) => unknown)[]>();
  const tools = new Map<string, Tool>();
  const pi = {
    on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
    registerTool: (t: Tool) => tools.set(t.name, t),
    registerCommand: () => {},
    registerShortcut: () => {},
    registerProvider: () => {},
  };
  const widgets = new Map<string, string[] | undefined>();
  const asked: { q: string; options: string[] }[] = [];
  const ctx = {
    mode, hasUI: mode === "tui", cwd: "/w", model: { id: "m" }, sessionManager: { getBranch: () => opts.branch ?? [] },
    ui: {
      setStatus() {}, notify() {}, setHeader() {}, setTitle() {}, setWorkingMessage() {}, setWorkingIndicator() {},
      setWidget: (k: string, v: string[] | undefined) => widgets.set(k, v),
      select: async (q: string, o: string[]) => (asked.push({ q, options: o }), opts.answers?.shift()),
      input: async () => opts.inputs?.shift(),
      confirm: async () => true,
    },
  };
  createEriExtension({ env: { HOME: "/h", PI_CODING_AGENT_DIR: "/h/.eri/agent", ...opts.env }, lang: "en", workTools: opts.workTools ?? true })(pi as never);
  const fire = async (n: string, e: unknown = {}) => {
    for (const h of handlers.get(n) ?? []) await h(e, ctx);
  };
  return { ctx, tools, widgets, asked, fire };
}
const run = (t: ReturnType<typeof setup>, name: string, p: unknown) => t.tools.get(name)!.execute("1", p, undefined, undefined, t.ctx);

describe("todo", () => {
  it("adds, toggles, lists and clears, with a live widget", async () => {
    const t = setup("tui");
    await t.fire("session_start");
    await run(t, "todo", { action: "add", text: "write test" });
    const r = await run(t, "todo", { action: "add", text: "fix bug" });
    assert.match(r.content[0].text, /\[ \] #1: write test\n\[ \] #2: fix bug/);
    await run(t, "todo", { action: "toggle", id: 1 });
    assert.deepEqual(t.widgets.get("eri.todo"), ["1/2", "✓ #1 write test", "○ #2 fix bug"]);
    assert.match((await run(t, "todo", { action: "toggle", id: 9 })).content[0].text, /no item with id 9/);
    assert.match((await run(t, "todo", { action: "add" })).content[0].text, /required/);
    await run(t, "todo", { action: "clear" });
    assert.equal(t.widgets.get("eri.todo"), undefined);
  });

  it("is restored from the session on resume", async () => {
    const d = { action: "add", todos: [{ id: 1, text: "a", done: true }, { id: 2, text: "b", done: false }], nextId: 3 };
    const branch = [{ type: "message", message: { role: "toolResult", toolName: "todo", details: d } }, { type: "message", message: { role: "user" } }];
    assert.deepEqual(restoreTodos(branch).nextId, 3);
    const t = setup("tui", { branch });
    await t.fire("session_start");
    const r = await run(t, "todo", { action: "add", text: "c" });
    assert.match(r.content[0].text, /#3: c/);
    assert.equal(r.details.nextId, 4);
  });

  it("is registered only for the CLI and never in a sub-agent child", () => {
    assert.ok(setup("tui").tools.has("todo"));
    assert.ok(!setup("tui", { workTools: false }).tools.has("todo"));
    assert.ok(!setup("tui", { env: { ERI_SUBAGENT_DEPTH: "1" } }).tools.has("ask_user_question"));
  });
});

describe("ask_user_question", () => {
  const q = { question: "Which file?", options: ["a.ts", "b.ts"] };
  it("returns the chosen option", async () => {
    const t = setup("tui", { answers: ["b.ts"] });
    const r = await run(t, "ask_user_question", q);
    assert.match(r.content[0].text, /answered: b\.ts/);
    assert.deepEqual(t.asked[0].options.slice(0, 2), ["a.ts", "b.ts"]);
  });
  it("takes a typed answer, and Esc is a cancel that tells the model not to guess", async () => {
    const t = setup("tui", { answers: ["Other (I type it)…", undefined], inputs: ["c.ts"] });
    assert.match((await run(t, "ask_user_question", q)).content[0].text, /wrote: c\.ts/);
    assert.match((await run(t, "ask_user_question", q)).content[0].text, /Do not guess/);
  });
  it("never blocks without a terminal", async () => {
    const t = setup("print");
    const r = await run(t, "ask_user_question", q);
    assert.match(r.content[0].text, /no terminal/);
    assert.deepEqual(t.asked, []);
  });
  it("needs two options", async () => {
    const t = setup("tui");
    assert.match((await run(t, "ask_user_question", { question: "x", options: ["only"] })).content[0].text, /at least 2/);
  });
});
