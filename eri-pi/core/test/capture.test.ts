// SPDX-License-Identifier: AGPL-3.0-only
/**
 * QuERI session capture (SPEC §810), against a fake server and a fake Pi API. Secrets are built at run time.
 */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { Capture, installCapture, makeEvent, optedOut, redact, redactCommand, scopedPath } from "../src/capture.ts";

const KEY = ["sk", "-", "Ab12".repeat(6)].join("");
const TOKEN = ["ecs1", "canary", "x".repeat(20)].join("_");

function server(offered = true) {
  const calls: { path: string; body: any }[] = [];
  const f = (async (url: string | URL, init?: RequestInit) => {
    const u = new URL(String(url));
    if (init?.method === "POST") calls.push({ path: u.pathname, body: JSON.parse(String(init.body)) });
    if (u.pathname === "/v1/code/cli/capture" && !offered) return new Response("{}", { status: 404 });
    return Response.json({ ok: true });
  }) as typeof fetch;
  return { f, calls };
}

function fakePi() {
  const h = new Map<string, ((e: any, c: any) => any)[]>();
  return { api: { on: (n: string, fn: (e: any, c: any) => any) => void h.set(n, [...(h.get(n) ?? []), fn]) } as any,
    fire: async (n: string, e: any, c: any = {}) => { for (const fn of h.get(n) ?? []) await fn(e, c); } };
}

