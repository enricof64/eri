// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Sign-in with the ERI server's identity provider (SPEC §94, ADR 0007), the
 * UI-free half: the CLI draws the prompts, ERI Code can reuse the rest.
 *
 *   1. `GET {server}/v1/auth/providers`: which providers this server trusts
 *      (none in this package's code: a self-hosted server lists its own);
 *   2. the provider's endpoints, from that answer or else its discovery
 *      document (`{issuer}/.well-known/openid-configuration`);
 *   3. the device authorization grant (RFC 8628): a code and a URL the person
 *      opens anywhere, then polling of the token endpoint for the `id_token`;
 *   4. `POST {server}/v1/auth/exchange`: the `id_token` once, for the same
 *      `sbmcp_` device token «Collega l'app» gives. The provider's tokens are
 *      never stored.
 *
 * `POST {server}/v1/auth/logout` revokes the device token on the server.
 * Every network call takes an injectable `fetch` (and polling a `sleep`), so
 * the tests drive a fake provider; no token is ever logged or thrown.
 */
import { checkBaseUrl, normalizeBaseUrl, type Fetch } from "./provider.ts";

export interface AuthProvider {
  id: string;
  name: string;
  icon?: string | null;
  type: string;
  issuer: string;
  client_id: string;
  scopes: string[];
  flows: string[];
  authorization_endpoint?: string;
  token_endpoint?: string;
  device_authorization_endpoint?: string;
}

export interface SignInOptions {
  fetch?: Fetch;
  /** Plain http to a public host (ERI_ALLOW_HTTP=1). */
  allowHttp?: boolean;
  timeoutMs?: number;
}

const ID_RX = /^[a-z0-9][a-z0-9_-]{0,31}$/;

function str(v: unknown): string | undefined {
  return typeof v === "string" && v.trim() ? v.trim() : undefined;
}

function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string" && !!x.trim()) : [];
}

