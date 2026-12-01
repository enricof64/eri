// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri model doctor` (SPEC §780): is the local model fit to run an agent? Reachable, how much context it really has
 * here, and whether it makes a tool call. Each failure says what to change on the server side, in that engine's words.
 *
 *   eri model doctor [--base-url URL] [--model ID] [--no-tools]
 *
 * With no option it checks the model `eri login --local` saved, else what it finds on localhost. Exit 0 = fit,
 * 1 = something to fix. The tool-calling check makes the model generate a few tokens: it is the only part that does.
 */
import type { Lang } from "@enricof64/eri-pi";
import { CTX_COMFORT, CTX_MIN, contextOf, detectLocal, inspectEndpoint, probeTools, type ContextInfo, type Found, type ServerKind, type ToolProbe } from "./local-probe.ts";
import { EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { readConfig } from "./store.ts";

export interface DoctorArgs {
  baseUrl?: string;
  model?: string;
  noTools?: boolean;
}

const M = {
  it: {
    head: "Modello locale: {url} ({kind})",
    reach: "raggiungibile, {n} modelli: {list}",
    noModel: "il modello «{model}» non è tra quelli del server",
    model: "modello provato: {model}",
    ctxOk: "contesto {n} token ({src})",
    ctxWarn: "contesto {n} token ({src}): basta per lavori brevi, meglio {good} o più",
    ctxBad: "contesto {n} token ({src}): troppo poco, il prompt di eri e gli strumenti da soli sono ~14000 token e il server li taglia senza dire nulla (serve almeno {min})",
    ctxUnknown: "contesto sconosciuto ({src}): controlla di averlo avviato con almeno {good} token",
    toolsOk: "chiamate agli strumenti: ok ({s} s)",
    toolsNo: "chiamate agli strumenti: il modello risponde a parole, non chiama lo strumento",
    toolsText: "chiamate agli strumenti: la chiamata esce come testo, il server non la riconosce",
    toolsArgs: "chiamate agli strumenti: gli argomenti della chiamata non sono un JSON valido",
    toolsHttp: "chiamate agli strumenti: il server risponde {status}{detail}",
    toolsDown: "chiamate agli strumenti: il server non ha risposto (modello ancora in caricamento?)",
    skipped: "chiamate agli strumenti: non provate (--no-tools)",
    others: "Altri server trovati su questo computer: {list}",
    none: "Nessun server di modelli in ascolto su questo computer (porte 8080, 11434, 1234, 8000).",
    start: "Avviane uno e riprova:\n  llama.cpp   llama-server -m MODELLO.gguf --jinja -c 32768\n  MLX         mlx_lm.server --model REPO --port 8080\n  Ollama      OLLAMA_CONTEXT_LENGTH=32768 ollama serve\n  LM Studio   Developer → Start Server",
    unreachable: "Non raggiungo {url}: il server è acceso? (eri login --local --base-url URL --model ID per un altro indirizzo)",
    verdictOk: "Il modello è adatto a eri.",
    verdictBad: "Da sistemare: {n}.",
    "hint:ctx:llama.cpp": "riavvia llama-server con -c 32768 (o più)",
    "hint:ctx:ollama": "avvia Ollama con OLLAMA_CONTEXT_LENGTH=32768 oppure metti PARAMETER num_ctx 32768 nel Modelfile",
    "hint:ctx:lm-studio": "ricarica il modello con Context Length 32768 o più",
    "hint:ctx:vllm": "avvia vLLM con --max-model-len 32768 (o più)",
    "hint:ctx:openai-compatible": "avvia il server con un contesto di almeno 32768 token",
    "hint:tools:llama.cpp": "avvia llama-server con --jinja (modello con template per gli strumenti)",
    "hint:tools:ollama": "il modello deve supportare gli strumenti (tools): scegline uno che lo dichiara, come le famiglie qwen3 o llama3.1",
    "hint:tools:lm-studio": "carica un modello che supporta l'uso di strumenti",
    "hint:tools:vllm": "avvia vLLM con --enable-auto-tool-choice e il --tool-call-parser del modello",
    "hint:tools:openai-compatible": "usa una versione recente del server (mlx_lm.server: aggiornala) e un modello con template per gli strumenti",
  },
  en: {
    head: "Local model: {url} ({kind})",
    reach: "reachable, {n} models: {list}",
    noModel: "the model «{model}» is not among the server's models",
    model: "model tried: {model}",
    ctxOk: "context {n} tokens ({src})",
    ctxWarn: "context {n} tokens ({src}): fine for short jobs, {good} or more is better",
    ctxBad: "context {n} tokens ({src}): too small, eri's prompt and tools alone are ~14000 tokens and the server cuts them without saying (at least {min} needed)",
    ctxUnknown: "context unknown ({src}): check it was started with at least {good} tokens",
    toolsOk: "tool calling: ok ({s} s)",
    toolsNo: "tool calling: the model answers in words and does not call the tool",
    toolsText: "tool calling: the call comes out as text, the server does not recognise it",
    toolsArgs: "tool calling: the call's arguments are not valid JSON",
    toolsHttp: "tool calling: the server answers {status}{detail}",
    toolsDown: "tool calling: the server did not answer (model still loading?)",
    skipped: "tool calling: not tried (--no-tools)",
    others: "Other servers found on this computer: {list}",
    none: "No model server is listening on this computer (ports 8080, 11434, 1234, 8000).",
    start: "Start one and try again:\n  llama.cpp   llama-server -m MODEL.gguf --jinja -c 32768\n  MLX         mlx_lm.server --model REPO --port 8080\n  Ollama      OLLAMA_CONTEXT_LENGTH=32768 ollama serve\n  LM Studio   Developer → Start Server",
    unreachable: "Cannot reach {url}: is the server running? (eri login --local --base-url URL --model ID for another address)",
    verdictOk: "The model is fit for eri.",
    verdictBad: "To fix: {n}.",
    "hint:ctx:llama.cpp": "restart llama-server with -c 32768 (or more)",
    "hint:ctx:ollama": "start Ollama with OLLAMA_CONTEXT_LENGTH=32768 or put PARAMETER num_ctx 32768 in the Modelfile",
    "hint:ctx:lm-studio": "reload the model with Context Length 32768 or more",
    "hint:ctx:vllm": "start vLLM with --max-model-len 32768 (or more)",
    "hint:ctx:openai-compatible": "start the server with a context of at least 32768 tokens",
    "hint:tools:llama.cpp": "start llama-server with --jinja (a model whose template has tools)",
    "hint:tools:ollama": "the model must support tools: pick one that says so, like the qwen3 or llama3.1 families",
    "hint:tools:lm-studio": "load a model that supports tool use",
    "hint:tools:vllm": "start vLLM with --enable-auto-tool-choice and the model's --tool-call-parser",
    "hint:tools:openai-compatible": "use a recent server (mlx_lm.server: update it) and a model whose template has tools",
  },
} as const;
type K = keyof (typeof M)["en"];
const fill = (s: string, p: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));

