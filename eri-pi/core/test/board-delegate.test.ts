// SPDX-License-Identifier: AGPL-3.0-only
/** Delegation from the terminal (SPEC §779.6): preview first, the card runs on its model for its turn, then back. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { boardBridge } from "../src/board/bridge.ts";
import { delegateModels, installBoard } from "../src/board/index.ts";
import type * as B from "../src/board/model.ts";

const MODELS = [
  { provider: "eri", id: "main-m", baseUrl: "https://eri.example.com/v1" },
  { provider: "local", id: "tiny", baseUrl: "http://192.168.1.5:8080/v1" },
  { provider: "acme", id: "big", baseUrl: "https://api.example.com/v1", cost: { input: 3, output: 15 } },
];

function setup(isPrivate = false) {
  const handlers = new Map<string, ((e: unknown, c: unknown) => unknown)[]>();
  const commands = new Map<string, (a: string, c: unknown) => Promise<void>>();
  const sent: string[] = [];
  const notes: string[] = [];
  const entries: { data: B.Board }[] = [];
  const used: string[] = [];
  let current = MODELS[0];
  const pi = {
    on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
    registerTool() {},
    registerCommand: (n: string, o: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, o.handler),
    appendEntry: (_t: string, data: B.Board) => entries.push({ data }),
    sendUserMessage: (t: string) => sent.push(t),
    setModel: async (m: (typeof MODELS)[number]) => { current = m; used.push(`${m.provider}/${m.id}`); return true; },
  };
  const ctx = {
    mode: "print", isIdle: () => true, abort() {}, sessionManager: { getBranch: () => [] }, ui: { notify: (t: string) => notes.push(t), setWidget() {} },
    get model() { return current; },
    modelRegistry: { getAvailable: () => MODELS, find: (p: string, id: string) => MODELS.find((m) => m.provider === p && m.id === id) },
  };
  installBoard(pi as never, { lang: "en", env: { ERI_BOARD: "1" }, isPrivate: () => isPrivate });
  const cmd = (a: string) => (commands.get("board") as (a: string, c: unknown) => Promise<void>)(a, ctx);
  const fire = async (n: string, e: unknown = {}) => { for (const h of handlers.get(n) ?? []) await h(e, ctx); };
  return { cmd, fire, sent, notes, used, entries, ctx, last: () => entries[entries.length - 1].data, current: () => current };
}

describe("delegation from the terminal", () => {
  it("classifies the models: local stays, the ERI server's is shared, a priced or unknown endpoint leaves the machine", () => {
    const m = delegateModels(MODELS);
    assert.deepEqual([m["eri/main-m"].cloud, m["local/tiny"].cloud, m["acme/big"].cloud], [false, false, true]);
  });

  it("shows the preview with the price first, sends only with «confirm», runs on the model, then puts the old one back", async () => {
    const s = setup();
    await s.cmd("add Write the docs");
    await s.cmd("delegate 1 acme/big");
    assert.match(s.notes.at(-1) as string, /Leaves this machine/);
    assert.match(s.notes.at(-1) as string, /Estimated cost: about \$0\.06/);          // 3 tokens in + 4000 out at 15 $/M
    assert.equal(s.last().cards[0].executor.kind, "session");                       // nothing changed yet
    await s.cmd("delegate 1 acme/big confirm");
    assert.deepEqual(s.last().cards[0].executor, { kind: "model", model: "acme/big", where: "api" });
    assert.equal(s.last().delegations.acme, true);                                   // remembered for the provider
    await s.cmd("run");
    await new Promise((r) => setImmediate(r));                                       // the model is set, then the card goes
    assert.deepEqual(s.used, ["acme/big"]);
    assert.equal(s.current().id, "big");
    assert.equal(s.sent.length, 1);
    await s.fire("agent_settled", { aborted: false });
    await s.fire("agent_settled", { aborted: false });                               // no report: nudged once, then blocked
    assert.deepEqual(s.used, ["acme/big", "eri/main-m"]);
    assert.equal(s.current().id, "main-m");
  });

  it("never sends a card to a cloud model from a session that read private data", async () => {
    const s = setup(true);
    await s.cmd("add A");
    await s.cmd("delegate 1 acme/big confirm");
    assert.match(s.notes.at(-1) as string, /board\.private/);
    assert.equal(s.last()?.cards[0]?.executor.kind ?? "session", "session");
  });

  it("`parallel` marks a read-only card; a clean packet needs the board's children, which the terminal has not", async () => {
    const s = setup();
    await s.cmd("add Read the logs");
    await s.cmd("parallel 1");
    assert.equal(s.last().cards[0].parallel_ok, true);
    assert.match(s.notes.at(-1) as string, /∥#1/);
    await s.cmd("parallel 1 off");
    assert.equal(s.last().cards[0].parallel_ok, false);
    await s.cmd("delegate 1 acme/big clean");
    assert.match(s.notes.at(-1) as string, /board\.unavailable/);
    assert.equal(s.last().cards[0].executor.kind, "session");                       // nothing was sent, nothing changed
  });

  it("the phone cannot delegate: the terminal's preview is the only place the person sees what leaves", async () => {
    const s = setup();
    await s.cmd("add A");
    const rev = s.last().rev;
    assert.equal(boardBridge.apply?.(rev, [{ op: "delegate", card: s.last().cards[0].id, to: "acme/big", confirm: true }], s.ctx as never), "board.bad_op");
  });
});
