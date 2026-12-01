// SPDX-License-Identifier: AGPL-3.0-only
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import {
  DEFAULT_CONTEXT_WINDOW,
  DEFAULT_MAX_TOKENS,
  PROVIDER_ID,
  chatModel,
  checkBaseUrl,
  fetchModels,
  isValidToken,
  parseModelList,
  pickModel,
  providerConfig,
} from "../src/provider.ts";
import { effectiveWindow } from "../src/context.ts";
import { repoRoot } from "./util.ts";

const EP = { baseUrl: "https://llm.example.test/v1/", token: "ecs1.abc.def" };

function fakeFetch(handler: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: { url: string; init: RequestInit }[] = [];
  const f = (async (url: string | URL, init?: RequestInit) => {
    calls.push({ url: String(url), init: init ?? {} });
    return handler(String(url), init ?? {});
  }) as typeof fetch;
  return { f, calls };
}

describe("the eri provider", () => {
  it("describes models exactly as the ERI Code runner does (engine.py, same provider)", () => {
    const engine = readFileSync(join(repoRoot(), "code-runner/code_runner/engine.py"), "utf8");
    assert.match(engine, new RegExp(`PROVIDER = "${PROVIDER_ID}"`));
    assert.match(engine, new RegExp(`context_window"\\) or ${DEFAULT_CONTEXT_WINDOW}\\)`));
    assert.match(engine, new RegExp(`max_tokens"\\) or ${DEFAULT_MAX_TOKENS}\\)`));
    assert.match(engine, /"api": "openai-completions"/);
    assert.match(engine, /"reasoning": False/);
    assert.match(engine, /"compat": \{"maxTokensField": "max_tokens", "supportsStore": False\}/);
    const m = chatModel("eri-high");
    assert.deepEqual(
      { api: m.api, reasoning: m.reasoning, input: m.input, compat: m.compat },
      { api: "openai-completions", reasoning: false, input: ["text"], compat: { maxTokensField: "max_tokens", supportsStore: false } },
    );
  });

  it("registers the base URL without trailing slash and the token as a literal key", () => {
    const c = providerConfig(EP, ["a", "b"]);
    assert.equal(c.baseUrl, "https://llm.example.test/v1");
    assert.equal(c.apiKey, EP.token);
    assert.deepEqual(c.models.map((m) => m.id), ["a", "b"]);
  });

  it("accepts only token68 tokens: nothing Pi could expand ($VAR) or run (!cmd)", () => {
    for (const ok of ["ecs1.eyJzaWQiOiJ4In0.c2ln", "sbmcp_AbC-123_xyz", "abcdefgh+/=="]) assert.ok(isValidToken(ok), ok);
    for (const bad of ["", "short", "$ERI_TOKEN_X", "!cat /etc/passwd", "has space inside", "line\nbreak123", "x".repeat(5000)]) {
      assert.ok(!isValidToken(bad), JSON.stringify(bad));
    }
  });

  it("sends the bearer only over https, or plain http to loopback and private addresses", () => {
    assert.equal(checkBaseUrl("https://assist.example.test/code-llm/v1"), null);
    assert.equal(checkBaseUrl("http://127.0.0.1:8000/v1"), null);
    assert.equal(checkBaseUrl("http://localhost:8000/v1"), null);
    assert.equal(checkBaseUrl("http://192.168.0.20/v1"), null);
    assert.equal(checkBaseUrl("http://172.20.0.3:8000/v1"), null);
    assert.equal(checkBaseUrl("http://10.0.24.2:8000/v1"), null);
    assert.match(checkBaseUrl("http://assist.example.test/v1")!, /plain http/);
    assert.equal(checkBaseUrl("http://assist.example.test/v1", true), null);
    assert.match(checkBaseUrl("http://172.32.0.1/v1")!, /plain http/);
    assert.match(checkBaseUrl("ftp://x.example.test")!, /scheme/);
    assert.match(checkBaseUrl("https://u:p@x.example.test/v1")!, /credentials/);
    assert.match(checkBaseUrl("https://x.example.test/v1?k=1")!, /query/);
    assert.match(checkBaseUrl("not a url")!, /not a URL/);
  });

  it("reads an OpenAI model list, dropping duplicates and malformed ids", () => {
    assert.deepEqual(
      parseModelList({ data: [{ id: "eri-high" }, { id: "eri-high" }, { id: "eri-tastiera" }, { id: "bad id" }, { id: 3 }, null] }),
      [{ id: "eri-high" }, { id: "eri-tastiera" }],
    );
    assert.deepEqual(parseModelList({}), []);
    assert.deepEqual(parseModelList(null), []);
  });

  it("asks GET /models with the bearer, refusing redirects", async () => {
    const { f, calls } = fakeFetch(() => Response.json({ data: [{ id: "eri-high" }] }));
    assert.deepEqual(await fetchModels(EP, { fetch: f }), [{ id: "eri-high" }]);
    assert.equal(calls[0].url, "https://llm.example.test/v1/models");
    assert.equal((calls[0].init.headers as Record<string, string>).authorization, "Bearer ecs1.abc.def");
    assert.equal(calls[0].init.redirect, "error");
  });

  it("tells a rejected token (401/403) from an unreachable server", async () => {
    for (const status of [401, 403]) {
      const { f } = fakeFetch(() => new Response("{}", { status }));
      assert.equal(await fetchModels(EP, { fetch: f }), "unauthorized");
    }
    assert.equal(await fetchModels(EP, { fetch: fakeFetch(() => new Response("", { status: 502 })).f }), null);
    assert.equal(await fetchModels(EP, { fetch: fakeFetch(() => new Response("", { status: 404 })).f }), "not_found");
    assert.equal(await fetchModels(EP, { fetch: fakeFetch(() => { throw new TypeError("fetch failed"); }).f }), null);
    assert.equal(await fetchModels(EP, { fetch: fakeFetch(() => new Response("not json")).f }), null);
  });

  it("keeps the limits and label ERI's model list adds (SPEC §93.5)", () => {
    const [m] = parseModelList({ data: [{ id: "eri-high", name: "ERI (ragiona)", context_window: 65536, max_tokens: 32768 }] });
    assert.deepEqual(m, { id: "eri-high", name: "ERI (ragiona)", contextWindow: 65536, maxTokens: 32768 });
    // the backend's context minus the margin (SPEC §141); margin 0 = the registry's number
    assert.equal(chatModel(m).contextWindow, effectiveWindow(65536));
    const c = chatModel(m, 0);
    assert.equal(c.contextWindow, 65536);
    assert.equal(c.maxTokens, 32768);
    assert.equal(c.name, "ERI (ragiona)");
    const [bad] = parseModelList({ data: [{ id: "x", context_window: -1, max_tokens: 1.5, name: 7 }] });
    assert.deepEqual(chatModel(bad, 0).contextWindow, DEFAULT_CONTEXT_WINDOW);
  });

  it("starts with the preferred model when offered, else the first one", () => {
    assert.equal(pickModel(["a", "b"], "b"), "b");
    assert.equal(pickModel(["a", "b"], "z"), "a");
    assert.equal(pickModel(["a", "b"]), "a");
    assert.equal(pickModel([], "a"), null);
    assert.equal(pickModel([{ id: "x" }, { id: "y" }], "y"), "y");
  });
});
