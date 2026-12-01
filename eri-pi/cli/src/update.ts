// SPDX-License-Identifier: AGPL-3.0-only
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
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Lang } from "@enricof64/eri-pi";

export interface Latest {
  version: string;
  tarball: string;
  sha256: string;
}

/** -1, 0, 1: semver of `a` against `b` (numbers only; a pre-release is older). */
export function compareVersions(a: string, b: string): number {
  const parse = (v: string) => {
    const [core, pre] = v.replace(/^v/, "").split("-", 2);
    return { nums: core.split(".").map((x) => Number.parseInt(x, 10) || 0), pre: pre ?? null };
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
  return x.pre > y.pre ? 1 : -1;
}

export function parseLatest(body: unknown): Latest | null {
  const r = (body ?? {}) as Record<string, unknown>;
  if (typeof r.version !== "string" || !/^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$/.test(r.version)) return null;
  if (typeof r.tarball !== "string" || !/^[A-Za-z0-9._-]+\.tgz$/.test(r.tarball)) return null;
  if (typeof r.sha256 !== "string" || !/^[0-9a-f]{64}$/.test(r.sha256)) return null;
  return { version: r.version, tarball: r.tarball, sha256: r.sha256 };
}

const M = {
  it: {
    noSource: "Non so da dove aggiornare: esegui `eri login` o imposta ERI_UPDATE_URL.",
    unreachable: "Aggiornamenti non raggiungibili ({url}): VPN accesa?",
    upToDate: "eri {v} è l'ultima versione.",
    available: "Disponibile eri {v} (hai {cur}).",
    badSum: "Il pacchetto scaricato non corrisponde allo sha256 pubblicato: niente installazione.",
    installing: "Installo eri {v}…",
    done: "eri {v} installato.",
    failed: "npm non è riuscito a installare eri {v} (codice {code}).",
  },
  en: {
    noSource: "No update source: run `eri login` or set ERI_UPDATE_URL.",
    unreachable: "Updates unreachable ({url}): is the VPN on?",
    upToDate: "eri {v} is the latest version.",
    available: "eri {v} is available (you have {cur}).",
    badSum: "The downloaded package does not match the published sha256: not installing.",
    installing: "Installing eri {v}…",
    done: "eri {v} installed.",
    failed: "npm could not install eri {v} (exit {code}).",
  },
} as const;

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
  if (o.check) return 0;
  const tarUrl = new URL(latest.tarball, url).href;
  let data: Buffer;
  try {
    const res = await f(tarUrl, { signal: AbortSignal.timeout(120000), redirect: "error" });
    if (!res.ok) throw new Error(String(res.status));
    data = Buffer.from(await res.arrayBuffer());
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
