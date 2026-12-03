// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Where the model comes from (SPEC §776). QuERI has three sources and works with any of them, ERI server or not:
 *
 *   server  the models of the person's ERI server (provider `eri`): needs the network and a login
 *   local   a model on this machine (provider `local`, `eri login --local`) or any endpoint of the person's own
 *           in Pi's `models.json` (`eri model add-endpoint`): llama.cpp, MLX, Ollama, LM Studio, vLLM, a proxy
 *   api     the person's own API key at OpenRouter, Anthropic, Google Gemini, Mistral, OpenAI (Pi's built-in
 *           providers, with their catalog and prices)
 *
 * Pi already does the heavy part: every provider with a credential appears in `/model`, `--model provider/id`
 * selects one, and the choice made in `/model` is saved to Pi's `settings.json` (`defaultProvider`,
 * `defaultModel`). What was missing is the glue in this file: say which sources exist, write the endpoint a
 * person adds, and choose the starting model WITHOUT the server when the saved choice cannot work (the server
 * is off, the key is gone) instead of starting on a provider that answers «connection error».
 *
 * Pure logic plus small file helpers; no network here (probing is `eri model doctor`).
 */
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { PROVIDER_ID } from "@enricof64/eri-pi";
import { LOCAL_PROVIDER } from "./local.ts";

export type Source = "server" | "local" | "api";

/** The providers `eri` names. Ids and variables are Pi's own (`docs/providers.md`); Gemini is `google`. */
export const API_PROVIDERS = [
  { id: "openrouter", label: "OpenRouter", env: "OPENROUTER_API_KEY" },
  { id: "anthropic", label: "Anthropic (Claude)", env: "ANTHROPIC_API_KEY" },
  { id: "google", label: "Google Gemini", env: "GEMINI_API_KEY" },
  { id: "mistral", label: "Mistral", env: "MISTRAL_API_KEY" },
  { id: "openai", label: "OpenAI", env: "OPENAI_API_KEY" },
] as const;
export type ApiProviderId = (typeof API_PROVIDERS)[number]["id"];

export const apiProvider = (id: string) => API_PROVIDERS.find((p) => p.id === id);

/** Names an endpoint of the person's may not take: the three above, Pi's built-ins that matter and `eri`. */
const RESERVED = new Set<string>([PROVIDER_ID, LOCAL_PROVIDER, ...API_PROVIDERS.map((p) => p.id), "ollama-cloud", "azure", "bedrock", "vertex", "github-copilot", "xai", "groq", "deepseek"]);
export const ENDPOINT_NAME_RE = /^[a-z][a-z0-9-]{1,23}$/;
const MODEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$/;

type Raw = Record<string, unknown>;
const obj = (v: unknown): Raw => (v && typeof v === "object" && !Array.isArray(v) ? (v as Raw) : {});

export function readJsonObject(path: string): Raw {
  try {
    return obj(JSON.parse(readFileSync(path, "utf8")));
  } catch {
    return {};
  }
}

function writeJsonAtomic(path: string, v: unknown, mode: number): void {
  mkdirSync(join(path, ".."), { recursive: true, mode: 0o700 });
  const tmp = `${path}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(v, null, 2)}\n`, { mode });
  chmodSync(tmp, mode);
  renameSync(tmp, path);
}

// ── Pi's saved choice ───────────────────────────────────────────────────────────────────────────

export interface SavedDefault {
  provider?: string;
  model?: string;
}

/** What `/model` last saved (Pi's `settings.json`). */
export function readSavedDefault(dir: string): SavedDefault {
  const s = readJsonObject(join(dir, "settings.json"));
  return {
    provider: typeof s.defaultProvider === "string" && s.defaultProvider ? s.defaultProvider : undefined,
    model: typeof s.defaultModel === "string" && s.defaultModel ? s.defaultModel : undefined,
  };
}

/** The same write Pi's `/model` does, so `eri model use` and `/model` are one choice. Everything else in the file stays. */
export function writeSavedDefault(dir: string, d: SavedDefault): void {
  const path = join(dir, "settings.json");
  const cur = readJsonObject(path);
  const next: Raw = { ...cur, defaultProvider: d.provider, defaultModel: d.model };
  for (const k of ["defaultProvider", "defaultModel"]) if (next[k] === undefined) delete next[k];
  // keep the mode the file has (a 0600 settings.json must not become world-readable by rewriting it); a new one is 0600
  writeJsonAtomic(path, next, existsSync(path) ? statSync(path).mode & 0o777 : 0o600);
}

// ── the person's own endpoints (Pi's models.json) ───────────────────────────────────────────────

