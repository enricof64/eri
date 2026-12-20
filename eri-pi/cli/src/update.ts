// SPDX-License-Identifier: MPL-2.0
/**
 * `eri update [--check]`: the latest eri published by the person's ERI
 * server (plan §8, M1: npm-only). The server publishes `latest.json`
 * (`scripts/pack.mjs`: version, tarball, sha256) next to the tarball; eri
 * downloads it, checks the sha256 and installs it with npm, as it was
 * installed. Pi's own update check stays off (env.ts).
 *
 * Where: ERI_UPDATE_URL (the latest.json URL), else `{server}/app/eri/latest.json`.
 */
import { registerCommand } from "./registry.ts";
import { spawnSync } from "node:child_process";
import { createHash, createPublicKey, verify } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Lang } from "@enricof64/eri-pi/lite";

export interface Latest {
  version: string;
  tarball: string;
  sha256: string;
  /** Ed25519 signature (base64) over `updateMessage(...)`, made by `scripts/pack.mjs` with the release key. Optional in the file. */
  sig?: string;
}

/** Public keys eri trusts for its own updates, compiled in (PEM or base64 of the 32 raw bytes). The release key; rotation: docs/operate/update-signing.md. */
export const PINNED_UPDATE_KEYS: readonly string[] = ["d5UrrYVSKvqent71B8iMketR4zYjuGiHz7l6zzIQ14g="];
/** The exact bytes that are signed: a signature over the hash alone would let an old, signed tarball be passed off as a new version. */
export const updateMessage = (l: Pick<Latest, "version" | "tarball" | "sha256">): string => `eri-update-v1\n${l.version}\n${l.tarball}\n${l.sha256}\n`;
/** The biggest package eri will download (the real one is a few MB). */
export const MAX_UPDATE_BYTES = 200 * 1024 * 1024;

const ED25519_SPKI_PREFIX = Buffer.from("302a300506032b6570032100", "hex");

function publicKey(spec: string) {
  const t = spec.trim();
  if (t.includes("BEGIN PUBLIC KEY")) return createPublicKey(t);
  const raw = Buffer.from(t, "base64");
  if (raw.length === 32) return createPublicKey({ key: Buffer.concat([ED25519_SPKI_PREFIX, raw]), format: "der", type: "spki" });
  return createPublicKey({ key: raw, format: "der", type: "spki" });
}

/** The keys in force: the compiled-in ones plus `ERI_UPDATE_PUBKEY` (several separated by `;`). */
export function updateKeys(env: NodeJS.ProcessEnv): string[] {
  return [...PINNED_UPDATE_KEYS, ...(env.ERI_UPDATE_PUBKEY ?? "").split(";").map((k) => k.trim()).filter(Boolean)];
}

/** True when `sig` is a valid signature of the release by one of `keys`. A key that cannot be parsed never verifies. */
export function verifyUpdateSignature(l: Latest, keys: readonly string[]): boolean {
  if (!l.sig) return false;
  const sig = Buffer.from(l.sig, "base64");
  return keys.some((k) => {
    try {
      return verify(null, Buffer.from(updateMessage(l)), publicKey(k), sig);
    } catch {
      return false;
    }
  });
}

/** The body of a response, read up to `max` bytes: null when it is bigger (declared or actual). */
async function readCapped(res: Response, max: number): Promise<Buffer | null> {
  const declared = Number(res.headers.get("content-length"));
  if (Number.isFinite(declared) && declared > max) return null;
  if (!res.body) {
    const all = Buffer.from(await res.arrayBuffer());
    return all.length > max ? null : all;
  }
  const chunks: Buffer[] = [];
  let n = 0;
  const reader = res.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.length;
    if (n > max) {
      await reader.cancel();
      return null;
    }
    chunks.push(Buffer.from(value));
  }
  return Buffer.concat(chunks);
}

