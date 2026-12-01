// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Remote control driven from the phone/web (SPEC §771 phase 1): the session's permission mode applies, questions go to
 * the phone and the first answer wins, 45 s without one is a No, interrupt and mode work, every command is logged.
 */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { RemoteClient, RemoteGate, RemoteQuestions, cleanMessage, installRemote, readRemoteLog, readRemoteState, writeRemoteState, type QuestionTransport, type RemoteDrive } from "../src/index.ts";
import { installApprovals } from "../src/approvals.ts";

type Handler = (event: unknown, ctx: unknown) => unknown;
const tmp = mkdtempSync(join(tmpdir(), "eri-drive-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
const SECRET = "ecm1.testsecretvalue0123456789abcdef"; // gitleaks:allow (fake)
const RID = (n: number) => `r_${String(n).padStart(20, "0")}`;
const QID = "q_" + "0123456789abcdef0123";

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
  return { api, call, sent };
}

function ctx(over: Record<string, unknown> = {}) {
  const asked: string[] = [];
  const notes: string[] = [];
  const aborts = { n: 0 };
  let release: ((v: string | undefined) => void) | null = null;
  const status = new Map<string, string | undefined>();
  const c = {
    mode: "tui",
    hasUI: true,
    cwd: join(tmp, "proj"),
    signal: undefined as AbortSignal | undefined,
    model: { provider: "eri", id: "m" },
    isIdle: () => true,
    abort: () => void aborts.n++,
    sessionManager: { getSessionId: () => "sess-1" },
    ui: {
      setStatus: (k: string, v: string | undefined) => status.set(k, v),
      notify: (t: string) => notes.push(t),
      // a dialog that stays open until the test answers it or its signal aborts
      select: (t: string, _o?: string[], opts?: { signal?: AbortSignal }) =>
        new Promise<string | undefined>((res) => {
          asked.push(t);
          release = res;
          opts?.signal?.addEventListener("abort", () => res(undefined));
        }),
      confirm: async () => true,
    },
    ...over,
  };
  return { c, asked, notes, aborts, status, answerHere: (v: string) => release?.(v) };
}

const proj = join(tmp, "proj");
mkdirSync(proj, { recursive: true });
const policy = { workspace: proj, agentDir: join(tmp, "agent"), agentDirRefs: [join(tmp, "agent").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")], fullAccess: true, writeOutside: "ask" as const, denyAsAsk: true };
const bash = (command: string) => ({ type: "tool_call", toolName: "bash", toolCallId: "t", input: { command } });
const settle = (ms = 80) => new Promise((r) => setTimeout(r, ms));

function transport(over: Partial<QuestionTransport> = {}) {
  const opened: unknown[] = [];
  const resolved: [string, string][] = [];
  const t: QuestionTransport = {
    open: async (i) => (opened.push(i), { id: QID, expiresInS: 45 }),
    resolve: async (id, d) => void resolved.push([id, d]),
    ...over,
  };
  return { t, opened, resolved };
}

describe("a question goes to the phone and the first answer wins", () => {
  it("the phone says yes: the dialog at the terminal closes and the command runs", async () => {
    const pi = fakePi();
    const tr = transport();
    const qs = new RemoteQuestions(tr.t);
    installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteAsk: (i) => qs.open(i) });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    const p = pi.call("tool_call", bash("git push origin main"), x.c);
    await settle();
    assert.equal(x.asked.length, 1, "the terminal asks too");
    assert.deepEqual(tr.opened, [{ kind: "command", command: "git push origin main", cwd: proj }]);
    assert.equal(qs.answer(QID, "allow", false), true);
    assert.equal(await p, undefined, "allowed");
  });

  it("the phone says no, or «remember»: no = blocked; remember = yes for the session", async () => {
    const pi = fakePi();
    const qs = new RemoteQuestions(transport().t);
    installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteAsk: (i) => qs.open(i) });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    let p = pi.call("tool_call", bash("git push origin main"), x.c);
    await settle();
    qs.answer(QID, "deny", false);
    assert.equal(((await p) as { block?: boolean }).block, true);
    p = pi.call("tool_call", bash("git push origin main"), x.c);
    await settle();
    qs.answer(QID, "allow", true);
    assert.equal(await p, undefined);
    assert.equal(await pi.call("tool_call", bash("git push origin main"), x.c), undefined, "remembered: not asked again");
  });

  it("the terminal answers first: the card on the phone is closed with that answer; a late phone answer finds nothing", async () => {
    const pi = fakePi();
    const tr = transport();
    const qs = new RemoteQuestions(tr.t);
    installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteAsk: (i) => qs.open(i) });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    const p = pi.call("tool_call", bash("git push origin main"), x.c);
    await settle();
    x.answerHere("No");
    assert.equal(((await p) as { block?: boolean }).block, true);
    await settle(20);
    assert.deepEqual(tr.resolved, [[QID, "deny"]]);
    assert.equal(qs.answer(QID, "allow", false), false, "too late");
  });

  it("45 s without an answer from a turn the phone started is a No; a keyboard turn keeps its dialog", async () => {
    for (const remoteStarted of [true, false]) {
      const pi = fakePi();
      const tr = transport();
      const qs = new RemoteQuestions(tr.t, { ttlMs: () => 30 });
      installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteAsk: (i) => qs.open(i), remoteStarted: () => remoteStarted });
      const x = ctx();
      await pi.call("session_start", {}, x.c);
      const p = pi.call("tool_call", bash("git push origin main"), x.c);
      await settle(120);
      assert.deepEqual(tr.resolved, [[QID, "expired"]], "the card expired on the server too");
      if (remoteStarted) assert.equal(((await p) as { block?: boolean }).block, true);
      else {
        x.answerHere("Yes");
        assert.equal(await p, undefined, "somebody at the keyboard may still answer");
      }
    }
  });

  it("a server that refuses the question: a keyboard turn keeps its dialog, a turn the phone started is a No (nobody to wait for)", async () => {
    const pi = fakePi();
    const qs = new RemoteQuestions(transport({ open: async () => null }).t);
    installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteAsk: (i) => qs.open(i), remoteStarted: () => true });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    const r = (await pi.call("tool_call", bash("git push origin main"), x.c)) as { block?: boolean };
    assert.equal(r.block, true);
  });

  it("a server that does not take the question leaves only the terminal's dialog", async () => {
    const pi = fakePi();
    const qs = new RemoteQuestions(transport({ open: async () => null }).t);
    installApprovals(pi.api as never, { lang: "en", policy, mode: "ask", remoteAsk: (i) => qs.open(i) });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    const p = pi.call("tool_call", bash("git push origin main"), x.c);
    await settle();
    x.answerHere("Yes");
    assert.equal(await p, undefined);
  });

  it("Semi-auto lets a project command through without asking, Plan blocks it, and nothing is posted for either", async () => {
    for (const [mode, blocked] of [["auto", false], ["plan", true]] as const) {
      const pi = fakePi();
      const tr = transport();
      const qs = new RemoteQuestions(tr.t);
      installApprovals(pi.api as never, { lang: "en", policy, mode, remoteAsk: (i) => qs.open(i) });
      const x = ctx();
      await pi.call("session_start", {}, x.c);
      const r = (await pi.call("tool_call", { type: "tool_call", toolName: "write", toolCallId: "t", input: { path: join(proj, "a.txt"), content: "x" } }, x.c)) as { block?: boolean } | undefined;
      assert.equal(r?.block === true, blocked, mode);
      assert.deepEqual(tr.opened, [], mode);
    }
  });

  it("only a question this machine opened can take an answer", () => {
    const qs = new RemoteQuestions(transport().t);
    assert.equal(qs.answer(QID, "allow", false), false);
    assert.equal(qs.answer("q_" + "f".repeat(20), "allow", true), false);
  });

  it("cancelAll (interrupt, turn end, revoke) turns every open question into a No", async () => {
    const tr = transport();
    const qs = new RemoteQuestions(tr.t);
    const q = qs.open({ kind: "command", command: "ls", cwd: proj });
    await settle(20);
    assert.equal(qs.waiting(), true);
    qs.cancelAll();
    assert.equal((await q.result).decision, "deny");
    assert.deepEqual(tr.resolved, [[QID, "deny"]]);
    assert.equal(qs.waiting(), false);
  });
});

