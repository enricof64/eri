// SPDX-License-Identifier: AGPL-3.0-only
/** Working without the ERI server (SPEC §782): the sources that need none, offline runs, an advisor on the person's own key. */
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { hasKey as hasProviderKey } from "../src/model-sources.ts";
import { offlineRequested, otherSource } from "../src/offline.ts";
import { run } from "../src/run.ts";
import { doctorCommand } from "../src/sync-cmd.ts";
import { useProfile, writeConfig, writeToken } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-offline-"));
after(() => {
  useProfile(null);
  rmSync(tmp, { recursive: true, force: true });
});
let n = 0;
const fresh = () => {
  const d = join(tmp, `d${n++}`);
  mkdirSync(d, { recursive: true });
  return d;
};
const KEYED = { type: "api_key", key: "test-key-not-real" };

describe("other sources", () => {
  it("none in a fresh home; a local model, an endpoint, an env key or an auth.json key each count", () => {
    useProfile(null);
    assert.equal(otherSource(fresh(), {}), null);
    const l = fresh();
    writeConfig(l, { local: { baseUrl: "http://127.0.0.1:8080/v1", model: "m" } });
    assert.equal(otherSource(l, {}), "local");
    const e = fresh();
    writeFileSync(join(e, "models.json"), JSON.stringify({ providers: { mine: { baseUrl: "http://127.0.0.1:1/v1", models: [] } } }));
    assert.equal(otherSource(e, {}), "endpoint");
    assert.equal(otherSource(fresh(), { MISTRAL_API_KEY: "test-key-not-real" }), "api");
    const a = fresh();
    writeFileSync(join(a, "auth.json"), JSON.stringify({ openai: KEYED }));
    assert.equal(otherSource(a, {}), "api");
    assert.equal(hasProviderKey("anthropic", a, {}), false);
    assert.equal(hasProviderKey("anthropic", fresh(), { ANTHROPIC_OAUTH_TOKEN: "test-token-not-real" }), true);
  });
  it("an auth.json key that is a keychain command counts (the entry eri key set writes)", () => {
    const d = fresh();
    writeFileSync(join(d, "auth.json"), JSON.stringify({ google: { type: "api_key", key: "!security find-generic-password -s eri-pi -a google -w" } }));
    assert.equal(hasProviderKey("google", d, {}), true);
  });
  it("offline is asked for by --offline, PI_OFFLINE or ERI_OFFLINE", () => {
    assert.equal(offlineRequested(["--offline"], {}), true);
    assert.equal(offlineRequested([], { ERI_OFFLINE: "1" }), true);
    assert.equal(offlineRequested([], { PI_OFFLINE: "true" }), true);
    assert.equal(offlineRequested(["-p", "x"], { ERI_OFFLINE: "0" }), false);
  });
});

function sink(w: (s: string) => void) {
  return { write: (s: string) => (w(s), true), isTTY: false } as unknown as NodeJS.WriteStream;
}

describe("a run with no ERI server", () => {
  async function go(dir: string, argv: string[], env: NodeJS.ProcessEnv = {}) {
    const asked: string[] = [];
    const seen = { args: [] as string[] };
    let err = "";
    useProfile(null);
    const code = await run(argv, {
      stdin: new PassThrough() as unknown as NodeJS.ReadStream,
      stdout: sink(() => {}),
      stderr: sink((s) => (err += s)),
      env: { PI_CODING_AGENT_DIR: dir, ERI_NO_SYNC: "1", ...env },
      envToken: null,
      fetch: (async (u: string) => {
        asked.push(String(u));
        throw new Error("ECONNREFUSED");
      }) as unknown as typeof fetch,
      piMain: (async (args: string[]) => {
        seen.args = args;
      }) as never,
    });
    return { code, seen, asked, err };
  }
  const loggedIn = (dir: string) => {
    writeConfig(dir, { server: "https://eri.example.test", baseUrl: "https://eri.example.test/v1/code/llm/v1", model: "srv", local: { baseUrl: "http://127.0.0.1:8080/v1", model: "qwen-local" } });
    writeToken(dir, "tok_" + "x".repeat(20)); // gitleaks:allow (fake)
  };

  it("ERI_OFFLINE=1 asks the server nothing at all", async () => {
    const d = fresh();
    useProfile(null);
    loggedIn(d);
    const r = await go(d, ["-p", "hi"], { ERI_OFFLINE: "1" });
    assert.equal(r.code, 0);
    assert.deepEqual(r.asked, []);
    assert.ok(!/non raggiungibili|unreachable/i.test(r.err), "offline by choice is not an error");
  });
  it("the advisor is offered with no server and no API model: the extension is loaded, OFF", async () => {
    const d = fresh();
    useProfile(null);
    writeConfig(d, { local: { baseUrl: "http://127.0.0.1:8080/v1", model: "qwen-local" } });
    const r = await go(d, ["-p", "hi"]);
    const e = r.seen.args.indexOf("-e");
    assert.ok(e >= 0 && /pi-advisor\/index\.ts$/.test(r.seen.args[e + 1]), "pi-advisor loaded so /advisor on PROVIDER/MODEL works");
    assert.equal(r.asked.length, 0, "no server, nothing asked");
  });
  it("an advisor.json of the person's own API key is kept untouched, and ERI_NO_ADVISOR=1 still wins", async () => {
    const d = fresh();
    useProfile(null);
    writeConfig(d, { local: { baseUrl: "http://127.0.0.1:8080/v1", model: "qwen-local" } });
    const file = JSON.stringify({ enabled: false, provider: "anthropic", model: "some-model" });
    writeFileSync(join(d, "advisor.json"), file);
    const r = await go(d, ["-p", "hi"], { ANTHROPIC_API_KEY: "test-key-not-real" });
    assert.ok(r.seen.args.includes("-e"));
    assert.equal(JSON.parse(readFileSync(join(d, "advisor.json"), "utf8")).model, "some-model");
    const off = await go(d, ["-p", "hi"], { ERI_NO_ADVISOR: "1" });
    assert.ok(!off.seen.args.includes("-e"));
  });
  it("`eri doctor` with a key and no server: «not connected» is information, not a failure", async () => {
    const d = fresh();
    useProfile(null);
    writeFileSync(join(d, "auth.json"), JSON.stringify({ openai: KEYED }));
    let out = "";
    const code = await doctorCommand(d, "en", { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: sink((s) => (out += s)), stderr: sink(() => {}), env: {}, fetch: (async () => { throw new Error("off"); }) as unknown as typeof fetch }, [], "0.0.0");
    assert.equal(code, 0, out);
  });
});
