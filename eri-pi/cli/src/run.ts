// SPDX-License-Identifier: MPL-2.0
/**
 * `eri`: Pi's own `main()` with the ERI layer loaded in-process (plan §1,
 * option b). eri handles only --version, login/logout and the choice of the
 * starting model; every other argument, command and key is Pi's.
 */
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

// Pi (and the full eri-pi entry, which loads it) are imported only when an agent session starts or Pi's own help is
// asked for: every other command (`--version`, `about`, `login`, `model`, `key`, ...) needs neither, and Pi's import is
// most of the start-up time. `@enricof64/eri-pi/lite` is the Pi-free part of eri-pi.
type PiMain = typeof import("@earendil-works/pi-coding-agent").main;
const loadPiMain = async (io: { piMain?: PiMain }): Promise<PiMain> => io.piMain ?? (await import("@earendil-works/pi-coding-agent")).main;
import {
  ERI_PI_VERSION,
  ERI_THEME_SETTING,
  PI_VERSION,
  THEMES_DIR,
  detectLang,
  fetchModels,
  checkBaseUrl,
  isValidToken,
  normalizeBaseUrl,
  pickModel,
  planAdvisor,
  readAdvisorFile,
  readRemoteState,
  readSyncState,
  type EriEndpoint,
  type Lang,
  type ModelInfo,
} from "@enricof64/eri-pi/lite";
import { isHeadless, isPiSubcommand, isPiUtility, mayChooseModel, parseEriArgs } from "./args.ts";
import { llmBase } from "./invite.ts";
import { EXIT_AUTH, EXIT_OK, EXIT_USAGE, login, logout, type Io } from "./login.ts";
import { msg } from "./messages.ts";
import { createEriOAuth, createEriRefreshModels } from "./oauth-login.ts";
import { update } from "./update.ts";
import { noticeOff, updateEnv, updateNotice } from "./update-notice.ts";
import { localDoctorLines } from "./local.ts";
import { chooseStart, expandSourceAlias, hasKey, listEndpoints, readSavedDefault } from "./model-sources.ts";
import { modelCommand } from "./model-cmd.ts";
import { keyCommand, keySummaryLines } from "./key-cmd.ts";
import { budgetCommand } from "./budget-cmd.ts";
import { KeyStore } from "./keystore.ts";
import { modelDoctor } from "./model-doctor.ts";
import { offlineRequested, otherSource } from "./offline.ts";
import { applyOutputFormat, captureStdout, ResultCollector } from "./output-format.ts";
import { printWithPromptArg, settleIdleStdin } from "./stdin.ts";
import { remoteCommand } from "./remote-cmd.ts";
import { doctorCommand, syncCommand } from "./sync-cmd.ts";
import { brainCommand } from "./brain-cmd.ts";
import { docsCommand } from "./docs-cmd.ts";
import { shellCommand } from "./shell-cmd.ts";
import { profileCommand } from "./profile-cmd.ts";
import { acpMain } from "./acp.ts";
import { completionScript } from "./completion.ts";
import { aboutText, licenseTexts } from "./about.ts";
import { withEngineHelp } from "./help.ts";
import { subcommandHelp } from "./subhelp.ts";
import { CREDENTIALS_FILE, DEFAULT_PROFILE, PROFILE_RE, activeProfile, credentialsTooOpen, profileExists, readConfig, readToken, useProfile } from "./store.ts";

export const ERI_VERSION: string = (createRequire(import.meta.url)("../package.json") as { version: string }).version;

/** `eri --version`: eri, the shared layer and the engine it is built on, with its licence (plan §1). `--verbose` adds `eri about`. */
export function versionLine(): string {
  return `eri ${ERI_VERSION} (eri-pi ${ERI_PI_VERSION}) · Pi ${PI_VERSION} (MIT, earendil-works/pi)`;
}

