// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri login --local` and a run with no ERI server at all, end to end against a
 * fake OpenAI-compatible endpoint; and `eri -p "…"` with a stdin pipe that stays
 * open and silent (it used to hang).
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { eriPiRoot } from "../../core/test/util.ts";
import { printWithPromptArg } from "../src/stdin.ts";
import { startFakeLlm, type FakeLlm } from "./fake-llm.ts";

const home = mkdtempSync(join(tmpdir(), "eri-local-"));
let llm: FakeLlm;

before(async () => {
  // Pi sends the dummy key "local" as the bearer: the fake accepts exactly that
  llm = await startFakeLlm({ token: "local", models: ["qwen-test", "other"], reply: "Locale ok." });
});
after(async () => {
  await llm.close();
  rmSync(home, { recursive: true, force: true });
});

function eri(args: string[], opts: { stdin?: string | null; env?: NodeJS.ProcessEnv; timeout?: number } = {}) {
  return new Promise<{ code: number | null; out: string; err: string; ms: number }>((resolve, reject) => {
    const t0 = Date.now();
    const child = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), ...args], {
      cwd: home,
      env: { PATH: process.env.PATH, HOME: home, PI_OFFLINE: "", PI_SKIP_VERSION_CHECK: "1", ...opts.env },
      stdio: ["pipe", "pipe", "pipe"],
    });
    let out = "";
    let err = "";
    child.stdout.on("data", (d: Buffer) => (out += d));
    child.stderr.on("data", (d: Buffer) => (err += d));
    child.on("error", reject);
    const timer = setTimeout(() => child.kill("SIGKILL"), opts.timeout ?? 60_000);
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code, out, err, ms: Date.now() - t0 });
    });
    // null = leave the pipe open and silent
    if (opts.stdin !== null) child.stdin.end(opts.stdin ?? "");
  });
}

describe("eri without an ERI server", { timeout: 180_000 }, () => {
  it("-p with nothing configured is still exit 4", async () => {
    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 4);
    assert.match(r.err, /eri login/);
  });

  it("login --local rejects a model the server does not have, and an unreachable server", async () => {
    const bad = await eri(["login", "--local", "--base-url", llm.baseUrl, "--model", "nope"]);
    assert.equal(bad.code, 1);
    assert.match(bad.err, /qwen-test/);
    const down = await eri(["login", "--local", "--base-url", "http://127.0.0.1:9/v1"]);
    assert.equal(down.code, 1);
    assert.match(down.err, /127\.0\.0\.1:9/);
  });

  it("login --local writes models.json and eri.json; -p then runs with no flags and no token", async () => {
    const login = await eri(["login", "--local", "--base-url", llm.baseUrl, "--model", "qwen-test"]);
    assert.equal(login.code, 0, login.err);
    const models = JSON.parse(readFileSync(join(home, ".eri/agent/models.json"), "utf8"));
    assert.equal(models.providers.local.baseUrl, llm.baseUrl);
    assert.deepEqual(models.providers.local.models, [{ id: "qwen-test" }]);
    assert.ok(!existsSync(join(home, ".eri/agent/eri-credentials.json")));
    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 0, r.err);
    assert.equal(r.out.trim(), "Locale ok.");
    assert.equal(llm.chats.at(-1)!.model, "qwen-test");
    // a second login picks the first model by itself and keeps the other entries
    await eri(["login", "--local", "--base-url", llm.baseUrl]);
    const again = JSON.parse(readFileSync(join(home, ".eri/agent/models.json"), "utf8"));
    assert.deepEqual(again.providers.local.models.map((m: { id: string }) => m.id), ["qwen-test"]);
    const doc = await eri(["doctor"], { env: { ERI_NO_SYNC: "1" } });
    assert.match(doc.out, /✓ (local|locale): qwen-test/);
    assert.equal(doc.code, 0, doc.out);
  });

  it("-p with a prompt and a stdin pipe that stays open and silent does not hang", async () => {
    const r = await eri(["-p", "ciao"], { stdin: null, env: { ERI_STDIN_WAIT_MS: "400" }, timeout: 40_000 });
    assert.equal(r.code, 0, r.err);
    assert.equal(r.out.trim(), "Locale ok.");
    assert.match(r.err, /stdin/);
  });

  it("-p with piped data still sends it with the prompt", async () => {
    const r = await eri(["-p", "riassumi"], { stdin: "DATI-DAL-PIPE\n" });
    assert.equal(r.code, 0, r.err);
    assert.match(JSON.stringify(llm.chats.at(-1)), /DATI-DAL-PIPE/);
  });
});

describe("printWithPromptArg", () => {
  it("true only for print mode with a prompt (or @file) that is not an option's value", () => {
    assert.equal(printWithPromptArg(["-p", "ciao"]), true);
    assert.equal(printWithPromptArg(["--print", "--model", "x", "@notes.md"]), true);
    assert.equal(printWithPromptArg(["-p"]), false);
    assert.equal(printWithPromptArg(["-p", "--model", "x"]), false);
    assert.equal(printWithPromptArg(["ciao"]), false);
    assert.equal(printWithPromptArg(["-p", "--", "ciao"]), true);
  });
});