/** -1, 0, 1: semver of `a` against `b` (numbers only; a pre-release is older). */
export function compareVersions(a: string, b: string): number {
  const parse = (v: string) => {
    const bare = v.replace(/^v/, "");
    const dash = bare.indexOf("-");
    const core = dash < 0 ? bare : bare.slice(0, dash);
    return { nums: core.split(".").map((x) => Number.parseInt(x, 10) || 0), pre: dash < 0 ? null : bare.slice(dash + 1) };
  };
  const x = parse(a);
  const y = parse(b);
  for (let i = 0; i < 3; i++) {
    const d = (x.nums[i] ?? 0) - (y.nums[i] ?? 0);
    if (d) return d > 0 ? 1 : -1;
  }
  if (x.pre === y.pre) return 0;
  if (x.pre === null) return 1;
  if (y.pre === null) return -1;
  // semver 2.0: dot-separated identifiers; numeric ones compare as numbers and sort below text ones; fewer fields is older
  const xs = x.pre.split(".");
  const ys = y.pre.split(".");
  for (let i = 0; i < Math.max(xs.length, ys.length); i++) {
    const p = xs[i];
    const q = ys[i];
    if (p === undefined) return -1;
    if (q === undefined) return 1;
    if (p === q) continue;
    const pn = /^\d+$/.test(p);
    const qn = /^\d+$/.test(q);
    if (pn && qn) return Number(p) > Number(q) ? 1 : -1;
    if (pn !== qn) return pn ? -1 : 1;
    return p > q ? 1 : -1;
  }
  return 0;
}

export function parseLatest(body: unknown): Latest | null {
  const r = (body ?? {}) as Record<string, unknown>;
  if (typeof r.version !== "string" || !/^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/.test(r.version)) return null;
  if (typeof r.tarball !== "string" || !/^[A-Za-z0-9._-]+\.tgz$/.test(r.tarball)) return null;
  if (typeof r.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(r.sha256)) return null;
  const sig = typeof r.sig === "string" && /^[A-Za-z0-9+/]{80,100}={0,2}$/.test(r.sig) ? r.sig : undefined;
  return { version: r.version, tarball: r.tarball, sha256: r.sha256, ...(sig ? { sig } : {}) };
}

const M = {
  it: {
    insecureUrl: "Rifiuto di aggiornare da {url}: serve https (http solo su localhost).",
    noSource: "Non so da dove aggiornare: esegui `eri login` o imposta ERI_UPDATE_URL.",
    unreachable: "Aggiornamenti non raggiungibili ({url}): VPN accesa?",
    upToDate: "eri {v} è l'ultima versione.",
    available: "Disponibile eri {v} (hai {cur}).",
    badSum: "Il pacchetto scaricato non corrisponde allo sha256 pubblicato: niente installazione.",
    badSig: "La firma dell'aggiornamento manca, non è valida o è di una chiave non fidata: niente installazione.",
    tooBig: "Il pacchetto supera {max} MB: niente installazione.",
    installing: "Installo eri {v}…",
    done: "eri {v} installato.",
    failed: "npm non è riuscito a installare eri {v} (codice {code}).",
  },
  en: {
    insecureUrl: "Refusing to update from {url}: https is required (http only on localhost).",
    noSource: "No update source: run `eri login` or set ERI_UPDATE_URL.",
    unreachable: "Updates unreachable ({url}): is the VPN on?",
    upToDate: "eri {v} is the latest version.",
    available: "eri {v} is available (you have {cur}).",
    badSum: "The downloaded package does not match the published sha256: not installing.",
    badSig: "The update signature is missing, invalid or made by an untrusted key: not installing.",
    tooBig: "The package is bigger than {max} MB: not installing.",
    installing: "Installing eri {v}…",
    done: "eri {v} installed.",
    failed: "npm could not install eri {v} (exit {code}).",
  },
} as const;

/** An update source is https, or http only on this machine (loopback): over plain http anyone on the path can swap
 * latest.json and the tarball together, and the sha256 next to it proves nothing about who made them. */
export function isAllowedUpdateUrl(raw: string): boolean {
  try {
    const u = new URL(raw);
    if (u.protocol === "https:") return true;
    return u.protocol === "http:" && (u.hostname === "localhost" || u.hostname === "127.0.0.1" || u.hostname === "[::1]");
  } catch {
    return false;
  }
}

