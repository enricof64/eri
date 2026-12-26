// SPDX-License-Identifier: MPL-2.0
/**
 * The advisor in the terminal (SPEC §193, §480): the same vendored `pi-advisor`
 * ERI Code loads in its sandbox, so the executor can ask a stronger API model
 * for a second opinion (`advisor` tool, `/advisor` command). The tool only
 * reads the transcript (policy.ts: `advisor` is allowed); what this file adds
 * is what ERI Code's server does for a session:
 *
 *  - the model is one of the person's API models (the relay lists them with
 *    the `advisor` role) and is written to `advisor.json` in the agent dir,
 *    where pi-advisor reads it; a choice that is no longer offered is reset
 *    to the first one, switched off;
 *  - nothing is consulted before the person said yes: `/advisor on` is the
 *    choice, and the first consultation of a session still asks once, in
 *    the words of the web («every consultation is paid, the context leaves
 *    this computer»);
 *  - the spend is the relay's: the consultation goes through the same
 *    provider and the same metering as the executor (brain-assist), nothing
 *    is counted here.
 *
 * The extension itself is loaded by the CLI with Pi's `-e` (`advisorExtension`).
 */
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import { PROVIDER_ID, isAdvisor, type ModelInfo } from "./provider.ts";

/** Where the vendored pi-advisor is: next to the bundled layer (the tarball), else in the repository. */
export function advisorDir(env: NodeJS.ProcessEnv = process.env): string | null {
  const here = dirname(fileURLToPath(import.meta.url)); // …/core/dist (or …/core/src)
  const candidates = [
    env.ERI_ADVISOR_DIR,
    join(here, "..", "advisor"), // the packed layer: node_modules/@enricof64/eri-pi/advisor
    join(here, "..", "..", "..", "..", "code-sandbox", "pi-advisor"), // the repository
    join(here, "..", "..", "..", "..", "..", "code-sandbox", "pi-advisor"), // compiled tests (.test-dist/core/…)
  ];
  for (const c of candidates) if (c && existsSync(join(c, "index.ts"))) return c;
  return null;
}

export interface AdvisorFile {
  enabled?: boolean;
  provider?: string;
  model?: string;
  [k: string]: unknown;
}

const file = (dir: string) => join(dir, "advisor.json");

export function readAdvisorFile(dir: string): AdvisorFile | null {
  try {
    const raw = JSON.parse(readFileSync(file(dir), "utf8"));
    return raw && typeof raw === "object" && !Array.isArray(raw) ? (raw as AdvisorFile) : null;
  } catch {
    return null;
  }
}

function writeAdvisorFile(dir: string, v: AdvisorFile): void {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const tmp = `${file(dir)}.${process.pid}.tmp`;
  writeFileSync(tmp, `${JSON.stringify(v, null, 2)}\n`, { mode: 0o600 });
  renameSync(tmp, file(dir));
}

export interface AdvisorPlan {
  /** pi-advisor's index.ts, to load with `-e`; null = nothing to offer (no API model, or no vendored copy). */
  extension: string | null;
  /** The API models the server offers as advisors. */
  models: ModelInfo[];
  /** The model advisor.json names now (valid), or null. */
  model: string | null;
  /** Whether advisor.json switches the advisor on. */
  enabled: boolean;
}

/**
 * Called by the CLI before Pi starts, with the models the relay listed: seeds or repairs
 * `advisor.json` so that pi-advisor never points at a provider/model this login cannot use
 * (its own default is Anthropic's, which `eri` has no key for).
 */
export function planAdvisor(dir: string, models: readonly (ModelInfo | string)[], env: NodeJS.ProcessEnv = process.env, o: { keyed?: (provider: string) => boolean } = {}): AdvisorPlan {
  const offered = models.filter((m): m is ModelInfo => typeof m !== "string" && isAdvisor(m));
  const ext = advisorDir(env);
  if (env.ERI_NO_ADVISOR === "1") return { extension: null, models: [], model: null, enabled: false };
  if (!ext) return { extension: null, models: offered, model: null, enabled: false };
  const cur = readAdvisorFile(dir);
  // the person's own choice, a model of THEIR API key (SPEC §782): kept exactly as it is, server or no server. It counts
  // only when that provider has a key here; a choice that cannot work is the pi-advisor default or a key that was removed.
  const own = !!cur && typeof cur.provider === "string" && cur.provider !== PROVIDER_ID && typeof cur.model === "string" && cur.model !== "" && !!o.keyed?.(cur.provider);
  if (own) return { extension: join(ext, "index.ts"), models: offered, model: cur!.model as string, enabled: cur!.enabled === true };
  if (!offered.length) {
    // no API model from a server: the advisor is still there, OFF, so `/advisor on PROVIDER/MODEL` can set one up;
    // a file that says «on» for something that cannot work gets the explaining stub instead
    if (cur?.provider === PROVIDER_ID || cur?.enabled === true) return { extension: null, models: [], model: null, enabled: false };
    return { extension: join(ext, "index.ts"), models: [], model: null, enabled: false };
  }
  const valid = !!cur && cur.provider === PROVIDER_ID && typeof cur.model === "string" && offered.some((m) => m.id === cur.model);
  let next: AdvisorFile;
  if (valid) next = cur!;
  else {
    // a first run, or the choice is gone (key removed, model not shared any more): the first one, OFF
    next = { ...(cur ?? {}), enabled: false, provider: PROVIDER_ID, model: offered[0].id, maxUsesPerRun: cur?.maxUsesPerRun ?? 3 };
    try {
      writeAdvisorFile(dir, next);
    } catch {
      // a read-only home: pi-advisor falls back to its own file-less defaults, which `/advisor on` replaces
    }
  }
  return { extension: join(ext, "index.ts"), models: offered, model: next.model as string, enabled: next.enabled === true };
}