function server(script: { polls: unknown[] }) {
  const log: { path: string; query: string; body: string }[] = [];
  const f = (async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    log.push({ path: u.pathname, query: u.search, body: typeof init.body === "string" ? init.body : "" });
    if (u.pathname.endsWith("/poll")) {
      const next = script.polls.shift();
      if (next === undefined) {
        await new Promise((r) => setTimeout(r, 20));
        return new Response(JSON.stringify({ messages: [], watch: true, flush_s: 2 }), { status: 200 });
      }
      return new Response(JSON.stringify({ messages: next, watch: false, flush_s: 10 }), { status: 200 });
    }
    return new Response("{}", { status: 200 });
  }) as unknown as typeof fetch;
  return { f, log };
}

function agentDir() {
  const d = mkdtempSync(join(tmp, "a-"));
  writeRemoteState(d, { enabled: true, machineId: "m_1", secret: SECRET });
  return d;
}

function setup(polls: unknown[], mode: { v: "ask" | "plan" | "auto" | "bypass" } = { v: "ask" }) {
  const dir = agentDir();
  const gate = new RemoteGate();
  const srv = server({ polls });
  const pi = fakePi();
  const qs = new RemoteQuestions(transport().t);
  const metas: unknown[] = [];
  const drive: RemoteDrive = { mode: () => mode.v, setMode: async (m) => ((mode.v = m), true), questions: qs };
  installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate, waitS: 0, sleep: async () => {}, drive, onMeta: (m) => metas.push(m) });
  return { dir, gate, srv, pi, qs, mode, metas };
}

