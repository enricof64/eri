## 789. Desktop apps: a model of this computer and the person's own API keys, with the server off (2026-11-30, branch `track/desktop-local`)

QuERI already works without the ERI server (§776 sources, §777 keys in the system keychain, §780 local endpoint detection and `eri model doctor`, §782 offline mode). The desktop apps do not: ERI Chat / Brain / Note / Task are native shells around pages the server serves, so with the server off there is at most the read-only copy of §765. The phone apps have an on-device model (Gemma 4 E2B, offline rules; `TierRouter.kt`). This section gives the desktop apps the same freedom QuERI has, **reusing the QuERI contract and vocabulary instead of inventing a second one**: the same three sources (`server`, `local`, `api`), the same endpoint detection and context rules, the same keychain rules, the same «price unknown, never free» rule.

Design and plan, plus phase 1 (§789.9). Nothing here changes the ERI server, the ERI Code runner, the Android apps or the iOS app.

### 789.1 What the desktop app is today (read in the code, 2026-11-30)

- **A Tauri v2 shell of the server's pages, not a UI of its own** (`apps/eri-desktop/README.md`, §289): ERI Chat opens `<server>/chat.html`, ERI Brain the dashboard, Note and Task a dashboard section. «There is no code of the chat here: a server update is an app update.» The server address is typed at first run and kept in `config.json`; no address is built in.
- **Remote windows have NO IPC on purpose** (`capabilities/setup.json`: «never add `remote.urls`, or an XSS on the server would get IPC»). Only bundled pages (`ui/setup.html`, `ui/approve.html`, `ui/offline.html`) have a capability, each as narrow as its job.
- **Login** (§208, `auth.rs`): passkeys do not work in the web view, so «Sign in…» runs the server's web login in the system browser and the app receives the oauth2-proxy cookies through a one-shot `127.0.0.1` listener and a 90 s ticket. The cookies live in the web view's data store, with a backup copy in the Keychain / Credential Manager (§764, `session_store.rs`, `keyring`).
- **Server off today** (§765, `offline.rs`): if the server does not answer at start and a copy exists, a bundled window shows the last 40 conversations and the notes, **read only, nothing typed is kept or sent**. With no copy, the window is an error page. There is no way to chat.
- The chat in the page (`mem0-dashboard/js/chat/models.js`) already speaks the three-way vocabulary: `LOCATION = server | local | api` (the same rule as the Android `ModelLocation`), a picker line «Qwen 3.8 27B - locale / Claude Opus 5.5 - API», «Automatico», a paid-model confirmation once per conversation. `local` is documented there as «on-device, the web client has none today». This section is that missing piece for the desktop.

Consequence for the design: **the local chat must be a bundled page of the app, not the server's page.** The server's page cannot be used with the server off, and giving remote pages IPC so that they could talk to localhost would undo the rule above.

### 789.2 Where a request goes (the three sources, one word each)

| Source | Model | Request goes to | Needs |
|---|---|---|---|
| `server` | the models of the person's ERI server (what the web chat lists today, including the server's own BYOK models) | the ERI server, as today, through the server's pages | network, login |
| `local` | llama.cpp / MLX / Ollama / LM Studio / vLLM on this machine, or any OpenAI-compatible URL of the person (another Mac of the network) | `http://127.0.0.1:PORT/v1/chat/completions` | a running server; nothing else |
| `api` | the person's own account: OpenRouter, any OpenAI-compatible service (OpenAI, Mistral, Groq, a proxy), later Anthropic's Messages API | that provider's HTTPS endpoint, from the app's Rust side | an API key in the system keychain |

The indicator is the same everywhere in the UI: **«this computer»** (`local`), **«server»**, **«API»** (the existing `local` / `server` / `api` tags, localised). It is in the window header and on every answer, never only in a menu. A source change is always the person's act: **the app never falls back from one source to another by itself** (in particular never from `local` or `server` to a paid `api`: that would send the text to a third party and spend money without a decision). When the chosen source fails, the page says so and offers the others.

