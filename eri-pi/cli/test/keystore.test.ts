// SPDX-License-Identifier: AGPL-3.0-only
/** API keys in the system keychain (SPEC §777): no real keychain is touched, a fake runner stands in for `security` / `secret-tool`. */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync, chmodSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { keyCommand, keyDoctorLines, keySummaryLines } from "../src/key-cmd.ts";
import { KeyStore, isValidKey, readCommand, type RunResult, type Runner } from "../src/keystore.ts";
import type { Io } from "../src/login.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-keys-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const fresh = () => join(tmp, `d${n++}`);
const KEY = "test-key-not-real-0123456789";

interface Call {
  cmd: string;
  args: string[];
  input?: string;
}
/** A fake `security` + `secret-tool` holding items in memory; `behaviour` lets a test break one. */
function fakeStore(o: { missing?: string[]; bus?: boolean; securityIgnoresAdd?: boolean } = {}) {
  const calls: Call[] = [];
  const items = new Map<string, string>();
  const run: Runner = async (cmd, args, input): Promise<RunResult> => {
    calls.push({ cmd, args: [...args], input });
    if (o.missing?.includes(cmd)) return { code: null, stdout: "", missing: true };
    const attr = (k: string) => args[args.indexOf(k) + 1];
    if (cmd === "security") {
      if (args[0] === "help") return { code: 0, stdout: "" };
      if (args[0] === "-i") {
        const m = /-a (\S+) .*-w (\S+)/.exec(input ?? "");
        if (m && !o.securityIgnoresAdd) items.set(m[1], m[2]);
        return { code: 0, stdout: "" }; // `security -i` exits 0 even when a command failed
      }
      if (args[0] === "find-generic-password") return { code: items.has(attr("-a")) ? 0 : 44, stdout: "" };
      if (args[0] === "delete-generic-password") return { code: items.delete(attr("-a")) ? 0 : 44, stdout: "" };
    }
    if (cmd === "secret-tool") {
      if (args[0] === "store") return items.set(args[args.indexOf("account") + 1], input ?? ""), { code: 0, stdout: "" };
      if (args[0] === "search") {
        const a = args[args.indexOf("account") + 1];
        return { code: items.has(a) ? 0 : 1, stdout: items.has(a) ? `label = x\nsecret = ${items.get(a)}\n` : "" };
      }
      if (args[0] === "clear") return items.delete(args[args.indexOf("account") + 1]), { code: 0, stdout: "" };
    }
    return { code: 1, stdout: "" };
  };
  return { calls, items, run };
}
const authOf = (d: string) => JSON.parse(readFileSync(join(d, "auth.json"), "utf8"));

describe("the key format", () => {
  it("accepts what providers issue, refuses what could break a command line or is not a key", () => {
    assert.ok(isValidKey(KEY));
    for (const bad of ["", "short", "has space in it", 'quote"d-key-12345', "semi;colon-12345", "-leading-dash-123", "new\nline-123456", "back`tick-123456", "$(cmd)-12345678"]) assert.equal(isValidKey(bad), false, JSON.stringify(bad));
  });
});

