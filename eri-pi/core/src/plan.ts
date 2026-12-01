// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Plan mode with an approval, as in Claude Code: the person puts the session
 * in Plan (Shift+Tab, /access plan, /plan), the model investigates read-only
 * and ends with `exit_plan`, which SHOWS the plan and asks. Approve and the
 * session leaves Plan mode (Ask, or Auto for the workspace) so the same turn
 * goes on to carry the plan out; refuse, or ask for changes, and it stays
 * read-only and the model revises.
 *
 * `exit_plan` only works in Plan mode and only with a terminal: a run without
 * one (-p, a web turn) never switches mode by itself. The mode change is the
 * person's choice in the prompt, never the model's.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import type { PermissionMode } from "./policy.ts";

export const EXIT_PLAN_TOOL = "exit_plan";

const S = {
  it: {
    desc: "Passa in modalità Plan (sola lettura) e prepara un piano da approvare",
    approve: "Sì, esegui il piano (chiedi per ogni azione)",
    approveAuto: "Sì, esegui il piano (Auto: approva da solo nel progetto)",
    keep: "No, resta in Plan e rivedi",
    title: "Piano proposto:",
    feedback: "Cosa va cambiato nel piano?",
    approved: "Piano approvato dalla persona. Esci dalla fase di studio: ora puoi modificare file e lanciare comandi. Esegui il piano e verifica il risultato.",
    revise: "La persona non ha approvato il piano e resti in modalità Plan (sola lettura). {why}Rivedi il piano e richiama exit_plan.",
    why: "Richiesta: «{text}». ",
    notPlan: "Non sei in modalità Plan: non c'è nulla da approvare, procedi normalmente.",
    noUi: "Qui non c'è un terminale per far approvare il piano. Scrivi il piano nella risposta e fermati: la persona lo approverà e ti dirà di procedere.",
    entered: "Modalità Plan: studio in sola lettura; alla fine ti mostro il piano da approvare.",
    already: "Sei già in modalità Plan.",
    cmd: "Entra in modalità Plan: il modello studia in sola lettura e propone un piano da approvare",
    instructions:
      "You are in PLAN mode: the person asked you to investigate and propose a plan before anything changes. Read, search and run read-only commands to understand the task; do not edit files or run commands that change anything. When the plan is ready call the exit_plan tool with it (markdown: the goal, numbered steps, the files you will touch, how you will verify). Do not start the work until the person approves the plan.",
  },
  en: {
    desc: "Enter Plan mode (read-only) and prepare a plan for approval",
    approve: "Yes, carry out the plan (ask before each action)",
    approveAuto: "Yes, carry out the plan (Auto: approves inside the project by itself)",
    keep: "No, stay in Plan and revise",
    title: "Proposed plan:",
    feedback: "What should change in the plan?",
    approved: "The person approved the plan. You are out of the study phase: you can now edit files and run commands. Carry the plan out and verify the result.",
    revise: "The person did not approve the plan and you stay in Plan mode (read-only). {why}Revise the plan and call exit_plan again.",
    why: "Request: «{text}». ",
    notPlan: "You are not in Plan mode: there is nothing to approve, carry on normally.",
    noUi: "There is no terminal here to approve the plan. Write the plan in your reply and stop: the person will approve it and tell you to go ahead.",
    entered: "Plan mode: read-only study; at the end I will show you the plan to approve.",
    already: "Already in Plan mode.",
    cmd: "Enter Plan mode: the model studies read-only and proposes a plan for approval",
    instructions:
      "You are in PLAN mode: the person asked you to investigate and propose a plan before anything changes. Read, search and run read-only commands to understand the task; do not edit files or run commands that change anything. When the plan is ready call the exit_plan tool with it (markdown: the goal, numbered steps, the files you will touch, how you will verify). Do not start the work until the person approves the plan.",
  },
} as const;

const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

export interface PlanOptions {
  lang: Lang;
  mode: () => PermissionMode;
  /** Change the mode; `confirmed` skips the extra «are you sure» (the plan prompt already was the consent). */
  setMode: (next: PermissionMode, ctx: ExtensionContext, o?: { confirmed?: boolean }) => Promise<boolean>;
}

export function installPlan(pi: ExtensionAPI, o: PlanOptions): void {
  const s = S[o.lang];
  pi.registerTool({
    name: EXIT_PLAN_TOOL,
    label: "Plan",
    description:
      "Use ONLY in Plan mode, when the investigation is done: shows the person your plan and asks for approval. On approval you can edit files and run commands; otherwise you stay read-only and revise. Argument: the plan in markdown (goal, numbered steps, files, how you will verify).",
    promptSnippet: `${EXIT_PLAN_TOOL}: present the plan for approval (Plan mode only)`,
    parameters: { type: "object", properties: { plan: { type: "string", description: "The plan, in markdown" } }, required: ["plan"], additionalProperties: false },
    executionMode: "sequential",
    async execute(_id: string, params: unknown, _signal: unknown, _onUpdate: unknown, ctx: ExtensionContext) {
      const text = (m: string) => ({ content: [{ type: "text" as const, text: m }], details: {} });
      if (o.mode() !== "plan") return text(s.notPlan);
      if (!ctx.hasUI || ctx.mode !== "tui") return text(s.noUi);
      const plan = String((params as { plan?: unknown } | null)?.plan ?? "").trim();
      const choice = await ctx.ui.select(`${s.title}\n\n${plan.slice(0, 6000)}`, [s.approve, s.approveAuto, s.keep], { signal: ctx.signal });
      if (choice === s.approve || choice === s.approveAuto) {
        if (await o.setMode(choice === s.approveAuto ? "auto" : "ask", ctx, { confirmed: true })) return text(s.approved);
        return text(fill(s.revise, { why: "" }));
      }
      let why = "";
      try {
        const fb = (await ctx.ui.input(s.feedback))?.trim();
        if (fb) why = fill(s.why, { text: fb.slice(0, 1000) });
      } catch {
        // no answer: just revise
      }
      return text(fill(s.revise, { why }));
    },
  } as never);

  pi.on("before_agent_start", (e: { systemPrompt: string }) => (o.mode() === "plan" ? { systemPrompt: `${e.systemPrompt}\n\n${s.instructions}` } : undefined));

  pi.registerCommand("plan", {
    description: s.cmd,
    handler: async (_args, ctx) => {
      if (o.mode() === "plan") {
        ctx.ui.notify(s.already, "info");
        return;
      }
      if (await o.setMode("plan", ctx)) ctx.ui.notify(s.entered, "info");
    },
  });
}
