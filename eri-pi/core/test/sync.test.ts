// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The session mirror (SPEC §253) against a fake Pi and a fake server:
 * what is captured, that it is idempotent and resumable, the opt-outs, the
 * no-backfill rule, a hostile server, and the CANARY test: planted secrets
 * must appear zero times in everything the CLI sent (URL, headers, body).
 */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { Redactor, folderExcluded, installSync, readSyncState, toEvents, writeSyncState, type SyncOptions } from "../src/index.ts";

type Handler = (event: unknown, ctx: unknown) => unknown;
const TOKEN = "sbmcp_canarydevicetoken0123456789"; // gitleaks:allow (a fake token for the test)
const ENV_SECRET = "envcanaryvalue-Zx81qPlm"; // gitleaks:allow
const DOTENV_SECRET = "dotenv-canary-value-77abQ"; // gitleaks:allow
const DOTENV_PASS = "dotenvpasscanary9"; // gitleaks:allow
const GH = "ghp_" + "canary0123456789012345678901234567"; // gitleaks:allow
const SK = "sk-" + "canaryabcdefghijklmnopqrstuvwx"; // gitleaks:allow
const PEM = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAAcanaryKEYbody\n-----END OPENSSH PRIVATE KEY-----"; // gitleaks:allow
const IGNORED = "ignoredfilecanary-5521zz"; // gitleaks:allow
const BEARER = "Bearer abcdefghijklmnop12345canary"; // gitleaks:allow
const CANARIES = [TOKEN, ENV_SECRET, DOTENV_SECRET, DOTENV_PASS, GH, SK, "canaryKEYbody", IGNORED, "abcdefghijklmnop12345canary"];

let root: string;
let proj: string;
let home: string;
let dir: string;
before(() => {
  root = mkdtempSync(join(tmpdir(), "eri-sync-"));
  home = join(root, "home");
  proj = join(home, "work", "proj");
  dir = join(home, ".eri", "agent");
  mkdirSync(proj, { recursive: true });
  mkdirSync(join(proj, ".git"));
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(proj, ".env"), `DB_URL=postgres://u:${DOTENV_PASS}@db/x\nOTHER="${DOTENV_SECRET}"\nPORT=80\n`);
  writeFileSync(join(proj, ".gitignore"), "notes-private.txt\nbuild/\n*.secret\n");
});
after(() => rmSync(root, { recursive: true, force: true }));

function fakeServer(opts: { enabled?: boolean; status?: number; badSeq?: boolean } = {}) {
  const log: { method: string; url: string; headers: Record<string, string>; body: string }[] = [];
  const stored = new Map<string, Map<string, { seq: number; kind: string; body: unknown }>>();
  const doFetch = (async (url: string, init: RequestInit = {}) => {
    const headers = Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>));
    const body = typeof init.body === "string" ? init.body : "";
    log.push({ method: init.method ?? "GET", url, headers, body });
    assert.equal(init.redirect, "error", "no redirects are followed");
    const j = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status, headers: { "content-type": "application/json" } });
    const path = new URL(url).pathname;
    if (opts.status && path.includes("/ingest/") && init.method === "POST") return j({}, opts.status);
    if (path === "/v1/code/cli/sync/config") return j({ enabled: opts.enabled !== false });
    const m = /\/ingest\/([^/]+)$/.exec(path);
    if (m && init.method === "GET") {
      const s = stored.get(m[1]);
      return j({ last_seq: s ? Math.max(-1, ...[...s.values()].map((e) => e.seq)) : -1 });
    }
    if (m && init.method === "POST") {
      const b = JSON.parse(body) as { events: { id: string; seq: number; kind: string; body: unknown }[] };
      const s = stored.get(m[1]) ?? new Map();
      stored.set(m[1], s);
      let last = -1;
      for (const e of b.events) {
        if (!s.has(e.id)) s.set(e.id, e);
        last = Math.max(last, e.seq);
      }
      return j({ accepted: b.events.length, last_seq: opts.badSeq ? "oops" : Math.max(last, ...[...s.values()].map((e) => e.seq)) });
    }
    return j({}, 404);
  }) as unknown as typeof fetch;
  return { log, stored, fetch: doFetch };
}

function fakePi() {
  const handlers = new Map<string, Handler[]>();
  return {
    api: { on: (n: string, h: Handler) => void handlers.set(n, [...(handlers.get(n) ?? []), h]) } as never,
    emit: async (n: string, e: unknown, ctx: unknown) => {
      for (const h of handlers.get(n) ?? []) await h(e, ctx);
    },
  };
}

