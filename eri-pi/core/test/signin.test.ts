// SPDX-License-Identifier: AGPL-3.0-only
/**
 * signin.ts against a fake identity provider and a fake ERI server on
 * loopback (real `fetch`, real HTTP): providers, discovery, the device grant
 * (pending, slow_down, expired, denied), the exchange and the logout.
 */
import assert from "node:assert/strict";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, describe, it } from "node:test";
import {
  deviceProviders,
  exchangeIdToken,
  fetchProviders,
  pollDeviceToken,
  probeProviders,
  resolveDeviceEndpoints,
  revokeDeviceToken,
  startDeviceFlow,
  type AuthProvider,
  type DeviceStart,
} from "../src/signin.ts";

type Handler = (req: IncomingMessage, body: string) => { status?: number; json?: unknown };

const routes = new Map<string, Handler>();
const seen: { method: string; path: string; body: string; auth?: string }[] = [];
let base = "";

const server = createServer((req: IncomingMessage, res: ServerResponse) => {
  let body = "";
  req.on("data", (c) => (body += c));
  req.on("end", () => {
    const path = (req.url ?? "").split("?")[0];
    seen.push({ method: req.method ?? "", path, body, auth: req.headers.authorization });
    const h = routes.get(`${req.method} ${path}`);
    const out = h ? h(req, body) : { status: 404, json: { error: "not_found" } };
    res.writeHead(out.status ?? 200, { "content-type": "application/json" });
    res.end(JSON.stringify(out.json ?? {}));
  });
});