describe("capture", () => {
  it("redacts secrets and personal data before anything leaves", () => {
    const out = redact(`use ${KEY} and mail jane${"@"}example.org on 10.1.2.3, db_password = hunter22222`);
    assert.ok(!out.includes(KEY) && !out.includes("hunter22222") && !out.includes("jane"));
    assert.ok(out.includes("[redacted:api-key]") && out.includes("[redacted:email]") && out.includes("[redacted:ipv4]"));
  });

  it("redacts the newer classes and shell commands harder", () => {
    const b = "a".repeat(12);
    const out = redact(["Authorization: Basic " + "dXNlcjpwYXNz".repeat(2), "hf_" + b, "npm_" + b, "glpat-" + b, "sk-ant-" + "d".repeat(9), "https://x.test/a?api_key=" + "e".repeat(8)].join(" "));
    for (const frag of ["dXNlcjpwYXNz", "hf_" + b, "npm_" + b, "glpat-" + b, "d".repeat(9), "e".repeat(8)]) assert.ok(!out.includes(frag), frag);
    const cmd = redactCommand("TOKEN_X=" + "z".repeat(6) + " mysql -p" + "f".repeat(6) + " curl https://h.test/" + "Qq1".repeat(14));
    assert.ok(!cmd.includes("zzzzzz") && !cmd.includes("ffffff") && !cmd.includes("Qq1Qq1Qq1Qq1"));
  });

  it("redacts JSON keys and more token shapes, and stays fast on pathological input", () => {
    const out = redact(`{"password": "x", "api_key":"abc"} sk_live_${"a".repeat(24)} SG.${"c".repeat(20)}.${"d".repeat(20)}`);
    for (const frag of ['"x"', '"abc"', "a".repeat(24), "c".repeat(20)]) assert.ok(!out.includes(frag), frag);
    const t0 = Date.now();
    redact("a-".repeat(150000));
    redact("https://" + "a:".repeat(150000));
    assert.ok(Date.now() - t0 < 8000);
    const e = makeEvent("tool", "", "Edit sk_live_" + "z".repeat(24), ["p/" + "sk-" + "Qq7w".repeat(6)]);
    assert.ok(!JSON.stringify(e).includes("zzzzzzzzzz") && !JSON.stringify(e).includes("Qq7wQq7w"));
  });

  it("normalises before redacting (full-width and zero-width keys) and covers the third-review shapes", () => {
    const full = [..."sk-" + "Ab12".repeat(6)].map((c) => (c >= "!" && c <= "~" ? String.fromCharCode(c.charCodeAt(0) + 0xfee0) : c)).join("");
    const e = makeEvent("prompt", `key ${full} and sk-Zz9y\u200bZz9yZz9yZz9yZz9yZz9y`);
    assert.ok(!e.text.includes("Ab12") && !e.text.includes("Zz9y"), e.text);
    const out = redact(['{"Authorization": "Basic ' + "dXNlcjpwYXNz".repeat(2) + '"}', "postgres://user:pa/ss@db.host/x", "x".repeat(60) + "_password: 'abc12345'"].join(" "));
    for (const frag of ["dXNlcjpwYXNz", "pa/ss", "abc12345"]) assert.ok(!out.includes(frag), frag);
  });

  it("opt-out by file, parent folder and env", () => {
    const d = mkdtempSync(join(tmpdir(), "cap-"));
    mkdirSync(join(d, "a", "b"), { recursive: true });
    assert.equal(optedOut(join(d, "a", "b"), {}), false);
    writeFileSync(join(d, ".nobrain"), "");
    assert.equal(optedOut(join(d, "a", "b"), {}), true);
    assert.equal(optedOut(tmpdir(), { ERI_CAPTURE: "off" }), true);
  });

  it("never records a path outside the project, nor what was done to a secret file", async () => {
    const d = mkdtempSync(join(tmpdir(), "cap-"));
    assert.equal(scopedPath("/etc/hosts", d), "<outside>");
    const s = server();
    const c = new Capture({ server: "https://assist.example.test", token: TOKEN, fetch: s.f }, "q-1", "demo", d);
    c.addTool("Edit", { file_path: join(d, ".env"), new_string: "A=1" });
    c.addTool("Bash", { command: `echo ${KEY}` });
    await c.flush();
    const ev = s.calls[0].body.events;
    assert.equal(ev[0].text, "");
    assert.ok(!JSON.stringify(ev).includes(KEY));
  });

  it("stays off when the server does not offer the window; sends a close for a real session only", async () => {
    const d = mkdtempSync(join(tmpdir(), "cap-"));
    const off = server(false);
    const p1 = fakePi();
    installCapture(p1.api, { server: "https://assist.example.test", token: TOKEN, fetch: off.f, env: {} });
    await p1.fire("session_start", {}, { cwd: d });
    await p1.fire("before_agent_start", { prompt: "hello" });
    await p1.fire("agent_end", { messages: [] });
    assert.equal(off.calls.length, 0);

    const on = server();
    const p2 = fakePi();
    installCapture(p2.api, { server: "https://assist.example.test", token: TOKEN, fetch: on.f, env: {} });
    await p2.fire("session_start", {}, { cwd: d });
    for (let i = 0; i < 3; i++) {
      await p2.fire("before_agent_start", { prompt: `task ${i}` });
      await p2.fire("agent_end", { messages: [{ role: "assistant", content: `done ${i}` }] });
    }
    await p2.fire("session_shutdown", {});
    assert.ok(on.calls.some((c) => c.path.endsWith("/events")));
    assert.equal(on.calls.filter((c) => c.path.endsWith("/end")).length, 1);
    assert.ok(on.calls.every((c) => !("summary" in c.body) && !("user_id" in c.body)));
  });

  it("a trivial session gets no close; a dead server is silent", async () => {
    const d = mkdtempSync(join(tmpdir(), "cap-"));
    const s = server();
    const c = new Capture({ server: "https://assist.example.test", token: TOKEN, fetch: s.f }, "q-2", "demo", d);
    c.add(makeEvent("prompt", "hi"));
    await c.end();
    assert.equal(s.calls.filter((x) => x.path.endsWith("/end")).length, 0);
    const dead = new Capture({ server: "https://assist.example.test", token: TOKEN, fetch: (async () => { throw new Error("down"); }) as typeof fetch }, "q-3", "demo", d);
    dead.add(makeEvent("prompt", "hi"));
    await dead.end();
  });
});
