// SPDX-License-Identifier: AGPL-3.0-only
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
import { EXIT_PLAN_TOOL } from "./plan.ts";
import type { ActivityBus } from "./ui.ts";
import type { Lang } from "./i18n.ts";
import { LocalPolicy } from "./winpath.ts";
import { readonlyCommand } from "./readonly.ts";
import { showControls } from "./sanitize.ts";
import type { ClassicParams } from "./classic.ts";
import { PERMISSION_MODES, REMOTE_TURN_TOOLS, applyMode, type Decision, type PermissionMode, type PolicyConfig } from "./policy.ts";
import { Permissions, defaultHome, suggestRule } from "./permissions.ts";
import { BG_OUTPUT_TOOL, BG_STOP_TOOL, policyTool } from "./background.ts";
import type { QuestionInfo, RemoteQuestion } from "./remote/questions.ts";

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
    always: "Sì, sempre in questo progetto: {rule}",
    no: "No",
    ruleDenied: "Bloccato da una tua regola: {rule}",
    permUsage: "uso: /permissions [allow|deny REGOLA [--user]] | rm REGOLA   (es. Bash(npm test:*), Edit(/tmp/x/**))",
    permNone: "Nessuna regola salvata. Rispondi «Sì, sempre» a una richiesta, oppure /permissions allow \"Bash(npm test:*)\".",
    permSaved: "Salvata: {list} {rule} ({where})",
    permExists: "C'è già: {rule}",
    permBad: "Regola non valida: {rule} (un prefisso non può contenere ; & | $ ` ( ) < >)",
    permRemoved: "Tolta: {rule}",
    permMissing: "Nessuna regola così: {rule}",
    permDesc: "Permessi salvati: elenco, allow/deny, rm",
    whereProject: "questo progetto",
    whereUser: "tutti i progetti",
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
    always: "Yes, always in this project: {rule}",
    no: "No",
    ruleDenied: "Blocked by a rule of yours: {rule}",
    permUsage: "usage: /permissions [allow|deny RULE [--user]] | rm RULE   (e.g. Bash(npm test:*), Edit(/tmp/x/**))",
    permNone: "No saved rules. Answer «Yes, always» to a prompt, or /permissions allow \"Bash(npm test:*)\".",
    permSaved: "Saved: {list} {rule} ({where})",
    permExists: "Already there: {rule}",
    permBad: "Invalid rule: {rule} (a prefix cannot contain ; & | $ ` ( ) < >)",
    permRemoved: "Removed: {rule}",
    permMissing: "No such rule: {rule}",
    permDesc: "Saved permissions: list, allow/deny, rm",
    whereProject: "this project",
    whereUser: "every project",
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
  // the model chose these bytes: an escape sequence in them could repaint the prompt (hide what would run), so every control,
  // escape and bidi character is shown as text (`\x1b`), never sent to the terminal
  const clip = (s: string, n = 240) => showControls(!full && s.length > n ? `${s.slice(0, n - 1)}…` : s);
  if (tool === "bash") return clip(String(input.command ?? "").replace(/\s+/g, " ").trim());
  const p = input.path ?? input.file_path;
  if (typeof p === "string" && p) return `${showControls(tool)} ${clip(p)}`;
  return `${showControls(tool)} ${clip(JSON.stringify(input ?? {}), 160)}`;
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

/** What the phone's card says it is: a command, a write, an edit, the web or another tool. */
function questionKind(tool: string): QuestionInfo["kind"] {
  if (tool === "bash") return "command";
  if (tool === "write") return "write";
  if (tool === "edit") return "edit";
  if (tool.startsWith("web")) return "web";
  return "tool";
}

/** The tools a signed phone approval can let through in a remote turn. */
const REMOTE_APPROVABLE: readonly string[] = ["bash", "write", "edit"];

