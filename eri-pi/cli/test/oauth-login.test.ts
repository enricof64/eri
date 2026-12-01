// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Internal ticket #48: Pi's own `/login` only ever offered its AI-model
 * providers (nothing to do with ERI). `createEriOAuth` is what the `eri`
 * provider registers as its `oauth` (Pi SDK, `ProviderConfig.oauth`) so
 * Pi's `/login` runs the same identity-provider device grant as `eri login`
 * (SPEC §94) instead, with pasting a device token as the fallback.
 *
 * These tests drive `login()`/`refreshToken()`/`getApiKey()` directly with
 * fake Pi login callbacks (`onPrompt`, `onSelect`, `onDeviceCode`,
 * `onProgress`), the same shape Pi's TUI gives a provider's `oauth.login`.
 */
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, it } from "node:test";
import { createEriOAuth, createEriRefreshModels } from "../src/oauth-login.ts";
import { readConfig, readToken } from "../src/store.ts";

const tmp = mkdtempSync(join(tmpdir(), "eri-oauth-login-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;
const freshDir = () => join(tmp, `agent-${++n}`);

const DEVICE_TOKEN = "sbmcp_0123456789abcdef0123456789abcdef0123456789abcdef"; // gitleaks:allow (fake)
const SERVER = "https://assist.example.test";
const IDP = "https://auth.example.test";

/** A fake Pi login dialog: records what it was shown, answers from scripted queues. */
function fakeCallbacks(answers: { prompt?: string[]; select?: string[] } = {}) {
  const prompts = [...(answers.prompt ?? [])];
  const selects = [...(answers.select ?? [])];
  const calls: { onPrompt: unknown[]; onSelect: unknown[]; onDeviceCode: unknown[]; onProgress: string[] } = {
    onPrompt: [],
    onSelect: [],
    onDeviceCode: [],
    onProgress: [],
  };
  const callbacks = {
    onAuth: () => {},
    onDeviceCode: (info: unknown) => void calls.onDeviceCode.push(info),
    async onPrompt(p: unknown) {
      calls.onPrompt.push(p);
      const next = prompts.shift();
      if (next === undefined) throw new Error("fakeCallbacks: no scripted prompt answer left");
      return next;
    },
    onProgress: (m: string) => void calls.onProgress.push(m),
    async onSelect(p: unknown) {
      calls.onSelect.push(p);
      return selects.shift();
    },
    signal: undefined as AbortSignal | undefined,
  };
  return { callbacks, calls };
}

function deviceWorld(opts: { exchangeStatus?: number; poll?: string[] } = {}) {
  const calls: string[] = [];
  const polls = [...(opts.poll ?? [])];
  const f = (async (url: string | URL, init?: RequestInit) => {
    const u = String(url);
    calls.push(`${init?.method ?? "GET"} ${u}`);
    if (u === `${SERVER}/v1/auth/providers`) {
      return Response.json({
        default: "pocket-id",
        providers: [{ id: "pocket-id", name: "Pocket ID", type: "oidc", issuer: IDP, client_id: "eri-apps", flows: ["device", "pkce"] }],
      });
    }
    if (u === `${IDP}/.well-known/openid-configuration`) {
      return Response.json({ issuer: IDP, device_authorization_endpoint: `${IDP}/device`, token_endpoint: `${IDP}/token` });
    }
    if (u === `${IDP}/device`) {
      return Response.json({ device_code: "dc", user_code: "WXYZ-1234", verification_uri: `${IDP}/device`, interval: 0, expires_in: 300 });
    }
    if (u === `${IDP}/token`) {
      const e = polls.shift();
      if (e) return Response.json({ error: e }, { status: 400 });
      return Response.json({ id_token: "header.payload.sig" });
    }
    if (u === `${SERVER}/v1/auth/exchange`) {
      if ((opts.exchangeStatus ?? 200) !== 200) {
        return Response.json({ error: { code: "auth.identity_unknown", message: "x" } }, { status: opts.exchangeStatus });
      }
      return Response.json({ token: DEVICE_TOKEN, name: "app-alice-eri-cli-mac", user_id: "alice" });
    }
    return new Response("{}", { status: 404 });
  }) as typeof fetch;
  return { f, calls };
}

describe("/login inside the CLI signs in with ERI, not with Pi's own providers", () => {
  it("oauth.name is «ERI»: Pi's selector offers «Sign in with ERI», never a Pi-branded provider", () => {
    const oauth = createEriOAuth({ env: {}, lang: "en", dir: freshDir() });
    assert.equal(oauth.name, "ERI");
  });

  it("offers «Accedi con Pocket ID» and «Incolla un token», runs the device grant, stores the token", async () => {
    const dir = freshDir();
    const world = deviceWorld({ poll: ["authorization_pending"] });
    const oauth = createEriOAuth({ env: { ERI_SERVER: SERVER }, lang: "it", dir, fetch: world.f, sleep: async () => {} });
    const { callbacks, calls } = fakeCallbacks({ select: ["pocket-id"] });

    const creds = await oauth.login(callbacks);

    assert.deepEqual((calls.onSelect[0] as { options: { id: string; label: string }[] }).options, [
      { id: "pocket-id", label: "Accedi con Pocket ID" },
      { id: "__paste__", label: "Incolla un token" },
    ]);
    assert.deepEqual(calls.onDeviceCode[0], {
      userCode: "WXYZ-1234",
      verificationUri: `${IDP}/device`,
      intervalSeconds: 5,
      expiresInSeconds: 300,
    });
    assert.equal(creds.access, DEVICE_TOKEN);
    assert.equal(readToken(dir), DEVICE_TOKEN);
    assert.equal(readConfig(dir).server, SERVER);
    assert.equal(readConfig(dir).baseUrl, `${SERVER}/v1/code/llm/v1`);
    assert.equal(oauth.getApiKey(creds), DEVICE_TOKEN);
  });

  it("choosing «Incolla un token» skips the device grant and accepts a pasted token", async () => {
    const dir = freshDir();
    const world = deviceWorld();
    const oauth = createEriOAuth({ env: { ERI_SERVER: SERVER }, lang: "en", dir, fetch: world.f });
    const { callbacks, calls } = fakeCallbacks({ select: ["__paste__"], prompt: [DEVICE_TOKEN] });

    const creds = await oauth.login(callbacks);

    assert.equal(calls.onDeviceCode.length, 0);
    assert.equal(creds.access, DEVICE_TOKEN);
    assert.equal(readToken(dir), DEVICE_TOKEN);
    assert.ok(!world.calls.some((c) => c.includes("/device") || c.includes("/token")));
  });

  it("asks for the server when none is known yet, then normalizes and validates it", async () => {
    const dir = freshDir();
    const world = deviceWorld();
    const oauth = createEriOAuth({ env: {}, lang: "en", dir, fetch: world.f });
    const { callbacks } = fakeCallbacks({ prompt: [`${SERVER}/`, DEVICE_TOKEN], select: ["__paste__"] });

    await oauth.login(callbacks);
    assert.equal(readConfig(dir).server, SERVER);
  });

  it("rejects a malformed pasted token without storing anything", async () => {
    const dir = freshDir();
    const oauth = createEriOAuth({ env: { ERI_SERVER: SERVER }, lang: "en", dir, fetch: deviceWorld().f });
    const { callbacks } = fakeCallbacks({ select: ["__paste__"], prompt: ["not a token!"] });
    await assert.rejects(() => oauth.login(callbacks), /not well formed/);
    assert.equal(readToken(dir), null);
  });

  it("an identity the server does not know: a clear error, nothing stored", async () => {
    const dir = freshDir();
    const world = deviceWorld({ exchangeStatus: 403 });
    const oauth = createEriOAuth({ env: { ERI_SERVER: SERVER }, lang: "en", dir, fetch: world.f, sleep: async () => {} });
    const { callbacks } = fakeCallbacks({ select: ["pocket-id"] });
    await assert.rejects(() => oauth.login(callbacks), /not linked to any ERI user/);
    assert.equal(readToken(dir), null);
  });

  it("refreshToken is a no-op (device tokens do not rotate); getApiKey reads the stored access token", async () => {
    const oauth = createEriOAuth({ env: {}, lang: "en", dir: freshDir() });
    const creds = { refresh: "", access: DEVICE_TOKEN, expires: 0 };
    assert.deepEqual(await oauth.refreshToken(creds, new AbortController().signal), creds);
    assert.equal(oauth.getApiKey(creds), DEVICE_TOKEN);
    assert.equal(oauth.getApiKey({ refresh: "", access: 7, expires: 0 } as never), "");
  });
});

describe("refreshModels: a session that started without a login picks up the server's models after /login", () => {
  it("fetches the just-logged-in server's models when the network is allowed", async () => {
    const dir = freshDir();
    const f = (async () => Response.json({ data: [{ id: "eri-high", context_window: 65536 }] })) as typeof fetch;
    const refresh = createEriRefreshModels({ dir, fetch: f });
    // login() already wrote this, same as createEriOAuth's login() does on success
    const { writeConfig } = await import("../src/store.ts");
    writeConfig(dir, { baseUrl: `${SERVER}/v1/code/llm/v1` });

    const models = await refresh({
      credential: { type: "oauth", refresh: "", access: DEVICE_TOKEN, expires: 0 },
      allowNetwork: true,
      signal: new AbortController().signal,
      publish: async () => true,
    } as never);
    assert.equal(models.length, 1);
    assert.equal((models[0] as { id: string }).id, "eri-high");
  });

  it("returns nothing offline, without a credential, or before any login wrote a baseUrl", async () => {
    const refresh = createEriRefreshModels({ dir: freshDir() });
    const base = { signal: new AbortController().signal, publish: async () => true } as const;
    assert.deepEqual(await refresh({ ...base, allowNetwork: false, credential: { type: "oauth", refresh: "", access: "x", expires: 0 } } as never), []);
    assert.deepEqual(await refresh({ ...base, allowNetwork: true } as never), []);
  });
});