describe("the machine side of a driven session", () => {
  it("a prompt starts a turn under the session's mode (the read-only gate is not forced), and says so", async () => {
    const s = setup([[{ id: RID(1), session: "sess-1", kind: "prompt", text: "run the tests" }]]);
    const x = ctx();
    await s.pi.call("session_start", {}, x.c);
    await settle();
    assert.deepEqual(s.pi.sent, ["run the tests"]);
    assert.match(x.notes.join("\n"), /permissions: ask|permessi: ask/);
    assert.doesNotMatch(x.notes.join("\n"), /READ-ONLY/);
    await s.pi.call("agent_end", {}, x.c);
    await s.pi.call("session_shutdown", {}, x.c);
    const log = readRemoteLog(s.dir);
    assert.equal(log[0].cmd, "prompt");
    assert.equal(log[0].result, "accepted");
    assert.equal(log[0].session, "sess-1");
  });

  it("the poll reports state, mode and protocol 2, and takes the server's «someone is watching»", async () => {
    const s = setup([], { v: "plan" });
    const x = ctx();
    await s.pi.call("session_start", {}, x.c);
    await settle();
    await s.pi.call("session_shutdown", {}, x.c);
    const p = s.srv.log.find((l) => l.path.endsWith("/poll"))!;
    assert.match(p.query, /state=idle/);
    assert.match(p.query, /mode=plan/);
    assert.match(p.query, /proto=2/);
    assert.deepEqual(s.metas[0], { watch: true, flushS: 2 });
  });

  it("interrupt aborts the turn and denies open questions", async () => {
    const s = setup([[{ id: RID(2), session: "sess-1", kind: "interrupt" }]]);
    const q = s.qs.open({ kind: "command", command: "ls", cwd: proj });
    const x = ctx({ isIdle: () => false });
    await s.pi.call("session_start", {}, x.c);
    await settle();
    assert.equal(x.aborts.n >= 1, true);
    assert.equal((await q.result).decision, "deny");
    assert.equal(readRemoteLog(s.dir).some((e) => e.cmd === "interrupt" && e.result === "done"), true);
    await s.pi.call("session_shutdown", {}, x.c);
  });

  it("mode changes the session's mode (ERI Code names mapped), and an unknown one is refused", async () => {
    const m = { v: "ask" as "ask" | "plan" | "auto" | "bypass" };
    const s = setup([[{ id: RID(3), session: "sess-1", kind: "mode", mode: "semi_auto" }], [{ id: RID(4), session: "sess-1", kind: "mode", mode: "bogus" }], [{ id: RID(5), session: "sess-1", kind: "mode", mode: "full_auto" }]], m);
    const x = ctx();
    await s.pi.call("session_start", {}, x.c);
    await settle(150);
    await s.pi.call("session_shutdown", {}, x.c);
    assert.equal(m.v, "bypass");
    const acks = s.srv.log.filter((l) => l.path.endsWith("/ack")).map((l) => JSON.parse(l.body).status);
    assert.deepEqual(acks, ["done", "done"]);
    assert.equal(cleanMessage({ id: RID(4), kind: "mode", mode: "bogus" }), null);
  });

  it("an answer reaches the open question; a repeated or invented one is refused", async () => {
    const s = setup([[], [{ id: RID(6), session: "sess-1", kind: "answer", request_id: QID, decision: "allow", remember: true }], [{ id: RID(7), session: "sess-1", kind: "answer", request_id: QID, decision: "deny" }]]);
    const x = ctx();
    await s.pi.call("session_start", {}, x.c);
    const q = s.qs.open({ kind: "command", command: "ls", cwd: proj }); // opened by an approval during a turn, after the session began
    await settle(150);
    await s.pi.call("session_shutdown", {}, x.c);
    const a = await q.result;
    assert.deepEqual([a.decision, a.remember, a.from], ["allow", true, "phone"]);
    const acks = s.srv.log.filter((l) => l.path.endsWith("/ack")).map((l) => JSON.parse(l.body));
    assert.deepEqual(acks.map((b) => b.status), ["done", "refused"]);
  });

  it("an OLDER server (no flush_s in the poll answer) keeps the turn read-only whatever the terminal mode is", async () => {
    const dir = agentDir();
    const gate = new RemoteGate();
    let first = true;
    const old = (async (url: string) => {
      const u = new URL(url);
      if (u.pathname.endsWith("/poll")) {
        await new Promise((r) => setTimeout(r, 20));
        const messages = first ? [{ id: RID(9), session: "sess-1", text: "list the files" }] : [];
        first = false;
        return new Response(JSON.stringify({ messages }), { status: 200 }); // no flush_s: a server that does not know §771
      }
      return new Response("{}", { status: 200 });
    }) as unknown as typeof fetch;
    const pi = fakePi();
    const qs = new RemoteQuestions(transport().t);
    installApprovals(pi.api as never, { lang: "en", policy, mode: "bypass", remoteTurn: () => gate.active && !gate.driven });
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: old, gate, waitS: 0, sleep: async () => {}, drive: { mode: () => "bypass", setMode: async () => true, questions: qs } });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    await settle();
    assert.equal(gate.driven, false);
    assert.equal(gate.active, true, "a remote turn is running");
    const r = (await pi.call("tool_call", bash("rm -rf /tmp/x"), x.c)) as { block?: boolean };
    assert.equal(r.block, true, "still the read-only gate: bash is blocked even in Bypass");
    assert.doesNotMatch(x.notes.join("\n"), /permissions: bypass/);
    await pi.call("session_shutdown", {}, x.c);
  });

  it("a machine that is not driven refuses interrupt, mode and answer", async () => {
    const dir = agentDir();
    const srv = server({ polls: [[{ id: RID(8), session: "sess-1", kind: "interrupt" }]] });
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: srv.f, gate: new RemoteGate(), waitS: 0, sleep: async () => {} });
    const x = ctx();
    await pi.call("session_start", {}, x.c);
    await settle();
    await pi.call("session_shutdown", {}, x.c);
    assert.equal(x.aborts.n, 0);
    assert.deepEqual(srv.log.filter((l) => l.path.endsWith("/ack")).map((l) => JSON.parse(l.body).status), ["refused"]);
    assert.doesNotMatch(srv.log.find((l) => l.path.endsWith("/poll"))!.query, /proto=2/);
  });

  it("revoked (403) stops the loop, aborts a running turn and denies what is open", async () => {
    const dir = agentDir();
    const qs = new RemoteQuestions(transport().t);
    const f = (async (url: string) => new Response("{}", { status: new URL(url).pathname.endsWith("/poll") ? 403 : 200 })) as unknown as typeof fetch;
    const pi = fakePi();
    installRemote(pi.api as never, { server: "https://eri.example.test", token: "sbmcp_x", dir, env: {}, fetch: f, gate: new RemoteGate(), waitS: 0, sleep: async () => {}, drive: { mode: () => "ask", setMode: async () => true, questions: qs } });
    const q = qs.open({ kind: "command", command: "ls", cwd: proj });
    const x = ctx({ isIdle: () => false });
    await pi.call("session_start", {}, x.c);
    await settle();
    assert.equal(readRemoteState(dir).enabled, false);
    assert.equal((await q.result).decision, "deny");
    assert.equal(readRemoteLog(dir).at(-1)?.cmd, "revoked");
  });
});

