/**
 * The Second Brain's tools in the terminal (SPEC §482), against a fake server and a fake Pi API.
 */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { BRAIN_TOOLS, brainToolDefs, callBrain, installBrain, probeBrain, type BrainOptions } from "../src/brain.ts";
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
    assert.deepEqual(BRAIN_TOOLS.filter((t) => t.write).map((t) => t.name), ["eri-brain_remember"]);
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
