/**
 * The session board in the `eri` terminal (SPEC §779): the agent's own Kanban, kept INSIDE the session.
 *
 *  - the board is a session entry (`eri.board`), so `eri --resume` and branching restore it (the same mechanism
 *    as `todo`); nothing is written outside the session and no server is needed;
 *  - `/board` shows the columns and takes the commands; the widget `eri.board` is the one-line view;
 *  - the driver feeds ONE card at a time into this same conversation (shared context), only after the person's
 *    `/board run`; a card ends when the model calls `board_done` / `board_block`, with one nudge if it forgets;
 *  - after a closed terminal the board comes back PAUSED and the `doing` card interrupted: nothing resumes alone.
 *
 * Off unless `ERI_BOARD=1`. The model-written plan (`board_plan`, the model's `board_add`) needs `ERI_BOARD_MODEL_PLAN=1`
 * as well. The rules are `model.ts` (golden-tested against the runner's `board.py`).
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "../i18n.ts";
import * as B from "./model.ts";

export const BOARD_ENTRY = "eri.board";
export const BOARD_TOOLS = ["board_done", "board_block", "board_note", "board_status"] as const;
export const BOARD_PLAN_TOOLS = ["board_plan", "board_add"] as const;

const S = {
  it: {
    off: "La bacheca è spenta (ERI_BOARD=1 per accenderla).",
    empty: "(la bacheca è vuota: /board add <titolo>)",
    cols: { todo: "Da fare", doing: "In corso", verify: "In verifica", done: "Fatto", blocked: "Bloccato" },
    usage: "Uso: /board [add <titolo> | edit N <testo> | move N before|after M | run [N] | pause [now] | resume | stop [continue] | skip N | retry N [nota] | approve N | review on|off | export]",
    noCard: "Nessuna scheda numero {n}.",
    started: "Bacheca avviata: una scheda alla volta.",
    unavailable: "Non ancora disponibile: la delega arriva con le app.",
    cmd: "La bacheca di sessione dell'agente: schede, esecuzione una alla volta",
    noRun: "Nessuna scheda in corso.",
  },
  en: {
    off: "The board is off (set ERI_BOARD=1 to turn it on).",
    empty: "(the board is empty: /board add <title>)",
    cols: { todo: "To do", doing: "Doing", verify: "Verifying", done: "Done", blocked: "Blocked" },
    usage: "Usage: /board [add <title> | edit N <text> | move N before|after M | run [N] | pause [now] | resume | stop [continue] | skip N | retry N [note] | approve N | review on|off | export]",
    noCard: "No card number {n}.",
    started: "Board started: one card at a time.",
    unavailable: "Not available yet: delegation comes with the apps.",
    cmd: "The agent's session board: cards, run one at a time",
    noRun: "No card is running.",
  },
} as const;

export const boardEnabled = (env: Record<string, string | undefined>): boolean => env.ERI_BOARD === "1";

/** The board as a terminal text: the five columns as lines. */
export function renderColumns(b: B.Board, lang: Lang): string {
  const s = S[lang];
  if (!b.cards.length) return s.empty;
  const head = `${lang === "it" ? "Bacheca" : "Board"} · ${b.state} · ${B.progress(b).done}/${b.cards.length}${b.review_each ? " · review" : ""}`;
  const lines = [head];
  for (const col of B.COLUMNS) {
    const cs = b.cards.filter((c) => c.column === col);
    if (!cs.length) continue;
    lines.push(`${s.cols[col]} (${cs.length})`);
    for (const c of cs) {
      const extra = c.column === "blocked" && c.blocked ? ` ⛔ ${c.blocked.reason}: ${c.blocked.text}` : c.column === "doing" ? " ▶" : c.result ? ` — ${B.clip(c.result, 60)}` : "";
      lines.push(`  ${c.source === "agent" ? "✦" : " "}#${c.n} ${c.title}${extra}`);
    }
  }
  return lines.join("\n");
}

/** The widget under the editor: `── bacheca ─ 3/9 ─ ▶ 4 Handler /v2` and one status symbol per card. */
export function renderWidget(b: B.Board, lang: Lang): string[] | undefined {
  if (!b.cards.length) return undefined;
  const mark = (c: B.Card) => ({ done: "✓", doing: "▶", verify: "◐", blocked: "⛔", todo: "·" })[c.column] + c.n;
  const run = b.cards.find((c) => c.id === b.running_card);
  const state = b.state === "paused" ? (lang === "it" ? " · in pausa" : " · paused") : "";
  const secs = run?.started_at ? Math.max(0, Math.round(Date.now() / 1000 - run.started_at)) : 0;
  return [`── ${lang === "it" ? "bacheca" : "board"} ─ ${B.progress(b).done}/${b.cards.length}${run ? ` ─ ▶ ${run.n} ${B.clip(run.title, 40)} · ${Math.round(secs / 60)}m` : ""}${state} ──`, b.cards.map(mark).join(" ")];
}