export interface ApprovalOptions {
  lang: Lang;
  policy: PolicyConfig;
  /** Starting mode: `--access`, default ask. */
  mode?: PermissionMode;
  bus?: ActivityBus;
  /** The session already holds private data before any tool ran (the Brain's recall in the prompt). */
  startsPrivate?: () => boolean;
  /** SPEC §856: the person's values of what `ask` does without asking (the server's, read at start; the defaults until they arrive). */
  classic?: () => ClassicParams;
  /**
   * SPEC §580: true while a turn that a message from the WEB started is running. Then the terminal's mode is ignored
   * (Auto and Bypass included), the «yes for this session» list is ignored, nobody is asked, and anything the policy
   * does not allow outright is blocked: that turn can only read.
   */
  remoteTurn?: () => boolean;
  /**
   * Phase 2 of remote control (SPEC §677), set only when `ERI_REMOTE_APPROVALS=1` AND a phone key is pinned: asks the
   * phone about ONE call of a remote turn (bash, write, edit) and resolves true only for a valid signed approval of
   * exactly that call. Unset = a remote turn is read-only, as in phase 1.
   */
  remoteApprove?: (tool: string, input: Record<string, unknown>, summary: string, reason: string, signal?: AbortSignal) => Promise<boolean>;
  /**
   * SPEC §771: while this machine is driven from the phone/web, every question the terminal would ask is also posted
   * to the person's server (`null` = remote control is off, ask only here). The FIRST answer wins: the terminal's dialog
   * closes when the phone answers, the card on the phone closes when the terminal does. `remoteStarted` tells a turn
   * that a phone message started (nobody may be at the keyboard): there, 45 s without an answer is a No. A turn typed at
   * the keyboard keeps its dialog open as always; only the phone's card expires.
   */
  remoteAsk?: (info: QuestionInfo) => RemoteQuestion | null;
  remoteStarted?: () => boolean;
  /** The `task` tool (sub-agents): null = allowed (a child never gets more than this session has), else why it is blocked. */
  taskGate?: (input: Record<string, unknown>, cwd: string) => string | null;
  /** Called after the mode changed (Plan <-> the others picks the model of the role, roles.ts). */
  onMode?: (next: PermissionMode, ctx: ExtensionContext) => void;
  /** Where `permissions.json` lives (the agent directory): persistent allow/deny rules and «Yes, always». Unset = none. */
  permissionsDir?: string;
  home?: string;
  /** The environment the Windows layer expands `%USERPROFILE%`, `$env:…` and `~` from (default: the process's). */
  env?: NodeJS.ProcessEnv;
}

