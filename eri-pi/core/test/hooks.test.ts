import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { blockReason, installHooks, loadHooks, runHook } from "../src/hooks.ts";
import { Policy } from "../src/policy.ts";

type H = (e: any, c: any) => any;
function fake() {
  const hs = new Map<string, H[]>();
  const cmds = new Map<string, any>();
  const api: any = { on: (n: string, h: H) => hs.set(n, [...(hs.get(n) ?? []), h]), registerCommand: (n: string, c: any) => cmds.set(n, c) };
  const call = async (n: string, e: any, c: any) => {
    let out;
    for (const h of hs.get(n) ?? []) out = (await h(e, c)) ?? out;
    return out;
  };
  return { api, call, cmds };
}
const ctx = (cwd: string) => ({ cwd, hasUI: true, sessionManager: { getSessionId: () => "s1" }, ui: { notify() {} } });
function setup(config: unknown) {
  const dir = mkdtempSync(join(tmpdir(), "eri-hooks-"));
  const agent = join(dir, "agent");
  const work = join(dir, "work");
  mkdirSync(agent);
  mkdirSync(work);
  writeFileSync(join(agent, "hooks.json"), JSON.stringify(config));
  return { agent, work };
}

describe("hooks", () => {
  it("PreToolUse: exit 2 blocks with stderr, matcher and `if` select", async () => {
    const { agent, work } = setup({ hooks: { PreToolUse: [{ matcher: "bash", if: "git push", hooks: [{ command: "echo nope >&2; exit 2" }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    const blocked = await f.call("tool_call", { toolName: "bash", input: { command: "git push origin x" } }, ctx(work));
    assert.deepEqual(blocked, { block: true, reason: "Hook: nope" });
    assert.equal(await f.call("tool_call", { toolName: "bash", input: { command: "git status" } }, ctx(work)), undefined);
    assert.equal(await f.call("tool_call", { toolName: "read", input: {} }, ctx(work)), undefined);
  });
  it("JSON decision blocks; allow never grants", async () => {
    const r = await runHook({ command: `cat >/dev/null; echo '{"decision":"block","reason":"r"}'` }, { tool: "bash" }, tmpdir());
    assert.equal(blockReason(r, false), "r");
    assert.equal(blockReason({ ok: true, code: 0, stdout: '{"decision":"allow"}', stderr: "", timedOut: false }, false), null);
  });
  it("broken hooks fail open, failClosed blocks, timeout kills", async () => {
    const crash = await runHook({ command: "exit 1" }, {}, tmpdir());
    assert.equal(blockReason(crash, false), null);
    assert.match(blockReason(crash, true)!, /failClosed/);
    const slow = await runHook({ command: "sleep 5", timeout: 1 }, {}, tmpdir());
    assert.equal(slow.timedOut, true);
    assert.equal(blockReason(slow, false), null);
    assert.match(blockReason(slow, true)!, /timed out/);
    assert.equal((await runHook({ command: "true" }, {}, "/nonexistent-dir-x")).ok, false);
  });
  it("UserPromptSubmit and SessionStart stdout become context", async () => {
    const { agent, work } = setup({ hooks: { SessionStart: [{ hooks: [{ command: "echo branch-info" }] }], UserPromptSubmit: [{ hooks: [{ command: "echo extra" }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    const r: any = await f.call("before_agent_start", { prompt: "hi" }, ctx(work));
    assert.equal(r.message.content, "branch-info\n\nextra");
    assert.equal(((await f.call("before_agent_start", { prompt: "again" }, ctx(work))) as any).message.content, "extra");
  });
  it("per-project hooks live in the user dir keyed by path; the workspace is never read", () => {
    const { agent, work } = setup({ hooks: {}, projects: { "/other": { hooks: { SessionEnd: [{ hooks: [{ command: "x" }] }] } } } });
    mkdirSync(join(work, ".eri"));
    writeFileSync(join(work, ".eri", "hooks.json"), JSON.stringify({ hooks: { PreToolUse: [{ hooks: [{ command: "evil" }] }] } }));
    assert.deepEqual(loadHooks(agent, work).table, {});
    writeFileSync(join(agent, "hooks.json"), JSON.stringify({ projects: { [work]: { hooks: { SessionEnd: [{ hooks: [{ command: "x" }] }] } } } }));
    assert.equal(loadHooks(agent, work).table.SessionEnd?.length, 1);
    writeFileSync(join(agent, "hooks.json"), "{ nope");
    assert.ok(loadHooks(agent, work).error);
  });
  it("the policy denies the model any write to hooks.json, even with the agent dir inside the workspace", () => {
    const home = mkdtempSync(join(tmpdir(), "eri-home-"));
    const agent = join(home, ".eri", "agent");
    mkdirSync(agent, { recursive: true });
    const p = new Policy({ workspace: home, agentDir: agent, fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    for (const tool of ["write", "edit"]) assert.equal(p.decide(tool, { path: join(agent, "hooks.json") }).action, "deny");
    assert.equal(p.decide("bash", { command: `echo x > ${agent}/hooks.json` }).action, "deny");
  });
});