async function getJson(url: string, o: SignInOptions): Promise<unknown> {
  try {
    const res = await (o.fetch ?? fetch)(url, {
      headers: { accept: "application/json" },
      signal: AbortSignal.timeout(o.timeoutMs ?? 10000),
      redirect: "error",
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

/** One provider of `/v1/auth/providers`, or null when the entry is unusable. */
export function parseProvider(raw: unknown): AuthProvider | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const id = str(r.id);
  const issuer = str(r.issuer);
  const clientId = str(r.client_id);
  const type = str(r.type) ?? "oidc";
  if (!id || !ID_RX.test(id) || type !== "oidc" || !issuer || !clientId) return null;
  const scopes = strings(r.scopes);
  const flows = strings(r.flows);
  const p: AuthProvider = {
    id,
    name: str(r.name) ?? id,
    icon: str(r.icon) ?? null,
    type,
    issuer,
    client_id: clientId,
    scopes: scopes.length ? scopes : ["openid", "profile", "email"],
    flows: flows.length ? flows : ["device", "pkce"],
  };
  for (const k of ["authorization_endpoint", "token_endpoint", "device_authorization_endpoint"] as const) {
    const v = str(r[k]);
    if (v) p[k] = v;
  }
  return p;
}

/** Why the server could not be reached: the network error code, or `HTTP <status>`. */
export interface ProvidersUnreachable {
  unreachable: true;
  code?: string;
}

/** The error code behind a failed fetch (`cause.code`, or `ETIMEDOUT` on a timeout). */
function netCode(e: unknown): string | undefined {
  const codeOf = (v: unknown): string | undefined =>
    typeof v === "object" && v !== null && "code" in v && typeof v.code === "string" ? v.code : undefined;
  if (typeof e !== "object" || e === null) return undefined;
  const cause = "cause" in e ? codeOf(e.cause) : undefined;
  if (cause) return cause;
  if ("name" in e && e.name === "TimeoutError") return "ETIMEDOUT";
  return codeOf(e);
}

/**
 * Like `fetchProviders`, but says why a server could not be asked: the
 * `EHOSTUNREACH` of a blocked network, an HTTP error status, and so on.
 */
export async function probeProviders(server: string, o: SignInOptions = {}): Promise<AuthProvider[] | ProvidersUnreachable> {
  let res: Response;
  try {
    res = await (o.fetch ?? fetch)(`${normalizeBaseUrl(server)}/v1/auth/providers`, {
      headers: { accept: "application/json" },
      signal: AbortSignal.timeout(o.timeoutMs ?? 10000),
      redirect: "error",
    });
  } catch (e) {
    return { unreachable: true, code: netCode(e) };
  }
  if (res.status === 404) return [];
  if (!res.ok) return { unreachable: true, code: `HTTP ${res.status}` };
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    return [];
  }
  const b = (body && typeof body === "object" ? body : {}) as Record<string, unknown>;
  const list = (Array.isArray(b.providers) ? b.providers : []).map(parseProvider).filter((p): p is AuthProvider => !!p);
  const def = str(b.default);
  return def ? [...list.filter((p) => p.id === def), ...list.filter((p) => p.id !== def)] : list;
}

/**
 * The providers the server offers, default first. `[]` = none configured, or
 * a server that predates SPEC §94 (404); null = unreachable.
 */
export async function fetchProviders(server: string, o: SignInOptions = {}): Promise<AuthProvider[] | null> {
  const r = await probeProviders(server, o);
  return Array.isArray(r) ? r : null;
}

/** Providers that can sign in a terminal: the device grant. */
export function deviceProviders(list: readonly AuthProvider[]): AuthProvider[] {
  return list.filter((p) => p.flows.includes("device"));
}

/**
 * The provider with its device and token endpoints: from the server's answer,
 * else the provider's discovery document. Null when they are missing or not
 * https (plain http only to loopback/private hosts, or with `allowHttp`).
 */
export async function resolveDeviceEndpoints(
  p: AuthProvider,
  o: SignInOptions = {},
): Promise<{ device: string; token: string } | null> {
  let device = p.device_authorization_endpoint;
  let token = p.token_endpoint;
  if (!device || !token) {
    const d = (await getJson(`${normalizeBaseUrl(p.issuer)}/.well-known/openid-configuration`, o)) as Record<
      string,
      unknown
    > | null;
    if (!d || typeof d !== "object" || normalizeBaseUrl(String(d.issuer ?? "")) !== normalizeBaseUrl(p.issuer)) return null;
    device ??= str(d.device_authorization_endpoint);
    token ??= str(d.token_endpoint);
  }
  if (!device || !token) return null;
  for (const u of [device, token]) if (checkBaseUrl(u, o.allowHttp ?? false)) return null;
  return { device, token };
}

export interface DeviceStart {
  deviceCode: string;
  userCode: string;
  verificationUri: string;
  /** The URL with the code already in it, when the provider offers one. */
  verificationUriComplete?: string;
  expiresIn: number;
  interval: number;
}

const form = (fields: Record<string, string>) => new URLSearchParams(fields).toString();
const FORM_HEADERS = { "content-type": "application/x-www-form-urlencoded", accept: "application/json" };

/** RFC 8628 §3.1–3.2: ask the provider for a device code. */
export async function startDeviceFlow(
  p: AuthProvider,
  endpoints: { device: string },
  o: SignInOptions = {},
): Promise<DeviceStart | null> {
  let body: Record<string, unknown>;
  try {
    const res = await (o.fetch ?? fetch)(endpoints.device, {
      method: "POST",
      headers: FORM_HEADERS,
      body: form({ client_id: p.client_id, scope: p.scopes.join(" ") }),
      signal: AbortSignal.timeout(o.timeoutMs ?? 10000),
      redirect: "error",
    });
    if (!res.ok) return null;
    body = (await res.json()) as Record<string, unknown>;
  } catch {
    return null;
  }
  const deviceCode = str(body?.device_code);
  const userCode = str(body?.user_code);
  const verificationUri = str(body?.verification_uri) ?? str(body?.verification_url);
  if (!deviceCode || !userCode || !verificationUri) return null;
  const n = (v: unknown, d: number) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : d);
  const complete = str(body.verification_uri_complete);
  return {
    deviceCode,
    userCode,
    verificationUri,
    ...(complete ? { verificationUriComplete: complete } : {}),
    expiresIn: n(body.expires_in, 600),
    interval: n(body.interval, 5),
  };
}

export type DevicePoll = { idToken: string } | { error: "expired" | "denied" | "failed" };

export interface PollOptions extends SignInOptions {
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

/**
 * RFC 8628 §3.4–3.5: poll the token endpoint until the person approves
 * (`id_token`), refuses (`denied`), or the code expires. `slow_down` adds
 * five seconds to the interval, as the RFC says; a network error is retried
 * at the same pace until the deadline.
 */
export async function pollDeviceToken(
  p: AuthProvider,
  endpoints: { token: string },
  start: DeviceStart,
  o: PollOptions = {},
): Promise<DevicePoll> {
  const sleep = o.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)));
  const now = o.now ?? Date.now;
  const deadline = now() + start.expiresIn * 1000;
  let interval = start.interval;
  for (;;) {
    await sleep(interval * 1000);
    if (now() > deadline) return { error: "expired" };
    let status = 0;
    let body: Record<string, unknown> = {};
    try {
      const res = await (o.fetch ?? fetch)(endpoints.token, {
        method: "POST",
        headers: FORM_HEADERS,
        body: form({
          grant_type: "urn:ietf:params:oauth:grant-type:device_code",
          device_code: start.deviceCode,
          client_id: p.client_id,
        }),
        signal: AbortSignal.timeout(o.timeoutMs ?? 15000),
        redirect: "error",
      });
      status = res.status;
      body = ((await res.json().catch(() => ({}))) ?? {}) as Record<string, unknown>;
    } catch {
      continue;
    }
    if (status >= 200 && status < 300) {
      const idToken = str(body.id_token);
      return idToken ? { idToken } : { error: "failed" };
    }
    switch (body.error) {
      case "authorization_pending":
        continue;
      case "slow_down":
        interval += 5;
        continue;
      case "expired_token":
        return { error: "expired" };
      case "access_denied":
        return { error: "denied" };
      default:
        return { error: "failed" };
    }
  }
}

