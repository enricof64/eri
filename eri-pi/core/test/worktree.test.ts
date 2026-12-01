// SPDX-License-Identifier: AGPL-3.0-only
/** A worktree for one sub-agent: real git repositories in temporary folders. */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { createWorktree, finishWorktree, worktreesRoot } from "../src/worktree.ts";
import { installSubagents } from "../src/subagents.ts";

const tmp = () => realpathSync(mkdtempSync(join(tmpdir(), "eri-wt-")));
const ID = { GIT_AUTHOR_NAME: "T", GIT_AUTHOR_EMAIL: "t@example.invalid", GIT_COMMITTER_NAME: "T", GIT_COMMITTER_EMAIL: "t@example.invalid" };
function env(home: string, withIdentity = true): NodeJS.ProcessEnv {
  return { PATH: process.env.PATH, HOME: home, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: join(home, "gitconfig"), ...(withIdentity ? ID : {}) };
}
function repo(e: NodeJS.ProcessEnv): string {
  const d = tmp();
  const g = (...a: string[]) => assert.equal(spawnSync("git", a, { cwd: d, env: { ...e, ...ID } }).status, 0, a.join(" "));
  g("init", "-q", "-b", "main");
  writeFileSync(join(d, "a.txt"), "one\n");
  g("add", "-A");
  g("commit", "-q", "-m", "init");
  return d;
}
const git = (cwd: string, e: NodeJS.ProcessEnv, ...a: string[]) => spawnSync("git", a, { cwd, env: e, encoding: "utf8" });

describe("worktree for a sub-agent", () => {
  it("creates a checkout of HEAD on its own branch, outside the agent directory", () => {
    const home = tmp();
    const e = env(home);
    const r = repo(e);
    writeFileSync(join(r, "a.txt"), "dirty, uncommitted\n");
    const w = createWorktree(r, "worker", { agentDir: join(home, ".eri", "agent"), env: e, id: "abc123" });
    assert.ok(typeof w !== "string");
    if (typeof w === "string") return;
    assert.equal(w.branch, "eri/worker-abc123");
    assert.ok(w.dir.startsWith(join(home, ".eri", "worktrees")));
    assert.equal(readFileSync(join(w.dir, "a.txt"), "utf8"), "one\n"); // the parent's uncommitted change is not in it
    assert.match(git(r, e, "branch", "--list", w.branch).stdout, /eri\/worker-abc123/);
  });

  it("an agent that changed nothing leaves no worktree and no branch", () => {
    const home = tmp();
    const e = env(home);
    const r = repo(e);
    const w = createWorktree(r, "worker", { agentDir: join(home, ".eri", "agent"), env: e })!;
    assert.ok(typeof w !== "string");
    if (typeof w === "string") return;
    const end = finishWorktree(w, { task: "look around", env: e });
    assert.equal(end.kept, false);
    assert.equal(existsSync(w.dir), false);
    assert.equal(git(r, e, "branch", "--list", w.branch).stdout.trim(), "");
  });

  it("leftovers are committed on the branch with the person's identity and trailers, and kept", () => {
    const home = tmp();
    const e = env(home);
    const r = repo(e);
    const w = createWorktree(r, "worker", { agentDir: join(home, ".eri", "agent"), env: e })!;
    assert.ok(typeof w !== "string");
    if (typeof w === "string") return;
    writeFileSync(join(w.dir, "b.txt"), "new\n");
    const end = finishWorktree(w, { task: "add b", trailers: ["Assisted-by: AI"], env: e });
    assert.equal(end.kept, true);
    assert.match(end.text, new RegExp(`branch ${w.branch.replace("/", "\\/")}`));
    assert.match(end.text, /1 file changed/);
    const msg = git(r, e, "log", "-1", "--format=%B", w.branch).stdout;
    assert.match(msg, /^eri sub-agent: add b\n\nAssisted-by: AI/);
    assert.equal(git(r, e, "log", "-1", "--format=%an", w.branch).stdout.trim(), "T");
    assert.equal(git(w.dir, e, "status", "--porcelain").stdout.trim(), "");
    // the parent's own branch did not move
    assert.equal(git(r, e, "log", "--format=%s", "main").stdout.trim(), "init");
  });

  it("never invents an identity: without one the changes stay uncommitted and the result says so", () => {
    const home = tmp();
    const e = env(home, false);
    const r = repo(e);
    git(r, e, "config", "user.useConfigOnly", "true");
    const w = createWorktree(r, "worker", { agentDir: join(home, ".eri", "agent"), env: e })!;
    assert.ok(typeof w !== "string");
    if (typeof w === "string") return;
    writeFileSync(join(w.dir, "b.txt"), "new\n");
    const end = finishWorktree(w, { task: "add b", env: e });
    assert.equal(end.kept, true);
    assert.match(end.text, /NOT committed/);
    assert.match(git(w.dir, e, "status", "--porcelain").stdout, /b\.txt/);
  });

  it("says why when it cannot", () => {
    const home = tmp();
    const e = env(home);
    assert.match(createWorktree(tmp(), "worker", { agentDir: "/x", env: e }) as string, /not in a git repository/);
    const empty = tmp();
    spawnSync("git", ["init", "-q"], { cwd: empty, env: e });
    assert.match(createWorktree(empty, "worker", { agentDir: "/x", env: e }) as string, /no commit yet/);
  });

  it("never puts worktrees inside the agent directory", () => {
    const e = { HOME: "/home/a" };
    assert.equal(worktreesRoot("/home/a/.eri/agent", e), join("/home/a", ".eri", "worktrees"));
    assert.match(worktreesRoot("/home/a/.eri", e), /eri-worktrees$/);
  });
});

