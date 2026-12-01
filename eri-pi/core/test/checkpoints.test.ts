// SPDX-License-Identifier: AGPL-3.0-only
/** Checkpoints and /undo against a real temporary git repository. */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, statSync, writeFileSync, symlinkSync, readlinkSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { Checkpoints, installCheckpoints, safeEnv } from "../src/checkpoints.ts";

const ID = ["-c", "user.name=t", "-c", "user.email=t@example.test"];
function repo(): string {
  const d = mkdtempSync(join(tmpdir(), "eri-undo-"));
  const g = (...a: string[]) => execFileSync("git", [...ID, ...a], { cwd: d, encoding: "utf8" });
  g("init", "-q", "-b", "main");
  writeFileSync(join(d, ".gitignore"), "ignored.txt\n");
  writeFileSync(join(d, "a.txt"), "one\n");
  writeFileSync(join(d, "run.sh"), "#!/bin/sh\n", { mode: 0o755 });
  g("add", ".");
  g("commit", "-qm", "init");
  return d;
}
const git = (d: string, ...a: string[]) => execFileSync("git", [...ID, ...a], { cwd: d, encoding: "utf8" });

describe("Checkpoints", () => {
  it("snapshots without touching the index, branch or stash, and skips ignored and big files", () => {
    const d = repo();
    writeFileSync(join(d, "a.txt"), "two\n");
    writeFileSync(join(d, "new.txt"), "n\n");
    writeFileSync(join(d, "ignored.txt"), "secret\n");
    writeFileSync(join(d, "big.bin"), Buffer.alloc(6 * 1024 * 1024));
    const before = { st: git(d, "status", "--porcelain"), head: git(d, "rev-parse", "HEAD"), stash: git(d, "stash", "list") };
    const c = Checkpoints.open(d)!;
    const ck = c.take("s1", "fix the thing")!;
    assert.equal(ck.n, 1);
    assert.deepEqual({ st: git(d, "status", "--porcelain"), head: git(d, "rev-parse", "HEAD"), stash: git(d, "stash", "list") }, before);
    const files = git(d, "ls-tree", "-r", "--name-only", ck.tree).split("\n");
    assert.ok(files.includes("new.txt") && files.includes("a.txt"));
    assert.ok(!files.includes("ignored.txt") && !files.includes("big.bin"));
    assert.equal(c.take("s1", "again"), null, "unchanged tree: no new checkpoint");
    assert.equal(c.list("s1").length, 1);
    assert.equal(c.list("other").length, 0);
  });

  it("a repository cannot make the snapshot run its programs", () => {
    const d = repo();
    const marker = join(d, "..", `ran-${Date.now()}`);
    git(d, "config", "core.fsmonitor", `touch ${marker}`);
    git(d, "config", "filter.x.clean", `touch ${marker}; cat`);
    writeFileSync(join(d, ".gitattributes"), "*.txt filter=x\n");
    writeFileSync(join(d, "a.txt"), "changed\n");
    const c = Checkpoints.open(d)!;
    assert.ok(c.take("s", "x"));
    c.diff(c.list("s")[0].tree, c.list("s")[0].tree);
    assert.equal(existsSync(marker), false);
    const env = safeEnv(d, process.env);
    assert.equal(env.GIT_CONFIG_COUNT !== "0", true);
  });

  it("restores edits, deleted files, created files, modes and links; leaves ignored files and the branch alone", () => {
    const d = repo();
    symlinkSync("a.txt", join(d, "link"));
    const c = Checkpoints.open(d)!;
    const ck = c.take("s", "turn 2")!;
    // the "turn": edit, delete, create, chmod, replace link, touch ignored
    writeFileSync(join(d, "a.txt"), "bad\n");
    execFileSync("rm", [join(d, "run.sh")]);
    mkdirSync(join(d, "sub"));
    writeFileSync(join(d, "sub", "x.txt"), "x\n");
    execFileSync("rm", [join(d, "link")]);
    writeFileSync(join(d, "ignored.txt"), "keep\n");
    const head = git(d, "rev-parse", "HEAD");
    const now = c.snapshotTree()!;
    const r = c.restore(ck.tree, now);
    assert.deepEqual(r.skipped, []);
    assert.equal(readFileSync(join(d, "a.txt"), "utf8"), "one\n");
    assert.equal(statSync(join(d, "run.sh")).mode & 0o111, 0o111);
    assert.equal(existsSync(join(d, "sub", "x.txt")), false);
    assert.equal(readlinkSync(join(d, "link")), "a.txt");
    assert.equal(readFileSync(join(d, "ignored.txt"), "utf8"), "keep\n");
    assert.equal(git(d, "rev-parse", "HEAD"), head);
    assert.equal(c.diff(ck.tree, c.snapshotTree()!).changes.length, 0);
  });

  it("prunes beyond 50 per session", () => {
    const d = repo();
    const c = Checkpoints.open(d)!;
    for (let i = 0; i < 53; i++) {
      writeFileSync(join(d, "a.txt"), `v${i}\n`);
      assert.ok(c.take("s", `t${i}`));
    }
    c.prune("s");
    const l = c.list("s");
    assert.equal(l.length, 50);
    assert.equal(l[0].n, 4);
  });

  it("is null outside git", () => {
    const d = mkdtempSync(join(tmpdir(), "eri-nogit-"));
    assert.equal(Checkpoints.open(d, { ...process.env, GIT_CEILING_DIRECTORIES: tmpdir() }), null);
  });
});

