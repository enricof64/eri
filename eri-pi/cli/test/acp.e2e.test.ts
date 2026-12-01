// SPDX-License-Identifier: AGPL-3.0-only
/** `eri acp` end to end: the built CLI as an agent, a fake model endpoint, an editor played by this test. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { eriPiRoot } from "../../core/test/util.ts";
import { startFakeLlm, type FakeLlm } from "./fake-llm.ts";

const TOKEN = "sbmcp_test_device_token_0123456789"; // gitleaks:allow (a fake token for the test)
const home = mkdtempSync(join(tmpdir(), "eri-acp-"));
const proj = join(home, "proj");
let llm: FakeLlm;

before(async () => {
  mkdirSync(proj, { recursive: true });
  llm = await startFakeLlm({
    token: TOKEN,
    models: ["eri-nothink"],
    reply: "All done.",
    onChat: (chat, n) => {
      const last = JSON.stringify(chat.messages).slice(-400);
      // the second request of a turn that ran a tool carries its result: answer in words
      if (/tool/i.test(String((chat.messages as { role: string }[]).at(-1)?.role))) return undefined;
      return n >= 0 && /make the file/.test(last) ? { tool: "bash", args: { command: "git push origin main" } } : undefined;
    },
  });
});
after(async () => {
  await llm.close();
  rmSync(home, { recursive: true, force: true });
});

const env = { PATH: process.env.PATH, HOME: home, PI_SKIP_VERSION_CHECK: "1" };

function login() {
  return new Promise<number | null>((resolve, reject) => {
    const c = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), "login", "--base-url", llm.baseUrl, "--token-stdin"], { cwd: proj, env, stdio: ["pipe", "ignore", "ignore"] });
    c.on("error", reject);
    c.on("close", resolve);
    c.stdin.end(TOKEN);
  });
}

/** An editor: sends requests, answers the agent's permission requests with `choose`, collects everything. */
function editor(choose: (req: Record<string, any>) => Record<string, unknown>) {
  const child = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), "acp"], { cwd: proj, env, stdio: ["pipe", "pipe", "pipe"] });
  child.stdin.on("error", () => {});
  child.stderr.on("data", (d: Buffer) => process.stderr.write(d));
  const seen: Record<string, any>[] = [];
  const waiters: { pred: (m: Record<string, any>) => boolean; done: (m: Record<string, any>) => void }[] = [];
  let buf = "";
  child.stdout.setEncoding("utf8");
  child.stdout.on("data", (d: string) => {
    buf += d;
    for (let i = buf.indexOf("\n"); i >= 0; i = buf.indexOf("\n")) {
      const m = JSON.parse(buf.slice(0, i)) as Record<string, any>;
      buf = buf.slice(i + 1);
      seen.push(m);
      if (m.method === "session/request_permission") child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id: m.id, result: choose(m) })}\n`);
      for (const w of [...waiters]) if (w.pred(m)) (waiters.splice(waiters.indexOf(w), 1), w.done(m));
    }
  });
  const reply = (id: number) =>
    new Promise<Record<string, any>>((resolve, reject) => {
      const hit = seen.find((m) => m.id === id && m.method === undefined);
      if (hit) return resolve(hit);
      const t = setTimeout(() => reject(new Error(`no answer to ${id}; saw ${JSON.stringify(seen).slice(-1500)}`)), 90_000);
      waiters.push({ pred: (m) => m.id === id && m.method === undefined, done: (m) => (clearTimeout(t), resolve(m)) });
    });
  const call = (id: number, method: string, params: Record<string, unknown>) => (child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`), reply(id));
  return { seen, call, close: () => child.stdin.end(), exited: new Promise<number | null>((r) => child.on("close", r)) };
}

describe("eri acp (built)", { timeout: 240_000 }, () => {
  it("setup: log in to the fake endpoint", async () => {
    assert.equal(await login(), 0);
  });

  it("answers a prompt with streamed text and end_turn", async () => {
    const ed = editor(() => ({ outcome: { outcome: "cancelled" } }));
    assert.equal((await ed.call(1, "initialize", { protocolVersion: 1 })).result.protocolVersion, 1);
    const sid = (await ed.call(2, "session/new", { cwd: proj, mcpServers: [] })).result.sessionId as string;
    const r = await ed.call(3, "session/prompt", { sessionId: sid, prompt: [{ type: "text", text: "say something" }] });
    assert.equal(r.result.stopReason, "end_turn", JSON.stringify(r));
    const text = ed.seen.filter((m) => m.method === "session/update" && m.params.update.sessionUpdate === "agent_message_chunk").map((m) => m.params.update.content.text).join("");
    assert.match(text, /All done\./);
    ed.close();
    assert.equal(await ed.exited, 0);
  });

  it("a command that needs a yes asks the EDITOR, and a yes lets it run", async () => {
    const ed = editor((req) => ({ outcome: { outcome: "selected", optionId: req.params.options[0].optionId } }));
    await ed.call(1, "initialize", { protocolVersion: 1 });
    const sid = (await ed.call(2, "session/new", { cwd: proj, mcpServers: [] })).result.sessionId as string;
    const r = await ed.call(3, "session/prompt", { sessionId: sid, prompt: [{ type: "text", text: "make the file" }] });
    assert.equal(r.result?.stopReason, "end_turn", JSON.stringify(r));
    const asked = ed.seen.find((m) => m.method === "session/request_permission");
    assert.ok(asked, "the editor was asked");
    assert.match(asked.params.toolCall.title, /git push origin main/);
    const ups = ed.seen.filter((m) => m.method === "session/update").map((m) => m.params.update);
    assert.ok(ups.some((u) => u.sessionUpdate === "tool_call" && u.kind === "execute"));
    // it ran: git itself answers (this folder is no repository), which is not the policy's «Not approved»
    const done = ups.find((u) => u.sessionUpdate === "tool_call_update");
    assert.doesNotMatch(JSON.stringify(done), /Not approved|Needs an approval/);
    ed.close();
    await ed.exited;
  });

  it("the same, answered with No: it does not run and the model is told", async () => {
    const ed = editor((req) => ({ outcome: { outcome: "selected", optionId: String(req.params.options.length - 1) } }));
    await ed.call(1, "initialize", { protocolVersion: 1 });
    const sid = (await ed.call(2, "session/new", { cwd: proj, mcpServers: [] })).result.sessionId as string;
    const r = await ed.call(3, "session/prompt", { sessionId: sid, prompt: [{ type: "text", text: "make the file" }] });
    assert.equal(r.result?.stopReason, "end_turn", JSON.stringify(r));
    assert.ok(ed.seen.some((m) => m.method === "session/request_permission"));
    const done = ed.seen.filter((m) => m.method === "session/update").map((m) => m.params.update).find((u) => u.sessionUpdate === "tool_call_update");
    assert.equal(done.status, "failed");
    assert.match(JSON.stringify(done), /Not approved/);
    ed.close();
    await ed.exited;
  });
});