describe("the task tool with worktree: true", () => {
  it("runs a writing agent in its own worktree, a read-only one in the folder itself", async () => {
    const home = tmp();
    const e = env(home);
    const r = repo(e);
    let tool: any;
    const pi: any = { registerTool: (t: any) => t.name === "task" && (tool = t), on() {}, registerCommand() {}, registerShortcut() {} };
    const cwds: string[] = [];
    installSubagents(pi, {
      lang: "en", agentDir: join(home, ".eri", "agent"), mode: () => "ask", isPrivate: () => false, env: e, commitTrailers: ["Assisted-by: AI"],
      run: async (o) => {
        cwds.push(o.cwd);
        if (o.agent.name === "worker") writeFileSync(join(o.cwd, "w.txt"), `from ${o.task}\n`);
        return { ok: true, text: `done ${o.task}`, turns: 1, tools: 1 };
      },
    });
    const ctx = { cwd: r, model: { provider: "eri", id: "m" } };
    const out = await tool.execute("1", { worktree: true, tasks: [{ agent: "worker", task: "w1" }, { agent: "worker", task: "w2" }, { agent: "scout", task: "s" }] }, undefined, undefined, ctx);
    const text: string = out.content[0].text;
    assert.equal(cwds.filter((c) => c === r).length, 1); // the scout
    assert.equal(new Set(cwds).size, 3);
    assert.equal((text.match(/\[worktree kept: branch eri\/worker-/g) ?? []).length, 2);
    assert.match(text, /## scout #3\ndone s\n?$/);
    // the two branches hold their own file, the repository folder holds neither
    assert.equal(existsSync(join(r, "w.txt")), false);
    const branches = git(r, e, "branch", "--list", "eri/*").stdout.trim().split("\n").map((b) => b.trim().replace(/^[*+] /, ""));
    assert.equal(branches.length, 2);
    for (const b of branches) assert.match(git(r, e, "show", `${b}:w.txt`).stdout, /^from w[12]$/m);
  });

  it("outside a repository the agent fails with the reason, and nothing else is hurt", async () => {
    const home = tmp();
    const e = env(home);
    let tool: any;
    const pi: any = { registerTool: (t: any) => t.name === "task" && (tool = t), on() {}, registerCommand() {}, registerShortcut() {} };
    installSubagents(pi, { lang: "en", agentDir: join(home, ".eri", "agent"), mode: () => "ask", isPrivate: () => false, env: e, run: async (o) => ({ ok: true, text: `done ${o.task}`, turns: 1, tools: 0 }) });
    const out = await tool.execute("1", { tasks: [{ agent: "worker", task: "a", worktree: true }, { agent: "worker", task: "b" }] }, undefined, undefined, { cwd: tmp(), model: { provider: "eri", id: "m" } });
    assert.match(out.content[0].text, /## worker #1 \(failed\)\nworktree: not in a git repository/);
    assert.match(out.content[0].text, /## worker #2\ndone b/);
  });
});
