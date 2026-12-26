// SPDX-License-Identifier: MPL-2.0
/**
 * `eri login`: connect eri to an ERI server (SPEC §93.5).
 *
 *   eri login https://assist.example.com        then paste the «Collega l'app» QR
 *                                               text, its sbpair_ code, or a token
 *   eri login --pair 'brain://add-profile?…'    the QR URI carries the server too
 *   eri login --base-url URL --token-stdin      a raw OpenAI-compatible endpoint (M0)
 *
 * A pairing code is exchanged once with `POST {server}/v1/app/pair` for the
 * device token (`sbmcp_…`), the same flow as the phone apps. The token is
 * read from stdin or typed without echo (never argv or env), checked with the
 * server's model list, and only then stored.
 *
 *   eri login https://assist.example.com        «Accedi con <provider>» first, when
 *                                               the server lists one (SPEC §94.6)
 *   eri login --provider pocket-id              straight to that provider
 *   eri login --no-provider                     only the paste, as before
 *
 * Sign-in with the server's identity provider uses the device grant (RFC 8628,
 * apps/eri-cli/core signin.ts): a URL and a code to open on any device, so it works
 * over ssh and in Termux. The provider's `id_token` is exchanged once with
 * `POST {server}/v1/auth/exchange` for the same device token, named
 * `app-<user>-eri-cli-<host>` («Telefoni collegati»). `eri logout` revokes it
 * on the server (`POST /v1/auth/logout`), then forgets it here.
 *
 * A server that cannot be reached at all stops the login with its address, the
 * network error and, on macOS, the «Local Network» hint, never a silent paste.
 */
import { registerCommand } from "./registry.ts";
import { spawn } from "node:child_process";
import { hostname } from "node:os";
import {
  checkBaseUrl,
  deviceProviders,
  exchangeIdToken,
  fetchModels,
  browserCommand,
  isValidToken,
  normalizeBaseUrl,
  pickModel,
  pollDeviceToken,
  probeProviders,
  resolveDeviceEndpoints,
  revokeDeviceToken,
  startDeviceFlow,
  type Lang,
} from "@enricof64/eri-pi/lite";
import type { LoginArgs } from "./args.ts";
import { llmBase, parseInvite } from "./invite.ts";
import { localLogin } from "./local.ts";
import { msg } from "./messages.ts";
import { deleteToken, readConfig, readToken, writeConfig, writeToken } from "./store.ts";

export interface Io {
  stdin: NodeJS.ReadStream;
  stdout: NodeJS.WriteStream;
  stderr: NodeJS.WriteStream;
  env: NodeJS.ProcessEnv;
  fetch?: typeof fetch;
  /** Device-flow polling pause; replaced in tests. */
  sleep?: (ms: number) => Promise<void>;
  /** Opens the provider's page; default: best effort, only on a terminal. */
  openUrl?: (url: string) => void;
  /** Replaced in tests (the macOS hint); default: process.platform. */
  platform?: NodeJS.Platform;
}

/** Exit codes shared with print mode (plan §7.5): 4 = authentication. */
export const EXIT_OK = 0;
export const EXIT_USAGE = 1;
export const EXIT_AUTH = 4;

async function readAll(stream: NodeJS.ReadableStream): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const c of stream) chunks.push(typeof c === "string" ? Buffer.from(c) : (c as Buffer));
  return Buffer.concat(chunks).toString("utf8");
}

/** A line typed on the terminal; with `hidden`, nothing is echoed. */
export function prompt(io: Io, question: string, hidden: boolean): Promise<string> {
  return new Promise((resolve, reject) => {
    const { stdin, stdout } = io;
    stdout.write(question);
    let line = "";
    const wasRaw = stdin.isRaw;
    stdin.setRawMode?.(true);
    stdin.resume();
    stdin.setEncoding("utf8");
    const done = (err?: Error) => {
      stdin.off("data", onData);
      stdin.setRawMode?.(wasRaw ?? false);
      stdin.pause();
      stdout.write("\n");
      if (err) reject(err);
      else resolve(line);
    };
    const onData = (chunk: string) => {
      for (const ch of chunk) {
        if (ch === "\r" || ch === "\n") return done();
        if (ch === "\u0003") return done(Object.assign(new Error("interrupted"), { code: "EINTR" }));
        if (ch === "\u007f" || ch === "\b") {
          if (line.length > 0) {
            line = line.slice(0, -1);
            if (!hidden) stdout.write("\b \b");
          }
          continue;
        }
        if (ch < " ") continue;
        line += ch;
        if (!hidden) stdout.write(ch);
      }
    };
    stdin.on("data", onData);
  });
}

