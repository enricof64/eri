// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri profile add|use|list|rm` and `--profile NAME` (SPEC §484): several servers, people and spaces on one machine.
 * A profile is one server + one login (its token, in the 0600 credentials file) + optionally one work space and model.
 * One session runs under ONE profile and keeps its sessions in its own folder, so spaces are never mixed.
 */
import { registerCommand } from "./registry.ts";
import type { Lang } from "@enricof64/eri-pi";
import { EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import {
  DEFAULT_PROFILE,
  PROFILE_RE,
  ROLE_NAMES,
  isRole,
  parseRoles,
  activeProfile,
  listProfiles,
  profileExists,
  readConfig,
  readToken,
  removeProfile,
  setActive,
  TRAILER_RE,
  writeConfig,
} from "./store.ts";

const T = {
  it: {
    usage: "uso: eri profile list | add NOME [--server URL] [--space ID] [--model M] | use NOME | rm NOME [--yes] | trailers | set-trailers [\"Chiave: valore\" ...] | roles | set-role plan|execute|review MODELLO|-",
    badTrailer: "Trailer non valido: «{t}» (serve «Chiave: valore» su una riga, max 200 caratteri, al massimo 10).",
    trailersSet: "Trailer dei commit del profilo «{name}»: {n}.",
    trailersNone: "Nessun trailer dei commit nel profilo «{name}» (nulla viene aggiunto ai commit).",
    rolesNone: "Nessun modello per ruolo nel profilo «{name}»: il modello scelto fa tutto. Imposta: eri profile set-role plan|execute|review MODELLO",
    rolesHead: "Modelli per ruolo del profilo «{name}»:",
    roleBad: "Ruolo o modello non valido: «{t}» (ruoli: plan, execute, review; un id come lo elenca /model, oppure - per toglierlo).",
    roleSet: "Profilo «{name}»: {role} = {model}",
    roleCleared: "Profilo «{name}»: {role} tolto.",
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
    usage: "usage: eri profile list | add NAME [--server URL] [--space ID] [--model M] | use NAME | rm NAME [--yes] | trailers | set-trailers [\"Key: value\" ...] | roles | set-role plan|execute|review MODEL|-",
    badTrailer: "Invalid trailer: «{t}» (a single «Key: value» line, 200 characters at most, 10 at most).",
    trailersSet: "Commit trailers of profile «{name}»: {n}.",
    trailersNone: "No commit trailers in profile «{name}» (nothing is added to commits).",
    rolesNone: "No models by role in profile «{name}»: the chosen model does everything. Set one: eri profile set-role plan|execute|review MODEL",
    rolesHead: "Models by role of profile «{name}»:",
    roleBad: "Invalid role or model: «{t}» (roles: plan, execute, review; an id as /model lists it, or - to remove it).",
    roleSet: "Profile «{name}»: {role} = {model}",
    roleCleared: "Profile «{name}»: {role} removed.",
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
  words?: string[];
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
    case "trailers":
    case "set-trailers": {
      const prof = activeProfile(dir);
      if (a.sub === "set-trailers") {
        const words = a.words ?? [];
        const bad = words.find((w) => !TRAILER_RE.test(w));
        if (bad !== undefined || words.length > 10) return fail(fill(s.badTrailer, { t: bad ?? words[10] }));
        writeConfig(dir, { commitTrailers: words.length ? words : undefined }, prof);
      }
      const t = readConfig(dir, prof).commitTrailers ?? [];
      if (!t.length) out(fill(s.trailersNone, { name: prof }));
      else {
        out(fill(s.trailersSet, { name: prof, n: String(t.length) }));
        for (const x of t) out(`  ${x}`);
      }
      return EXIT_OK;
    }
    case "roles":
    case "set-role": {
      const prof = activeProfile(dir);
      let roles = readConfig(dir, prof).roles ?? {};
      if (a.sub === "set-role") {
        const [role, model] = a.words ?? [];
        const next = model === "-" ? { ...roles } : parseRoles({ ...roles, [role]: model });
        if (!role || !isRole(role) || !model || (model !== "-" && next[role] !== model) || (a.words ?? []).length !== 2) return fail(fill(s.roleBad, { t: (a.words ?? []).join(" ") }));
        if (model === "-") delete next[role];
        writeConfig(dir, { roles: Object.keys(next).length ? next : undefined }, prof);
        out(fill(model === "-" ? s.roleCleared : s.roleSet, { name: prof, role, model }));
        return EXIT_OK;
      }
      roles = readConfig(dir, prof).roles ?? {};
      const names = ROLE_NAMES.filter((r) => roles[r]);
      if (!names.length) out(fill(s.rolesNone, { name: prof }));
      else {
        out(fill(s.rolesHead, { name: prof }));
        for (const r of names) out(`  ${r.padEnd(8)} ${roles[r]}`);
      }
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

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "profile",
  order: 11,
  desc: "servers, people and spaces",
  subs: ["list", "add", "use", "rm", "trailers", "set-trailers", "roles", "set-role"],
  flags: [{ name: "--server", value: true }, { name: "--space", value: true }, { name: "--model", value: true }, { name: "--yes" }],
  help: {
    it: `uso: eri profile list | add NOME [--server URL] [--space ID] [--model M] | use NOME | rm NOME [--yes] | trailers | set-trailers | roles | set-role plan|execute|review MODELLO|-
  Più server, persone o spazi: un profilo attivo alla volta. \`--profile NOME\` lo sceglie per un solo comando.`,
    en: `usage: eri profile list | add NAME [--server URL] [--space ID] [--model M] | use NAME | rm NAME [--yes] | trailers | set-trailers | roles | set-role plan|execute|review MODEL|-
  Several servers, people or spaces: one active profile at a time. \`--profile NAME\` picks one for a single command.`,
  },
  parse: ({ argv, i, out, valueOf }) => {
    const a = argv[i];
    const opt = (["--server", "--space", "--model"] as const)
      .map((name) => [name, valueOf(name)] as const)
      .find(([, v]) => v !== null);
    if (opt) {
      const [name, [v, n]] = opt as [string, [string | undefined, number]];
      if (!v) out.error ??= `${name} VALUE`;
      else if (name === "--server") out.profileServer = v;
      else if (name === "--space") out.space = v;
      else out.profileModel = v;
      return n;
    }
    if (a === "--yes" || a === "-y") out.yes = true;
    else if (!a.startsWith("-") && !out.sub) out.sub = a;
    else if (!a.startsWith("-") && (out.sub === "set-trailers" || out.sub === "set-role")) (out.words ??= []).push(a);
    else if (!a.startsWith("-") && !out.profileName) out.profileName = a;
    else out.error ??= a;
    return 1;
  },
});
