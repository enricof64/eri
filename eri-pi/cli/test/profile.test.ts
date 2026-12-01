// SPDX-License-Identifier: AGPL-3.0-only
/** Profiles (SPEC §484): several servers, people and spaces on one machine, never mixed in a session. */
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import type { Io } from "../src/login.ts";
import { profileCommand } from "../src/profile-cmd.ts";
import { run } from "../src/run.ts";
import {
  activeProfile,
  deleteToken,
  listProfiles,
  ROLE_NAMES,
  parseRoles,
  readConfig,
  readToken,
  setActive,
  useProfile,
  writeConfig,
  writeToken,
} from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-profile-"));
after(() => {
  useProfile(null);
  rmSync(tmp, { recursive: true, force: true });
});
const T_DEFAULT = "sbmcp_defaulttoken0123456789"; // gitleaks:allow (fake)
const T_WORK = "sbmcp_worktoken0123456789ab"; // gitleaks:allow (fake)
let n = 0;
const fresh = () => mkdtempSync(join(tmp, `d${++n}-`));

function io(env: NodeJS.ProcessEnv = {}) {
  let out = "";
  let err = "";
  const sink = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true), isTTY: false }) as unknown as NodeJS.WriteStream;
  const x = { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env, envToken: null as string | null } as Io & { envToken: string | null };
  return { x, out: () => out, err: () => err };
}
const P = (o: Parameters<typeof profileCommand>[0]) => o;

describe("the store", () => {
  it("keeps an earlier eri's files working: the default profile is the top level", () => {
    const dir = fresh();
    writeFileSync(join(dir, "eri.json"), JSON.stringify({ server: "https://a.example.test", model: "m" }));
    writeFileSync(join(dir, "eri-credentials.json"), JSON.stringify({ token: T_DEFAULT }), { mode: 0o600 });
    useProfile(null);
    assert.equal(activeProfile(dir), "default");
    assert.equal(readConfig(dir).server, "https://a.example.test");
    assert.equal(readToken(dir), T_DEFAULT);
    assert.deepEqual(listProfiles(dir), ["default"]);
  });

  it("a named profile has its own server, space and token, in a 0600 file, and the default is untouched", () => {
    const dir = fresh();
    useProfile(null);
    writeConfig(dir, { server: "https://a.example.test" });
    writeToken(dir, T_DEFAULT);
    writeConfig(dir, { server: "https://work.example.test", space: "ws_W" }, "work");
    writeToken(dir, T_WORK, "work");
    assert.equal(statSync(join(dir, "eri-credentials.json")).mode & 0o077, 0);
    assert.equal(readToken(dir), T_DEFAULT);
    assert.equal(readToken(dir, "work"), T_WORK);
    assert.equal(readConfig(dir, "work").space, "ws_W");
    assert.equal(readConfig(dir).space, undefined);
    useProfile("work");
    assert.equal(readConfig(dir).server, "https://work.example.test");
    assert.equal(readToken(dir), T_WORK);
    assert.ok(!readFileSync(join(dir, "eri.json"), "utf8").includes("sbmcp_"), "no token in the config file");
    deleteToken(dir);
    assert.equal(readToken(dir), null);
    assert.equal(readToken(dir, "default"), T_DEFAULT, "logging out of one profile leaves the other");
    useProfile(null);
  });

  it("moving a profile to another server drops the personal switch, the confirmation and the space", () => {
    const dir = fresh();
    useProfile(null);
    writeConfig(dir, { server: "https://a.example.test", brainPersonal: true, personalConfirmed: true, space: "ws_A" });
    writeConfig(dir, { server: "https://a.example.test", model: "m2" });
    assert.deepEqual(readConfig(dir), { server: "https://a.example.test", model: "m2", brainPersonal: true, personalConfirmed: true, space: "ws_A" });
    writeConfig(dir, { server: "https://b.example.test" });
    assert.deepEqual(readConfig(dir), { server: "https://b.example.test", model: "m2" });
  });

  it("`active` selects, an unknown `active` falls back to the default", () => {
    const dir = fresh();
    useProfile(null);
    writeConfig(dir, { server: "https://w.example.test" }, "work");
    setActive(dir, "work");
    assert.equal(activeProfile(dir), "work");
    writeFileSync(join(dir, "eri.json"), JSON.stringify({ active: "gone", server: "https://a.example.test" }));
    assert.equal(activeProfile(dir), "default");
  });
});

