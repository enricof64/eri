// SPDX-License-Identifier: AGPL-3.0-only
/** Model sources (SPEC §776): the choice of the starting model without the server, the `eri model` commands. No network. */
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import type { Io } from "../src/login.ts";
import { modelCommand, modelStatusLines } from "../src/model-cmd.ts";
import { checkEndpoint, chooseStart, expandSourceAlias, hasKey, listEndpoints, readSavedDefault, removeEndpoint, writeEndpoint, writeSavedDefault, type StartInput } from "../src/model-sources.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-model-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const fresh = () => join(tmp, `d${n++}`);

const base = (o: Partial<StartInput> = {}): StartInput => ({ saved: {}, server: null, local: null, endpoints: [], keyed: () => false, ...o });
const SERVER = { models: ["qwen", "big"], start: "qwen" };

describe("chooseStart", () => {
  it("the saved choice wins when it can work now (Pi applies it itself)", () => {
    assert.deepEqual(chooseStart(base({ saved: { provider: "eri", model: "big" }, server: SERVER, local: { model: "m" } })), { args: [], source: "server" });
    assert.deepEqual(chooseStart(base({ saved: { provider: "anthropic" }, keyed: (p) => p === "anthropic" })), { args: [], source: "api" });
    assert.equal(chooseStart(base({ saved: { provider: "local", model: "x" }, local: { model: "m" } })).source, "local");
  });
  it("a saved server model with the server off falls to the local model, and says what it replaced", () => {
    const c = chooseStart(base({ saved: { provider: "eri", model: "qwen" }, local: { model: "qwen38" } }));
    assert.deepEqual(c.args, ["--provider", "local", "--model", "qwen38"]);
    assert.equal(c.replaced, "eri/qwen");
  });
  it("with nothing saved: server, then local, then an endpoint, then a key", () => {
    assert.deepEqual(chooseStart(base({ server: SERVER, local: { model: "m" } })).args, ["--provider", "eri", "--model", "qwen"]);
    assert.deepEqual(chooseStart(base({ local: { model: "m" } })).args, ["--provider", "local", "--model", "m"]);
    const ep = [{ name: "mine", baseUrl: "http://127.0.0.1:1/v1", models: ["a"], keyed: true }];
    assert.deepEqual(chooseStart(base({ endpoints: ep, keyed: () => true })).args, ["--provider", "mine", "--model", "a"]);
    assert.deepEqual(chooseStart(base({ keyed: (p) => p === "google" })).args, ["--provider", "google"]);
  });
  it("a saved key-less API provider is not used; nothing available = no arguments and no source", () => {
    assert.equal(chooseStart(base({ saved: { provider: "openai", model: "x" } })).source, null);
    assert.deepEqual(chooseStart(base()), { args: [], source: null, replaced: undefined });
    assert.equal(chooseStart(base({ saved: { provider: "openai" }, local: { model: "m" } })).args[1], "local");
  });
  it("a saved endpoint needs its key and its model", () => {
    const ep = [{ name: "mine", baseUrl: "https://x.example/v1", models: ["a"], keyed: false }];
    assert.equal(chooseStart(base({ saved: { provider: "mine", model: "a" }, endpoints: ep })).source, null);
    assert.equal(chooseStart(base({ saved: { provider: "mine", model: "a" }, endpoints: [{ ...ep[0], keyed: true }] })).source, "api");
    const gone = chooseStart(base({ saved: { provider: "mine", model: "zzz" }, endpoints: [{ ...ep[0], keyed: true }] }));
    assert.deepEqual(gone.args, ["--provider", "mine", "--model", "a"], "a model the endpoint no longer lists: its first one, said so");
    assert.equal(gone.replaced, "mine/zzz");
  });
});

