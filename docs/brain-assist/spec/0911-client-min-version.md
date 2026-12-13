## 911. Minimum client version, soft (2026-12-13, branch `docs/client-min-version`)

Status: **specification only, nothing implemented.** Implements section 6 of `docs/design/2026-12-05-per-app-releases.md` in its soft form.

The server changes often; the apps (Android via Obtainium and GitHub releases, iOS via TestFlight, desktop) are updated by hand. With several people on one server, an old app against a new server can fail in ways nobody can read. The server therefore **declares the oldest client it still supports**, and an app below it shows a **non-blocking** "update the app" notice. The default compatibility rule does not change: wire changes are additive (§839.1, §842); this is the exception mechanism.

### 911.1 Where it lives and who sets it

- Env `ASSIST_CLIENT_MIN` of brain-assist (instance setting; the operator edits it, never a client). JSON, per app key and platform:
  `{"chat": {"android": {"version": "1.1.8", "code": 123456}, "ios": {"version": "1.1.8"}}, "*": {...}}`.
  App keys are the per-app tag prefixes (`brain`, `chat`, `note`, `task`, `phone`, `messaggi`; desktop products by their name). `"*"` is a fallback for every app. Optional `url` per entry overrides the release link.
- Empty or unset: the feature is **off** (911.5).
- It is bumped by hand, **after** the app that fixes the break has been released, never before.

### 911.2 Wire format

- `GET /v1/me` (authenticated; every app already calls it at start-up) gains `client_min`: the whole declared map, or the key is **absent** when nothing is configured. Sending the whole map keeps the request identical for every client (no new header, no app identity sent).
- The public `GET /v1/about` of mem0-api is **not** extended: an anonymous caller learns nothing new.
- Optionally (phase 2) the same map for the caller's app is repeated as the response header `X-ERI-Client-Min: <version>` so a long-lived client notices it without calling `/v1/me`. The body field stays the source of truth.

### 911.3 Comparison, on the client

- Each client knows its own app key, platform and version. **Android** compares `versionCode` with `code` (monotone and global: `BRAIN_VERSION_OFFSET` + commit count). **iOS and desktop** compare the semver `version` (their build numbers are not comparable). If only one of the two is declared for the platform, use it; a malformed value counts as "not declared".
- Below the minimum: one **banner** or card in the app ("A newer version of this app is needed for this server"), with a button to the release page (the entry's `url`, else the app's own GitHub releases `<app>-v<version>`; the iOS app opens TestFlight). It is **never** a blocking sheet and never stops a request.
- Shown **at most once per session and once per minimum value**: dismissing it stores the dismissed minimum locally; it comes back only if the minimum goes up. It is not repeated on each request, and the failing calls keep their normal error handling.
- Accessible: a text banner, not colour only; strings are catalogue keys with `en` and `it`.

### 911.4 Privacy

The client sends **nothing new**: no version header, no app name, no device data. The comparison is local. (The WebSocket `hello` already carries `app_version`; the server still does not read it for this feature.)

### 911.5 Missing declaration, and switching it off

- Server declares nothing (old server, or env unset): the app shows **no notice**. An old server with a new app and a new server with an old app that has no code for this feature both keep working exactly as today. An unknown app key or platform: no notice.
- Off switch: unset `ASSIST_CLIENT_MIN` (takes effect on the next `/v1/me`). A client-side kill switch in the app settings is not needed.

### 911.6 When a hard 426 is justified

Not implemented here. It is a **per-endpoint, per-case decision**, only when all hold: (1) an endpoint's old request or response shape was **removed or changed in meaning**, so the old app cannot work and may do harm (wrong data written, wrong action approved, money or security effect), (2) a compatible shim is not affordable, (3) the fixing app is already released. Then that endpoint alone answers `426` with `{"code": "client_too_old", "minimum": "<version>", "url": "..."}`, the client shows the same update screen for that feature only, and the SPEC section of the change says so. A mere new feature, a new field, or taste is never a reason.

### 911.7 Tests

- Server: `client_min` absent when unset; parsed and returned when set; invalid JSON logs a warning and counts as unset (the server still starts); `/v1/about` unchanged.
- Client (shared Kotlin, `commonTest`): table of own version against minimum (below, equal, above, absent, malformed, only `version`, only `code`, unknown app); dismiss once per minimum value, shown again when the minimum rises. iOS and desktop reuse the same comparison.
- Manual: set the env above the installed version on a test server, see the banner once; unset it, see none.

### 911.8 Phases (small PRs)

1. Server: `ASSIST_CLIENT_MIN` parser, `client_min` in `/v1/me`, tests, `.env.example`, and this section updated with the real names.
2. Shared Kotlin: model field, pure comparison and dismiss logic with tests; no UI.
3. Android UI: the banner in the shared screens, strings `en`/`it`.
4. iOS (and desktop) UI on the same shared logic; optional `X-ERI-Client-Min` header.
5. Operator doc in `docs/dev/` (when and how to bump it, order: release first).

### 911.9 NOT included

The hard 426 (911.6, criteria only); a blocking sheet; sending the version to the server; a per-user minimum; automatic update or download; telemetry on who is outdated; changing the additive-only default.