before(async () => {
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
after(() => server.close());

const reset = () => {
  routes.clear();
  seen.length = 0;
};

const provider = (over: Partial<AuthProvider> = {}): AuthProvider => ({
  id: "pocket-id",
  name: "Pocket ID",
  type: "oidc",
  issuer: base,
  client_id: "eri-apps",
  scopes: ["openid", "profile", "email"],
  flows: ["device", "pkce"],
  ...over,
});

const START: DeviceStart = { deviceCode: "dev-123", userCode: "ABCD-EFGH", verificationUri: "x", expiresIn: 600, interval: 5 };

describe("providers", () => {
  it("lists the server's providers, the default first, and drops unusable entries", async () => {
    reset();
    routes.set("GET /v1/auth/providers", () => ({
      json: {
        default: "kc",
        providers: [
          { id: "pocket-id", name: "Pocket ID", issuer: "https://a.example.test", client_id: "c1", flows: ["device", "pkce"] },
          { id: "kc", name: "Keycloak", issuer: "https://k.example.test", client_id: "c2", flows: ["pkce"] },
          { id: "Bad Id", issuer: "https://x.example.test", client_id: "c3" },
          { id: "nocid", issuer: "https://x.example.test" },
          { id: "ldap", type: "ldap", issuer: "https://x.example.test", client_id: "c4" },
        ],
      },
    }));
    const list = (await fetchProviders(base))!;
    assert.deepEqual(
      list.map((p) => p.id),
      ["kc", "pocket-id"],
    );
    assert.deepEqual(
      deviceProviders(list).map((p) => p.id),
      ["pocket-id"],
    );
    assert.deepEqual(list[1].scopes, ["openid", "profile", "email"]);
  });

  it("a server that predates sign-in (404) has none; an unreachable one is null", async () => {
    reset();
    assert.deepEqual(await fetchProviders(base), []);
    assert.equal(await fetchProviders("http://127.0.0.1:1"), null);
  });

  it("probeProviders says why a server could not be asked: the network code, or the HTTP status", async () => {
    const blocked = (async () => {
      throw Object.assign(new TypeError("fetch failed"), { cause: { code: "EHOSTUNREACH" } });
    }) as unknown as typeof fetch;
    assert.deepEqual(await probeProviders(base, { fetch: blocked }), { unreachable: true, code: "EHOSTUNREACH" });
    const bad = (async () => new Response("{}", { status: 502 })) as unknown as typeof fetch;
    assert.deepEqual(await probeProviders(base, { fetch: bad }), { unreachable: true, code: "HTTP 502" });
    assert.equal(await fetchProviders(base, { fetch: bad }), null);
    const missing = (async () => new Response("{}", { status: 404 })) as unknown as typeof fetch;
    assert.deepEqual(await fetchProviders(base, { fetch: missing }), []);
  });
});

describe("discovery", () => {
  it("takes the endpoints from the server, else from the provider's discovery document", async () => {
    reset();
    const given = provider({ device_authorization_endpoint: `${base}/dev`, token_endpoint: `${base}/tok` });
    assert.deepEqual(await resolveDeviceEndpoints(given), { device: `${base}/dev`, token: `${base}/tok` });
    assert.equal(seen.length, 0);
    routes.set("GET /.well-known/openid-configuration", () => ({
      json: { issuer: base, device_authorization_endpoint: `${base}/api/oidc/device/authorize`, token_endpoint: `${base}/api/oidc/token` },
    }));
    assert.deepEqual(await resolveDeviceEndpoints(provider()), {
      device: `${base}/api/oidc/device/authorize`,
      token: `${base}/api/oidc/token`,
    });
  });

  it("refuses a discovery document of another issuer, and plain http to a public host", async () => {
    reset();
    routes.set("GET /.well-known/openid-configuration", () => ({
      json: { issuer: "https://evil.example.test", device_authorization_endpoint: `${base}/d`, token_endpoint: `${base}/t` },
    }));
    assert.equal(await resolveDeviceEndpoints(provider()), null);
    const http = provider({ device_authorization_endpoint: "http://idp.example.test/d", token_endpoint: "https://idp.example.test/t" });
    assert.equal(await resolveDeviceEndpoints(http), null);
  });
});

describe("device grant", () => {
  it("asks for a code with the client id and the scopes", async () => {
    reset();
    routes.set("POST /dev", () => ({
      json: {
        device_code: "dev-123",
        user_code: "ABCD-EFGH",
        verification_uri: `${base}/device`,
        verification_uri_complete: `${base}/device?code=ABCD-EFGH`,
        expires_in: 300,
        interval: 3,
      },
    }));
    const s = (await startDeviceFlow(provider(), { device: `${base}/dev` }))!;
    assert.equal(s.userCode, "ABCD-EFGH");
    assert.equal(s.interval, 3);
    assert.equal(s.verificationUriComplete, `${base}/device?code=ABCD-EFGH`);
    const sent = new URLSearchParams(seen[0].body);
    assert.equal(sent.get("client_id"), "eri-apps");
    assert.equal(sent.get("scope"), "openid profile email");
  });

  it("a provider without the device grant gives no code", async () => {
    reset();
    routes.set("POST /dev", () => ({ status: 400, json: { error: "unauthorized_client" } }));
    assert.equal(await startDeviceFlow(provider(), { device: `${base}/dev` }), null);
  });

  it("polls through authorization_pending and slow_down to the id_token", async () => {
    reset();
    const answers = [
      { status: 400, json: { error: "authorization_pending" } },
      { status: 400, json: { error: "slow_down" } },
      { status: 400, json: { error: "authorization_pending" } },
      { json: { access_token: "at", id_token: "id.jwt.sig", token_type: "Bearer" } },
    ];
    routes.set("POST /tok", () => answers.shift()!);
    const slept: number[] = [];
    const r = await pollDeviceToken(provider(), { token: `${base}/tok` }, START, { sleep: async (ms) => void slept.push(ms) });
    assert.deepEqual(r, { idToken: "id.jwt.sig" });
    assert.deepEqual(slept, [5000, 5000, 10000, 10000]);
    const sent = new URLSearchParams(seen[0].body);
    assert.equal(sent.get("grant_type"), "urn:ietf:params:oauth:grant-type:device_code");
    assert.equal(sent.get("device_code"), "dev-123");
    assert.equal(sent.get("client_id"), "eri-apps");
  });

  it("stops on expired_token, access_denied, an unknown error and the deadline", async () => {
    const sleep = async () => {};
    for (const [error, want] of [
      ["expired_token", "expired"],
      ["access_denied", "denied"],
      ["invalid_grant", "failed"],
    ] as const) {
      reset();
      routes.set("POST /tok", () => ({ status: 400, json: { error } }));
      assert.deepEqual(await pollDeviceToken(provider(), { token: `${base}/tok` }, START, { sleep }), { error: want });
    }
    reset();
    routes.set("POST /tok", () => ({ status: 400, json: { error: "authorization_pending" } }));
    let t = 0;
    const r = await pollDeviceToken(provider(), { token: `${base}/tok` }, START, {
      sleep: async (ms) => void (t += ms),
      now: () => t,
    });
    assert.deepEqual(r, { error: "expired" });
    assert.equal(seen.length, 120);
  });

  it("a success without an id_token is a failure (no openid scope)", async () => {
    reset();
    routes.set("POST /tok", () => ({ json: { access_token: "at" } }));
    assert.deepEqual(await pollDeviceToken(provider(), { token: `${base}/tok` }, START, { sleep: async () => {} }), {
      error: "failed",
    });
  });
});

describe("exchange and logout", () => {
  it("sends the id_token and the device once, and returns the device token", async () => {
    reset();
    routes.set("POST /v1/auth/exchange", () => ({
      json: { token: "sbmcp_x", name: "app-alice-eri-cli-mac", user_id: "alice", label: "Alice · mac", expires_at: "2027-10-20" },
    }));
    const r = await exchangeIdToken(base, "pocket-id", "id.jwt.sig", { kind: "cli", name: "mac", app: "cli" });
    assert.deepEqual(r, { token: "sbmcp_x", name: "app-alice-eri-cli-mac", userId: "alice", label: "Alice · mac", expiresAt: "2027-10-20" });
    assert.deepEqual(JSON.parse(seen[0].body), {
      provider: "pocket-id",
      id_token: "id.jwt.sig",
      device: { kind: "cli", name: "mac", app: "cli" },
    });
  });

  it("returns the server's error code and status", async () => {
    reset();
    routes.set("POST /v1/auth/exchange", () => ({ status: 403, json: { error: { code: "auth.identity_unknown", message: "x" } } }));
    assert.deepEqual(await exchangeIdToken(base, "pocket-id", "t", { kind: "cli", name: "m", app: "cli" }), {
      error: "auth.identity_unknown",
      status: 403,
    });
    const down = await exchangeIdToken("http://127.0.0.1:1", "p", "t", { kind: "cli", name: "m", app: "cli" });
    assert.ok("error" in down && down.status === 0);
  });

  it("revokes with the device token as bearer", async () => {
    reset();
    routes.set("POST /v1/auth/logout", () => ({ json: { revoked: "app-alice-eri-cli-mac" } }));
    assert.equal(await revokeDeviceToken(base, "sbmcp_x"), "revoked");
    assert.equal(seen[0].auth, "Bearer sbmcp_x");
    routes.set("POST /v1/auth/logout", () => ({ status: 401, json: {} }));
    assert.equal(await revokeDeviceToken(base, "sbmcp_x"), "invalid");
    assert.equal(await revokeDeviceToken("http://127.0.0.1:1", "sbmcp_x"), "unreachable");
  });
});