describe("the log and the messages", () => {
  it("cleanMessage: closed kinds, ids checked", () => {
    assert.equal(cleanMessage({ id: RID(1), kind: "exec", text: "x" }), null);
    assert.equal(cleanMessage({ id: RID(1), kind: "answer", request_id: "../x", decision: "allow" }), null);
    assert.equal(cleanMessage({ id: RID(1), kind: "answer", request_id: QID, decision: "maybe" }), null);
    assert.equal(cleanMessage({ id: RID(1), kind: "interrupt" })?.kind, "interrupt");
    assert.equal(cleanMessage({ id: RID(1), text: "no kind = a prompt" })?.kind, "prompt");
  });

  it("the log is 0600, newest last, bounded, and a bad line is skipped", async () => {
    const { appendRemoteLog } = await import("../src/remote/log.ts");
    const dir = mkdtempSync(join(tmp, "l-"));
    for (let i = 0; i < 5; i++) appendRemoteLog(dir, { ts: i, session: "s", cmd: "prompt", detail: `x${i}\n\u0007y` });
    assert.equal(statSync(join(dir, "remote-log.jsonl")).mode & 0o777, 0o600);
    const rows = readRemoteLog(dir, 3);
    assert.deepEqual(rows.map((r) => r.ts), [2, 3, 4]);
    assert.equal(rows[0].detail, "x2 y");
  });

  it("a RemoteClient against a hostile open-request answer returns null", async () => {
    const c = new RemoteClient({ server: "https://eri.example.test", token: "t", fetch: (async () => new Response(JSON.stringify({ id: "../../x" }))) as unknown as typeof fetch });
    assert.equal(await c.openRequest(SECRET, { kind: "command", command: "ls", cwd: "/" }), null);
  });
});
