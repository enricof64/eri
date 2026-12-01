// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Models by role (SPEC §670): the person's profile names a model for each of three jobs, so planning is not done by the
 * same model that types the code, and the review is a different pair of eyes.
 *
 *   plan     the main session while it is in Plan mode (Shift+Tab, /plan, --access plan)
 *   execute  the main session otherwise (the starting model; back to it when the plan is approved)
 *   review   the `reviewer` sub-agent, and `/review`
 *
 * `planner` sub-agents use `plan`, `reviewer` ones `review`; an agent file's own `model:` wins, and a role with no model
 * configured changes nothing. The model must be one the endpoint offers (same provider as the session's current model);
 * one that is not is reported once and ignored. A model the person picks by hand (`/model`, Ctrl+P) while planning is
 * theirs: leaving Plan mode does not take it back.
 * Nothing about which model is good for which job is decided here: it is all in the profile (`eri profile set-role`).
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Lang } from "./i18n.ts";
import type { PermissionMode } from "./policy.ts";

export const ROLE_NAMES = ["plan", "execute", "review"] as const;
export type RoleName = (typeof ROLE_NAMES)[number];
export type Roles = Partial<Record<RoleName, string>>;

/** Model ids as the registry and LiteLLM write them (same rule as provider.ts). */
const MODEL_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}$/;

export function parseRoles(v: unknown): Roles {
  const out: Roles = {};
  if (!v || typeof v !== "object" || Array.isArray(v)) return out;
  for (const r of ROLE_NAMES) {
    const id = (v as Record<string, unknown>)[r];
    if (typeof id === "string" && MODEL_ID_RE.test(id)) out[r] = id;
  }
  return out;
}

export const isRole = (x: string): x is RoleName => (ROLE_NAMES as readonly string[]).includes(x);

const S = {
  it: {
    planModel: "Piano: modello {model}",
    backModel: "Esecuzione: modello {model}",
    missing: "Modello del ruolo «{role}» non disponibile: {model} (eri profile roles)",
    rolesNone: "Nessun modello per ruolo. Imposta: eri profile set-role plan|execute|review MODELLO",
    rolesCmd: "Modelli per ruolo del profilo: piano, esecuzione, revisione",
    reviewCmd: "Fai rivedere le modifiche in corso da un secondo modello (agente reviewer)",
    review:
      "Review my uncommitted changes. Run `git status` and `git diff` (and read the untracked files that matter), then call the task tool with agent \"reviewer\" and put the diff and the list of files in its brief, since it can only read. Report what it finds, most serious first. Change nothing.",
  },
  en: {
    planModel: "Plan: model {model}",
    backModel: "Execution: model {model}",
    missing: "Model for the «{role}» role is not available: {model} (eri profile roles)",
    rolesNone: "No models by role. Set one: eri profile set-role plan|execute|review MODEL",
    rolesCmd: "The profile's models by role: plan, execute, review",
    reviewCmd: "Have a second model review the current changes (reviewer agent)",
    review:
      "Review my uncommitted changes. Run `git status` and `git diff` (and read the untracked files that matter), then call the task tool with agent \"reviewer\" and put the diff and the list of files in its brief, since it can only read. Report what it finds, most serious first. Change nothing.",
  },
} as const;
const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

export interface RolesOptions {
  lang: Lang;
  roles: Roles;
  mode: () => PermissionMode;
}

export function installRoles(pi: ExtensionAPI, o: RolesOptions): { onMode: (next: PermissionMode, ctx: ExtensionContext) => void } {
  const s = S[o.lang];
  let saved: { provider: string; id: string } | null = null;
  let ours = false;
  const warned = new Set<string>();

  const use = async (role: RoleName, id: string | undefined, ctx: ExtensionContext): Promise<boolean> => {
    const cur = ctx.model;
    if (!id || !cur || cur.id === id) return false;
    const m = ctx.modelRegistry.find(cur.provider, id);
    if (!m) {
      if (!warned.has(id)) {
        warned.add(id);
        ctx.ui.notify(fill(s.missing, { role, model: id }), "warning");
      }
      return false;
    }
    ours = true;
    try {
      return await pi.setModel(m);
    } finally {
      ours = false;
    }
  };

  const toPlan = async (ctx: ExtensionContext) => {
    if (!o.roles.plan || !ctx.model || ctx.model.id === o.roles.plan) return;
    const before = { provider: ctx.model.provider, id: ctx.model.id };
    if (await use("plan", o.roles.plan, ctx)) {
      saved = before;
      ctx.ui.notify(fill(s.planModel, { model: o.roles.plan }), "info");
    }
  };
  const fromPlan = async (ctx: ExtensionContext) => {
    const back = saved;
    saved = null;
    const want = o.roles.execute ?? back?.id;
    // only when the plan model is still the one in use: a model chosen by hand in between is the person's
    if (!want || !back || ctx.model?.id !== o.roles.plan) return;
    if (await use("execute", want, ctx)) ctx.ui.notify(fill(s.backModel, { model: want }), "info");
  };

  pi.on("model_select", (e: { source: string }) => {
    if (!ours && e.source !== "restore") saved = null; // the person took the choice: nothing to give back
  });
  pi.on("session_start", async (_e, ctx) => {
    saved = null;
    if (o.mode() === "plan") await toPlan(ctx);
  });

  pi.registerCommand("roles", {
    description: s.rolesCmd,
    handler: async (_a, ctx) => {
      const lines = ROLE_NAMES.filter((r) => o.roles[r]).map((r) => `${r.padEnd(8)} ${o.roles[r]}`);
      ctx.ui.notify(lines.length ? lines.join("\n") : s.rolesNone, "info");
    },
  });
  pi.registerCommand("review", {
    description: s.reviewCmd,
    handler: async () => {
      pi.sendUserMessage(s.review);
    },
  });

  return {
    onMode: (next, ctx) => {
      const run = next === "plan" ? toPlan(ctx) : fromPlan(ctx);
      void run.catch(() => {});
    },
  };
}