/** `POST {server}/v1/app/pair`: the one-time code for the device token. */
async function redeem(server: string, code: string, io: Io): Promise<string | "invalid" | "limited" | null> {
  try {
    const res = await (io.fetch ?? fetch)(`${server}/v1/app/pair`, {
      method: "POST",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: JSON.stringify({ code }),
      signal: AbortSignal.timeout(15000),
      redirect: "error",
    });
    if (res.status === 404) return "invalid";
    if (res.status === 429) return "limited";
    if (!res.ok) return null;
    const token = ((await res.json()) as { token?: unknown }).token;
    return typeof token === "string" ? token : null;
  } catch {
    return null;
  }
}

export async function login(args: LoginArgs, dir: string, lang: Lang, io: Io): Promise<number> {
  if (args.local) return localLogin(args, dir, lang, io);
  const say = (s: string) => io.stdout.write(`${s}\n`);
  const fail = (s: string, code = EXIT_USAGE) => {
    io.stderr.write(`eri: ${s}\n`);
    return code;
  };
  const allowHttp = io.env.ERI_ALLOW_HTTP === "1";
  const interactive = !args.tokenStdin && !!io.stdin.isTTY;
  const previous = readConfig(dir);
  const raw = !!args.baseUrl;

  // what the person pasted: from --pair, else stdin / a hidden prompt (asked after the server)
  let invite = args.pair ? parseInvite(args.pair) : null;
  let server = raw ? undefined : (args.server ?? invite?.server ?? io.env.ERI_SERVER ?? previous.server);
  if (!raw && !server && interactive) server = (await prompt(io, msg(lang, "askServer"), false)).trim() || undefined;
  // SPEC §94.6: the server's identity provider first, the paste as before
  let signedIn: string | undefined;
  if (args.provider && (raw || invite || args.tokenStdin || args.noProvider)) return fail(msg(lang, "providerNeedsServer"));
  if (args.provider && !server) return fail(msg(lang, "noServer"));
  if (!raw && !invite && !args.tokenStdin && !args.noProvider && server && (interactive || args.provider)) {
    const s = normalizeBaseUrl(server);
    const why = checkBaseUrl(s, allowHttp);
    if (why) return fail(msg(lang, "badBaseUrl", { why }));
    const got = await signIn(s, args, lang, io, allowHttp);
    if (typeof got === "number") return got;
    signedIn = got ?? undefined;
  }
  if (!invite && !signedIn) {
    const text = interactive ? await prompt(io, msg(lang, "askInvite"), true) : await readAll(io.stdin);
    invite = parseInvite(text);
    if (!raw && !server) server = invite.server;
  }
  if (!raw && !server) return fail(msg(lang, "noServer"));

  let baseUrl: string;
  if (raw) {
    baseUrl = normalizeBaseUrl(args.baseUrl!);
    const why = checkBaseUrl(baseUrl, allowHttp);
    if (why) return fail(msg(lang, "badBaseUrl", { why }));
  } else {
    server = normalizeBaseUrl(server!);
    const why = checkBaseUrl(server, allowHttp);
    if (why) return fail(msg(lang, "badBaseUrl", { why }));
    baseUrl = llmBase(server);
  }

  let token = signedIn ?? invite?.token;
  if (!signedIn && invite?.code) {
    if (raw) return fail(msg(lang, "pairNeedsServer"));
    const got = await redeem(server!, invite.code, io);
    if (got === "invalid") return fail(msg(lang, "pairInvalid"), EXIT_AUTH);
    if (got === "limited") return fail(msg(lang, "pairLimited"), EXIT_AUTH);
    if (got === null) return fail(msg(lang, "unreachable", { url: `${server}/v1/app/pair` }));
    token = got;
  }
  if (!token) return fail(msg(lang, "noToken"), EXIT_AUTH);
  if (!isValidToken(token)) return fail(msg(lang, "badToken"), EXIT_AUTH);

  const host = new URL(server ?? baseUrl).host;
  const model = args.model ?? previous.model;
  if (!args.verify) {
    writeToken(dir, token);
    writeConfig(dir, { server, baseUrl, model });
    say(msg(lang, "loggedInUnverified", { host }));
    return EXIT_OK;
  }
  const models = await fetchModels({ baseUrl, token }, { fetch: io.fetch });
  if (models === "unauthorized") return fail(msg(lang, raw ? "unauthorized" : "notForCode"), EXIT_AUTH);
  if (models === "not_found") return fail(msg(lang, raw ? "unreachable" : "localDisabled", { url: `${baseUrl}/models` }));
  if (models === null) return fail(msg(lang, "unreachable", { url: `${baseUrl}/models` }));
  const first = pickModel(models, model);
  if (!first) return fail(msg(lang, "noModels"), EXIT_AUTH);
  writeToken(dir, token);
  writeConfig(dir, { server, baseUrl, model: first });
  say(msg(lang, "loggedIn", { host, n: models.length, model: first }));
  return EXIT_OK;
}

