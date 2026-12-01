// SPDX-License-Identifier: AGPL-3.0-only
/** The session board over the remote channel and the mirror (SPEC §779.4): closed ops, redaction, the bridge. */
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { boardBridge } from "../src/board/bridge.ts";
import { installBoard } from "../src/board/index.ts";
import * as B from "../src/board/model.ts";
import { cleanBoardOps, cleanMessage } from "../src/remote/remote.ts";
import { Redactor } from "../src/sync/redact.ts";
import { boardBody, toEvents } from "../src/sync/events.ts";

const RID = "r_" + "0123456789abcdef0123";

describe("board messages from the phone", () => {
  it("are closed: only the op set's keys survive, no command, path or tool", () => {
    const ops = cleanBoardOps([{ op: "edit", card: "c1", prompt: "x", command: "rm -rf /", path: "/etc/passwd", tool: "bash" }]);
    assert.deepEqual(ops, [{ op: "edit", card: "c1", prompt: "x" }]);
    assert.equal(cleanBoardOps([]), null);
    assert.equal(cleanBoardOps(Array.from({ length: 21 }, () => ({ op: "run" }))), null);
    assert.equal(cleanBoardOps([{ title: "no op" }]), null);
  });
  it("cleanMessage takes a board message with a revision and refuses one without", () => {
    const m = cleanMessage({ id: RID, session: "s", kind: "board", rev: 3, ops: [{ op: "run" }] });
    assert.deepEqual([m?.kind, m?.rev, m?.ops], ["board", 3, [{ op: "run" }]]);
    assert.equal(cleanMessage({ id: RID, session: "s", kind: "board", ops: [{ op: "run" }] }), null);
    assert.equal(cleanMessage({ id: RID, session: "s", kind: "board", rev: -1, ops: [{ op: "run" }] }), null);
  });
});

describe("the bridge feeds the terminal's board", () => {
  function setup() {
    const handlers = new Map<string, ((e: unknown, c: unknown) => unknown)[]>();
    const sent: string[] = [];
    const entries: { data: B.Board }[] = [];
    const pi = {
      on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, [...(handlers.get(n) ?? []), h]),
      registerTool() {}, registerCommand() {}, sendUserMessage: (t: string) => sent.push(t),
      appendEntry: (_t: string, data: B.Board) => entries.push({ data }),
    };
    const ctx = { mode: "print", isIdle: () => true, abort() {}, sessionManager: { getBranch: () => [] }, ui: { notify() {}, setWidget() {} } };
    installBoard(pi as never, { lang: "en", env: { ERI_BOARD: "1" } });
    return { sent, entries, ctx };
  }
  it("the phone adds cards, then starts the board; a stale revision is refused", () => {
    const s = setup();
    assert.equal(boardBridge.apply?.(0, [{ op: "add", title: "From the phone" }], s.ctx as never), null);
    assert.equal(s.sent.length, 0);                                          // adding starts nothing
    assert.equal(boardBridge.apply?.(0, [{ op: "run" }], s.ctx as never), "board.stale");
    assert.equal(boardBridge.apply?.(1, [{ op: "run" }], s.ctx as never), null);
    assert.equal(s.sent.length, 1);
    assert.match(s.sent[0], /#1 From the phone/);
    assert.equal(boardBridge.apply?.(s.entries.at(-1)!.data.rev, [{ op: "delegate", card: "x", to: "m" }], s.ctx as never), "board.bad_op"); // no delegation in the terminal
  });
});

describe("the mirror carries the board", () => {
  const r = new Redactor({ cwd: "/tmp/p", env: { HOME: "/home/x", API_TOKEN: "tok_abcdef123456" }, home: "/home/x" }); // gitleaks:allow (a fake value)
  it("as one `board` event per saved board, trimmed and redacted", () => {
    const b = B.newBoard();
    B.applyOps(b, 0, [{ op: "add", title: "Use tok_abcdef123456 here", prompt: "p" }], 1, ["c1"]);
    const evs = toEvents([{ type: "custom", id: "e1", customType: "eri.board", data: b }, { type: "custom", id: "e2", customType: "other", data: {} }], r);
    assert.equal(evs.length, 1);
    assert.equal(evs[0].kind, "board");
    assert.ok(!JSON.stringify(evs[0].body).includes("tok_abcdef123456"));
    assert.deepEqual((evs[0].body.order as string[]), ["c1"]);
    assert.equal(boardBody({ rev: "x" }, r), null);
  });
});
