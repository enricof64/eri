// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI's `/login` inside the running CLI (internal ticket #48). Without this,
 * Pi's own `/login` is a selector of AI-model providers (Anthropic, OpenAI,
 * Radius, …) — meaningless branding for someone running `eri`, and a dead
 * end before `eri login` has ever been run (the `eri` provider was not even
 * registered yet, so it did not appear there at all).
 *
 * Registering the `eri` provider's `oauth` login (Pi's extension SDK,
 * `ProviderConfig.oauth`) makes `/login` offer «Sign in with ERI» and run the
 * same identity-provider device grant as `eri login` (SPEC §94, eri-pi
 * core/signin.ts) or accept a pasted device token, drawn through Pi's own
 * login dialog instead of eri's terminal prompts (login.ts, used by `eri
 * login` on the command line — unchanged, unaffected).
 *
 * `refreshModels` (same SDK) lets a session started without a login pick up
 * the server's models right after `/login` succeeds, without a restart.
 */
import {
  checkBaseUrl,
  chatModel,
  deviceProviders,
  exchangeIdToken,
  fetchModels,
  isValidToken,
  normalizeBaseUrl,
  pollDeviceToken,
  probeProviders,
  resolveDeviceEndpoints,
  startDeviceFlow,
  type AuthProvider,
  type Lang,
} from "@enricof64/eri-pi";
import type { ProviderConfig } from "@earendil-works/pi-coding-agent";
import { deviceName } from "./login.ts";
import { msg } from "./messages.ts";
import { readConfig, writeConfig, writeToken } from "./store.ts";
import { llmBase } from "./invite.ts";

export interface OAuthLoginDeps {
  env: NodeJS.ProcessEnv;
  lang: Lang;
  dir: string;
  fetch?: typeof fetch;
  sleep?: (ms: number) => Promise<void>;
}

/** Not a real provider id: picking it in the selector means "paste a token" instead. */
const PASTE = "__paste__";

/**
 * The `eri` provider's `oauth.login`: SPEC §94's device grant first, pasting
 * a device token (the dashboard's «Collega l'app») as the fallback — the
 * same two ways in `--no-provider`/the interactive prompt of `eri login`,
 * offered through Pi's own selector and prompt dialogs.
 */
export function createEriOAuth(deps: OAuthLoginDeps): NonNullable<ProviderConfig["oauth"]> {
  const { env, lang, dir } = deps;
  const allowHttp = env.ERI_ALLOW_HTTP === "1";
  const netOpts = { fetch: deps.fetch, allowHttp };

  return {
    name: "ERI",
    async login(callbacks) {
      let server = (env.ERI_SERVER || readConfig(dir).server || "").trim();
      if (!server) server = (await callbacks.onPrompt({ message: msg(lang, "askServer") })).trim();
      if (!server) throw new Error(msg(lang, "noServer"));
      server = normalizeBaseUrl(server);
      const badUrl = checkBaseUrl(server, allowHttp);
      if (badUrl) throw new Error(msg(lang, "badBaseUrl", { why: badUrl }));

      const list = await probeProviders(server, netOpts);
      const offered = Array.isArray(list) ? deviceProviders(list) : [];
      let choice: string | undefined = offered[0]?.id;
      if (offered.length > 0) {
        choice = await callbacks.onSelect({
          message: msg(lang, "providerChoice"),
          options: [...offered.map((p) => ({ id: p.id, label: msg(lang, "providerLabel", { name: p.name }) })), { id: PASTE, label: msg(lang, "pasteOptionLabel") }],
        });
      }

      const token =
        !choice || choice === PASTE
          ? await pasteToken(callbacks, lang)
          : await deviceSignIn(server, offered.find((p) => p.id === choice)!, deps, callbacks, netOpts);

      const baseUrl = llmBase(server);
      writeToken(dir, token);
      writeConfig(dir, { server, baseUrl, model: readConfig(dir).model });
      return { refresh: "", access: token, expires: Date.now() + 100 * 365 * 24 * 3600 * 1000 };
    },
    async refreshToken(credentials) {
      // Device tokens do not rotate through an OAuth refresh grant: `getApiKey`
      // keeps using the one `login()` stored. A revoked token surfaces as 401
      // on the next request, same as it always has for `eri`.
      return credentials;
    },
    getApiKey(credentials) {
      return typeof credentials.access === "string" ? credentials.access : "";
    },
  };
}

async function pasteToken(
  callbacks: { onPrompt(prompt: { message: string; placeholder?: string }): Promise<string> },
  lang: Lang,
): Promise<string> {
  const value = (await callbacks.onPrompt({ message: msg(lang, "askPastedToken") })).trim();
  if (!isValidToken(value)) throw new Error(msg(lang, "badToken"));
  return value;
}

async function deviceSignIn(
  server: string,
  p: AuthProvider,
  deps: OAuthLoginDeps,
  callbacks: {
    onDeviceCode(info: { userCode: string; verificationUri: string; intervalSeconds?: number; expiresInSeconds?: number }): void;
    onProgress?(message: string): void;
  },
  netOpts: { fetch?: typeof fetch; allowHttp: boolean },
): Promise<string> {
  const { lang } = deps;
  const eps = await resolveDeviceEndpoints(p, netOpts);
  const start = eps ? await startDeviceFlow(p, eps, netOpts) : null;
  if (!eps || !start) throw new Error(msg(lang, "providerUnreachable", { name: p.name }));
  callbacks.onDeviceCode({
    userCode: start.userCode,
    verificationUri: start.verificationUriComplete ?? start.verificationUri,
    intervalSeconds: start.interval,
    expiresInSeconds: start.expiresIn,
  });
  callbacks.onProgress?.(msg(lang, "deviceWaiting"));
  const got = await pollDeviceToken(p, eps, start, { ...netOpts, sleep: deps.sleep });
  if ("error" in got) {
    const key = got.error === "expired" ? "deviceExpired" : got.error === "denied" ? "deviceDenied" : "deviceFailed";
    throw new Error(msg(lang, key, { name: p.name }));
  }
  const ex = await exchangeIdToken(server, p.id, got.idToken, { kind: "cli", name: deviceName(deps.env), app: "cli" }, netOpts);
  if ("error" in ex) {
    if (ex.error === "auth.identity_unknown" || ex.error === "auth.group_denied") {
      throw new Error(msg(lang, "identityUnknown", { name: p.name }));
    }
    if (ex.status === 401) throw new Error(msg(lang, "idpRejected", { name: p.name }));
    throw new Error(msg(lang, "exchangeFailed", { code: ex.error }));
  }
  return ex.token;
}

/**
 * `ProviderConfig.refreshModels`: after `/login` succeeds inside a session
 * that started without one (so `eri` had no models to offer yet), pulls the
 * real list from the server the credential just logged in to — no restart.
 */
export function createEriRefreshModels(deps: { dir: string; fetch?: typeof fetch }): NonNullable<ProviderConfig["refreshModels"]> {
  return async (ctx) => {
    const credential = ctx.credential;
    const token = credential && credential.type === "oauth" && typeof credential.access === "string" ? credential.access : undefined;
    const baseUrl = readConfig(deps.dir).baseUrl;
    if (!token || !baseUrl || !ctx.allowNetwork) return [];
    const models = await fetchModels({ baseUrl, token }, { fetch: deps.fetch });
    return Array.isArray(models) ? models.map((m) => chatModel(m)) : [];
  };
}
