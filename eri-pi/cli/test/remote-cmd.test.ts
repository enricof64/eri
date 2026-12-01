// SPDX-License-Identifier: AGPL-3.0-only
/** `eri remote …` (SPEC §580): off by default, typed confirmation, refused without a terminal or with ERI_TOKEN. */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { readRemoteState, writeSyncState, readSyncState } from "@enricof64/eri-pi";
import { parseEriArgs } from "../src/args.ts";
import type { Io } from "../src/login.ts";
import { remoteCommand } from "../src/remote-cmd.ts";
import { writeConfig, writeToken } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-remote-cmd-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
const TOKEN = "sbmcp_testdevicetoken0123456789"; // gitleaks:allow (fake)
const SECRET = "ecm1.fakesecretfakesecretfakesecret0123"; // gitleaks:allow (fake)

function io(fetchImpl: typeof fetch, tty = true, env: NodeJS.ProcessEnv = {}) {
  let out = "";
  let err = "";
  const sink = (f: (s: string) => void) => ({ write: (s: string) => (f(s), true), isTTY: tty }) as unknown as NodeJS.WriteStream;
  const stdin = Object.assign(new PassThrough(), { isTTY: tty }) as unknown as NodeJS.ReadStream;
  const x: Io & { envToken?: string | null } = { stdin, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env, fetch: fetchImpl };
  return { x, out: () => out, err: () => err };
}
function server(calls: string[], opts: { enabled?: boolean; arm?: number } = {}) {
  return (async (url: string, init: RequestInit = {}) => {
    const path = new URL(url).pathname;
    calls.push(`${init.method ?? "GET"} ${path}`);
    const j = (o: unknown, status = 200) => new Response(JSON.stringify(o), { status });
    if (path.endsWith("/remote/config")) return opts.enabled === false ? j({ enabled: false }) : j({ enabled: true });
    if (path.endsWith("/remote/arm")) return opts.arm ? j({}, opts.arm) : j({ machine_id: "m_abc", secret: SECRET });
    return j({});
  }) as unknown as typeof fetch;
}
function agent() {
  const dir = mkdtempSync(join(tmp, "a-"));
  writeConfig(dir, { server: "https://eri.example.test", baseUrl: "https://eri.example.test/v1/code/llm/v1" });
  writeToken(dir, TOKEN);
  return dir;
}
const yes = async () => "yes";
const no = async () => "no";

describe("eri remote", () => {
  it("parses a sub-command and nothing else (no --yes)", () => {
    assert.equal(parseEriArgs(["remote", "enable"]).sub, "enable");
    assert.equal(parseEriArgs(["remote", "enable", "--yes"]).error, "--yes");
    assert.equal(parseEriArgs(["remote"]).command, "remote");
  });

  it("is off by default, and `status` says so", async () => {
    const dir = agent();
    const t = io(server([]));
    assert.equal(await remoteCommand("status", dir, "en", t.x), 0);
    assert.match(t.out(), /off/);
    assert.equal(readRemoteState(dir).enabled, false);
  });

  it("enable asks for a typed «yes», stores the machine secret 0600 and never prints it", async () => {
    const dir = agent();
    const calls: string[] = [];
    const t = io(server(calls));
    assert.equal(await remoteCommand("enable", dir, "en", t.x, yes), 0);
    const st = readRemoteState(dir);
    assert.equal(st.enabled, true);
    assert.equal(st.secret, SECRET);
    assert.equal(statSync(join(dir, "remote.json")).mode & 0o777, 0o600);
    assert.ok(!t.out().includes(SECRET) && !t.err().includes(SECRET));
    assert.match(t.out(), /first answer wins|prima risposta/);
    assert.ok(calls.includes("POST /v1/code/cli/remote/arm"));
  });

  it("anything but yes, no terminal, ERI_TOKEN, no login, server off or mirror disabled: nothing is armed", async () => {
    const dir = agent();
    const calls: string[] = [];
    assert.notEqual(await remoteCommand("enable", dir, "en", io(server(calls)).x, no), 0);
    assert.notEqual(await remoteCommand("enable", dir, "en", io(server(calls), false).x, yes), 0, "no tty");
    const ci = io(server(calls));
    ci.x.envToken = "sbmcp_fromenv";
    assert.notEqual(await remoteCommand("enable", dir, "en", ci.x, yes), 0, "ERI_TOKEN");
    assert.notEqual(await remoteCommand("enable", mkdtempSync(join(tmp, "e-")), "en", io(server(calls)).x, yes), 0, "no login");
    assert.notEqual(await remoteCommand("enable", dir, "en", io(server(calls, { enabled: false })).x, yes), 0, "server off");
    assert.notEqual(await remoteCommand("enable", dir, "en", io(server(calls, { arm: 403 })).x, yes), 0, "revoked");
    writeSyncState(dir, { ...readSyncState(dir, {}), disabled: true });
    assert.notEqual(await remoteCommand("enable", dir, "en", io(server(calls)).x, yes), 0, "mirror off");
    assert.equal(readRemoteState(dir).enabled, false);
    assert.ok(!calls.includes("POST /v1/code/cli/remote/arm") || calls.filter((c) => c.endsWith("/arm")).length === 1, "only the revoked attempt reached arm");
  });

  it("disable disarms on the server and forgets the secret", async () => {
    const dir = agent();
    const calls: string[] = [];
    await remoteCommand("enable", dir, "en", io(server(calls)).x, yes);
    assert.equal(await remoteCommand("disable", dir, "en", io(server(calls)).x), 0);
    assert.ok(calls.includes("POST /v1/code/cli/remote/disarm"));
    const st = readRemoteState(dir);
    assert.equal(st.enabled, false);
    assert.equal(st.secret, undefined);
  });
});

