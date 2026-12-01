// SPDX-License-Identifier: AGPL-3.0-only
/** The advisor's ERI side (SPEC §480): advisor.json seeding/repair, the one-time paid consent, the roles of a model list. */
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, it } from "node:test";
import { advisorDir, installAdvisorConsent, installAdvisorStub, planAdvisor, readAdvisorFile } from "../src/advisor.ts";
import { chatModel, isAdvisor, isExecutor, parseModelList, pickModel, providerConfig } from "../src/provider.ts";

let dir: string;
beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "eri-advisor-"));
});
afterEach(() => rmSync(dir, { recursive: true, force: true }));

const LIST = {
  data: [
    { id: "local", name: "Local", roles: ["executor"] },
    { id: "api", name: "Claude", paid: true, roles: ["executor", "advisor"], cost: { input: 3, output: 15, cacheRead: 0.3, cacheWrite: 3.75 } },
    { id: "only-advisor", paid: true, roles: ["advisor"] },
  ],
};

describe("the model list with roles and the server's price", () => {
  const models = parseModelList(LIST);
  it("parses roles, paid and cost; an old server's list has none", () => {
    assert.deepEqual(models.map((m) => [m.id, isExecutor(m), isAdvisor(m)]), [["local", true, false], ["api", true, true], ["only-advisor", false, true]]);
    assert.deepEqual(models[1].cost, { input: 3, output: 15, cacheRead: 0.3, cacheWrite: 3.75 });
    const old = parseModelList({ data: [{ id: "x" }] });
    assert.ok(isExecutor(old[0]) && !isAdvisor(old[0]) && old[0].cost === undefined);
  });
  it("drops a cost that is not numbers, and unknown roles", () => {
    const m = parseModelList({ data: [{ id: "a", cost: { input: "3", output: 1 }, roles: ["root", "advisor"] }] })[0];
    assert.equal(m.cost, undefined);
    assert.deepEqual(m.roles, ["advisor"]);
  });
  it("tags a paid model in the picker and uses the server's price, never a computed one", () => {
    assert.equal(chatModel(models[1]).name, "Claude · API");
    assert.deepEqual(chatModel(models[1]).cost, { input: 3, output: 15, cacheRead: 0.3, cacheWrite: 3.75 });
    assert.equal(chatModel(models[0]).name, "Local");
    assert.deepEqual(chatModel(models[0]).cost, { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 });
    const cfg = providerConfig({ baseUrl: "https://x/v1", token: "t".repeat(12) }, models);
    assert.equal(cfg.models.length, 3);
  });
  it("with the server's ledger in the status line, Pi's own $ total is kept at 0 (the ledger is the authority)", () => {
    const ep = { baseUrl: "https://x/v1", token: "t".repeat(12) };
    assert.deepEqual(chatModel(models[1], undefined, { hidePrice: true }).cost, { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 });
    assert.deepEqual(providerConfig(ep, models, undefined, { hidePrice: true }).models[1].cost, { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 });
    assert.equal(providerConfig(ep, models).models[1].cost.output, 15);
  });
  it("never starts a session on an advisor-only model", () => {
    assert.equal(pickModel(models, "only-advisor"), "local");
    assert.equal(pickModel([models[2]], null), null);
  });
});

