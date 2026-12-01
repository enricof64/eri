// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri login --local`: use eri with a model on this machine or network, no ERI
 * server and no token (llama.cpp's `llama-server`, Ollama, LM Studio, vLLM,
 * any OpenAI-compatible endpoint).
 *
 * Pi already knows how to talk to such an endpoint: a provider in its own
 * `models.json` (agent dir). eri writes that entry (provider id `local`) and
 * remembers the choice in `eri.json` (`local`), so `eri` and `eri -p "…"` start
 * with it, with no `--provider` / `--model`. The Brain and the ERI server's
 * models are off: this is the plain terminal agent, which is what works with
 * the network down.
 */
import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { normalizeBaseUrl, type Lang } from "@enricof64/eri-pi";
import type { LoginArgs } from "./args.ts";
import { EXIT_OK, EXIT_USAGE, prompt, type Io } from "./login.ts";
import { CTX_MIN, contextOf, detectLocal, inspectEndpoint, type Found } from "./local-probe.ts";
import { readConfig, writeConfig } from "./store.ts";

/** Pi's provider id for the local endpoint. */
export const LOCAL_PROVIDER = "local";
/** `llama-server`'s default; Ollama is `http://127.0.0.1:11434/v1`, LM Studio `http://127.0.0.1:1234/v1`. */
export const DEFAULT_LOCAL_URL = "http://127.0.0.1:8080/v1";

