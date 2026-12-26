// SPDX-License-Identifier: MPL-2.0
/** Loop guard: the vectors of code-runner's test_loop_guard_counts_only_unchanged_tree, and the extension. */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { LoopGuard, gitFingerprint, installLoopGuard } from "../src/loopguard.ts";

describe("LoopGuard", () => {
  it("counts only calls on an unchanged tree (same vectors as the runner's)", () => {
    const g = new LoopGuard();
    const args = { command: "pytest -q" };
    assert.equal(g.check("bash", args, "t1").action, "allow");
    assert.equal(g.check("bash", args, "t2").action, "allow");
    assert.equal(g.check("bash", args, "t3").action, "allow");
    assert.equal(g.check("bash", args, "t3").action, "allow");
    let r = g.check("bash", { command: "pytest   -q" }, "t3");
    assert.equal(r.action, "note");
    assert.equal(r.count, 3);
    r = g.check("bash", args, "t3");
    assert.equal(r.action, "stop");
    assert.match(r.reason!, /workspace has not changed/);
    assert.equal(g.check("bash", { command: "pytest -x" }, "t3").action, "allow");
  });
});

function setup(env: NodeJS.ProcessEnv, fingerprint?: (c: string) => string) {
  const handlers = new Map<string, (e: unknown, c: unknown) => unknown>();
  installLoopGuard({ on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, h) } as never, { lang: "en", env, fingerprint });
  const notes: string[] = [];
  const ctx = { cwd: "/x", hasUI: true, ui: { notify: (m: string) => notes.push(m) } };
  return { handlers, notes, ctx, call: (input: unknown) => handlers.get("tool_call")?.({ toolName: "bash", input }, ctx) as { block?: boolean; terminate?: boolean } | undefined };
}

describe("the loop guard extension", () => {
  it("lets the 2nd through, notes the 3rd, stops the turn at the 4th", () => {
    const t = setup({}, () => "same");
    const i = { command: "ls" };
    assert.equal(t.call(i), undefined);
    assert.equal(t.call(i), undefined);
    assert.deepEqual([t.call(i)?.block, t.call(i)?.block], [true, true]);
    assert.equal(t.call(i)?.terminate, true);
    assert.match(t.notes.at(-1)!, /Loop stopped/);
  });
  it("an edit in between resets the picture", () => {
    const t = setup({}, () => "same");
    const i = { command: "npm test" };
    t.call(i);
    t.call(i);
    t.handlers.get("tool_result")!({ toolName: "edit", isError: false }, t.ctx);
    assert.equal(t.call(i), undefined);
    assert.equal(t.call(i), undefined);
  });
  it("a changing fingerprint never loops", () => {
    let n = 0;
    const t = setup({}, () => String(n++));
    for (let k = 0; k < 8; k++) assert.equal(t.call({ command: "ls" }), undefined);
  });
  it("ERI_NO_LOOPGUARD=1 turns it off", () => {
    const t = setup({ ERI_NO_LOOPGUARD: "1" }, () => "same");
    assert.equal(t.handlers.size, 0);
  });
});

describe("the loop guard extension: more edges", () => {
  it("a throwing fingerprint falls back to the edit counter alone", () => {
    const t = setup({}, () => {
      throw new Error("git gone");
    });
    const i = { command: "ls" };
    assert.equal(t.call(i), undefined);
    assert.equal(t.call(i), undefined);
    assert.equal(t.call(i)?.block, true);
  });
  it("different arguments and different tools are counted apart", () => {
    const t = setup({}, () => "same");
    for (let k = 0; k < 6; k++) assert.equal(t.call({ command: `echo ${k}` }), undefined);
    const other = (input: unknown) => t.handlers.get("tool_call")?.({ toolName: "grep", input }, t.ctx) as { block?: boolean } | undefined;
    t.call({ command: "ls" });
    t.call({ command: "ls" });
    assert.equal(other({ command: "ls" }), undefined);
  });
  it("session_start forgets the counts; timeout is not part of the identity", () => {
    const t = setup({}, () => "same");
    const i = { command: "ls", timeout: 5 };
    t.call(i);
    t.call({ command: "ls", timeout: 90 });
    t.handlers.get("session_start")!({}, t.ctx);
    assert.equal(t.call(i), undefined);
    assert.equal(t.call(i), undefined);
    assert.equal(t.call(i)?.block, true);
  });
});

describe("gitFingerprint", () => {
  it("changes with the tree and is empty outside git", () => {
    const d = mkdtempSync(join(tmpdir(), "eri-loop-"));
    assert.equal(gitFingerprint(d, { ...process.env, GIT_CEILING_DIRECTORIES: tmpdir() }), "");
    const g = (...a: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.test", ...a], { cwd: d, stdio: "ignore" });
    g("init", "-q");
    writeFileSync(join(d, "a.txt"), "1");
    g("add", ".");
    g("commit", "-qm", "x");
    const a = gitFingerprint(d);
    assert.equal(gitFingerprint(d), a);
    writeFileSync(join(d, "a.txt"), "2");
    assert.notEqual(gitFingerprint(d), a);
    writeFileSync(join(d, "new.txt"), "n");
    assert.notEqual(gitFingerprint(d), a);
  });

  it("does not run a clean filter defined in the repository's own config", () => {
    const d = mkdtempSync(join(tmpdir(), "eri-loop-"));
    const marker = join(mkdtempSync(join(tmpdir(), "eri-loop-m-")), "ran");
    const g = (...a: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.test", ...a], { cwd: d, stdio: "ignore" });
    g("init", "-q");
    writeFileSync(join(d, ".gitattributes"), "*.txt filter=x\n");
    writeFileSync(join(d, "a.txt"), "1");
    g("add", ".");
    g("commit", "-qm", "x");
    g("config", "filter.x.clean", `touch ${marker}; cat`);
    utimesSync(join(d, "a.txt"), new Date(), new Date(Date.now() + 5000)); // stat-dirty, same content: status re-hashes it
    gitFingerprint(d);
    assert.equal(existsSync(marker), false);
  });
});