describe("expandSourceAlias", () => {
  const src = { server: SERVER, local: { model: "m" } };
  it("--model local|server name a source", () => {
    assert.deepEqual(expandSourceAlias(["-p", "hi", "--model", "local"], src, {}), { args: ["-p", "hi", "--provider", "local", "--model", "m"] });
    assert.deepEqual(expandSourceAlias(["--model=server"], src, {}), { args: ["--provider", "eri", "--model", "qwen"] });
  });
  it("a missing source is an error, not a silent other model", () => {
    assert.deepEqual(expandSourceAlias(["--model", "local"], { server: null, local: null }, {}), { error: "noLocal" });
    assert.deepEqual(expandSourceAlias(["--model", "server"], { server: null, local: null }, { eriModel: "q" }), { error: "noServer" });
  });
  it("Pi's own --model is left alone, also after --", () => {
    assert.deepEqual(expandSourceAlias(["--model", "anthropic/x:high"], src, {}), { args: ["--model", "anthropic/x:high"] });
    assert.deepEqual(expandSourceAlias(["--", "--model", "local"], src, {}), { args: ["--", "--model", "local"] });
  });
});

describe("hasKey", () => {
  it("variable, auth.json entry, resolver; never reads the value out, a throwing resolver is no key", () => {
    const d = fresh();
    assert.equal(hasKey("anthropic", d, {}), false);
    assert.equal(hasKey("anthropic", d, { ANTHROPIC_API_KEY: "test-key-not-real" }), true);
    assert.equal(hasKey("google", d, { GEMINI_API_KEY: "test-key-not-real" }), true);
    writeSavedDefault(d, {}); // makes the dir
    writeFileSync(join(d, "auth.json"), JSON.stringify({ mistral: { type: "api_key", key: "!security find-generic-password -ws x" } }));
    assert.equal(hasKey("mistral", d, {}), true);
    assert.equal(hasKey("openai", d, {}, [() => true]), true);
    assert.equal(hasKey("openai", d, {}, [() => { throw new Error("no keychain"); }]), false);
  });
});

describe("Pi's saved choice", () => {
  it("writes the keys /model writes and keeps the rest of settings.json", () => {
    const d = fresh();
    writeSavedDefault(d, { provider: "local", model: "m" });
    writeFileSync(join(d, "settings.json"), JSON.stringify({ theme: "x", defaultProvider: "old" }));
    writeSavedDefault(d, { provider: "local", model: "m" });
    assert.deepEqual(JSON.parse(readFileSync(join(d, "settings.json"), "utf8")), { theme: "x", defaultProvider: "local", defaultModel: "m" });
    assert.deepEqual(readSavedDefault(d), { provider: "local", model: "m" });
    writeSavedDefault(d, { provider: "eri" });
    assert.equal(readSavedDefault(d).model, undefined);
  });
});

