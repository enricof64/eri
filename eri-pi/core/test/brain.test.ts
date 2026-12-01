// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The Second Brain's tools in the terminal (SPEC §482), against a fake server and a fake Pi API.
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { BRAIN_TOOLS, WORK_TOOLS, brainToolDefs, callBrain, installBrain, probeBrain, type BrainOptions } from "../src/brain.ts";
import { Policy } from "../src/policy.ts";

const TOKEN = ["sbmcp", "canary", "x".repeat(20)].join("_"); // built at run time: not a literal credential
const MANIFEST = { enabled: true, read_only: true, tools: BRAIN_TOOLS.map((t) => ({ name: t.route })) };

function server(handler: (url: URL, init: RequestInit) => Response) {
  const calls: { url: URL; init: RequestInit }[] = [];
  const f = (async (url: string | URL, init?: RequestInit) => {
    const u = new URL(String(url));
    calls.push({ url: u, init: init ?? {} });
    return handler(u, init ?? {});
  }) as typeof fetch;
  return { f, calls };
}

const okServer = () =>
  server((u) =>
    u.pathname === "/v1/code/cli/brain"
      ? Response.json(MANIFEST)
      : Response.json({ count: 1, results: [], text: `<data source="ERI Brain">\n[memory] likes tea\n</data>`, untrusted: true }),
  );

const opts = (f: typeof fetch): BrainOptions => ({ server: "https://assist.example.test/", token: TOKEN, lang: "en", fetch: f });

function fakePi() {
  const handlers = new Map<string, ((e: unknown, c: unknown) => Promise<void>)[]>();
  const tools: { name: string; execute: (id: string, p: unknown) => Promise<{ content: { text: string }[] }> }[] = [];
  const api = {
    on: (n: string, h: (e: unknown, c: unknown) => Promise<void>) => void handlers.set(n, [...(handlers.get(n) ?? []), h]),
    registerTool: (t: (typeof tools)[number]) => void tools.push(t),
  };
  return {
    api,
    tools,
    start: async (cwd = "/home/x/proj") => { for (const h of handlers.get("session_start") ?? []) await h({}, { cwd }); },
    beforeStart: async (systemPrompt: string) => {
      let out: unknown;
      for (const h of handlers.get("before_agent_start") ?? []) out = await (h as unknown as (e: unknown) => Promise<unknown>)({ systemPrompt });
      return out;
    },
  };
}

