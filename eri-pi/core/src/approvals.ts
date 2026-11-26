/**
 * Approvals in the terminal (plan §4, §7.3; ADR 0005: capability, not
 * autonomy). Pi alone never asks anything; `eri` asks before every call the
 * shared policy (policy.ts, the runner's matrix) does not allow, with the
 * permission mode of ERI Code: Ask (default), Auto, Plan, Bypass.
 *
 *   ⚠ ERI chiede: git push origin main
 *     regola: git push · esterno
 *   ❯ Sì   Sì per la sessione   No
 *
 * Esc is a no. «Yes for the session» remembers the rule and the exact call
 * (every argument, see approvalKey), until the session changes.
 * Without a terminal (print/JSON mode) nothing can be asked: the call is
 * refused, unless the person started with `--access auto|bypass`.
 * Auto and Bypass are entered only after a confirmation (decision 6);
 * Shift+Tab cycles Ask → Plan → Auto, `/access` sets any mode.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { ActivityBus } from "./ui.ts";
import type { Lang } from "./i18n.ts";
import { PERMISSION_MODES, Policy, REMOTE_TURN_TOOLS, applyMode, type Decision, type PermissionMode, type PolicyConfig } from "./policy.ts";

/** The web's labels and confirmations (`tab.chat.code.perm.*`; a test compares). */
export const PERM_STRINGS: Record<Lang, Record<string, string>> = {
  it: {
    ask: "Chiedi",
    auto: "Auto",
    plan: "Plan",
    bypass: "Bypass",
    confirm_auto: "Passare ad Auto? L'agente approverà da solo le azioni nello spazio di lavoro.",
    switched: "Modalità: {mode}",
  },
  en: {
    ask: "Ask",
    auto: "Auto",
    plan: "Plan",
    bypass: "Bypass",
    confirm_auto: "Switch to Auto? The agent will approve actions inside the workspace by itself.",
    switched: "Mode: {mode}",
  },
};

const LOCAL = {
  it: {
    asks: "ERI chiede",
    rule: "regola",
    scope: { workspace: "progetto", external: "esterno", destructive: "distruttivo" },
    yes: "Sì",
    session: "Sì per la sessione",
    no: "No",
    denied: "Non approvato dalla persona",
    headless: "Serve un'approvazione ({reason}) e non c'è un terminale: rilancia senza -p, o con --access {mode}",
    blocked: "Bloccato dalla policy: {reason}",
    confirm_bypass: "Passare a Bypass? eri non ti chiederà nulla su questo computer (tranne la lista dei comandi pericolosi).",
    accessDesc: "Permessi dell'agente: ask | auto | plan | bypass",
    unknown: "Modalità sconosciuta: {mode} (ask, auto, plan, bypass)",
    current: "Permessi: {mode}",
  },
  en: {
    asks: "ERI asks",
    rule: "rule",
    scope: { workspace: "project", external: "external", destructive: "destructive" },
    yes: "Yes",
    session: "Yes for this session",
    no: "No",
    denied: "Not approved by the person",
    headless: "Needs an approval ({reason}) and there is no terminal: run without -p, or with --access {mode}",
    blocked: "Blocked by the policy: {reason}",
    confirm_bypass: "Switch to Bypass? eri will not ask you anything on this computer (except the dangerous-command list).",
    accessDesc: "Agent permissions: ask | auto | plan | bypass",
    unknown: "Unknown mode: {mode} (ask, auto, plan, bypass)",
    current: "Permissions: {mode}",
  },
} as const;

const fill = (s: string, p: Record<string, string>) => s.replace(/\{(\w+)\}/g, (_, k: string) => p[k] ?? "");

/** One line saying what the call does: the command, the path, or the tool and its arguments. */
export function callSummary(tool: string, input: Record<string, unknown>, full = false): string {
  const clip = (s: string, n = 240) => (!full && s.length > n ? `${s.slice(0, n - 1)}…` : s);
  if (tool === "bash") return clip(String(input.command ?? "").replace(/\s+/g, " ").trim());
  const p = input.path ?? input.file_path;
  if (typeof p === "string" && p) return `${tool} ${clip(p)}`;
  return `${tool} ${clip(JSON.stringify(input ?? {}), 160)}`;
}

/** JSON with sorted keys: the same arguments always give the same text. */
function stableJson(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(stableJson).join(",")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stableJson(o[k])}`)
      .join(",")}}`;
  }
  return JSON.stringify(v) ?? "null";
}

/**
 * What «yes for this session» remembers: the rule, the tool and ALL its
 * arguments, verbatim — never the one-line summary, which is clipped and
 * collapses whitespace, nor only the path of a write.
 */
export function approvalKey(reason: string, tool: string, input: Record<string, unknown>): string {
  return `${reason}\0${tool}\0${stableJson(input)}`;
}

export interface ApprovalOptions {
  lang: Lang;
  policy: PolicyConfig;
  /** Starting mode: `--access`, default ask. */
  mode?: PermissionMode;
  bus?: ActivityBus;
  /** The session already holds private data before any tool ran (the Brain's recall in the prompt). */
  startsPrivate?: () => boolean;
  /**
   * SPEC §580: true while a turn that a message from the WEB started is running. Then the terminal's mode is ignored
   * (Auto and Bypass included), the «yes for this session» list is ignored, nobody is asked, and anything the policy
   * does not allow outright is blocked: that turn can only read.
   */
  remoteTurn?: () => boolean;
}