interface Entry { type: string; id: string; timestamp: string; message?: Record<string, unknown>; [k: string]: unknown }
const ts = (i: number) => new Date(Date.UTC(2026, 10, 16, 10, 0, i)).toISOString();
const user = (i: number, text: string): Entry => ({ type: "message", id: `u${i}`, timestamp: ts(i), message: { role: "user", content: text, timestamp: i } });
const asst = (i: number, text: string, calls: { id: string; name: string; arguments: Record<string, unknown> }[] = []): Entry => ({
  type: "message", id: `a${i}`, timestamp: ts(i),
  message: { role: "assistant", content: [{ type: "text", text }, ...calls.map((c) => ({ type: "toolCall", ...c }))], model: "eri-nothink", usage: { input: 10, output: 5 } },
});
const result = (i: number, id: string, name: string, text: string): Entry => ({
  type: "message", id: `r${i}`, timestamp: ts(i), message: { role: "toolResult", toolCallId: id, toolName: name, content: [{ type: "text", text }], isError: false },
});

function ctxFor(entries: Entry[], extra: Record<string, unknown> = {}) {
  const status: (string | undefined)[] = [];
  const notes: string[] = [];
  return {
    status, notes,
    ctx: {
      mode: "tui", cwd: proj, model: { provider: "eri", id: "eri-nothink" },
      ui: { setStatus: (_k: string, t: string | undefined) => status.push(t), notify: (m: string) => notes.push(m) },
      sessionManager: {
        getSessionId: () => "sess-0000-aaaa-0001", getEntries: () => entries, getHeader: () => ({ timestamp: ts(0) }),
        getSessionName: () => `fix with ${TOKEN} ${ENV_SECRET} ${DOTENV_SECRET}`,
      },
      ...extra,
    },
  };
}

function setup(srv: ReturnType<typeof fakeServer>, over: Partial<SyncOptions> = {}) {
  const pi = fakePi();
  const o: SyncOptions = { server: "https://eri.example", token: TOKEN, dir, env: { HOME: home, MY_API_TOKEN: ENV_SECRET, PATH: "/bin" }, version: "0.0.0", fetch: srv.fetch, shutdownMs: 2000, minIntervalMs: 0, ...over };
  const h = installSync(pi.api, o);
  return { ...pi, idle: h.idle, emit: async (n: string, e: unknown, c: unknown) => { await pi.emit(n, e, c); await h.idle(); } };
}
/** A new session starts empty, then its entries arrive (what `eri` does); resumed sessions are started with their entries. */
async function begin(pi: { emit: (n: string, e: unknown, c: unknown) => Promise<void> }, ctx: unknown, entries: Entry[], reason = "startup", preexisting = false) {
  const held = preexisting ? [] : entries.splice(0);
  await pi.emit("session_start", { reason }, ctx);
  entries.push(...held);
}
const reset = () => rmSync(join(dir, "sync"), { recursive: true, force: true });