const HELP = `eri ${"{v}"}: ERI Code in your terminal.

eri commands:
  eri login [SERVER] [--provider ID|--no-provider] [--pair CODE|QR] [--model ID] [--token-stdin] [--no-verify]
                          Connect to an ERI server: sign in with its identity provider (a code to
                          confirm in any browser), or paste the «Link the app» QR, its code, or a token
  eri login --base-url URL --token-stdin   A raw OpenAI-compatible endpoint instead
  eri login --local [--base-url URL] [--model ID]
                          A model on this machine or network, no ERI server, no token: llama.cpp, MLX, Ollama,
                          LM Studio, vLLM… (without --base-url it looks for the one that is running and lists
                          its models); then just eri or eri -p "…"
  eri model [status]|use server|local|PROVIDER[/MODEL]|add-endpoint NAME --base-url URL --model ID|rm-endpoint NAME
                          Where the model comes from, no ERI server needed: a local model, your own API key
                          (OpenRouter, Anthropic, Gemini, Mistral, OpenAI) or the server's. In a session: /model
  eri key set PROVIDER [--stdin]|rm PROVIDER|status
                          Your own API keys (openrouter, anthropic, google, mistral, openai) in the system keychain:
                          typed without echo, never an argument, never shown again
  eri budget [show]|set [--per-conversation N] [--per-month N] [--provider ID]
                          Spending caps for your own API models, shared with the desktop apps (default $2 / $20; 0 = no cap)
  eri model doctor [--base-url URL] [--model ID] [--no-tools]
                          Is the local model fit to run an agent: reachable, real context size, tool calling
                          (finds llama.cpp, MLX, Ollama, LM Studio, vLLM on this computer by itself)
  eri logout              Revoke the token on the server and forget it
  eri update [--check]    Install the latest eri published by your ERI server
  eri doctor              Check versions, server, token, advisor, spend and the session mirror (exit 1 on a problem)
  eri sync status|pause|resume|enable|disable|purge [--here] [--ci]
                          The read-only mirror of this terminal's sessions to your ERI server
                          (SPEC §253): OFF until "eri sync enable", and only when the server offers it; --here = this folder
                          (.eri/no-sync); purge deletes this machine's mirrored sessions on the server
  eri remote enable|disable|status
                          Let a signed-in web session send a message to this terminal's session (SPEC §580):
                          off by default, typed confirmation, READ-ONLY turns, «disable» or «Revoke» on the web ends it
  eri ask "…" [--json]    One answer on stdout (pipe-friendly; reads stdin); work space by default
  eri task add "…" [--due DATE] | list [--when today|overdue|week] | done REF
  eri note add "…" | search WORDS
  eri agenda [today|week]
                          Shell-friendly Brain (SPEC §483): --space ID picks the work space, --personal the
                          personal one (asks once); --json for scripts; exit 0 ok, 1 usage, 2 nothing,
                          3 server, 4 login, 5 needs the app
  eri acp [--access ask|auto|plan] [--profile NAME]
                          eri as an agent for editors that speak the Agent Client Protocol (Zed, JetBrains, …):
                          the editor starts it and talks JSON lines on stdin/stdout; approvals appear as the editor's own dialog (SPEC §675)
  eri profile list|add NAME [--server URL] [--space ID]|use NAME|rm NAME
  --profile NAME          Several servers, people and spaces (SPEC §484): one profile per run and per session folder;
                          eri login --profile NAME signs in to it; the active one is shown in the status line
  eri completion bash|zsh|fish
                          Shell completion for eri's own commands and flags: source <(eri completion bash)
  eri brain personal on|off|status [--yes]
                          Personal data (memories, tasks, notes, agenda) in the terminal: off by default,
                          work context only; never in -p / piped runs or with ERI_TOKEN (SPEC §482)
  eri docs sync [--pack lite|full] [--url URL] [--prune] | status
                          The offline docs pack on this machine (docs_search / docs_open without a server; ERI_DOCS_URL, ERI_DOCS_TOKEN, ERI_DOCS_DIR)
  eri --space ID          Work in a work space: tickets and work context (also ERI_SPACE, or space in the profile)
  eri --ticket ID         Work on a ticket: labels the mirrored session and steers the start recall
  eri about [--license]   What eri is built on, and the licence texts
  eri --version [--verbose]   Versions (--verbose: the credits of eri about)
  --model local|server|PROVIDER/ID   Start with that source, or with provider/model
  --color truecolor|256|none   QuERI's colours (default: from the terminal)
  --lang it|en            Language of eri's own messages and header
  --no-anim               QuERI stays still (also ERI_NO_ANIM=1)
  --access ask|auto|plan|bypass   Starting permission mode (default ask; Shift+Tab or /access to change)
  --output-format text|json|stream-json   With -p: the answer (default), ONE JSON result object, or one JSON event per line

eri tools: «task» delegates to a child agent in a separate session (scout, planner, reviewer, worker; yours in ~/.eri/agent/agents)
eri slash commands: /todos, /access, /permissions, /roles, /review, /undo, /checkpoints, /whoami, /doctor, /advisor (with /model, /resume, /tree, /compact, …)
  !<command>              Run a shell command directly on this machine, no approval, not sent
                          to the model (same as Claude Code's; SPEC §27.10)

Environment: ERI_TOKEN, ERI_SERVER, ERI_BASE_URL, ERI_UPDATE_URL, ERI_CODING_AGENT_DIR (default ~/.eri/agent), ERI_LANG, ERI_DEVICE_NAME, ERI_NO_BROWSER, ERI_NO_ADVISOR (no advisor).

Below: the options of eri's agent engine (see \`eri about\`).
`;

