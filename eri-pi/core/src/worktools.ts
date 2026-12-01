// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Two tools of Claude Code's daily flow, in the `eri` CLI only:
 *  - `todo`: the model's own checklist for multi-step work, shown live under
 *    the editor and kept in the session (tool-result details, so /resume and
 *    branching restore it);
 *  - `ask_user_question`: a structured question with options, and a free-text
 *    «other», that the model puts to the person instead of guessing. With no
 *    terminal (-p, JSON, a web turn) it never blocks: it tells the model to
 *    ask in its reply and stop.
 * Adapted from Pi's examples `todo.ts` and `question.ts` (MIT, earendil-works/pi).
 * Both are in the policy's no-ask list (policy.ts WEB_READ_TOOLS).
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";

export const TODO_TOOL = "todo";
export const ASK_TOOL = "ask_user_question";

interface Todo {
  id: number;
  text: string;
  done: boolean;
}
interface TodoDetails {
  action: string;
  todos: Todo[];
  nextId: number;
  error?: string;
}

const S = {
  it: {
    empty: "(nessuna voce)",
    noText: "serve `text` per add",
    noId: "id {id} inesistente",
    cleared: "Lista svuotata",
    other: "Altro (scrivo io)…",
    otherPrompt: "La tua risposta:",
    noTerminal: "Non c'è un terminale per chiedere. Fai la domanda nella risposta e fermati: la persona risponderà.",
    cancelled: "La persona non ha scelto (annullato). Non indovinare: chiedi in chiaro nella risposta o procedi con l'ipotesi più prudente dichiarandola.",
    answered: "La persona ha risposto: {answer}",
    answeredOther: "La persona ha scritto: {answer}",
    todosCmd: "Mostra la lista di cose da fare del modello",
  },
  en: {
    empty: "(no items)",
    noText: "`text` is required for add",
    noId: "no item with id {id}",
    cleared: "List cleared",
    other: "Other (I type it)…",
    otherPrompt: "Your answer:",
    noTerminal: "There is no terminal to ask. Put the question in your reply and stop: the person will answer.",
    cancelled: "The person did not choose (cancelled). Do not guess: ask plainly in your reply, or go on with the safest assumption and say so.",
    answered: "The person answered: {answer}",
    answeredOther: "The person wrote: {answer}",
    todosCmd: "Show the model's to-do list",
  },
} as const;

const fill = (s: string, p: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(p[k] ?? ""));

export const todoLines = (todos: readonly Todo[]): string[] => todos.map((t) => `${t.done ? "✓" : "○"} #${t.id} ${t.text}`);
const todoText = (todos: readonly Todo[], empty: string) => (todos.length ? todos.map((t) => `[${t.done ? "x" : " "}] #${t.id}: ${t.text}`).join("\n") : empty);

/** Restore the list from the tool results of the current branch. */
export function restoreTodos(entries: readonly unknown[]): { todos: Todo[]; nextId: number } {
  let todos: Todo[] = [];
  let nextId = 1;
  for (const e of entries as { type?: string; message?: { role?: string; toolName?: string; details?: TodoDetails } }[]) {
    if (e?.type !== "message" || e.message?.role !== "toolResult" || e.message.toolName !== TODO_TOOL) continue;
    const d = e.message.details;
    if (d && Array.isArray(d.todos) && !d.error) {
      todos = d.todos.filter((t) => t && typeof t.id === "number" && typeof t.text === "string").map((t) => ({ id: t.id, text: t.text, done: !!t.done }));
      nextId = typeof d.nextId === "number" ? d.nextId : todos.reduce((m, t) => Math.max(m, t.id), 0) + 1;
    }
  }
  return { todos, nextId };
}