describe("the Brain window in the terminal", () => {
  it("registers exactly the tools the server offers, after the session starts", async () => {
    const { f } = okServer();
    const pi = fakePi();
    installBrain(pi.api as never, opts(f));
    assert.equal(pi.tools.length, 0, "nothing is asked of the server before the session starts");
    await pi.start();
    assert.deepEqual(pi.tools.map((t) => t.name), BRAIN_TOOLS.map((t) => t.name));
    const sub = brainToolDefs(opts(f), new Set(["ask_brain"]));
    assert.deepEqual(sub.map((t) => t.name), ["eri-brain_ask_brain"]);
  });

  it("registers nothing when the server has it off, is older, or unreachable", async () => {
    for (const handler of [() => new Response("{}", { status: 404 }), () => new Response("", { status: 403 }), () => { throw new TypeError("down"); }]) {
      const pi = fakePi();
      installBrain(pi.api as never, opts(server(handler).f));
      await pi.start();
      assert.equal(pi.tools.length, 0);
    }
    const pi = fakePi();
    installBrain(pi.api as never, { server: null, token: null, lang: "en" });
    await pi.start();
    assert.equal(pi.tools.length, 0);
    assert.equal(await probeBrain({ server: "https://x.example.test", token: null, lang: "en" }), null);
  });

  it("calls the window with the bearer only in the header, the declared params only, redirects refused", async () => {
    const { f, calls } = okServer();
    const pi = fakePi();
    installBrain(pi.api as never, opts(f));
    await pi.start();
    const out = await pi.tools[0].execute("1", { query: "tea?", limit: 3, user_id: "bob", scope: "family" });
    assert.match(out.content[0].text, /likes tea/);
    const c = calls.at(-1)!;
    assert.equal(c.url.href, "https://assist.example.test/v1/code/cli/brain/ask");
    assert.deepEqual(JSON.parse(String(c.init.body)), { query: "tea?", limit: 3 }, "an undeclared field (a person, a scope) is never sent");
    assert.equal((c.init.headers as Record<string, string>).authorization, `Bearer ${TOKEN}`);
    assert.equal(c.init.redirect, "error");
    assert.ok(!c.url.href.includes(TOKEN) && !String(c.init.body).includes(TOKEN));
    await pi.tools[2].execute("2", { project: "acme", limit: 2, user_id: "bob" });
    const g = calls.at(-1)!;
    assert.equal(g.init.method, "GET");
    assert.equal(g.url.search, "?project=acme&limit=2");
  });

  it("turns every failure into a short message, never the token, never an exception", async () => {
    const cases: [() => Response, RegExp][] = [
      [() => new Response("", { status: 429 }), /wait a minute/],
      [() => new Response("", { status: 404 }), /not available/],
      [() => new Response("", { status: 502 }), /unreachable \(HTTP 502\)/],
      [() => { throw new TypeError(`fetch failed ${TOKEN}`); }, /unreachable/],
    ];
    for (const [h, rx] of cases) {
      const r = await callBrain(opts(server(h).f), BRAIN_TOOLS[0], { query: "x" });
      assert.match(r.text, rx);
      assert.ok(!r.ok && !r.text.includes(TOKEN));
    }
    const empty = await callBrain(opts(server(() => Response.json({ count: 0, text: "" })).f), BRAIN_TOOLS[0], { query: "x" });
    assert.equal(empty.text, "No results.");
  });

  it("reads are allowed and count as private reads; remember always asks (exfiltration guard + write approval)", () => {
    const p = new Policy({ workspace: "/w", writableExtra: [], agentDir: "/a", fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    for (const t of BRAIN_TOOLS) {
      assert.ok(p.readsPrivate(t.name, {}), t.name);
      assert.equal(p.decide(t.name, { query: "x" }).action, t.write ? "ask" : "allow", t.name);
    }
    assert.deepEqual(BRAIN_TOOLS.filter((t) => t.write).map((t) => t.name), ["eri-coding_remember_project", "eri-brain_remember"]);
    assert.equal(p.decide("web_fetch", { url: "https://example.test" }, true).action, "ask");
  });

  it("every route is the window's; only `remember` writes", () => {
    for (const t of BRAIN_TOOLS) {
      assert.match(t.path, /^\/v1\/code\/cli\/brain(\/|$)/);
      if (!t.write) assert.ok(t.method === "GET" || /_ask_brain$|_search_memories$/.test(t.name), t.name);
    }
  });

  it("asks for the personal tools only when the profile switched them on", async () => {
    const seen: Record<string, string>[] = [];
    const f = (async (_u: string, init?: RequestInit) => {
      seen.push(init?.headers as Record<string, string>);
      return Response.json(MANIFEST);
    }) as unknown as typeof fetch;
    await probeBrain({ ...opts(f), personal: false });
    await probeBrain({ ...opts(f), personal: true });
    assert.equal(seen[0]["x-eri-personal"], undefined, "work by default: no personal header");
    assert.equal(seen[1]["x-eri-personal"], "1");
  });

  it("remember sends the fact with the approved call only and says it was saved", async () => {
    const { f, calls } = server((u) => (u.pathname.endsWith("/remember") ? Response.json({ saved: true }) : Response.json(MANIFEST)));
    const pi = fakePi();
    installBrain(pi.api as never, { ...opts(f), personal: true, recall: false });
    await pi.start();
    const t = pi.tools.find((x) => x.name === "eri-brain_remember")!;
    const out = await t.execute("1", { fact: "Erin likes tea", category: "personal", user_id: "bob" });
    assert.match(out.content[0].text, /Saved/);
    assert.deepEqual(JSON.parse(String(calls.at(-1)!.init.body)), { fact: "Erin likes tea", category: "personal" });
  });

  it("remember about a project works without the personal switch, sends the project and only the declared fields", async () => {
    const { f, calls } = server((u) => (u.pathname.endsWith("/remember") ? Response.json({ saved: true, project: "acme" }) : Response.json(MANIFEST)));
    const pi = fakePi();
    installBrain(pi.api as never, { ...opts(f), recall: false });          // personal off
    await pi.start();
    const t = pi.tools.find((x) => x.name === "eri-coding_remember_project")!;
    const out = await t.execute("1", { fact: "ACME builds with pnpm", project: "acme", user_id: "bob", category: "health" });
    assert.match(out.content[0].text, /Saved/);
    const c = calls.at(-1)!;
    assert.deepEqual(JSON.parse(String(c.init.body)), { fact: "ACME builds with pnpm", project: "acme" });
    assert.equal((c.init.headers as Record<string, string>)["x-eri-personal"], undefined, "a project fact is work: no personal header");
    const p = new Policy({ workspace: "/w", writableExtra: [], agentDir: "/a", fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    for (const mode of [true, false]) assert.equal(new Policy({ workspace: "/w", writableExtra: [], agentDir: "/a", fullAccess: mode, writeOutside: "ask", denyAsAsk: true }).decide(t.name, {}).action, mode ? "ask" : "ask");
    assert.equal(p.decide(t.name, {}).action, "ask");
  });

  it("offline or logged out: no error, no tools, no recall, a quick start", async () => {
    let n = 0;
    const down = (async () => {
      n++;
      throw new TypeError("ECONNREFUSED");
    }) as unknown as typeof fetch;
    const pi = fakePi();
    installBrain(pi.api as never, opts(down));
    await pi.start();
    assert.equal(pi.tools.length, 0);
    assert.equal(n, 2, "one attempt each for the probe and the recall, no retry");
    const sys = await pi.beforeStart("BASE");
    assert.equal(sys, undefined, "the prompt is untouched");
  });

  it("the recall is short, project-centred, wrapped as data, and marks the session private", async () => {
    const state = { recalled: false };
    const { f, calls } = server((u) =>
      u.pathname.endsWith("/recall") ? Response.json({ text: "<data>[session] used pnpm</data>" }) : Response.json(MANIFEST),
    );
    const pi = fakePi();
    installBrain(pi.api as never, { ...opts(f), state, ticket: "ERI-42" });
    await pi.start("/home/x/acme");
    const r = calls.find((c) => c.url.pathname.endsWith("/recall"))!;
    assert.equal(r.url.search, "?project=acme&ticket=ERI-42");
    const sys = (await pi.beforeStart("BASE")) as { systemPrompt: string };
    assert.match(sys.systemPrompt, /^BASE\n\n## Earlier work on this project.*\n<data>\[session\] used pnpm<\/data>/s);
    assert.match(sys.systemPrompt, /working on ticket ERI-42/);
    assert.equal(state.recalled, true);
  });
});

describe("tickets and the work context in the terminal (SPEC §497)", () => {
  const WS = "ws_01JABCDEFGHJKMNPQRSTVWXYZ0";
  const WORK_MANIFEST = { enabled: true, read_only: false, tools: WORK_TOOLS.map((t) => ({ name: t.route })) };
  const workServer = (manifest: unknown = WORK_MANIFEST) =>
    server((u, init) => {
      if (u.pathname === "/v1/code/cli/work") return Response.json(manifest);
      if (u.pathname === "/v1/code/cli/brain") return Response.json(MANIFEST);
      if (u.pathname.endsWith("/recall")) return Response.json({ text: u.pathname.includes("/work/") ? `<data>[ticket] ACME-1 login</data>` : "" });
      if ((init.method ?? "GET") === "POST") return Response.json({ state: "done", text: "claim ACME-1: done." });
      return Response.json({ count: 1, text: `<data>ACME-1 Login lento</data>`, untrusted: true });
    });

  it("without a space: no work tool and not one extra request", async () => {
    const { f, calls } = workServer();
    const pi = fakePi();
    installBrain(pi.api as never, opts(f));
    await pi.start();
    assert.ok(!pi.tools.some((t) => t.name.startsWith("eri-coding_get_") || t.name.includes("ticket")));
    assert.ok(calls.every((c) => !c.url.pathname.includes("/work")));
    assert.equal(calls.length, 2);
  });

  it("with a space the work window is asked in parallel and its tools are registered; the header only on work routes", async () => {
    const { f, calls } = workServer();
    const pi = fakePi();
    installBrain(pi.api as never, { ...opts(f), space: WS, ticket: "ACME-1" });
    await pi.start("/home/x/acme");
    const names = pi.tools.map((t) => t.name);
    for (const t of WORK_TOOLS) assert.ok(names.includes(t.name), t.name);
    for (const c of calls) {
      const h = c.init.headers as Record<string, string>;
      assert.equal(h["x-brain-space"], c.url.pathname.includes("/cli/work") ? WS : undefined, c.url.pathname);
    }
    const w = calls.find((c) => c.url.pathname === "/v1/code/cli/work/recall")!;
    assert.equal(w.url.search, "?project=acme&ticket=ACME-1");
    const sys = (await pi.beforeStart("BASE")) as { systemPrompt: string };
    assert.match(sys.systemPrompt, /## Work context in the chosen work space.*\n<data>\[ticket\] ACME-1 login<\/data>/s);
  });

  it("registers only what the work window offers: read-only server = no write tools", async () => {
    const ro = { enabled: true, read_only: true, tools: WORK_TOOLS.filter((t) => !t.write).map((t) => ({ name: t.route })) };
    const pi = fakePi();
    installBrain(pi.api as never, { ...opts(workServer(ro).f), space: WS });
    await pi.start();
    const names = pi.tools.map((t) => t.name);
    assert.ok(names.includes("eri-coding_get_ticket") && !names.includes("eri-coding_claim_ticket") && !names.includes("eri-coding_comment_ticket"));
  });

  it("a server that does not know the work window (older, off, offline) adds nothing and says nothing", async () => {
    for (const handler of [
      (u: URL) => (u.pathname === "/v1/code/cli/brain" ? Response.json(MANIFEST) : new Response("{}", { status: 404 })),
      (u: URL) => (u.pathname === "/v1/code/cli/brain" ? Response.json(MANIFEST) : new Response("", { status: 403 })),
      (u: URL) => { if (u.pathname.includes("/work")) throw new TypeError("down"); return Response.json(MANIFEST); },
    ]) {
      const pi = fakePi();
      installBrain(pi.api as never, { ...opts(server(handler).f), space: WS, recall: false });
      await pi.start();
      assert.ok(!pi.tools.some((t) => t.name.includes("ticket")));
      assert.ok(pi.tools.length > 0, "the personal-window tools of §482 are unaffected");
    }
  });

  it("the ticket goes in the path (validated), the body carries the rest, nothing else is sent", async () => {
    const { f, calls } = workServer();
    const pi = fakePi();
    installBrain(pi.api as never, { ...opts(f), space: WS, recall: false });
    await pi.start();
    const t = (n: string) => pi.tools.find((x) => x.name === n)!;
    await t("eri-coding_get_ticket").execute("1", { ref: "ACME-1", user_id: "bob", space: "other" });
    assert.equal(calls.at(-1)!.url.pathname, "/v1/code/cli/work/tickets/ACME-1");
    assert.equal(calls.at(-1)!.url.search, "");
    await t("eri-coding_comment_ticket").execute("2", { ref: "ACME-1", body: "on it", as_user: "bob" });
    const c = calls.at(-1)!;
    assert.equal(c.url.pathname, "/v1/code/cli/work/tickets/ACME-1/comments");
    assert.deepEqual(JSON.parse(String(c.init.body)), { body: "on it" });
    assert.equal((c.init.headers as Record<string, string>)["x-brain-space"], WS);
    const n = calls.length;
    const bad = await t("eri-coding_get_ticket").execute("3", { ref: "../../v1/app/spaces" });
    assert.equal(calls.length, n, "a malformed ref never reaches the network");
    assert.match(bad.content[0].text, /Not found/);
  });

  it("work errors are short: not a member / not found, policy denial, pending approval", async () => {
    const mk = (status: number, body: unknown = {}) => callBrain({ ...opts(server(() => Response.json(body, { status })).f), space: WS }, WORK_TOOLS[2], { ref: "ACME-1" });
    assert.match((await mk(404)).text, /Not found, or not available/);
    assert.match((await mk(403)).text, /does not allow/);
    const pend = await callBrain({ ...opts(server(() => Response.json({ state: "approval_pending", text: "" })).f), space: WS }, WORK_TOOLS[3], { ref: "ACME-1" });
    assert.match(pend.text, /approval on their phone/);
    const none = await callBrain({ ...opts(okServer().f) }, WORK_TOOLS[2], { ref: "ACME-1" });
    assert.ok(!none.ok, "no space, no call");
  });

  it("reads are allowed, writes always ask; every work route is the work window's", () => {
    const p = new Policy({ workspace: "/w", writableExtra: [], agentDir: "/a", fullAccess: true, writeOutside: "ask", denyAsAsk: true });
    for (const t of WORK_TOOLS) {
      assert.equal(p.decide(t.name, {}).action, t.write ? "ask" : "allow", t.name);
      assert.ok(p.readsPrivate(t.name, {}), t.name);
      assert.match(t.path, /^\/v1\/code\/cli\/work(\/|$)/);
      assert.ok(t.work);
      if (!t.write) assert.equal(t.method, "GET");
    }
    assert.deepEqual(WORK_TOOLS.filter((t) => t.write).map((t) => t.route), ["claim_ticket", "transition_ticket", "comment_ticket"]);
  });
});
