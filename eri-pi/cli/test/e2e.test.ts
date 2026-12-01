// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The built `eri` (cli/dist/main.js) end to end, against a fake
 * OpenAI-compatible endpoint on loopback: version, login, a print-mode turn
 * through the `eri` provider, and the authentication exit codes.
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { eriPiRoot } from "../../core/test/util.ts";
import { startFakeLlm, type FakeLlm } from "./fake-llm.ts";

const TOKEN = "sbmcp_test_device_token_0123456789"; // gitleaks:allow (a fake token for the test)
const PAIR = "sbpair_test_code_0123456789abcdef"; // gitleaks:allow (a fake pairing code)
const home = mkdtempSync(join(tmpdir(), "eri-e2e-"));
let llm: FakeLlm;

before(async () => {
  llm = await startFakeLlm({ token: TOKEN, pairCode: PAIR, models: ["eri-tastiera", "eri-high"], reply: "Ciao! Sono ERI, su Pi." });
});
after(async () => {
  await llm.close();
  rmSync(home, { recursive: true, force: true });
});

function eri(args: string[], opts: { stdin?: string; env?: NodeJS.ProcessEnv } = {}) {
  return new Promise<{ code: number | null; out: string; err: string }>((resolve, reject) => {
    const child = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), ...args], {
      cwd: home,
      env: {
        PATH: process.env.PATH,
        HOME: home,
        PI_OFFLINE: "",
        // Pi must not download tools or reach pi.dev from a test
        PI_SKIP_VERSION_CHECK: "1",
        ...opts.env,
      },
      stdio: ["pipe", "pipe", "pipe"],
    });
    let out = "";
    let err = "";
    child.stdout.on("data", (d: Buffer) => (out += d));
    child.stderr.on("data", (d: Buffer) => (err += d));
    child.on("error", reject);
    const timer = setTimeout(() => child.kill("SIGKILL"), 60_000);
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code, out, err });
    });
    child.stdin.end(opts.stdin ?? "");
  });
}

describe("eri (built)", { timeout: 180_000 }, () => {
  it("--version credits Pi and its licence", async () => {
    const r = await eri(["--version"]);
    assert.equal(r.code, 0);
    assert.match(r.out, /^eri \d+\.\d+\.\d+ \(eri-pi \d+\.\d+\.\d+\) · Pi \d+\.\d+\.\d+ \(MIT, earendil-works\/pi\)\n$/);
  });

  it("-p without a login ends with exit 4 and says how to log in", async () => {
    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 4);
    assert.match(r.err, /eri login/);
  });

  it("login with the «Collega l'app» QR text, then a print-mode turn through the eri provider", async () => {
    const qr = JSON.stringify({ v: 2, server: llm.server, pair: PAIR, name: "ERI" });
    const login = await eri(["login", "--model", "eri-high", "--token-stdin"], { stdin: `${qr}\n` });
    assert.equal(login.code, 0, login.err);
    assert.match(login.out, /2 models, starting with eri-high/);
    assert.ok(!login.out.includes(TOKEN) && !login.err.includes(TOKEN));
    // single use: the same QR does not work twice
    const again = await eri(["login", "--token-stdin"], { stdin: qr });
    assert.equal(again.code, 4);

    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 0, r.err);
    assert.equal(r.out.trim(), "Ciao! Sono ERI, su Pi.");
    const chat = llm.chats.at(-1)!;
    assert.equal(chat.model, "eri-high");
    assert.equal(chat.stream, true);
    assert.equal(llm.auths.at(-1), `Bearer ${TOKEN}`);
  });

  it("ERI_TOKEN wins over the stored login; a rejected token is exit 4", async () => {
    const r = await eri(["-p", "ciao"], { env: { ERI_TOKEN: "ecs1.wrong.token" } });
    assert.equal(r.code, 4);
    assert.match(r.err, /rejects the stored token|rifiuta il token salvato/);
    assert.equal(llm.auths.at(-1), "Bearer ecs1.wrong.token");
  });

  it("a raw OpenAI-compatible endpoint works too (--base-url)", async () => {
    const login = await eri(["login", "--base-url", llm.baseUrl, "--token-stdin"], { stdin: TOKEN });
    assert.equal(login.code, 0, login.err);
    const r = await eri(["-p", "ciao"]);
    assert.equal(r.code, 0, r.err);
    assert.equal(r.out.trim(), "Ciao! Sono ERI, su Pi.");
  });

  it("logout, then print mode asks for a login again", async () => {
    assert.equal((await eri(["logout"])).code, 0);
    assert.equal((await eri(["-p", "ciao"])).code, 4);
  });
});
