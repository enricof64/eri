// SPDX-License-Identifier: AGPL-3.0-only
/** The session board in the terminal (SPEC §779): driver, restore, `todo` alias; a stub agent, no model. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { BOARD_ENTRY, installBoard, parseCommand, renderColumns, restoreBoard } from "../src/board/index.ts";
import * as B from "../src/board/model.ts";

type Tool = { name: string; execute: (id: string, p: unknown, s: unknown, u: unknown, ctx: unknown) => Promise<{ content: { text: string }[] }> };

function setup(env: Record<string, string> = { ERI_BOARD: "1" }, branch: unknown[] = []) {
  const handlers = new Map<string, ((e: unknown, c: unknown) => unknown)[]>();
  const tools = new Map<string, Tool>();
  const commands = new Map<string, (a: string, c: unknown) => Promise<void>>();
  const entries: { type: string; customType: string; data: B.Board }[] = [];
  const sent: string[] = [];
  const notes: string[] = [];
  const widgets: (string[] | undefined)[] = [];
  let aborts = 0;
  const pi = {
    on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
    registerTool: (t: Tool) => tools.set(t.name, t),
    registerCommand: (n: string, o: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, o.handler),
    appendEntry: (customType: string, data: B.Board) => entries.push({ type: "custom", customType, data }),
    sendUserMessage: (t: string) => sent.push(t),
  };
  const ctx = {
    mode: "tui", isIdle: () => true, abort: () => { aborts += 1; },
    sessionManager: { getBranch: () => branch },
    ui: { notify: (t: string) => notes.push(t), setWidget: (_k: string, v: string[] | undefined) => widgets.push(v) },
  };
  installBoard(pi as never, { lang: "en", env });
  const fire = async (n: string, e: unknown = {}) => { for (const h of handlers.get(n) ?? []) await h(e, ctx); };
  const cmd = (a: string) => (commands.get("board") as (a: string, c: unknown) => Promise<void>)(a, ctx);
  const call = async (name: string, p: unknown = {}) => (await (tools.get(name) as Tool).execute("id", p, null, null, ctx)).content[0].text;
  return { handlers, tools, commands, entries, sent, notes, widgets, fire, cmd, call, aborts: () => aborts, last: () => entries[entries.length - 1].data };
}

describe("session board in the terminal", () => {
  it("is off unless ERI_BOARD=1", () => {
    const s = setup({});
    assert.equal(s.tools.size, 0);
    assert.equal(s.commands.size, 0);
  });

  it("registers the tools; the model-written plan is a second switch", () => {
    assert.deepEqual([...setup().tools.keys()].sort(), ["board_block", "board_done", "board_note", "board_status"]);
    assert.ok(setup({ ERI_BOARD: "1", ERI_BOARD_MODEL_PLAN: "1" }).tools.has("board_plan"));
  });

  it("nothing runs until /board run, then one card at a time in the same conversation", async () => {
    const s = setup();
    await s.cmd("add Write the schema");
    await s.cmd("add Write the handler");
    assert.equal(s.sent.length, 0);                           // adding starts nothing
    await s.cmd("run");
    assert.equal(s.sent.length, 1);
    assert.match(s.sent[0], /#1 Write the schema/);
    assert.equal(await s.call("board_done", { summary: "schema done" }).then((t) => t.startsWith("Card reported")), true);
    await s.fire("agent_settled", { aborted: false });
    assert.equal(s.sent.length, 2);
    assert.match(s.sent[1], /#2 Write the handler/);
    assert.match(s.sent[1], /\[done\] - schema done/);        // the ledger travels with the card
    await s.call("board_done", { summary: "handler done" });
    await s.fire("agent_settled", { aborted: false });
    assert.equal(s.last().state, "done");
    assert.equal(s.sent.length, 2);
    assert.ok(s.entries.every((e) => e.customType === BOARD_ENTRY));
  });

  it("a card without a report is nudged once, then blocked", async () => {
    const s = setup();
    await s.cmd("add A");
    await s.cmd("run");
    await s.fire("agent_settled", { aborted: false });
    assert.match(s.sent[1], /without a report/);
    await s.fire("agent_settled", { aborted: false });
    const c = s.last().cards[0];
    assert.deepEqual(c.blocked, { reason: "failed", text: "no report" });
    assert.equal(s.last().state, "paused");
  });

  it("pause now interrupts and puts the card back", async () => {
    const s = setup();
    await s.cmd("add A");
    await s.cmd("run");
    await s.cmd("pause now");
    assert.equal(s.aborts(), 1);
    await s.fire("agent_settled", { aborted: true });
    assert.equal(s.last().cards[0].column, "todo");
    assert.equal(s.last().cards[0].attempts, 0);
  });

  it("a restored board comes back paused with the running card interrupted", async () => {
    const s1 = setup();
    await s1.cmd("add A");
    await s1.cmd("run");
    const saved = s1.last();                                   // the terminal closes here
    assert.equal(saved.state, "running");
    const s2 = setup({ ERI_BOARD: "1" }, s1.entries);
    await s2.fire("session_start", { reason: "resume" });
    const back = s2.last();
    assert.equal(back.state, "paused");
    assert.equal(back.cards[0].blocked?.reason, "interrupted");
    assert.equal(s2.sent.length, 0);                           // nothing resumes by itself
    assert.equal(restoreBoard(s1.entries)?.state, "running");
  });

  it("todo is an alias: the model's checklist shows up as cards", async () => {
    const s = setup();
    await s.fire("tool_execution_end", { toolName: "todo", isError: false, result: { details: { todos: [{ id: 1, text: "one", done: false }, { id: 2, text: "two", done: true }] } } });
    assert.deepEqual(s.last().cards.map((c) => [c.id, c.column]), [["t_1", "todo"], ["t_2", "done"]]);
    await s.fire("tool_execution_end", { toolName: "todo", isError: false, result: { details: { todos: [] } } });
    assert.equal(s.last().cards.length, 0);
  });

  it("the model's checklist never becomes a plan: mirrored cards are a view, not fed (model-plan switch off)", async () => {
    const s = setup();
    await s.cmd("add A");
    await s.cmd("run");
    assert.equal(s.sent.length, 1);
    await s.fire("tool_execution_end", { toolName: "todo", isError: false, result: { details: { todos: [1, 2, 3, 4].map((id) => ({ id, text: `step ${id}`, done: false })) } } });
    assert.equal(s.last().cards.length, 5);
    await s.call("board_done", { summary: "A done" });
    await s.fire("agent_settled", { aborted: false });
    assert.equal(s.sent.length, 1);                            // nothing else was fed
    assert.equal(s.last().cards.filter((c) => c.column === "done").length, 1);
  });

  it("commands name cards by number and never reach beyond the closed set", () => {
    const b = B.newBoard();
    B.applyOps(b, 0, [{ op: "add", title: "A" }, { op: "add", title: "B" }], 1, ["c1", "c2"]);
    assert.deepEqual(parseCommand(b, "move 2 before 1", "en").op, { op: "move", card: "c2", before: "c1" });
    assert.equal(parseCommand(b, "delegate 1 acme/big", "en").special, "delegate");     // a preview first, never a direct op
    assert.ok(parseCommand(b, "delegate 1", "en").error);
    assert.ok(parseCommand(b, "rm 1", "en").error);
    assert.ok(parseCommand(b, "skip 9", "en").error);
    assert.match(renderColumns(b, "en"), /To do \(2\)/);
  });
});