export async function update(
  o: { lang: Lang; current: string; server?: string; env: NodeJS.ProcessEnv; check: boolean; fetch?: typeof fetch },
  out: (s: string) => void,
  err: (s: string) => void,
  install: (file: string) => number = npmInstall,
): Promise<number> {
  const s = M[o.lang];
  const fill = (t: string, p: Record<string, string | number>) => t.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));
  const url = o.env.ERI_UPDATE_URL || (o.server ? `${o.server.replace(/\/+$/, "")}/app/eri/latest.json` : "");
  if (!url) {
    err(s.noSource);
    return 1;
  }
  if (!isAllowedUpdateUrl(url)) {
    err(fill(s.insecureUrl, { url }));
    return 1;
  }
  const f = o.fetch ?? fetch;
  let latest: Latest | null = null;
  try {
    const res = await f(url, { signal: AbortSignal.timeout(10000), redirect: "error" });
    latest = res.ok ? parseLatest(await res.json()) : null;
  } catch {
    latest = null;
  }
  if (!latest) {
    err(fill(s.unreachable, { url }));
    return 1;
  }
  if (compareVersions(latest.version, o.current) <= 0) {
    out(fill(s.upToDate, { v: o.current }));
    return 0;
  }
  out(fill(s.available, { v: latest.version, cur: o.current }));
  // authenticity, not just integrity: the hash comes from the same server as the file, so it proves nothing about WHO made
  // it. The signature is ALWAYS mandatory (fail closed): missing, malformed or made by a key we do not hold = no install.
  if (!verifyUpdateSignature(latest, updateKeys(o.env))) {
    err(s.badSig);
    return 1;
  }
  if (o.check) return 0;
  const tarUrl = new URL(latest.tarball, url).href;
  let data: Buffer;
  try {
    const res = await f(tarUrl, { signal: AbortSignal.timeout(120000), redirect: "error" });
    if (!res.ok) throw new Error(String(res.status));
    const body = await readCapped(res, MAX_UPDATE_BYTES);
    if (!body) {
      err(fill(s.tooBig, { max: MAX_UPDATE_BYTES / 1024 / 1024 }));
      return 1;
    }
    data = body;
  } catch {
    err(fill(s.unreachable, { url: tarUrl }));
    return 1;
  }
  if (createHash("sha256").update(data).digest("hex") !== latest.sha256) {
    err(s.badSum);
    return 1;
  }
  const dir = mkdtempSync(join(tmpdir(), "eri-update-"));
  try {
    const file = join(dir, latest.tarball);
    writeFileSync(file, data);
    out(fill(s.installing, { v: latest.version }));
    const code = install(file);
    if (code !== 0) {
      err(fill(s.failed, { v: latest.version, code }));
      return 1;
    }
    out(fill(s.done, { v: latest.version }));
    return 0;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

/**
 * What runs `npm install -g <file>`. On Windows npm is `npm.cmd`, and Node
 * refuses to spawn a .cmd without a shell (EINVAL, CVE-2024-27980): there it
 * goes through the shell, with the path quoted.
 */
export function npmInstallCommand(file: string, platform: NodeJS.Platform = process.platform): { cmd: string; args: string[]; shell: boolean } {
  if (platform === "win32") return { cmd: "npm.cmd", args: ["install", "-g", "--no-audit", "--no-fund", `"${file.replace(/"/g, "")}"`], shell: true };
  return { cmd: "npm", args: ["install", "-g", "--no-audit", "--no-fund", file], shell: false };
}

function npmInstall(file: string): number {
  // the same npm that runs this node (Termux, nvm, Homebrew: whatever installed eri)
  const c = npmInstallCommand(file);
  const r = spawnSync(c.cmd, c.args, { stdio: "inherit", shell: c.shell });
  return r.status ?? 1;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "update",
  order: 2,
  desc: "install the latest eri",
  flags: [{ name: "--check" }],
  help: {
    it: `uso: eri update [--check]
  Installa l'ultima versione di eri pubblicata dal tuo server (--check: solo controlla).`,
    en: `usage: eri update [--check]
  Install the latest eri published by your ERI server (--check: only look).`,
  },
  parse: ({ argv, i, out }) => {
    if (argv[i] === "--check") out.check = true;
    else out.error ??= argv[i];
    return 1;
  },
});
