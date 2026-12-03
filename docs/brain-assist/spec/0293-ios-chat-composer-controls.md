## 293. ERI Chat on iOS: composer controls and account sign-in (2026-11-17, branch `feat/ios-chat3-composer-2`)

iOS ERI Chat gets the composer controls of Android and the web, in the shared `:core:chatui` (package `chatui.composer`), opt-in per host (only `:app-ios-chat` turns them on: `rememberChatController(composerPrefs = …)`). Android is untouched.

### 293.1 Contract

- **Model picker**: `GET /v1/models/registry?use=chat`; only `available` models are listed (Android shows the unavailable ones disabled; here nothing the person cannot use is shown). The coloured tag comes from `CodeModelInfo.location()` (local blue, API lilac). The choice is sent as `model` and remembered per conversation (UserDefaults on iOS); a new chat starts from `chat prefs` (default model, thinking default, level).
- **Thinking**: the options come from the answering model's `reasoning_options` (an API model's own values included). A chosen level the model lacks becomes the NEAREST level (web `nearestLevel`), never silently `off`. Sent as `thinking` + `reasoning_level`, also on regenerate. Higher levels on an API model show the cost hint (billed as output).
- **Deep Search**: `mode = deep_research` on the next message only; it turns itself off after sending (SPEC §29).
- **Context ring**: `done.context` / page context through the shared `ContextRing`; «Condense now» = `POST /v1/history/conversations/{id}/condense`, failures mapped from the SPEC §34.2 codes.
- **Cost**: `GET /v1/models/paid/usage?ref=<conversation>` after each answer when the registry has paid models; no new server field. A paid model asks once per conversation (as Android).
- **Account sign-in** (`:core:onboarding`, all apps that pass `oidcApp`): the «Sign in with your account» button is always visible, disabled, with a hint: type the server address / checking / this server offers none. The provider's own button replaces it once the server answers.

### 293.2 Tests and what is verified

Common tests (`ComposerRulesTest`, `ComposerControllerTest`), `:core:chatui:test`, `:core:onboarding` unit tests, `:app-chat:testDebugUnitTest`, iOS klib compile. Simulator (iPhone 17 Pro, en/it, light/dark, fixture): `docs/design/assets/parity/ios/chat/composer-controls-*.webp`, `onboarding-account-signin-*.png`. Taps verified with the XCUITest harness: the model menu (coloured tags), the thinking menu, the ring popover with the cost, and the Pocket ID button appearing after typing a server address (against a loopback fake). NOT verified: a real server, real API models, Condense now on a real chat, the provider sign-in against the real Pocket ID, Deep Search placeholder text (still the plain one).