export function installWorkTools(pi: ExtensionAPI, o: { lang: Lang; remoteTurn?: () => boolean }): void {
  const s = S[o.lang];
  let todos: Todo[] = [];
  let nextId = 1;
  const show = (ctx: ExtensionContext) => {
    if (ctx.mode !== "tui") return;
    const open = todos.filter((t) => !t.done).length;
    ctx.ui.setWidget("eri.todo", todos.length ? [`${todos.length - open}/${todos.length}`, ...todoLines(todos)] : undefined);
  };
  const reload = (_e: unknown, ctx: ExtensionContext) => {
    ({ todos, nextId } = restoreTodos(ctx.sessionManager.getBranch()));
    show(ctx);
  };
  pi.on("session_start", reload);
  pi.on("session_tree", reload);

  pi.registerTool({
    name: TODO_TOOL,
    label: "Todo",
    description:
      "Your own checklist for work with three or more steps: add the steps at the start, toggle each one done as you finish it, so the person sees progress. Actions: list, add (text), toggle (id), clear. Skip it for a single quick step.",
    promptSnippet: "todo: keep a checklist of the steps of a multi-step task (add, toggle, list, clear)",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", enum: ["list", "add", "toggle", "clear"] },
        text: { type: "string", description: "The step (for add)" },
        id: { type: "number", description: "The step's number (for toggle)" },
      },
      required: ["action"],
      additionalProperties: false,
    },
    executionMode: "sequential",
    async execute(_id: string, params: unknown, _signal: unknown, _u: unknown, ctx: ExtensionContext) {
      const p = (params ?? {}) as { action?: string; text?: string; id?: number };
      const done = (text: string, error?: string) => ({ content: [{ type: "text" as const, text }], details: { action: String(p.action), todos: todos.map((t) => ({ ...t })), nextId, ...(error ? { error } : {}) } });
      switch (p.action) {
        case "add": {
          const text = String(p.text ?? "").trim().slice(0, 300);
          if (!text) return done(s.noText, s.noText);
          todos.push({ id: nextId++, text, done: false });
          show(ctx);
          return done(`+ #${nextId - 1}: ${text}\n${todoText(todos, s.empty)}`);
        }
        case "toggle": {
          const t = todos.find((x) => x.id === p.id);
          if (!t) return done(fill(s.noId, { id: String(p.id) }), "id");
          t.done = !t.done;
          show(ctx);
          return done(todoText(todos, s.empty));
        }
        case "clear":
          todos = [];
          nextId = 1;
          show(ctx);
          return done(s.cleared);
        default:
          return done(todoText(todos, s.empty));
      }
    },
  } as never);

  pi.registerCommand("todos", {
    description: s.todosCmd,
    handler: async (_a, ctx) => ctx.ui.notify(todos.length ? todoLines(todos).join("\n") : s.empty, "info"),
  });

  pi.registerTool({
    name: ASK_TOOL,
    label: "Question",
    description:
      "Ask the person ONE question with 2-5 options when the answer changes the result and you cannot find it out yourself (a design choice, which of two files, a destructive step). The person may also type their own answer. Do not use it for trivia you can decide or check. Returns the chosen option or the typed text.",
    promptSnippet: "ask_user_question: put a question with options to the person instead of guessing",
    parameters: {
      type: "object",
      properties: {
        question: { type: "string", description: "The question, one sentence" },
        options: { type: "array", items: { type: "string" }, minItems: 2, maxItems: 5, description: "The choices, short" },
      },
      required: ["question", "options"],
      additionalProperties: false,
    },
    executionMode: "sequential",
    async execute(_id: string, params: unknown, _signal: unknown, _u: unknown, ctx: ExtensionContext) {
      const text = (m: string, answer: string | null = null) => ({ content: [{ type: "text" as const, text: m }], details: { answer } });
      const p = (params ?? {}) as { question?: string; options?: unknown };
      const options = (Array.isArray(p.options) ? p.options : []).map((x) => String(x).trim()).filter(Boolean).slice(0, 5);
      if (!ctx.hasUI || ctx.mode !== "tui" || o.remoteTurn?.() === true) return text(s.noTerminal);
      if (!p.question || options.length < 2) return text("question and at least 2 options are required");
      const choice = await ctx.ui.select(String(p.question), [...options, s.other], { signal: ctx.signal });
      if (choice === undefined) return text(s.cancelled);
      if (choice === s.other) {
        const typed = (await ctx.ui.input(s.otherPrompt))?.trim();
        return typed ? text(fill(s.answeredOther, { answer: typed }), typed) : text(s.cancelled);
      }
      return text(fill(s.answered, { answer: choice }), choice);
    },
  } as never);
}
