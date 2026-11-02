/**
 * The `eri` model provider: ERI's models behind an OpenAI-compatible endpoint
 * (plan §4, Models). In M0 the endpoint and its bearer token are given by the
 * person (`eri login --token-stdin`); from M1 brain-assist hands out a
 * short-lived code-egress token for a device-login identity (plan §6.1).
 *
 * The model entries match what the ERI Code runner writes into Pi's
 * models.json for the same provider (code-runner/code_runner/engine.py,
 * `PiEngine.config_files`): same provider id, same API, same limits and
 * compatibility flags, so a turn behaves the same in the CLI and in ERI Code.
 */

import { DEFAULT_CONTEXT_MARGIN, effectiveWindow } from "./context.ts";

/** Provider id: the same one the runner uses (`PiEngine.PROVIDER`). */
export const PROVIDER_ID = "eri";

/**
 * Runner defaults when the registry does not say (engine.py). The registry's
 * `context_window` is the backend's context; Pi is given it minus the margin
 * (SPEC §141, `effectiveWindow`).
 */
export const DEFAULT_CONTEXT_WINDOW = 122880;
export const DEFAULT_MAX_TOKENS = 16384;

export interface EriEndpoint {
  /** OpenAI-compatible base URL, ending before `/chat/completions` (e.g. `https://…/v1`). */
  baseUrl: string;
  /** Bearer token for that endpoint. Never logged, never put in env or argv. */
  token: string;
}

export interface ChatModel {
  id: string;
  name: string;
  api: "openai-completions";
  input: ("text" | "image")[];
  reasoning: boolean;
  contextWindow: number;
  maxTokens: number;
  cost: { input: number; output: number; cacheRead: number; cacheWrite: number };
  compat: { maxTokensField: "max_tokens"; supportsStore: false };
}

/** A model as an endpoint lists it: ERI's `/v1/code/llm/v1/models` adds its limits and label. */
export interface ModelInfo {
  id: string;
  name?: string;
  contextWindow?: number;
  maxTokens?: number;
}

export function chatModel(m: ModelInfo | string, margin: number = DEFAULT_CONTEXT_MARGIN): ChatModel {
  const info = typeof m === "string" ? { id: m } : m;
  return {
    id: info.id,
    name: info.name || info.id,
    api: "openai-completions",
    input: ["text"],
    // LiteLLM aliases do the thinking server side (same as the runner)
    reasoning: false,
    contextWindow: effectiveWindow(info.contextWindow ?? DEFAULT_CONTEXT_WINDOW, margin),
    maxTokens: info.maxTokens ?? DEFAULT_MAX_TOKENS,
    // ERI's models are self-hosted or billed by the server: no per-token price on the client
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    compat: { maxTokensField: "max_tokens", supportsStore: false },
  };
}

/** RFC 6750 token68: the only shape accepted, so a token can never be read as `$ENV` or `!command`. */
const TOKEN_RE = /^[A-Za-z0-9._~+/=-]{8,4096}$/;

export function isValidToken(token: string): boolean {
  return TOKEN_RE.test(token);
}

/** Model ids as the registry and LiteLLM write them; anything else is dropped. */
const MODEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$/;

const positiveInt = (v: unknown, max: number): number | undefined =>
  typeof v === "number" && Number.isInteger(v) && v > 0 && v <= max ? v : undefined;

/** The models of an OpenAI `GET /models` answer, deduplicated, in server order. */
export function parseModelList(body: unknown): ModelInfo[] {
  const data = (body as { data?: unknown } | null)?.data;
  if (!Array.isArray(data)) return [];
  const out: ModelInfo[] = [];
  for (const m of data) {
    const r = (m ?? {}) as Record<string, unknown>;
    const id = r.id;
    if (typeof id !== "string" || !MODEL_ID_RE.test(id) || out.some((o) => o.id === id)) continue;
    const info: ModelInfo = { id };
    if (typeof r.name === "string" && r.name.trim() && r.name.length <= 80) info.name = r.name.trim();
    const cw = positiveInt(r.context_window, 10_000_000);
    const mt = positiveInt(r.max_tokens, 1_000_000);
    if (cw) info.contextWindow = cw;
    if (mt) info.maxTokens = mt;
    out.push(info);
  }
  return out;
}

const LOOPBACK_OR_PRIVATE =
  /^(localhost|127(?:\.\d{1,3}){3}|\[::1\]|10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})$/i;

/**
 * Why `baseUrl` cannot carry a bearer token, or null when it can.
 * `https` always; plain `http` only to a loopback or private-range address
 * (a LAN install), or with `allowHttp` (ERI_ALLOW_HTTP=1).
 */
export function checkBaseUrl(baseUrl: string, allowHttp = false): string | null {
  let u: URL;
  try {
    u = new URL(baseUrl);
  } catch {
    return "not a URL";
  }
  if (u.username || u.password) return "credentials in the URL";
  if (u.search || u.hash) return "query or fragment in the URL";
  if (u.protocol === "https:") return null;
  if (u.protocol !== "http:") return `unsupported scheme ${u.protocol}`;
  if (allowHttp || LOOPBACK_OR_PRIVATE.test(u.hostname)) return null;
  return "plain http to a public host (use https, or ERI_ALLOW_HTTP=1)";
}

export function normalizeBaseUrl(baseUrl: string): string {
  return baseUrl.trim().replace(/\/+$/, "");
}

export type Fetch = typeof fetch;

/**
 * The models this endpoint offers to this token (`GET {baseUrl}/models`).
 * `"unauthorized"`: 401/403 (log in again); `"not_found"`: 404 (no such
 * endpoint, or the server has local sessions off); null: unreachable,
 * timeout, another error.
 */
export async function fetchModels(
  ep: EriEndpoint,
  opts: { fetch?: Fetch; timeoutMs?: number } = {},
): Promise<ModelInfo[] | "unauthorized" | "not_found" | null> {
  const f = opts.fetch ?? fetch;
  try {
    const res = await f(`${normalizeBaseUrl(ep.baseUrl)}/models`, {
      headers: { authorization: `Bearer ${ep.token}`, accept: "application/json" },
      signal: AbortSignal.timeout(opts.timeoutMs ?? 5000),
      redirect: "error",
    });
    if (res.status === 401 || res.status === 403) return "unauthorized";
    if (res.status === 404) return "not_found";
    if (!res.ok) return null;
    return parseModelList(await res.json());
  } catch {
    return null;
  }
}

/** The provider registration Pi takes (`pi.registerProvider("eri", …)`). */
export function providerConfig(ep: EriEndpoint, models: readonly (ModelInfo | string)[], margin: number = DEFAULT_CONTEXT_MARGIN) {
  return {
    name: "ERI",
    baseUrl: normalizeBaseUrl(ep.baseUrl),
    api: "openai-completions" as const,
    // a validated token68 literal: Pi would expand `$…` or run `!…`, the regex rules both out
    apiKey: ep.token,
    models: models.map((m) => chatModel(m, margin)),
  };
}

/**
 * The model a new session starts with: the person's choice when the endpoint
 * offers it, otherwise the endpoint's first model; null when there is none.
 */
export function pickModel(available: readonly (ModelInfo | string)[], preferred?: string | null): string | null {
  const ids = available.map((m) => (typeof m === "string" ? m : m.id));
  if (preferred && ids.includes(preferred)) return preferred;
  return ids[0] ?? null;
}
