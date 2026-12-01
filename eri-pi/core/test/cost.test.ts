// SPDX-License-Identifier: AGPL-3.0-only
/** The cost segment (SPEC §776): paid / local / unknown / server, never a made-up price. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { costKind, costLabel, isLocalUrl, messageCost } from "../src/cost.ts";

describe("costKind", () => {
  it("the server's models are the ledger's business", () => {
    assert.equal(costKind({ provider: "eri", cost: { input: 3, output: 15 } }), "server");
    assert.equal(costLabel("server", 1, "en"), null);
  });
  it("local: the provider `local` or any loopback/private endpoint", () => {
    assert.equal(costKind({ provider: "local" }), "local");
    assert.equal(costKind({ provider: "ollama", baseUrl: "http://localhost:11434/v1" }), "local");
    assert.equal(costKind({ provider: "mine", baseUrl: "http://192.168.1.20:8080/v1" }), "local");
    assert.equal(isLocalUrl("https://api.example.com/v1"), false);
    assert.equal(isLocalUrl("nonsense"), false);
  });
  it("an API model with a price is paid; with none it is unknown, never free", () => {
    assert.equal(costKind({ provider: "anthropic", baseUrl: "https://api.anthropic.com", cost: { input: 3, output: 15 } }), "paid");
    assert.equal(costKind({ provider: "mine", baseUrl: "https://gw.example.com/v1", cost: { input: 0, output: 0 } }), "unknown");
    assert.equal(costKind(undefined), null);
  });
});

describe("labels and the running total", () => {
  it("formats the session cost in both languages", () => {
    assert.equal(costLabel("paid", 0.0421, "en"), "≈ $0.0421 this session");
    assert.equal(costLabel("paid", 3.456, "it"), "≈ $3.46 in questa sessione");
    assert.equal(costLabel("local", 0, "it"), "locale · nessun costo");
    assert.equal(costLabel("unknown", 0, "en"), "price unknown");
    assert.equal(costLabel(null, 0, "en"), null);
  });
  it("sums only assistant answers with a finite positive cost", () => {
    assert.equal(messageCost({ role: "assistant", usage: { cost: { total: 0.01 } } }), 0.01);
    for (const m of [null, { role: "user" }, { role: "assistant" }, { role: "assistant", usage: { cost: { total: -1 } } }, { role: "assistant", usage: { cost: { total: "1" } } }, { role: "assistant", usage: { cost: { total: NaN } } }]) assert.equal(messageCost(m), 0);
  });
});

describe("/cost", () => {
  it("reports model, tokens and advisor consultations of the session, and says where a server model's spend is", async () => {
    const { installSessionCost } = await import("../src/cost.ts");
    const hs = new Map<string, Array<(e: any, c: any) => any>>();
    let cmd: any;
    installSessionCost({ on: (n: string, h: any) => hs.set(n, [...(hs.get(n) ?? []), h]), registerCommand: (_n: string, c: any) => (cmd = c) } as never, { lang: "en" });
    const notes: string[] = [];
    const ctx: any = { mode: "tui", model: { provider: "openrouter", id: "m1", cost: { input: 1, output: 2 } }, ui: { notify: (m: string) => notes.push(m), setStatus() {} } };
    const fire = (n: string, e: any) => (hs.get(n) ?? []).forEach((h) => h(e, ctx));
    fire("session_start", {});
    fire("message_end", { message: { role: "assistant", usage: { input: 100, output: 20, cost: { total: 0.01 } } } });
    fire("tool_result", { toolName: "advisor", isError: false });
    fire("tool_result", { toolName: "advisor", isError: true });
    await cmd.handler("", ctx);
    assert.match(notes[0], /m1: ≈ \$0\.0100 this session/);
    assert.match(notes[0], /Answers: 1 · tokens 100 in \/ 20 out/);
    assert.match(notes[0], /advisor consultations: 1/);
    ctx.model = { provider: "eri", id: "s" };
    fire("session_start", {});
    await cmd.handler("", ctx);
    assert.match(notes[1], /server's budget/);
  });
});