describe("capture", () => {
  it("mirrors messages, tool calls and results, idempotently and resumably", async () => {
    reset();
    writeSyncState(dir, { ...readSyncState(dir), optedIn: true, paused: false, disabled: false, noticeShown: true });
    const srv = fakeServer();
    const pi = setup(srv);
    const entries: Entry[] = [user(1, "list files"), asst(2, "ok", [{ id: "c1", name: "bash", arguments: { command: "ls" } }]), result(3, "c1", "bash", "a.txt\nb.txt")];
    const { ctx, status } = ctxFor(entries);
    await begin(pi, ctx, entries);
    await pi.emit("turn_end", {}, ctx);
    const s = srv.stored.get("sess-0000-aaaa-0001")!;
    assert.deepEqual([...s.values()].map((e) => e.kind), ["message", "message", "tool_call", "tool_result"]);
    assert.equal(status.at(-1), "sync ●");
    entries.push(user(4, "thanks"));
    await pi.emit("turn_end", {}, ctx);
    assert.equal(s.size, 5);
    // a restart (new extension instance, same session) resumes from the server's cursor: nothing is re-sent
    const posts = srv.log.filter((l) => l.method === "POST").length;
    const pi2 = setup(srv);
    await begin(pi2, ctx, entries, "startup", true);
    await pi2.emit("turn_end", {}, ctx);
    assert.equal(srv.log.filter((l) => l.method === "POST").length, posts);
    assert.equal(s.size, 5);
    for (const l of srv.log) assert.equal(l.headers.authorization, `Bearer ${TOKEN}`);
  });

  it("sends nothing for a session on another provider, in print mode, before `eri sync enable`, when paused, disabled or opted out", async () => {
    const entries = [user(1, "hi"), asst(2, "yo")];
    const cases: [string, Record<string, unknown>, (() => void) | null][] = [
      ["provider", { model: { provider: "anthropic", id: "x" } }, null],
      ["print", { mode: "print" }, null],
      ["never enabled (opt-in)", {}, () => writeSyncState(dir, { ...readSyncState(dir), optedIn: false })],
      ["paused", {}, () => writeSyncState(dir, { ...readSyncState(dir), paused: true })],
      ["disabled", {}, () => writeSyncState(dir, { ...readSyncState(dir), paused: false, disabled: true })],
      ["no-sync file", {}, () => { writeSyncState(dir, { ...readSyncState(dir), disabled: false }); mkdirSync(join(proj, ".eri"), { recursive: true }); writeFileSync(join(proj, ".eri", "no-sync"), ""); }],
    ];
    for (const [name, extra, prep] of cases) {
      reset();
      writeSyncState(dir, { ...readSyncState(dir), optedIn: true, paused: false, disabled: false, noticeShown: true });
      prep?.();
      const srv = fakeServer();
      const pi = setup(srv);
      const { ctx } = ctxFor(entries, extra);
      await begin(pi, ctx, entries);
      await pi.emit("turn_end", {}, ctx);
      assert.equal(srv.log.filter((l) => l.method === "POST").length, 0, name);
    }
    rmSync(join(proj, ".eri"), { recursive: true, force: true });
    writeSyncState(dir, { ...readSyncState(dir), optedIn: true, paused: false, disabled: false });
  });

  it("a fresh machine is opt-in: the default state mirrors nothing", () => {
    const fresh = mkdtempSync(join(tmpdir(), "eri-sync-fresh-"));
    try {
      assert.equal(readSyncState(fresh).optedIn, false);
    } finally {
      rmSync(fresh, { recursive: true, force: true });
    }
  });

  it("folderExcluded: .eri/no-sync up the tree and exclude folders", () => {
    const st = readSyncState(dir);
    assert.equal(folderExcluded(proj, { ...st, exclude: [] }, home), false);
    assert.equal(folderExcluded(proj, { ...st, exclude: ["~/work"] }, home), true);
    assert.equal(folderExcluded(proj, { ...st, exclude: ["~/work2"] }, home), false);
  });

  it("does not backfill a session that existed before sync saw it", async () => {
    reset();
    const srv = fakeServer();
    const pi = setup(srv);
    const entries: Entry[] = [user(1, "old"), asst(2, "old answer")];
    const { ctx } = ctxFor(entries);
    await begin(pi, ctx, entries, "resume", true);
    await pi.emit("turn_end", {}, ctx);
    assert.equal(srv.stored.get("sess-0000-aaaa-0001")?.size ?? 0, 0);
    entries.push(user(3, "new turn"));
    await pi.emit("turn_end", {}, ctx);
    assert.deepEqual([...srv.stored.get("sess-0000-aaaa-0001")!.values()].map((e) => (e.body as { text: string }).text), ["new turn"]);
  });

  it("a server that does not mirror, refuses, or lies about the cursor is survived", async () => {
    const entries: Entry[] = [user(1, "hi")];
    for (const o of [{ enabled: false }, { status: 403 }, { badSeq: true }, { status: 500 }]) {
      reset();
      const srv = fakeServer(o);
      const pi = setup(srv);
      const { ctx } = ctxFor(entries);
      await begin(pi, ctx, entries);
      await assert.doesNotReject(pi.emit("turn_end", {}, ctx));
      await assert.doesNotReject(pi.emit("session_shutdown", { reason: "quit" }, ctx));
    }
  });

  it("an unreachable server does not break the session", async () => {
    reset();
    const pi = setup(fakeServer(), { fetch: (async () => { throw new Error("offline"); }) as unknown as typeof fetch });
    const e1 = [user(1, "hi")];
    const { ctx } = ctxFor(e1);
    await begin(pi, ctx, e1);
    await assert.doesNotReject(pi.emit("turn_end", {}, ctx));
  });
});

