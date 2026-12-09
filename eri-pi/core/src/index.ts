// SPDX-License-Identifier: AGPL-3.0-only
/**
 * eri-pi core: the ERI layer on top of Pi, the one implementation that the
 * `eri` CLI loads in-process and that the ERI Code runner will load with
 * `pi -e` (ADR 0006):
 *   - the `eri` model provider, registered when the caller passes an endpoint;
 *   - the terminal face (ui.ts): QuERI's header and sweep, the mini-QuERI
 *     working indicator, the activity line — TUI only, a no-op in print,
 *     JSON and RPC modes, so the runner never draws it;
 *   - approvals (approvals.ts) with the runner's policy (policy.ts) and the
 *     permission modes Ask / Auto / Plan / Bypass;
 *   - ERI's slash commands (commands.ts);
 *   - sign-in with the server's identity provider (signin.ts, SPEC §94).
 *
 * Loaded as a Pi package (`pi -e …/eri-pi` or `pi install`), the default
 * export adds the header only: credentials come from the caller, never from
 * this package's own lookup.
 *
 * `!<command>` (SPEC §27.10) is deliberately NOT handled here. Pi itself
 * already turns a composer message starting with `!` into a `user_bash`
 * event — run locally, before anything becomes an agent turn, no approval —
 * which is exactly the CLI's half of this feature: `eri` is a local,
 * single-operator terminal session with no multi-tenancy (the Code
 * sessions' owner/work-space model the web/app half checks is a
 * brain-assist concept the local CLI never goes through), so there is
 * nothing left to gate. Do not add a second `!` interceptor here: Pi's own
 * would still fire first and the two would race.
 */
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext, ProviderConfig } from "@earendil-works/pi-coding-agent";
import { VERSION as PI_VERSION } from "@earendil-works/pi-coding-agent";
import { existsSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { installApprovals } from "./approvals.ts";
import { DEFAULT_CLASSIC, loadClassicParams, type ClassicParams } from "./classic.ts";
import { installWorkTools } from "./worktools.ts";
import { installBoard } from "./board/index.ts";
import { installPlan } from "./plan.ts";
import { installCommands } from "./commands.ts";
import type { PermissionMode } from "./policy.ts";
import { detectLang, type Lang } from "./i18n.ts";
import { PROVIDER_ID, providerConfig, type EriEndpoint, type ModelInfo } from "./provider.ts";
import { installUi } from "./ui.ts";
import { contextMargin, installContextFit } from "./context.ts";
import { withCommitTrailers, withWorkingPrompt } from "./working.ts";
import { installSync, type SyncOptions } from "./sync/sync.ts";
import { RemoteClient, RemoteGate, installRemote, readRemoteState, type RemoteOptions } from "./remote/remote.ts";
import { RemoteApprovals, readPinned, remoteApprovalsOn } from "./remote/approval.ts";
import { RemoteQuestions } from "./remote/questions.ts";
import { Redactor } from "./sync/redact.ts";
export * from "./docs/index.ts";
export { MAX_TTL_S, RemoteApprovals, commandHash, fingerprintOf, frameText, parseFrame, pinKey, readPinned, remoteApprovalsOn, unpinKey, validPublicKey, type ApprovalFrame, type PinnedKey, type Question } from "./remote/approval.ts";
import { installAdvisorConsent, installAdvisorStub, type AdvisorPlan } from "./advisor.ts";
import "./modules.ts";
import { installModules } from "./registry.ts";
import { installBudget } from "./budget.ts";
import { installBrain, type BrainState } from "./brain.ts";
import { installSecrets } from "./secrets.ts";
import { installCapture } from "./capture.ts";
import { installSubagents, subagentsAvailable } from "./subagents.ts";
import { installRoles, type Roles } from "./roles.ts";
export { ROLE_NAMES, installRoles, isRole, parseRoles, type RoleName, type Roles } from "./roles.ts";
import { installBackground } from "./background.ts";
export { BG_OUTPUT_TOOL, BG_STOP_TOOL, BG_TOOL, BackgroundJobs, installBackground, policyTool } from "./background.ts";

export { type AgentDef, childAccess, loadAgents, taskBlock, installSubagents, subagentsAvailable } from "./subagents.ts";
export { HOOK_EVENTS, HOOKS_FILE, blockReason, loadHooks, runHook, type HookTable } from "./hooks.ts";

export { Capture, installCapture, redact as redactCapture } from "./capture.ts";
export { BRAIN_TOOLS, WORK_TOOLS, brainToolDefs, callBrain, fetchRecall, installBrain, probeBrain, type BrainOptions, type BrainState } from "./brain.ts";
export { browserCommand, isUnder, killPlan, killTree } from "./proc.ts";
export { Redactor, ignoreMatchers, parseEnvFile } from "./sync/redact.ts";
export { toEvents, type MirrorEvent } from "./sync/events.ts";
export { CODE_MODE_TO_TERMINAL, RemoteClient, RemoteGate, TERMINAL_MODE_TO_CODE, cleanMessage, installRemote, readRemoteState, writeRemoteState, type PollMeta, type RemoteDrive, type RemoteKind, type RemoteMessage, type RemoteOptions, type RemoteState } from "./remote/remote.ts";
export { QUESTION_TTL_S, RemoteQuestions, type QuestionInfo, type QuestionTransport, type RemoteAnswer, type RemoteQuestion } from "./remote/questions.ts";
export { appendRemoteLog, readRemoteLog, type RemoteLogEntry } from "./remote/log.ts";
export { SyncClient, folderExcluded, installSync, readSyncState, writeSyncState, type SyncOptions, type SyncState } from "./sync/sync.ts";

export { Checkpoints, installCheckpoints } from "./checkpoints.ts";
export { LoopGuard, gitFingerprint, installLoopGuard } from "./loopguard.ts";
export { advisorDir, planAdvisor, readAdvisorFile, installAdvisorConsent, installAdvisorStub, type AdvisorPlan } from "./advisor.ts";
import { installSessionCost } from "./cost.ts";
export { costKind, costLabel, installSessionCost, isLocalUrl, messageCost, type CostKind } from "./cost.ts";
export { fetchBudget, installBudget, statusText, type BudgetResult, type BudgetSummary } from "./budget.ts";
export { headerLines, factLines, PLAIN, type HeaderFacts, type HeaderOptions, type Styler } from "./header.ts";
export { detectLang, t, type Lang } from "./i18n.ts";
export { gitInfo, projectLabel, tildify } from "./project.ts";
export {
  PROVIDER_ID,
  chatModel,
  checkBaseUrl,
  fetchModels,
  isAdvisor,
  isExecutor,
  isValidToken,
  normalizeBaseUrl,
  parseModelList,
  pickModel,
  providerConfig,
  type EriEndpoint,
  type ModelCost,
  type ModelInfo,
  type ModelRole,
} from "./provider.ts";
export {
  animationFps,
  detectColorLevel,
  miniQueriFrames,
  nearest256,
  renderQueri,
  renderQueriSweep,
  type Appearance,
  type ColorLevel,
} from "./queri.ts";
export { WORKING_PROMPT, commitTrailersPrompt, withCommitTrailers, withWorkingPrompt } from "./working.ts";
export { activityText, fmtElapsed, fmtRate, fmtTok, reduce as reduceActivity, IDLE as ACTIVITY_IDLE, type Activity } from "./activity.ts";
export { doctor, whoami } from "./commands.ts";
export { Policy, applyMode, PERMISSION_MODES, RULES, type Decision, type PermissionMode, type PolicyConfig } from "./policy.ts";
export { callSummary } from "./approvals.ts";
export { ASK_TOOL, TODO_TOOL, installWorkTools, restoreTodos } from "./worktools.ts";
export { EXIT_PLAN_TOOL, installPlan } from "./plan.ts";
export { BOARD_ENTRY, installBoard, restoreBoard } from "./board/index.ts";
export { Permissions, formatRule, parseRule, projectRoot, ruleMatches, suggestRule, PERMISSIONS_FILE } from "./permissions.ts";
export {
  deviceProviders,
  exchangeIdToken,
  fetchProviders,
  parseProvider,
  pollDeviceToken,
  probeProviders,
  resolveDeviceEndpoints,
  revokeDeviceToken,
  startDeviceFlow,
  type AuthProvider,
  type DeviceInfo,
  type DevicePoll,
  type DeviceStart,
  type Exchange,
  type PollOptions,
  type ProvidersUnreachable,
  type SignInOptions,
} from "./signin.ts";
export { QUERI_ROWS } from "./queri-pixels.ts";
export {
  contextMargin,
  effectiveWindow,
  installContextFit,
  DEFAULT_CONTEXT_MARGIN,
} from "./context.ts";

/** This package's version (`eri_pi_version`, plan §2). */
export const ERI_PI_VERSION: string = (createRequire(import.meta.url)("../package.json") as { version: string }).version;
export { PI_VERSION };

/** The `eri-dark` / `eri-light` themes (Pi's own, with the orb v2 palette as accent). */
export const THEMES_DIR = fileURLToPath(new URL("../themes", import.meta.url));
export const ERI_THEME_SETTING = "eri-light/eri-dark";

export interface EriExtensionOptions {
  /** The model endpoint and token: registers the `eri` provider when given. */
  endpoint?: EriEndpoint | null;
  /** The ERI server (brain-assist) the person logged in to: `/whoami`, `/doctor`. */
  server?: string | null;
  /** The models that endpoint offers (already fetched by the caller). */
  models?: readonly (ModelInfo | string)[];
  /** The version shown in the header: the CLI's own, or this package's. */
  eriVersion?: string;
  /** `--color truecolor|256|none` of the CLI. */
  color?: string;
  /** `--lang it|en` of the CLI. */
  lang?: string;
  /** `--no-anim`: QuERI stays still. */
  noAnim?: boolean;
  /** Extra `/doctor` lines from the caller. */
  doctor?: () => string[];
  /** Starting permission mode (`--access`); default ask. */
  access?: PermissionMode;
  /** The agent dir to protect (where the token is); default Pi's, from the environment. */
  agentDir?: string;
  env?: NodeJS.ProcessEnv;
  /**
   * The `eri` provider's own sign-in for Pi's `/login` (ticket #48): without
   * it, `/login` only ever shows Pi's own AI-model providers, which mean
   * nothing to someone running `eri`. The caller (the CLI) builds this from
   * the same device-grant/paste flow `eri login` uses.
   */
  oauth?: ProviderConfig["oauth"];
  /** The session mirror (SPEC §253): installed by the CLI only, never by the default export or the runner. */
  sync?: SyncOptions | null;
  /** Remote control of this session, read-only turns (SPEC §580): installed by the CLI only, and only after `eri remote enable`. */
  remote?: Omit<RemoteOptions, "gate" | "lang"> | null;
  /** The advisor (SPEC §480): what `planAdvisor` decided; the CLI loads pi-advisor itself with `-e`. */
  advisor?: AdvisorPlan | null;
  /**
   * The Second Brain (SPEC §482): installed by the CLI only. Work context by default (project recall, coding sessions);
   * `personal` adds memories, tasks, notes, calendar and `remember`, and is never set in a headless or CI run.
   */
  brain?: { personal?: boolean; ticket?: string; space?: string } | null;
  /** The person's own commit trailers (profile setting `commitTrailers`): empty by default, never assumed. */
  commitTrailers?: readonly string[];
  /** `todo` and `ask_user_question` (SPEC §617): the CLI only; never in a sub-agent child (ERI_SUBAGENT_DEPTH). */
  workTools?: boolean;
  /** A line to show once in the terminal at session start (the CLI: «a newer eri exists»); resolved off the critical path, null = nothing. */
  startupNotice?: () => Promise<string | null>;
  /** Hooks of the person (`<agentDir>/hooks.json`, never the workspace): the CLI turns them on, the runner and the default export never. */
  hooks?: boolean;
  /** The named profile of this run (SPEC §484), shown in the status line; unset for the default one. */
  profile?: string;
  /** Pairs with `oauth`: lets a session started without a login pick up the server's models right after `/login`, no restart. */
  refreshModels?: ProviderConfig["refreshModels"];
  /** Models by role from the profile (SPEC §670): plan (Plan mode), execute, review (the reviewer agent, /review). */
  roles?: Roles;
  /** Commands in the background (`bash_bg`, `bash_output`, `bash_stop`, `/jobs`): the CLI turns it on; never in the runner or a child. */
  background?: boolean;
  /** Sub-agents (the `task` tool): the CLI turns it on; never in the runner, and never inside a child (ERI_SUBAGENT_DEPTH). */
  subagents?: boolean;
}

/** The folders of Markdown commands that exist: the project's `.claude/commands` and the agent dir's `commands`. */
export function commandDirs(cwd: string | undefined, agentDir: string): string[] {
  const isDir = (p: string) => {
    try {
      return statSync(p).isDirectory();
    } catch {
      return false;
    }
  };
  return [...(cwd ? [join(cwd, ".claude", "commands")] : []), join(agentDir, "commands")].filter((p) => existsSync(p) && isDir(p));
}

export function createEriExtension(o: EriExtensionOptions = {}) {
  const env = o.env ?? process.env;
  const lang: Lang = detectLang(env, o.lang);
  const eriVersion = o.eriVersion ?? ERI_PI_VERSION;
  return function eri(pi: ExtensionAPI): void {
    // Claude Code's `.claude/commands/*.md` and eri's own `<agent dir>/commands/*.md` become `/name` commands next
    // to Pi's prompt templates (`$ARGUMENTS`, `$1` work in both)
    pi.on("resources_discover", (_e, ctx) => ({ themePaths: [THEMES_DIR], promptPaths: commandDirs(ctx.cwd, o.agentDir ?? env.PI_CODING_AGENT_DIR ?? join(env.HOME || homedir(), ".pi", "agent")) }));
    const hasModels = !!o.endpoint && !!o.models && o.models.length > 0;
    if (hasModels || o.oauth) {
      pi.registerProvider(PROVIDER_ID, {
        ...(hasModels ? providerConfig(o.endpoint!, o.models!, contextMargin(env), { hidePrice: !!o.server }) : { name: "ERI" }),
        ...(o.oauth ? { oauth: o.oauth } : {}),
        ...(o.refreshModels ? { refreshModels: o.refreshModels } : {}),
      });
    }
    installContextFit(pi, { env, lang });
    // SPEC §152.2: the same working principles as the runner's sessions
    pi.on("before_agent_start", (e) => ({ systemPrompt: withCommitTrailers(withWorkingPrompt(e.systemPrompt), o.commitTrailers) }));
    const bus = installUi(pi, { eriVersion, lang, color: o.color, noAnim: o.noAnim, env });
    const home = env.HOME || env.USERPROFILE || homedir();
    const agentDir = (o.agentDir ?? env.PI_CODING_AGENT_DIR ?? join(home, ".pi", "agent")).replace(/(?<=.)[\\/]+$/, "");
    const tilde = agentDir.startsWith(`${home}/`) ? agentDir.slice(home.length + 1) : null;
    const rx = (x: string) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    // checkpoints, loop guard, hooks, tool-call repair: modules of the "guards" phase (registry.ts), before the approvals
    installModules("guards", { pi, o, lang, env, agentDir });
    const brainState: BrainState = { recalled: false };
    const remoteGate = new RemoteGate();
    // phase 2 of remote control (SPEC §677): two switches, the environment and a phone key pinned on this machine
    let sessionId = "";
    pi.on("session_start", (_e, ctx) => {
      try {
        sessionId = ctx.sessionManager.getSessionId();
      } catch {
        sessionId = "";
      }
    });
    let remoteApprovals: RemoteApprovals | undefined;
    if (o.remote && o.sync && remoteApprovalsOn(env) && readPinned(o.remote.dir)) {
      const rc = new RemoteClient({ server: o.remote.server, token: o.remote.token, fetch: o.remote.fetch });
      const dir = o.remote.dir;
      remoteApprovals = new RemoteApprovals({
        dir,
        session: () => sessionId,
        publish: async (q) => {
          const secret = readRemoteState(dir).secret;
          if (secret) await rc.publishQuestion(secret, q);
        },
      });
    }
    // SPEC §771: a session driven from the phone/web follows its permission mode and sends its questions to the phone.
    // `ERI_REMOTE_READONLY=1` keeps the read-only turns of §580; the signed approvals of §677 (both switches) win over it.
    const driven = !!(o.remote && o.sync) && env.ERI_REMOTE_READONLY !== "1" && !remoteApprovals;
    let remoteQuestions: RemoteQuestions | undefined;
    const flushHint = { ms: undefined as number | undefined };
    if (driven && o.remote) {
      const rc = new RemoteClient({ server: o.remote.server, token: o.remote.token, fetch: o.remote.fetch });
      const dir = o.remote.dir;
      const token = o.remote.token;
      remoteQuestions = new RemoteQuestions(
        rc.questionTransport(
          () => readRemoteState(dir).secret,
          // the command leaves this machine: mask what the mirror would mask
          (text, cwd) => new Redactor({ cwd: cwd || process.cwd(), env, secrets: [token], agentDir: dir, home }).text(text),
        ),
      );
    }
    let taskGate: ((i: Record<string, unknown>, cwd: string) => string | null) | undefined;
    let onMode: ((next: PermissionMode, ctx: ExtensionContext) => void) | undefined;
    // SPEC §856: the person's «what Classic does without asking», from the server when signed in (read once, in the background; the defaults until then)
    let classic: ClassicParams = DEFAULT_CLASSIC;
    void loadClassicParams({ server: o.server, token: o.endpoint?.token, env }).then((p) => { classic = p; });
    const approvals = installApprovals(pi, {
      lang,
      classic: () => classic,
      onMode: (n, c) => onMode?.(n, c),
      remoteTurn: () => remoteGate.active && !(driven && remoteGate.driven),
      remoteStarted: () => remoteGate.active,
      remoteAsk: remoteQuestions && o.remote ? (info) => (remoteGate.driven && readRemoteState(o.remote!.dir).enabled ? remoteQuestions!.open(info) : null) : undefined,
      remoteApprove: remoteApprovals ? (t, i, summary, reason, signal) => remoteApprovals!.ask(t, i, summary, reason, signal) : undefined,
      startsPrivate: () => brainState.recalled || env.ERI_STARTS_PRIVATE === "1",
      taskGate: (i, cwd) => (taskGate ? taskGate(i, cwd) : "task: not available"),
      mode: o.access,
      permissionsDir: agentDir,
      home,
      env,
      bus,
      policy: {
        workspace: "",
        agentDir,
        // every way a command can name it: absolute, $HOME/…, ~/…
        agentDirRefs: [rx(agentDir), ...(tilde ? [`\\$HOME/${rx(tilde)}`, `~/${rx(tilde)}`] : [])],
        fullAccess: true,
        writeOutside: "ask",
        denyAsAsk: true,
      },
    });
    if (o.roles && !(Number(env.ERI_SUBAGENT_DEPTH) >= 1)) onMode = installRoles(pi, { lang, roles: o.roles, mode: approvals.mode }).onMode;
    if (o.subagents && subagentsAvailable(env)) {
      taskGate = installSubagents(pi, { lang, agentDir, mode: approvals.mode, isPrivate: () => approvals.isPrivate() || brainState.recalled || env.ERI_STARTS_PRIVATE === "1", profile: o.profile, env, commitTrailers: o.commitTrailers, roles: o.roles }).gate;
    }
    installPlan(pi, { lang, mode: approvals.mode, setMode: approvals.setMode });
    if (o.brain && o.server && o.endpoint && !(Number(env.ERI_SUBAGENT_DEPTH) >= 1)) installCapture(pi, { server: o.server, token: o.endpoint.token, env });   // SPEC §810, only if the server offers it
    if (o.brain && o.server && o.endpoint) installBrain(pi, { server: o.server, token: o.endpoint.token, lang, personal: !!o.brain.personal, space: o.brain.space, ticket: o.brain.ticket, state: brainState });
    // `/secret` and `request_secret` (SPEC §838.6): the tool is offered only when the server says it is on
    if (o.brain && o.server && o.endpoint && !(Number(env.ERI_SUBAGENT_DEPTH) >= 1)) installSecrets(pi, { server: o.server, token: o.endpoint.token, lang });
    if (o.workTools && !(Number(env.ERI_SUBAGENT_DEPTH) >= 1)) installWorkTools(pi, { lang, remoteTurn: () => remoteGate.active && !(driven && remoteGate.driven) });
    if (o.workTools && !(Number(env.ERI_SUBAGENT_DEPTH) >= 1)) installBoard(pi, { lang, env, isPrivate: () => approvals.isPrivate() || brainState.recalled || env.ERI_STARTS_PRIVATE === "1" });   // SPEC §779, off unless ERI_BOARD=1
    if (o.background && !(Number(env.ERI_SUBAGENT_DEPTH) >= 1)) installBackground(pi, { lang });
    if (o.startupNotice) {
      const notice = o.startupNotice;
      pi.on("session_start", (e, ctx) => {
        // at startup only (not /reload, /new, /resume), TUI only; fire and forget: the prompt never waits
        if (ctx.mode !== "tui" || (e as { reason?: string }).reason !== "startup") return;
        void notice().then((text) => text && ctx.ui.notify(text, "info")).catch(() => {});
      });
    }
    if (o.profile) {
      const label = `${lang === "it" ? "profilo" : "profile"}: ${o.profile}`;
      pi.on("session_start", (_e, ctx) => {
        if (ctx.mode === "tui") ctx.ui.setStatus("eri.profile", label);
      });
    }
    if (o.sync) installSync(pi, { ...o.sync, lang, gapMs: () => flushHint.ms });
    if (o.remote && o.sync) installRemote(pi, {
        ...o.remote,
        lang,
        gate: remoteGate,
        approvals: remoteApprovals,
        onMeta: (m) => (flushHint.ms = m.watch ? m.flushS * 1000 : undefined),
        drive: remoteQuestions ? { mode: approvals.mode, setMode: (m, ctx) => approvals.setMode(m, ctx, { confirmed: true }), questions: remoteQuestions } : undefined,
      }); // no mirror, nothing to watch: never without sync
    if (o.advisor?.extension) installAdvisorConsent(pi, { lang, models: o.advisor.models, dir: agentDir });
    else if (o.endpoint || o.advisor) installAdvisorStub(pi, lang, { haveModel: (o.advisor?.models.length ?? 0) > 0 });
    if (o.endpoint && o.server) installBudget(pi, { lang, server: o.server, endpoint: o.endpoint });
    installSessionCost(pi, { lang });
    installModules("session", { pi, o, lang, env, agentDir, mode: approvals.mode });
    installCommands(pi, {
      lang,
      eriVersion,
      eriPiVersion: ERI_PI_VERSION,
      server: o.server,
      endpoint: o.endpoint,
      doctor: o.doctor,
    });
  };
}

export default createEriExtension();
