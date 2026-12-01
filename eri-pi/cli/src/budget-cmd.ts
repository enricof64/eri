// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri budget [show] | set [--per-conversation N] [--per-month N] [--provider ID]` (SPEC §789.7): the spending caps for the person's own
 * API models, shared with the desktop apps through `eri-budget.json` (budget.ts). Dollars; 0 turns a cap off.
 */
import type { Lang } from "@enricof64/eri-pi";
import type { Io } from "./login.ts";
import { registerCommand } from "./registry.ts";

const EXIT_OK = 0; // as login.ts: kept here so this small command has no runtime dependency
const EXIT_USAGE = 1;
import { budgetPath, capsFor, parseCap, readBudget, setCaps, writeBudget } from "./budget.ts";

export interface BudgetArgs {
  sub?: string;
  perConversation?: string;
  perMonth?: string;
  provider?: string;
}

const M = {
  it: {
    usage: "uso: eri budget [show] | set [--per-conversation N] [--per-month N] [--provider ID]   (dollari; 0 = nessun tetto)",
    head: "Tetti di spesa per i tuoi modelli API (condivisi con le app desktop, {file}):",
    line: "  per conversazione ${c} · al mese ${m}",
    off: "nessun tetto",
    over: "  {id}: per conversazione ${c} · al mese ${m}",
    bad: "«{x}» non è una cifra in dollari (0-100000).",
    nothing: "Niente da cambiare: dai --per-conversation e/o --per-month.",
    done: "Fatto.",
  },
  en: {
    usage: "usage: eri budget [show] | set [--per-conversation N] [--per-month N] [--provider ID]   (dollars; 0 = no cap)",
    head: "Spending caps for your own API models (shared with the desktop apps, {file}):",
    line: "  per conversation ${c} · per month ${m}",
    off: "no cap",
    over: "  {id}: per conversation ${c} · per month ${m}",
    bad: "«{x}» is not an amount in dollars (0-100000).",
    nothing: "Nothing to change: give --per-conversation and/or --per-month.",
    done: "Done.",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");
const show = (n: number, off: string) => (n === 0 ? off : String(n));

export async function budgetCommand(a: BudgetArgs, dir: string, lang: Lang, io: Io): Promise<number> {
  const s = M[lang];
  const out = (t: string) => io.stdout.write(`${t}\n`);
  const err = (t: string) => io.stderr.write(`${t}\n`);
  if (a.sub && a.sub !== "show" && a.sub !== "set") {
    err(s.usage);
    return EXIT_USAGE;
  }
  if (a.sub === "set") {
    const vals: Record<string, number | undefined> = {};
    for (const [k, raw] of [["perConversation", a.perConversation], ["perMonth", a.perMonth]] as const) {
      if (raw === undefined) continue;
      const n = parseCap(raw);
      if (n === null) {
        err(fill(s.bad, { x: raw }));
        return EXIT_USAGE;
      }
      vals[k] = n;
    }
    if (a.provider !== undefined && !/^[a-z][a-z0-9-]{1,23}$/.test(a.provider)) {
      err(s.usage);
      return EXIT_USAGE;
    }
    if (vals.perConversation === undefined && vals.perMonth === undefined) {
      err(s.nothing);
      return EXIT_USAGE;
    }
    writeBudget(dir, setCaps(readBudget(dir), { provider: a.provider, perConversation: vals.perConversation, perMonth: vals.perMonth }));
    out(s.done);
  }
  const b = readBudget(dir);
  out(fill(s.head, { file: budgetPath(dir) }));
  out(fill(s.line, { c: show(b.per_conversation_usd, s.off), m: show(b.per_month_usd, s.off) }));
  for (const id of Object.keys(b.providers)) {
    const c = capsFor(b, id);
    out(fill(s.over, { id, c: show(c.perConversation, s.off), m: show(c.perMonth, s.off) }));
  }
  return EXIT_OK;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "budget",
  order: 14.5,
  desc: "spending caps for your own API models (shared with the desktop apps)",
  subs: ["show", "set"],
  flags: [{ name: "--per-conversation", value: true }, { name: "--per-month", value: true }, { name: "--provider", value: true }],
  help: {
    it: `uso: eri budget [show] | set [--per-conversation N] [--per-month N] [--provider ID]   (dollari; 0 = nessun tetto)
  I tetti di spesa per i tuoi modelli API (default $2 a conversazione, $20 al mese), gli stessi delle app desktop: un solo file, eri-budget.json nella cartella agente.`,
    en: `usage: eri budget [show] | set [--per-conversation N] [--per-month N] [--provider ID]   (dollars; 0 = no cap)
  The spending caps for your own API models (default $2 per conversation, $20 per month), the same ones the desktop apps use: one file, eri-budget.json in the agent directory.`,
  },
  parse: ({ argv, i, out, valueOf }) => {
    const a = argv[i];
    const b = (out.budgetArgs ??= {});
    const opt = (["--per-conversation", "--per-month", "--provider"] as const).map((name) => [name, valueOf(name)] as const).find(([, v]) => v !== null);
    if (opt) {
      const [name, [v, n]] = opt as [string, [string | undefined, number]];
      if (!v) out.error ??= `${name} VALUE`;
      else if (name === "--per-conversation") b.perConversation = v;
      else if (name === "--per-month") b.perMonth = v;
      else b.provider = v;
      return n;
    }
    if (a.startsWith("-")) out.error ??= a;
    else if (!b.sub) b.sub = a;
    else out.error ??= a;
    return 1;
  },
});
