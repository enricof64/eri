// SPDX-License-Identifier: AGPL-3.0-only
/**
 * `eri ask`, `eri task add|list|done`, `eri note add|search`, `eri agenda` (SPEC §483): the Brain from a shell, no TUI.
 *
 * They call the SAME routes as the apps and ERI Chat (`/v1/assist`, `/v1/app/tasks`, `/v1/notes`, `/v1/app/calendar`),
 * with the login's token: the CLI gets no access the app does not have for the same person. By default they work in
 * the WORK space (`--space ID`, `ERI_SPACE`, `space` in eri.json, or the only work space the server lists, sent as
 * `X-Brain-Space`); `--personal` addresses the personal space, after a one-time confirmation.
 *
 * Output is plain text on stdout (pipe-friendly, never colour: nothing to turn off for NO_COLOR), `--json` is one JSON
 * document, problems go to stderr in the person's language with an exit code:
 *   0 ok · 1 usage · 2 nothing found · 3 server unreachable or failed · 4 not logged in / refused · 5 needs the app (a confirmation card)
 */
import { registerCommand, type Flag, type ParseCtx } from "./registry.ts";
import { createInterface } from "node:readline/promises";
import { normalizeBaseUrl, type Lang } from "@enricof64/eri-pi";
import { EXIT_AUTH, EXIT_OK, EXIT_USAGE, type Io } from "./login.ts";
import { readConfig, readToken, writeConfig } from "./store.ts";

export const EXIT_NOTHING = 2;
export const EXIT_SERVER = 3;
export const EXIT_APP = 5;

export interface ShellArgs {
  command: "ask" | "task" | "note" | "agenda";
  sub?: string;
  words: string[];
  json?: boolean;
  personal?: boolean;
  yes?: boolean;
  space?: string;
  due?: string;
  when?: string;
  title?: string;
  all?: boolean;
}