const M = {
  it: {
    badUrl: "URL non valido: {url} (serve http:// o https://).",
    unreachable: "Non raggiungo {url}: il server del modello è acceso? (salva comunque con --no-verify e --model)",
    noModel: "Il server non elenca modelli: indica quale usare con --model ID.",
    unknownModel: "Il server non ha il modello «{model}». Disponibili: {ids}",
    done: "Modello locale pronto: {model} su {url}. Ora: eri  (o eri -p \"…\"), senza server ERI né token.",
    found: "Trovato in ascolto su questo computer: {url} ({kind}).",
    pick: "Quale modello? (numero, invio = 1): ",
    ctx: "Contesto: {n} token ({src}).",
    ctxSmall: "Attenzione: contesto di {n} token, troppo poco per un agente (servono almeno {min}). Controlla con: eri model doctor",
    doctor: "locale: {model} su {url}",
  },
  en: {
    badUrl: "Invalid URL: {url} (http:// or https:// needed).",
    unreachable: "Cannot reach {url}: is the model server running? (save anyway with --no-verify and --model)",
    noModel: "The server lists no models: say which to use with --model ID.",
    unknownModel: "The server has no model «{model}». Available: {ids}",
    done: "Local model ready: {model} at {url}. Now: eri  (or eri -p \"…\"), no ERI server and no token.",
    found: "Found listening on this computer: {url} ({kind}).",
    pick: "Which model? (number, Enter = 1): ",
    ctx: "Context: {n} tokens ({src}).",
    ctxSmall: "Warning: a context of {n} tokens is too small for an agent (at least {min} needed). Check with: eri model doctor",
    doctor: "local: {model} at {url}",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

/** The model ids an OpenAI-compatible `GET {base}/models` lists; null when it cannot be read. */
export async function listLocalModels(baseUrl: string, f: typeof fetch = fetch): Promise<string[] | null> {
  try {
    const res = await f(`${baseUrl}/models`, { headers: { accept: "application/json", authorization: "Bearer local" }, signal: AbortSignal.timeout(8000), redirect: "error" });
    if (!res.ok) return null;
    const j = (await res.json()) as { data?: { id?: unknown }[]; models?: { name?: unknown; model?: unknown }[] };
    const ids = (j.data ?? []).map((m) => m.id).filter((x): x is string => typeof x === "string");
    if (ids.length) return ids;
    // llama.cpp's router and Ollama's native shape
    return (j.models ?? []).map((m) => m.model ?? m.name).filter((x): x is string => typeof x === "string");
  } catch {
    return null;
  }
}

function readJsonObject(path: string): Record<string, unknown> {
  try {
    const v = JSON.parse(readFileSync(path, "utf8")) as unknown;
    return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/** Adds (or replaces) the `local` provider in Pi's models.json, keeping everything else the person has there. */
export function writeLocalProvider(dir: string, baseUrl: string, model: string, contextWindow?: number): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const path = join(dir, "models.json");
  const cur = readJsonObject(path);
  const providers = cur.providers && typeof cur.providers === "object" ? (cur.providers as Record<string, unknown>) : {};
  const prev = providers[LOCAL_PROVIDER] && typeof providers[LOCAL_PROVIDER] === "object" ? (providers[LOCAL_PROVIDER] as Record<string, unknown>) : {};
  const models = Array.isArray(prev.models) ? (prev.models as { id?: unknown }[]).filter((m) => m?.id !== model) : [];
  // the dummy key only makes the model available to Pi; a local server ignores it
  providers[LOCAL_PROVIDER] = { ...prev, baseUrl, api: "openai-completions", apiKey: typeof prev.apiKey === "string" && prev.apiKey ? prev.apiKey : "local", models: [...models, { id: model, ...(contextWindow ? { contextWindow } : {}) }] };
  const tmp = `${path}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify({ ...cur, providers }, null, 2)}\n`, { mode: 0o600 });
  chmodSync(tmp, 0o600);
  renameSync(tmp, path);
}

export async function localLogin(args: LoginArgs, dir: string, lang: Lang, io: Io): Promise<number> {
  const s = M[lang];
  const fail = (t: string) => {
    io.stderr.write(`eri: ${t}\n`);
    return EXIT_USAGE;
  };
  // no address given: look at what is listening on this computer, instead of assuming llama-server's port
  let found: Found | null = null;
  let given = args.baseUrl ?? io.env.ERI_LOCAL_URL;
  if (!given && args.verify) {
    const all = await detectLocal(io.fetch);
    found = all.find((d) => d.models.length) ?? all[0] ?? null;
    if (found) {
      given = found.baseUrl;
      io.stdout.write(`${fill(s.found, { url: found.baseUrl, kind: found.kind })}\n`);
    }
  }
  const baseUrl = normalizeBaseUrl(given ?? DEFAULT_LOCAL_URL);
  if (!/^https?:\/\/[^/\s]+/.test(baseUrl)) return fail(fill(s.badUrl, { url: baseUrl }));
  let model = args.model;
  if (args.verify) {
    const ids = found?.models ?? (await listLocalModels(baseUrl, io.fetch));
    if (ids === null) return fail(fill(s.unreachable, { url: baseUrl }));
    if (!model) {
      if (!ids.length) return fail(s.noModel);
      model = ids[0];
      if (ids.length > 1 && io.stdin.isTTY) {
        ids.slice(0, 20).forEach((id, i) => io.stdout.write(`  ${i + 1}. ${id}\n`));
        const n = Number((await prompt(io, s.pick, false)).trim() || "1");
        if (!Number.isInteger(n) || n < 1 || n > Math.min(ids.length, 20)) return fail(fill(s.unknownModel, { model: String(n), ids: ids.slice(0, 12).join(", ") }));
        model = ids[n - 1];
      }
    } else if (ids.length && !ids.includes(model)) return fail(fill(s.unknownModel, { model, ids: ids.slice(0, 12).join(", ") }));
  } else if (!model) return fail(s.noModel);
  // the context the server really gives this model: Pi sizes its compaction on it, and a small one is the commonest silent failure
  let ctx: number | undefined;
  if (args.verify) {
    const info = await inspectEndpoint(io.fetch ?? fetch, baseUrl).then((f2) => (f2 ? contextOf(io.fetch ?? fetch, f2, model!) : null));
    if (info?.tokens) {
      ctx = info.tokens;
      io.stdout.write(`${fill(s.ctx, { n: String(info.tokens), src: info.source })}\n`);
      if (info.tokens < CTX_MIN) io.stderr.write(`eri: ${fill(s.ctxSmall, { n: String(info.tokens), min: String(CTX_MIN) })}\n`);
    }
  }
  writeLocalProvider(dir, baseUrl, model, ctx);
  writeConfig(dir, { local: { baseUrl, model } });
  io.stdout.write(`${fill(s.done, { model, url: baseUrl })}\n`);
  return EXIT_OK;
}

/** `eri doctor` / `/doctor` line for a profile that uses a local model. */
export function localDoctorLines(dir: string, lang: Lang): string[] {
  const l = readConfig(dir).local;
  if (!l) return [];
  const present = existsSync(join(dir, "models.json")) && !!(readJsonObject(join(dir, "models.json")).providers as Record<string, unknown> | undefined)?.[LOCAL_PROVIDER];
  return [`${present ? "✓" : "✗"} ${fill(M[lang].doctor, { model: l.model, url: l.baseUrl })}${present ? "" : " (models.json?)"}`];
}
