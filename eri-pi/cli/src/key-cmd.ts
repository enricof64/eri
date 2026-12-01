// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri key set|rm|status` (SPEC §777): the person's own API keys in the system's secret store.
 *
 *   eri key set PROVIDER [--stdin]   store a key: typed without echo, or one line on stdin with --stdin / a pipe
 *   eri key rm PROVIDER              forget it everywhere eri put it
 *   eri key status                   which providers have a key and where; never the key
 *
 * There is no «show»: a key you can print is a key the model can be talked into printing.
 */
import { registerCommand } from "./registry.ts";
import type { Lang } from "@enricof64/eri-pi";
import { EXIT_OK, EXIT_USAGE, prompt, type Io } from "./login.ts";
import { KEY_PROVIDERS, KeyStore, isKeyProvider, isValidKey, type Backend } from "./keystore.ts";

export interface KeyArgs {
  sub?: string;
  provider?: string;
  stdin?: boolean;
}

const M = {
  it: {
    usage: "uso: eri key set PROVIDER [--stdin] | rm PROVIDER | status   (PROVIDER: {list})",
    badProvider: "«{p}» non è un provider: {list}.",
    ask: "Chiave API di {label} (non viene mostrata): ",
    empty: "Nessuna chiave ricevuta.",
    badKey: "La chiave non ha un formato accettato (lettere, cifre e . _ ~ + / = : -, da 8 caratteri): controlla di averla copiata tutta, senza virgolette né spazi.",
    stored: "Chiave di {label} salvata: {where}.",
    fallback: " (il portachiavi non era utilizzabile: la chiave sta in {file}, permessi 0600)",
    removed: "Chiave di {label} eliminata.",
    none: "Nessuna chiave di {label} salvata da eri.",
    statusHead: "Chiavi API (mai mostrate):",
    noKey: "nessuna chiave",
    gone: "MANCA nel portachiavi: eri key set {p}",
    unavailable: "portachiavi non raggiungibile ora",
    open: "{file} è leggibile da altri: chmod 600",
    keychain: "Portachiavi di macOS",
    "secret-service": "Secret Service (portachiavi del desktop)",
    file: "file 0600 ({file})",
  },
  en: {
    usage: "usage: eri key set PROVIDER [--stdin] | rm PROVIDER | status   (PROVIDER: {list})",
    badProvider: "«{p}» is not a provider: {list}.",
    ask: "{label} API key (not shown): ",
    empty: "No key received.",
    badKey: "The key has a format that is not accepted (letters, digits and . _ ~ + / = : -, 8 characters or more): check it was copied whole, with no quotes or spaces.",
    stored: "{label} key saved: {where}.",
    fallback: " (the keychain was not usable: the key is in {file}, mode 0600)",
    removed: "{label} key removed.",
    none: "eri has no saved {label} key.",
    statusHead: "API keys (never shown):",
    noKey: "no key",
    gone: "MISSING from the keychain: eri key set {p}",
    unavailable: "keychain not reachable right now",
    open: "{file} is readable by others: chmod 600",
    keychain: "macOS Keychain",
    "secret-service": "Secret Service (desktop keyring)",
    file: "0600 file ({file})",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");
const label = (id: string) => KEY_PROVIDERS.find((p) => p.id === id)?.label ?? id;
const list = KEY_PROVIDERS.map((p) => p.id).join(", ");

async function readLine(stream: NodeJS.ReadableStream): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const c of stream) {
    chunks.push(typeof c === "string" ? Buffer.from(c) : (c as Buffer));
    if (Buffer.concat(chunks).includes(10)) break;
  }
  return Buffer.concat(chunks).toString("utf8").split(/\r?\n/)[0].trim();
}

export function whereText(lang: Lang, b: Backend, dir: string): string {
  return fill(M[lang][b], { file: `${dir}/auth.json` });
}

/** `eri doctor` lines about keys: where each is kept, and a key that vanished from the store. */
export async function keyDoctorLines(store: KeyStore, lang: Lang): Promise<string[]> {
  const s = M[lang];
  const out: string[] = [];
  for (const [p, rec] of Object.entries(store.records())) {
    const v = await store.verify(p);
    const mark = v === "ok" ? "✓" : "✗";
    out.push(`${mark} ${label(p)}: ${whereText(lang, rec.backend, store.dir)}${v === "missing" ? ` · ${fill(s.gone, { p })}` : v === "unavailable" ? ` · ${s.unavailable}` : ""}`);
  }
  if (Object.values(store.records()).some((r) => r.backend === "file") && store.authFileOpen()) out.push(`✗ ${fill(s.open, { file: `${store.dir}/auth.json` })}`);
  return out;
}