const T = {
  it: {
    needLogin: "Non collegato a ERI: esegui `eri login`.",
    usage: {
      ask: 'uso: eri ask "domanda" [--json] [--space ID | --personal]   (senza testo, legge lo stdin)',
      task: "uso: eri task add \"titolo\" [--due AAAA-MM-GG] | list [--when today|overdue|week] [--all] | done RIF",
      note: 'uso: eri note add "testo" [--title T] | search parole',
      agenda: "uso: eri agenda [today|week]",
    },
    noWork: "Nessuno spazio di lavoro: indica --space ID (o ERI_SPACE), oppure usa --personal per lo spazio personale.",
    manyWork: "Più spazi di lavoro ({ids}): scegline uno con --space ID (o `space` in eri.json), oppure --personal.",
    confirmPersonal: "Stai per usare lo spazio PERSONALE dal terminale (task, note, agenda, memorie di una persona). Confermi? [s/N] ",
    needYes: "La prima volta --personal chiede conferma: aggiungi --yes (una tantum).",
    notConfirmed: "Annullato.",
    unreachable: "Non riesco a raggiungere il server ERI ({why}): VPN accesa?",
    refused: "Il server rifiuta l'accesso ({status}): esegui di nuovo `eri login`.",
    failed: "Il server risponde {status} ({code}).",
    noTasks: "Il server non ha un archivio task collegato per questo spazio.",
    askNeedsApp: "ERI chiede una conferma che si dà solo nell'app: aprila in ERI Chat.",
    askActions: "ERI ha chiesto azioni sul dispositivo: da terminale non vengono eseguite.",
    empty: "Niente.",
    tooLong: "Testo troppo lungo (max 8000 caratteri con lo stdin).",
    noText: "Manca il testo.",
    notFound: "Nessun task con il riferimento «{ref}».",
    ambiguous: "Il riferimento «{ref}» corrisponde a più task: scrivine di più.",
    done: "Fatto: {title}",
    added: "Aggiunto: [{ref}] {title}",
    noted: "Nota salvata: {title}",
  },
  en: {
    needLogin: "Not logged in to ERI: run `eri login`.",
    usage: {
      ask: 'usage: eri ask "question" [--json] [--space ID | --personal]   (without text, reads stdin)',
      task: 'usage: eri task add "title" [--due YYYY-MM-DD] | list [--when today|overdue|week] [--all] | done REF',
      note: 'usage: eri note add "text" [--title T] | search words',
      agenda: "usage: eri agenda [today|week]",
    },
    noWork: "No work space: pass --space ID (or ERI_SPACE), or use --personal for the personal space.",
    manyWork: "Several work spaces ({ids}): pick one with --space ID (or `space` in eri.json), or --personal.",
    confirmPersonal: "You are about to use the PERSONAL space from the terminal (a person's tasks, notes, agenda, memories). Confirm? [y/N] ",
    needYes: "The first time --personal asks for confirmation: add --yes (once).",
    notConfirmed: "Cancelled.",
    unreachable: "Cannot reach the ERI server ({why}): is the VPN on?",
    refused: "The server refuses access ({status}): run `eri login` again.",
    failed: "The server answered {status} ({code}).",
    noTasks: "The server has no task store linked for this space.",
    askNeedsApp: "ERI asks for a confirmation that can only be given in the app: open ERI Chat.",
    askActions: "ERI asked for actions on a device: they are not run from a terminal.",
    empty: "Nothing.",
    tooLong: "Text too long (8000 characters at most with stdin).",
    noText: "Missing text.",
    notFound: "No task with the reference «{ref}».",
    ambiguous: "The reference «{ref}» matches several tasks: write more of it.",
    done: "Done: {title}",
    added: "Added: [{ref}] {title}",
    noted: "Note saved: {title}",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");
const SPACE_RE = /^[A-Za-z0-9_:-]{1,80}$/;
const MAX_TEXT = 8000;

class Stop extends Error {
  code: number;
  say: string;
  constructor(code: number, say: string) {
    super(say);
    this.code = code;
    this.say = say;
  }
}

interface Reply {
  status: number;
  data: unknown;
}

function codeOf(data: unknown): string {
  const e = (data as { error?: { code?: unknown } } | null)?.error;
  return typeof e?.code === "string" ? e.code : "?";
}

async function readStdin(io: Io): Promise<string> {
  if (io.stdin.isTTY) return "";
  let out = "";
  for await (const chunk of io.stdin) {
    out += chunk.toString();
    if (out.length > MAX_TEXT * 2) break;
  }
  return out.trim();
}

export async function shellCommand(a: ShellArgs, dir: string, lang: Lang, io: Io & { envToken?: string | null }): Promise<number> {
  const s = T[lang];
  const out = (x: string) => io.stdout.write(`${x}\n`);
  const err = (x: string) => io.stderr.write(`eri: ${x}\n`);
  try {
    return await run(a, dir, lang, io, out);
  } catch (e) {
    if (e instanceof Stop) {
      if (e.say) err(e.say);
      return e.code;
    }
    err(fill(s.unreachable, { why: e instanceof Error ? e.message.slice(0, 80) : "?" }));
    return EXIT_SERVER;
  }
}

async function run(a: ShellArgs, dir: string, lang: Lang, io: Io & { envToken?: string | null }, out: (x: string) => void): Promise<number> {
  const s = T[lang];
  const usage = (): never => {
    throw new Stop(EXIT_USAGE, s.usage[a.command]);
  };
  const cfg = readConfig(dir);
  const token = io.envToken ?? readToken(dir);
  const server = io.env.ERI_SERVER ?? cfg.server;
  if (!token || !server) throw new Stop(EXIT_AUTH, s.needLogin);
  const base = normalizeBaseUrl(server);
  const f = io.fetch ?? fetch;

  const call = async (method: string, path: string, o: { body?: unknown; space?: string | null; timeoutMs?: number } = {}): Promise<Reply> => {
    const res = await f(`${base}${path}`, {
      method,
      headers: {
        authorization: `Bearer ${token}`,
        accept: "application/json",
        ...(o.body !== undefined ? { "content-type": "application/json" } : {}),
        ...(o.space ? { "x-brain-space": o.space } : {}),
      },
      body: o.body !== undefined ? JSON.stringify(o.body) : undefined,
      signal: AbortSignal.timeout(o.timeoutMs ?? 20000),
      redirect: "error",
    });
    let data: unknown = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (res.status === 401 || res.status === 403) {
      if (!(res.status === 403 && codeOf(data) !== "?" && !/auth|token|forbidden/.test(codeOf(data)))) throw new Stop(EXIT_AUTH, fill(s.refused, { status: String(res.status) }));
    }
    return { status: res.status, data };
  };
  const ok = (r: Reply, noStore?: string): unknown => {
    if (r.status >= 200 && r.status < 300) return r.data;
    if (codeOf(r.data).startsWith("tasks.not_")) throw new Stop(EXIT_NOTHING, noStore ?? s.noTasks);
    throw new Stop(EXIT_SERVER, fill(s.failed, { status: String(r.status), code: codeOf(r.data) }));
  };

  // the question is checked before anything goes over the network
  let q = "";
  if (a.command === "ask") {
    q = [a.words.join(" ").trim(), await readStdin(io)].filter(Boolean).join("\n\n");
    if (!q) throw new Stop(EXIT_USAGE, `${s.noText} ${s.usage.ask}`);
    if (q.length > MAX_TEXT) throw new Stop(EXIT_USAGE, s.tooLong);
  }

  // the space: work by default, personal only on request and after one confirmation
  let space: string | null = null;
  if (a.personal) {
    if (!cfg.personalConfirmed) {
      if (!a.yes) {
        if (io.stdin.isTTY && io.stdout.isTTY) {
          const rl = createInterface({ input: io.stdin, output: io.stdout });
          const yes = (await rl.question(s.confirmPersonal)).trim().toLowerCase();
          rl.close();
          if (!["s", "si", "sì", "y", "yes"].includes(yes)) throw new Stop(EXIT_USAGE, s.notConfirmed);
        } else throw new Stop(EXIT_USAGE, s.needYes);
      }
      writeConfig(dir, { ...cfg, personalConfirmed: true });
    }
  } else {
    const named = a.space ?? io.env.ERI_SPACE ?? cfg.space;
    if (named) {
      if (!SPACE_RE.test(named)) throw new Stop(EXIT_USAGE, s.noWork);
      space = named;
    } else {
      const r = ok(await call("GET", "/v1/app/spaces")) as { spaces?: { id?: unknown; kind?: unknown; status?: unknown }[] } | null;
      const work = (r?.spaces ?? []).filter((x) => x.kind === "work" && x.status !== "archived" && typeof x.id === "string" && SPACE_RE.test(x.id as string));
      if (work.length === 0) throw new Stop(EXIT_USAGE, s.noWork);
      if (work.length > 1) throw new Stop(EXIT_USAGE, fill(s.manyWork, { ids: work.map((x) => x.id).join(", ") }));
      space = work[0].id as string;
    }
  }
  const where = space ?? "personal";
  const json = (v: unknown) => out(JSON.stringify(v));

  switch (a.command) {
    case "ask": {
      const d = ok(await call("POST", "/v1/assist", { body: { text: q }, space, timeoutMs: 180000 })) as {
        text?: unknown;
        confirm?: unknown;
        awaiting?: unknown;
        device_actions?: unknown[];
      } | null;
      const text = typeof d?.text === "string" ? d.text : "";
      if (a.json) json({ text, space: where, needs_app: !!(d?.confirm || d?.awaiting) });
      else out(text);
      if (Array.isArray(d?.device_actions) && d.device_actions.length) io.stderr.write(`eri: ${s.askActions}\n`);
      if (d?.confirm || d?.awaiting) {
        io.stderr.write(`eri: ${s.askNeedsApp}\n`);
        return EXIT_APP;
      }
      return EXIT_OK;
    }
    case "task": {
      const sub = a.sub;
      if (sub === "list") {
        const d = ok(await call("GET", "/v1/app/tasks", { space })) as { tasks?: Task[] } | null;
        let tasks = (d?.tasks ?? []).filter((t) => typeof t?.title === "string");
        if (a.when) tasks = tasks.filter((t) => matchesWhen(t, a.when!));
        tasks.sort((x, y) => (x.due_date ?? "9999").localeCompare(y.due_date ?? "9999") || x.title.localeCompare(y.title));
        if (!a.all) tasks = tasks.slice(0, 50);
        if (a.json) json({ space: where, tasks: tasks.map(pub) });
        else out(tasks.length ? tasks.map(line).join("\n") : s.empty);
        return tasks.length ? EXIT_OK : EXIT_NOTHING;
      }
      if (sub === "add") {
        const title = a.words.join(" ").trim();
        if (!title) usage();
        if (a.due && !/^\d{4}-\d{2}-\d{2}$/.test(a.due)) usage();
        const t = ok(await call("POST", "/v1/app/tasks", { body: { title, ...(a.due ? { due_date: a.due } : {}) }, space })) as Task;
        if (a.json) json({ space: where, task: pub(t) });
        else out(fill(s.added, { ref: String(t.id ?? ""), title: String(t.title ?? title) }));
        return EXIT_OK;
      }
      if (sub === "done") {
        const ref = a.words[0];
        if (!ref || a.words.length > 1) usage();
        const d = ok(await call("GET", "/v1/app/tasks", { space })) as { tasks?: Task[] } | null;
        const hits = (d?.tasks ?? []).filter((t) => String(t.id ?? "").startsWith(ref!));
        if (hits.length === 0) throw new Stop(EXIT_NOTHING, fill(s.notFound, { ref }));
        if (hits.length > 1) throw new Stop(EXIT_USAGE, fill(s.ambiguous, { ref }));
        const t = ok(await call("POST", `/v1/app/tasks/${encodeURIComponent(String(hits[0].id))}`, { body: { done: true }, space })) as Task;
        if (a.json) json({ space: where, task: pub(t) });
        else out(fill(s.done, { title: String(t.title ?? hits[0].title) }));
        return EXIT_OK;
      }
      return usage();
    }
    case "note": {
      if (a.sub === "add") {
        const text = (a.words.join(" ").trim() || (await readStdin(io))).trim();
        if (!text) throw new Stop(EXIT_USAGE, `${s.noText} ${s.usage.note}`);
        const title = (a.title ?? text.split("\n")[0]).slice(0, 80);
        const n = ok(await call("POST", "/v1/notes", { body: { title, content: text }, space })) as { id?: unknown; title?: unknown } | null;
        if (a.json) json({ space: where, note: { id: n?.id ?? null, title: n?.title ?? title } });
        else out(fill(s.noted, { title: String(n?.title ?? title) }));
        return EXIT_OK;
      }
      if (a.sub === "search") {
        const words = a.words.join(" ").toLowerCase().split(/\s+/).filter(Boolean);
        if (!words.length) usage();
        const d = ok(await call("GET", "/v1/notes", { space })) as { notes?: { id?: unknown; title?: unknown; content?: unknown }[] } | null;
        const hits = (d?.notes ?? [])
          .filter((n) => words.every((w) => `${String(n.title ?? "")} ${String(n.content ?? "")}`.toLowerCase().includes(w)))
          .slice(0, 10)
          .map((n) => ({ id: n.id ?? null, title: String(n.title ?? ""), snippet: String(n.content ?? "").replace(/\s+/g, " ").slice(0, 160) }));
        if (a.json) json({ space: where, notes: hits });
        else out(hits.length ? hits.map((h) => `${h.title}: ${h.snippet}`).join("\n") : s.empty);
        return hits.length ? EXIT_OK : EXIT_NOTHING;
      }
      return usage();
    }
    case "agenda": {
      const span = a.words[0] ?? "today";
      if (!["today", "week"].includes(span) || a.words.length > 1) usage();
      const day = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      const from = new Date();
      const to = new Date(from.getTime() + (span === "week" ? 7 : 1) * 86400000);
      const d = ok(await call("GET", `/v1/app/calendar?from=${day(from)}&to=${day(to)}`, { space })) as { events?: Ev[] } | null;
      const evs = (d?.events ?? []).filter((e) => typeof e?.summary === "string");
      if (a.json) json({ space: where, from: day(from), to: day(to), events: evs.map((e) => ({ start: e.start ?? null, end: e.end ?? null, summary: e.summary, location: e.location ?? null })) });
      else out(evs.length ? evs.map((e) => `${String(e.start ?? "").replace("T", " ").slice(0, 16)}  ${e.summary}${e.location ? ` @ ${e.location}` : ""}`).join("\n") : s.empty);
      return evs.length ? EXIT_OK : EXIT_NOTHING;
    }
  }
}

interface Task {
  id?: unknown;
  title: string;
  done?: boolean;
  due_date?: string | null;
}
interface Ev {
  summary: string;
  start?: string;
  end?: string;
  location?: string;
}
const pub = (t: Task) => ({ id: t.id ?? null, title: t.title, done: !!t.done, due: t.due_date ?? null });
const line = (t: Task) => `[${String(t.id ?? "").slice(0, 8)}] ${t.title}${t.due_date ? ` (${String(t.due_date).slice(0, 10)})` : ""}`;

function matchesWhen(t: Task, when: string): boolean {
  const due = t.due_date ? String(t.due_date).slice(0, 10) : null;
  if (!due) return false;
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  if (when === "overdue") return due < today;
  if (when === "today") return due <= today;
  const w = new Date(now.getTime() + 7 * 86400000);
  const end = `${w.getFullYear()}-${String(w.getMonth() + 1).padStart(2, "0")}-${String(w.getDate()).padStart(2, "0")}`;
  return due < end;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
const SHARED: readonly Flag[] = [{ name: "--json" }, { name: "--space", value: true }, { name: "--personal" }, { name: "--yes" }];

/** `eri ask|task|note|agenda`: the words after the sub-command and their flags (SPEC §483). */
function parseShellArg({ argv, i, out, valueOf }: ParseCtx): number {
  const a = argv[i];
  out.words ??= [];
  if (a === "--json") out.json = true;
  else if (a === "--personal") out.personal = true;
  else if (a === "--yes" || a === "-y") out.yes = true;
  else if (a === "--all") out.all = true;
  else {
    const opt = (["--space", "--due", "--when", "--title"] as const)
      .map((name) => [name, valueOf(name)] as const)
      .find(([, v]) => v !== null);
    if (opt) {
      const [name, [v, n]] = opt as [string, [string | undefined, number]];
      if (!v) out.error ??= `${name} VALUE`;
      else if (name === "--space") out.space = v;
      else if (name === "--due") out.due = v;
      else if (name === "--when") {
        if (["today", "overdue", "week"].includes(v)) out.when = v;
        else out.error ??= "--when today|overdue|week";
      } else out.noteTitle = v;
      return n;
    }
    if (a.startsWith("-") && a !== "-") out.error ??= a;
    else if ((out.command === "task" || out.command === "note") && !out.sub) out.sub = a;
    else out.words.push(a);
  }
  return 1;
}

registerCommand({
  name: "ask",
  order: 7,
  desc: "one answer on stdout",
  flags: SHARED,
  help: {
    it: `uso: eri ask "domanda" [--json] [--space ID | --personal]
  Una risposta di ERI su stdout (senza testo legge lo stdin). Di default lavora nello spazio di LAVORO.
  --json            un solo documento JSON
  --space ID        lo spazio di lavoro da usare (anche ERI_SPACE o \`space\` in eri.json)
  --personal        lo spazio personale (chiede conferma la prima volta; --yes per confermare)
  uscita: 0 ok · 1 uso · 2 niente trovato · 3 server · 4 accesso · 5 serve l'app`,
    en: `usage: eri ask "question" [--json] [--space ID | --personal]
  One answer from ERI on stdout (without text it reads stdin). It works in the WORK space by default.
  --json            a single JSON document
  --space ID        the work space to use (also ERI_SPACE or \`space\` in eri.json)
  --personal        the personal space (asks once; --yes to confirm)
  exit: 0 ok · 1 usage · 2 nothing found · 3 server · 4 sign-in · 5 needs the app`,
  },
  parse: parseShellArg,
});

registerCommand({
  name: "task",
  order: 8,
  desc: "tasks: add, list, done",
  subs: ["add", "list", "done"],
  flags: [...SHARED, { name: "--due", value: true }, { name: "--when", value: ["today", "overdue", "week"] }, { name: "--all" }],
  help: {
    it: `uso: eri task add "titolo" [--due AAAA-MM-GG] | list [--when today|overdue|week] [--all] | done RIF
  add     crea un task          list   elenca i task aperti (--all anche i chiusi)
  done    completa il task con quel riferimento (titolo o parte)
  --json  --space ID  --personal  come in \`eri ask --help\``,
    en: `usage: eri task add "title" [--due YYYY-MM-DD] | list [--when today|overdue|week] [--all] | done REF
  add     create a task         list   open tasks (--all includes closed ones)
  done    complete the task with that reference (title or part of it)
  --json  --space ID  --personal  as in \`eri ask --help\``,
  },
  parse: parseShellArg,
});

registerCommand({
  name: "note",
  order: 9,
  desc: "notes: add, search",
  subs: ["add", "search"],
  flags: [...SHARED, { name: "--title", value: true }],
  help: {
    it: `uso: eri note add "testo" [--title T] | search parole
  add     salva una nota        search cerca nelle note
  --json  --space ID  --personal  come in \`eri ask --help\``,
    en: `usage: eri note add "text" [--title T] | search words
  add     save a note           search search the notes
  --json  --space ID  --personal  as in \`eri ask --help\``,
  },
  parse: parseShellArg,
});

registerCommand({
  name: "agenda",
  order: 10,
  desc: "calendar: today or the week",
  subs: ["today", "week"],
  flags: SHARED,
  help: {
    it: `uso: eri agenda [today|week]
  Gli impegni di oggi (predefinito) o della settimana.
  --json  --space ID  --personal  come in \`eri ask --help\``,
    en: `usage: eri agenda [today|week]
  Today's commitments (default) or this week's.
  --json  --space ID  --personal  as in \`eri ask --help\``,
  },
  parse: parseShellArg,
});