/**
 * Shift+Tab is ERI's permission switch (as the app's chip). In Pi it cycles the
 * thinking level, a reserved binding an extension cannot take: on the first
 * run eri moves that action to Alt+T in its own keybindings.json. A file the
 * person already has is never changed.
 */
function seedKeybindings(dir: string): void {
  const file = join(dir, "keybindings.json");
  if (existsSync(file)) return;
  try {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    writeFileSync(file, `${JSON.stringify({ "app.thinking.cycle": "alt+t" }, null, 2)}\n`, { flag: "wx" });
  } catch {
    // a read-only home: Shift+Tab stays Pi's, /access still works
  }
}

/**
 * ERI's look by default: the eri-dark / eri-light pair (Pi follows the
 * terminal's appearance). Only when Pi has no settings yet: a person's
 * choice (`/settings`, a theme of their own) is never overwritten.
 */
function seedSettings(dir: string): void {
  try {
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    writeFileSync(join(dir, "settings.json"), `${JSON.stringify({ theme: ERI_THEME_SETTING }, null, 2)}\n`, { flag: "wx" });
  } catch {
    // exists already, or a read-only home
  }
}

/** `/doctor` lines only the CLI knows: where its state is, and how the token is kept. */
function doctorLines(dir: string, fromEnv: boolean, lang: Lang = "en"): string[] {
  const out = [`config: ${dir}`, ...localDoctorLines(dir, lang), ...keySummaryLines(new KeyStore({ dir }), lang)];
  const adv = readAdvisorFile(dir);
  if (adv?.provider === "eri" && adv.model) out.push(`advisor: ${adv.model} (${adv.enabled ? "on" : "off"})`);
  if (fromEnv) out.push("token: ERI_TOKEN");
  else if (credentialsTooOpen(dir)) out.push(`✗ ${dir}/${CREDENTIALS_FILE} is readable by others: chmod 600`);
  else out.push(`token: ${dir}/${CREDENTIALS_FILE} (0600)`);
  return out;
}