describe("the /undo and /checkpoints commands", () => {
  function setup(d: string, confirm: boolean) {
    const handlers = new Map<string, (e: unknown, c: unknown) => unknown>();
    const commands = new Map<string, { handler: (a: string, c: unknown) => Promise<void> }>();
    installCheckpoints({ on: (n: string, h: (e: unknown, c: unknown) => unknown) => handlers.set(n, h), registerCommand: (n: string, c: { handler: (a: string, c: unknown) => Promise<void> }) => commands.set(n, c) } as never, { lang: "en" });
    const notes: string[] = [];
    const asked: string[] = [];
    const ctx = { cwd: d, hasUI: true, sessionManager: { getSessionId: () => "sess1" }, ui: { notify: (m: string) => notes.push(m), confirm: async (_t: string, m: string) => (asked.push(m), confirm) } };
    handlers.get("session_start")!({}, ctx);
    return { turn: (p: string) => handlers.get("before_agent_start")!({ prompt: p }, ctx), run: (n: string, a = "") => commands.get(n)!.handler(a, ctx), notes, asked };
  }

  it("undoes the last turn after a confirmation with the stat, and the undo can be undone", async () => {
    const d = repo();
    const t = setup(d, true);
    t.turn("make it better please");
    writeFileSync(join(d, "a.txt"), "bad\n");
    writeFileSync(join(d, "new.txt"), "n\n");
    t.turn("another");
    writeFileSync(join(d, "a.txt"), "worse\n");
    await t.run("checkpoints");
    assert.match(t.notes.at(-1)!, /1\. .* · 2 files · make it better please\n2\. .* · 1 files · another/);
    await t.run("undo");
    assert.match(t.asked[0], /a\.txt/);
    assert.equal(readFileSync(join(d, "a.txt"), "utf8"), "bad\n", "back to before the last turn");
    assert.equal(existsSync(join(d, "new.txt")), true);
    await t.run("undo", "3"); // the list now holds the snapshot taken before the first undo too
    assert.equal(readFileSync(join(d, "a.txt"), "utf8"), "one\n");
    assert.equal(existsSync(join(d, "new.txt")), false);
    assert.match(t.notes.at(-1)!, /Done: \d+ files rewritten/);
    await t.run("undo");
    // the snapshot taken before the previous undo is the newest: going back one turn redoes it
    assert.equal(readFileSync(join(d, "a.txt"), "utf8"), "bad\n");
    await t.run("undo", "9");
    assert.match(t.notes.at(-1)!, /Usage: \/undo/);
  });

  it("a «no» touches nothing", async () => {
    const d = repo();
    const t = setup(d, false);
    t.turn("x");
    writeFileSync(join(d, "a.txt"), "bad\n");
    await t.run("undo");
    assert.equal(readFileSync(join(d, "a.txt"), "utf8"), "bad\n");
    assert.match(t.notes.at(-1)!, /Cancelled/);
  });

  it("says so outside git", async () => {
    const d = mkdtempSync(join(tmpdir(), "eri-nogit-"));
    process.env.GIT_CEILING_DIRECTORIES = tmpdir();
    const t = setup(d, true);
    await t.run("undo");
    assert.match(t.notes.at(-1)!, /Not a git folder/);
    delete process.env.GIT_CEILING_DIRECTORIES;
  });
});
