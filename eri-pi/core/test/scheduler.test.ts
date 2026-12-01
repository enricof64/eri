// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { DEFAULT_MAX_RUNS, MAX_ACTIVE, Scheduler, installScheduler, msUntilDaily, parseInterval, parseLoop, parseSchedule, type FireCtx, type Timers } from "../src/scheduler.ts";

function clock(start = new Date(2026, 10, 30, 10, 0, 0)) {
  let now = start.getTime();
  const q: Array<{ at: number; fn: () => void; id: number }> = [];
  let n = 0;
  const timers: Timers = {
    set: (fn, ms) => (q.push({ at: now + ms, fn, id: ++n }), n),
    clear: (h) => void q.splice(0, q.length, ...q.filter((x) => x.id !== h)),
    now: () => new Date(now),
  };
  const advance = (ms: number) => {
    const end = now + ms;
    for (;;) {
      q.sort((a, b) => a.at - b.at);
      const next = q[0];
      if (!next || next.at > end) break;
      q.shift();
      now = next.at;
      next.fn();
    }
    now = end;
  };
  return { timers, advance, pending: () => q.length };
}

function fireCtx(over: Partial<FireCtx> = {}) {
  const sent: string[] = [];
  const said: string[] = [];
  const f: FireCtx = { idle: () => true, mode: () => "ask", send: (p) => void sent.push(p), say: (t) => void said.push(t), ...over };
  return { f, sent, said };
}

describe("scheduler: parsing", () => {
  it("intervals and the two commands", () => {
    assert.equal(parseInterval("10m"), 600_000);
    assert.equal(parseInterval("2h"), 7200_000);
    assert.equal(parseInterval("1d"), 86400_000);
    assert.equal(parseInterval("ten"), null);
    assert.deepEqual(parseLoop("10m check the CI"), { kind: "every", ms: 600_000, prompt: "check the CI" });
    assert.equal(parseLoop("30s too fast"), "tooShort");
    assert.equal(parseLoop("2d too slow"), "tooLong");
    assert.equal(parseLoop("10m"), "usage");
    assert.equal(parseLoop("soon x"), "interval");
    assert.deepEqual(parseSchedule("daily 09:30 summarise"), { kind: "daily", hh: 9, mm: 30, prompt: "summarise" });
    assert.equal(parseSchedule("daily 25:00 x"), "time");
    assert.deepEqual(parseSchedule("in 30m remind me"), { kind: "in", ms: 1800_000, prompt: "remind me" });
    assert.equal(parseSchedule("whenever x"), "usage");
  });
  it("the next daily time is today if ahead, else tomorrow", () => {
    const now = new Date(2026, 10, 30, 10, 0, 0);
    assert.equal(msUntilDaily(11, 0, now), 3600_000);
    assert.equal(msUntilDaily(9, 0, now), 23 * 3600_000);
    assert.equal(msUntilDaily(10, 0, now), 24 * 3600_000);
  });
});

describe("scheduler: the engine", () => {
  const make = (over: Partial<FireCtx> = {}, env: NodeJS.ProcessEnv = {}) => {
    const c = clock();
    const fc = fireCtx(over);
    const s = new Scheduler("en", () => fc.f, env, c.timers);
    return { c, fc, s };
  };
  it("a loop sends its prompt on every interval, and stops after the run limit", () => {
    const { c, fc, s } = make({}, { ERI_LOOP_MAX_RUNS: "3" });
    const j = s.start({ kind: "every", ms: 600_000, prompt: "check CI" }) as { id: string };
    c.advance(1_799_999);
    assert.equal(fc.sent.length, 2);
    c.advance(1);
    assert.deepEqual(fc.sent, ["check CI", "check CI", "check CI"]);
    assert.match(fc.said.join("\n"), new RegExp(`${j.id} finished after 3 runs`));
    assert.equal(s.list().length, 0);
    assert.equal(c.pending(), 0, "no timer left");
    c.advance(3600_000);
    assert.equal(fc.sent.length, 3);
    assert.equal(DEFAULT_MAX_RUNS, 24);
  });
  it("at most 3 active; stop frees a place and clears its timer", () => {
    const { c, s } = make();
    for (let i = 0; i < MAX_ACTIVE; i++) assert.equal(typeof s.start({ kind: "every", ms: 600_000, prompt: `p${i}` }), "object");
    assert.match(s.start({ kind: "every", ms: 600_000, prompt: "x" }) as string, /3 already active/);
    assert.equal(s.stop("L1"), true);
    assert.equal(s.stop("L1"), false);
    assert.equal(c.pending(), 2);
    assert.equal(typeof s.start({ kind: "every", ms: 600_000, prompt: "again" }), "object");
    assert.equal(s.stopAll(), 3);
    assert.equal(c.pending(), 0);
  });
  it("a busy agent skips the run (not queued); a one-shot tries again a minute later", () => {
    let idle = false;
    const { c, fc, s } = make({ idle: () => idle });
    s.start({ kind: "every", ms: 600_000, prompt: "loop" });
    s.start({ kind: "in", ms: 600_000, prompt: "once" });
    c.advance(600_000);
    assert.equal(fc.sent.length, 0);
    assert.match(fc.said.join("\n"), /skipping this time/);
    idle = true;
    c.advance(60_000);
    assert.deepEqual(fc.sent, ["once"], "the one-shot ran at the retry; the loop waits for its own turn");
    assert.equal(s.list().length, 1);
    c.advance(600_000);
    assert.deepEqual(fc.sent, ["once", "loop"]);
  });
  it("Bypass stops the schedule instead of running it", () => {
    let mode = "ask";
    const { c, fc, s } = make({ mode: () => mode });
    s.start({ kind: "every", ms: 600_000, prompt: "x" });
    mode = "bypass";
    c.advance(600_000);
    assert.equal(fc.sent.length, 0);
    assert.match(fc.said.join("\n"), /Bypass/);
    assert.equal(s.list().length, 0);
  });
  it("daily runs at the clock time and again the next day", () => {
    const { c, fc, s } = make();
    s.start({ kind: "daily", hh: 11, mm: 0, prompt: "morning" });
    c.advance(3600_000);
    assert.equal(fc.sent.length, 1);
    c.advance(24 * 3600_000);
    assert.equal(fc.sent.length, 2);
  });
});