describe("planAdvisor", () => {
  const env = { ...process.env };
  const models = parseModelList(LIST);
  it("with no API model from a server the advisor is still there, OFF, and nothing is written (SPEC §782)", () => {
    const p = planAdvisor(dir, [models[0]], env);
    assert.match(p.extension ?? "", /pi-advisor\/index\.ts$/);
    assert.deepEqual([p.model, p.enabled, p.models], [null, false, []]);
    assert.equal(readAdvisorFile(dir), null);
    assert.match(planAdvisor(dir, [], env).extension ?? "", /index\.ts$/, "no server at all: same");
  });
  it("a choice of the person's own API key is kept as it is, server or no server; without its key it is not", () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ enabled: true, provider: "anthropic", model: "some-model", reasoning: "low" }));
    const keyed = (p: string) => p === "anthropic";
    for (const m of [models, []]) {
      const p = planAdvisor(dir, m, env, { keyed });
      assert.deepEqual([p.model, p.enabled], ["some-model", true]);
      assert.match(p.extension ?? "", /index\.ts$/);
    }
    assert.deepEqual(readAdvisorFile(dir), { enabled: true, provider: "anthropic", model: "some-model", reasoning: "low" });
    // the key is gone: with a server it is repaired (as before); without one the file says «on» for nothing that works: the stub
    assert.equal(planAdvisor(dir, [], env, { keyed: () => false }).extension, null);
    assert.equal(planAdvisor(dir, models, env, { keyed: () => false }).model, "api");
  });
  it("an advisor.json that is OFF and unkeyed is left alone, the extension stays available", () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ enabled: false, provider: "anthropic", model: "x" }));
    const p = planAdvisor(dir, [], env, { keyed: () => false });
    assert.deepEqual([p.enabled, p.model], [false, null]);
    assert.ok(p.extension);
    assert.equal(readAdvisorFile(dir)?.provider, "anthropic");
  });
  it("a stale choice on the ERI server, with no server model left, gets the stub", () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ enabled: false, provider: "eri", model: "gone" }));
    assert.equal(planAdvisor(dir, [], env).extension, null);
  });
  it("finds the vendored pi-advisor and seeds advisor.json OFF on the first advisor model", () => {
    assert.ok(advisorDir(env), "vendored copy found");
    const p = planAdvisor(dir, models, env);
    assert.match(p.extension ?? "", /pi-advisor\/index\.ts$/);
    assert.deepEqual(p.models.map((m) => m.id), ["api", "only-advisor"]);
    assert.deepEqual(readAdvisorFile(dir), { enabled: false, provider: "eri", model: "api", maxUsesPerRun: 3 });
    assert.equal(p.enabled, false);
  });
  it("keeps the person's choice (and its other settings) while it is still offered", () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ enabled: true, provider: "eri", model: "only-advisor", reasoning: "low" }));
    const p = planAdvisor(dir, models, env);
    assert.equal(p.model, "only-advisor");
    assert.equal(p.enabled, true);
    assert.equal(readAdvisorFile(dir)?.reasoning, "low");
  });
  it("repairs a choice that is gone (another provider, a removed key): the first model, switched off", () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ enabled: true, provider: "anthropic", model: "claude-fable-5", reasoning: "low" }));
    const p = planAdvisor(dir, models, env);
    assert.deepEqual(readAdvisorFile(dir), { enabled: false, provider: "eri", model: "api", reasoning: "low", maxUsesPerRun: 3 });
    assert.equal(p.enabled, false);
  });
  it("an unreadable file is replaced; ERI_NO_ADVISOR=1 turns the whole thing off", () => {
    writeFileSync(join(dir, "advisor.json"), "{ not json");
    assert.equal(planAdvisor(dir, models, env).model, "api");
    assert.equal(planAdvisor(dir, models, { ...env, ERI_NO_ADVISOR: "1" }).extension, null);
  });
  it("the file is private", () => {
    planAdvisor(dir, models, env);
    const mode = statSync(join(dir, "advisor.json")).mode;
    assert.equal(mode & 0o077, 0);
  });
});

type H = (e: unknown, ctx: unknown) => unknown;
function fakePi() {
  const handlers = new Map<string, H[]>();
  const commands = new Map<string, { handler: (a: string, c: unknown) => Promise<void> }>();
  const bus = new Map<string, ((d: unknown) => void)[]>();
  return {
    emit: (n: string, d: unknown) => (bus.get(n) ?? []).forEach((h) => h(d)),
    api: {
      events: {
        on: (n: string, h: (d: unknown) => void) => bus.set(n, [...(bus.get(n) ?? []), h]),
        emit: (n: string, d: unknown) => (bus.get(n) ?? []).forEach((h) => h(d)),
      },
      on: (n: string, h: H) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
      registerCommand: (n: string, c: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, c),
    },
    commands,
    call: async (n: string, e: unknown, ctx: unknown) => {
      let out: unknown;
      for (const h of handlers.get(n) ?? []) out = (await h(e, ctx)) ?? out;
      return out;
    },
  };
}

