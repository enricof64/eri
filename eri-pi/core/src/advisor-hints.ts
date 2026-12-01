// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Advisor SUGGESTIONS, never calls (SPEC §791). The paid advisor is off by default and only the person turns it on
 * (`/advisor on`, per session). This module watches for the moments where a second opinion is worth its price and says so,
 * once per kind, at most MAX_HINTS per session, in one line:
 *
 *   failures  the same tool failed twice in a row with the same error
 *   loop      the loop guard noted or stopped a repeated call
 *   plan      a plan with more than PLAN_STEPS numbered steps is about to be approved
 *   risky     a force-push, a merge, a hard reset or a deploy command is about to run
 *
 * Hard rule, tested: nothing here can reach a model. The module only calls `ctx.ui.notify`; it has no handle on the
 * advisor, the provider or the network. It stays silent when the advisor is not available (no extension, no model), when
 * it is already on (the model has the tool), and with `ERI_NO_ADVISOR_HINTS=1`. `/hints off|on` mutes it for the session.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { readAdvisorFile } from "./advisor.ts";
import type { Lang } from "./i18n.ts";
import { registerModule } from "./registry.ts";

export const MAX_HINTS = 3;
export const PLAN_STEPS = 5;

export type HintKind = "failures" | "loop" | "plan" | "risky";

const T = {
  it: {
    failures: "Suggerimento: lo stesso errore due volte di fila. Un secondo parere dal consulente può sbloccarlo: /advisor on (a pagamento, lo decidi tu; non parte da solo).",
    loop: "Suggerimento: una chiamata ripetuta senza progressi. Valuta il consulente: /advisor on (a pagamento, non parte da solo).",
    plan: "Suggerimento: è un piano lungo. Prima di approvarlo puoi chiedere un secondo parere: /advisor on (a pagamento, non parte da solo).",
    risky: "Suggerimento: un'azione difficile da annullare. Un secondo parere prima di procedere: /advisor on (a pagamento, non parte da solo).",
    off: "Suggerimenti del consulente spenti per questa sessione.",
    on: "Suggerimenti del consulente accesi.",
    desc: "Suggerimenti sul consulente: /hints off|on",
  },
  en: {
    failures: "Suggestion: the same error twice in a row. A second opinion from the advisor may unblock it: /advisor on (paid, your call; it never starts by itself).",
    loop: "Suggestion: a repeated call with no progress. Consider the advisor: /advisor on (paid, it never starts by itself).",
    plan: "Suggestion: this is a long plan. You can ask for a second opinion before approving it: /advisor on (paid, it never starts by itself).",
    risky: "Suggestion: an action that is hard to undo. A second opinion before going ahead: /advisor on (paid, it never starts by itself).",
    off: "Advisor suggestions are off for this session.",
    on: "Advisor suggestions are on.",
    desc: "Advisor suggestions: /hints off|on",
  },
} as const;

const RISKY = /\bgit\b[^;&|\n]*\bpush\b[^;&|\n]*(?:--force\b|--force-with-lease\b|\s-f\b)|\bgh\s+pr\s+merge\b|\bgit\s+reset\s+--hard\b|\b(?:kubectl|terraform|helm)\s+(?:apply|destroy|upgrade)\b|\bdeploy(?:ment)?\b[^|\n]*\b(?:prod|production)\b|\bnpm\s+publish\b/i;

export const isRiskyCommand = (cmd: string): boolean => RISKY.test(cmd);
export const planSteps = (plan: string): number => (plan.match(/^\s*(?:\d+[.)]|[-*]\s+\[[ x]\])\s+\S/gm) ?? []).length;

/** What failed, reduced to a signature: the tool and the first line of the error without numbers (paths, pids, times). */
export function failureSignature(tool: string, text: string): string {
  const line = text.split("\n").find((l) => l.trim()) ?? "";
  return `${tool}\0${line.replace(/\d+/g, "#").replace(/\s+/g, " ").trim().slice(0, 160)}`;
}

export class Hints {
  private shown = new Set<HintKind>();
  private count = 0;
  private lastFailure = "";
  muted = false;

  /** The kind to show now, or null (already shown, over the cap, muted). Marks it shown. */
  take(kind: HintKind): HintKind | null {
    if (this.muted || this.count >= MAX_HINTS || this.shown.has(kind)) return null;
    this.shown.add(kind);
    this.count++;
    return kind;
  }

  /** A tool result: `failures` on the second identical failure in a row, and the streak ends on a success. */
  result(tool: string, isError: boolean, text: string): HintKind | null {
    if (!isError) {
      this.lastFailure = "";
      return null;
    }
    const sig = failureSignature(tool, text);
    const again = sig === this.lastFailure;
    this.lastFailure = sig;
    return again ? this.take("failures") : null;
  }

  reset(): void {
    this.shown.clear();
    this.count = 0;
    this.lastFailure = "";
  }
}

export function installAdvisorHints(pi: ExtensionAPI, o: { lang: Lang; agentDir: string; available: boolean; env?: NodeJS.ProcessEnv }): void {
  const env = o.env ?? process.env;
  if (!o.available || env.ERI_NO_ADVISOR_HINTS === "1" || env.ERI_NO_ADVISOR === "1") return;
  const s = T[o.lang];
  const hints = new Hints();
  const say = (kind: HintKind | null, ctx: ExtensionContext) => {
    // already on: the model has the tool and the person chose it; nothing to suggest
    if (!kind || ctx.mode !== "tui" || readAdvisorFile(o.agentDir)?.enabled === true) return;
    ctx.ui.notify(s[kind], "info");
  };
  pi.on("session_start", () => hints.reset());
  pi.on("tool_result", (e, ctx) => {
    const text = (e.content ?? []).map((c) => (c.type === "text" ? c.text : "")).join("");
    say(hints.result(String((e as { toolName?: string }).toolName ?? ""), e.isError === true, text), ctx);
    return undefined;
  });
  let lastCtx: ExtensionContext | undefined;
  pi.on("tool_call", (e, ctx) => {
    lastCtx = ctx;
    const input = (e.input ?? {}) as Record<string, unknown>;
    if (e.toolName === "bash" && isRiskyCommand(String(input.command ?? ""))) say(hints.take("risky"), ctx);
    if (e.toolName === "exit_plan" && planSteps(String(input.plan ?? "")) > PLAN_STEPS) say(hints.take("plan"), ctx);
    return undefined;
  });
  pi.events?.on("eri:loopguard", () => {
    if (lastCtx) say(hints.take("loop"), lastCtx);
  });
  pi.registerCommand("hints", {
    description: s.desc,
    handler: async (args, ctx) => {
      const a = args.trim();
      if (a === "off" || a === "on") {
        hints.muted = a === "off";
        ctx.ui.notify(a === "off" ? s.off : s.on, "info");
      }
    },
  });
}

registerModule({
  name: "advisor-hints",
  phase: "session",
  order: 10,
  install: ({ pi, o, lang, env, agentDir }) => installAdvisorHints(pi, { lang, agentDir, available: !!o.advisor?.extension, env }),
});
