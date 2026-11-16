## 140. `eri`'s own `/login`, not Pi's (internal ticket #48, branch `feat/cli-login-branding`)

Before this, typing `/login` inside a running `eri` session (instead of running `eri login` from the shell) reached
Pi's own login dialog: a selector of AI-model providers (Anthropic, OpenAI, Radius, …), none of them ERI, and —
before any `eri login` had ever been run — the `eri` provider was not registered at all yet, so `/login` had
nothing of ERI's to offer.

### 140.1 The fix

The `eri` model provider (`core/src/provider.ts`, id `eri`) now always registers, even before a first login, with
its own `oauth` (Pi's extension SDK, `ProviderConfig.oauth`: `core/src/index.ts`, `EriExtensionOptions.oauth`).
Picking "Sign in with ERI" in Pi's `/login` runs `eri-pi/cli/src/oauth-login.ts`'s `createEriOAuth(...).login()`:
the same identity-provider device grant §94 defines and `eri login` already used
(`probeProviders`/`resolveDeviceEndpoints`/`startDeviceFlow`/`pollDeviceToken`/`exchangeIdToken`, `core/src/signin.ts`,
unchanged), offered through Pi's own device-code and selector dialogs instead of `eri`'s terminal prompts, or
pasting a device token as the fallback (Pi's `onPrompt`). A successful login writes the token and config with the
same `store.ts` (`writeToken`/`writeConfig`) `eri login` writes, so the two paths end up in the same place on disk.

`refreshModels` (same SDK field, `createEriRefreshModels`) is paired with `oauth` only for a session that started
*without* a login (so the provider had no models to offer yet): it re-fetches the server's model list right after
`/login` succeeds, no restart needed. A session that already has an endpoint and models at startup keeps using
those (`refreshModels` passed only when there was no endpoint yet, `cli/src/run.ts`) — giving Pi's provider
composer a `refreshModels` to call eagerly on an already-populated provider raced the CLI's own `--provider
eri --model …` argument against that network refresh and broke `-p` one-shot turns (`Unknown provider "eri"`); kept
out of scope here, since the already-logged-in path never needed it.

### 140.2 Branding: ERI, not Pi, outside the licence credit

Pi is MIT-licensed (`earendil-works/pi`); `eri`'s `--version` and `/doctor` keep a `Pi <version>` line as the
licence credit (unchanged). Every other user-visible surface — the splash header shown every session
(`core/src/header.ts`), the `eri` provider's own display name and `/login` label (now "ERI", not a Pi-style
provider), and `/whoami`/`/doctor`'s own descriptions and output text — names only ERI. Code comments (developer-
facing, not shown to a person running `eri`) still explain things in terms of Pi throughout and are unchanged on
purpose: the ticket is about what a person sees, not about documenting less of how `eri` is built. `eri`'s own
`~/.eri/agent` state/config directory (distinct from a person's own `~/.pi`, env.ts) is unaffected: no path rename,
nothing to migrate.

Tests: `eri-pi/core/test/branding.test.ts` (no `/\bPi\b/` outside the `/doctor` version line, the splash header, the
provider's display name, `/whoami` and `/doctor`'s descriptions and non-version-line output, every `i18n.ts`
string), `eri-pi/cli/test/oauth-login.test.ts` (the device grant and the pasted-token fallback through fake Pi
login callbacks, `refreshModels`), `eri-pi/core/test/header.test.ts`, `eri-pi/core/test/extension.test.ts`
(updated: the splash no longer carries `(Pi …)`). Docs: `docs/guide/modules/eri-cli.md`, `eri-cli.it.md`.