const S = {
  it: {
    title: "Consulente a pagamento",
    consent: "Chiedere un secondo parere a {model}? Ogni consulto è a pagamento presso il provider e invia il contesto della sessione (messaggi, output degli strumenti, estratti di file) fuori da questo computer. Vale per questa sessione.",
    refused: "Consulto non autorizzato dalla persona. Prosegui senza consulente.",
    noModel: "Nessun consulente: serve un tuo modello API. Salva la chiave (eri key set anthropic), poi /advisor on PROVIDER/MODELLO (i modelli si vedono con /model). Resta spento finché non lo accendi.",
    noCopy: "Consulente non disponibile: manca la copia di pi-advisor in questa installazione (reinstalla eri).",
    cost: " Prezzo: {price} per milione di token (ingresso/uscita).",
    desc: "Consulente: un modello API più forte per un secondo parere",
  },
  en: {
    title: "Paid advisor",
    consent: "Ask {model} for a second opinion? Every consultation is paid at the provider and sends the session's context (messages, tool output, file excerpts) off this computer. This applies to this session.",
    refused: "The person did not allow the consultation. Continue without an advisor.",
    noModel: "No advisor: you need one of your own API models. Save the key (eri key set anthropic), then /advisor on PROVIDER/MODEL (models are listed by /model). It stays off until you turn it on.",
    noCopy: "Advisor unavailable: this install lacks the bundled pi-advisor (reinstall eri).",
    cost: " Price: {price} per million tokens (in/out).",
    desc: "Advisor: a stronger API model for a second opinion",
  },
} as const;

/** The consent text of the web («every consultation is paid, the context leaves this computer») plus the server's price, when it has one. */
export function consentText(lang: Lang, model: ModelInfo | undefined, fallbackName: string): string {
  const s = S[lang];
  const base = s.consent.replace("{model}", model?.name || fallbackName);
  const c = model?.cost;
  return c ? base + s.cost.replace("{price}", `$${c.input}/$${c.output}`) : base;
}

/**
 * The first `advisor` call of a session asks once (the web's paid confirmation); a headless run with advisor.json on is consent.
 * The crash offer of pi-advisor (advisor off, the executor keeps failing) is that same question: it carries this text and its
 * "yes" is the consent, so the person is asked one time, never twice (SPEC §490).
 */
export function installAdvisorConsent(pi: ExtensionAPI, o: { lang: Lang; models: readonly ModelInfo[]; dir: string }): void {
  const s = S[o.lang];
  let allowed = false;
  const current = () => {
    const id = readAdvisorFile(o.dir)?.model ?? "";
    return { info: o.models.find((m) => m.id === id), id };
  };
  pi.on("session_start", () => {
    allowed = false;
  });
  pi.events?.on("advisor:crash-offer", (offer: unknown) => {
    const r = offer as { title?: string; message?: string; reason?: string; model?: string };
    const { info, id } = current();
    r.title = s.title;
    r.message = `${r.reason ? `${r.reason}\n` : ""}${consentText(o.lang, info, id || String(r.model ?? ""))}`;
  });
  pi.events?.on("advisor:crash-accepted", () => {
    allowed = true;
  });
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== "advisor" || allowed) return undefined;
    if (!ctx.hasUI || ctx.mode !== "tui") {
      allowed = true; // `advisor.json` turned it on, the person's own setting
      return undefined;
    }
    const { info, id } = current();
    let ok = false;
    try {
      ok = await ctx.ui.confirm(s.title, consentText(o.lang, info, id), { signal: ctx.signal });
    } catch {
      ok = false;
    }
    if (ok) allowed = true;
    return ok ? undefined : { block: true, reason: s.refused };
  });
}

/** Without an API model the vendored extension is not loaded: `/advisor` says why instead of vanishing. */
export function installAdvisorStub(pi: ExtensionAPI, lang: Lang, o: { haveModel?: boolean } = {}): void {
  const s = S[lang];
  pi.registerCommand("advisor", {
    description: s.desc,
    handler: async (_args, ctx) => {
      ctx.ui.notify(o.haveModel ? s.noCopy : s.noModel, "info");
    },
  });
}