/** The device name the server puts in the token name: `app-<user>-eri-cli-<this>`. */
export function deviceName(env: NodeJS.ProcessEnv, host = hostname()): string {
  const h = (env.ERI_DEVICE_NAME || host || "").trim();
  // Termux reports «localhost»: a name that says nothing in «Telefoni collegati»
  if (!h || h === "localhost") return env.TERMUX_VERSION ? "termux" : h || "terminal";
  return h;
}

/** Opens `url` in a browser when there plainly is one; silent otherwise (ssh, CI). */
function openBestEffort(url: string, io: Io): void {
  if (io.openUrl) return io.openUrl(url);
  if (!io.stdout.isTTY || io.env.ERI_NO_BROWSER === "1") return;
  try {
    if (new URL(url).protocol !== "https:") return;
  } catch {
    return;
  }
  const open = browserCommand(url, process.platform, io.env);
  if (!open) return;
  try {
    const child = spawn(open.cmd, open.args, { stdio: "ignore", detached: true, windowsHide: true });
    child.on("error", () => {});
    child.unref();
  } catch {
    // no browser: the URL is on screen anyway
  }
}

/**
 * «Accedi con <provider>» (SPEC §94.6): the device token, an exit code, or
 * null to go on with the paste (no provider, or the person chose to paste).
 */
async function signIn(server: string, args: LoginArgs, lang: Lang, io: Io, allowHttp: boolean): Promise<string | number | null> {
  const say = (s: string) => io.stdout.write(`${s}\n`);
  const fail = (s: string, code = EXIT_USAGE) => {
    io.stderr.write(`eri: ${s}\n`);
    return code;
  };
  const o = { fetch: io.fetch, allowHttp };
  const list = await probeProviders(server, o);
  if (!Array.isArray(list)) {
    // never a silent paste: say where, why, and (macOS) the permission that blocks it
    const url = `${server}/v1/auth/providers`;
    io.stderr.write(`eri: ${msg(lang, "serverUnreachable", { url, why: list.code ? ` (${list.code})` : "" })}\n`);
    if ((io.platform ?? process.platform) === "darwin" && (list.code === "EHOSTUNREACH" || list.code === "ENETUNREACH")) {
      io.stderr.write(`eri: ${msg(lang, "macLocalNetwork")}\n`);
    }
    return EXIT_USAGE;
  }
  const offered = deviceProviders(list);
  let p = offered[0];
  if (args.provider) {
    p = offered.find((x) => x.id === args.provider)!;
    if (!p) return fail(msg(lang, "providerUnknown", { id: args.provider, ids: offered.map((x) => x.id).join(", ") || "-" }));
  } else {
    if (!offered.length) return null;
    say(msg(lang, "providerChoice"));
    offered.forEach((x, i) => say(msg(lang, "providerOption", { n: i + 1, name: x.name })));
    say(msg(lang, "pasteOption", { n: offered.length + 1 }));
    const ans = (await prompt(io, msg(lang, "askChoice"), false)).trim();
    const n = ans === "" ? 1 : Number(ans);
    if (n === offered.length + 1) return null;
    if (!Number.isInteger(n) || n < 1 || n > offered.length) return fail(msg(lang, "badChoice", { choice: ans }));
    p = offered[n - 1];
  }
  const eps = await resolveDeviceEndpoints(p, o);
  const start = eps ? await startDeviceFlow(p, eps, o) : null;
  if (!eps || !start) return fail(msg(lang, "providerUnreachable", { name: p.name }));
  const url = start.verificationUriComplete ?? start.verificationUri;
  say(msg(lang, "deviceOpen", { url, name: p.name }));
  say(msg(lang, "deviceCode", { code: start.userCode }));
  say(msg(lang, "deviceWaiting"));
  openBestEffort(url, io);
  const got = await pollDeviceToken(p, eps, start, { ...o, sleep: io.sleep });
  if ("error" in got) {
    const key = got.error === "expired" ? "deviceExpired" : got.error === "denied" ? "deviceDenied" : "deviceFailed";
    return fail(msg(lang, key, { name: p.name }), EXIT_AUTH);
  }
  const ex = await exchangeIdToken(server, p.id, got.idToken, { kind: "cli", name: deviceName(io.env), app: "cli" }, o);
  if ("error" in ex) {
    if (ex.status === 0 || ex.status >= 500) return fail(msg(lang, "unreachable", { url: `${server}/v1/auth/exchange` }));
    if (ex.error === "auth.identity_unknown" || ex.error === "auth.group_denied") {
      return fail(msg(lang, "identityUnknown", { name: p.name }), EXIT_AUTH);
    }
    if (ex.status === 429) return fail(msg(lang, "pairLimited"), EXIT_AUTH);
    if (ex.status === 401) return fail(msg(lang, "idpRejected", { name: p.name }), EXIT_AUTH);
    return fail(msg(lang, "exchangeFailed", { code: ex.error }), EXIT_AUTH);
  }
  say(msg(lang, "signedIn", { name: ex.name }));
  return ex.token;
}