describe("endpoints in models.json", () => {
  const spec = { name: "mine", baseUrl: "http://127.0.0.1:8080/v1", model: "qwen", contextWindow: 32768, priceIn: 1, priceOut: 2 };
  it("writes provider, context and price; keeps other providers; file is 0600", () => {
    const d = fresh();
    writeSavedDefault(d, {});
    writeFileSync(join(d, "models.json"), JSON.stringify({ providers: { other: { baseUrl: "http://x/v1", models: [{ id: "o" }] } }, extra: 1 }));
    writeEndpoint(d, spec);
    writeEndpoint(d, { ...spec, model: "second" });
    const j = JSON.parse(readFileSync(join(d, "models.json"), "utf8"));
    assert.equal(j.extra, 1);
    assert.ok(j.providers.other);
    assert.deepEqual(j.providers.mine.models.map((m: { id: string }) => m.id), ["qwen", "second"]);
    assert.deepEqual(j.providers.mine.models[0].cost, { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 });
    assert.equal(j.providers.mine.models[0].contextWindow, 32768);
    assert.equal(j.providers.mine.apiKey, "local");
    assert.equal(statSync(join(d, "models.json")).mode & 0o777, 0o600);
    assert.equal(listEndpoints(d, {}).find((e) => e.name === "mine")?.keyed, true);
    assert.equal(removeEndpoint(d, "mine"), true);
    assert.equal(removeEndpoint(d, "mine"), false);
    assert.equal(removeEndpoint(d, "anthropic"), false);
  });
  it("a key is a variable NAME: the file holds `$NAME`, never a secret", () => {
    const d = fresh();
    writeEndpoint(d, { ...spec, keyEnv: "MY_ENDPOINT_KEY" });
    const raw = readFileSync(join(d, "models.json"), "utf8");
    assert.ok(raw.includes("$MY_ENDPOINT_KEY"));
    assert.equal(listEndpoints(d, {})[0].keyed, false);
    assert.equal(listEndpoints(d, { MY_ENDPOINT_KEY: "test-key-not-real" })[0].keyed, true);
    assert.ok(!raw.includes("test-key-not-real"));
  });
  it("rejects what would be wrong or dangerous", () => {
    assert.equal(checkEndpoint(spec), null);
    for (const bad of [{ name: "anthropic" }, { name: "eri" }, { name: "A" }, { baseUrl: "ftp://x" }, { baseUrl: "http://user:pw@host/v1" }, { model: "a b" }, { keyEnv: "test-key-not-real" }, { keyEnv: "lower" }, { contextWindow: 10 }, { priceIn: undefined }, { priceOut: -1 }]) {
      assert.ok(checkEndpoint({ ...spec, ...bad }), JSON.stringify(bad));
    }
  });
});

function io(env: NodeJS.ProcessEnv = {}): Io & { out: () => string; err: () => string } {
  const o = new PassThrough();
  const e = new PassThrough();
  let out = "";
  let err = "";
  o.on("data", (c) => (out += c));
  e.on("data", (c) => (err += c));
  return { stdin: new PassThrough() as unknown as NodeJS.ReadStream, stdout: o as unknown as NodeJS.WriteStream, stderr: e as unknown as NodeJS.WriteStream, env, fetch: (async () => { throw new Error("no network in this test"); }) as unknown as typeof fetch, out: () => out, err: () => err };
}

describe("eri model", () => {
  it("parses its words and options, and still passes `--model` to Pi in a normal run", () => {
    const a = parseEriArgs(["model", "add-endpoint", "mine", "--base-url", "http://127.0.0.1:8080/v1", "--model", "q", "--price-in=1", "--price-out", "2"]);
    assert.equal(a.command, "model");
    assert.deepEqual(a.modelArgs, { sub: "add-endpoint", words: ["mine"], baseUrl: "http://127.0.0.1:8080/v1", model: "q", priceIn: "1", priceOut: "2" });
    const r = parseEriArgs(["--model", "local", "-p", "hi"]);
    assert.equal(r.command, "run");
    assert.deepEqual(r.piArgs, ["--model", "local", "-p", "hi"]);
    assert.ok(parseEriArgs(["model", "--bogus"]).error);
  });
  it("use / add-endpoint / status / rm-endpoint", () => {
    const d = fresh();
    const i = io({ OPENROUTER_API_KEY: "test-key-not-real" });
    assert.equal(modelCommand({ sub: "add-endpoint", words: ["mine"], baseUrl: "http://127.0.0.1:8080/v1/", model: "q" }, d, "en", i), 0);
    assert.equal(modelCommand({ sub: "use", words: ["mine/q"] }, d, "en", i), 0);
    assert.deepEqual(readSavedDefault(d), { provider: "mine", model: "q" });
    assert.equal(modelCommand({ sub: "use", words: ["openrouter/some/model"] }, d, "en", i), 0);
    assert.deepEqual(readSavedDefault(d), { provider: "openrouter", model: "some/model" });
    assert.equal(modelCommand({ sub: "use", words: ["local"] }, d, "en", i), 1, "no local model set");
    assert.equal(modelCommand({ sub: "use", words: ["nonsense"] }, d, "en", i), 1);
    const lines = modelStatusLines(d, "en", { OPENROUTER_API_KEY: "test-key-not-real" }).join("\n");
    assert.ok(lines.includes("OpenRouter [openrouter]: key found") && lines.includes("Anthropic (Claude) [anthropic]: no key: set ANTHROPIC_API_KEY"));
    assert.ok(!lines.includes("test-key-not-real"));
    assert.equal(modelCommand({ sub: "rm-endpoint", words: ["mine"] }, d, "en", i), 0);
    assert.ok(existsSync(join(d, "models.json")));
  });
  it("a missing key is told, not hidden", () => {
    const d = fresh();
    const i = io({});
    assert.equal(modelCommand({ sub: "use", words: ["anthropic"] }, d, "it", i), 0);
    assert.match(i.out(), /ANTHROPIC_API_KEY/);
  });
});