describe("scheduler: the commands", () => {
  function setup(over: { mode?: string; tui?: boolean } = {}) {
    const cmds = new Map<string, any>();
    const handlers = new Map<string, any>();
    const sent: string[] = [];
    const pi: any = { registerCommand: (n: string, c: any) => cmds.set(n, c), on: (n: string, h: any) => handlers.set(n, h), sendUserMessage: (m: string) => sent.push(m) };
    const c = clock();
    installScheduler(pi, { lang: "en", mode: () => over.mode ?? "ask", timers: c.timers });
    const notes: string[] = [];
    const ctx: any = { mode: over.tui === false ? "print" : "tui", hasUI: over.tui !== false, isIdle: () => true, hasPendingMessages: () => false, ui: { notify: (m: string) => notes.push(m) } };
    return { cmds, handlers, sent, notes, ctx, c };
  }
  it("/loop starts, lists, stops; the prompt goes out as the person's message; session end clears everything", async () => {
    const t = setup();
    await t.cmds.get("loop").handler("10m check the CI", t.ctx);
    assert.match(t.notes[0], /Started L1 every 10m: check the CI \(0\/24\)\. At most 24 runs/);
    await t.cmds.get("loop").handler("", t.ctx);
    assert.match(t.notes[1], /L1 every 10m: check the CI \(0\/24\)/);
    t.c.advance(600_000);
    assert.deepEqual(t.sent, ["check the CI"]);
    await t.cmds.get("loop").handler("stop L1", t.ctx);
    assert.match(t.notes.at(-1)!, /Stopped L1/);
    await t.cmds.get("loop").handler("10m again", t.ctx);
    await t.handlers.get("session_shutdown")({}, t.ctx);
    assert.equal(t.c.pending(), 0);
  });
  it("refused: too short, bad usage, Bypass, no terminal; /schedule works", async () => {
    const t = setup();
    await t.cmds.get("loop").handler("20s fast", t.ctx);
    assert.match(t.notes.at(-1)!, /at least 1m/);
    await t.cmds.get("loop").handler("10m", t.ctx);
    assert.match(t.notes.at(-1)!, /usage: \/loop/);
    await t.cmds.get("schedule").handler("in 5m remind me", t.ctx);
    assert.match(t.notes.at(-1)!, /Started L1 once in 5m: remind me \(0\/1\)\. At most 1 runs/);
    const b = setup({ mode: "bypass" });
    await b.cmds.get("loop").handler("10m x", b.ctx);
    assert.match(b.notes[0], /Bypass/);
    assert.equal(b.c.pending(), 0);
    const h = setup({ tui: false });
    await h.cmds.get("loop").handler("10m x", h.ctx);
    assert.match(h.notes[0], /terminal/);
    assert.equal(h.c.pending(), 0);
  });
  it("the model has no way in: only slash commands are registered, no tool", () => {
    const t = setup();
    assert.deepEqual([...t.cmds.keys()].sort(), ["loop", "schedule"]);
  });
});
