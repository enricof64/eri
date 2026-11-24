/**
 * `eri profile add|use|list|rm` and `--profile NAME` (SPEC §484): several servers, people and spaces on one machine.
 * A profile is one server + one login (its token, in the 0600 credentials file) + optionally one work space and model.
 * One session runs under ONE profile and keeps its sessions in its own folder, so spaces are never mixed.
 */
import type { Lang } from "@enricof64/eri-pi";
import { EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import {
  DEFAULT_PROFILE,
  PROFILE_RE,
  activeProfile,
  listProfiles,
  profileExists,
  readConfig,
  readToken,
  removeProfile,
  setActive,
  writeConfig,
} from "./store.ts";

const T = {
  it: {
    usage: "uso: eri profile list | add NOME [--server URL] [--space ID] [--model M] | use NOME | rm NOME [--yes]",
    badName: "Nome non valido: minuscole, cifre, - e _ (max 32); «default» è riservato.",
    exists: "Il profilo «{name}» esiste già.",
    unknown: "Profilo sconosciuto: «{name}» (eri profile list).",
    badServer: "Server non valido: serve un URL https:// (o http:// su una rete locale con ERI_ALLOW_HTTP=1).",
    added: "Profilo «{name}» creato. Ora: eri login --profile {name}",
    used: "Profilo attivo: {name}",
    removed: "Profilo «{name}» rimosso (e il suo token locale).",
    keepsToken: "Il profilo «{name}» ha un token non revocato sul server: esegui `eri logout --profile {name}`, oppure conferma con --yes per dimenticarlo soltanto qui.",
    noDefaultRm: "Il profilo «default» non si rimuove: `eri logout`.",
    loggedIn: "collegato",
    loggedOut: "non collegato",
    none: "(nessun server)",
  },
  en: {
    usage: "usage: eri profile list | add NAME [--server URL] [--space ID] [--model M] | use NAME | rm NAME [--yes]",
    badName: "Invalid name: lowercase letters, digits, - and _ (max 32); «default» is reserved.",
    exists: "Profile «{name}» already exists.",
    unknown: "Unknown profile: «{name}» (eri profile list).",
    badServer: "Invalid server: an https:// URL is needed (or http:// on a local network with ERI_ALLOW_HTTP=1).",
    added: "Profile «{name}» created. Next: eri login --profile {name}",
    used: "Active profile: {name}",
    removed: "Profile «{name}» removed (and its local token).",
    keepsToken: "Profile «{name}» holds a token not revoked on the server: run `eri logout --profile {name}`, or confirm with --yes to forget it only here.",
    noDefaultRm: "The «default» profile cannot be removed: `eri logout`.",
    loggedIn: "logged in",
    loggedOut: "not logged in",
    none: "(no server)",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

export interface ProfileArgs {
  sub?: string;
  name?: string;
  server?: string;
  space?: string;
  model?: string;
  yes?: boolean;
}

export function profileCommand(a: ProfileArgs, dir: string, lang: Lang, io: Io): number {
  const s = T[lang];
  const out = (x: string) => io.stdout.write(`${x}\n`);
  const fail = (x: string) => {
    io.stderr.write(`eri: ${x}\n`);
    return EXIT_USAGE;
  };
  const name = a.name ?? "";
  switch (a.sub) {
    case "list": {
      const act = activeProfile(dir);
      for (const p of listProfiles(dir)) {
        const c = readConfig(dir, p);
        out(`${p === act ? "*" : " "} ${p.padEnd(12)} ${c.server ? new URL(c.server).host : s.none}${c.space ? `  ${c.space}` : ""}  ${readToken(dir, p) ? s.loggedIn : s.loggedOut}`);
      }
      return EXIT_OK;
    }
    case "add": {
      if (!PROFILE_RE.test(name) || name === DEFAULT_PROFILE) return fail(s.badName);
      if (profileExists(dir, name)) return fail(fill(s.exists, { name }));
      let server: string | undefined;
      if (a.server) {
        try {
          const u = new URL(a.server);
          if (u.protocol !== "https:" && !(u.protocol === "http:" && io.env.ERI_ALLOW_HTTP === "1")) return fail(s.badServer);
          server = `${u.origin}${u.pathname.replace(/\/+$/, "")}`;
        } catch {
          return fail(s.badServer);
        }
      }
      if (a.space && !/^[A-Za-z0-9_:-]{1,80}$/.test(a.space)) return fail(s.usage);
      writeConfig(dir, { server, space: a.space, model: a.model }, name);
      out(fill(s.added, { name }));
      return EXIT_OK;
    }
    case "use":
      if (!profileExists(dir, name)) return fail(fill(s.unknown, { name }));
      setActive(dir, name);
      out(fill(s.used, { name }));
      return EXIT_OK;
    case "rm":
      if (name === DEFAULT_PROFILE) return fail(s.noDefaultRm);
      if (!PROFILE_RE.test(name) || !profileExists(dir, name)) return fail(fill(s.unknown, { name }));
      if (readToken(dir, name) && !a.yes) return fail(fill(s.keepsToken, { name }));
      removeProfile(dir, name);
      out(fill(s.removed, { name }));
      return EXIT_OK;
  }
  return fail(s.usage);
}