export function installApprovals(pi: ExtensionAPI, o: ApprovalOptions) {
  const s = LOCAL[o.lang];
  const labels = PERM_STRINGS[o.lang];
  let policy: Policy | null = null;
  let mode: PermissionMode = o.mode ?? "ask";
  let privateRead = false;
  const remembered = new Set<string>();

  const showMode = (ctx: ExtensionContext) => {
    if (ctx.mode === "tui") ctx.ui.setStatus("eri.access", `${labels[mode]}`);
  };

  const setMode = async (next: PermissionMode, ctx: ExtensionContext): Promise<boolean> => {
    if (next === mode) return true;
    if ((next === "auto" || next === "bypass") && ctx.hasUI) {
      const ok = await ctx.ui.confirm(labels[next], next === "auto" ? labels.confirm_auto : s.confirm_bypass);
      if (!ok) return false;
    }
    mode = next;
    showMode(ctx);
    ctx.ui.notify(fill(labels.switched, { mode: labels[mode] }), "info");
    return true;
  };

  pi.on("session_start", (_e, ctx) => {
    // a new, resumed or forked session starts without the previous one's yeses
    remembered.clear();
    policy = new Policy({ ...o.policy, workspace: o.policy.workspace || ctx.cwd });
    showMode(ctx);
  });

  pi.on("tool_call", async (event, ctx) => {
    policy ??= new Policy({ ...o.policy, workspace: o.policy.workspace || ctx.cwd });
    const input = (event.input ?? {}) as Record<string, unknown>;
    const remote = o.remoteTurn?.() === true;
    if (remote && !REMOTE_TURN_TOOLS.includes(event.toolName)) {
      return { block: true, reason: fill(s.blocked, { reason: `${event.toolName}: not available in a remote turn (read-only)` }) };
    }
    const d: Decision = applyMode(policy.decide(event.toolName, input, privateRead || !!o.startsPrivate?.()), remote ? "plan" : mode, event.toolName);
    const mark = () => {
      if (policy!.readsPrivate(event.toolName, input)) privateRead = true;
    };
    if (d.action === "allow") {
      mark();
      return undefined;
    }
    if (d.action === "deny") return { block: true, reason: fill(s.blocked, { reason: d.reason }) };
    // a remote turn never asks and never reuses a «yes»: ask becomes deny (approvals from the web are a later phase)
    if (remote) return { block: true, reason: fill(s.blocked, { reason: `${d.reason} (remote turn: read-only)` }) };
    const key = approvalKey(d.reason, event.toolName, input);
    if (remembered.has(key)) {
      mark();
      return undefined;
    }
    if (!ctx.hasUI || ctx.mode !== "tui") {
      // say which mode would let it run: Auto covers the project only; a call no mode approves gets no hint
      const hint = d.noAuto ? "" : d.scope === "workspace" ? "auto" : "bypass";
      const text = fill(s.headless, { reason: d.reason, mode: hint });
      return { block: true, reason: hint ? text : text.replace(/, o con --access $|, or with --access $/, "") };
    }
    o.bus?.emit({ type: "approval", waiting: true });
    let choice: string | undefined;
    try {
      choice = await ctx.ui.select(
        `⚠ ${s.asks}: ${callSummary(event.toolName, input, true)}\n  ${s.rule}: ${d.reason} · ${s.scope[d.scope]}`,
        [s.yes, s.session, s.no],
        { signal: ctx.signal },
      );
    } catch {
      choice = undefined;
    } finally {
      o.bus?.emit({ type: "approval", waiting: false });
    }
    if (choice === s.session) remembered.add(key);
    if (choice === s.yes || choice === s.session) {
      mark();
      return undefined;
    }
    return { block: true, reason: s.denied };
  });

  pi.registerCommand("access", {
    description: s.accessDesc,
    getArgumentCompletions: (prefix: string) =>
      PERMISSION_MODES.filter((m) => m.startsWith(prefix)).map((m) => ({ value: m, label: `${m} — ${labels[m]}` })),
    handler: async (args, ctx) => {
      const want = args.trim().toLowerCase();
      if (!want) {
        ctx.ui.notify(fill(s.current, { mode: labels[mode] }), "info");
        return;
      }
      if (!(PERMISSION_MODES as string[]).includes(want)) {
        ctx.ui.notify(fill(s.unknown, { mode: want }), "warning");
        return;
      }
      await setMode(want as PermissionMode, ctx);
    },
  });

  pi.registerShortcut("shift+tab", {
    description: s.accessDesc,
    handler: async (ctx) => {
      const cycle: PermissionMode[] = ["ask", "plan", "auto"];
      const next = cycle[(cycle.indexOf(mode) + 1) % cycle.length];
      if (!(await setMode(next, ctx)) && next === "auto") await setMode("ask", ctx);
    },
  });

  return { mode: () => mode };
}