export interface Diagnosis {
  lines: string[];
  /** Problems that make the model unfit; warnings do not count. */
  problems: number;
}

/** The report for one server and model: pure, so the unit tests read it as text. */
export function diagnose(lang: Lang, found: Found, model: string, ctx: ContextInfo, tools: ToolProbe | "skipped"): Diagnosis {
  const s = M[lang];
  const t = (k: K, p: Record<string, string | number> = {}) => fill(s[k], p);
  const hint = (kind: "ctx" | "tools", k: ServerKind) => `\n      → ${s[`hint:${kind}:${k}` as K]}`;
  const lines: string[] = [t("head", { url: found.baseUrl, kind: found.kind })];
  let problems = 0;
  const bad = (x: string) => {
    problems++;
    lines.push(`  ✗ ${x}`);
  };
  lines.push(`  ✓ ${t("reach", { n: found.models.length, list: found.models.slice(0, 6).join(", ") + (found.models.length > 6 ? ", …" : "") })}`);
  if (!found.models.includes(model)) bad(t("noModel", { model }));
  else lines.push(`  · ${t("model", { model })}`);
  if (ctx.tokens === null) lines.push(`  ! ${t("ctxUnknown", { src: ctx.source, good: CTX_COMFORT })}`);
  else if (ctx.tokens < CTX_MIN) bad(t("ctxBad", { n: ctx.tokens, src: ctx.source, min: CTX_MIN }) + hint("ctx", found.kind));
  else if (ctx.tokens < CTX_COMFORT) lines.push(`  ! ${t("ctxWarn", { n: ctx.tokens, src: ctx.source, good: CTX_COMFORT })}${hint("ctx", found.kind)}`);
  else lines.push(`  ✓ ${t("ctxOk", { n: ctx.tokens, src: ctx.source })}`);
  if (tools === "skipped") lines.push(`  · ${t("skipped")}`);
  else if (tools.ok) lines.push(`  ✓ ${t("toolsOk", { s: (tools.ms / 1000).toFixed(1) })}`);
  else if (tools.reason === "unreachable") bad(t("toolsDown"));
  else if (tools.reason === "http") bad(t("toolsHttp", { status: tools.status ?? "?", detail: tools.detail ? `: ${tools.detail}` : "" }) + hint("tools", found.kind));
  else if (tools.reason === "bad_arguments") bad(t("toolsArgs"));
  else bad(t(tools.reason === "tool_as_text" ? "toolsText" : "toolsNo") + hint("tools", found.kind));
  return { lines, problems };
}