export async function keyCommand(a: KeyArgs, store: KeyStore, lang: Lang, io: Io): Promise<number> {
  const s = M[lang];
  const say = (t: string) => io.stdout.write(`${t}\n`);
  const fail = (t: string) => {
    io.stderr.write(`eri: ${t}\n`);
    return EXIT_USAGE;
  };
  const sub = a.sub ?? "status";
  if (sub === "status" || sub === "list") {
    say(s.statusHead);
    const recs = store.records();
    for (const p of KEY_PROVIDERS) {
      const r = recs[p.id];
      say(`  ${p.label} [${p.id}]: ${r ? whereText(lang, r.backend, store.dir) : s.noKey}`);
    }
    for (const l of (await keyDoctorLines(store, lang)).filter((x) => x.startsWith("✗"))) say(`  ${l}`);
    return EXIT_OK;
  }
  if (sub !== "set" && sub !== "rm") return fail(fill(s.usage, { list }));
  const p = a.provider ?? "";
  if (!p) return fail(fill(s.usage, { list }));
  if (!isKeyProvider(p)) return fail(fill(s.badProvider, { p, list }));
  if (sub === "rm") {
    if (!(await store.remove(p))) return fail(fill(s.none, { label: label(p) }));
    say(fill(s.removed, { label: label(p) }));
    return EXIT_OK;
  }
  const tty = !!io.stdin.isTTY && !a.stdin;
  let key: string;
  if (tty) key = (await prompt(io, fill(s.ask, { label: label(p) }), true)).trim();
  else key = await readLine(io.stdin);
  if (!key) return fail(s.empty);
  if (!isValidKey(key)) return fail(s.badKey);
  const r = await store.set(p, key);
  say(fill(s.stored, { label: label(p), where: whereText(lang, r.backend, store.dir) }) + (r.fellBack ? fill(s.fallback, { file: `${store.dir}/auth.json` }) : ""));
  return EXIT_OK;
}

/** Sync, touching no store: the lines `/doctor` and `eri doctor` print (`eri key status` verifies each key). */
export function keySummaryLines(store: KeyStore, lang: Lang): string[] {
  const recs = store.records();
  const out = Object.entries(recs).map(([p, r]) => `keys: ${label(p)} · ${whereText(lang, r.backend, store.dir)}`);
  if (Object.values(recs).some((r) => r.backend === "file") && store.authFileOpen()) out.push(`✗ ${fill(M[lang].open, { file: `${store.dir}/auth.json` })}`);
  return out;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "key",
  order: 14,
  desc: "your own API keys in the system keychain",
  subs: ["set", "rm", "status"],
  flags: [{ name: "--stdin" }],
  help: {
    it: `uso: eri key set PROVIDER [--stdin] | rm PROVIDER | status   (PROVIDER: openrouter, anthropic, google, mistral, openai)
  Le tue chiavi API nel portachiavi del sistema (macOS Keychain, Secret Service su Linux; senza, un file 0600). La chiave si digita senza eco o arriva dallo stdin con --stdin, mai come argomento, e non si può rivedere.
  Poi scegli il modello con /model.`,
    en: `usage: eri key set PROVIDER [--stdin] | rm PROVIDER | status   (PROVIDER: openrouter, anthropic, google, mistral, openai)
  Your own API keys in the system keychain (macOS Keychain, Secret Service on Linux; otherwise a 0600 file). The key is typed without echo or read from stdin with --stdin, never an argument, and cannot be shown again.
  Then pick the model with /model.`,
  },
  parse: ({ argv, i, out }) => {
    const a = argv[i];
    const k = (out.keyArgs ??= {});
    if (a === "--stdin") k.stdin = true;
    else if (a.startsWith("-")) out.error ??= a;
    else if (!k.sub) k.sub = a;
    else if (!k.provider) k.provider = a;
    else out.error ??= "eri key takes the provider and nothing else: a key is never an argument";
    return 1;
  },
});