export function installApprovals(pi: ExtensionAPI, o: ApprovalOptions) {
  const s = LOCAL[o.lang];
  const labels = PERM_STRINGS[o.lang];
  let policy: LocalPolicy | null = null;
  let mode: PermissionMode = o.mode ?? "ask";
  let privateRead = false;
  const remembered = new Set<string>();
  let perms: Permissions | null = null;
  const permsFor = (cwd: string): Permissions | null => {
    if (!o.permissionsDir) return null;
    const workspace = o.policy.workspace || cwd;
    if (!perms) perms = new Permissions(o.permissionsDir, { workspace, home: o.home ?? defaultHome(process.env) });
    return perms;
  };

  const showMode = (ctx: ExtensionContext) => {
    if (ctx.mode === "tui") ctx.ui.setStatus("eri.access", `${labels[mode]}`);
  };

  const setMode = async (next: PermissionMode, ctx: ExtensionContext, opts?: { confirmed?: boolean }): Promise<boolean> => {
    if (next === mode) return true;
    if ((next === "auto" || next === "bypass") && ctx.hasUI && !opts?.confirmed) {
      const ok = await ctx.ui.confirm(labels[next], next === "auto" ? labels.confirm_auto : s.confirm_bypass);
      if (!ok) return false;
    }
    const was = mode;
    mode = next;
    showMode(ctx);
    if ((was === "plan") !== (next === "plan")) o.onMode?.(next, ctx);
    ctx.ui.notify(fill(labels.switched, { mode: labels[mode] }), "info");
    return true;
  };

  pi.on("session_start", (_e, ctx) => {
    // a new, resumed or forked session starts without the previous one's yeses
    remembered.clear();
    policy = new LocalPolicy({ ...o.policy, workspace: o.policy.workspace || ctx.cwd }, { home: o.home, env: o.env });
    perms = null;
    showMode(ctx);
  });

  pi.on("tool_call", async (event, ctx) => {
    // the plan prompt is the person's own approval (plan.ts); outside Plan mode or with no terminal the tool refuses by itself
    if (event.toolName === EXIT_PLAN_TOOL && o.remoteTurn?.() !== true) return undefined;
    policy ??= new LocalPolicy({ ...o.policy, workspace: o.policy.workspace || ctx.cwd }, { home: o.home, env: o.env });
    const input = (event.input ?? {}) as Record<string, unknown>;
    const remote = o.remoteTurn?.() === true;
    if (remote && !REMOTE_TURN_TOOLS.includes(event.toolName) && !(o.remoteApprove && REMOTE_APPROVABLE.includes(event.toolName))) {
      return { block: true, reason: fill(s.blocked, { reason: `${event.toolName}: not available in a remote turn (read-only)` }) };
    }
    // reading the answer of a background sub-agent the session itself started (subagent-jobs.ts): nothing to ask
    if (event.toolName === "task_result") return undefined;
    if (event.toolName === "task" && o.taskGate) {
      const why = o.taskGate(input, ctx.cwd);
      return why ? { block: true, reason: fill(s.blocked, { reason: why }) } : undefined;
    }
    // a background command is a `bash` command for every permission layer (rules, policy, Plan mode, approval text)
    const tool = policyTool(event.toolName);
    const rules = permsFor(ctx.cwd);
    const deniedBy = rules?.denied(tool, input);
    if (deniedBy) return { block: true, reason: fill(s.ruleDenied, { rule: deniedBy }) };
    // reading or ending a background command the session itself started: nothing to ask (a web turn never gets here)
    if (tool === BG_OUTPUT_TOOL || tool === BG_STOP_TOOL) return undefined;
    let base = policy.decide(tool, input, privateRead || !!o.startsPrivate?.());
    // a saved «always» turns an ordinary ask into a yes; never the dangerous list or the exfiltration guard (noAuto), never a web turn
    if (!remote && rules && base.action === "ask" && !base.noAuto && rules.allowed(tool, input)) base = { action: "allow", reason: "", scope: base.scope };
    if (remote && o.remoteApprove) {
      // the deny list holds; a read passes when the policy lets it; everything else needs the phone's signed yes for exactly this call
      if (base.action === "deny") return { block: true, reason: fill(s.blocked, { reason: base.reason }) };
      const reads = REMOTE_TURN_TOOLS.includes(event.toolName) || (event.toolName === "bash" && !base.noAuto && readonlyCommand(String(input.command ?? "")));
      if (base.action === "allow" && reads) {
        if (policy.readsPrivate(event.toolName, input)) privateRead = true;
        return undefined;
      }
      const yes = await o.remoteApprove(event.toolName, input, callSummary(event.toolName, input, true), base.reason || event.toolName, ctx.signal);
      if (!yes) return { block: true, reason: fill(s.blocked, { reason: `${base.reason || event.toolName} (remote turn: not approved from the phone)` }) };
      if (policy.readsPrivate(event.toolName, input)) privateRead = true;
      return undefined;
    }
    const d: Decision = applyMode(base, remote ? "plan" : mode, tool, input, remote ? undefined : o.classic?.());
    const mark = () => {
      if (policy!.readsPrivate(tool, input)) privateRead = true;
    };
    if (d.action === "allow") {
      mark();
      return undefined;
    }
    if (d.action === "deny") return { block: true, reason: fill(s.blocked, { reason: d.reason }) };
    // a remote turn never asks and never reuses a «yes»: ask becomes deny (approvals from the web are a later phase)
    if (remote) return { block: true, reason: fill(s.blocked, { reason: `${d.reason} (remote turn: read-only)` }) };
    const key = approvalKey(d.reason, tool, input);
    if (remembered.has(key)) {
      mark();
      return undefined;
    }
    // an editor driving eri over ACP (`--mode rpc`) can answer the question in its own dialog
    if (!ctx.hasUI || (ctx.mode !== "tui" && ctx.mode !== "rpc")) {
      // say which mode would let it run: Auto covers the project only; a call no mode approves gets no hint
      const hint = d.noAuto ? "" : d.scope === "workspace" ? "auto" : "bypass";
      const text = fill(s.headless, { reason: d.reason, mode: hint });
      return { block: true, reason: hint ? text : text.replace(/, o con --access $|, or with --access $/, "") };
    }
    o.bus?.emit({ type: "approval", waiting: true });
    let choice: string | undefined;
    const suggestion = rules ? suggestRule(tool, input, d, { workspace: o.policy.workspace || ctx.cwd, home: o.home ?? defaultHome(process.env) }) : null;
    const alwaysLabel = suggestion ? fill(s.always, { rule: suggestion }) : null;
    const options = [s.yes, s.session, ...(alwaysLabel ? [alwaysLabel] : []), s.no];
    const question = `⚠ ${s.asks}: ${callSummary(tool, input, true)}\n  ${s.rule}: ${d.reason} · ${s.scope[d.scope]}`;
    const ask = o.remoteAsk?.({ kind: questionKind(tool), command: callSummary(tool, input, true), cwd: ctx.cwd }) ?? null;
    try {
      if (!ask) {
        choice = await ctx.ui.select(question, options, { signal: ctx.signal });
      } else {
        // the terminal's dialog and the phone's card, first answer wins
        const own = new AbortController();
        const sig = ctx.signal ? AbortSignal.any([ctx.signal, own.signal]) : own.signal;
        const here = ctx.ui.select(question, options, { signal: sig }).then(
          (c) => ({ from: "here" as const, c }),
          () => ({ from: "here" as const, c: undefined }),
        );
        const there = ask.result.then((a) => ({ from: "phone" as const, a }));
        let first = await Promise.race([here, there]);
        // the phone never took the question, or its card ran out while somebody is typing at the keyboard: keep the dialog
        // (a turn the phone started has nobody at the keyboard: there «none» and an expired card are a No, never a wait)
        while (first.from === "phone" && (first.a.decision === "none" || first.a.decision === "expired") && o.remoteStarted?.() !== true) {
          first = await here;
        }
        if (first.from === "here") {
          choice = first.c;
          ask.close(choice === s.yes || choice === s.session || (alwaysLabel !== null && choice === alwaysLabel) ? "allow" : "deny");
        } else {
          own.abort(); // closes the dialog at the terminal
          const a = first.a;
          if (a.decision === "allow") choice = a.remember ? s.session : s.yes;
          else choice = undefined; // deny, expired or refused by the server in a remote-started turn, or the turn was cancelled: a No
        }
      }
    } catch {
      choice = undefined;
    } finally {
      o.bus?.emit({ type: "approval", waiting: false });
    }
    if (choice === s.session) remembered.add(key);
    if (alwaysLabel && choice === alwaysLabel && suggestion) {
      try {
        rules!.add("allow", suggestion, "project");
      } catch (e) {
        ctx.ui.notify(String((e as Error).message ?? e), "warning");
      }
      remembered.add(key);
    }
    if (choice === s.yes || choice === s.session || (alwaysLabel !== null && choice === alwaysLabel)) {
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

  pi.registerCommand("permissions", {
    description: s.permDesc,
    getArgumentCompletions: (prefix: string) => ["allow", "deny", "rm"].filter((m) => m.startsWith(prefix)).map((m) => ({ value: m, label: m })),
    handler: async (args, ctx) => {
      const rules = permsFor(ctx.cwd);
      if (!rules) return;
      const words = args.trim();
      if (!words) {
        const all = rules.list();
        if (!all.length) {
          ctx.ui.notify(s.permNone, "info");
          return;
        }
        const origin = { user: s.whereUser, project: s.whereProject, repo: ".eri/permissions.json" };
        ctx.ui.notify(all.map((e) => `${e.list === "allow" ? "+" : "-"} ${e.rule}  (${origin[e.origin]})`).join("\n"), "info");
        return;
      }
      const m = /^(allow|deny|rm)\s+(.+?)(\s+--user)?$/s.exec(words);
      if (!m) {
        ctx.ui.notify(s.permUsage, "warning");
        return;
      }
      const rule = m[2].trim().replace(/^(["'])(.*)\1$/s, "$2");
      if (m[1] === "rm") {
        ctx.ui.notify(fill(rules.remove(rule) ? s.permRemoved : s.permMissing, { rule }), "info");
        return;
      }
      const where = m[3] ? "user" : "project";
      const r = rules.add(m[1] as "allow" | "deny", rule, where);
      const text = r === "added" ? s.permSaved : r === "exists" ? s.permExists : s.permBad;
      ctx.ui.notify(fill(text, { rule, list: m[1], where: where === "user" ? s.whereUser : s.whereProject }), r === "invalid" ? "warning" : "info");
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

  return { mode: () => mode, setMode, isPrivate: () => privateRead };
}
