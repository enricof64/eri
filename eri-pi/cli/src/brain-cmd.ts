// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri brain personal on|off|status [--yes]` (SPEC §482): the switch for personal data in the terminal. Off by default.
 * The terminal is for work: the Brain gives it the project's earlier sessions and nothing of the person's health, money,
 * diary or private messages. Turning it on adds memories, tasks, notes, calendar and `remember` for THIS login, and is
 * never honoured in a headless (`-p`, piped) run or with `ERI_TOKEN` from the environment (CI).
 */
import { registerCommand } from "./registry.ts";
import type { Lang } from "@enricof64/eri-pi";
import { EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { readConfig, writeConfig } from "./store.ts";

const T = {
  it: {
    on: "Dati personali nel terminale: ATTIVI (memorie, task, note, agenda, «ricorda»). Mai in `-p`, in pipe o con ERI_TOKEN.",
    off: "Dati personali nel terminale: spenti (solo il contesto di lavoro). `eri brain personal on` per attivarli.",
    confirm: "Attivare i dati personali dice a ERI di mettere nel terminale memorie, task, note e agenda della persona, e di poterne scrivere (ogni scrittura chiede conferma).\nPer confermare: eri brain personal on --yes",
    usage: "uso: eri brain personal on|off|status [--yes]",
  },
  en: {
    on: "Personal data in the terminal: ON (memories, tasks, notes, agenda, remember). Never in `-p`, piped runs or with ERI_TOKEN.",
    off: "Personal data in the terminal: off (work context only). `eri brain personal on` to enable.",
    confirm: "Turning personal data on lets ERI put the person's memories, tasks, notes and agenda in the terminal, and write facts (each write asks first).\nTo confirm: eri brain personal on --yes",
    usage: "usage: eri brain personal on|off|status [--yes]",
  },
} as const;

export async function brainCommand(sub: string | undefined, value: string | undefined, yes: boolean, dir: string, lang: Lang, io: Io): Promise<number> {
  const s = T[lang];
  const out = (x: string) => io.stdout.write(`${x}\n`);
  if (sub !== "personal" || (value !== undefined && !["on", "off", "status"].includes(value))) {
    io.stderr.write(`eri: ${s.usage}\n`);
    return EXIT_USAGE;
  }
  const cfg = readConfig(dir);
  if (value === "on" && !yes) {
    out(s.confirm);
    return cfg.brainPersonal ? EXIT_OK : EXIT_USAGE;
  }
  if (value === "on" || value === "off") writeConfig(dir, { ...cfg, brainPersonal: value === "on" });
  out(readConfig(dir).brainPersonal ? s.on : s.off);
  return EXIT_OK;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "brain",
  order: 12,
  desc: "personal data in the terminal",
  subs: ["personal"],
  flags: [{ name: "--yes" }],
  help: {
    it: `uso: eri brain personal on|off|status [--yes]
  Accende o spegne i dati personali (task, note, agenda, memorie) per questo profilo. Spento di default.`,
    en: `usage: eri brain personal on|off|status [--yes]
  Turns personal data (tasks, notes, agenda, memories) on or off for this profile. Off by default.`,
  },
  parse: ({ argv, i, out }) => {
    const a = argv[i];
    if (a === "--yes" || a === "-y") out.yes = true;
    else if (!a.startsWith("-") && !out.sub) out.sub = a;
    else if (!a.startsWith("-") && !out.value) out.value = a;
    else out.error ??= a;
    return 1;
  },
});
