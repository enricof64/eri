// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Finding and checking a model server on this machine (SPEC §780): llama.cpp's `llama-server`, MLX's `mlx_lm.server`,
 * Ollama, LM Studio, vLLM, anything that speaks the OpenAI API.
 *
 * Three questions, each answered by asking the server, never by guessing from a name:
 *
 *   detectLocal   which endpoints are up on localhost, and which models do they expose?
 *   contextOf     how much context does the model REALLY have here? (the number that decides if the agent works:
 *                 eri's own system prompt and tool schemas are ~14k tokens before the first question, and a server
 *                 started with a small context truncates them without an error)
 *   probeTools    does it make a tool call? An agent without tool calls cannot read a file or run a command.
 *
 * Every function takes the `fetch` to use: the unit tests give it a fake and no network is involved. The only request
 * that makes a model generate is `probeTools` (a few tokens), and only when the person runs `eri model doctor`.
 */

export type ServerKind = "llama.cpp" | "ollama" | "lm-studio" | "vllm" | "openai-compatible";

export interface Found {
  baseUrl: string;
  kind: ServerKind;
  models: string[];
  /** Context a model entry itself states (vLLM `max_model_len`, LM Studio), by model id. */
  contexts: Record<string, number>;
}

/** The ports these servers use by default: llama-server and `mlx_lm.server` 8080, Ollama 11434, LM Studio 1234, vLLM 8000. */
export const CANDIDATE_PORTS = [8080, 11434, 1234, 8000] as const;

/** What an agent needs to work: eri's prompt and the tools are about 14k tokens, then the task and the files. */
export const CTX_MIN = 16384;
export const CTX_COMFORT = 32768;

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (v && typeof v === "object" && !Array.isArray(v) ? (v as Obj) : {});
const posInt = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) && v > 0 && v < 100_000_000 ? v : null);
const MODEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/@+ -]{0,255}$/;

async function getJson(f: typeof fetch, url: string, timeoutMs: number): Promise<{ status: number; json: unknown } | null> {
  try {
    const res = await f(url, { headers: { accept: "application/json", authorization: "Bearer local" }, signal: AbortSignal.timeout(timeoutMs), redirect: "error" });
    let json: unknown = null;
    try {
      json = await res.json();
    } catch {
      json = null;
    }
    return { status: res.status, json };
  } catch {
    return null;
  }
}

/** The server's root (`http://host:port`) for a `…/v1` base URL. */
export const rootOf = (baseUrl: string): string => baseUrl.replace(/\/+$/, "").replace(/\/v1$/, "");

/** `GET {baseUrl}/models` read strictly: an OpenAI list, or null (not that kind of server). */
export function parseOpenAiModels(body: unknown): { models: string[]; contexts: Record<string, number> } | null {
  const data = obj(body).data;
  if (!Array.isArray(data)) return null;
  const models: string[] = [];
  const contexts: Record<string, number> = {};
  for (const m of data) {
    const e = obj(m);
    if (typeof e.id !== "string" || !MODEL_ID_RE.test(e.id)) continue;
    if (!models.includes(e.id)) models.push(e.id);
    const c = posInt(e.max_model_len) ?? posInt(e.context_length) ?? posInt(e.context_window) ?? posInt(e.max_context_length);
    if (c) contexts[e.id] = c;
  }
  return { models, contexts };
}

async function kindOf(f: typeof fetch, root: string, timeoutMs: number): Promise<ServerKind> {
  const [props, ollama, lm, vllm] = await Promise.all([
    getJson(f, `${root}/props`, timeoutMs),
    getJson(f, `${root}/api/version`, timeoutMs),
    getJson(f, `${root}/api/v0/models`, timeoutMs),
    getJson(f, `${root}/version`, timeoutMs),
  ]);
  const p = obj(props?.json);
  if (props?.status === 200 && ("default_generation_settings" in p || "build_info" in p || "total_slots" in p)) return "llama.cpp";
  if (ollama?.status === 200 && typeof obj(ollama.json).version === "string") return "ollama";
  if (lm?.status === 200 && Array.isArray(obj(lm.json).data)) return "lm-studio";
  if (vllm?.status === 200 && typeof obj(vllm.json).version === "string") return "vllm";
  return "openai-compatible";
}

/** The model servers answering on localhost. Probes run in parallel, each with a short timeout: a quiet machine answers in well under a second. */
/** The server behind `baseUrl` (any host: a Mac on the network too), or null when it does not list models. */
export async function inspectEndpoint(f: typeof fetch, baseUrl: string, timeoutMs = 2000): Promise<Found | null> {
  const base = baseUrl.replace(/\/+$/, "");
  const r = await getJson(f, `${base}/models`, timeoutMs);
  const parsed = r && r.status === 200 ? parseOpenAiModels(r.json) : null;
  return parsed ? { baseUrl: base, kind: await kindOf(f, rootOf(base), timeoutMs), ...parsed } : null;
}

export async function detectLocal(f: typeof fetch = fetch, o: { hosts?: readonly string[]; ports?: readonly number[]; timeoutMs?: number } = {}): Promise<Found[]> {
  const timeout = o.timeoutMs ?? 500;
  const targets = (o.hosts ?? ["127.0.0.1"]).flatMap((h) => (o.ports ?? CANDIDATE_PORTS).map((p) => ({ host: h, port: p })));
  const found = await Promise.all(
    targets.map(async ({ host, port }): Promise<Found | null> => {
      const root = `http://${host}:${port}`;
      const r = await getJson(f, `${root}/v1/models`, timeout);
      if (!r || r.status !== 200) return null;
      const parsed = parseOpenAiModels(r.json);
      if (!parsed) return null;
      return { baseUrl: `${root}/v1`, kind: await kindOf(f, root, timeout), ...parsed };
    }),
  );
  return found.filter((x): x is Found => x !== null);
}