describe("eri remote pair (SPEC §677)", () => {
  const KEY = Buffer.alloc(32, 7).toString("base64");
  it("shows the fingerprint, pins only on a typed yes, and says the environment flag is still needed", async () => {
    const dir = agent();
    const t = io(server([]));
    assert.equal(await remoteCommand("pair", dir, "en", t.x, yes, KEY), 0);
    assert.match(t.out(), /Fingerprint:\n {2}([0-9a-f]{4} ){7}[0-9a-f]{4}/);
    assert.match(t.out(), /ERI_REMOTE_APPROVALS=1/);
    assert.equal(statSync(join(dir, "remote-key.json")).mode & 0o777, 0o600);
    const s = io(server([]));
    await remoteCommand("status", dir, "en", s.x);
    assert.match(s.out(), /Approvals from the phone: key .*off/);
    const on = io(server([]), true, { ERI_REMOTE_APPROVALS: "1" });
    await remoteCommand("status", dir, "en", on.x);
    assert.match(on.out(), /key .*\(on\)/);
    assert.equal(await remoteCommand("unpair", dir, "en", io(server([])).x), 0);
    const after = io(server([]));
    await remoteCommand("status", dir, "en", after.x);
    assert.match(after.out(), /no key pinned/);
  });
  it("refuses a bad key, a «no», no terminal and ERI_TOKEN", async () => {
    const dir = agent();
    assert.equal(await remoteCommand("pair", dir, "en", io(server([])).x, yes, "not-a-key"), 1);
    assert.equal(await remoteCommand("pair", dir, "en", io(server([])).x, no, KEY), 1);
    assert.equal(await remoteCommand("pair", dir, "en", io(server([]), false).x, yes, KEY), 1);
    const viaEnv = io(server([]));
    viaEnv.x.envToken = "x";
    assert.equal(await remoteCommand("pair", dir, "en", viaEnv.x, yes, KEY), 1);
    assert.equal(parseEriArgs(["remote", "pair", KEY]).words?.[0], KEY);
  });
});

describe("eri remote log", () => {
  it("says so when empty, then lists what arrived, newest last", async () => {
    const dir = agent();
    const t = io(server([]));
    assert.equal(await remoteCommand("log", dir, "en", t.x), 0);
    assert.match(t.out(), /No remote command logged/);
    const { appendRemoteLog } = await import("@enricof64/eri-pi");
    appendRemoteLog(dir, { ts: 1_800_000_000, session: "sess-12345678", cmd: "answer", detail: "q_x", decision: "allow", result: "done" });
    const t2 = io(server([]));
    assert.equal(await remoteCommand("log", dir, "en", t2.x), 0);
    assert.match(t2.out(), /answer "q_x" · allow · done/);
    assert.match(t2.out(), /sess-123/);
  });
});
