// SPDX-License-Identifier: AGPL-3.0-only
/** Local endpoint detection and `eri model doctor` (SPEC §780). A routing fake stands in for every server: no network, no model. */
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { after, describe, it } from "node:test";
import { parseEriArgs } from "../src/args.ts";
import { CANDIDATE_PORTS, contextOf, detectLocal, ollamaNumCtx, parseOpenAiModels, probeTools, type Found } from "../src/local-probe.ts";
import { localLogin } from "../src/local.ts";
import type { Io } from "../src/login.ts";
import { diagnose, modelDoctor } from "../src/model-doctor.ts";
import { readConfig } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-probe-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const fresh = () => join(tmp, `d${n++}`);

type Reply = { status?: number; json?: unknown } | ((body: Record<string, unknown> | null) => { status?: number; json?: unknown });
/** Routes `"METHOD url"` to a reply; any other address refuses the connection. Records every request. */
function net(routes: Record<string, Reply>) {
  const seen: { key: string; body: Record<string, unknown> | null; headers: Record<string, string> }[] = [];
  const f = (async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url}`;
    const body = typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    seen.push({ key, body, headers: (init?.headers ?? {}) as Record<string, string> });
    const r = routes[key];
    if (!r) throw new Error("ECONNREFUSED");
    const out = typeof r === "function" ? r(body) : r;
    return new Response(JSON.stringify(out.json ?? {}), { status: out.status ?? 200 });
  }) as unknown as typeof fetch;
  return { f, seen };
}
const list = (...ids: string[]) => ({ json: { object: "list", data: ids.map((id) => ({ id })) } });
const TOOL_CALL = { json: { choices: [{ message: { content: null, tool_calls: [{ id: "c1", type: "function", function: { name: "ping", arguments: '{"message":"hello"}' } }] } }] } };
const TEXT = (t: string) => ({ json: { choices: [{ message: { content: t } }] } });

const LLAMA = { "GET http://127.0.0.1:8080/v1/models": list("qwen-test"), "GET http://127.0.0.1:8080/props": { json: { default_generation_settings: { n_ctx: 32768 }, total_slots: 1 } } };
const OLLAMA = { "GET http://127.0.0.1:11434/v1/models": list("qwen3:8b", "llama3.1"), "GET http://127.0.0.1:11434/api/version": { json: { version: "0.9.0" } } };

describe("detectLocal", () => {
  it("finds the servers that answer, tells llama.cpp from Ollama, and ignores the silent ports", async () => {
    const t = net({ ...LLAMA, ...OLLAMA });
    const found = await detectLocal(t.f);
    assert.deepEqual(found.map((x) => [x.baseUrl, x.kind, x.models]), [
      ["http://127.0.0.1:8080/v1", "llama.cpp", ["qwen-test"]],
      ["http://127.0.0.1:11434/v1", "ollama", ["qwen3:8b", "llama3.1"]],
    ]);
    assert.deepEqual([...new Set(t.seen.filter((s) => s.key.endsWith("/v1/models")).map((s) => s.key.split(":")[2].split("/")[0]))].sort(), CANDIDATE_PORTS.map(String).sort());
  });
  it("a web server on one of the ports that is not a model server is not offered", async () => {
    const t = net({ "GET http://127.0.0.1:8080/v1/models": { json: { hello: "world" } }, "GET http://127.0.0.1:8000/v1/models": { status: 404 }, "GET http://127.0.0.1:1234/v1/models": { json: { data: "no" } } });
    assert.deepEqual(await detectLocal(t.f), []);
  });
  it("LM Studio and vLLM are recognised, and a plain OpenAI server stays generic", async () => {
    const t = net({
      "GET http://127.0.0.1:1234/v1/models": list("m"),
      "GET http://127.0.0.1:1234/api/v0/models": { json: { data: [{ id: "m", loaded_context_length: 40000 }] } },
      "GET http://127.0.0.1:8000/v1/models": { json: { data: [{ id: "v", max_model_len: 65536 }] } },
      "GET http://127.0.0.1:8000/version": { json: { version: "0.11" } },
      "GET http://127.0.0.1:8080/v1/models": list("x"),
    });
    const k = Object.fromEntries((await detectLocal(t.f)).map((x) => [x.baseUrl.split(":")[2].split("/")[0], x.kind]));
    assert.deepEqual(k, { 1234: "lm-studio", 8000: "vllm", 8080: "openai-compatible" });
  });
  it("reads models strictly: odd ids are dropped, duplicates once", () => {
    assert.deepEqual(parseOpenAiModels({ data: [{ id: "a" }, { id: "a" }, { id: "../x y\n" }, { id: 3 }, "z"] }), { models: ["a"], contexts: {} });
    assert.equal(parseOpenAiModels(null), null);
  });
});

describe("contextOf", () => {
  const found = (kind: Found["kind"], baseUrl = "http://127.0.0.1:8080/v1", contexts: Record<string, number> = {}): Found => ({ baseUrl, kind, models: ["m"], contexts });
  it("llama.cpp: the n_ctx the server was started with", async () => {
    assert.equal((await contextOf(net(LLAMA).f, found("llama.cpp"), "qwen-test")).tokens, 32768);
  });
  it("Ollama: a num_ctx in the Modelfile, else its small default, flagged", async () => {
    const base = "http://127.0.0.1:11434/v1";
    const set = await contextOf(net({ "POST http://127.0.0.1:11434/api/show": { json: { parameters: "stop <x>\nnum_ctx                  16384\n" } } }).f, found("ollama", base), "m");
    assert.equal(set.tokens, 16384);
    const dflt = await contextOf(net({ "POST http://127.0.0.1:11434/api/show": { json: { model_info: { "qwen3.context_length": 262144 } } } }).f, found("ollama", base), "m");
    assert.deepEqual([dflt.tokens, dflt.isDefault], [4096, true], "the model's trained 262144 is not what the server runs with");
    assert.equal(ollamaNumCtx("num_ctx x"), null);
  });
  it("LM Studio and vLLM state it; a server that does not say gives null, not a guess", async () => {
    assert.equal((await contextOf(net({ "GET http://127.0.0.1:1234/api/v0/models": { json: { data: [{ id: "m", loaded_context_length: 40000 }] } } }).f, found("lm-studio", "http://127.0.0.1:1234/v1"), "m")).tokens, 40000);
    assert.equal((await contextOf(net({}).f, found("vllm", "http://127.0.0.1:8000/v1", { m: 65536 }), "m")).tokens, 65536);
    assert.equal((await contextOf(net({}).f, found("openai-compatible"), "m")).tokens, null);
  });
});

describe("probeTools", () => {
  const url = "http://127.0.0.1:8080/v1";
  const post = `POST ${url}/chat/completions`;
  it("a structured tool call is ok, and the request carries one tool and a small budget", async () => {
    const t = net({ [post]: TOOL_CALL });
    const r = await probeTools(t.f, url, "m", { now: (() => { let x = 0; return () => (x += 1500); })() });
    assert.deepEqual(r, { ok: true, ms: 1500 });
    const b = t.seen[0].body as { tools: unknown[]; stream: boolean; max_tokens: number; model: string };
    assert.equal(b.tools.length, 1);
    assert.equal(b.stream, false);
    assert.ok(b.max_tokens <= 1024 && b.model === "m");
  });
  it("tells apart: answers in words, call written as text, a refusal, a server that is gone, bad arguments", async () => {
    const reason = async (reply: Reply | null) => ((await probeTools(reply ? net({ [post]: reply }).f : net({}).f, url, "m")) as { reason?: string }).reason;
    assert.equal(await reason(TEXT("pong!")), "no_tool_call");
    assert.equal(await reason(TEXT('<tool_call>{"name": "ping", "arguments": {"message": "hello"}}</tool_call>')), "tool_as_text");
    assert.equal(await reason({ status: 400, json: { error: { message: "tools not supported" } } }), "http");
    assert.equal(await reason(null), "unreachable");
    assert.equal(await reason({ json: { choices: [{ message: { tool_calls: [{ function: { name: "ping", arguments: "{oops" } }] } }] } }), "bad_arguments");
  });
});

describe("diagnose", () => {
  const f = (kind: Found["kind"]): Found => ({ baseUrl: "http://127.0.0.1:8080/v1", kind, models: ["m"], contexts: {} });
  it("a fit model: no problems", () => {
    const d = diagnose("en", f("llama.cpp"), "m", { tokens: 32768, source: "llama.cpp /props" }, { ok: true, ms: 2100 });
    assert.equal(d.problems, 0);
    assert.match(d.lines.join("\n"), /✓ context 32768 tokens[\s\S]*✓ tool calling: ok \(2\.1 s\)/);
  });
  it("a small context is a problem with the engine's own fix; a middling one is a warning", () => {
    const bad = diagnose("it", f("ollama"), "m", { tokens: 4096, source: "Ollama default", isDefault: true }, { ok: true, ms: 1 });
    assert.equal(bad.problems, 1);
    assert.match(bad.lines.join("\n"), /troppo poco[\s\S]*OLLAMA_CONTEXT_LENGTH=32768/);
    const mid = diagnose("en", f("llama.cpp"), "m", { tokens: 20000, source: "x" }, { ok: true, ms: 1 });
    assert.equal(mid.problems, 0);
    assert.match(mid.lines.join("\n"), /! context 20000/);
    assert.equal(diagnose("en", f("llama.cpp"), "m", { tokens: null, source: "the server does not say" }, "skipped").problems, 0);
  });
  it("no tool call on llama.cpp points at --jinja; a missing model is a problem", () => {
    const d = diagnose("en", f("llama.cpp"), "gone", { tokens: 32768, source: "x" }, { ok: false, reason: "tool_as_text" });
    assert.equal(d.problems, 2);
    assert.match(d.lines.join("\n"), /not among the server's models[\s\S]*--jinja/);
  });
});

function io(env: NodeJS.ProcessEnv, f: typeof fetch, tty = false, stdin = "") {
  let out = "";
  let err = "";
  const sink = (w: (s: string) => void) => ({ write: (s: string) => (w(s), true) }) as unknown as NodeJS.WriteStream;
  const inp = new PassThrough() as unknown as NodeJS.ReadStream & PassThrough;
  (inp as { isTTY?: boolean }).isTTY = tty;
  if (stdin) inp.end(stdin);
  return { x: { stdin: inp, stdout: sink((s) => (out += s)), stderr: sink((s) => (err += s)), env, fetch: f } as Io, out: () => out, err: () => err };
}

describe("eri model doctor", () => {
  it("parses", () => {
    const a = parseEriArgs(["model", "doctor", "--base-url", "http://127.0.0.1:8080/v1", "--model=q", "--no-tools"]);
    assert.deepEqual(a.modelArgs, { sub: "doctor", words: [], baseUrl: "http://127.0.0.1:8080/v1", model: "q", noTools: true });
    assert.ok(parseEriArgs(["model", "doctor", "--bogus"]).error);
  });
  it("finds the running server on its own and reports it fit", async () => {
    const t = net({ ...LLAMA, "POST http://127.0.0.1:8080/v1/chat/completions": TOOL_CALL });
    const i = io({}, t.f);
    assert.equal(await modelDoctor({}, fresh(), "en", i.x), 0);
    assert.match(i.out(), /Local model: http:\/\/127\.0\.0\.1:8080\/v1 \(llama\.cpp\)[\s\S]*The model is fit for eri\./);
  });
  it("nothing listening: says how to start one, exit 1", async () => {
    const i = io({}, net({}).f);
    assert.equal(await modelDoctor({}, fresh(), "it", i.x), 1);
    assert.match(i.out(), /Nessun server di modelli[\s\S]*llama-server .*--jinja[\s\S]*OLLAMA_CONTEXT_LENGTH/);
  });
  it("--no-tools never makes the model generate; an unreachable --base-url is exit 1", async () => {
    const t = net(LLAMA);
    assert.equal(await modelDoctor({ noTools: true }, fresh(), "en", io({}, t.f).x), 0);
    assert.ok(!t.seen.some((s) => s.key.startsWith("POST")));
    const i = io({}, net({}).f);
    assert.equal(await modelDoctor({ baseUrl: "http://127.0.0.1:9/v1" }, fresh(), "en", i.x), 1);
    assert.match(i.err(), /Cannot reach http:\/\/127\.0\.0\.1:9\/v1/);
  });
});

describe("eri login --local without an address", () => {
  const args = { tokenStdin: false, verify: true, local: true } as const;
  it("uses the server it finds and saves the context it really has", async () => {
    const d = fresh();
    const i = io({}, net({ ...LLAMA }).f);
    assert.equal(await localLogin({ ...args }, d, "en", i.x), 0);
    assert.match(i.out(), /Found listening on this computer: http:\/\/127\.0\.0\.1:8080\/v1 \(llama\.cpp\)/);
    assert.match(i.out(), /Context: 32768 tokens/);
    assert.deepEqual(readConfig(d).local, { baseUrl: "http://127.0.0.1:8080/v1", model: "qwen-test" });
    const m = JSON.parse(readFileSync(join(d, "models.json"), "utf8"));
    assert.deepEqual(m.providers.local.models, [{ id: "qwen-test", contextWindow: 32768 }]);
  });
  it("with several models on a terminal it asks which; Enter takes the first", async () => {
    const d = fresh();
    const i = io({}, net({ ...OLLAMA, "POST http://127.0.0.1:11434/api/show": { json: { parameters: "num_ctx 32768" } } }).f, true, "2\n");
    assert.equal(await localLogin({ ...args }, d, "en", i.x), 0);
    assert.equal(readConfig(d).local!.model, "llama3.1");
    assert.match(i.out(), /1\. qwen3:8b\n  2\. llama3\.1/);
  });
  it("a context that is too small is said at once", async () => {
    const i = io({}, net({ ...OLLAMA, "POST http://127.0.0.1:11434/api/show": { json: {} } }).f);
    assert.equal(await localLogin({ ...args }, fresh(), "it", i.x), 0);
    assert.match(i.err(), /contesto di 4096 token, troppo poco[\s\S]*eri model doctor/);
  });
  it("an address given by the person is used as before, without detection", async () => {
    const t = net({ "GET http://127.0.0.1:5000/v1/models": list("m1") });
    const i = io({}, t.f);
    assert.equal(await localLogin({ ...args, baseUrl: "http://127.0.0.1:5000/v1" }, fresh(), "en", i.x), 0);
    assert.ok(!t.seen.some((s) => s.key.includes(":8080")), "no scan when an address was given");
  });
});
