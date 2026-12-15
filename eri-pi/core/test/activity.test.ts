// SPDX-License-Identifier: MPL-2.0
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { describe, it } from "node:test";
import { ACTIVITY_STRINGS, IDLE, activityText, fmtElapsed, fmtRate, fmtTok, fmtTokens, reduce, type Activity, type ActivityEvent } from "../src/activity.ts";
import { whoami, doctor } from "../src/commands.ts";
import { repoRoot } from "./util.ts";

function run(events: [number, ActivityEvent][]): Activity {
  return events.reduce((a, [t, e]) => reduce(a, e, t), IDLE);
}

describe("activity", () => {
  it("follows a run: request, first token, writing, tool, next call, end", () => {
    let a = run([
      [1000, { type: "agent_start" }],
      [1800, { type: "message_update", assistantMessageEvent: { type: "thinking_delta" } }],
    ]);
    assert.equal(a.phase, "thinking");
    assert.equal(a.ttftMs, 800);
    a = reduce(a, { type: "message_update", assistantMessageEvent: { type: "text_delta" } }, 2000);
    for (let t = 2100; t <= 3000; t += 100) a = reduce(a, { type: "message_update", assistantMessageEvent: { type: "text_delta" } }, t);
    assert.equal(a.phase, "generating");
    assert.equal(a.tokens + a.thinkTokens, 12);
    assert.equal(activityText(a, 3000, "en"), "Writing · 1 s · 10 tok/s · 12 tok · ttft 0.8 s");
    a = reduce(a, { type: "message_end", message: { role: "assistant", usage: { input: 900, output: 30, cacheRead: 512 } } }, 3000);
    assert.deepEqual(a.last, { input: 900, output: 30, cacheRead: 512 });
    a = reduce(a, { type: "tool_execution_start", toolName: "read" }, 3100);
    assert.equal(activityText(a, 3600, "it"), "Eseguo read · 0.5 s");
    // a nested call (codemode) does not change the line
    assert.equal(reduce(a, { type: "tool_execution_start", toolName: "x", parentToolCallId: "p" }, 3200).tool, "read");
    a = reduce(a, { type: "tool_execution_end" }, 3700);
    assert.equal(a.phase, "requesting");
    assert.equal(a.ttftMs, null);
    a = reduce(a, { type: "agent_end" }, 5000);
    assert.equal(activityText(a, 5000, "it"), null);
    assert.equal(a.last?.output, 30, "the last call survives the end of the run");
  });

  it("shows the approval wait and returns to the tool", () => {
    let a = run([[0, { type: "agent_start" }], [10, { type: "tool_execution_start", toolName: "bash" }]]);
    a = reduce(a, { type: "approval", waiting: true }, 20);
    assert.match(activityText(a, 1020, "it")!, /^Aspetto la tua approvazione · 1 s$/);
    assert.equal(reduce(a, { type: "approval", waiting: false }, 30).phase, "tool");
  });
});

describe("parity with the web (eri-brain-dashboard/js/chat/code.js)", () => {
  it("formats durations, tokens and speeds the same way", async () => {
    const web = (await import(pathToFileURL(join(repoRoot(), "eri-brain-dashboard/js/chat/code.js")).href)) as Record<string, (v: number) => string>;
    for (const ms of [0, 40, 950, 9999, 10000, 59999, 60000, 3_725_000]) assert.equal(fmtElapsed(ms), web.fmtElapsed(ms), `fmtElapsed ${ms}`);
    for (const n of [0, 7, 999, 1000, 1049, 9999, 10000, 45210, 1_250_000, 12_000_000]) {
      assert.equal(fmtTok(n), web.fmtTok(n), `fmtTok ${n}`);
      assert.equal(fmtTokens(n), web.fmtTokens(n), `fmtTokens ${n}`);
    }
    for (const r of [0, 0.44, 4.26, 9.96, 10, 42.4, 120.6]) assert.equal(fmtRate(r), web.fmtRate(r), `fmtRate ${r}`);
  });

  it("uses the web's activity wording", () => {
    for (const lang of ["it", "en"] as const) {
      const web = JSON.parse(readFileSync(join(repoRoot(), `eri-brain-dashboard/locales/${lang}.json`), "utf8")).tab.chat.code.activity;
      for (const [k, v] of Object.entries(ACTIVITY_STRINGS[lang])) assert.equal(v, web[k], `${lang}.${k}`);
    }
  });
});

describe("commands", () => {
  const ep = { baseUrl: "https://a.example.test/v1/code/llm/v1", token: "sbmcp_fake_token_x" };
  const f = (async (url: string | URL) => {
    const u = String(url);
    if (u.endsWith("/v1/me")) return Response.json({ user_id: "alice", display_name: "Alice", token_name: "eri-cli-alice-mac" });
    return Response.json({ data: [{ id: "eri-high" }, { id: "eri-nothink" }] });
  }) as typeof fetch;
  const o = { lang: "en" as const, eriVersion: "1", eriPiVersion: "2", server: "https://a.example.test", endpoint: ep, fetch: f };

  it("/whoami names the person and the token", async () => {
    assert.deepEqual(await whoami(o), { ok: true, text: "Alice (alice) on a.example.test · token «eri-cli-alice-mac»" });
    const rejected = (async () => new Response("{}", { status: 401 })) as typeof fetch;
    assert.match((await whoami({ ...o, fetch: rejected })).text, /eri login/);
  });

  it("/doctor checks the server and the models", async () => {
    const lines = await doctor(o);
    assert.match(lines[0], /^eri 1 · eri-pi 2 · Pi /);
    assert.equal(lines[1], "✓ https://a.example.test · models: 2 (eri-high, eri-nothink)");
    assert.match(lines[2], /^✓ Alice/);
  });
});
