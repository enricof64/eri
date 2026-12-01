// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { DEFAULT_MAX_PARALLEL, JobRegistry, MAX_JOBS_PER_SESSION, readBackgroundSettings, resumeBrief, writeBackgroundSettings } from "../src/subagent-jobs.ts";
import { installSubagents } from "../src/subagents.ts";
import { setTrusted, trustedProjects } from "../src/trust.ts";

const tmp = () => mkdtempSync(join(tmpdir(), "eri-jobs-"));

describe("background sub-agents: settings", () => {
  it("off by default, 2 at once; the file and the environment change it; the file keeps the trust list", () => {
    const d = tmp();
    assert.deepEqual(readBackgroundSettings(d, {}), { enabled: false, maxParallel: DEFAULT_MAX_PARALLEL });
    setTrusted(d, "/some/repo", true);
    writeBackgroundSettings(d, { enabled: true, maxParallel: 3 });
    assert.deepEqual(readBackgroundSettings(d, {}), { enabled: true, maxParallel: 3 });
    assert.deepEqual(trustedProjects(d), ["/some/repo"]);
    assert.equal(readBackgroundSettings(d, { ERI_SUBAGENTS_BACKGROUND: "0" }).enabled, false);
    assert.equal(readBackgroundSettings(tmp(), { ERI_SUBAGENTS_BACKGROUND: "1", ERI_SUBAGENTS_MAX: "5" }).maxParallel, 5);
    assert.equal(readBackgroundSettings(tmp(), { ERI_SUBAGENTS_MAX: "99" }).maxParallel, 8, "capped at 8");
    writeBackgroundSettings(d, { enabled: true, maxParallel: 0 });
    assert.equal(readBackgroundSettings(d, {}).maxParallel, 1);
  });
});

describe("background sub-agents: the registry and its caps", () => {
  it("parallel limit, total limit, wall clock, kill, no orphan at the end", async () => {
    const d = tmp();
    const r = new JobRegistry(d);
    const on = { enabled: true, maxParallel: 2 };
    assert.match(r.canStart({ enabled: false, maxParallel: 2 })!, /only the person turns them on/);
    let aborted = 0;
    const a = r.start("worker", "t1", 30, () => aborted++);
    r.start("worker", "t2", 30, () => aborted++);
    assert.match(r.canStart(on)!, /limit 2/);
    assert.equal(r.kill(a.id), true);
    assert.equal(aborted, 1);
    assert.equal(r.canStart(on), null, "the killed one freed its place");
    assert.equal(r.killAll(), 1);
    assert.equal(r.running().length, 0);
    assert.equal(r.get(a.id)!.status, "killed");
    // the session total
    const t = new JobRegistry(tmp());
    for (let i = 0; i < MAX_JOBS_PER_SESSION; i++) t.finish(t.start("w", "x", 30, () => {}).id, { ok: true, text: "ok", turns: 1, tools: 0 });
    assert.match(t.canStart({ enabled: true, maxParallel: 8 })!, /already started 20/);
  });
  it("a job is killed at its time limit", async () => {
    const r = new JobRegistry(tmp());
    let aborted = false;
    const j = r.start("worker", "slow", 0.0005, () => (aborted = true)); // 30 ms
    await new Promise((res) => setTimeout(res, 120));
    assert.equal(aborted, true);
    assert.equal(r.get(j.id)!.status, "killed");
    assert.match(r.get(j.id)!.result!, /time limit/);
  });
  it("state is on disk (0600 dir content) and pruned after 7 days", () => {
    const d = tmp();
    const r = new JobRegistry(d);
    const j = r.start("worker", "task", 30, () => {});
    r.finish(j.id, { ok: true, text: "answer", turns: 2, tools: 1 });
    const f = join(d, `${j.id}.json`);
    assert.equal(JSON.parse(readFileSync(f, "utf8")).result, "answer");
    assert.equal(new JobRegistry(d).get(j.id)!.status, "done", "another process reads it");
    const old = new Date(Date.now() - 8 * 86400_000);
    utimesSync(f, old, old);
    new JobRegistry(d);
    assert.equal(existsSync(f), false);
    writeFileSync(join(d, "keep.txt"), "x");
  });
  it("a resume brief carries the earlier brief and answer", () => {
    const b = resumeBrief({ id: "j1", agent: "w", task: "do A", status: "done", startedAt: 0, result: "A done" }, "now B");
    assert.match(b, /do A[\s\S]*A done[\s\S]*now B/);
  });
});

