// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { Hints, MAX_HINTS, failureSignature, installAdvisorHints, isRiskyCommand, planSteps } from "../src/advisor-hints.ts";

type H = (e: any, c: any) => any;
function fake() {
  const hs = new Map<string, H[]>();
  const evs = new Map<string, H[]>();
  const cmds = new Map<string, any>();
  const api: any = {
    on: (n: string, h: H) => hs.set(n, [...(hs.get(n) ?? []), h]),
    events: { on: (n: string, h: H) => evs.set(n, [...(evs.get(n) ?? []), h]) },
    registerCommand: (n: string, c: any) => cmds.set(n, c),
  };
  const call = async (n: string, e: any, c: any) => {
    for (const h of hs.get(n) ?? []) await h(e, c);
  };
  const emit = (n: string) => (evs.get(n) ?? []).forEach((h) => h({}, {}));
  return { api, call, emit, cmds };
}

describe("advisor hints: pure parts", () => {
  it("risky commands and long plans", () => {
    for (const c of ["git push --force origin main", "git push -f", "git push origin x --force-with-lease", "gh pr merge 12 --squash", "git reset --hard HEAD~3", "kubectl apply -f x.yaml", "terraform destroy", "npm publish"]) assert.ok(isRiskyCommand(c), c);
    for (const c of ["git push origin x", "git status", "npm test", "ls -f"]) assert.ok(!isRiskyCommand(c), c);
    assert.equal(planSteps("1. a\n2. b\n3) c\n- [ ] d\ntext"), 4);
  });
  it("a failure counts when the same tool fails with the same error (numbers ignored) twice in a row; a success resets", () => {
    const h = new Hints();
    assert.equal(h.result("bash", true, "error at line 12\nmore"), null);
    assert.equal(h.result("bash", true, "error at line 99"), "failures");
    assert.equal(h.result("bash", true, "error at line 3"), null, "once per kind");
    assert.notEqual(failureSignature("bash", "x"), failureSignature("read", "x"));
    const g = new Hints();
    g.result("bash", true, "boom");
    g.result("bash", false, "ok");
    assert.equal(g.result("bash", true, "boom"), null);
  });
  it("once per kind, at most MAX_HINTS, mutable", () => {
    const h = new Hints();
    assert.equal(h.take("loop"), "loop");
    assert.equal(h.take("loop"), null);
    h.take("plan");
    h.take("risky");
    assert.equal(h.take("failures"), null, `cap ${MAX_HINTS}`);
    h.reset();
    h.muted = true;
    assert.equal(h.take("loop"), null);
  });
});

describe("advisor hints: the extension only ever notifies", () => {
  const setup = (advisorOn: boolean, over: { available?: boolean; env?: NodeJS.ProcessEnv } = {}) => {
    const dir = mkdtempSync(join(tmpdir(), "eri-hints-"));
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ enabled: advisorOn }));
    const f = fake();
    installAdvisorHints(f.api, { lang: "en", agentDir: dir, available: over.available ?? true, env: over.env ?? {} });
    const notes: string[] = [];
    const ctx = { mode: "tui", ui: { notify: (m: string) => notes.push(m) } };
    return { f, notes, ctx };
  };
  const bashFail = (f: ReturnType<typeof fake>, ctx: unknown) => f.call("tool_result", { toolName: "bash", isError: true, content: [{ type: "text", text: "no such file x" }] }, ctx);

  it("suggests on the second identical failure, before a force-push, at a long plan, at a loop stop", async () => {
    const { f, notes, ctx } = setup(false);
    await bashFail(f, ctx);
    assert.equal(notes.length, 0);
    await bashFail(f, ctx);
    assert.match(notes[0], /same error twice/);
    await f.call("tool_call", { toolName: "bash", input: { command: "git push --force origin main" } }, ctx);
    assert.match(notes[1], /hard to undo/);
    await f.call("tool_call", { toolName: "exit_plan", input: { plan: "1. a\n2. b\n3. c\n4. d\n5. e\n6. f" } }, ctx);
    assert.match(notes[2], /long plan/);
    f.emit("eri:loopguard");
    assert.equal(notes.length, 3, "cap of three per session");
    for (const n of notes) assert.match(n, /never start/);
  });
  it("nothing in this module can reach a model: it only has the notify handle", async () => {
    const { f, ctx } = setup(false);
    let calls = 0;
    const spy = { ...ctx, ui: { notify: () => void calls++ }, complete: () => assert.fail("model call"), model: { stream: () => assert.fail("model call") } };
    await bashFail(f, spy);
    await bashFail(f, spy);
    await f.call("tool_call", { toolName: "bash", input: { command: "gh pr merge 1" } }, spy);
    assert.ok(calls > 0);
  });
  it("silent when the advisor is already on, unavailable, muted, or not in a terminal", async () => {
    const on = setup(true);
    await bashFail(on.f, on.ctx);
    await bashFail(on.f, on.ctx);
    assert.equal(on.notes.length, 0);
    const none = setup(false, { available: false });
    assert.equal(none.f.cmds.size, 0);
    const env = setup(false, { env: { ERI_NO_ADVISOR_HINTS: "1" } });
    assert.equal(env.f.cmds.size, 0);
    const m = setup(false);
    await m.f.cmds.get("hints").handler("off", m.ctx);
    await bashFail(m.f, m.ctx);
    await bashFail(m.f, m.ctx);
    assert.equal(m.notes.length, 1, "only the «off» confirmation");
    const headless = setup(false);
    const hctx = { ...headless.ctx, mode: "print" };
    await bashFail(headless.f, hctx);
    await bashFail(headless.f, hctx);
    assert.equal(headless.notes.length, 0);
  });
});