/** The mirror, only for a logged-in CLI session: not with `ERI_TOKEN` from the environment (CI) unless `eri sync enable --ci`. */
/** The work space of a session (SPEC §497): `--space`, else `ERI_SPACE`, else the profile's; none = no work tools. */
function workSpace(flag: string | undefined, env: NodeJS.ProcessEnv, cfg: string | undefined): string | undefined {
  const v = flag ?? env.ERI_SPACE ?? cfg;
  return v && /^[A-Za-z0-9_:-]{1,80}$/.test(v) ? v : undefined;
}

function syncOptions(dir: string, token: string | null, io: RunIo, cfgServer?: string, ticket?: string) {
  const server = io.env.ERI_SERVER ?? cfgServer;
  if (!server || !token || io.env.ERI_NO_SYNC === "1") return null;
  if (io.envToken && !readSyncState(dir, io.env).ci) return null;
  return { server, token, dir, env: io.env, secrets: io.envToken ? [io.envToken] : [], version: ERI_VERSION, fetch: io.fetch, ticket,
    // remote control watches the mirror live: flush every ~4 s instead of every 10 s (the server allows 20 uploads a minute)
    minIntervalMs: readRemoteState(dir).enabled ? 4000 : undefined };
}

export interface RunIo extends Io {
  envToken: string | null;
  /** Pi's entry point; replaced in tests. */
  piMain?: PiMain;
}

