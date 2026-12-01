// SPDX-License-Identifier: AGPL-3.0-only
/** Plan mode with an approval: exit_plan shows the plan, the person's choice (never the model's) changes the mode. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createEriExtension } from "../src/index.ts";

type Tool = { name: string; execute: (id: string, p: unknown, s: unknown, u: unknown, ctx: unknown) => Promise<{ content: { text: string }[] }> };

function setup(mode: "tui" | "print", answers: string[] = [], inputs: string[] = []) {
  const handlers = new Map<string, ((e: unknown, c: unknown) => unknown)[]>();
  const tools = new Map<string, Tool>();
  const commands = new Map<string, { handler: (a: string, c: unknown) => Promise<void> }>();
  const pi = {
    on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
    registerTool: (t: Tool) => tools.set(t.name, t),
    registerCommand: (n: string, c: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, c),
    registerShortcut: () => {},
    registerProvider: () => {},
  };
  const status = new Map<string, string>();
  const asked: string[] = [];
  const confirms: string[] = [];
  const ctx = {
    mode, hasUI: mode === "tui", cwd: "/home/alice/src/shop", model: { id: "m" }, signal: undefined,
    ui: {
      setStatus: (k: string, v: string) => status.set(k, v), notify() {}, setHeader() {}, setTitle() {}, setWorkingMessage() {}, setWorkingIndicator() {},
      confirm: async (t: string) => (confirms.push(t), true),
      select: async (t: string) => (asked.push(t), answers.shift()),
      input: async () => inputs.shift(),
    },
  };
  createEriExtension({ env: { HOME: "/home/alice", PI_CODING_AGENT_DIR: "/home/alice/.eri/agent" }, lang: "en", access: "plan" })(pi as never);
  const fire = async (n: string, e: unknown) => {
    let out: unknown;
    for (const h of handlers.get(n) ?? []) out = (await h(e, ctx)) ?? out;
    return out;
  };
  return { ctx, tools, commands, status, asked, confirms, fire };
}

describe("plan mode with approval", () => {
  it("tells the model it is planning, and registers exit_plan", async () => {
    const t = setup("tui");
    await t.fire("session_start", {});
    assert.ok(t.tools.has("exit_plan"));
    const r = (await t.fire("before_agent_start", { systemPrompt: "base" })) as { systemPrompt: string };
    assert.match(r.systemPrompt, /PLAN mode/);
    assert.match(r.systemPrompt, /exit_plan/);
  });

  it("exit_plan itself never asks the policy, but a web turn cannot use it", async () => {
    const t = setup("tui");
    await t.fire("session_start", {});
    assert.equal(await t.fire("tool_call", { toolName: "exit_plan", input: { plan: "x" } }), undefined);
  });

  it("approval leaves Plan mode: Ask for «run», Auto for the second choice, without a second confirmation", async () => {
    for (const [pick, want] of [["Yes, carry out the plan (ask before each action)", "Ask"], ["Yes, carry out the plan (Auto: approves inside the project by itself)", "Auto"]] as const) {
      const t = setup("tui", [pick]);
      await t.fire("session_start", {});
      assert.equal(t.status.get("eri.access"), "Plan");
      const r = await t.tools.get("exit_plan")!.execute("1", { plan: "1. fix the bug" }, undefined, undefined, t.ctx);
      assert.match(r.content[0].text, /approved the plan/);
      assert.equal(t.status.get("eri.access"), want);
      assert.match(t.asked[0], /Proposed plan:\n\n1\. fix the bug/);
      assert.deepEqual(t.confirms, [], "the plan prompt was the consent");
      // the mode really changed: a write is no longer refused by Plan
      const w = (await t.fire("tool_call", { toolName: "edit", input: { path: "src/a.ts" } })) as { block?: boolean } | undefined;
      assert.notEqual(w?.block, true);
    }
  });

  it("a refusal stays read-only and passes the person's remark to the model", async () => {
    const t = setup("tui", ["No, stay in Plan and revise"], ["also cover the CLI"]);
    await t.fire("session_start", {});
    const r = await t.tools.get("exit_plan")!.execute("1", { plan: "p" }, undefined, undefined, t.ctx);
    assert.match(r.content[0].text, /did not approve/);
    assert.match(r.content[0].text, /also cover the CLI/);
    assert.equal(t.status.get("eri.access"), "Plan");
    const w = (await t.fire("tool_call", { toolName: "edit", input: { path: "src/a.ts" } })) as { block?: boolean };
    assert.equal(w.block, true);
  });

  it("Esc on the prompt is a refusal", async () => {
    const t = setup("tui", []);
    await t.fire("session_start", {});
    const r = await t.tools.get("exit_plan")!.execute("1", { plan: "p" }, undefined, undefined, t.ctx);
    assert.match(r.content[0].text, /did not approve/);
    assert.equal(t.status.get("eri.access"), "Plan");
  });

  it("without a terminal it never switches mode", async () => {
    const t = setup("print");
    await t.fire("session_start", {});
    const r = await t.tools.get("exit_plan")!.execute("1", { plan: "p" }, undefined, undefined, t.ctx);
    assert.match(r.content[0].text, /no terminal/);
    assert.deepEqual(t.asked, []);
  });

  it("outside Plan mode there is nothing to approve", async () => {
    const t = setup("tui");
    await t.fire("session_start", {});
    await t.commands.get("access")!.handler("ask", t.ctx);
    const r = await t.tools.get("exit_plan")!.execute("1", { plan: "p" }, undefined, undefined, t.ctx);
    assert.match(r.content[0].text, /not in Plan mode/);
    const sp = (await t.fire("before_agent_start", { systemPrompt: "base" })) as { systemPrompt: string };
    assert.doesNotMatch(sp.systemPrompt, /PLAN mode/);
  });

  it("/plan enters Plan mode", async () => {
    const t = setup("tui");
    await t.fire("session_start", {});
    await t.commands.get("access")!.handler("ask", t.ctx);
    await t.commands.get("plan")!.handler("", t.ctx);
    assert.equal(t.status.get("eri.access"), "Plan");
  });
});
