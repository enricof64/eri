// SPDX-License-Identifier: AGPL-3.0-only
/** The status segment with the connection and the server's spend (SPEC §480). */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { fetchBudget, installBudget, statusText, type BudgetResult } from "../src/budget.ts";

const EP = { baseUrl: "https://eri.example.org/v1/code/llm/v1", token: "sbmcp_" + "x".repeat(20) }; // gitleaks:allow (fake)
const resp = (status: number, body: unknown = {}) => (async () => new Response(JSON.stringify(body), { status })) as unknown as typeof fetch;

describe("fetchBudget", () => {
  const ok = { summary: { currency: "usd", today: 0.42, month: 1.1, used: 3.1, limit: 5, label: "Anthropic" } };
  it("reads the server's summary and asks with the bearer, no redirects", async () => {
    let seen: { url: string; init: RequestInit } | null = null;
    const f = (async (url: string, init: RequestInit) => ((seen = { url, init }), new Response(JSON.stringify(ok)))) as unknown as typeof fetch;
    const r = await fetchBudget(EP, { fetch: f });
    assert.deepEqual(r, { reachable: true, summary: { currency: "USD", today: 0.42, month: 1.1, used: 3.1, limit: 5, label: "Anthropic" } });
    assert.equal(seen!.url, "https://eri.example.org/v1/code/llm/v1/budget");
    assert.equal(seen!.init.redirect, "error");
    assert.equal((seen!.init.headers as Record<string, string>).authorization, `Bearer ${EP.token}`);
  });
  it("no paid models, an older server, a hostile body: the connection only", async () => {
    for (const f of [resp(200, { paid: false, summary: null }), resp(404), resp(500), resp(200, { summary: { today: "1", month: 1, used: 1, limit: 1 } }), resp(200, "garbage")]) {
      assert.deepEqual(await fetchBudget(EP, { fetch: f }), { reachable: true, summary: null });
    }
  });
  it("unreachable and rejected are told apart", async () => {
    const down = (async () => {
      throw new Error("ECONNREFUSED");
    }) as unknown as typeof fetch;
    assert.deepEqual(await fetchBudget(EP, { fetch: down }), { reachable: false });
    const rejected = await fetchBudget(EP, { fetch: resp(401) });
    assert.ok("rejected" in rejected && rejected.reachable);
  });
});

describe("statusText", () => {
  const sum = (o: Partial<{ today: number; used: number; limit: number }> = {}): BudgetResult => ({
    reachable: true,
    summary: { currency: "USD", today: 0.4, month: 3.1, used: 3.1, limit: 5, ...o },
  });
  it("shows the connection, today, and the month against the cap", () => {
    assert.equal(statusText("eri.example.org", sum(), "it"), "● eri.example.org · oggi 0,40 · mese 3,10/5,00 USD");
    assert.equal(statusText("eri.example.org", sum(), "en"), "● eri.example.org · today 0.40 · month 3.10/5.00 USD");
  });
  it("marks a cap that is nearly or fully used", () => {
    assert.match(statusText("h", sum({ used: 4.2 }), "en"), /⚠$/);
    assert.match(statusText("h", sum({ used: 0, limit: 0 }), "en"), /⚠$/);
    assert.doesNotMatch(statusText("h", sum(), "en"), /⚠/);
  });
  it("without paid models only the connection; offline ○; a rejected login says so", () => {
    assert.equal(statusText("h", { reachable: true, summary: null }, "en"), "● h");
    assert.equal(statusText("h", { reachable: false }, "en"), "○ h");
    assert.equal(statusText("h", { reachable: true, rejected: true, summary: null }, "en"), "✗ h · eri login");
  });
});

describe("installBudget", () => {
  type H = (e: unknown, ctx: unknown) => unknown;
  const setup = (answers: Response[], now: { t: number }) => {
    const handlers = new Map<string, H[]>();
    const pi = { on: (n: string, h: H) => handlers.set(n, [...(handlers.get(n) ?? []), h]) };
    let calls = 0;
    const f = (async () => answers[Math.min(calls++, answers.length - 1)].clone()) as unknown as typeof fetch;
    installBudget(pi as never, { lang: "en", server: "https://eri.example.org", endpoint: EP, fetch: f, now: () => now.t });
    const status = new Map<string, string>();
    const ctx = (mode: string) => ({ mode, ui: { setStatus: (k: string, v: string) => status.set(k, v) } });
    const emit = async (n: string, mode = "tui") => {
      for (const h of handlers.get(n) ?? []) await h({}, ctx(mode));
      await new Promise((r) => setTimeout(r, 5));
    };
    return { emit, status, calls: () => calls };
  };
  const body = (used: number) => new Response(JSON.stringify({ summary: { currency: "USD", today: used, month: used, used, limit: 5 } }));

  it("shows at the start, refreshes after a run at most every 10 s, never outside the terminal", async () => {
    const now = { t: 1_000_000 };
    const s = setup([body(1), body(2), body(3)], now);
    await s.emit("session_start");
    assert.equal(s.status.get("eri-server"), "● eri.example.org · today 1.00 · month 1.00/5.00 USD");
    await s.emit("agent_end"); // 0 s later: no new call
    assert.equal(s.calls(), 1);
    now.t += 11_000;
    await s.emit("agent_end");
    assert.equal(s.calls(), 2);
    assert.match(s.status.get("eri-server")!, /today 2\.00/);
    await s.emit("session_start", "print");
    assert.equal(s.calls(), 2);
  });
});

describe("/doctor and eri doctor", () => {
  it("lists the API advisors and the server's spend; a used-up cap is a ✗ (exit 1)", async () => {
    const { doctor } = await import("../src/commands.ts");
    const routes: Record<string, unknown> = {
      "/models": { data: [{ id: "local" }, { id: "api", paid: true, roles: ["executor", "advisor"] }] },
      "/budget": { summary: { currency: "USD", today: 5, month: 5, used: 5, limit: 5 } },
    };
    const f = (async (url: string) => {
      const path = new URL(url).pathname.replace(/^.*\/v1\/code\/llm\/v1/, "");
      return path in routes ? new Response(JSON.stringify(routes[path])) : new Response("{}", { status: 404 });
    }) as unknown as typeof fetch;
    const lines = await doctor({ lang: "en", eriVersion: "1", eriPiVersion: "1", server: null, endpoint: EP, fetch: f });
    assert.ok(lines.some((l) => l === "· API advisors: api"));
    assert.ok(lines.some((l) => l.startsWith("✗ spend: today 5.00 · month 5.00/5.00 USD")));
  });
});