describe("canary secrets: zero hits in everything sent", () => {
  it("env, .env, token, patterns, PEM, ignored files, headers and metadata", async () => {
    reset();
    const srv = fakeServer();
    const pi = setup(srv, { secrets: [ENV_SECRET] });
    const b64 = Buffer.from(ENV_SECRET).toString("base64");
    const url = encodeURIComponent(DOTENV_SECRET);
    const entries: Entry[] = [
      user(1, `my key is ${GH} and token ${TOKEN}`),
      asst(2, `I see ${SK}`, [
        { id: "c1", name: "read", arguments: { path: ".env" } },
        { id: "c2", name: "read", arguments: { path: "notes-private.txt" } },
        { id: "c3", name: "bash", arguments: { command: `curl -H "Authorization: ${BEARER}" https://x` } },
        { id: "c4", name: "bash", arguments: { command: "printenv" } },
        { id: "c5", name: "write", arguments: { path: "id_rsa", content: PEM } },
        { id: "c6", name: "bash", arguments: { command: "echo hi" } },
      ]),
      result(3, "c1", "read", `DB_URL=postgres://u:${DOTENV_PASS}@db/x`),
      result(4, "c2", "read", IGNORED),
      result(5, "c3", "bash", `ok ${ENV_SECRET}`),
      result(6, "c4", "bash", `MY_API_TOKEN=${ENV_SECRET}`),
      result(7, "c5", "write", "done"),
      result(8, "c6", "bash", `hi ${b64} ${url} ${DOTENV_SECRET} ${PEM}`),
    ];
    const { ctx } = ctxFor(entries);
    await begin(pi, ctx, entries);
    await pi.emit("turn_end", {}, ctx);
    assert.ok(srv.log.some((l) => l.method === "POST"));
    // the Authorization header IS the credential: everything else, headers included, must be clean
    const everything = JSON.stringify(srv.log.map((l) => ({ ...l, headers: { ...l.headers, authorization: undefined } })));
    for (const c of CANARIES) {
      for (const form of [c, Buffer.from(c).toString("base64"), encodeURIComponent(c)]) assert.ok(!everything.includes(form), `canary leaked: ${c.slice(0, 12)}… as ${form === c ? "raw" : "encoded"}`);
    }
    assert.ok(!everything.includes(home), "the home directory is sent as ~");
    // what stays useful
    const posted = [...srv.stored.get("sess-0000-aaaa-0001")!.values()];
    assert.ok(posted.some((e) => JSON.stringify(e.body).includes("[withheld: secret-file]")));
    assert.ok(posted.some((e) => JSON.stringify(e.body).includes("[withheld: ignored]")));
    assert.ok(posted.some((e) => JSON.stringify(e.body).includes("[withheld: environment]")));
    assert.ok(posted.some((e) => JSON.stringify(e.body).includes("echo hi")));
  });
});