describe("eri profile", () => {
  it("parses", () => {
    const a = parseEriArgs(["profile", "add", "work", "--server", "https://w.example.test", "--space", "ws_W"]);
    assert.deepEqual([a.command, a.sub, a.profileName, a.profileServer, a.space], ["profile", "add", "work", "https://w.example.test", "ws_W"]);
    assert.equal(parseEriArgs(["--profile", "work", "-p", "x"]).profile, "work");
    assert.ok(parseEriArgs(["--profile", "Bad Name"]).error);
  });

  it("add, list, use, rm", () => {
    const dir = fresh();
    useProfile(null);
    writeConfig(dir, { server: "https://a.example.test" });
    const a = io();
    assert.equal(profileCommand(P({ sub: "add", name: "work", server: "https://w.example.test/", space: "ws_W" }), dir, "en", a.x), 0);
    assert.match(a.out(), /eri login --profile work/);
    assert.equal(readConfig(dir, "work").server, "https://w.example.test");
    assert.equal(profileCommand(P({ sub: "add", name: "work" }), dir, "en", io().x), 1, "exists");
    assert.equal(profileCommand(P({ sub: "add", name: "default" }), dir, "en", io().x), 1, "reserved");
    assert.equal(profileCommand(P({ sub: "add", name: "x", server: "http://insecure.example.test" }), dir, "en", io().x), 1, "https only");
    assert.equal(profileCommand(P({ sub: "add", name: "Bad" }), dir, "en", io().x), 1);
    writeToken(dir, T_WORK, "work");
    const l = io();
    profileCommand(P({ sub: "use", name: "work" }), dir, "en", l.x);
    const l2 = io();
    profileCommand(P({ sub: "list" }), dir, "en", l2.x);
    assert.match(l2.out(), /^  default\s+a\.example\.test\s+not logged in\n\* work\s+w\.example\.test\s+ws_W\s+logged in\n$/);
    assert.ok(!l2.out().includes("sbmcp_"));
    assert.equal(profileCommand(P({ sub: "use", name: "nope" }), dir, "en", io().x), 1);
    const r = io();
    assert.equal(profileCommand(P({ sub: "rm", name: "work" }), dir, "en", r.x), 1, "a live token needs --yes (or a logout first)");
    assert.equal(readToken(dir, "work"), T_WORK);
    assert.equal(profileCommand(P({ sub: "rm", name: "work", yes: true }), dir, "en", io().x), 0);
    assert.deepEqual(listProfiles(dir), ["default"]);
    assert.equal(readToken(dir, "work"), null);
    assert.equal(activeProfile(dir), "default", "removing the active profile falls back to the default");
    assert.equal(profileCommand(P({ sub: "rm", name: "default" }), dir, "en", io().x), 1);
  });
});