/**
 * Revokes the device token on the server it came from (best effort, 5 s),
 * then forgets it here: an unreachable server never keeps a token on disk.
 */
export async function logout(dir: string, lang: Lang, io: Io): Promise<number> {
  const say = (s: string) => io.stdout.write(`${s}\n`);
  const token = readToken(dir);
  const server = readConfig(dir).server;
  if (token && server && isValidToken(token) && !checkBaseUrl(server, io.env.ERI_ALLOW_HTTP === "1")) {
    const host = new URL(server).host;
    const r = await revokeDeviceToken(server, token, { fetch: io.fetch });
    say(msg(lang, r === "revoked" ? "revokedOnServer" : r === "invalid" ? "alreadyRevoked" : "revokeUnreachable", { host }));
  }
  say(msg(lang, deleteToken(dir) ? "loggedOut" : "notLoggedIn"));
  return EXIT_OK;
}

// registered here, read by args.ts, completion.ts and subhelp.ts (SPEC §791)
registerCommand({
  name: "login",
  order: 0,
  desc: "connect to an ERI server",
  flags: [{ name: "--provider", value: true }, { name: "--no-provider" }, { name: "--pair", value: true }, { name: "--model", value: true }, { name: "--base-url", value: true }, { name: "--token-stdin" }, { name: "--no-verify" }, { name: "--local" }],
  help: {
    it: `uso: eri login [SERVER] [--provider ID|--no-provider] [--pair CODICE|QR] [--model ID] [--token-stdin] [--no-verify]
       eri login --local [--base-url URL] [--model ID]
  Collega eri a un server ERI, o a un modello locale (--local: llama.cpp, MLX, Ollama… senza server né token; senza --base-url cerca quello in esecuzione). Vedi \`eri --help\`.`,
    en: `usage: eri login [SERVER] [--provider ID|--no-provider] [--pair CODE|QR] [--model ID] [--token-stdin] [--no-verify]
       eri login --local [--base-url URL] [--model ID]
  Connect eri to an ERI server, or to a local model (--local: llama.cpp, Ollama… no server, no token). See \`eri --help\`.`,
  },
  parse: ({ argv, i, out, valueOf }) => {
    const a = argv[i];
    const login = (out.login ??= { tokenStdin: false, verify: true });
    const opt = (["--base-url", "--model", "--pair", "--provider"] as const)
      .map((name) => [name, valueOf(name)] as const)
      .find(([, v]) => v !== null);
    if (opt) {
      const [name, [v, n]] = opt as [string, [string | undefined, number]];
      if (!v) out.error ??= `${name} VALUE`;
      else if (name === "--base-url") login.baseUrl = v;
      else if (name === "--model") login.model = v;
      else if (name === "--provider") login.provider = v;
      else login.pair = v;
      return n;
    }
    if (a === "--token-stdin") login.tokenStdin = true;
    else if (a === "--no-verify") login.verify = false;
    else if (a === "--no-provider") login.noProvider = true;
    else if (a === "--local") login.local = true;
    else if (!a.startsWith("-") && !login.server) login.server = a;
    else out.error ??= a;
    return 1;
  },
  finish: (out) => {
    out.login ??= { tokenStdin: false, verify: true };
  },
});

registerCommand({
  name: "logout",
  order: 1,
  desc: "revoke the token and forget it",
  help: {
    it: `uso: eri logout
  Revoca l'accesso sul server e lo dimentica qui.`,
    en: `usage: eri logout
  Revoke the token on the server and forget it here.`,
  },
  parse: ({ argv, i, out }) => {
    out.error ??= argv[i];
    return 1;
  },
});