export interface ContextInfo {
  /** Tokens the model really has on this server, or null when it will not say. */
  tokens: number | null;
  /** Where the number comes from, for the report. */
  source: string;
  /** The server's own default is far below what eri needs unless told otherwise (Ollama). */
  isDefault?: boolean;
}

/** Ollama's context when nothing sets one: the `/v1` API answers with `num_ctx` 4096 (2048 before 0.6). */
export const OLLAMA_DEFAULT_CTX = 4096;

export function ollamaNumCtx(parameters: unknown): number | null {
  if (typeof parameters !== "string") return null;
  const m = /^\s*num_ctx\s+(\d+)\s*$/m.exec(parameters);
  return m ? posInt(Number(m[1])) : null;
}

export async function contextOf(f: typeof fetch, found: Found, model: string, timeoutMs = 4000): Promise<ContextInfo> {
  const root = rootOf(found.baseUrl);
  if (found.kind === "llama.cpp") {
    const r = await getJson(f, `${root}/props`, timeoutMs);
    const n = posInt(obj(obj(r?.json).default_generation_settings).n_ctx) ?? posInt(obj(r?.json).n_ctx);
    if (n) return { tokens: n, source: "llama.cpp /props (n_ctx, the -c of this server)" };
  }
  if (found.kind === "ollama") {
    try {
      const res = await f(`${root}/api/show`, { method: "POST", headers: { "content-type": "application/json", accept: "application/json" }, body: JSON.stringify({ model }), signal: AbortSignal.timeout(timeoutMs), redirect: "error" });
      const j = obj(await res.json());
      const set = ollamaNumCtx(j.parameters);
      if (set) return { tokens: set, source: "Ollama Modelfile (num_ctx)" };
      return { tokens: OLLAMA_DEFAULT_CTX, source: "Ollama default (no num_ctx set)", isDefault: true };
    } catch {
      return { tokens: null, source: "Ollama /api/show did not answer" };
    }
  }
  if (found.kind === "lm-studio") {
    const r = await getJson(f, `${root}/api/v0/models`, timeoutMs);
    const e = (Array.isArray(obj(r?.json).data) ? (obj(r?.json).data as unknown[]) : []).map(obj).find((m) => m.id === model);
    const n = posInt(e?.loaded_context_length) ?? posInt(e?.max_context_length);
    if (n) return { tokens: n, source: "LM Studio (loaded context)" };
  }
  const own = found.contexts[model];
  if (own) return { tokens: own, source: found.kind === "vllm" ? "vLLM max_model_len" : "the server's model list" };
  return { tokens: null, source: "the server does not say" };
}

export type ToolProbe = { ok: true; ms: number } | { ok: false; reason: "unreachable" | "http" | "no_tool_call" | "tool_as_text" | "bad_arguments"; status?: number; detail?: string };

const PING_TOOL = {
  type: "function",
  function: { name: "ping", description: "Returns pong. Call it when asked.", parameters: { type: "object", properties: { message: { type: "string" } }, required: ["message"] } },
};

/** One tiny request with one tool: does the server answer with a structured tool call? */
export async function probeTools(f: typeof fetch, baseUrl: string, model: string, o: { timeoutMs?: number; now?: () => number } = {}): Promise<ToolProbe> {
  const now = o.now ?? Date.now;
  const t0 = now();
  let res: Response;
  try {
    res = await f(`${baseUrl.replace(/\/+$/, "")}/chat/completions`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json", authorization: "Bearer local" },
      body: JSON.stringify({
        model,
        messages: [{ role: "user", content: 'Call the tool "ping" with message "hello". Reply with the tool call only, no text.' }],
        tools: [PING_TOOL],
        tool_choice: "auto",
        max_tokens: 512,
        temperature: 0,
        stream: false,
      }),
      signal: AbortSignal.timeout(o.timeoutMs ?? 90_000),
      redirect: "error",
    });
  } catch {
    return { ok: false, reason: "unreachable" };
  }
  let j: Obj;
  try {
    j = obj(await res.json());
  } catch {
    j = {};
  }
  if (!res.ok) {
    const msg = obj(j.error).message ?? j.error ?? j.message;
    return { ok: false, reason: "http", status: res.status, detail: typeof msg === "string" ? msg.slice(0, 200) : undefined };
  }
  const message = obj(obj((Array.isArray(j.choices) ? j.choices : [])[0]).message);
  const call = obj((Array.isArray(message.tool_calls) ? message.tool_calls : [])[0]);
  const fn = obj(call.function);
  if (fn.name === "ping") {
    try {
      const a = typeof fn.arguments === "string" ? JSON.parse(fn.arguments) : fn.arguments;
      if (a && typeof a === "object") return { ok: true, ms: now() - t0 };
    } catch {
      /* falls through */
    }
    return { ok: false, reason: "bad_arguments" };
  }
  const text = `${typeof message.content === "string" ? message.content : ""}${typeof message.reasoning_content === "string" ? message.reasoning_content : ""}`;
  if (/<tool_call>|"name"\s*:\s*"ping"|\bping\s*\(/.test(text)) return { ok: false, reason: "tool_as_text" };
  return { ok: false, reason: "no_tool_call" };
}