export async function run(argv: readonly string[], io: RunIo): Promise<number> {
  const a = parseEriArgs(argv);
  const lang = detectLang(io.env, a.lang);
  const warn = (s: string) => io.stderr.write(`eri: ${s}\n`);
  if (a.error) {
    warn(msg(lang, "unknownArg", { arg: a.error }));
    return EXIT_USAGE;
  }
  if (a.help && a.command !== "run") {
    const text = subcommandHelp(a.command, lang);
    if (text) {
      io.stdout.write(`${text}\n`);
      return EXIT_OK;
    }
  }
  const dir = io.env.PI_CODING_AGENT_DIR!;
  // the profile of this run: --profile, else ERI_PROFILE, else the file's `active` (SPEC §484)
  const asked = a.profile ?? (PROFILE_RE.test(io.env.ERI_PROFILE ?? "") ? io.env.ERI_PROFILE : undefined);
  useProfile(asked ?? null);
  if (asked && !["login", "profile", "version", "about"].includes(a.command) && !profileExists(dir, asked)) {
    warn(msg(lang, "unknownProfile", { name: asked }));
    return EXIT_USAGE;
  }
  const profile = activeProfile(dir);
  switch (a.command) {
    case "completion": {
      const script = completionScript(a.sub ?? "");
      if (script === null) {
        warn(lang === "it" ? "uso: eri completion bash|zsh|fish" : "usage: eri completion bash|zsh|fish");
        return EXIT_USAGE;
      }
      io.stdout.write(script);
      return EXIT_OK;
    }
    case "profile":
      return profileCommand({ sub: a.sub, name: a.profileName, words: a.words, server: a.profileServer, space: a.space, model: a.profileModel, yes: a.yes }, dir, lang, io);
    case "version":
      io.stdout.write(`${versionLine()}\n`);
      if (a.verbose) io.stdout.write(`\n${aboutText({ eriVersion: ERI_VERSION, eriPiVersion: ERI_PI_VERSION, piVersion: PI_VERSION }, lang)}`);
      return EXIT_OK;
    case "about": {
      if (a.license) {
        const texts = licenseTexts();
        if (!texts) {
          warn(msg(lang, "noLicenses"));
          return 1;
        }
        io.stdout.write(`${texts}\n`);
        return EXIT_OK;
      }
      io.stdout.write(aboutText({ eriVersion: ERI_VERSION, eriPiVersion: ERI_PI_VERSION, piVersion: PI_VERSION }, lang));
      return EXIT_OK;
    }
    case "login":
      return login(a.login!, dir, lang, io);
    case "logout":
      return logout(dir, lang, io);
    case "update":
      return update(
        { lang, current: ERI_VERSION, server: io.env.ERI_SERVER ?? readConfig(dir).server, env: updateEnv(io.env, readConfig(dir)), check: !!a.check, fetch: io.fetch },
        (s) => io.stdout.write(`${s}\n`),
        (s) => warn(s),
      );
    case "sync":
      return syncCommand(a.sub ?? "status", { here: a.here, ci: a.ci }, dir, lang, io, ERI_VERSION);
    case "remote":
      return remoteCommand(a.sub ?? "status", dir, lang, io, undefined, a.words?.[0]);
    case "ask":
    case "task":
    case "note":
    case "agenda":
      return shellCommand(
        { command: a.command as "ask" | "task" | "note" | "agenda", sub: a.sub, words: a.words ?? [], json: a.json, personal: a.personal, yes: a.yes, space: a.space, due: a.due, when: a.when, title: a.noteTitle, all: a.all },
        dir,
        lang,
        io,
      );
    case "acp":
      // stdout belongs to the editor's protocol from here on
      return acpMain({
        stdin: io.stdin,
        stdout: io.stdout,
        stderr: io.stderr,
        env: io.envToken ? { ...io.env, ERI_TOKEN: io.envToken } : io.env,
        version: ERI_VERSION,
        childArgs: [...(a.access ? ["--access", a.access] : []), ...(asked ? ["--profile", asked] : []), ...(a.lang ? ["--lang", a.lang] : []), ...a.piArgs],
      });
    case "model": {
      const m = a.modelArgs ?? { words: [] };
      if (m.sub === "doctor" || m.sub === "detect") return modelDoctor({ baseUrl: m.baseUrl, model: m.model, noTools: m.noTools }, dir, lang, io);
      return modelCommand(m, dir, lang, io);
    }
    case "budget":
      return budgetCommand(a.budgetArgs ?? {}, dir, lang, io);
    case "key":
      return keyCommand(a.keyArgs ?? {}, new KeyStore({ dir, env: io.env }), lang, io);
    case "docs":
      return docsCommand(a.docsArgs ?? {}, lang, io);
    case "brain":
      return brainCommand(a.sub, a.value, !!a.yes, dir, lang, io);
    case "doctor":
      return doctorCommand(dir, lang, io, doctorLines(dir, io.envToken !== null, lang), ERI_VERSION);
    case "run":
      break;
  }

  if (a.piArgs.includes("--help") || a.piArgs.includes("-h")) {
    // help needs no login: eri's own part, then the engine's options in eri's words
    io.stdout.write(`${HELP.replace("{v}", ERI_VERSION)}\n`);
    const piMain = await loadPiMain(io);
    await withEngineHelp(() => piMain(a.piArgs));
    return EXIT_OK;
  }

  const headless = isHeadless(a.piArgs, !!io.stdin.isTTY, !!io.stdout.isTTY);
  const config = readConfig(dir);
  const token = io.envToken ?? readToken(dir);
  const rawBase = io.env.ERI_BASE_URL ?? (io.env.ERI_SERVER ? llmBase(io.env.ERI_SERVER) : config.baseUrl);
  if (!io.envToken && token && credentialsTooOpen(dir)) warn(msg(lang, "tokenOpen", { file: `${dir}/${CREDENTIALS_FILE}` }));

  let endpoint: EriEndpoint | null = null;
  if (token && rawBase) {
    const baseUrl = normalizeBaseUrl(rawBase);
    const why = checkBaseUrl(baseUrl, io.env.ERI_ALLOW_HTTP === "1");
    if (why) {
      warn(msg(lang, "badBaseUrl", { why }));
      return EXIT_USAGE;
    }
    if (!isValidToken(token)) {
      warn(msg(lang, "badToken"));
      return EXIT_AUTH;
    }
    endpoint = { baseUrl, token };
  }

  let models: (ModelInfo | string)[] = [];
  // the server's models, only when it answered now (SPEC §776: a server that is off is not a source)
  let serverUp = false;
  // no network towards the ERI server in this run (asked for, or it did not answer): the Brain, the mirror, remote control
  // and the update notice are left out, so nothing waits and nothing prints an error (SPEC §782)
  const offline = offlineRequested(a.piArgs, io.env);
  let serverDown = offline;
  if (endpoint) {
    // a person who has another source ready does not wait five seconds for a server that may be off or behind a VPN
    const fetched = offline ? null : await fetchModels(endpoint, { fetch: io.fetch, timeoutMs: otherSource(dir, io.env) ? 1500 : undefined });
    if (fetched === "unauthorized") {
      warn(msg(lang, "loginRejected"));
      if (headless) return EXIT_AUTH;
      endpoint = null;
    } else if (fetched === null || fetched === "not_found") {
      models = config.model ? [config.model] : [];
      serverDown = true;
      // nothing saved to fall back on: say it (VPN), not Pi's «No API key» / «Connection error»
      if (!offline) warn(msg(lang, models.length ? "modelsUnreachable" : "noModelsOffline"));
    } else {
      models = fetched;
      serverUp = true;
    }
  }

  // `eri login --local`: a model on this machine or network, no ERI server (Pi's provider `local`)
  const local = config.local;
  seedKeybindings(dir);
  seedSettings(dir);
  const piArgs = [...a.piArgs];
  const sub = isPiSubcommand(piArgs);
  // one session, one profile: a named profile keeps its sessions apart, so `-c`/`--resume` never cross spaces
  if (!sub && profile !== DEFAULT_PROFILE && !io.env.ERI_CODING_AGENT_SESSION_DIR && !piArgs.includes("--session-dir")) piArgs.unshift("--session-dir", join(dir, `sessions-${profile}`));
  const serverStart = endpoint && serverUp ? pickModel(models, config.roles?.execute ?? config.model) : null;
  const sources = { server: endpoint && serverUp ? { models: models.map((m) => (typeof m === "string" ? m : m.id)), start: serverStart } : null, local: local ?? null };
  if (!sub && !isPiUtility(piArgs)) {
    const alias = expandSourceAlias(piArgs, sources, { eriModel: config.model });
    if ("error" in alias) {
      warn(msg(lang, alias.error === "noServer" ? "aliasNoServer" : "aliasNoLocal"));
      return EXIT_USAGE;
    }
    piArgs.splice(0, piArgs.length, ...alias.args);
  }
  if (!sub && mayChooseModel(piArgs)) {
    const pick = chooseStart({
      saved: readSavedDefault(dir),
      ...sources,
      endpoints: listEndpoints(dir, io.env),
      keyed: (p) => hasKey(p, dir, io.env),
    });
    let args = pick.args;
    // nothing else to start with: the server of the last configuration, as before (it may come back, e.g. the VPN)
    if (!pick.source && endpoint && config.model) args = ["--provider", "eri", "--model", config.model];
    else if (!pick.source && !isPiUtility(piArgs)) {
      // no server, no local model, no key: a headless run cannot ask, an interactive one gets Pi's own prompt
      if (headless && !offline) {
        warn(msg(lang, endpoint ? "noModelsOffline" : "needLogin"));
        return EXIT_AUTH;
      }
    }
    if (args.length) piArgs.unshift(...args);
    if (pick.replaced && pick.source) warn(msg(lang, "savedModelUnavailable", { saved: pick.replaced, now: pick.args.slice(1).join(" ") || pick.source }));
  }
  // the themes must be known when Pi starts its terminal, before extensions
  // offer resources: pass their directory as Pi's own --theme
  if (!sub && !piArgs.includes("--no-themes")) piArgs.unshift("--theme", THEMES_DIR);
  // the advisor (SPEC §193, §480): ERI Code's vendored pi-advisor, when the server offers an API model of this person
  // also with no server: an advisor on the person's own API key (`/advisor on PROVIDER/MODEL`), OFF until they turn it on (SPEC §782)
  const advisor = planAdvisor(dir, endpoint ? models : [], io.env, { keyed: (p) => hasKey(p, dir, io.env) });
  if (!sub && advisor?.extension) piArgs.unshift("-e", advisor.extension);

  // an open pipe that never sends anything must not hang `eri -p "prompt"`
  if (!sub && headless && !io.stdin.isTTY && printWithPromptArg(piArgs) && (await settleIdleStdin(io.stdin, Number(io.env.ERI_STDIN_WAIT_MS) || 3000)) === "idle") {
    warn(lang === "it" ? "nessun dato su stdin dopo 3 s: vado avanti senza (con </dev/null non aspetta)" : "no data on stdin after 3s: continuing without it (use </dev/null to skip the wait)");
  }
  const format = headless ? a.outputFormat : undefined;
  if (a.outputFormat && !headless) warn(msg(lang, "outputFormatNeedsPrint"));
  const collector = format === "json" ? new ResultCollector() : null;
  const piArgsFmt = applyOutputFormat(piArgs, format);
  const runPi = <T>(f: () => Promise<T>) => (collector ? captureStdout(process.stdout, (s) => collector.push(s), f) : f());
  const piMain = await loadPiMain(io);
  const { createEriExtension } = await import("@enricof64/eri-pi");
  await runPi(() => piMain(piArgsFmt, {
    extensionFactories: [
      {
        name: "eri-pi",
        factory: createEriExtension({
          endpoint,
          server: io.env.ERI_SERVER ?? config.server ?? null,
          models,
          eriVersion: ERI_VERSION,
          color: a.color,
          lang: a.lang,
          noAnim: a.noAnim,
          access: a.access,
          agentDir: dir,
          workTools: true,
          background: true,
          subagents: true,
          startupNotice: serverDown || noticeOff(io.env, headless, a.piArgs)
            ? undefined
            : () => updateNotice({ lang, current: ERI_VERSION, dir, server: io.env.ERI_SERVER ?? config.server, env: updateEnv(io.env, config), fetch: io.fetch }),
          hooks: true,
          advisor,
          env: io.env,
          sync: serverDown ? null : syncOptions(dir, token, io, config.server, a.ticket),
          // remote control: only a logged-in CLI session in a terminal (never CI / ERI_TOKEN), and only if this machine enabled it
          remote: !serverDown && !headless && !io.envToken && token && (io.env.ERI_SERVER ?? config.server) && readRemoteState(dir).enabled
            ? { server: (io.env.ERI_SERVER ?? config.server)!, token, dir, env: io.env, fetch: io.fetch }
            : null,
          // the Brain is optional: no server or no login = nothing happens. Personal data only when the person turned it
          // on, never in a headless run and never with a token from the environment (CI)
          profile: profile === DEFAULT_PROFILE ? undefined : profile,
          commitTrailers: config.commitTrailers,
          roles: config.roles ?? {},
          brain: endpoint && !serverDown ? { personal: !!config.brainPersonal && !headless && !io.envToken && io.env.ERI_BRAIN_PERSONAL !== "0", ticket: a.ticket, space: workSpace(a.space, io.env, config.space) } : null,
          doctor: () => doctorLines(dir, io.envToken !== null, lang),
          oauth: createEriOAuth({ env: io.env, lang, dir, fetch: io.fetch }),
          refreshModels: endpoint ? undefined : createEriRefreshModels({ dir, fetch: io.fetch }),
        }),
      },
    ],
  }));
  const code = typeof process.exitCode === "number" ? process.exitCode : EXIT_OK;
  if (collector) io.stdout.write(`${JSON.stringify(collector.result(code))}\n`);
  return code;
}