describe("the paid consent", () => {
  const models = parseModelList(LIST);
  const ui = (confirms: boolean[], asked: string[]) => ({
    hasUI: true,
    mode: "tui",
    ui: { confirm: async (_t: string, m: string) => (asked.push(m), confirms.shift() ?? false) },
  });
  const call = (tool = "advisor") => ({ toolName: tool, input: {} });

  it("asks once per session, naming the model, and passes after a yes", async () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ model: "api" }));
    const pi = fakePi();
    installAdvisorConsent(pi.api as never, { lang: "en", models, dir });
    const asked: string[] = [];
    const ctx = ui([true], asked);
    assert.equal(await pi.call("tool_call", call(), ctx), undefined);
    assert.equal(await pi.call("tool_call", call(), ctx), undefined);
    assert.equal(asked.length, 1);
    assert.match(asked[0], /Claude/);
    assert.match(asked[0], /paid/);
    assert.match(asked[0], /off this computer/);
  });
  it("a no blocks the call and asks again next time; another session forgets a yes", async () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ model: "api" }));
    const pi = fakePi();
    installAdvisorConsent(pi.api as never, { lang: "it", models, dir });
    const asked: string[] = [];
    const ctx = ui([false, true, true], asked);
    const r = (await pi.call("tool_call", call(), ctx)) as { block?: boolean; reason?: string };
    assert.equal(r.block, true);
    assert.match(r.reason ?? "", /Consulto non autorizzato/);
    assert.equal(await pi.call("tool_call", call(), ctx), undefined); // yes
    await pi.call("session_start", {}, ctx);
    assert.equal(await pi.call("tool_call", call(), ctx), undefined); // asks again
    assert.equal(asked.length, 3);
  });
  it("the crash offer of pi-advisor is the same question: it carries the cost wording and its yes is the consent (one question, not two)", async () => {
    writeFileSync(join(dir, "advisor.json"), JSON.stringify({ model: "api" }));
    const pi = fakePi();
    installAdvisorConsent(pi.api as never, { lang: "en", models, dir });
    const offer = { title: "Executor is struggling", message: "orig", reason: "3 failing commands", model: "api" };
    pi.emit("advisor:crash-offer", offer);
    assert.equal(offer.title, "Paid advisor");
    assert.match(offer.message, /3 failing commands/);
    assert.match(offer.message, /paid/);
    assert.match(offer.message, /off this computer/);
    assert.match(offer.message, /\$3\/\$15 per million/);
    pi.emit("advisor:crash-accepted", {});
    const asked: string[] = [];
    assert.equal(await pi.call("tool_call", call(), ui([], asked)), undefined);
    assert.equal(asked.length, 0); // no second dialog
    await pi.call("session_start", {}, ui([], asked));
    assert.equal(await pi.call("tool_call", call(), ui([true], asked)), undefined);
    assert.equal(asked.length, 1); // a new session asks again
    assert.match(asked[0], /\$3\/\$15/);
  });
  it("other tools are untouched; without a terminal advisor.json is the consent", async () => {
    const pi = fakePi();
    installAdvisorConsent(pi.api as never, { lang: "en", models, dir });
    assert.equal(await pi.call("tool_call", call("bash"), ui([], [])), undefined);
    assert.equal(await pi.call("tool_call", call(), { hasUI: false, mode: "print", ui: {} }), undefined);
  });
  it("without an API model /advisor says why", async () => {
    const pi = fakePi();
    installAdvisorStub(pi.api as never, "en");
    const notes: string[] = [];
    await pi.commands.get("advisor")!.handler("", { ui: { notify: (m: string) => notes.push(m) } });
    assert.match(notes[0], /API model/);
  });
});

it("advisor.json is what pi-advisor reads: provider eri, a model of the list", () => {
  const dir2 = mkdtempSync(join(tmpdir(), "eri-advisor-"));
  try {
    planAdvisor(dir2, parseModelList(LIST), process.env);
    const f = JSON.parse(readFileSync(join(dir2, "advisor.json"), "utf8"));
    assert.equal(f.provider, "eri");
  } finally {
    rmSync(dir2, { recursive: true, force: true });
  }
});
