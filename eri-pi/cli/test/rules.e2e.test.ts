// SPDX-License-Identifier: AGPL-3.0-only
/**
 * The person's own rules, end to end with the built CLI and a fake endpoint:
 * ~/.eri/agent/AGENTS.md reaches the prompt, `commitTrailers` appears only when set,
 * and `.claude/commands/*.md` work as /commands.
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, describe, it } from "node:test";
import { eriPiRoot } from "../../core/test/util.ts";
import { startFakeLlm, type FakeLlm } from "./fake-llm.ts";

const TOKEN = "sbmcp_test_device_token_0123456789"; // gitleaks:allow (a fake token for the test)
const home = mkdtempSync(join(tmpdir(), "eri-rules-"));
const proj = join(home, "proj");
let llm: FakeLlm;

before(async () => {
  llm = await startFakeLlm({ token: TOKEN, models: ["eri-nothink"], reply: "ok." });
  mkdirSync(join(proj, ".claude", "commands"), { recursive: true });
  writeFileSync(join(proj, ".claude", "commands", "ship.md"), "---\ndescription: ship it\n---\nPrepare the release of $ARGUMENTS and list the steps.\n");
});
after(async () => {
  await llm.close();
  rmSync(home, { recursive: true, force: true });
});

function eri(args: string[], stdin = "") {
  return new Promise<{ code: number | null; out: string; err: string }>((resolve, reject) => {
    const child = spawn(process.execPath, [join(eriPiRoot(), "cli/dist/main.js"), ...args], {
      cwd: proj,
      env: { PATH: process.env.PATH, HOME: home, PI_SKIP_VERSION_CHECK: "1" },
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
    child.stdin.end(stdin);
  });
}
const lastChat = () => JSON.stringify(llm.chats.at(-1));

describe("the person's own rules (built eri)", { timeout: 180_000 }, () => {
  it("setup: a raw endpoint login", async () => {
    const r = await eri(["login", "--base-url", llm.baseUrl, "--token-stdin"], TOKEN);
    assert.equal(r.code, 0, r.err);
  });

  it("~/.eri/agent/AGENTS.md is in the prompt; no trailer text unless configured", async () => {
    writeFileSync(join(home, ".eri", "agent", "AGENTS.md"), "My own rule: answer in haiku.\n");
    const r = await eri(["-p", "hello"]);
    assert.equal(r.code, 0, r.err);
    const chat = lastChat();
    assert.match(chat, /My own rule: answer in haiku\./);
    assert.match(chat, /never invent or set a git identity/i);
    assert.doesNotMatch(chat, /Commit message trailers/);
  });

  it("set-trailers adds them to the prompt; clearing removes them", async () => {
    const set = await eri(["profile", "set-trailers", "Reviewed-by: Alice Example", "Tested-with: unit"]);
    assert.equal(set.code, 0, set.err);
    assert.match(set.out, /2/);
    await eri(["-p", "hello"]);
    assert.match(lastChat(), /Commit message trailers[\s\S]*Reviewed-by: Alice Example[\s\S]*Tested-with: unit/);
    const bad = await eri(["profile", "set-trailers", "not a trailer"]);
    assert.equal(bad.code, 1);
    assert.equal((await eri(["profile", "set-trailers"])).code, 0);
    await eri(["-p", "hello"]);
    assert.doesNotMatch(lastChat(), /Commit message trailers/);
  });

  it(".claude/commands/ship.md runs as /ship with its arguments", async () => {
    const r = await eri(["-p", "/ship v2.0"]);
    assert.equal(r.code, 0, r.err);
    assert.match(lastChat(), /Prepare the release of v2\.0 and list the steps\./);
  });
});
