## 352. In-app Google Messages re-link: the cookie relay (experiment, off by default) (2026-11-18, branch `feat/gmessages-relink-relay`)

§363 tells the owner the Google Messages link has expired. This section lets him re-link
from ERI Messaggi without a computer, **as an experiment, off by default** (Settings ›
Collegamenti › «Ricollegamento nell'app (sperimentale)»). With the switch off, «Ricollega»
only explains the computer route. Not proven end to end (nobody can tap the owner's phone):
see the checklist below.

### 352.1 What the bridge needs (read from the source, not guessed)

`mautrix-gmessages` has ONE login flow, `google`. Its first step is `cookies`: SID, HSID,
OSID (on `messages.google.com`), SSID, APISID, SAPISID required, `__Secure-1PSIDTS` optional,
URL = the Google account chooser. The next step is `display_and_wait` with an emoji, which the
owner taps in Google Messages on the phone. The state we are in (`gm-not-logged-in-can-reauth`)
means the bridge has NO stored cookies, so the cookie step cannot be skipped. Only
`gm-not-logged-in-can-repair` (cookies still stored, pairing lost; v26.10 «re-pair with
existing cookies by just tapping the emoji») goes straight to the emoji, and the relay handles
that and a direct `complete` too. The login to override is passed as `login_id=` on
`login/start/google` (resolved server-side from `whoami`, never returned).

### 352.2 Contract (all owner-only, `scope.primary_only` 403 otherwise)

- `POST /v1/messaging/bridge-relink/start` -> `{flow, step}`; `step` is `cookies`
  (+ `login_url`, `fields`), `emoji` (+ `emoji`) or `done`.
- `POST .../cookies` `{flow, cookies:{}}` or `{flow, raw:"<Cookie header | cURL | JSON>"}` ->
  next step. Only the cookie names the bridge uses are forwarded (the six required, plus
  `__Secure-1PSIDTS`, `-1PAPISID`, `-3PAPISID`, `-1PSID`, `-3PSID`, `-3PSIDTS`); the rest of the
  Google jar is dropped. Missing required names -> 422 `relink.cookies_missing` (names only).
- `POST .../wait` `{flow}` -> `done` or `pending` (long poll <= 80 s; the bridge keeps the step
  running, so the app just asks again). `POST .../cancel` `{flow}` abandons the bridge process.
- Errors are stable codes (`relink.wrong_emoji`, `relink.timeout`, `relink.no_devices`, ...);
  the bridge's own text is never passed on (it can quote Google's answer).
- **Cookie hygiene:** values travel in the request body only, are parsed by hand (no validation
  error can echo them), are never stored, logged or put in an exception message; the test
  `test_relink_full_flow_overrides_the_broken_login_and_leaks_nothing` asserts they appear in no
  response, no log record and no file under the data dir.
- App: a WebView on `login_url` with an emptied, isolated cookie jar; at the first
  `messages.google.com` page it reads the `Cookie` header for `messages.google.com` and
  `accounts.google.com`, empties the jar again (also on leaving), and posts it once. The user
  agent is not spoofed. Fallback in the same screen: «Incolla i cookie» (accepts JSON, cURL or
  a `name=value;` header). On Android those cookies cannot be copied from the phone's browser:
  the paste path needs a computer, and the screen says so.

### 352.3 Known risks (unresolved)

- Google may refuse sign-in in an embedded WebView («browser or app may not be secure»).
- A third party reported `failed to prepare gaia pairing HTTP 401 ... API keys are not
  supported` on v26.09. Not reproducible from the source on `main`/v26.11 (the deployed build
  `3bf5e3ad` was not checked out) nor from the v26.09-v26.11 changelogs: `libgm` builds ONE
  `Authorization: SAPISIDHASH` from `SAPISID` and sends every cookie it was given as cookies;
  there is no `SAPISID1PHASH`/`3PHASH` anywhere in `mautrix/gmessages` or `mautrix/go`. v26.11 fixes a
  different pairing failure (short ephemeral key): upgrading the bridge is advisable.
- **Possible loss of bridged chats.** On completion, if the new pairing's login id differs from
  the old one (the old id is `<email>/<ms>`; v26.10 «potentially more stable ID» may change it),
  the bridge deletes the previous login with a remote logout, and `cleanup_on_logout` is enabled
  for private portals. Back up Synapse/Postgres before the first real re-link.
- Real-device checklist: switch the experiment on; tap «Ricollega»; sign in; the emoji appears;
  tap it in Google Messages › Device pairing; the banner disappears within a minute; the WebView sign-in only hands over once SID, OSID and SAPISID are present; the phone
  stays paired a few days (the WebView jar was cleared, so the browser cannot rotate the cookies).

### 352.4 Tests

Server: fake bridge (`fake.routes`), invented ids; override login, three pasted formats, wrong
emoji, unknown bridge error hides the bridge text, cancel, owner gate. App: `RelinkProblemTest`.
NOT verified: a real Google sign-in, the WebView, the emoji tap, the deployed network path.
