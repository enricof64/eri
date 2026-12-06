// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri sync status|pause|resume|enable|disable|purge` and `eri doctor`
 * (design 2026-11-16 §3.1, §5; SPEC §253). Plain output, no TUI.
 */
import { registerCommand } from "./registry.ts";
import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { ERI_PI_VERSION, SyncClient, doctor, folderExcluded, readSyncState, writeSyncState, type Lang } from "@enricof64/eri-pi";
import { llmBase } from "./invite.ts";
import { EXIT_AUTH, EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { otherSource } from "./offline.ts";
import { readConfig, readToken } from "./store.ts";

const T = {
  it: {
    status: "Mirror delle sessioni: {state}",
    on: "attivo",
    off: "spento: non invia nulla finche' non esegui `eri sync enable`",
    paused: "in pausa (`eri sync resume`)",
    server: "Server: {server} · mirror {srv}",
    srvOn: "abilitato",
    srvOff: "non abilitato dal server",
    srvUnknown: "irraggiungibile",
    machine: "Macchina: {name} ({id})",
    folder: "Questa cartella: {x}",
    excluded: "esclusa",
    included: "inclusa",
    needLogin: "Non collegato: esegui `eri login`.",
    purged: "Cancellate dal server {n} sessioni caricate con questo accesso; la coda locale e' vuota.",
    purgeFail: "Non riesco a cancellare dal server: riprova (nulla e' stato cancellato).",
    usage: "uso: eri sync status|pause|resume|enable|disable|purge  (--here per questa cartella, enable --ci per CI)",
    done: "ok",
  },
  en: {
    status: "Session mirror: {state}",
    on: "on",
    off: "off: nothing is sent until you run `eri sync enable`",
    paused: "paused (`eri sync resume`)",
    server: "Server: {server} · mirror {srv}",
    srvOn: "enabled",
    srvOff: "not enabled by the server",
    srvUnknown: "unreachable",
    machine: "Machine: {name} ({id})",
    folder: "This folder: {x}",
    excluded: "opted out",
    included: "included",
    needLogin: "Not logged in: run `eri login`.",
    purged: "Deleted {n} sessions uploaded with this login from the server; the local queue is empty.",
    purgeFail: "Could not delete on the server: try again (nothing was deleted).",
    usage: "usage: eri sync status|pause|resume|enable|disable|purge  (--here for this folder, enable --ci for CI)",
    done: "ok",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

export type SyncSub = "status" | "pause" | "resume" | "enable" | "disable" | "purge";
export const SYNC_SUBS: readonly string[] = ["status", "pause", "resume", "enable", "disable", "purge"];

export async function syncCommand(sub: string, flags: { here?: boolean; ci?: boolean }, dir: string, lang: Lang, io: Io, ERI_VERSION: string): Promise<number> {
  const s = T[lang];
  const out = (x: string) => io.stdout.write(`${x}\n`);
  if (!SYNC_SUBS.includes(sub)) {
    io.stderr.write(`eri: ${s.usage}\n`);
    return EXIT_USAGE;
  }
  const cwd = process.cwd();
  const state = readSyncState(dir, io.env);
  const cfg = readConfig(dir);
  const server = io.env.ERI_SERVER ?? cfg.server;
  const token = readToken(dir);
  const client = server && token ? new SyncClient({ server, token, dir, env: io.env, version: ERI_VERSION, fetch: io.fetch }) : null;
  const marker = join(cwd, ".eri", "no-sync");

  switch (sub as SyncSub) {
    case "pause":
    case "disable":
      if (flags.here) {
        mkdirSync(join(cwd, ".eri"), { recursive: true });
        writeFileSync(marker, "");
      } else writeSyncState(dir, { ...state, [sub === "pause" ? "paused" : "disabled"]: true, ...(sub === "disable" ? { optedIn: false } : {}) });
      out(s.done);
      return EXIT_OK;
    case "resume":
    case "enable":
      if (flags.here) rmSync(marker, { force: true });
      else if (sub === "enable") writeSyncState(dir, { ...state, optedIn: true, paused: false, disabled: false, ...(flags.ci ? { ci: true } : {}) });
      else writeSyncState(dir, { ...state, paused: false });
      out(s.done);
      return EXIT_OK;
    case "purge": {
      if (!client) {
        io.stderr.write(`eri: ${s.needLogin}\n`);
        return EXIT_AUTH;
      }
      const n = await client.purge();
      if (n === null) {
        io.stderr.write(`eri: ${s.purgeFail}\n`);
        return 1;
      }
      // events older than now are never uploaded again, and the local cursors go
      writeSyncState(dir, { ...state, purgedAt: Date.now() / 1000 });
      const sd = join(dir, "sync");
      if (existsSync(sd)) for (const f of readdirSync(sd)) rmSync(join(sd, f), { force: true });
      out(fill(s.purged, { n: String(n) }));
      return EXIT_OK;
    }
    case "status": {
      const mine = !state.optedIn || state.disabled ? s.off : state.paused ? s.paused : s.on;
      out(fill(s.status, { state: mine }));
      if (client) {
        const en = await client.enabled();
        out(fill(s.server, { server: new URL(server!).host, srv: en === null ? s.srvUnknown : en ? s.srvOn : s.srvOff }));
      } else out(s.needLogin);
      out(fill(s.machine, { name: state.machineName, id: state.machineId.slice(0, 8) }));
      out(fill(s.folder, { x: folderExcluded(cwd, state, io.env.HOME ?? "") ? s.excluded : s.included }));
      return EXIT_OK;
    }
  }
}

/** `eri doctor`: the `/doctor` checks in a shell, plus the mirror's state. */
export async function doctorCommand(dir: string, lang: Lang, io: Io, extra: string[], ERI_VERSION: string): Promise<number> {
  const cfg = readConfig(dir);
  const token = readToken(dir);
  const server = io.env.ERI_SERVER ?? cfg.server ?? null;
  const rawBase = io.env.ERI_BASE_URL ?? (server ? llmBase(server) : cfg.baseUrl);
  const endpoint = token && rawBase ? { baseUrl: rawBase.replace(/\/+$/, ""), token } : null;
  const lines = await doctor({ lang, eriVersion: ERI_VERSION, eriPiVersion: ERI_PI_VERSION, server, endpoint, doctor: () => extra, fetch: io.fetch });
  // a local model or the person's own API key needs no ERI server: «not connected» is information, not a problem
  if (otherSource(dir, io.env) && !endpoint) for (let i = 0; i < lines.length; i++) if (lines[i].startsWith("✗") && lines[i].includes("eri login")) lines[i] = `·${lines[i].slice(1)}`;
  const st = readSyncState(dir, io.env);
  const client = server && token ? new SyncClient({ server, token, dir, env: io.env, version: ERI_VERSION, fetch: io.fetch }) : null;
  const en = client ? await client.enabled() : null;
  lines.push(`${en ? "✓" : "·"} sync: ${!st.optedIn || st.disabled ? "off (opt-in: eri sync enable)" : st.paused ? "paused" : "on"} · server ${en === null ? "unknown" : en ? "mirrors" : "does not mirror"}`);
  io.stdout.write(`${lines.join("\n")}\n`);
  return lines.some((l) => l.startsWith("✗")) ? 1 : EXIT_OK;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "doctor",
  order: 3,
  desc: "check server, token, models, spend and the mirror",
  help: {
    it: `uso: eri doctor
  Controlla versioni, server, accesso, consulente, spesa e specchio delle sessioni (uscita 1 se c'è un problema).`,
    en: `usage: eri doctor
  Checks versions, server, sign-in, advisor, spend and the session mirror (exit 1 on a problem).`,
  },
  parse: ({ argv, i, out }) => {
    out.error ??= argv[i];
    return 1;
  },
});

registerCommand({
  name: "sync",
  order: 4,
  desc: "the read-only mirror of this terminal's sessions",
  subs: ["status", "pause", "resume", "enable", "disable", "purge"],
  flags: [{ name: "--here" }, { name: "--ci" }],
  help: {
    it: `uso: eri sync status|pause|resume|enable|disable|purge  (--here per questa cartella, enable --ci per CI)
  Lo specchio in sola lettura delle sessioni di questo terminale verso il tuo server ERI.`,
    en: `usage: eri sync status|pause|resume|enable|disable|purge  (--here for this folder, enable --ci for CI)
  The read-only mirror of this terminal's sessions to your ERI server.`,
  },
  parse: ({ argv, i, out }) => {
    const a = argv[i];
    if (a === "--here") out.here = true;
    else if (a === "--ci") out.ci = true;
    else if (!a.startsWith("-") && !out.sub) out.sub = a;
    else out.error ??= a;
    return 1;
  },
});
