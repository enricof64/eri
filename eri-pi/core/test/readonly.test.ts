// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The read-only classifier (readonly.ts, ADR 0004): the same verdicts as
 * code-runner's `readonly.classify`, on every line of policy/readonly_golden.jsonl,
 * and what Plan mode does with them.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { applyMode, type Decision } from "../src/policy.ts";
import { classify, sedScriptOk } from "../src/readonly.ts";
import { eriPiRoot } from "./util.ts";

const rows = readFileSync(join(eriPiRoot(), "core", "policy", "readonly_golden.jsonl"), "utf8")
  .split("\n")
  .filter((l) => l.trim())
  .map((l) => JSON.parse(l) as { cmd: string; readonly: boolean; reason: string });

describe("read-only classifier", () => {
  it("has a real corpus", () => {
    assert.ok(rows.length > 300);
    assert.ok(rows.some((r) => r.readonly) && rows.some((r) => !r.readonly));
  });

  it("gives the verdict of the Python classifier on every command", () => {
    const wrong = rows.filter((r) => classify(r.cmd).readonly !== r.readonly).map((r) => `${JSON.stringify(r.cmd.slice(0, 80))}: want ${r.readonly} (${r.reason}), got ${classify(r.cmd).reason || "readonly"}`);
    assert.deepEqual(wrong, []);
  });

  it("sed scripts: the safe subset only", () => {
    for (const s of ["p", "1,5p", "$p", "/a/,/b/p", "s/a/b/g", "s|a|b|2", "/x/d; 5q", "1~2p", "/re/I,+3p", "y/abc/xyz/", "/a/!d", "1{p;q}"]) sedScriptOk(s);
    for (const s of ["w x", "s/a/b/w x", "s/a/b/e", "e id", "r /etc/shadow", "1a hi", ":a;ba", "s/a/b", "{p", "p}", "s/a/b/gw x"]) assert.throws(() => sedScriptOk(s), s);
  });

  it("never lets a chain, a redirect or a substitution through", () => {
    for (const c of ["ls && rm x", "ls > f", "echo $(id)", "cat f | sh", "find . -delete", "sed -i s/a/b/ f", "git -c core.pager=sh log", "git push"]) assert.equal(classify(c).readonly, false, c);
    for (const c of ["git status", "ls | wc -l", "grep -rn x . 2>/dev/null", "sed -n 1,5p f"]) assert.equal(classify(c).readonly, true, c);
  });
});

describe("Plan mode and bash", () => {
  const ask: Decision = { action: "ask", reason: "Plan", scope: "workspace" };
  const allow: Decision = { action: "allow", reason: "", scope: "external" };
  const noAuto: Decision = { action: "ask", reason: "container/host control", scope: "external", noAuto: true };
  it("a read-only command passes, anything else still asks, edits are refused", () => {
    assert.equal(applyMode(allow, "plan", "bash", { command: "git log --oneline -5" }).action, "allow");
    assert.equal(applyMode(ask, "plan", "bash", { command: "grep -rn foo src" }).action, "allow");
    assert.equal(applyMode(allow, "plan", "bash", { command: "npm test" }).action, "ask");
    assert.equal(applyMode(allow, "plan", "bash", { command: "ls > out.txt" }).action, "ask");
    assert.equal(applyMode(allow, "plan", "bash", {}).action, "ask");
    assert.equal(applyMode(allow, "plan", "edit", { path: "a" }).action, "deny");
  });
  it("never lifts a dangerous-list or exfiltration ask, nor a deny", () => {
    assert.equal(applyMode(noAuto, "plan", "bash", { command: "ls" }).action, "ask");
    assert.equal(applyMode({ action: "deny", reason: "x", scope: "external" }, "plan", "bash", { command: "ls" }).action, "deny");
  });
  it("other modes are unchanged by the input", () => {
    assert.equal(applyMode(ask, "ask", "bash", { command: "ls" }).action, "ask");
  });
});
