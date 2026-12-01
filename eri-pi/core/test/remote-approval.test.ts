// SPDX-License-Identifier: AGPL-3.0-only
/** Remote control, phase 2 (SPEC §677): a command in a remote turn needs a SIGNED approval of exactly that call. */
import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { mkdtempSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { installApprovals } from "../src/approvals.ts";
import { RemoteApprovals, commandHash, fingerprintOf, frameText, parseFrame, pinKey, readPinned, remoteApprovalsOn, unpinKey, validPublicKey, type ApprovalFrame, type Question } from "../src/remote/approval.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-rapp-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const fresh = () => mkdtempSync(join(tmp, `d${++n}-`));

const kp = generateKeyPairSync("ed25519");
const pubB64 = (kp.publicKey.export({ format: "der", type: "spki" }) as Buffer).subarray(-32).toString("base64");
const other = generateKeyPairSync("ed25519");

const NOW = 1_800_000_000_000;
function frameFor(q: Question, over: Partial<ApprovalFrame> = {}, key = kp.privateKey): ApprovalFrame {
  const f = { session: q.session, qid: q.qid, cmdHash: q.cmdHash, decision: "approve" as const, nonce: `nonce${Math.random().toString(36).slice(2, 12)}`, counter: 1, exp: Math.floor(NOW / 1000) + 60, ...over };
  return { ...f, sig: sign(null, Buffer.from(frameText(f)), key).toString("base64") };
}

function broker(dir: string, now = () => NOW) {
  const asked: Question[] = [];
  const b = new RemoteApprovals({ dir, session: () => "sess-1", publish: (q) => void asked.push(q), now, timeoutS: 5 });
  return { b, asked };
}
const tick = () => new Promise((r) => setImmediate(r));

describe("the pinned key", () => {
  it("is validated, fingerprinted for a human, stored 0600, and removable", () => {
    const dir = fresh();
    assert.equal(validPublicKey(pubB64), true);
    for (const bad of ["", "abc", Buffer.alloc(31).toString("base64"), `${pubB64}x`]) assert.equal(validPublicKey(bad), false, bad);
    assert.equal(readPinned(dir), null);
    assert.equal(pinKey(dir, "nonsense"), null);
    const k = pinKey(dir, pubB64)!;
    assert.match(k.fingerprint, /^([0-9a-f]{4} ){7}[0-9a-f]{4}$/);
    assert.equal(k.fingerprint, fingerprintOf(pubB64));
    assert.equal(statSync(join(dir, "remote-key.json")).mode & 0o777, 0o600);
    assert.equal(readPinned(dir)!.publicKey, pubB64);
    unpinKey(dir);
    assert.equal(readPinned(dir), null);
  });
  it("the two switches are separate: the environment flag alone does nothing", () => {
    assert.equal(remoteApprovalsOn({}), false);
    assert.equal(remoteApprovalsOn({ ERI_REMOTE_APPROVALS: "true" }), false);
    assert.equal(remoteApprovalsOn({ ERI_REMOTE_APPROVALS: "1" }), true);
  });
});

describe("a signed approval", () => {
  const setup = () => {
    const dir = fresh();
    pinKey(dir, pubB64);
    const { b, asked } = broker(dir);
    const input = { command: "npm test" };
    const pending = b.ask("bash", input, "npm test", "package", undefined);
    return { dir, b, asked, input, pending };
  };

  it("lets exactly that call through, once", async () => {
    const t = setup();
    await tick();
    const q = t.asked[0];
    assert.equal(q.cmdHash, commandHash("bash", t.input));
    assert.equal(q.summary, "npm test");
    assert.deepEqual(t.b.submit(frameFor(q)), { ok: true, decision: "approve" });
    assert.equal(await t.pending, true);
    // the same frame again: the question is used up
    assert.equal(t.b.submit(frameFor(q, { counter: 2 })).ok, false);
    assert.equal(readPinned(t.dir)!.counter, 1);
  });

  it("a deny is a No", async () => {
    const t = setup();
    await tick();
    assert.deepEqual(t.b.submit(frameFor(t.asked[0], { decision: "deny" })), { ok: true, decision: "deny" });
    assert.equal(await t.pending, false);
  });

  const refused: [string, (q: Question) => Partial<ApprovalFrame>, RegExp][] = [
    ["another command's hash", () => ({ cmdHash: commandHash("bash", { command: "rm -rf /" }) }), /not the command/],
    ["another session", () => ({ session: "sess-2" }), /another session/],
    ["expired", () => ({ exp: Math.floor(NOW / 1000) - 1 }), /expired/],
    ["an expiry far in the future", () => ({ exp: Math.floor(NOW / 1000) + 3600 }), /too far/],
    ["a counter that does not move forward", () => ({ counter: 0 }), /replayed/],
    ["an unknown question", () => ({ qid: "q_" + "0".repeat(24) }), /no such question/],
  ];
  for (const [name, over, why] of refused) {
    it(`refuses ${name}, and the question stays open for the right answer`, async () => {
      const t = setup();
      await tick();
      const v = t.b.submit(frameFor(t.asked[0], over(t.asked[0])));
      assert.equal(v.ok, false);
      assert.match((v as { reason: string }).reason, why);
      assert.equal(t.b.waiting().length, 1);
      assert.equal(t.b.submit(frameFor(t.asked[0])).ok, true);
      assert.equal(await t.pending, true);
    });
  }

  it("refuses a signature from another key, a tampered field, and junk", async () => {
    const t = setup();
    await tick();
    const q = t.asked[0];
    assert.match((t.b.submit(frameFor(q, {}, other.privateKey)) as { reason: string }).reason, /bad signature/);
    const good = frameFor(q);
    assert.match((t.b.submit({ ...good, decision: "approve", exp: good.exp + 1 }) as { reason: string }).reason, /bad signature/);
    assert.match((t.b.submit({ ...good, sig: "x" }) as { reason: string }).reason, /malformed/);
    assert.match((t.b.submit(null) as { reason: string }).reason, /malformed/);
    assert.equal(parseFrame({ ...good, decision: "maybe" }), null);
    assert.equal(t.b.waiting().length, 1);
    t.b.cancelAll();
    assert.equal(await t.pending, false);
  });

  it("a nonce is never accepted twice, across questions", async () => {
    const dir = fresh();
    pinKey(dir, pubB64);
    const { b, asked } = broker(dir);
    const p1 = b.ask("bash", { command: "a" }, "a", "", undefined);
    await tick();
    assert.equal(b.submit(frameFor(asked[0], { nonce: "samenonce1" })).ok, true);
    await p1;
    const p2 = b.ask("bash", { command: "b" }, "b", "", undefined);
    await tick();
    assert.match((b.submit(frameFor(asked[1], { nonce: "samenonce1", counter: 2 })) as { reason: string }).reason, /nonce/);
    assert.equal(b.submit(frameFor(asked[1], { nonce: "othernonce2", counter: 2 })).ok, true);
    await p2;
  });

  it("no key pinned, no answer in time, or an aborted turn: a No", async () => {
    const none = broker(fresh());
    assert.equal(await none.b.ask("bash", { command: "x" }, "x", "", undefined), false);
    assert.equal(none.asked.length, 0);
    const dir = fresh();
    pinKey(dir, pubB64);
    let t = 0;
    const { b } = broker(dir, () => NOW + t);
    const p = new RemoteApprovals({ dir, session: () => "s", publish: () => {}, timeoutS: 0.05 }).ask("bash", { command: "x" }, "x", "", undefined);
    assert.equal(await p, false);
    const ac = new AbortController();
    const q = b.ask("bash", { command: "y" }, "y", "", ac.signal);
    ac.abort();
    assert.equal(await q, false);
    t = 1;
  });

  it("a counter survives a restart: an old frame cannot come back", async () => {
    const dir = fresh();
    pinKey(dir, pubB64);
    const one = broker(dir);
    const p = one.b.ask("bash", { command: "a" }, "a", "", undefined);
    await tick();
    one.b.submit(frameFor(one.asked[0], { counter: 7 }));
    await p;
    const two = broker(dir);
    const p2 = two.b.ask("bash", { command: "a" }, "a", "", undefined);
    await tick();
    assert.match((two.b.submit(frameFor(two.asked[0], { counter: 7 })) as { reason: string }).reason, /replayed/);
    two.b.cancelAll();
    await p2;
  });
});

describe("the gate in a remote turn", () => {
  type H = (e: unknown, c: unknown) => unknown;
  function gate(approve: ((t: string, i: Record<string, unknown>) => Promise<boolean>) | undefined, active = true) {
    const handlers = new Map<string, H[]>();
    const pi = { on: (n: string, h: H) => handlers.set(n, [...(handlers.get(n) ?? []), h]), registerCommand() {}, registerShortcut() {} };
    installApprovals(pi as never, { lang: "en", mode: "bypass", remoteTurn: () => active, remoteApprove: approve ? (t, i) => approve(t, i) : undefined, policy: { workspace: "/w", agentDir: "/a", fullAccess: true, writeOutside: "ask", denyAsAsk: true } });
    const ctx = { cwd: "/w", hasUI: false, mode: "print", ui: { setStatus() {}, notify() {} } };
    return async (toolName: string, input: Record<string, unknown>) => {
      let r: { block?: boolean; reason?: string } | undefined;
      for (const h of handlers.get("tool_call") ?? []) r = ((await h({ toolName, input }, ctx)) as typeof r) ?? r;
      return r;
    };
  }

  it("without the phone switch a remote turn stays read-only, whatever the mode", async () => {
    const g = gate(undefined);
    assert.equal((await g("bash", { command: "npm test" }))?.block, true);
    assert.equal((await g("write", { path: "/w/a.txt", content: "x" }))?.block, true);
    assert.equal(await g("read", { path: "/w/a.txt" }), undefined);
  });

  it("with it, reads pass unasked, and a command, a write and an edit go to the phone", async () => {
    const asked: string[] = [];
    const g = gate(async (t, i) => (asked.push(`${t}:${JSON.stringify(i)}`), true));
    assert.equal(await g("read", { path: "/w/a.txt" }), undefined);
    assert.equal(await g("bash", { command: "git status" }), undefined);
    assert.equal(asked.length, 0);
    assert.equal(await g("bash", { command: "npm test" }), undefined);
    assert.equal(await g("write", { path: "/w/a.txt", content: "x" }), undefined);
    assert.equal(await g("edit", { path: "/w/a.txt", edits: [] }), undefined);
    assert.equal(asked.length, 3);
  });

  it("the phone's No blocks; the deny list and every other tool stay blocked without asking", async () => {
    const asked: string[] = [];
    const g = gate(async (t) => (asked.push(t), false));
    const no = await g("bash", { command: "npm test" });
    assert.equal(no?.block, true);
    assert.match(no!.reason!, /not approved from the phone/);
    asked.length = 0;
    assert.equal((await g("write", { path: "/a/credentials.json", content: "x" }))?.block, true); // the agent dir
    assert.equal((await g("task", { task: "x" }))?.block, true);
    assert.equal((await g("mcp", { tool: "x" }))?.block, true);
    assert.deepEqual(asked, []);
  });

  it("outside a remote turn nothing changes: the terminal's own mode decides and the phone is never asked", async () => {
    const asked: string[] = [];
    const g = gate(async (t) => (asked.push(t), false), false);
    assert.equal(await g("bash", { command: "npm test" }), undefined); // bypass
    assert.deepEqual(asked, []);
  });
});
