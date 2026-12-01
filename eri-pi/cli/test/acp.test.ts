// SPDX-License-Identifier: AGPL-3.0-only
/** `eri acp`: the translation between the Agent Client Protocol and eri's RPC mode, with a stand-in child. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { AcpAgent, promptFromBlocks, toolTitle, type Rec, type RpcChild } from "../src/acp.ts";

class FakeChild implements RpcChild {
  sent: Rec[] = [];
  closed = false;
  private recs: ((r: Rec) => void)[] = [];
  private exits: ((c: number | null) => void)[] = [];
  send(r: Rec) {
    this.sent.push(r);
  }
  onRecord(f: (r: Rec) => void) {
    this.recs.push(f);
  }
  onExit(f: (c: number | null) => void) {
    this.exits.push(f);
  }
  close() {
    this.closed = true;
  }
  emit(r: Rec) {
    this.recs.forEach((f) => f(r));
  }
  exit(code: number | null) {
    this.exits.forEach((f) => f(code));
  }
}

function setup() {
  const out: Rec[] = [];
  const children: FakeChild[] = [];
  const agent = new AcpAgent({ write: (o) => out.push(o), spawnChild: () => (children.push(new FakeChild()), children.at(-1)!), version: "9.9.9", newId: () => "s1" });
  const call = (rec: Rec) => agent.handleLine(JSON.stringify(rec));
  const flush = () => new Promise((r) => setImmediate(r));
  const find = (pred: (o: Rec) => boolean) => out.find(pred);
  const updates = (kind: string) => out.filter((o) => o.method === "session/update" && o.params.update.sessionUpdate === kind).map((o) => o.params.update);
  return { agent, out, children, call, flush, find, updates };
}

async function started() {
  const t = setup();
  await t.call({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: 1 } });
  await t.call({ jsonrpc: "2.0", id: 2, method: "session/new", params: { cwd: "/w", mcpServers: [] } });
  return { ...t, child: t.children[0], sid: "sess_s1" };
}

describe("acp: handshake", () => {
  it("initialize says what eri can do, and nothing it cannot", async () => {
    const t = setup();
    await t.call({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: 1, clientCapabilities: {} } });
    const r = t.out[0].result;
    assert.equal(r.protocolVersion, 1);
    assert.equal(r.agentCapabilities.loadSession, false);
    assert.equal(r.agentCapabilities.promptCapabilities.image, true);
    assert.equal(r.agentCapabilities.promptCapabilities.audio, false);
    assert.deepEqual(r.authMethods, []);
    assert.equal(r.agentInfo.version, "9.9.9");
  });
  it("session/new starts one child per session in the editor's folder and returns its id", async () => {
    const t = await started();
    assert.equal(t.out[1].result.sessionId, "sess_s1");
    assert.equal(t.children.length, 1);
  });
  it("unknown requests get an error, unknown notifications nothing, junk a parse error", async () => {
    const t = setup();
    await t.call({ jsonrpc: "2.0", id: 5, method: "session/fork", params: {} });
    assert.equal(t.out[0].error.code, -32601);
    await t.call({ jsonrpc: "2.0", method: "$/progress", params: {} });
    assert.equal(t.out.length, 1);
    await t.agent.handleLine("{not json");
    assert.equal(t.out[1].error.code, -32700);
    await t.agent.handleLine("   ");
    assert.equal(t.out.length, 2);
  });
});

describe("acp: a prompt", () => {
  it("goes to the child as one text, streams chunks back, and ends with end_turn when the child settles", async () => {
    const t = await started();
    await t.call({ jsonrpc: "2.0", id: 3, method: "session/prompt", params: { sessionId: t.sid, prompt: [{ type: "text", text: "fix the bug" }, { type: "resource_link", uri: "file:///w/a.ts", name: "a.ts" }, { type: "resource", resource: { uri: "file:///w/b.ts", text: "let b = 1" } }] } });
    const sent = t.child.sent[0];
    assert.equal(sent.type, "prompt");
    assert.equal(sent.message, "fix the bug\n\n[a.ts: file:///w/a.ts]\n\n[file:///w/b.ts]\nlet b = 1");
    t.child.emit({ type: "response", id: sent.id, command: "prompt", success: true, data: { disposition: "started" } });
    t.child.emit({ type: "message_update", assistantMessageEvent: { type: "thinking_delta", delta: "hmm" } });
    t.child.emit({ type: "message_update", assistantMessageEvent: { type: "text_delta", delta: "Done" } });
    t.child.emit({ type: "message_update", assistantMessageEvent: { type: "text_delta", delta: "." } });
    assert.deepEqual(t.updates("agent_message_chunk").map((u) => u.content.text), ["Done", "."]);
    assert.equal(t.updates("agent_thought_chunk")[0].content.text, "hmm");
    assert.equal(t.find((o) => o.id === 3), undefined);
    t.child.emit({ type: "agent_settled", aborted: false });
    assert.deepEqual(t.find((o) => o.id === 3)!.result, { stopReason: "end_turn" });
  });

  it("images stay images, an empty prompt and a second prompt are refused", async () => {
    const t = await started();
    await t.call({ jsonrpc: "2.0", id: 3, method: "session/prompt", params: { sessionId: t.sid, prompt: [{ type: "image", data: "AAAA", mimeType: "image/png" }] } });
    assert.deepEqual(t.child.sent[0].images, [{ type: "image", data: "AAAA", mimeType: "image/png" }]);
    await t.call({ jsonrpc: "2.0", id: 4, method: "session/prompt", params: { sessionId: t.sid, prompt: [{ type: "text", text: "again" }] } });
    assert.match(t.find((o) => o.id === 4)!.error.message, /already running/);
    const u = await started();
    await u.call({ jsonrpc: "2.0", id: 9, method: "session/prompt", params: { sessionId: u.sid, prompt: [] } });
    assert.match(u.find((o) => o.id === 9)!.error.message, /empty/);
    await u.call({ jsonrpc: "2.0", id: 10, method: "session/prompt", params: { sessionId: "nope", prompt: [{ type: "text", text: "x" }] } });
    assert.match(u.find((o) => o.id === 10)!.error.message, /unknown session/);
  });

  it("cancel aborts the child and the prompt ends as cancelled", async () => {
    const t = await started();
    await t.call({ jsonrpc: "2.0", id: 3, method: "session/prompt", params: { sessionId: t.sid, prompt: [{ type: "text", text: "go" }] } });
    await t.call({ jsonrpc: "2.0", method: "session/cancel", params: { sessionId: t.sid } });
    assert.deepEqual(t.child.sent.at(-1), { type: "abort" });
    t.child.emit({ type: "agent_settled", aborted: true });
    assert.deepEqual(t.find((o) => o.id === 3)!.result, { stopReason: "cancelled" });
  });

  it("a refused prompt, a failed provider and a dead child are errors the editor can show", async () => {
    const a = await started();
    await a.call({ jsonrpc: "2.0", id: 3, method: "session/prompt", params: { sessionId: a.sid, prompt: [{ type: "text", text: "go" }] } });
    a.child.emit({ type: "response", id: a.child.sent[0].id, success: false, error: "No model selected" });
    assert.equal(a.find((o) => o.id === 3)!.error.message, "No model selected");

    const b = await started();
    await b.call({ jsonrpc: "2.0", id: 3, method: "session/prompt", params: { sessionId: b.sid, prompt: [{ type: "text", text: "go" }] } });
    b.child.emit({ type: "message_end", message: { role: "assistant", errorMessage: "server unreachable (VPN?)" } });
    assert.match(b.updates("agent_message_chunk")[0].content.text, /server unreachable/);

    const c = await started();
    await c.call({ jsonrpc: "2.0", id: 3, method: "session/prompt", params: { sessionId: c.sid, prompt: [{ type: "text", text: "go" }] } });
    c.child.exit(4);
    assert.match(c.find((o) => o.id === 3)!.error.message, /eri exited \(code 4\).*logged in/);
    await c.call({ jsonrpc: "2.0", id: 4, method: "session/prompt", params: { sessionId: c.sid, prompt: [{ type: "text", text: "go" }] } });
    assert.match(c.find((o) => o.id === 4)!.error.message, /eri exited/);
  });
});

describe("acp: tools", () => {
  it("a tool is announced with a kind and a title, and its result closes it", async () => {
    const t = await started();
    t.child.emit({ type: "tool_execution_start", toolCallId: "c1", toolName: "bash", args: { command: "npm   test" } });
    t.child.emit({ type: "tool_execution_start", toolCallId: "c2", toolName: "edit", args: { path: "src/a.ts" } });
    const [a, b] = t.updates("tool_call");
    assert.deepEqual({ k: a.kind, t: a.title, s: a.status }, { k: "execute", t: "npm test", s: "in_progress" });
    assert.deepEqual({ k: b.kind, t: b.title, l: b.locations }, { k: "edit", t: "edit src/a.ts", l: [{ path: "src/a.ts" }] });
    t.child.emit({ type: "tool_execution_end", toolCallId: "c1", toolName: "bash", isError: true, result: { content: [{ type: "text", text: "1 failing" }] } });
    const u = t.updates("tool_call_update")[0];
    assert.equal(u.status, "failed");
    assert.equal(u.content[0].content.text, "1 failing");
  });
  it("titles", () => {
    assert.equal(toolTitle("read", { path: "a.ts" }), "read a.ts");
    assert.equal(toolTitle("bash_bg", { command: "npm run dev" }), "npm run dev");
    assert.equal(toolTitle("mcp", {}), "mcp");
    assert.equal(promptFromBlocks("x").text, "");
  });
});

describe("acp: the approval question is the editor's dialog", () => {
  const ask = (t: Awaited<ReturnType<typeof started>>) =>
    t.child.emit({ type: "extension_ui_request", id: "ui1", method: "select", title: "⚠ ERI asks: git push origin main\n  rule: git push · external", options: ["Yes", "Yes for this session", "Yes, always in this project: Bash(git push:*)", "No"] });

  it("is sent as session/request_permission about the running tool, and the choice goes back by name", async () => {
    const t = await started();
    t.child.emit({ type: "tool_execution_start", toolCallId: "c9", toolName: "bash", args: { command: "git push origin main" } });
    ask(t);
    const req = t.find((o) => o.method === "session/request_permission")!;
    assert.equal(req.params.sessionId, t.sid);
    assert.equal(req.params.toolCall.toolCallId, "c9");
    assert.equal(req.params.toolCall.title, "git push origin main");
    assert.deepEqual(req.params.options.map((o: Rec) => [o.optionId, o.kind]), [["0", "allow_once"], ["1", "allow_always"], ["2", "allow_always"], ["3", "reject_once"]]);
    assert.equal(t.child.sent.length, 0); // nothing is answered before the editor answers
    await t.call({ jsonrpc: "2.0", id: req.id, result: { outcome: { outcome: "selected", optionId: "1" } } });
    assert.deepEqual(t.child.sent[0], { type: "extension_ui_response", id: "ui1", value: "Yes for this session" });
  });

  it("a dismissed dialog, and a refusal, are never taken as a yes", async () => {
    const t = await started();
    ask(t);
    await t.call({ jsonrpc: "2.0", id: t.find((o) => o.method === "session/request_permission")!.id, result: { outcome: { outcome: "cancelled" } } });
    assert.deepEqual(t.child.sent[0], { type: "extension_ui_response", id: "ui1", cancelled: true });
    const u = await started();
    ask(u);
    await u.call({ jsonrpc: "2.0", id: u.find((o) => o.method === "session/request_permission")!.id, result: { outcome: { outcome: "selected", optionId: "3" } } });
    assert.equal(u.child.sent[0].value, "No");
    const v = await started();
    ask(v);
    await v.call({ jsonrpc: "2.0", id: v.find((o) => o.method === "session/request_permission")!.id, error: { code: -1, message: "x" } });
    assert.equal(v.child.sent[0].cancelled, true);
  });

  it("any other dialog is cancelled, and a warning is shown as text", async () => {
    const t = await started();
    t.child.emit({ type: "extension_ui_request", id: "q1", method: "select", title: "Which file?", options: ["a", "b"] });
    t.child.emit({ type: "extension_ui_request", id: "q2", method: "confirm", title: "Switch to Auto?", message: "…" });
    t.child.emit({ type: "extension_ui_request", id: "q3", method: "input", title: "?" });
    assert.deepEqual(t.child.sent.map((s) => [s.id, s.cancelled]), [["q1", true], ["q2", true], ["q3", true]]);
    t.child.emit({ type: "extension_ui_request", id: "n1", method: "notify", message: "Blocked by the policy: x", notifyType: "warning" });
    t.child.emit({ type: "extension_ui_request", id: "n2", method: "notify", message: "Mode: Ask", notifyType: "info" });
    t.child.emit({ type: "extension_ui_request", id: "n3", method: "setStatus", statusKey: "k" });
    assert.equal(t.updates("agent_message_chunk").length, 1);
    assert.equal(t.child.sent.length, 3);
  });
});

describe("acp: shutdown", () => {
  it("closing the editor's side closes every child", async () => {
    const t = await started();
    t.agent.closeAll();
    assert.equal(t.child.closed, true);
  });
});
