// SPDX-License-Identifier: AGPL-3.0-only
/** Models by role: Plan mode takes the plan model and gives the session's model back; sub-agents pick theirs by role. */
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { createEriExtension, loadAgents, parseRoles } from "../src/index.ts";
import { childModel } from "../src/subagents.ts";

describe("roles in the profile", () => {
  it("keeps only the three roles with plausible model ids", () => {
    assert.deepEqual(parseRoles({ plan: "deep-1", execute: "fast", review: "x y", other: "m" }), { plan: "deep-1", execute: "fast" });
    assert.deepEqual(parseRoles(null), {});
    assert.deepEqual(parseRoles(["a"]), {});
    assert.deepEqual(parseRoles({ plan: 3 }), {});
  });
});

describe("sub-agents pick the model of their role", () => {
  const agents = loadAgents(mkdtempSync(join(tmpdir(), "eri-r-")), mkdtempSync(join(tmpdir(), "eri-r-")));
  const by = (n: string) => agents.find((a) => a.name === n)!;
  const parent = { provider: "eri", id: "main" };
  const roles = { plan: "p", execute: "e", review: "r" };
  it("planner takes plan, reviewer takes review, the others execute", () => {
    assert.equal(by("planner").role, "plan");
    assert.equal(by("reviewer").role, "review");
    assert.deepEqual(childModel(by("planner"), parent, roles), { provider: "eri", id: "p" });
    assert.deepEqual(childModel(by("reviewer"), parent, roles), { provider: "eri", id: "r" });
    assert.deepEqual(childModel(by("worker"), parent, roles), { provider: "eri", id: "e" });
  });
  it("no roles, or a role not set, means the parent's model; an agent's own model wins", () => {
    assert.deepEqual(childModel(by("reviewer"), parent, undefined), parent);
    assert.deepEqual(childModel(by("reviewer"), parent, { plan: "p" }), parent);
    assert.deepEqual(childModel({ ...by("reviewer"), model: "own" }, parent, roles), parent); // childArgs applies `model:` itself
    assert.equal(childModel(by("reviewer"), undefined, roles), undefined);
  });
});

type Model = { provider: string; id: string };
function setup(roles: Record<string, string>, access: "ask" | "plan" = "ask", known = ["main", "deep", "fast", "rev"]) {
  const handlers = new Map<string, ((e: unknown, c: unknown) => unknown)[]>();
  const commands = new Map<string, { handler: (a: string, c: unknown) => Promise<void> }>();
  const sent: string[] = [];
  const set: string[] = [];
  const state: { model: Model } = { model: { provider: "eri", id: "main" } };
  const notes: string[] = [];
  const pi = {
    on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
    registerTool() {},
    registerCommand: (n: string, c: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, c),
    registerShortcut() {},
    registerProvider() {},
    sendUserMessage: (t: string) => sent.push(t),
    setModel: async (m: Model) => {
      set.push(m.id);
      const previous = state.model;
      state.model = m;
      for (const h of handlers.get("model_select") ?? []) await h({ model: m, previousModel: previous, source: "set" }, ctx);
      return true;
    },
  };
  const ctx = {
    mode: "tui", hasUI: true, cwd: "/w", signal: undefined, sessionManager: { getBranch: () => [] },
    get model() { return state.model; },
    modelRegistry: { find: (p: string, id: string) => (known.includes(id) ? { provider: p, id } : undefined) },
    ui: { setStatus() {}, setWidget() {}, notify: (t: string) => notes.push(t), setHeader() {}, setTitle() {}, setWorkingMessage() {}, setWorkingIndicator() {}, confirm: async () => true, select: async () => undefined, input: async () => undefined },
  };
  createEriExtension({ env: { HOME: "/h", PI_CODING_AGENT_DIR: "/h/.eri/agent" }, lang: "en", access, roles })(pi as never);
  const fire = async (n: string, e: unknown = {}) => {
    for (const h of handlers.get(n) ?? []) await h(e, ctx);
  };
  const access_ = commands.get("access")!;
  const mode = async (m: string) => {
    await access_.handler(m, ctx);
    await new Promise((r) => setImmediate(r));
  };
  return { ctx, state, set, notes, sent, commands, fire, mode };
}

describe("the main session follows the mode", () => {
  it("Plan mode uses the plan model and leaving it gives the previous one back", async () => {
    const t = setup({ plan: "deep" });
    await t.fire("session_start");
    await t.mode("plan");
    assert.equal(t.state.model.id, "deep");
    assert.match(t.notes.join("\n"), /Plan: model deep/);
    await t.mode("ask");
    assert.equal(t.state.model.id, "main");
    assert.deepEqual(t.set, ["deep", "main"]);
  });

  it("an execute role is what it goes back to", async () => {
    const t = setup({ plan: "deep", execute: "fast" });
    await t.fire("session_start");
    await t.mode("plan");
    await t.mode("auto");
    assert.equal(t.state.model.id, "fast");
  });

  it("a session that starts in Plan mode already uses the plan model", async () => {
    const t = setup({ plan: "deep" }, "plan");
    await t.fire("session_start");
    assert.equal(t.state.model.id, "deep");
  });

  it("a model the person picks by hand while planning is kept when Plan mode ends", async () => {
    const t = setup({ plan: "deep" });
    await t.fire("session_start");
    await t.mode("plan");
    await t.fire("model_select", { model: { provider: "eri", id: "rev" }, source: "set" });
    t.state.model = { provider: "eri", id: "rev" };
    await t.mode("ask");
    assert.equal(t.state.model.id, "rev");
  });

  it("a role whose model the endpoint does not offer is reported once and changes nothing", async () => {
    const t = setup({ plan: "ghost" });
    await t.fire("session_start");
    await t.mode("plan");
    await t.mode("ask");
    await t.mode("plan");
    assert.equal(t.state.model.id, "main");
    assert.equal(t.notes.filter((n) => /not available/.test(n)).length, 1);
  });

  it("no roles: nothing is switched, /roles says so, and /review asks the model to use the reviewer", async () => {
    const t = setup({});
    await t.fire("session_start");
    await t.mode("plan");
    assert.deepEqual(t.set, []);
    await t.commands.get("roles")!.handler("", t.ctx);
    assert.match(t.notes.at(-1)!, /No models by role/);
    await t.commands.get("review")!.handler("", t.ctx);
    assert.match(t.sent[0], /agent "reviewer"/);
  });

  it("/roles lists what is set", async () => {
    const t = setup({ plan: "deep", review: "rev" });
    await t.commands.get("roles")!.handler("", t.ctx);
    assert.match(t.notes.at(-1)!, /plan +deep\nreview +rev/);
  });
});