export interface EndpointSpec {
  name: string;
  baseUrl: string;
  model: string;
  /** Name of an environment variable holding the key; never the key itself. Absent = a local endpoint that needs none. */
  keyEnv?: string;
  contextWindow?: number;
  /** USD per million tokens, when the person knows them: gives the session cost. Both or neither. */
  priceIn?: number;
  priceOut?: number;
}

export interface EndpointInfo {
  name: string;
  baseUrl: string;
  models: string[];
  keyed: boolean;
  /** The variable the key comes from, when it is one. */
  keyEnv?: string;
}

/** Why `spec` cannot be saved, or null. */
export function checkEndpoint(spec: EndpointSpec): string | null {
  if (!ENDPOINT_NAME_RE.test(spec.name)) return "name: 2-24 characters, a-z 0-9 and -, starting with a letter";
  if (RESERVED.has(spec.name)) return `name «${spec.name}» is taken by a built-in provider`;
  if (!/^https?:\/\/[^/\s]+/.test(spec.baseUrl) || /[?#@]/.test(spec.baseUrl.replace(/^https?:\/\//, "").split("/")[0])) return "base URL: http(s)://host[:port]/v1, no credentials in it";
  if (!MODEL_ID_RE.test(spec.model)) return "model id not valid";
  if (spec.keyEnv !== undefined && !/^[A-Z][A-Z0-9_]{1,63}$/.test(spec.keyEnv)) return "--key-env is the NAME of an environment variable (e.g. MY_KEY), never the key";
  if (spec.contextWindow !== undefined && !(Number.isInteger(spec.contextWindow) && spec.contextWindow >= 2048 && spec.contextWindow <= 10_000_000)) return "context window: an integer from 2048";
  if ((spec.priceIn === undefined) !== (spec.priceOut === undefined)) return "give both --price-in and --price-out (USD per million tokens)";
  for (const p of [spec.priceIn, spec.priceOut]) if (p !== undefined && !(Number.isFinite(p) && p >= 0 && p <= 100_000)) return "price: a number of USD per million tokens";
  return null;
}

/** Adds or replaces `spec.model` on the endpoint `spec.name` in Pi's models.json, keeping everything else there. */
export function writeEndpoint(dir: string, spec: EndpointSpec): void {
  const path = join(dir, "models.json");
  const cur = readJsonObject(path);
  const providers = obj(cur.providers);
  const prev = obj(providers[spec.name]);
  const models = (Array.isArray(prev.models) ? (prev.models as Raw[]) : []).filter((m) => m?.id !== spec.model);
  const entry: Raw = { id: spec.model };
  if (spec.contextWindow) entry.contextWindow = spec.contextWindow;
  if (spec.priceIn !== undefined && spec.priceOut !== undefined) entry.cost = { input: spec.priceIn, output: spec.priceOut, cacheRead: 0, cacheWrite: 0 };
  providers[spec.name] = {
    ...prev,
    baseUrl: spec.baseUrl,
    api: "openai-completions",
    // `$NAME`: Pi reads the variable when it needs it; the key never reaches this file. No variable = the dummy a local server ignores
    apiKey: spec.keyEnv ? `$${spec.keyEnv}` : typeof prev.apiKey === "string" && prev.apiKey ? prev.apiKey : "local",
    models: [...models, entry],
  };
  writeJsonAtomic(path, { ...cur, providers }, 0o600);
}

/** True when the endpoint existed. */
export function removeEndpoint(dir: string, name: string): boolean {
  const path = join(dir, "models.json");
  const cur = readJsonObject(path);
  const providers = { ...obj(cur.providers) };
  if (!(name in providers) || RESERVED.has(name)) return false;
  delete providers[name];
  writeJsonAtomic(path, { ...cur, providers }, 0o600);
  return true;
}

/** The providers of models.json that are the person's endpoints (not `local`, which `eri login --local` owns). */
export function listEndpoints(dir: string, env: NodeJS.ProcessEnv): EndpointInfo[] {
  const providers = obj(readJsonObject(join(dir, "models.json")).providers);
  const out: EndpointInfo[] = [];
  for (const [name, v] of Object.entries(providers)) {
    const p = obj(v);
    if (typeof p.baseUrl !== "string") continue;
    const models = (Array.isArray(p.models) ? (p.models as Raw[]) : []).map((m) => m?.id).filter((x): x is string => typeof x === "string");
    const key = typeof p.apiKey === "string" ? p.apiKey : "";
    const m = /^\$\{?([A-Z][A-Z0-9_]*)\}?$/.exec(key);
    out.push({ name, baseUrl: p.baseUrl, models, keyed: m ? !!env[m[1]] : key !== "", keyEnv: m?.[1] });
  }
  return out;
}

// ── keys ────────────────────────────────────────────────────────────────────────────────────────

/** Another place a key may live (the system keychain: `eri key`): asked last, never throws. */
export type KeyResolver = (provider: string) => boolean;

/** Whether `provider` has a credential Pi will find: its variable, an `auth.json` entry, or a resolver. Never reads the value out. */
export function hasKey(provider: string, dir: string, env: NodeJS.ProcessEnv, resolvers: readonly KeyResolver[] = []): boolean {
  const p = apiProvider(provider);
  if (p && env[p.env]) return true;
  if (provider === "anthropic" && (env.ANTHROPIC_OAUTH_TOKEN || env.ANTHROPIC_AUTH_TOKEN)) return true;
  const a = obj(obj(readJsonObject(join(dir, "auth.json")))[provider]);
  if ((typeof a.key === "string" && a.key !== "") || a.type === "oauth" || typeof a.access === "string") return true;
  return resolvers.some((r) => {
    try {
      return r(provider);
    } catch {
      return false;
    }
  });
}

// ── the choice of the starting model ────────────────────────────────────────────────────────────

export interface StartInput {
  /** What Pi saved last (`/model`). */
  saved: SavedDefault;
  /** The server's models, only when it was logged in AND answered; null otherwise (off, no network, no login). */
  server: { models: readonly string[]; start: string | null } | null;
  /** `eri login --local`. */
  local: { model: string } | null;
  endpoints: readonly EndpointInfo[];
  /** Whether a built-in provider has a key. */
  keyed: (provider: string) => boolean;
}

export interface StartChoice {
  /** Arguments to put in front of Pi's: empty = Pi applies its own saved default. */
  args: string[];
  source: Source | null;
  /** The saved choice could not work and was replaced: what it was. */
  replaced?: string;
}

function usable(provider: string, model: string | undefined, i: StartInput): boolean {
  if (provider === PROVIDER_ID) return !!i.server && (!model || i.server.models.length === 0 || i.server.models.includes(model));
  if (provider === LOCAL_PROVIDER) return !!i.local;
  const ep = i.endpoints.find((e) => e.name === provider);
  if (ep) return ep.keyed && (!model || ep.models.includes(model));
  return !!apiProvider(provider) && i.keyed(provider);
}

export const sourceOf = (provider: string): Source => (provider === PROVIDER_ID ? "server" : provider === LOCAL_PROVIDER ? "local" : "api");

/**
 * The starting model. The saved choice wins when it can work now; otherwise the first source that can:
 * the server (when it answered), the local model, an endpoint of the person's, a provider with a key.
 * Nothing available = no arguments (Pi says there is no model, the CLI says how to add one).
 */
export function chooseStart(i: StartInput): StartChoice {
  const { provider: sp, model: sm } = i.saved;
  if (sp && usable(sp, sm, i)) return { args: [], source: sourceOf(sp) };
  const replaced = sp ? `${sp}${sm ? `/${sm}` : ""}` : undefined;
  const pick = (provider: string, model?: string): StartChoice => ({ args: ["--provider", provider, ...(model ? ["--model", model] : [])], source: sourceOf(provider), replaced });
  if (i.server?.start) return pick(PROVIDER_ID, i.server.start);
  if (i.local) return pick(LOCAL_PROVIDER, i.local.model);
  const ep = i.endpoints.find((e) => e.keyed && e.models.length);
  if (ep) return pick(ep.name, ep.models[0]);
  const api = API_PROVIDERS.find((p) => i.keyed(p.id));
  if (api) return pick(api.id);
  return { args: [], source: null, replaced };
}

/**
 * `--model server` and `--model local` name a SOURCE (the model is the one that source starts with); anything else
 * is Pi's own `--model [provider/]id`. Returns the arguments with the alias replaced, or an error text.
 */
export function expandSourceAlias(piArgs: readonly string[], i: Pick<StartInput, "server" | "local">, saved: { eriModel?: string }): { args: string[] } | { error: "noServer" | "noLocal" } {
  const out = [...piArgs];
  for (let k = 0; k < out.length; k++) {
    if (out[k] === "--") break;
    const eq = out[k].startsWith("--model=");
    if (out[k] !== "--model" && !eq) continue;
    const v = eq ? out[k].slice("--model=".length) : out[k + 1];
    if (v === "local") {
      if (!i.local) return { error: "noLocal" };
      out.splice(k, eq ? 1 : 2, "--provider", LOCAL_PROVIDER, "--model", i.local.model);
    } else if (v === "server") {
      const m = i.server?.start ?? saved.eriModel;
      if (!i.server || !m) return { error: "noServer" };
      out.splice(k, eq ? 1 : 2, "--provider", PROVIDER_ID, "--model", m);
    }
    break;
  }
  return { args: out };
}