describe("KeyStore on macOS", () => {
  it("sends the key on stdin only, never in argv; auth.json holds a command, not the key", async () => {
    const d = fresh();
    const f = fakeStore();
    const s = new KeyStore({ dir: d, platform: "darwin", run: f.run, now: () => new Date("2026-11-30T10:00:00Z") });
    const r = await s.set("anthropic", KEY);
    assert.deepEqual(r, { backend: "keychain", fellBack: false });
    for (const c of f.calls) assert.ok(!c.args.join(" ").includes(KEY), `argv of ${c.cmd} must not carry the key`);
    assert.ok(f.calls.some((c) => c.input?.includes(KEY)));
    const raw = readFileSync(join(d, "auth.json"), "utf8");
    assert.ok(!raw.includes(KEY) && !readFileSync(join(d, "eri-keys.json"), "utf8").includes(KEY));
    assert.equal(authOf(d).anthropic.key, `!${readCommand("keychain", "anthropic")}`);
    assert.equal(authOf(d).anthropic.key, "!security find-generic-password -s eri-pi -a anthropic -w");
    assert.equal(statSync(join(d, "auth.json")).mode & 0o777, 0o600);
    assert.deepEqual(s.records(), { anthropic: { backend: "keychain", at: "2026-11-30T10:00:00.000Z" } });
    assert.equal(s.has("anthropic"), true);
    assert.equal(s.has("openai"), false);
  });
  it("`security -i` exits 0 even when it refused: the item is looked up, else the file takes the key", async () => {
    const d = fresh();
    const s = new KeyStore({ dir: d, platform: "darwin", run: fakeStore({ securityIgnoresAdd: true }).run });
    assert.deepEqual(await s.set("openai", KEY), { backend: "file", fellBack: true });
    assert.equal(authOf(d).openai.key, KEY);
    assert.equal(statSync(join(d, "auth.json")).mode & 0o777, 0o600);
  });
  it("keeps the other entries of auth.json, and removes only its own", async () => {
    const d = fresh();
    const f = fakeStore();
    const s = new KeyStore({ dir: d, platform: "darwin", run: f.run });
    mkdirSync(d, { recursive: true });
    writeFileSync(join(d, "auth.json"), JSON.stringify({ other: { type: "oauth", access: "x" } }), { mode: 0o600 });
    await s.set("mistral", KEY);
    assert.ok(authOf(d).other);
    assert.equal(await s.verify("mistral"), "ok");
    assert.equal(await s.remove("mistral"), true);
    assert.equal(await s.remove("mistral"), false);
    assert.equal(authOf(d).mistral, undefined);
    assert.ok(authOf(d).other);
    assert.equal(f.items.size, 0);
    assert.equal(s.has("mistral"), false);
  });
  it("verify notices a key deleted behind eri's back", async () => {
    const d = fresh();
    const f = fakeStore();
    const s = new KeyStore({ dir: d, platform: "darwin", run: f.run });
    await s.set("google", KEY);
    f.items.clear();
    assert.equal(await s.verify("google"), "missing");
    const lines = await keyDoctorLines(s, "en");
    assert.match(lines[0], /^✗ Google Gemini: macOS Keychain · MISSING/);
    assert.ok(!lines.join("\n").includes(KEY));
  });
  it("refuses a provider or a key it does not know", async () => {
    const s = new KeyStore({ dir: fresh(), platform: "darwin", run: fakeStore().run });
    await assert.rejects(s.set("evil; rm -rf", KEY));
    await assert.rejects(s.set("anthropic", "bad key"));
  });
});

describe("KeyStore on Linux and elsewhere", () => {
  it("uses the Secret Service when the session has a bus, key on stdin", async () => {
    const d = fresh();
    const f = fakeStore();
    const s = new KeyStore({ dir: d, platform: "linux", run: f.run, env: { DBUS_SESSION_BUS_ADDRESS: "unix:path=/run/user/1000/bus" } });
    assert.equal(await s.backend(), "secret-service");
    assert.deepEqual(await s.set("openrouter", KEY), { backend: "secret-service", fellBack: false });
    const store = f.calls.find((c) => c.args[0] === "store")!;
    assert.equal(store.input, KEY);
    assert.ok(!store.args.join(" ").includes(KEY));
    assert.equal(authOf(d).openrouter.key, "!secret-tool lookup service eri-pi account openrouter");
    assert.equal(await s.verify("openrouter"), "ok");
  });
  it("falls back to the 0600 file with no bus, no secret-tool, Termux or Windows", async () => {
    for (const [platform, env, missing] of [["linux", {}, []], ["linux", { DBUS_SESSION_BUS_ADDRESS: "x" }, ["secret-tool"]], ["linux", { TERMUX_VERSION: "1", DBUS_SESSION_BUS_ADDRESS: "x" }, []], ["win32", {}, []]] as const) {
      const s = new KeyStore({ dir: fresh(), platform, env, run: fakeStore({ missing: [...missing] }).run });
      assert.equal(await s.backend(), "file", `${platform} ${JSON.stringify(env)}`);
    }
  });
  it("a world-readable auth.json is flagged for the file backend", async () => {
    const d = fresh();
    const s = new KeyStore({ dir: d, platform: "linux", env: {}, run: fakeStore().run });
    await s.set("anthropic", KEY);
    assert.equal(s.authFileOpen(), false);
    chmodSync(join(d, "auth.json"), 0o644);
    assert.equal(s.authFileOpen(), true);
    assert.ok(keySummaryLines(s, "en").some((l) => l.startsWith("✗") && l.includes("chmod 600")));
  });
});

