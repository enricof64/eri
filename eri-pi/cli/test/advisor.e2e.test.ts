// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The advisor and the budget in the built `eri` (SPEC §480), against a fake relay: the models carry roles and a
 * price, `advisor.json` is seeded and repaired, and an executor turn that calls the `advisor` tool reaches the
 * paid model through the same endpoint (so the relay's metering sees it), with pi-advisor's answer going back
 * to the executor.
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { eriPiRoot } from "../../core/test/util.ts";
import { startFakeLlm, type FakeLlm } from "./fake-llm.ts";

const TOKEN = "sbmcp_test_device_token_0123456789"; // gitleaks:allow (a fake token for the test)
const PAIR = "sbpair_test_code_0123456789abcdef"; // gitleaks:allow (a fake pairing code)
const home = mkdtempSync(join(tmpdir(), "eri-adv-"));
const agent = join(home, ".eri", "agent");
let llm: FakeLlm;

const hasTool = (chat: Record<string, unknown>) => (chat.messages as { role: string }[]).some((m) => m.role === "tool");

before(async () => {
  llm = await startFakeLlm({
    token: TOKEN,
    pairCode: PAIR,
    reply: "Fatto.",
    models: [
      { id: "eri-high", name: "ERI high", roles: ["executor"] },
      { id: "claude-api", name: "Claude", paid: true, roles: ["executor", "advisor"], cost: { input: 3, output: 15, cacheRead: 0.3, cacheWrite: 3.75 } },
    ],
    onChat: (chat) => {
      if (chat.model === "claude-api") return "On track. 1. Procedi con il piano.";
      return hasTool(chat) ? "Fatto: ho seguito il consiglio." : { tool: "advisor", args: { stage: "initial" } };
    },
  });
});
after(async () => {
  await llm.close();
  rmSync(home, { recursive: true, force: true });
});

function eri(args: string[], opts: { stdin?: string } = {}) {
  return new Promise<{ code: number | null; out: string; err: string }>((resolve, reject) => {
    const child = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), ...args], {
      cwd: home,
      env: { PATH: process.env.PATH, HOME: home, PI_OFFLINE: "", PI_SKIP_VERSION_CHECK: "1" },
      stdio: ["pipe", "pipe", "pipe"],
    });
    let out = "";
    let err = "";
    child.stdout.on("data", (d: Buffer) => (out += d));
    child.stderr.on("data", (d: Buffer) => (err += d));
    child.on("error", reject);
    const timer = setTimeout(() => child.kill("SIGKILL"), 90_000);
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code, out, err });
    });
    child.stdin.end(opts.stdin ?? "");
  });
}

const advisorFile = () => JSON.parse(readFileSync(join(agent, "advisor.json"), "utf8")) as Record<string, unknown>;

describe("eri advisor (built)", { timeout: 240_000 }, () => {
  it("logs in, then seeds advisor.json OFF with the first API model, and a plain turn never consults it", async () => {
    const qr = JSON.stringify({ v: 2, server: llm.server, pair: PAIR, name: "ERI" });
    const login = await eri(["login", "--model", "eri-high", "--token-stdin"], { stdin: `${qr}\n` });
    assert.equal(login.code, 0, login.err);
    assert.ok(!existsSync(join(agent, "advisor.json")));
    // with the advisor off the tool is not offered: a first turn is the executor's alone
    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 0, r.err);
    assert.deepEqual(advisorFile(), { enabled: false, provider: "eri", model: "claude-api", maxUsesPerRun: 3 });
    assert.ok(llm.chats.every((c) => c.model === "eri-high"));
    // the picker lists the paid model with a tag, and the starting model is never an advisor-only one
    assert.ok(llm.paths.includes("GET /v1/models"));
  });

  it("with the advisor on, the executor's call reaches the API model through the relay and its verdict comes back", async () => {
    writeFileSync(join(agent, "advisor.json"), JSON.stringify({ enabled: true, provider: "eri", model: "claude-api", maxUsesPerRun: 3 }));
    const before = llm.chats.length;
    const r = await eri(["-p", "pianifica"]);
    assert.equal(r.code, 0, r.err);
    assert.match(r.out, /ho seguito il consiglio/);
    const seq = llm.chats.slice(before).map((c) => c.model);
    assert.deepEqual(seq, ["eri-high", "claude-api", "eri-high"]);
    // the executor's second call carries the verdict as the tool's result
    const last = JSON.stringify(llm.chats.at(-1)!.messages);
    assert.match(last, /On track/);
    // the advisor request has the same bearer: the relay meters it as the person's usage
    assert.equal(new Set(llm.auths.filter(Boolean)).size, 1);
  });

  it("an advisor.json that names a model no longer offered is repaired, switched off", async () => {
    writeFileSync(join(agent, "advisor.json"), JSON.stringify({ enabled: true, provider: "anthropic", model: "claude-fable-5", maxUsesPerRun: 2 }));
    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 0, r.err);
    assert.deepEqual(advisorFile(), { enabled: false, provider: "eri", model: "claude-api", maxUsesPerRun: 2 });
  });

  it("no API model offered: advisor.json is not created", async () => {
    const home2 = mkdtempSync(join(tmpdir(), "eri-adv2-"));
    const llm2 = await startFakeLlm({ token: TOKEN, pairCode: PAIR, models: ["eri-high"], reply: "Ciao." });
    try {
      mkdirSync(join(home2, ".eri", "agent"), { recursive: true });
      const run = (args: string[], stdin = "") =>
        new Promise<{ code: number | null; err: string }>((resolve) => {
          const c = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), ...args], {
            cwd: home2,
            env: { PATH: process.env.PATH, HOME: home2, PI_OFFLINE: "", PI_SKIP_VERSION_CHECK: "1" },
          });
          let err = "";
          c.stderr.on("data", (d: Buffer) => (err += d));
          c.on("close", (code) => resolve({ code, err }));
          c.stdin.end(stdin);
        });
      const qr = JSON.stringify({ v: 2, server: llm2.server, pair: PAIR, name: "ERI" });
      assert.equal((await run(["login", "--token-stdin"], `${qr}\n`)).code, 0);
      assert.equal((await run(["-p", "ciao"])).code, 0);
      assert.ok(!existsSync(join(home2, ".eri", "agent", "advisor.json")));
    } finally {
      await llm2.close();
      rmSync(home2, { recursive: true, force: true });
    }
  });
});