/** `/board` arguments to one op of the closed set (or an error text). Cards are named by their number. */
export function parseCommand(b: B.Board, args: string, lang: Lang): { op?: B.Op; ops?: B.Op[]; error?: string; special?: string } {
  const s = S[lang];
  const [verb = "", ...rest] = args.trim().split(/\s+/).filter(Boolean);
  const byN = (x: string | undefined): B.Card | undefined => b.cards.find((c) => String(c.n) === String(x ?? "").replace(/^#/, ""));
  const need = (x: string | undefined): B.Card | string => byN(x) ?? s.noCard.replace("{n}", String(x ?? ""));
  switch (verb) {
    case "add": {
      const title = rest.join(" ").trim();
      return title ? { op: { op: "add", title, prompt: title } } : { error: s.usage };
    }
    case "edit": {
      const c = need(rest[0]);
      if (typeof c === "string") return { error: c };
      const text = rest.slice(1).join(" ").trim();
      return text ? { op: { op: "edit", card: c.id, prompt: text } } : { error: s.usage };
    }
    case "move": {
      const c = need(rest[0]);
      const m = need(rest[2]);
      if (typeof c === "string") return { error: c };
      if (typeof m === "string") return { error: m };
      return rest[1] === "before" || rest[1] === "after" ? { op: { op: "move", card: c.id, [rest[1]]: m.id } } : { error: s.usage };
    }
    case "run": {
      if (!rest[0]) return { op: { op: "run" } };
      const c = need(rest[0]);
      return typeof c === "string" ? { error: c } : { op: { op: "run", card: c.id } };
    }
    case "resume":
      return { op: { op: "resume" } };
    case "pause":
      return { op: { op: "pause", now: rest[0] === "now" } };
    case "stop": {
      const run = b.cards.find((c) => c.id === b.running_card);
      return run ? { op: { op: "stop", card: run.id, continue: rest[0] === "continue" } } : { error: s.noRun };
    }
    case "skip":
    case "retry":
    case "approve": {
      const c = need(rest[0]);
      if (typeof c === "string") return { error: c };
      return { op: { op: verb, card: c.id, ...(verb === "retry" && rest.length > 1 ? { note: rest.slice(1).join(" ") } : {}) } };
    }
    case "review":
      return { op: { op: "review_each", on: rest[0] !== "off" } };
    case "delegate":
      return { error: s.unavailable };
    case "export":
      return { special: "export" };
    case "":
    case "show":
      return { special: "show" };
    default:
      return { error: s.usage };
  }
}

/** The Markdown of a board («Salva come…» in the terminal prints it; the server export is ERI Code's). */
export function exportMarkdown(b: B.Board): string {
  return [`# Board`, "", ...b.cards.map((c) => `- [${c.column === "done" ? "x" : " "}] #${c.n} ${c.title}${c.blocked ? ` (blocked: ${c.blocked.reason})` : ""}${c.result ? ` — ${c.result}` : ""}`)].join("\n");
}

export const cardPrompt = (b: B.Board, c: B.Card): string =>
  [
    `[ERI Code · board card ${c.n} of ${b.cards.length}]`,
    "You are working through a task board, one card at a time, in this same conversation. The board so far:",
    "",
    B.ledger(b),
    "",
    "Work ONLY on this card:",
    "",
    `    #${c.n} ${c.title}`,
    "",
    c.prompt,
    "",
    "Keep the change minimal and focused, follow the project's patterns, and verify what you did.",
    "When the card is done, call `board_done` with one or two sentences of what you did. If you cannot complete it (unclear task, failing tests you cannot fix, work beyond the card), call `board_block` with the reason instead. Do not start another card: the person starts the board and the next card is fed to you.",
  ].join("\n");

export const nudgePrompt = (c: B.Card): string =>
  `[ERI Code · board card ${c.n}]\nYour turn ended without a report for card #${c.n} (${c.title}). Call \`board_done\` with a short summary if the card is finished, or \`board_block\` with the reason if it is not. Do not do any more work on the card.`;

/** The board from the session's entries: the last `eri.board` entry of the branch. */
export function restoreBoard(entries: readonly unknown[]): B.Board | null {
  let out: B.Board | null = null;
  for (const e of entries as { type?: string; customType?: string; data?: B.Board }[]) {
    if (e?.type === "custom" && e.customType === BOARD_ENTRY && e.data && Array.isArray(e.data.cards)) out = e.data;
  }
  return out ? structuredClone(out) : null;
}

export interface BoardOptions {
  lang: Lang;
  env: Record<string, string | undefined>;
}

export function installBoard(pi: ExtensionAPI, o: BoardOptions): void {
  if (!boardEnabled(o.env)) return;
  const s = S[o.lang];
  const modelPlan = o.env.ERI_BOARD_MODEL_PLAN === "1";
  let b = B.newBoard("terminal");
  let report: { kind: "done" | "block"; text: string } | null = null;
  let nudged = false;
  let steps = 0;
  let limitHit = "";
  let timer: ReturnType<typeof setTimeout> | undefined;
  let seq = 0;
  const newId = () => `c_${Date.now().toString(36)}${(seq++).toString(36)}`;

  const clearTimer = () => {
    if (timer) clearTimeout(timer);
    timer = undefined;
  };
  const save = (ctx?: ExtensionContext) => {
    pi.appendEntry(BOARD_ENTRY, structuredClone(b));
    if (ctx && ctx.mode === "tui") ctx.ui.setWidget("eri.board", renderWidget(b, o.lang));
  };
  const reload = (_e: unknown, ctx: ExtensionContext) => {
    b = restoreBoard(ctx.sessionManager.getBranch()) ?? B.newBoard("terminal");
    if (B.recover(b)) save(ctx);                        // a closed terminal: paused, the `doing` card interrupted
    else if (ctx.mode === "tui") ctx.ui.setWidget("eri.board", renderWidget(b, o.lang));
  };
  pi.on("session_start", reload);
  pi.on("session_tree", reload);

  const feed = (ctx: ExtensionContext): void => {
    const cid = B.nextCard(b);
    if (!cid) {
      B.settle(b);
      save(ctx);
      return;
    }
    const card = B.find(b, cid);
    B.start(b, cid, Date.now() / 1000);                  // written before it is acted on
    report = null;
    nudged = false;
    steps = 0;
    limitHit = "";
    save(ctx);
    clearTimer();
    timer = setTimeout(() => {
      limitHit = "limit: time";
      ctx.abort();
    }, card.limits.wall_s * 1000);
    timer.unref?.();                                   // a closed terminal must not wait for a card's clock
    pi.sendUserMessage(cardPrompt(b, card));
  };

  pi.on("tool_execution_end", (e, ctx) => {
    const ev = e as { toolName?: string; isError?: boolean };
    if (!b.running_card || String(ev.toolName ?? "").startsWith("board_")) return;
    steps += 1;
    B.addStep(b, b.running_card, `${ev.toolName}${ev.isError ? " (error)" : ""}`);
    if (steps > B.find(b, b.running_card).limits.max_steps) {
      limitHit = "limit: steps";
      ctx.abort();
    }
  });

  pi.on("tool_execution_end", (e, ctx) => {
    // `todo` is an alias of the board: the model's checklist shows up as cards (SPEC §779.1)
    const ev = e as { toolName?: string; isError?: boolean; result?: { details?: { todos?: B.TodoItem[] } } };
    const todos = ev.toolName === "todo" && !ev.isError ? ev.result?.details?.todos : undefined;
    if (Array.isArray(todos) && B.syncTodos(b, todos, Date.now() / 1000)) save(ctx);
  });

  pi.on("agent_settled", (e, ctx) => {
    const cid = b.running_card;
    if (!cid) return;
    clearTimer();
    const aborted = (e as { aborted?: boolean }).aborted === true;
    if (limitHit) B.block(b, cid, "failed", limitHit);
    else if (aborted) {
      if (b.pause_now) B.backToTodo(b, cid);
      else {
        const cont = b.stop === cid && b.stop_continue;
        B.block(b, cid, "stopped", "stopped by the person", !cont);
        b.stop = null;
      }
    } else if (!report) {
      if (!nudged) {
        nudged = true;
        pi.sendUserMessage(nudgePrompt(B.find(b, cid)));
        return;
      }
      B.block(b, cid, "failed", "no report");
    } else if (report.kind === "block") B.block(b, cid, "failed", report.text);
    else {
      B.reportDone(b, cid, report.text);
      B.verifyResult(b, cid, null, "");                  // the terminal has no project check: «non verificata»
      if (B.find(b, cid).column === "verify") b.state = "paused"; // review each card: waits for «Approva»
    }
    save(ctx);
    if (b.state === "running" && !limitHit) feed(ctx);
  });

  const apply = (ctx: ExtensionContext, ops: B.Op[], actor = "user"): string | null => {
    try {
      B.applyOps(b, b.rev, ops, Date.now() / 1000, ops.map(newId), actor);
    } catch (e) {
      if (e instanceof B.BoardError) return `${e.code}: ${e.detail}`;
      throw e;
    }
    save(ctx);
    return null;
  };

  pi.registerCommand("board", {
    description: s.cmd,
    handler: async (args, ctx) => {
      const p = parseCommand(b, args, o.lang);
      if (p.error) return ctx.ui.notify(p.error, "warning");
      if (p.special === "show") return ctx.ui.notify(renderColumns(b, o.lang), "info");
      if (p.special === "export") return ctx.ui.notify(exportMarkdown(b), "info");
      const kind = p.op?.op;
      if ((kind === "run" || kind === "resume") && !ctx.isIdle() && !b.running_card) return ctx.ui.notify("The agent is working: wait for it.", "warning");
      const err = apply(ctx, [p.op as B.Op]);
      if (err) return ctx.ui.notify(err, "warning");
      if ((kind === "pause" && b.pause_now) || kind === "stop") ctx.abort();
      else if ((kind === "run" || kind === "resume") && !b.running_card && b.state === "running") {
        ctx.ui.notify(s.started, "info");
        feed(ctx);
      }
      ctx.ui.notify(renderColumns(b, o.lang), "info");
    },
  });

  const tool = (name: string, description: string, props: Record<string, unknown>, required: string[], run: (p: Record<string, unknown>, ctx: ExtensionContext) => string) =>
    pi.registerTool({
      name,
      label: name,
      description,
      promptSnippet: `${name}: ${description.split(".")[0]}`,
      parameters: { type: "object", properties: props, required, additionalProperties: false },
      executionMode: "sequential",
      async execute(_id: string, params: unknown, _signal: unknown, _u: unknown, ctx: ExtensionContext) {
        const text = run((params ?? {}) as Record<string, unknown>, ctx);
        return { content: [{ type: "text" as const, text }], details: {} };
      },
    } as never);
  const needCard = (): string | null => (b.running_card ? null : "No card is running: the board only works through the person's start.");

  tool("board_status", "Read the board: every card with its number, title, status and a line of result. Read-only.", {}, [], () => B.ledger(b) || "(the board is empty)");
  tool("board_done", "Report the current board card as finished, with one or two sentences of what you did. The board then verifies it and moves on; do no more work on the card after calling this.", { summary: { type: "string" } }, ["summary"], (p) => {
    const why = needCard();
    const summary = B.clip(p.summary, B.MAX_RESULT);
    if (why || !summary) return why ?? "board_done needs a summary";
    report = { kind: "done", text: summary };
    return "Card reported done. Stop now: the board verifies it and takes the next.";
  });
  tool("board_block", "Report that you cannot complete the current board card. The board pauses and the person decides.", { reason: { type: "string" } }, ["reason"], (p) => {
    const why = needCard();
    if (why) return why;
    report = { kind: "block", text: B.clip(p.reason || "blocked", 300) };
    return "Card blocked. Stop now.";
  });
  tool("board_note", "Add a short progress note to the current board card (shown in its log).", { text: { type: "string" } }, ["text"], (p) => {
    const why = needCard();
    if (why) return why;
    B.addStep(b, b.running_card as string, String(p.text ?? ""));
    return "noted";
  });
  if (modelPlan) {
    tool("board_add", "Add ONE card to the board that decomposes the work you are doing (at most +50 % of the board). It starts nothing: the person starts the board.", { title: { type: "string" }, prompt: { type: "string" }, after: { type: "string" } }, ["title"], (p, ctx) => {
      const err = apply(ctx, [{ op: "add", title: p.title, prompt: p.prompt, after: p.after }], "agent");
      return err ?? "card added; the board waits for the person to start it";
    });
    tool(
      "board_plan",
      "Propose the whole plan of a big job as 3 to 30 small cards, only when the board is empty. It starts nothing: the person reviews the cards and starts the board.",
      { goal: { type: "string" }, cards: { type: "array", items: { type: "object", properties: { title: { type: "string" }, prompt: { type: "string" } }, required: ["title"] } } },
      ["cards"],
      (p, ctx) => {
        const cards = (Array.isArray(p.cards) ? p.cards : []).slice(0, 30) as { title?: string; prompt?: string }[];
        if (b.cards.length) return "the board already has cards: use board_add";
        if (cards.length < 3) return "board_plan needs between 3 and 30 cards";
        const err = apply(ctx, cards.map((c) => ({ op: "add", title: c.title, prompt: c.prompt })), "agent_plan");
        return err ?? `${cards.length} cards added; the board waits for the person to start it`;
      },
    );
  }
}
