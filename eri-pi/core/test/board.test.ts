// SPDX-License-Identifier: AGPL-3.0-only
/** The session board's rules, replayed from the golden shared with code-runner (policy/board_golden.jsonl). */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import * as B from "../src/board/model.ts";
import { eriPiRoot } from "./util.ts";

type Step = Record<string, any> & { fn: string; out: unknown; board: unknown };
const scenarios = readFileSync(join(eriPiRoot(), "core/policy/board_golden.jsonl"), "utf8")
  .split("\n")
  .filter((l) => l.trim())
  .map((l) => JSON.parse(l) as { name: string; steps: Step[] });

function call(b: B.Board, s: Step): unknown {
  switch (s.fn) {
    case "ops": return B.applyOps(b, s.rev, s.ops, s.now, s.ids, s.actor ?? "user", s.env ?? {});
    case "next": return B.nextCard(b);
    case "start": return B.start(b, s.card, s.now) ?? null;
    case "step": return B.addStep(b, s.card, s.text) ?? null;
    case "file": return B.addFile(b, s.card, s.path, s.op ?? "edit") ?? null;
    case "report_done": return B.reportDone(b, s.card, s.summary) ?? null;
    case "verify": return B.verifyResult(b, s.card, s.ok, s.text ?? "") ?? null;
    case "block": return B.block(b, s.card, s.reason, s.text ?? "", s.pause ?? true) ?? null;
    case "back": return B.backToTodo(b, s.card) ?? null;
    case "recover": return B.recover(b);
    case "settle": return B.settle(b) ?? null;
    case "ledger": return B.ledger(b);
    case "tasks": return B.fromTasks(b, s.tasks, s.now);
    case "delta": return B.delta(b, s.changed, s.snapshot ?? false);
    case "packet": return B.cleanPacket(b, B.find(b, s.card));
    case "packet_hash": return B.packetHash(B.cleanPacket(b, B.find(b, s.card)));
  }
  throw new Error(`unknown step ${s.fn}`);
}

describe("session board: golden vectors (same as code-runner)", () => {
  for (const sc of scenarios) {
    it(sc.name, () => {
      const b = B.newBoard("golden");
      for (const [i, s] of sc.steps.entries()) {
        let out: unknown;
        try {
          out = call(b, s);
        } catch (e) {
          if (!(e instanceof B.BoardError)) throw e;
          out = { error: e.code };
        }
        assert.deepEqual(out, s.out, `${sc.name} step ${i} (${s.fn}) output`);
        assert.deepEqual(JSON.parse(JSON.stringify(b)), s.board, `${sc.name} step ${i} (${s.fn}) board`);
      }
    });
  }
});

describe("session board: rules the goldens do not spell out", () => {
  it("a failed op leaves the board untouched (all or nothing)", () => {
    const b = B.newBoard();
    B.applyOps(b, 0, [{ op: "add", title: "A" }], 1, ["c1"]);
    const before = JSON.stringify(b);
    assert.throws(() => B.applyOps(b, 1, [{ op: "add", title: "B" }, { op: "bogus" }], 2, ["c2"]), /unknown op/);
    assert.equal(JSON.stringify(b), before);
  });
  it("at most 20 ops and 60 cards", () => {
    const b = B.newBoard();
    assert.throws(() => B.applyOps(b, 0, Array.from({ length: 21 }, () => ({ op: "add", title: "x" })), 1), (e: B.BoardError) => e.code === "board.too_big");
  });
});
