// SPDX-License-Identifier: AGPL-3.0-only
/** Spending caps shared with the desktop apps (SPEC §789.7). */
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { budgetCommand } from "../src/budget-cmd.ts";
import { budgetPath, capsFor, parseBudget, parseCap, readBudget, setCaps, writeBudget } from "../src/budget.ts";
import type { Io } from "../src/login.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-budget-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const fresh = () => join(tmp, `d${n++}`);
function io(): { io: Io; out: () => string; err: () => string } {
  const o = new PassThrough(), e = new PassThrough();
  let so = "", se = "";
  o.on("data", (d) => (so += d));
  e.on("data", (d) => (se += d));
  return { io: { stdin: new PassThrough() as never, stdout: o as never, stderr: e as never, env: {} }, out: () => so, err: () => se };
}

describe("budget file", () => {
  it("defaults are $2 per conversation and $20 per month, and a damaged file never removes them", () => {
    const dir = fresh();
    assert.deepEqual(readBudget(dir), { version: 1, per_conversation_usd: 2, per_month_usd: 20, providers: {} });
    mkdirSync(dir, { recursive: true });
    writeFileSync(budgetPath(dir), "{not json");
    assert.equal(readBudget(dir).per_month_usd, 20);
    const b = parseBudget({ per_conversation_usd: -1, per_month_usd: "x", providers: { "Bad Id": { per_month_usd: 1 }, openrouter: { per_month_usd: 50, per_conversation_usd: Number.NaN }, x: 1 } });
    assert.equal(b.per_conversation_usd, 2);
    assert.deepEqual(b.providers, { openrouter: { per_month_usd: 50 } });
  });
  it("a provider override wins, 0 is a cap switched off", () => {
    const b = setCaps(parseBudget(null), { provider: "openrouter", perMonth: 50 });
    assert.deepEqual(capsFor(b, "openrouter"), { perConversation: 2, perMonth: 50 });
    assert.deepEqual(capsFor(b, "other"), { perConversation: 2, perMonth: 20 });
    assert.equal(capsFor(setCaps(b, { perMonth: 0 }), "other").perMonth, 0);
  });
  it("amounts are parsed strictly", () => {
    assert.equal(parseCap("5"), 5);
    assert.equal(parseCap("0,5"), 0.5);
    for (const bad of ["", "-1", "1e3", "abc", "100001", "5 6"]) assert.equal(parseCap(bad), null, bad);
    assert.equal(parseCap(undefined), null);
  });
  it("the file is private and written whole", () => {
    const dir = fresh();
    writeBudget(dir, setCaps(parseBudget(null), { perConversation: 3 }));
    assert.equal(statSync(budgetPath(dir)).mode & 0o777, 0o600);
    assert.equal(JSON.parse(readFileSync(budgetPath(dir), "utf8")).per_conversation_usd, 3);
  });
});

describe("eri budget", () => {
  it("parses the options", () => {
    const a = parseEriArgs(["budget", "set", "--per-conversation", "5", "--per-month", "30", "--provider", "openrouter"]);
    assert.equal(a.command, "budget");
    assert.deepEqual(a.budgetArgs, { sub: "set", perConversation: "5", perMonth: "30", provider: "openrouter" });
    assert.equal(parseEriArgs(["budget", "set", "--per-month"]).error, "--per-month VALUE");
  });
  it("show prints the defaults, set changes the shared file, both in one view", async () => {
    const dir = fresh();
    const a = io();
    assert.equal(await budgetCommand({}, dir, "en", a.io), 0);
    assert.match(a.out(), /per conversation \$2 · per month \$20/);
    const b = io();
    assert.equal(await budgetCommand({ sub: "set", perMonth: "35", provider: "openrouter" }, dir, "en", b.io), 0);
    assert.match(b.out(), /openrouter: per conversation \$2 · per month \$35/);
    assert.equal(readBudget(dir).providers.openrouter?.per_month_usd, 35);
  });
  it("refuses a bad amount or an empty change without writing", async () => {
    const dir = fresh();
    const a = io();
    assert.equal(await budgetCommand({ sub: "set", perMonth: "lots" }, dir, "en", a.io), 1);
    assert.equal(await budgetCommand({ sub: "set" }, dir, "en", a.io), 1);
    assert.equal(await budgetCommand({ sub: "set", perMonth: "1", provider: "Bad Id" }, dir, "en", a.io), 1);
    assert.throws(() => statSync(budgetPath(dir)));
  });
});