describe("a run with the server off", () => {
  async function go(dir: string, argv: string[]) {
    const seen = { args: [] as string[] };
    let err = "";
    const sink = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true), isTTY: false }) as unknown as NodeJS.WriteStream;
    const { run } = await import("../src/run.ts");
    const { useProfile } = await import("../src/store.ts");
    useProfile(null);
    const code = await run(argv, {
      stdin: new PassThrough() as unknown as NodeJS.ReadStream,
      stdout: sink(() => {}),
      stderr: sink((s) => (err += s)),
      env: { PI_CODING_AGENT_DIR: dir, ERI_NO_SYNC: "1", ERI_NO_ADVISOR: "1" },
      envToken: null,
      fetch: (async () => {
        throw new Error("server is off");
      }) as unknown as typeof fetch,
      piMain: (async (args: string[]) => {
        seen.args = args;
      }) as never,
    });
    return { code, seen, err };
  }
  const logged = async (dir: string) => {
    const { writeConfig, writeToken } = await import("../src/store.ts");
    writeConfig(dir, { server: "https://a.example.test", baseUrl: "https://a.example.test/v1/code/llm/v1", model: "srv-model", local: { baseUrl: "http://127.0.0.1:8080/v1", model: "qwen-local" } });
    writeToken(dir, "tok_" + "x".repeat(20)); // gitleaks:allow (fake)
  };

  it("starts on the local model, even with a saved server model, and says so", async () => {
    const d = fresh();
    await logged(d);
    writeSavedDefault(d, { provider: "eri", model: "srv-model" });
    const r = await go(d, ["-p", "hi"]);
    assert.equal(r.code, 0);
    const i = r.seen.args.indexOf("--provider");
    assert.deepEqual(r.seen.args.slice(i, i + 4), ["--provider", "local", "--model", "qwen-local"]);
    assert.match(r.err, /eri\/srv-model|non è disponibile|not available/);
  });
  it("--model local picks the local model; --model server says there is no server", async () => {
    const d = fresh();
    await logged(d);
    const l = await go(d, ["-p", "hi", "--model", "local"]);
    assert.ok(l.seen.args.join(" ").includes("--provider local --model qwen-local"));
    const s = await go(d, ["-p", "hi", "--model", "server"]);
    assert.equal(s.code, 1);
    assert.deepEqual(s.seen.args, []);
  });
  it("a key of the person's is enough, no server and no login", async () => {
    const d = fresh();
    writeSavedDefault(d, {});
    writeFileSync(join(d, "auth.json"), JSON.stringify({ anthropic: { type: "api_key", key: "test-key-not-real" } }));
    const r = await go(d, ["-p", "hi"]);
    assert.equal(r.code, 0);
    assert.ok(r.seen.args.join(" ").includes("--provider anthropic"));
  });
  it("no source at all: a headless run stops with the three ways to add one", async () => {
    const d = fresh();
    writeSavedDefault(d, {});
    const r = await go(d, ["-p", "hi"]);
    assert.equal(r.code, 4);
    assert.match(r.err, /eri login --local/);
  });
});