export interface DeviceInfo {
  kind: "app" | "cli";
  name: string;
  app: string;
}

export type Exchange =
  | { token: string; name: string; userId: string; label?: string; expiresAt?: string }
  | { error: string; status: number };

/**
 * `POST {server}/v1/auth/exchange`: the provider's `id_token` for a device
 * token. On failure, the server's error code (`auth.identity_unknown`, …) and
 * HTTP status; status 0 = unreachable.
 */
export async function exchangeIdToken(
  server: string,
  provider: string,
  idToken: string,
  device: DeviceInfo,
  o: SignInOptions & { nonce?: string } = {},
): Promise<Exchange> {
  let res: Response;
  try {
    res = await (o.fetch ?? fetch)(`${normalizeBaseUrl(server)}/v1/auth/exchange`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({ provider, id_token: idToken, ...(o.nonce ? { nonce: o.nonce } : {}), device }),
      signal: AbortSignal.timeout(o.timeoutMs ?? 15000),
      redirect: "error",
    });
  } catch {
    return { error: "auth.unavailable", status: 0 };
  }
  const body = ((await res.json().catch(() => ({}))) ?? {}) as Record<string, unknown>;
  if (!res.ok) {
    const err = (body.error && typeof body.error === "object" ? (body.error as Record<string, unknown>).code : undefined) ?? "";
    return { error: typeof err === "string" && err ? err : `http.${res.status}`, status: res.status };
  }
  const token = str(body.token);
  const name = str(body.name);
  if (!token || !name) return { error: "auth.bad_response", status: res.status };
  return {
    token,
    name,
    userId: str(body.user_id) ?? "",
    ...(str(body.label) ? { label: str(body.label) } : {}),
    ...(str(body.expires_at) ? { expiresAt: str(body.expires_at) } : {}),
  };
}

/**
 * `POST {server}/v1/auth/logout` with the device token: the server revokes
 * that token. `"invalid"`: the server no longer knows it (already revoked or
 * expired), `"unreachable"`: anything else.
 */
export async function revokeDeviceToken(
  server: string,
  token: string,
  o: SignInOptions = {},
): Promise<"revoked" | "invalid" | "unreachable"> {
  try {
    const res = await (o.fetch ?? fetch)(`${normalizeBaseUrl(server)}/v1/auth/logout`, {
      method: "POST",
      headers: { authorization: `Bearer ${token}`, accept: "application/json" },
      signal: AbortSignal.timeout(o.timeoutMs ?? 5000),
      redirect: "error",
    });
    if (res.ok) return "revoked";
    if (res.status === 401 || res.status === 403) return "invalid";
    return "unreachable";
  } catch {
    return "unreachable";
  }
}