### 789.3 What works with the server off, and what does not

Works (phase 1): a plain chat with a model of the person's choice, several turns, streaming, stop, a system prompt of the person's; the conversation lives in the window and is gone when it closes (a saved list on this computer, with search, is phase 2); for `api`, the token count and the money spent; for `local`, the context warning (§789.6). Image attachments in phase 2 (only when the model says it can see; the local server's `/props` or the provider's model list says so).

**Does not work, and the page says it once in plain words, not as an error:** the Brain (memories, documents/RAG, journal, contacts, calendar), every tool of ERI (mail, home, web search, weather, phone tools, images), the specialist agents, ERI Code (it runs on the server's runner), background jobs, notifications of the server, and the persona's long instructions. A model answering «from the Brain» without it would invent; the local chat therefore has **no** claim of memory and does not call itself «ERI» with the server's persona: its system prompt is the person's own, empty by default, and the header says «Plain model, no Brain».

ERI Code with a local model, and the tools of the machine (read a file, run a command), is **not** this section: QuERI (`eri`) is exactly that, with its own sandbox and policy, and already supports `local` and `api` (§776). The desktop app's role there is to show a button «Open in QuERI» later (phase 3), not to rebuild the agent in a web view.

Server back: the app notices it as the offline window does (§765, «Try again»), and the person goes back to the full chat by one click; nothing of the plain chat is uploaded to the server unless the person exports a conversation on purpose (phase 3, off by default).

### 789.4 Architecture

Rust side (new module `apps/eri-desktop/src-tauri/src/local_model/`, no Tauri types in the pure files so `cargo test` runs without a window system, as `offline.rs` / `session_store.rs` already do):

| File | Job | Reuses |
|---|---|---|
| `probe.rs` | detect endpoints; read the context the server really runs; one tool-call probe (phase 2) | port of `eri-pi/cli/src/local-probe.ts` (§780): same candidate ports (plus **8181**, the recovery kit's llama-server, §772), same strict `/v1/models` parse, same kind detection (`/props`, `/api/version`, `/api/v0/models`, `/version`), same `n_ctx` / `num_ctx` / `max_model_len` rules, same 16384 / 32768 thresholds |
| `sources.rs` | the person's list of sources (`local-models.json` in the app's config folder, 0600): endpoints and API providers WITHOUT any key, the last choice, the per-source price and the month's spend; validation |
| `budget.rs` | the spending caps, read and written in the file shared with `eri budget` (§789.7) | `eri-pi/cli/src/budget.ts` | the field names of `eri model add-endpoint` (`name`, `baseUrl`, `model`, `contextWindow`, `priceIn`, `priceOut`); the same reserved names and name rule |
| `keys.rs` | API keys in the system keychain | `keyring` already in the crate (§764); the `Vault` trait of `session_store.rs`; service `<bundle id>`, key `apikey:<provider>` |
| `chat.rs` | the streaming client: OpenAI-compatible `POST /chat/completions` with `stream: true`, `stream_options.include_usage`; parse of the SSE lines; cancel | `ureq` with rustls and the OS trust store (already used by `auth.rs`), no redirects |
| `mod.rs` | the Tauri commands and the bundled window (label `local`) | the pattern of `offline.rs` (`WebviewUrl::App`, one capability file listing exactly its commands) |

Web side: `ui/local.html`, `local.js`, `local.css`: plain HTML like `offline.html` (no Node project, text only through `textContent`; the model's answer is rendered as text, with markdown in phase 2 through the dashboard's own sanitiser, never as raw HTML).

Why the HTTP is in Rust and not `fetch` in the page: (1) **the key never enters the web view**: the page can write a key and ask «is there one?», never read it; (2) CORS and mixed-content rules of the web view would block a local `http` endpoint or a provider that does not allow browser origins (Anthropic needs a special header, Ollama needs `OLLAMA_ORIGINS`); (3) one place that applies the rules of §789.7.

Streaming to the page: a Tauri `Channel` per turn carrying `{delta}`, `{usage}`, `{done}`, `{error:{kind}}`; `local_stop` cancels. The page never receives a provider's raw error text (it can echo a key prefix); it gets a kind (`unreachable`, `unauthorized`, `rate_limited`, `context_too_small`, `refused`, `server_error`) and the HTTP status.

**Entry points** (all existing places, no menu removed): a new item **«Chat with a model on this computer…»** in the app menu and the tray (every product: Chat, Brain, Note, Task); a button in the offline window and on the setup page («No server? Use a model on this computer»); the first-run page offers it (button «No server? Use a model on this computer», one command `local_open` granted to the offline and setup pages, nothing else) **before** a server address is typed, so the app is usable with no server at all. The quick chat (§518) stays server-only in phase 1.

**Windows/Linux.** The shell is cross-platform and the local window is plain Rust and HTML, so it runs on all three. Keys: macOS Keychain and Windows Credential Manager through `keyring` (§764). **Linux: no secret store in the build today** (the crate has no Linux feature, as §764 says); phase 1 on Linux keeps keys in a 0600 file in the app's data folder and says so in the key screen, exactly the QuERI fallback of §777.1; the Secret Service backend is a later dependency decision, not made here.

**Web (the server's dashboard in a browser).** Not built, on purpose. With the server off the web client does not exist; with the server on it already lists the server's models, including the server's BYOK models. A page served over https asking a browser to reach `http://127.0.0.1` is blocked or prompted differently by each browser, and an API key kept in a browser is worse than one in the system keychain. The phone apps keep their own on-device model. The one useful bridge is a link in the web chat's model picker, **«Use a model on this computer»**, that opens the desktop app's local window through its deep-link scheme (`eri-chat://local`, no data in it) when the app is installed; phase 3.

### 789.5 Choosing the model (`/model`)

- A **source and model picker** in the local window's header, grouped «This computer», «API», in the picker's one-line format of `models.js` («Qwen 3.8 27B - locale», «Claude Sonnet - API»), and the `server` group appears when the server answers, with an action that goes back to the server's chat (the models of the server are listed there, by the page that already does it; this section does not duplicate that menu).
- `/model` typed in the composer opens the same picker (same word as Pi's and QuERI's), `/model local`, `/model api`, `/model NAME` choose directly. The choice is remembered per app in `local-models.json` (`last`), and **a saved `api` choice is never auto-selected at start**: the window opens on the last `local` model if one answers, otherwise on the picker. An `api` model is always picked on purpose in a session.
- **Add a source** in the window: «This computer» (detect, §789.6) and «API key» (provider, key; for an OpenAI-compatible service also a base URL and a model id). Providers in phase 1: OpenRouter (which also reaches Claude, Gemini, Mistral and open models with one key and returns the price of each model), OpenAI-compatible (OpenAI, Mistral, Groq, a company proxy). Anthropic's native Messages API and Google Gemini's are phase 2 (a second small SSE parser each); until then Claude is reachable through OpenRouter, said in the window.

### 789.6 Finding the local endpoint, and the context warning

The same contract as §780, run when the window opens, when «Detect» is pressed, and every 10 s while the picker is open and nothing is configured:

- `GET /v1/models` on `127.0.0.1` ports 8080 (llama-server, `mlx_lm.server`), **8181** (the recovery kit's llama-server), 11434 (Ollama), 1234 (LM Studio), 8000 (vLLM), in parallel, 500 ms timeout each, answers read strictly (a web server that is not a model server is not offered); kind read from the server, not the port. No scan beyond `127.0.0.1`; another machine is typed in by the person (§780.1). No port is opened, no model started or downloaded.
- **Context as the server runs it** (`n_ctx` from `/props`, Ollama's Modelfile `num_ctx` or its default 4096, LM Studio's loaded context, vLLM `max_model_len`; «unknown» when it does not say, never a guess). **Warning** under 16384 (a plain chat with a long conversation truncates silently on the server side without an error: the app says «this server was started with a context of N tokens; long conversations will lose their beginning. Start it with `-c 32768`» in the engine's words, §780.1), a softer note under 32768. The page also **trims by itself**: before every turn the app counts roughly (characters / 3.2, conservative) and drops the oldest turns beyond 75% of the known context, telling the person once per conversation which turns are no longer sent. Unknown context: the app assumes 4096 and says so.
- «Check this model» runs the §780 tool-call probe in phase 2 (it is only needed when tools come into the local window; a plain chat does not need them).

### 789.6a The suggested local model on the Mac (measured by the owner, 2026-11-30)

On the 24 GB Mac the suggested model is **Qwen3.6-35B-A3B UD-IQ3_XXS**: 31.7 tok/s generation, 359 tok/s prefill, 11 s to the first answer at 4k context, 14 GB peak, no swap, quality 4/5 on the recovery task set. Inkling-2-Mini was discarded (2.4 tok/s). The window's Sources panel and the README say it in one line, «needs about 15 GB free, start it when the Mac is idle»; it is a suggestion, never a download or a default that starts anything (§789.10).

### 789.7 Keys, the text that leaves the computer, money

**Keys.** Same rules as §777: stored in the system keychain; never in `local-models.json`, `config.json`, a log, a crash report, argv, an environment variable or the web view; written once from a password field; the page can ask «key present: yes/no» and delete it, never read it; the Rust side logs a provider and a status, never a value or a prefix; the key's format is validated before it is stored (printable ASCII, 8-512 chars). A key that disappears from the keychain is reported as «no key», not as an error. An ad-hoc signed build may trigger the system's «wants to use your confidential information» prompt after an update (§764.1); a Developer ID build does not.

**The text goes only to the chosen model.** One request per turn, to exactly the URL of the chosen source, over HTTPS for `api` (a plain `http` base URL is refused for `api`, accepted for `local` only when the host is `127.0.0.1`/`localhost`/`::1` or a private-network address typed by the person, with the lock-and-warn line «this address is on your network, not this computer»). No redirects followed (so a provider cannot bounce the key elsewhere), no telemetry, no analytics, no title generation by a second model (the title is the first words), no «improve this prompt» call, no fallback request to another source, nothing sent to the ERI server (also not usage). The Brain and personal data are not attached: there is no Brain in this window to attach (§789.3). In phase 1 the conversation is not stored at all. From phase 2 it is stored **only on this computer** (`local-chats.json`, 0600, the same caps as the offline copy: text only, 8 MB, one-click delete; «Sign out» of the server deletes nothing of it because it is not the server's).

**First use of an API source** shows once, per provider: «Every message you send here goes to PROVIDER, a third party, with your own key. ERI does not see it and cannot protect it. It is paid.» and records the consent in `local-models.json`; each new conversation on an `api` model starts with a visible «API · PROVIDER» chip. Same consent idea as the paid-model confirmation of `models.js` and the paid advisor of §782.1.

**Cost and budget.**
- The price comes from, in this order: the person's own field (`priceIn` / `priceOut` per million tokens, as in `eri model add-endpoint`), the provider's model list (OpenRouter returns `pricing` for each model), else «price unknown» (**never «free»**, the §776.2 rule). A `local` model shows «this computer · no cost».
- Cost of a turn = the `usage` the provider returns × the price; if the provider returns no usage, the app estimates from the character count and marks it «≈ estimated». Shown after each answer and as a running total in the header: «≈ $0.0421 this conversation».
- **Limits, off for `local`, mandatory for `api`, ONE setting shared with QuERI.** A per-conversation cap (default **$2**) and a per-month cap per provider (default **$20**), a hard stop. The values live in **`eri-budget.json` in QuERI's agent directory** (`ERI_CODING_AGENT_DIR`, else `~/.eri/agent`; mode 0600, no secret): `{ "version": 1, "per_conversation_usd": 2, "per_month_usd": 20, "providers": { "openrouter": { "per_month_usd": 50 } } }`, `providers` being optional overrides by source id, 0 meaning the person turned that cap off, a missing or damaged file meaning the defaults (never «no caps»). Both sides edit the same file: QuERI with **`eri budget [show]`** and **`eri budget set [--per-conversation N] [--per-month N] [--provider ID]`** (`eri-pi/cli/src/budget.ts`), the desktop window in its «Sources» panel (`local_set_budget`, `local_model/budget.rs`, the same parse rules and ranges 0-100000). A change in one is the value of the other at the next turn. What is NOT shared is the running month total (`local-models.json`, kept by the app, it counts what the app spent). At 80% a warning, at 100% the next turn is refused with the reason and the two ways out (raise the cap, change the source). A model with an unknown price can still be used, but the caps then count turns instead (40 per conversation) and the header says «price unknown». These are guard-rails on the person's own money; the provider's own limits (OpenRouter has a per-key limit) are the real ceiling.
- The server's budget (§480, the server's spending caps) is **not** involved: these are not the server's models.

### 789.8 Experience

First run with no server: setup offers «Use a model on this computer» above «Server address». It detects an endpoint (or says how to start one, with the one-line llama.cpp / Ollama / LM Studio / MLX command, §780.1), the person picks a model, types. With a server configured and answering nothing changes: the app opens the server's chat. With the server not answering at start: the offline copy (if any) is offered as today, **with the new button «Chat with a model on this computer»** beside «Try again». The window is calm and honest: a one-line header «This computer · Qwen 3.8 27B · context 32768 · no Brain», an empty state that says what works and what does not (§789.3) in two lines, no ERI persona. Accessibility and language as the other bundled pages: the English text first, the Italian one by `navigator.language` as `offline.js` does (a catalog entry per string, no machine translation of the model's output). The icon of the app is unchanged; the sidebar has no new section.

### 789.9 Phases (few big PRs)

| PR | Content | Estimate | Needs the Mac? |
|---|---|---|---|
| 1 (this one) | this section | done | no |
| 2 | **Phase 1:** `local_model/` (probe, sources, keys, chat with streaming, caps), the bundled window and its capability, menu/tray/setup/offline entry points, tests of the pure parts; OpenAI-compatible `local` and `api` (OpenRouter, OpenAI-compatible); keys in Keychain / Credential Manager / 0600 file | 2-3 days (the code of this phase: 4 Rust modules, 29 unit tests including loopback servers) | build + run on the Mac, once, when its heavy-job lock is free |
| 3 | **Phase 2:** Anthropic Messages and Gemini adapters, markdown and images in the window, the §780 tool probe and «Check this model», Windows check, conversation list and search, `eri-chat://local` deep link and the web picker link | 3-4 days | Mac + a Windows build |
| 4 | **Phase 3:** the quick chat on a local model, optional export of a conversation to the Brain when the server is back, «Open in QuERI» for ERI Code with a local model, a Linux Secret Service backend if wanted | 2-3 days | Mac |

### 789.10 Not done on purpose

- No model is downloaded or bundled by the app, and none starts by itself; the only thing the app may start is the person's own `llama-server` on their explicit request (§789.13) (the same as QuERI, §776.4; an on-device model like the phones' Gemma is a different product decision: 3-18 GB and an engine per OS).
- No second price table in the app and no list of «good models».
- No agent loop, tools, files or shell in the local window; no Brain, no memory, no ERI persona.
- No fallback between sources, no proxy and no relay through the server, no telemetry.
- No IPC for remote (server) pages, ever (§789.1); no key in the web view.
- No web version.
- No change to the quick chat, the sibling-app links, the updater or the notification code in phase 1.

### 789.11 Decisions (taken by the owner, 2026-11-30)

1. **A separate bundled window.** The server's pages get no IPC; a link from the web picker to the window comes in phase 3.
2. **Spending caps: $2 per conversation and $20 per month per provider, a hard stop by default, editable BOTH in the app and from QuERI (`eri budget`)**: one shared file (§789.7).
3. **First release: OpenRouter and any OpenAI-compatible URL only.** Anthropic's native API and Gemini follow later; Claude is reachable through OpenRouter meanwhile.

### 789.12 Tests and what is verified

Phase 1 unit tests (no network, no window system): parse of the endpoint lists and kinds including look-alikes; context per engine, Ollama's default; source file validation and the reserved names; the key format; that the sources file never contains a key; SSE parsing with split chunks, usage-only final chunk, `[DONE]`, error objects, reasoning fields ignored; trimming to the context; cost from usage, from an estimate, price unknown; caps (including reading the file `eri budget` writes, in `budget.rs` and `budget.test.ts` against the same JSON shape); the capability file lists exactly the window's commands and has no `remote`; refusal of `http` for `api` and of redirects. Not verified until the Mac run: the window, the real Keychain prompt, a real llama.cpp / MLX / Ollama endpoint (Qwen 3.8 on the 24 GB Mac), a real OpenRouter call, Windows and Linux builds.

### 789.13 Phase 2 (this PR): start and stop the person's own llama-server, check a model (2026-11-30, branch `track/desktop-local-p2`)

Requested after the Mac measurements of §789.6a: a model that is not running is the commonest reason the window is empty, and starting `llama-server` by hand with the right flags is the step people get wrong. Phase 2 adds it **without bringing a model or an engine**: the person points the app at a `llama-server` they installed and a `.gguf` they have (Sources panel, «Start a model on this computer»), and presses Start.

- **Contract** (`local_model/launcher.rs`). The program must be an absolute path named `llama-server` (or `.exe`), the model an absolute `.gguf` path, no `..`, context 4096-262144 (default 32768); anything else is refused, so the setting cannot make the app run an arbitrary program. The command line is an argument list, never a shell: `-m MODEL --host 127.0.0.1 --port 8181 -c N --jinja -ngl 99` (loopback only, the recovery kit's port, the chat template of the model). Output goes to `llama-server.log` next to `config.json` (0600); the panel shows its last lines, so «it does not start» has a visible reason.
- **Free-memory check before Start.** About **15 GB** must be free (the suggested model peaks at 14 GB): Linux `MemAvailable`, macOS `vm_stat` (free + inactive + speculative + purgeable pages). Under that, Start refuses with the numbers («3.0 GB free, about 15 GB needed. Start it when the Mac is idle.»); where memory cannot be measured (Windows today) Start refuses too: unknown is not a yes. The panel shows the figure while it is open (every 3 s).
- **Life of the child.** One at a time; stopped by Stop and when the app quits (`RunEvent::Exit`); never touches a server the person started in a terminal (it only stops what it started). States shown plainly: not running, starting (loading the model), running (answers on 8181: «press Detect»), stopped with its exit code.
- **Check this model** (`local_check_model`, on every saved local source): the context the server really runs and the tool-call probe of §780.1 (one tiny non-streaming request with a `ping` tool, fixed prompt, no personal data), told apart as: tool calls work, answers in words (fine for chat), the call comes out as text (start with `--jinja`), bad arguments, refused, unreachable.
- **Not in this PR, still planned:** Anthropic's native API and Gemini (decision 3 of §789.11: first release was OpenRouter and OpenAI-compatible URLs only), images and markdown in the window, a stored conversation list, the `eri-chat://local` deep link and the quick chat on a local model, a Windows memory reading.
- **Tests:** unit tests without network or a real engine for the validation, the command line, both memory parsers, the verdict, the tool-probe reading and a probe against a closed port; a fake `llama-server` shell script (Unix) proves refusal without memory, one child at a time, the log, the permissions of the log and Stop. Not verified: a real `llama-server` with the real model on the Mac (the Mac's heavy-job lock is respected by the person pressing Start only when the machine is idle; the app does not take it), the `vm_stat` reading on a real Mac, Windows.
