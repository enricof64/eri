// SPDX-License-Identifier: AGPL-3.0-only
/** `eri ask|task|note|agenda` (SPEC §483): same routes as the apps, work space by default, plain output, exit codes. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import type { Io } from "../src/login.ts";
import { shellCommand, type ShellArgs } from "../src/shell-cmd.ts";
import { readConfig, writeConfig, writeToken } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-shell-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
const TOKEN = "sbmcp_testdevicetoken0123456789"; // gitleaks:allow (fake)
const WS = "ws_01HZZZZZZZZZZZZZZZZZZZZZZZ";

interface Call {
  method: string;
  path: string;
  space: string | null;
  auth: string;
  body: unknown;
}

function world(routes: Record<string, (c: Call) => Response>) {
  const calls: Call[] = [];
  const f = (async (url: string, init: RequestInit = {}) => {
    const u = new URL(url);
    const h = init.headers as Record<string, string>;
    const c: Call = { method: init.method ?? "GET", path: u.pathname + u.search, space: h["x-brain-space"] ?? null, auth: h.authorization, body: init.body ? JSON.parse(String(init.body)) : null };
    calls.push(c);
    const r = routes[`${c.method} ${u.pathname}`];
    return r ? r(c) : new Response("{}", { status: 404 });
  }) as unknown as typeof fetch;
  return { f, calls };
}

function io(f: typeof fetch, opts: { stdin?: string; tty?: boolean; env?: NodeJS.ProcessEnv } = {}) {
  let out = "";
  let err = "";
  const stdin = new PassThrough() as unknown as NodeJS.ReadStream;
  (stdin as { isTTY?: boolean }).isTTY = !!opts.tty;
  if (opts.stdin !== undefined) (stdin as unknown as PassThrough).end(opts.stdin);
  else (stdin as unknown as PassThrough).end();
  const sink = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true), isTTY: !!opts.tty }) as unknown as NodeJS.WriteStream;
  const x: Io = { stdin, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env: opts.env ?? {}, fetch: f };
  return { x, out: () => out, err: () => err };
}

function agent(extra: Record<string, unknown> = {}) {
  const dir = mkdtempSync(join(tmp, "a-"));
  writeConfig(dir, { server: "https://eri.example.test", ...extra });
  writeToken(dir, TOKEN);
  return dir;
}
const j = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status });
const spaces = () => j({ spaces: [{ id: "personal:erin", kind: "personal" }, { id: WS, kind: "work", status: "active" }] });
const A = (o: Partial<ShellArgs> & Pick<ShellArgs, "command">): ShellArgs => ({ words: [], ...o });

describe("parsing", () => {
  it("reads the sub-command, the words and the flags", () => {
    const a = parseEriArgs(["task", "add", "buy", "milk", "--due", "2026-12-01", "--json", "--personal"]);
    assert.deepEqual([a.command, a.sub, a.words, a.due, a.json, a.personal], ["task", "add", ["buy", "milk"], "2026-12-01", true, true]);
    assert.equal(parseEriArgs(["task", "list", "--when", "today"]).when, "today");
    assert.ok(parseEriArgs(["task", "list", "--when", "never"]).error);
    assert.ok(parseEriArgs(["ask", "--nope"]).error);
    assert.deepEqual(parseEriArgs(["ask", "what", "now?"]).words, ["what", "now?"]);
    assert.equal(parseEriArgs(["note", "add", "x", "--title", "T"]).noteTitle, "T");
  });
});

describe("the work space by default, the personal one on request", () => {
  it("picks the only work space, sends it as X-Brain-Space, with the login's token", async () => {
    const w = world({ "GET /v1/app/spaces": spaces, "GET /v1/app/tasks": () => j({ tasks: [{ id: "abcdef123456", title: "Write spec", due_date: "2026-11-30" }] }) });
    const t = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "list" }), agent(), "en", t.x), 0);
    assert.match(t.out(), /^\[abcdef12\] Write spec \(2026-11-30\)\n$/);
    const c = w.calls.at(-1)!;
    assert.equal(c.space, WS);
    assert.equal(c.auth, `Bearer ${TOKEN}`);
  });

  it("--personal sends no space, and asks once: --yes the first time without a terminal", async () => {
    const w = world({ "GET /v1/app/tasks": () => j({ tasks: [] }) });
    const dir = agent();
    const a = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "list", personal: true }), dir, "en", a.x), 1);
    assert.match(a.err(), /--yes/);
    assert.equal(w.calls.length, 0, "nothing was asked of the server before the confirmation");
    const b = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "list", personal: true, yes: true }), dir, "en", b.x), 2, "empty list: exit 2");
    assert.equal(w.calls[0].space, null);
    assert.equal(readConfig(dir).personalConfirmed, true);
    const c = io(w.f);
    await shellCommand(A({ command: "task", sub: "list", personal: true }), dir, "en", c.x);
    assert.equal(w.calls.length, 2, "confirmed once: no more questions");
  });

  it("without a work space it says so and does not fall back to the personal one", async () => {
    const w = world({ "GET /v1/app/spaces": () => j({ spaces: [{ id: "personal:erin", kind: "personal" }] }) });
    const t = io(w.f);
    assert.equal(await shellCommand(A({ command: "agenda" }), agent(), "it", t.x), 1);
    assert.match(t.err(), /Nessuno spazio di lavoro/);
    assert.deepEqual(w.calls.map((c) => c.path), ["/v1/app/spaces"]);
    const many = world({ "GET /v1/app/spaces": () => j({ spaces: [{ id: "ws_A", kind: "work" }, { id: "ws_B", kind: "work" }] }) });
    const m = io(many.f);
    assert.equal(await shellCommand(A({ command: "agenda" }), agent(), "en", m.x), 1);
    assert.match(m.err(), /ws_A, ws_B/);
  });

  it("--space, ERI_SPACE and eri.json skip the lookup; a bad id is refused", async () => {
    const w = world({ "GET /v1/app/tasks": () => j({ tasks: [{ id: "a1", title: "t" }] }) });
    for (const [args, env, cfg] of [[{ space: "ws_X" }, {}, {}], [{}, { ERI_SPACE: "ws_Y" }, {}], [{}, {}, { space: "ws_Z" }]] as const) {
      const t = io(w.f, { env });
      assert.equal(await shellCommand(A({ command: "task", sub: "list", ...args }), agent(cfg), "en", t.x), 0);
    }
    assert.deepEqual(w.calls.map((c) => c.space), ["ws_X", "ws_Y", "ws_Z"]);
    const bad = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "list", space: "../x" }), agent(), "en", bad.x), 1);
  });
});

describe("eri ask", () => {
  it("prints the answer alone on stdout, with stdin appended as context", async () => {
    const w = world({ "GET /v1/app/spaces": spaces, "POST /v1/assist": () => j({ text: "42", session_id: "s", device_actions: [] }) });
    const t = io(w.f, { stdin: "some diff\n" });
    assert.equal(await shellCommand(A({ command: "ask", words: ["what", "is", "it?"] }), agent(), "en", t.x), 0);
    assert.equal(t.out(), "42\n");
    assert.equal(t.err(), "");
    assert.deepEqual(w.calls.at(-1)!.body, { text: "what is it?\n\nsome diff" });
  });

  it("--json is one document; a confirmation card is exit 5 and says so on stderr", async () => {
    const w = world({ "GET /v1/app/spaces": spaces, "POST /v1/assist": () => j({ text: "Send it?", confirm: { id: "c1" } }) });
    const t = io(w.f);
    assert.equal(await shellCommand(A({ command: "ask", words: ["send"], json: true }), agent(), "en", t.x), 5);
    assert.deepEqual(JSON.parse(t.out()), { text: "Send it?", space: WS, needs_app: true });
    assert.match(t.err(), /only be given in the app/);
  });

  it("an empty question is a usage error, an oversize one too", async () => {
    const w = world({});
    const t = io(w.f);
    assert.equal(await shellCommand(A({ command: "ask" }), agent(), "en", t.x), 1);
    const big = io(w.f, { stdin: "x".repeat(9000) });
    assert.equal(await shellCommand(A({ command: "ask", words: ["q"] }), agent(), "en", big.x), 1);
    assert.equal(w.calls.length, 0);
  });
});

describe("tasks, notes, agenda", () => {
  const routes = () => ({
    "GET /v1/app/spaces": spaces,
    "GET /v1/app/tasks": () => j({ tasks: [{ id: "aaaa1111", title: "Late", due_date: "2020-01-01" }, { id: "bbbb2222", title: "Someday" }, { id: "aaaa9999", title: "Other" }] }),
    "POST /v1/app/tasks": (c: Call) => j({ id: "cccc3333", title: (c.body as { title: string }).title }),
    "POST /v1/app/tasks/bbbb2222": () => j({ id: "bbbb2222", title: "Someday", done: true }),
    "GET /v1/notes": () => j({ notes: [{ id: 1, title: "Lease", content: "rent is 900" }, { id: 2, title: "Other", content: "zzz" }] }),
    "POST /v1/notes": (c: Call) => j({ id: 9, title: (c.body as { title: string }).title }),
    "GET /v1/app/calendar": () => j({ events: [{ summary: "Dentist", start: "2026-11-25T10:00:00", location: "Via Roma" }] }),
  });

  it("task add / list --when / done by a unique prefix", async () => {
    const w = world(routes());
    const dir = agent();
    let t = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "add", words: ["Buy", "milk"], due: "2026-12-01" }), dir, "en", t.x), 0);
    assert.deepEqual(w.calls.at(-1)!.body, { title: "Buy milk", due_date: "2026-12-01" });
    assert.match(t.out(), /^Added: \[cccc3333\] Buy milk/);
    t = io(w.f);
    await shellCommand(A({ command: "task", sub: "list", when: "overdue", json: true }), dir, "en", t.x);
    assert.deepEqual(JSON.parse(t.out()).tasks.map((x: { title: string }) => x.title), ["Late"]);
    t = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "done", words: ["bbbb"] }), dir, "en", t.x), 0);
    assert.deepEqual(w.calls.at(-1)!.body, { done: true });
    t = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "done", words: ["aaaa"] }), dir, "en", t.x), 1, "ambiguous prefix");
    t = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "done", words: ["zzzz"] }), dir, "en", t.x), 2);
    t = io(w.f);
    assert.equal(await shellCommand(A({ command: "task", sub: "add", words: ["x"], due: "tomorrow" }), dir, "en", t.x), 1);
  });

  it("note add (from stdin too) and search", async () => {
    const w = world(routes());
    const dir = agent();
    let t = io(w.f, { stdin: "from a pipe\nsecond line" });
    assert.equal(await shellCommand(A({ command: "note", sub: "add" }), dir, "en", t.x), 0);
    assert.deepEqual(w.calls.at(-1)!.body, { title: "from a pipe", content: "from a pipe\nsecond line" });
    t = io(w.f);
    assert.equal(await shellCommand(A({ command: "note", sub: "search", words: ["rent"] }), dir, "en", t.x), 0);
    assert.equal(t.out(), "Lease: rent is 900\n");
    t = io(w.f);
    assert.equal(await shellCommand(A({ command: "note", sub: "search", words: ["nothing"] }), dir, "en", t.x), 2);
  });

  it("agenda today / week", async () => {
    const w = world(routes());
    const t = io(w.f);
    assert.equal(await shellCommand(A({ command: "agenda", words: ["week"] }), agent(), "en", t.x), 0);
    assert.match(t.out(), /2026-11-25 10:00  Dentist @ Via Roma/);
    assert.match(w.calls.at(-1)!.path, /^\/v1\/app\/calendar\?from=\d{4}-\d{2}-\d{2}&to=\d{4}-\d{2}-\d{2}$/);
    const bad = io(w.f);
    assert.equal(await shellCommand(A({ command: "agenda", words: ["year"] }), agent(), "en", bad.x), 1);
  });
});

describe("failures and plain output", () => {
  it("not logged in is 4, a refused token is 4, a down server is 3, a missing task store is 2", async () => {
    const bare = mkdtempSync(join(tmp, "b-"));
    assert.equal(await shellCommand(A({ command: "agenda" }), bare, "it", io(world({}).f).x), 4);
    const refused = world({ "GET /v1/app/spaces": () => j({}, 401) });
    const r = io(refused.f);
    assert.equal(await shellCommand(A({ command: "agenda" }), agent(), "it", r.x), 4);
    assert.match(r.err(), /esegui di nuovo `eri login`/);
    const down = io((async () => { throw new TypeError("ECONNREFUSED"); }) as unknown as typeof fetch);
    assert.equal(await shellCommand(A({ command: "agenda", space: "ws_X" }), agent(), "en", down.x), 3);
    const nostore = world({ "GET /v1/app/tasks": () => j({ error: { code: "tasks.not_configured" } }, 503) });
    assert.equal(await shellCommand(A({ command: "task", sub: "list", space: "ws_X" }), agent(), "en", io(nostore.f).x), 2);
  });

  it("never prints colour or the token, with or without NO_COLOR", async () => {
    const w = world({ "GET /v1/app/tasks": () => j({ tasks: [{ id: "a1", title: "t" }] }) });
    for (const env of [{}, { NO_COLOR: "1" }]) {
      const t = io(w.f, { env });
      await shellCommand(A({ command: "task", sub: "list", space: "ws_X" }), agent(), "en", t.x);
      assert.ok(!/\x1b\[/.test(t.out() + t.err()) && !(t.out() + t.err()).includes(TOKEN));
    }
  });

  it("a hostile server cannot redirect the token elsewhere", async () => {
    const seen: (string | undefined)[] = [];
    const f = (async (_u: string, init: RequestInit) => {
      seen.push(init.redirect);
      return j({ tasks: [] });
    }) as unknown as typeof fetch;
    await shellCommand(A({ command: "task", sub: "list", space: "ws_X" }), agent(), "en", io(f).x);
    assert.deepEqual(seen, ["error"]);
  });
});