export async function modelDoctor(a: DoctorArgs, dir: string, lang: Lang, io: Io): Promise<number> {
  const s = M[lang];
  const say = (x: string) => io.stdout.write(`${x}\n`);
  const f = io.fetch ?? fetch;
  const cfg = readConfig(dir).local;
  const wanted = a.baseUrl?.replace(/\/+$/, "") ?? cfg?.baseUrl;
  if (a.baseUrl && !/^https?:\/\/[^/\s]+/.test(a.baseUrl)) {
    io.stderr.write(`eri: ${fill(s.unreachable, { url: a.baseUrl })}\n`);
    return EXIT_USAGE;
  }
  const detected = await detectLocal(f);
  let target: Found | null = null;
  if (wanted) {
    target = detected.find((d) => d.baseUrl === wanted) ?? (await inspectEndpoint(f, wanted));
    if (!target) {
      io.stderr.write(`eri: ${fill(s.unreachable, { url: wanted })}\n`);
      return 1;
    }
  } else if (detected.length) {
    target = detected.find((d) => d.models.length) ?? detected[0];
  } else {
    say(s.none);
    say(s.start);
    return 1;
  }
  const model = a.model ?? (cfg && cfg.baseUrl === target.baseUrl ? cfg.model : undefined) ?? target.models[0];
  if (!model) {
    say(fill(s.head, { url: target.baseUrl, kind: target.kind }));
    say(`  ✗ ${fill(s.noModel, { model: "-" })}`);
    return 1;
  }
  const ctx = await contextOf(f, target, model);
  const tools = a.noTools ? "skipped" : await probeTools(f, target.baseUrl, model);
  const d = diagnose(lang, target, model, ctx, tools);
  for (const l of d.lines) say(l);
  const others = detected.filter((x) => x.baseUrl !== target!.baseUrl);
  if (others.length) say(fill(s.others, { list: others.map((o) => `${o.baseUrl} (${o.kind})`).join(", ") }));
  say(d.problems ? fill(s.verdictBad, { n: d.problems }) : s.verdictOk);
  return d.problems ? 1 : EXIT_OK;
}
