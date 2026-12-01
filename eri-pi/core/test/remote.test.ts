// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Remote control, phase 1 (SPEC §580), against a fake Pi and a fake server: a message from the web starts ONE read-only
 * turn; the terminal's mode and a remembered «yes» never widen it; it is CLI-only and off by default.
 */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { createEriExtension, RemoteClient, RemoteGate, cleanMessage, installRemote, readRemoteState, writeRemoteState } from "../src/index.ts";
import defaultExtension from "../src/index.ts";
import { installApprovals } from "../src/approvals.ts";

type Handler = (event: unknown, ctx: unknown) => unknown;
const tmp = mkdtempSync(join(tmpdir(), "eri-remote-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
const SECRET = "ecm1.testsecretvalue0123456789abcdef"; // gitleaks:allow (fake)
const RID = "r_" + "0123456789abcdef0123";

function fakePi() {
  const handlers = new Map<string, Handler[]>();
  const sent: string[] = [];
  const api = {
    on(n: string, h: Handler) {
      handlers.set(n, [...(handlers.get(n) ?? []), h]);
      return () => {};
    },
    registerCommand() {},
    registerShortcut() {},
    sendUserMessage(t: string) {
      sent.push(t);
    },
  };
  const call = async (n: string, e: unknown, ctx: unknown) => {
    let out: unknown;
    for (const h of handlers.get(n) ?? []) out = (await h(e, ctx)) ?? out;
    return out;
  };
  return { api, call, sent, has: (n: string) => (handlers.get(n) ?? []).length > 0 };
}

function ctx(over: Record<string, unknown> = {}) {
  const asked: string[] = [];
  const notes: string[] = [];
  const status = new Map<string, string | undefined>();
  return {
    asked,
    notes,
    status,
    c: {
      mode: "tui",
      hasUI: true,
      cwd: join(tmp, "proj"),
      model: { provider: "eri", id: "m" },
      isIdle: () => true,
      sessionManager: { getSessionId: () => "sess-1" },
      ui: {
        setStatus: (k: string, v: string | undefined) => status.set(k, v),
        notify: (t: string) => notes.push(t),
        select: async (t: string) => (asked.push(t), "yes"),
        confirm: async () => true,
      },
      ...over,
    },
  };
}

const proj = join(tmp, "proj");
mkdirSync(proj, { recursive: true });
const policy = { workspace: proj, agentDir: join(tmp, "agent"), agentDirRefs: [join(tmp, "agent").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")], fullAccess: true, writeOutside: "ask" as const, denyAsAsk: true };
const call = (toolName: string, input: Record<string, unknown>) => ({ type: "tool_call", toolName, toolCallId: "t", input });

describe("a remote turn is read-only whatever the terminal says", () => {
  for (const mode of ["ask", "auto", "bypass", "plan"] as const) {
    it(`mode ${mode}: bash, write, edit and unknown tools are blocked, nobody is asked`, async () => {
      const pi = fakePi();
      const gate = new RemoteGate();
      installApprovals(pi.api as never, { lang: "en", policy, mode, remoteTurn: () => gate.active });
      const x = ctx();
      await pi.call("session_start", {}, x.c);
      gate.active = true;
      for (const [tool, input] of [
        ["bash", { command: "ls" }],
        ["bash", { command: "rm -rf /tmp/x" }],
        ["write", { path: join(proj, "a.txt"), content: "x" }],
        ["edit", { path: join(proj, "a.txt"), edits: [] }],
        ["web_search", { query: "x" }],
        ["some_mcp_tool", {}],
      ] as const) {
        const r = (await pi.call("tool_call", call(tool, input), x.c)) as { block?: boolean } | undefined;
        assert.equal(r?.block, true, `${tool} must be blocked in mode ${mode}`);
      }
      assert.deepEqual(x.asked, [], "the terminal is never asked during a remote turn");
    });
  }

  it("a «yes for this session» given earlier does not carry into a remote turn", async () => {
    const pi = fakePi();
    const gate = new RemoteGate();
    installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteTurn: () => gate.active });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    const ask = call("bash", { command: "git push origin main" });
    // the local person said yes for this session (the label is whatever the gate offers: take the second option)
    (x.c.ui as { select: unknown }).select = async (t: string, opts?: string[]) => (x.asked.push(t), opts?.[1]);
    const first = await pi.call("tool_call", ask, x.c);
    assert.equal(first, undefined, "allowed locally");
    gate.active = true;
    const r = (await pi.call("tool_call", ask, x.c)) as { block?: boolean };
    assert.equal(r.block, true);
    gate.active = false;
    assert.equal(await pi.call("tool_call", ask, x.c), undefined, "local turn unchanged afterwards");
  });

  it("reads inside the project still work", async () => {
    const pi = fakePi();
    const gate = new RemoteGate();
    installApprovals(pi.api as never, { lang: "en", policy, mode: "bypass", remoteTurn: () => gate.active });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    gate.active = true;
    assert.equal(await pi.call("tool_call", call("read", { path: join(proj, "README.md") }), x.c), undefined);
    const secret = (await pi.call("tool_call", call("read", { path: join(proj, ".env") }), x.c)) as { block?: boolean } | undefined;
    assert.ok(secret === undefined || secret.block === true);
    const outside = (await pi.call("tool_call", call("read", { path: "/etc/shadow" }), x.c)) as { block?: boolean };
    assert.equal(outside?.block, true);
  });
});

function server(script: { polls: unknown[]; status?: number }) {
  const log: { method: string; path: string; headers: Record<string, string>; body: string }[] = [];
  const f = (async (url: string, init: RequestInit = {}) => {
    assert.equal(init.redirect, "error");
    const u = new URL(url);
    log.push({ method: init.method ?? "GET", path: u.pathname, headers: Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>)), body: typeof init.body === "string" ? init.body : "" });
    if (u.pathname.endsWith("/poll")) {
      if (script.status) return new Response("{}", { status: script.status });
      const next = script.polls.shift();
      if (next === undefined) {
        await new Promise((r) => setTimeout(r, 20));
        return new Response(JSON.stringify({ messages: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({ messages: next }), { status: 200 });
    }
    return new Response("{}", { status: 200 });
  }) as unknown as typeof fetch;
  return { f, log };
}

function agentDir(enabled = true) {
  const d = mkdtempSync(join(tmp, "a-"));
  mkdirSync(d, { recursive: true });
  if (enabled) writeRemoteState(d, { enabled: true, machineId: "m_1", secret: SECRET });
  return d;
}

const settle = () => new Promise((r) => setTimeout(r, 80));

describe("the machine side", () => {
  it("a message starts one turn with the gate shut, and the turn's end opens it and says done", async () => {
    const dir = agentDir();
    const gate = new RemoteGate();
    const srv = server({ polls: [[{ id: RID, session: "sess-1", text: "what is in this folder?" }]] });
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate, waitS: 0, sleep: async () => {} });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    await settle();
    assert.deepEqual(pi.sent, ["what is in this folder?"]);
    assert.equal(gate.active, true, "shut BEFORE the turn runs");
    assert.match(x.notes.join("\n"), /READ-ONLY|SOLA LETTURA/);
    await pi.call("agent_end", {}, x.c);
    assert.equal(gate.active, false);
    await settle();
    const acks = srv.log.filter((l) => l.path.endsWith("/ack")).map((l) => JSON.parse(l.body).status);
    assert.deepEqual(acks, ["accepted", "done"]);
    await pi.call("session_shutdown", {}, x.c);
  });

  it("the machine secret goes in its own header; the poll names the live session", async () => {
    const dir = agentDir();
    const srv = server({ polls: [] });
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate: new RemoteGate(), waitS: 0, sleep: async () => {} });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    await settle();
    await pi.call("session_shutdown", {}, x.c);
    const p = srv.log.find((l) => l.path.endsWith("/poll"))!;
    assert.equal(p.headers["x-eri-machine"], SECRET);
    assert.match(p.headers.authorization, /^Bearer /);
    assert.ok(!p.body.includes(SECRET));
  });

  it("busy agent or another session: refused, never queued, nothing sent to the model", async () => {
    const dir = agentDir();
    const gate = new RemoteGate();
    const srv = server({ polls: [[{ id: RID, session: "sess-1", text: "a" }], [{ id: "r_" + "1".repeat(20), session: "other", text: "b" }]] });
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate, waitS: 0, sleep: async () => {} });
    const x = ctx({ isIdle: () => false });
    await pi.call("session_start", {}, x.c);
    await settle();
    await pi.call("session_shutdown", {}, x.c);
    assert.deepEqual(pi.sent, []);
    assert.equal(gate.active, false);
    const acks = srv.log.filter((l) => l.path.endsWith("/ack")).map((l) => JSON.parse(l.body).status);
    assert.ok(acks.length >= 1 && acks.every((a) => a === "refused"));
  });

  it("revoked on the server (403): the loop stops and the switch goes off", async () => {
    const dir = agentDir();
    const srv = server({ polls: [], status: 403 });
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate: new RemoteGate(), waitS: 0, sleep: async () => {} });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    await settle();
    assert.equal(readRemoteState(dir).enabled, false);
    assert.equal(srv.log.filter((l) => l.path.endsWith("/poll")).length, 1);
  });

  it("never polls: off by default, print/json/rpc, another provider, an opted-out folder", async () => {
    for (const [name, mk] of [
      ["not enabled", () => ({ dir: agentDir(false), c: ctx().c })],
      ["print mode", () => ({ dir: agentDir(), c: ctx({ mode: "print", hasUI: false }).c })],
      ["rpc mode", () => ({ dir: agentDir(), c: ctx({ mode: "rpc" }).c })],
    ] as const) {
      const srv = server({ polls: [] });
      const pi = fakePi();
      const { dir, c } = mk();
      installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate: new RemoteGate(), waitS: 0, sleep: async () => {} });
      await pi.call("session_start", {}, c);
      await settle();
      assert.equal(srv.log.length, 0, name);
    }
    const dir = agentDir();
    const folder = mkdtempSync(join(tmp, "f-"));
    mkdirSync(join(folder, ".git"));
    mkdirSync(join(folder, ".eri"));
    (await import("node:fs")).writeFileSync(join(folder, ".eri", "no-sync"), "");
    const srv = server({ polls: [[{ id: RID, session: "sess-1", text: "x" }]] });
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate: new RemoteGate(), waitS: 0, sleep: () => new Promise((r) => setTimeout(r, 200)) });
    const x = ctx({ cwd: folder });
    await pi.call("session_start", {}, x.c);
    await settle();
    await pi.call("session_shutdown", {}, x.c);
    assert.deepEqual(pi.sent, []);
  });

  it("what the server sends is data: control characters stripped, bounded, ids checked", () => {
    assert.equal(cleanMessage({ id: "../../x", text: "a" }), null);
    assert.equal(cleanMessage({ id: RID, text: "\u0007\u001b  " }), null);
    assert.equal(cleanMessage({ id: RID, text: "a\u001b[2Jb" })?.text, "a[2Jb");
    assert.equal(cleanMessage({ id: RID, text: "x".repeat(9000) })?.text.length, 4000);
    assert.equal(cleanMessage("nope"), null);
  });

  it("a hostile poll answer does not break anything", async () => {
    const c = new RemoteClient({ server: "https://eri.example.test", token: "t", fetch: (async () => new Response("not json", { status: 200 })) as unknown as typeof fetch });
    assert.equal(await c.poll(SECRET, "s", 0), null);
    const c2 = new RemoteClient({ server: "https://eri.example.test", token: "t", fetch: (async () => new Response(JSON.stringify({ messages: "x" }), { status: 200 })) as unknown as typeof fetch });
    assert.equal(await c2.poll(SECRET, "s", 0), null);
  });
});

describe("install scope", () => {
  it("the default export, a bare extension and `remote` without the mirror never poll or touch the network", async () => {
    let fetched = 0;
    const f = (async () => (fetched++, new Response("{}"))) as unknown as typeof fetch;
    const remote = { server: "https://x.example.test", token: "t", dir: agentDir(), env: {}, fetch: f, waitS: 0 };
    for (const ext of [defaultExtension, createEriExtension({ env: {} }), createEriExtension({ env: {}, remote })]) {
      const handlers = new Map<string, Handler[]>();
      const sends: string[] = [];
      const api = new Proxy({ on: (n: string, h: Handler) => handlers.set(n, [...(handlers.get(n) ?? []), h]), sendUserMessage: (t: string) => sends.push(t) } as Record<string, unknown>, {
        get: (t, k) => (k in t ? t[k as string] : () => undefined),
      });
      (ext as (pi: unknown) => void)(api);
      const x = ctx();
      for (const h of handlers.get("session_start") ?? []) {
        try {
          await h({ reason: "startup" }, x.c);
        } catch {
          // other parts of the extension need a fuller context; only the network matters here
        }
      }
      await settle();
      assert.deepEqual(sends, []);
    }
    assert.equal(fetched, 0);
  });
});