describe("a run uses one profile", () => {
  function setup() {
    const dir = fresh();
    useProfile(null);
    writeConfig(dir, { server: "https://a.example.test", baseUrl: "https://a.example.test/v1/code/llm/v1" });
    writeToken(dir, T_DEFAULT);
    writeConfig(dir, { server: "https://w.example.test", baseUrl: "https://w.example.test/v1/code/llm/v1", space: "ws_W" }, "work");
    writeToken(dir, T_WORK, "work");
    return dir;
  }
  async function go(dir: string, argv: string[], env: NodeJS.ProcessEnv = {}) {
    const seen: { args: string[]; token: string | undefined } = { args: [], token: undefined };
    const t = io({ PI_CODING_AGENT_DIR: dir, ...env });
    const code = await run(argv, {
      ...t.x,
      piMain: (async (args: string[], opts?: { extensionFactories?: unknown[] }) => {
        seen.args = args;
        seen.token = JSON.stringify(opts ?? {}).length ? "ran" : undefined;
      }) as never,
    });
    return { code, seen, t };
  }

  it("--profile picks the profile's server and keeps its sessions in its own folder", async () => {
    const dir = setup();
    const w = await go(dir, ["--offline", "-p", "hi", "--profile", "work"]);
    assert.equal(w.code, 0);
    const i = w.seen.args.indexOf("--session-dir");
    assert.ok(i >= 0 && w.seen.args[i + 1] === join(dir, "sessions-work"));
    const d = await go(dir, ["--offline", "-p", "hi"]);
    assert.ok(!d.seen.args.includes("--session-dir"), "the default profile keeps its place: nothing changes for it");
    const own = await go(dir, ["--offline", "-p", "hi", "--profile", "work"], { ERI_CODING_AGENT_SESSION_DIR: "/elsewhere" });
    assert.ok(!own.seen.args.includes("--session-dir"), "a session dir the person set is respected");
  });

  it("ERI_PROFILE works, an unknown profile stops the run, and `active` is the default choice", async () => {
    const dir = setup();
    const e = await go(dir, ["--offline", "-p", "hi"], { ERI_PROFILE: "work" });
    assert.ok(e.seen.args.includes("--session-dir"));
    const u = await go(dir, ["--offline", "-p", "hi", "--profile", "ghost"]);
    assert.equal(u.code, 1);
    assert.match(u.t.err(), /Profilo sconosciuto|Unknown profile/);
    assert.deepEqual(u.seen.args, [], "Pi never started");
    setActive(dir, "work");
    const a = await go(dir, ["--offline", "-p", "hi"]);
    assert.ok(a.seen.args.includes("--session-dir"));
    assert.ok(existsSync(dir));
  });
});

describe("roles of the profile", () => {
  it("set-role / roles / clearing, per profile, with bad input refused", () => {
    const dir = fresh();
    const a = io();
    assert.equal(profileCommand(P({ sub: "roles" }), dir, "en", a.x), 0);
    assert.match(a.out(), /No models by role/);
    assert.equal(profileCommand(P({ sub: "set-role", words: ["plan", "deep-1"] }), dir, "en", a.x), 0);
    assert.equal(profileCommand(P({ sub: "set-role", words: ["review", "claude-x"] }), dir, "en", a.x), 0);
    assert.deepEqual(readConfig(dir).roles, { plan: "deep-1", review: "claude-x" });
    const b = io();
    profileCommand(P({ sub: "roles" }), dir, "en", b.x);
    assert.match(b.out(), /plan +deep-1\n {2}review +claude-x/);
    assert.equal(profileCommand(P({ sub: "set-role", words: ["plan", "-"] }), dir, "en", io().x), 0);
    assert.deepEqual(readConfig(dir).roles, { review: "claude-x" });
    for (const words of [["nope", "m"], ["plan"], ["plan", "has space"], ["plan", "a", "b"], []]) {
      const c = io();
      assert.equal(profileCommand(P({ sub: "set-role", words }), dir, "en", c.x), 1, words.join(" "));
    }
    assert.deepEqual(readConfig(dir).roles, { review: "claude-x" });
  });

  it("the store's copy of the role rules agrees with the core's", async () => {
    const core = await import("@enricof64/eri-pi");
    for (const v of [{ plan: "a", execute: "b c", review: "r" }, null, ["x"], { plan: 3 }, { other: "m", execute: "ok" }]) assert.deepEqual(parseRoles(v), core.parseRoles(v));
    assert.deepEqual([...core.ROLE_NAMES], [...ROLE_NAMES]);
  });
});