function io(stdin: string | null, tty = false) {
  const out = new PassThrough();
  const err = new PassThrough();
  let o = "";
  let e = "";
  out.on("data", (c) => (o += c));
  err.on("data", (c) => (e += c));
  const inp = new PassThrough() as unknown as NodeJS.ReadStream;
  (inp as { isTTY?: boolean }).isTTY = tty;
  if (stdin !== null) (inp as unknown as PassThrough).end(stdin);
  return { x: { stdin: inp, stdout: out as unknown as NodeJS.WriteStream, stderr: err as unknown as NodeJS.WriteStream, env: {} } as Io, out: () => o, err: () => e };
}

describe("eri key", () => {
  it("parses; a second positional is refused WITHOUT echoing it (a key pasted as an argument)", () => {
    assert.deepEqual(parseEriArgs(["key", "set", "anthropic", "--stdin"]).keyArgs, { sub: "set", provider: "anthropic", stdin: true });
    const bad = parseEriArgs(["key", "set", "anthropic", KEY]);
    assert.ok(bad.error && !bad.error.includes(KEY));
    assert.ok(parseEriArgs(["key", "--api-key", "x"]).error);
  });
  it("set from stdin, status, rm; the key is never printed", async () => {
    const d = fresh();
    const s = new KeyStore({ dir: d, platform: "darwin", run: fakeStore().run });
    const a = io(`${KEY}\n`);
    assert.equal(await keyCommand({ sub: "set", provider: "anthropic", stdin: true }, s, "en", a.x), 0);
    assert.match(a.out(), /Anthropic \(Claude\) key saved: macOS Keychain/);
    const st = io(null);
    assert.equal(await keyCommand({ sub: "status" }, s, "it", st.x), 0);
    assert.match(st.out(), /Anthropic \(Claude\) \[anthropic\]: Portachiavi di macOS/);
    assert.match(st.out(), /OpenAI \[openai\]: nessuna chiave/);
    assert.ok(!(a.out() + a.err() + st.out()).includes(KEY));
    const rm = io(null);
    assert.equal(await keyCommand({ sub: "rm", provider: "anthropic" }, s, "en", rm.x), 0);
    assert.equal(await keyCommand({ sub: "rm", provider: "anthropic" }, s, "en", io(null).x), 1);
  });
  it("refuses an unknown provider, an empty or malformed key, and says nothing of the key", async () => {
    const s = new KeyStore({ dir: fresh(), platform: "darwin", run: fakeStore().run });
    assert.equal(await keyCommand({ sub: "set", provider: "nope", stdin: true }, s, "en", io(`${KEY}\n`).x), 1);
    assert.equal(await keyCommand({ sub: "set", provider: "openai", stdin: true }, s, "en", io("\n").x), 1);
    const m = io("has space zzmarker\"\n");
    assert.equal(await keyCommand({ sub: "set", provider: "openai", stdin: true }, s, "en", m.x), 1);
    assert.ok(!m.err().includes("zzmarker"));
    assert.equal(existsSync(join(s.dir, "auth.json")), false, "nothing written for a refused key");
  });
  it("there is no command that prints a key", async () => {
    const s = new KeyStore({ dir: fresh(), platform: "darwin", run: fakeStore().run });
    for (const sub of ["get", "show", "print", "export"]) assert.equal(await keyCommand({ sub, provider: "anthropic" }, s, "en", io(null).x), 1);
  });
});