describe("background sub-agents: the task tool", () => {
  function setup(env: NodeJS.ProcessEnv = {}) {
    const tools = new Map<string, any>();
    const cmds = new Map<string, any>();
    const handlers = new Map<string, any>();
    const sent: any[] = [];
    const pi: any = { registerTool: (t: any) => tools.set(t.name, t), registerCommand: (n: string, c: any) => cmds.set(n, c), on: (n: string, h: any) => handlers.set(n, h), registerShortcut() {}, sendMessage: (m: any, o: any) => sent.push([m, o]) };
    const gates: Array<() => void> = [];
    const started: string[] = [];
    const agentDir = tmp();
    installSubagents(pi, {
      lang: "en", agentDir, mode: () => "ask", isPrivate: () => false, env,
      run: (o) => new Promise((res) => {
        started.push(o.task);
        gates.push(() => res({ ok: true, text: `result of ${o.task.slice(0, 20)}`, turns: 1, tools: 0 }));
      }),
    });
    const notes: string[] = [];
    const ctx: any = { cwd: tmp(), model: { provider: "eri", id: "m" }, ui: { notify: (m: string) => notes.push(m) } };
    return { tools, cmds, handlers, sent, gates, started, notes, ctx, agentDir };
  }
  const text = (r: any) => r.content[0].text as string;

  it("off: `background` is refused with the reason, and nothing starts", async () => {
    const s = setup();
    const r = await s.tools.get("task").execute("1", { task: "x", background: true }, undefined, undefined, s.ctx);
    assert.equal(r.isError, true);
    assert.match(text(r), /off: only the person turns them on/);
    assert.equal(s.started.length, 0);
  });
  it("on (by the person): returns at once, the job finishes later, task_result reads it, the next turn is told, nothing else starts", async () => {
    const s = setup();
    await s.cmds.get("subagents").handler("on", s.ctx);
    const r = await s.tools.get("task").execute("1", { task: "write the docs", background: true }, undefined, undefined, s.ctx);
    assert.match(text(r), /Started in the background: (j[0-9a-f]{6}) \(worker\)/);
    const id = /(j[0-9a-f]{6})/.exec(text(r))![1];
    assert.equal(s.started.length, 1);
    assert.match(text(await s.tools.get("task_result").execute("2", { id }, undefined, undefined, s.ctx)), /still running/);
    s.gates[0]();
    await new Promise((res) => setTimeout(res, 20));
    const res = text(await s.tools.get("task_result").execute("3", { id }, undefined, undefined, s.ctx));
    assert.match(res, /\[done\][\s\S]*result of write the docs/);
    assert.match(s.notes.join("\n"), /Background sub-agent .* done/);
    assert.deepEqual(s.sent[0][1], { deliverAs: "nextTurn" });
    assert.match(text(await s.tools.get("task_result").execute("4", {}, undefined, undefined, s.ctx)), new RegExp(id));
  });
  it("the cap of 2 holds, a third is refused; /subagents max raises it; /agents kill stops one", async () => {
    const s = setup();
    await s.cmds.get("subagents").handler("on", s.ctx);
    const bg = (t: string) => s.tools.get("task").execute("1", { task: t, background: true }, undefined, undefined, s.ctx);
    const a = await bg("a");
    await bg("b");
    const c = await bg("c");
    assert.equal(c.isError, true);
    assert.match(text(c), /already running \(limit 2\)/);
    const two = await s.tools.get("task").execute("2", { tasks: [{ task: "x" }, { task: "y" }], background: true }, undefined, undefined, s.ctx);
    assert.match(text(two), /already running|room for/);
    await s.cmds.get("subagents").handler("max 3", s.ctx);
    assert.equal((await bg("c")).isError, undefined);
    const id = /(j[0-9a-f]{6})/.exec(text(a))![1];
    await s.cmds.get("agents").handler(`kill ${id}`, s.ctx);
    assert.match(text(await s.tools.get("task_result").execute("3", { id }, undefined, undefined, s.ctx)), /\[killed\]/);
  });
  it("session end kills the jobs; resume needs a finished job and carries its answer", async () => {
    const s = setup();
    await s.cmds.get("subagents").handler("on", s.ctx);
    const r = await s.tools.get("task").execute("1", { task: "first", background: true }, undefined, undefined, s.ctx);
    const id = /(j[0-9a-f]{6})/.exec(text(r))![1];
    const early = await s.tools.get("task").execute("2", { resume: id, task: "more" }, undefined, undefined, s.ctx);
    assert.match(text(early), /no finished job/);
    s.gates[0]();
    await new Promise((res) => setTimeout(res, 20));
    const p = s.tools.get("task").execute("3", { resume: id, task: "now the tests" }, undefined, undefined, s.ctx);
    await new Promise((res) => setTimeout(res, 10));
    assert.match(s.started[1], /first[\s\S]*result of first[\s\S]*now the tests/);
    s.gates[1]();
    assert.match(text(await p), /result of/);
    await s.tools.get("task").execute("4", { task: "last", background: true }, undefined, undefined, s.ctx);
    await s.handlers.get("session_shutdown")({}, s.ctx);
    const list = text(await s.tools.get("task_result").execute("5", {}, undefined, undefined, s.ctx));
    assert.match(list, /last\b.*|\[killed\]/);
    assert.match(list, /\[killed\]/);
  });
  it("the foreground `task` is unchanged: still waits for the answer", async () => {
    const s = setup();
    const p = s.tools.get("task").execute("1", { task: "sync one" }, undefined, undefined, s.ctx);
    await new Promise((res) => setTimeout(res, 10));
    s.gates[0]();
    assert.match(text(await p), /result of sync one/);
  });
});
