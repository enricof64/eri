// SPDX-License-Identifier: AGPL-3.0-only
/** `eri sync …` and `eri doctor` (SPEC §253): the machine-side controls and the purge. */
import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { readSyncState } from "@enricof64/eri-pi";
import { parseEriArgs } from "../src/args.ts";
import type { Io } from "../src/login.ts";
import { doctorCommand, syncCommand } from "../src/sync-cmd.ts";
import { writeConfig, writeToken } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-sync-cmd-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
const TOKEN = "sbmcp_testdevicetoken0123456789"; // gitleaks:allow (fake)

function io(fetchImpl: typeof fetch, env: NodeJS.ProcessEnv = {}) {
  let out = "";
  let err = "";
  const sink = (f: (s: string) => void) => ({ write: (s: string) => (f(s), true) }) as unknown as NodeJS.WriteStream;
  const x: Io = { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env, fetch: fetchImpl };
  return { x, out: () => out, err: () => err };
}
const server = (calls: string[], enabled = true) =>
  (async (url: string, init: RequestInit = {}) => {
    calls.push(`${init.method ?? "GET"} ${new URL(url).pathname}`);
    const path = new URL(url).pathname;
    const j = (o: unknown) => new Response(JSON.stringify(o), { status: 200 });
    if (path.endsWith("/sync/config")) return j({ enabled });
    if (init.method === "DELETE") return j({ deleted: 3 });
    if (path.endsWith("/models")) return j({ data: [{ id: "eri-nothink" }] });
    if (path === "/v1/me") return j({ user_id: "erin", display_name: "Erin", token_name: "eri-cli-erin-mac" });
    return j({});
  }) as unknown as typeof fetch;

function agent() {
  const dir = mkdtempSync(join(tmp, "a-"));
  writeConfig(dir, { server: "https://eri.example.test", baseUrl: "https://eri.example.test/v1/code/llm/v1" });
  writeToken(dir, TOKEN);
  return dir;
}

describe("arguments", () => {
  it("parses eri sync and eri doctor", () => {
    assert.deepEqual([parseEriArgs(["sync", "pause", "--here"]).command, parseEriArgs(["sync", "pause", "--here"]).sub, parseEriArgs(["sync", "pause", "--here"]).here], ["sync", "pause", true]);
    assert.equal(parseEriArgs(["sync", "enable", "--ci"]).ci, true);
    assert.equal(parseEriArgs(["doctor"]).command, "doctor");
    assert.ok(parseEriArgs(["doctor", "--x"]).error);
    assert.ok(parseEriArgs(["sync", "pause", "extra"]).error);
  });
});

describe("eri sync", () => {
  it("pause, resume, disable, enable change only the local state", async () => {
    const dir = agent();
    const t = io(server([]));
    for (const [sub, key, val] of [["pause", "paused", true], ["resume", "paused", false], ["disable", "disabled", true], ["enable", "optedIn", true]] as const) {
      assert.equal(await syncCommand(sub, {}, dir, "en", t.x, "0.0.0"), 0);
      assert.equal(readSyncState(dir)[key], val, sub);
    }
    assert.equal(await syncCommand("enable", { ci: true }, dir, "en", t.x, "0.0.0"), 0);
    assert.equal(readSyncState(dir).ci, true);
    assert.equal(await syncCommand("nope", {}, dir, "en", t.x, "0.0.0"), 1);
  });

  it("status reports the server's answer and the machine", async () => {
    const dir = agent();
    const t = io(server([], false));
    assert.equal(await syncCommand("status", {}, dir, "en", t.x, "0.0.0"), 0);
    assert.match(t.out(), /Session mirror: off: nothing is sent until you run `eri sync enable`/, "opt-in: off on a fresh machine");
    assert.match(t.out(), /not enabled by the server/);
    await syncCommand("enable", {}, dir, "en", t.x, "0.0.0");
    const t2 = io(server([], true));
    await syncCommand("status", {}, dir, "en", t2.x, "0.0.0");
    assert.match(t2.out(), /Session mirror: on/);
    await syncCommand("disable", {}, dir, "en", t2.x, "0.0.0");
    assert.equal(readSyncState(dir).optedIn, false);
    assert.match(t.out(), /Machine: /);
  });

  it("purge deletes on the server, forgets the local cursors and never re-uploads older events", async () => {
    const dir = agent();
    mkdirSync(join(dir, "sync"));
    writeFileSync(join(dir, "sync", "s.json"), "{}");
    const calls: string[] = [];
    const t = io(server(calls));
    assert.equal(await syncCommand("purge", {}, dir, "en", t.x, "0.0.0"), 0);
    assert.ok(calls.includes("DELETE /v1/code/cli/ingest"));
    assert.match(t.out(), /Deleted 3 sessions/);
    assert.equal(existsSync(join(dir, "sync", "s.json")), false);
    assert.ok((readSyncState(dir).purgedAt ?? 0) > 1e9);
  });

  it("purge without a login, or with the server down, deletes nothing locally", async () => {
    const empty = mkdtempSync(join(tmp, "e-"));
    assert.equal(await syncCommand("purge", {}, empty, "en", io(server([])).x, "0.0.0"), 4);
    const dir = agent();
    const down = io((async () => { throw new Error("down"); }) as unknown as typeof fetch);
    assert.equal(await syncCommand("purge", {}, dir, "en", down.x, "0.0.0"), 1);
    assert.equal(readSyncState(dir).purgedAt, undefined);
  });

  it("--here writes and removes .eri/no-sync in the current folder", async () => {
    const dir = agent();
    const cwd = mkdtempSync(join(tmp, "w-"));
    const old = process.cwd();
    process.chdir(cwd);
    try {
      await syncCommand("pause", { here: true }, dir, "en", io(server([])).x, "0.0.0");
      assert.ok(existsSync(join(cwd, ".eri", "no-sync")));
      await syncCommand("resume", { here: true }, dir, "en", io(server([])).x, "0.0.0");
      assert.equal(existsSync(join(cwd, ".eri", "no-sync")), false);
    } finally {
      process.chdir(old);
    }
  });
});

describe("eri doctor", () => {
  it("checks the server and the mirror, exit 0 when healthy", async () => {
    const dir = agent();
    const t = io(server([]));
    assert.equal(await doctorCommand(dir, "en", t.x, ["config: x"], "0.0.0"), 0);
    assert.match(t.out(), /✓ .*eri-nothink/);
    assert.match(t.out(), /sync: off \(opt-in: eri sync enable\) · server mirrors/);
  });
  it("exit 1 when not logged in", async () => {
    const t = io(server([]));
    assert.equal(await doctorCommand(mkdtempSync(join(tmp, "n-")), "en", t.x, [], "0.0.0"), 1);
    assert.match(t.out(), /✗/);
  });
});