describe("hardening", () => {
  it("a session opened with -c/-r reports reason startup: its old history is still not uploaded", async () => {
    reset();
    const srv = fakeServer();
    const pi = setup(srv);
    const entries: Entry[] = [user(1, "old question"), asst(2, "old answer")];
    const { ctx } = ctxFor(entries);
    await begin(pi, ctx, entries, "startup", true);
    await pi.emit("turn_end", {}, ctx);
    assert.equal(srv.log.filter((l) => l.method === "POST").length, 0);
    entries.push(user(3, "fresh"));
    await pi.emit("turn_end", {}, ctx);
    assert.deepEqual([...srv.stored.get("sess-0000-aaaa-0001")!.values()].map((e) => (e.body as { text: string }).text), ["fresh"]);
  });

  it("the consent notice is not used up while nothing is mirrored", async () => {
    reset();
    writeSyncState(dir, { ...readSyncState(dir), noticeShown: false, optedIn: true, paused: false, disabled: false });
    const off = fakeServer({ enabled: false });
    const e1: Entry[] = [user(1, "hi")];
    const a = ctxFor(e1);
    const pi = setup(off);
    await begin(pi, a.ctx, e1);
    await pi.emit("turn_end", {}, a.ctx);
    assert.equal(a.notes.length, 0);
    assert.equal(readSyncState(dir).noticeShown, false, "server off: no notice, nothing consumed");
    // the owner turns the server side on later: the notice comes first, before the first upload
    const on = fakeServer();
    const e2: Entry[] = [user(1, "hi")];
    const b = ctxFor(e2);
    const pi2 = setup(on);
    await begin(pi2, b.ctx, e2);
    await pi2.emit("turn_end", {}, b.ctx);
    assert.equal(b.notes.length, 1);
    assert.equal(readSyncState(dir).noticeShown, true);
    assert.equal(on.log.filter((l) => l.method === "POST").length, 0, "the flush that shows the notice uploads nothing");
    e2.push(user(2, "again"));
    await pi2.emit("agent_end", {}, b.ctx);
    assert.ok(on.log.some((l) => l.method === "POST"), "the next flush uploads");
    // print mode shows nothing and uploads nothing
    reset();
    writeSyncState(dir, { ...readSyncState(dir), optedIn: true, noticeShown: false });
    const p = ctxFor([user(1, "hi")], { mode: "print" });
    await begin(setup(fakeServer()), p.ctx, [user(1, "hi")]);
    assert.equal(readSyncState(dir).noticeShown, false);
    writeSyncState(dir, { ...readSyncState(dir), optedIn: true, noticeShown: true });
  });

  it("stops mirroring at the first turn on another provider, and never resumes", async () => {
    reset();
    const srv = fakeServer();
    const pi = setup(srv);
    const entries: Entry[] = [user(1, "on eri"), asst(2, "eri answer")];
    const { ctx } = ctxFor(entries);
    await begin(pi, ctx, entries);
    await pi.emit("turn_end", {}, ctx);
    const own = asst(4, "PRIVATE-OWN-PROVIDER-ANSWER");
    (own.message as Record<string, unknown>).provider = "anthropic";
    entries.push(user(3, "PRIVATE-OWN-PROVIDER-PROMPT"), own);
    await pi.emit("turn_end", {}, ctx);
    const back = asst(6, "back on eri");
    (back.message as Record<string, unknown>).provider = "eri";
    entries.push(user(5, "later prompt"), back);
    await pi.emit("turn_end", {}, ctx);
    const dump = JSON.stringify([...srv.stored.get("sess-0000-aaaa-0001")!.values()]);
    assert.ok(!dump.includes("PRIVATE-OWN-PROVIDER") && !dump.includes("later prompt") && dump.includes("eri answer"));
  });

  it("does not wreck transcripts: the cwd, PWD and common words survive; real secrets do not", () => {
    const r = new Redactor({ cwd: proj, env: { HOME: home, PWD: proj, OLDPWD: home, XDG_SESSION_ID: "c12", API_TOKEN: "tok_abcdef123456" }, home }); // gitleaks:allow (a fake value)
    const out = r.text(`in ${proj}/src with production localhost postgres XDG c12 and tok_abcdef123456`);
    assert.ok(out.includes(`${proj}/src`) && out.includes("production localhost postgres") && out.includes("c12"));
    assert.ok(!out.includes("tok_abcdef123456"));
  });

  it("debounces: a burst of turn ends is one upload; the end of the run still flushes", async () => {
    reset();
    const srv = fakeServer();
    const pi = setup(srv, { minIntervalMs: 60_000 });
    const entries: Entry[] = [user(1, "a")];
    const { ctx } = ctxFor(entries);
    await begin(pi, ctx, entries);
    await pi.emit("turn_end", {}, ctx);
    entries.push(user(2, "b"));
    await pi.emit("turn_end", {}, ctx);
    await pi.emit("turn_end", {}, ctx);
    assert.equal(srv.log.filter((l) => l.method === "POST").length, 1);
    await pi.emit("agent_end", {}, ctx);
    assert.equal(srv.log.filter((l) => l.method === "POST").length, 2);
  });
});

describe("redactor and events", () => {
  it("withholds by path and command, tildes the home, drops thinking", () => {
    const r = new Redactor({ cwd: proj, env: { HOME: home }, home });
    assert.equal(r.withheldPath(".env"), "secret-file");
    assert.equal(r.withheldPath(".env.example"), null);
    assert.equal(r.withheldPath("build/out.js"), "ignored");
    assert.equal(r.withheldPath("src/a.secret"), "ignored");
    assert.equal(r.withheldPath("src/a.ts"), null);
    assert.equal(r.withheldPath(join(dir, "eri-credentials.json")), "secret-file");
    assert.equal(r.withheldCommand("cat .env | head"), "secret-file");
    assert.equal(r.withheldCommand("ls"), null);
    assert.equal(r.path(join(home, "x")), "~/x");
    const evs = toEvents([{ type: "message", id: "a", message: { role: "assistant", content: [{ type: "thinking", thinking: "PRIVATE-THOUGHT" }, { type: "text", text: "hi" }] } }], r);
    assert.ok(!JSON.stringify(evs).includes("PRIVATE-THOUGHT"));
  });

  it("caps an oversized event and keeps seq deterministic", () => {
    const r = new Redactor({ cwd: proj, env: {}, home });
    const big = "x".repeat(200_000);
    const e = toEvents([user(1, big), user(2, "b")], r);
    assert.equal(e.length, 2);
    assert.ok(JSON.stringify(e[0].body).length < 60_000 && (e[0].body as { truncated?: boolean }).truncated);
    assert.deepEqual(e.map((x) => x.seq), [0, 1]);
  });
});
