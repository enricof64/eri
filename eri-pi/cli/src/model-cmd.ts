/**
 * `eri model …` (SPEC §776): choose and set up where QuERI's model comes from, from the shell. Inside a session
 * the choice is Pi's own `/model` (it lists every source that has a credential); both write the same Pi setting.
 *
 *   eri model [status]                     the source in use and every source with what it needs
 *   eri model use server|local|PROVIDER[/MODEL]   make that the starting model
 *   eri model add-endpoint NAME --base-url URL --model ID [--key-env VAR] [--context N] [--price-in X --price-out Y]
 *   eri model rm-endpoint NAME
 *
 * No network here: the models an endpoint serves are `eri model doctor`'s business.
 */
import { PROVIDER_ID } from "@enricof64/eri-pi";
import type { Lang } from "@enricof64/eri-pi";
import { EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { LOCAL_PROVIDER } from "./local.ts";
import { API_PROVIDERS, apiProvider, checkEndpoint, hasKey, listEndpoints, readSavedDefault, removeEndpoint, writeEndpoint, writeSavedDefault, sourceOf, type KeyResolver } from "./model-sources.ts";
import { readConfig, readToken } from "./store.ts";

export interface ModelArgs {
  sub?: string;
  words: string[];
  baseUrl?: string;
  model?: string;
  keyEnv?: string;
  context?: string;
  priceIn?: string;
  priceOut?: string;
  noTools?: boolean;
}

const M = {
  it: {
    usage: "uso: eri model [status] | use server|local|PROVIDER[/MODELLO] | add-endpoint NOME --base-url URL --model ID [--key-env VAR] [--context N] [--price-in X --price-out Y] | rm-endpoint NOME",
    head: "Fonte del modello (si cambia anche con /model in sessione, o eri --model local|server|provider/id):",
    current: "in uso all'avvio: {x}",
    none: "nessuna scelta salvata: parte la prima fonte disponibile (server, locale, endpoint, chiave API)",
    server: "server ERI",
    serverOn: "{url}, accesso fatto",
    serverOff: "nessun accesso: eri login SERVER",
    local: "modello locale",
    localOn: "{model} su {url}",
    localOff: "non impostato: eri login --local   (o eri model add-endpoint)",
    endpoints: "endpoint tuoi",
    api: "chiave API tua",
    keyOn: "chiave trovata",
    keyOff: "nessuna chiave: imposta {env} (o /login {id} in sessione)",
    epKey: "serve la variabile {env}",
    saved: "Fatto: parto con {x}.",
    badUse: "«{x}» non è una fonte: server, local, un endpoint tuo o uno di {list} (anche PROVIDER/MODELLO).",
    noLocal: "Nessun modello locale: eri login --local, oppure eri model add-endpoint.",
    noKey: "Nota: per {id} non trovo ancora una chiave ({env}); finché manca, eri parte con un'altra fonte.",
    epDone: "Endpoint «{name}» salvato ({model} su {url}). Usalo con: eri model use {name}/{model}",
    epGone: "Endpoint «{name}» rimosso.",
    epNone: "Nessun endpoint «{name}».",
    epBad: "{why}",
  },
  en: {
    usage: "usage: eri model [status] | use server|local|PROVIDER[/MODEL] | add-endpoint NAME --base-url URL --model ID [--key-env VAR] [--context N] [--price-in X --price-out Y] | rm-endpoint NAME",
    head: "Model source (also changed with /model in a session, or eri --model local|server|provider/id):",
    current: "used at start: {x}",
    none: "no saved choice: the first available source starts (server, local, endpoint, API key)",
    server: "ERI server",
    serverOn: "{url}, signed in",
    serverOff: "not signed in: eri login SERVER",
    local: "local model",
    localOn: "{model} at {url}",
    localOff: "not set: eri login --local   (or eri model add-endpoint)",
    endpoints: "your endpoints",
    api: "your own API key",
    keyOn: "key found",
    keyOff: "no key: set {env} (or /login {id} in a session)",
    epKey: "needs the variable {env}",
    saved: "Done: starting with {x}.",
    badUse: "«{x}» is not a source: server, local, one of your endpoints or one of {list} (also PROVIDER/MODEL).",
    noLocal: "No local model: eri login --local, or eri model add-endpoint.",
    noKey: "Note: no key found yet for {id} ({env}); until there is one, eri starts with another source.",
    epDone: "Endpoint «{name}» saved ({model} at {url}). Use it with: eri model use {name}/{model}",
    epGone: "Endpoint «{name}» removed.",
    epNone: "No endpoint «{name}».",
    epBad: "{why}",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

const num = (v: string | undefined): number | undefined => (v === undefined ? undefined : Number(v));

export function modelStatusLines(dir: string, lang: Lang, env: NodeJS.ProcessEnv, resolvers: readonly KeyResolver[] = []): string[] {
  const s = M[lang];
  const cfg = readConfig(dir);
  const saved = readSavedDefault(dir);
  const out = [s.head, saved.provider ? `  ${fill(s.current, { x: `${saved.provider}${saved.model ? `/${saved.model}` : ""} (${sourceOf(saved.provider)})` })}` : `  ${s.none}`];
  const server = !!readToken(dir) && !!(cfg.server ?? cfg.baseUrl);
  out.push(`  1. ${s.server}: ${server ? fill(s.serverOn, { url: cfg.server ?? cfg.baseUrl ?? "" }) : s.serverOff}`);
  out.push(`  2. ${s.local}: ${cfg.local ? fill(s.localOn, { model: cfg.local.model, url: cfg.local.baseUrl }) : s.localOff}`);
  for (const e of listEndpoints(dir, env).filter((x) => x.name !== LOCAL_PROVIDER)) {
    out.push(`     · ${s.endpoints}: ${e.name} → ${e.models.join(", ") || "-"} (${e.baseUrl})${e.keyed ? "" : ` · ${fill(s.epKey, { env: e.keyEnv ?? "?" })}`}`);
  }
  out.push(`  3. ${s.api}:`);
  for (const p of API_PROVIDERS) out.push(`     · ${p.label} [${p.id}]: ${hasKey(p.id, dir, env, resolvers) ? s.keyOn : fill(s.keyOff, { env: p.env, id: p.id })}`);
  return out;
}

export function modelCommand(a: ModelArgs, dir: string, lang: Lang, io: Io, resolvers: readonly KeyResolver[] = []): number {
  const s = M[lang];
  const say = (t: string) => io.stdout.write(`${t}\n`);
  const fail = (t: string) => {
    io.stderr.write(`eri: ${t}\n`);
    return EXIT_USAGE;
  };
  switch (a.sub ?? "status") {
    case "status":
    case "list":
      for (const l of modelStatusLines(dir, lang, io.env, resolvers)) say(l);
      return EXIT_OK;
    case "use": {
      const x = a.words[0];
      if (!x) return fail(s.usage);
      const cfg = readConfig(dir);
      if (x === "server") {
        writeSavedDefault(dir, { provider: PROVIDER_ID, model: cfg.model });
        say(fill(s.saved, { x: "server" }));
        return EXIT_OK;
      }
      if (x === "local") {
        if (!cfg.local) return fail(s.noLocal);
        writeSavedDefault(dir, { provider: LOCAL_PROVIDER, model: cfg.local.model });
        say(fill(s.saved, { x: `local/${cfg.local.model}` }));
        return EXIT_OK;
      }
      const slash = x.indexOf("/");
      const provider = slash < 0 ? x : x.slice(0, slash);
      const model = slash < 0 ? undefined : x.slice(slash + 1) || undefined;
      const ep = listEndpoints(dir, io.env).find((e) => e.name === provider);
      const api = apiProvider(provider);
      if (!ep && !api) return fail(fill(s.badUse, { x, list: API_PROVIDERS.map((p) => p.id).join(", ") }));
      writeSavedDefault(dir, { provider, model: model ?? ep?.models[0] });
      say(fill(s.saved, { x }));
      if (api && !hasKey(api.id, dir, io.env, resolvers)) say(fill(s.noKey, { id: api.id, env: api.env }));
      return EXIT_OK;
    }
    case "add-endpoint": {
      const spec = { name: a.words[0] ?? "", baseUrl: (a.baseUrl ?? "").replace(/\/+$/, ""), model: a.model ?? "", keyEnv: a.keyEnv, contextWindow: num(a.context), priceIn: num(a.priceIn), priceOut: num(a.priceOut) };
      const why = checkEndpoint(spec);
      if (why) return fail(fill(s.epBad, { why }));
      writeEndpoint(dir, spec);
      say(fill(s.epDone, { name: spec.name, model: spec.model, url: spec.baseUrl }));
      return EXIT_OK;
    }
    case "rm-endpoint": {
      const name = a.words[0] ?? "";
      if (!removeEndpoint(dir, name)) return fail(fill(s.epNone, { name }));
      say(fill(s.epGone, { name }));
      return EXIT_OK;
    }
    default:
      return fail(s.usage);
  }
}
