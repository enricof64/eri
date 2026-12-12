## 838. The secure setup card: configure a connector by talking, with no secret in the model's reach (2026-12-03, branch `feat/secret-card-server`)

Design: `docs/design/2026-11-17-conversational-setup.md` §9-§14. **Flag `SECRET_CARD`, default OFF**: with it off the tool is not offered and
every route below answers 404. This section is the server half (phase 1a); the clients draw the card in 1b.

### 838.1 Contract

- **Tool `request_connector_setup(connector_id, prefill?)`**, offered only with the flag on AND to a client that declared `cards: ["secret"]`
  in its `hello` (added last: the tool block is constant per client, so the prompt cache holds). It stores a card row and **ends the turn**
  like `ask_user`. The result is a constant sentence; the card's `{id, nonce, kind, connector}` goes to the client in `done.secret_card` and
  in the message metadata (`meta.secret_card`), never in the tool result and never replayed to the model. Refused in a temporary chat
  (1b brings an in-memory row), without a conversation, and for a client that cannot draw it.
- **`prefill` is non-secret only.** A field the connector marks secret is refused, and so is any value `project_local.redact` would change.
- **Routes** (`assist/secret_card_routes.py`, the person's own interactive session, `secret_card.require_person`, the rule of the email card):
  `GET /v1/secret-cards/{id}` (schema from the connector catalogue; secret fields only `is_set`; never the nonce, never a value),
  `POST …/save {nonce, values}`, `POST …/cancel {nonce}`. Bodies are read by hand (no FastAPI 422 echo), capped at 64 KiB; nginx has a
  location of its own for them.
- **Save** claims the card atomically (`open → saving`), forwards the values to mem0-api `POST /v1/users/{id}/services/{service}/connect`
  (shared connectors: `POST /v1/services/{service}/connect`, administrator only), keeps only the closed outcome on the row, and clears the
  nonce on success. A failed check leaves the card open for up to 3 tries. A blank secret field is not sent (mem0-api keeps the stored one).
- **mem0-api `…/connect`** validates, merges with the stored row, runs the connector's own probe (`probe`/`probe_ok`, or `check` for protocol
  connectors) against the address of THIS request through the connector SSRF guard, and **saves sealed only when the check passes**
  (`saved_unverified` when the connector has no test). The answer is `{status, count?}`: `status` is one of `connected, auth_failed,
  unreachable, wrong_url, blocked, timeout, failed, saved_unverified`; `count` is an integer from the connector's optional
  `probe_summary(status, body)` (Paperless: the document count), never text from the remote server.
- **The next turn.** The client sends a normal text message with `secret_card_id`; the server replaces the text with a note built from the
  card row (`[setup] paperless: connected, 412 items found.`), once per card, only for the card's owner.

### 838.2 Who may save

The person, for their own per-person connectors, from an interactive session (`web:<user>` with identity `oidc`, or an `app-<user>-…` device).
Refused: agent and MCP tokens, `eri-cli` tokens (QuERI has its own route, a later PR), the service token, a work space, a shared chat, the LAN
break-glass, another person's card (404, the same as an unknown id). A shared connector's card is `readonly` for a member and saved only by
an administrator.

On a quickstart install the owner chats through the LAN identity (`ASSIST_LAN_IDENTITY=1`, set by `install.sh` only while every port is
loopback): that identity is refused here, and the tool answers with an explicit instruction (paste the key in Settings → Connected modules,
or enable the `auth` profile and sign in), never with the mail card's wording. `SECRET_CARD` is not turned on by the installer: the card
cannot be used without a sign-in. Test: `brain-assist/tests/test_secret_card.py::test_lan_identity_gets_a_clear_refusal_not_a_card`.

### 838.3 What is stored

The card row: id, person, conversation, connector, instance, the non-secret prefill, state, tries, outcome code and count, timestamps, and the
nonce until it is spent. **No value the person typed is ever written here**, in a log, in the history, in the audit rows (key names only) or in
a response. `tests/test_secret_card.py` and `mem0-api/tests/test_secret_connect.py` type a canary and scan the model requests, the WebSocket
frames, the history, the card store, the logs and every outbound call but the one connect.

### 838.4 Not in this phase

The web and app cards, the Settings chat, the mailbox in a temporary chat, the QuERI `/secret` route and ERI Code's `project_secret`. Rollback:
`SECRET_CARD` off (or unset); nothing else changes, the existing Settings screens, the mailbox wizard and `PATCH` are untouched.

### 838.5 The Settings chat (phase 1c)

A temporary chat (§713) opened with `hello {ephemeral: true, setup: true, cards: ["secret"]}`. `cards` is honoured in a temporary chat for `secret`
only (the email card stays refused). A setup session has a **closed toolset**: `setup_status` (one line per connector, or the fields of one, which are
secret and which are already set; never a value) and `request_connector_setup`; nothing else of ERI is reachable, and with the flag off the toolset is
empty. The card row of a temporary chat lives in an **in-memory** SQLite connection: it never touches the disk, dies with the process or after its TTL,
and the chat is not recorded. The user message of every setup turn carries `SETUP_BLOCK`. `ready.features` lists `secret_card` when the flag is on, so the
client can say it is off. The follow-up turn (`secret_card_id`) works the same. Web: Settings → Connections → «Setup chat» (`js/chat/setup-chat.js`); the
transcript lives in the DOM only and «End and clear» closes the socket.

### 838.6 The eri CLI (QuERI): `/secret` and `request_secret` (phase 2)

There is no card in a terminal, so the person types into a **masked prompt the CLI reads itself**: `core/src/secret-input.ts` is a pure state machine over the
raw terminal data (paste, Backspace, Enter, Esc/Ctrl-C), driven through Pi's `onTerminalInput` which **consumes every key**, so neither the editor nor the
session ever sees the value; only `*` is shown. `/secret <service>` runs the flow by itself; the tool `request_secret(connector, prefill?)` (offered only when the
server answered the probe `GET /v1/code/cli/secret`, and asked for approval by the policy on every call) runs the same flow for the model, which receives **one
line** built from the server's closed outcome («paperless: connected, 412 items found»), never a value and never server text.

Server (`assist/code/cli_secret.py`): `POST /v1/code/cli/secret/cards`, `GET …/cards/{id}`, `POST …/cards/{id}/save`. Same machinery as the web card (row, nonce,
single use, verify-then-save at mem0-api, closed outcome) with these differences: the caller must be a **CLI device token** (the web routes refuse those), personal
space only, **personal connectors only** (a shared one says «use the dashboard»), the row is **memory only**, 10 requests a minute per token, and it is off
unless `SECRET_CARD=1` and `CODE_CLI_SECRET=1`. Honest limit: software running as the person can read the device token and call the routes (a terminal cannot
be made safe from its own user); the guarantee is that the model's tools and transcript never receive the value.

Not here: project secrets (`request_secret` for a variable of a project), which need the per-project store of the ERI Code phase.

### 838.7 ERI Code project secrets: the testable core (phase 3, first slice)

`code-runner/code_runner/project_secrets.py` is the part of `project_secret` (design §13.2-§13.3) that can be proven in isolation: variable names
(`^[A-Z][A-Z0-9_]{1,63}$` minus the names that change how a process starts: `PATH`, `LD_*`, `PYTHONPATH`, `NODE_OPTIONS`, `GIT_SSH_COMMAND`, proxies...),
a per-project sealed store (AES-GCM bound to project and name, key from `CODE_SECRETS_KEY_FILE`; **no key, no write**), the optional `.env*` file target
(directly in the worktree root, canonical, never a symlink, written only when `git check-ignore` says it is ignored, or after the person approved adding it
to `.gitignore`), the per-session **scrubber** (plain, base64, URL, JSON and hex forms, values under 8 characters refused) and `run_with_secret` (the named
secrets reach ONE approved command's environment; stdout and stderr come back scrubbed). `cryptography` is added to code-runner's requirements and lock.

**Not wired yet** (stated plainly): the engine tool the model calls, the card in the ERI Code UI with the trusted header, the approval text, and the
scrubbing of `read_file` and tool logs on the runner's own paths. Until they are, nothing in ERI Code calls this module.

### 838.8 Level 2: deterministic discovery (phase 4)

The model never reads the host. `./install.sh --discover [--root PATH]` runs `install/discover.py`, a one-shot stdlib program that lists containers and
networks with two fixed `docker` calls (`ps`, `network ls`: never `inspect`, `exec`, logs, environment or labels) and **folder names** to depth 3 under ONE root
the person picks, and writes a 0600 JSON `discovery/1`: `os_profile` (unraid, linux, macos, wsl), containers (`name`, `image_known`, `state`, `ports`, `networks`),
networks, folders, `omitted` (a count) and `candidates` (connector, `http://<container>:<port>`). It never opens a file. `image_known` is a lookup in the table built
from the connector files (`images` and `default_port` on each connector; not serialised in the catalogue): an unknown image becomes `null`. A folder or container
name that matches the denylist (`.env*`, `.ssh`, `*key*`, `*secret*`, `*token*`, `*credential*`, `*.pem`, `*backup*`, `*.sql*`, `etc`...) or is not plain text is
omitted and counted. APFS and Windows paths compare case-insensitively; symlinks are never followed.

brain-assist (`assist/discovery.py`, routes `GET|POST|DELETE /v1/setup/discovery`, the person's own interactive session, memory only, one hour): the file is
validated STRICTLY (an unknown key, wrong type or oversize value refuses the whole file, with no echo), then given to the Settings chat only through the tool
`setup_discovery(what: candidates|containers|folders)`, which appears in the closed toolset only after a file is loaded and returns one wrapped data block. A
candidate's URL becomes the `prefill` of a card; the person confirms it there. **Cloud confirmation:** when the chat model's endpoint is not on this network
(`SETUP_CHAT_MODEL_LOCAL` overrides the guess; a LiteLLM that forwards to a cloud provider cannot be seen from here), loading answers 409 until the person
confirms, naming the endpoint and what will be sent.

Not built: Level 3, and the helper's use of the restricted docker proxy on hosts where the plain `docker` CLI is not allowed.

### 838.9 ERI Code: the project-secret card, wired (phase 3)

Off unless `CODE_PROJECT_SECRETS=1` on code-runner (and `SECRET_CARD=1` on brain-assist). Two engine tools, `request_project_secret(name, purpose)` and
`run_with_secret(command, names)`, are added to the session's `--tools` (`engine.secret_tools`) and registered by the sandbox gate extension
(`eri-pi/core/src/runner/gate.ts`); like the forge and graph tools they ask the RUNNER through `ctx.ui.input("eri.secret", …)` and get one text back.

- **request:** the runner validates the name (`project_secrets.valid_name`: upper-case identifier, no process-changing variable), refuses before asking when
  there is no `CODE_SECRETS_KEY_FILE`, and emits `secret_pending {request_id, name, purpose, project}` (never a value). Clients draw the card (web:
  `js/chat/code-secret-ui.js`, a trusted header built from constants plus the name, the purpose as plain text). The person's value goes
  `POST /v1/code/sessions/{sid}/secrets/{request}` (brain-assist: the person's own interactive session, the session's own owner, no work space, body read
  by hand, own nginx location with no access log) → `POST /sessions/{sid}/secrets/{request}` on the runner (body read by hand) → the sealed per-project
  store and the session's scrubber. The engine receives «Saved NAME … you cannot read it», or «not saved».
- **run:** the runner asks the owner's phone with the exact command and the NAMES (`_ask_owner`, never remembered; plan mode refuses), then executes it
  inside the session's sandbox container with `docker exec -e NAME` (the docker CLI reads each value from ITS OWN environment: nothing in an argument list),
  and returns stdout and stderr scrubbed and capped. A command's output never carries a value in the plain, base64, URL, JSON or hex forms.
- **scrub everything else:** with the flag on the gate scrubs EVERY tool result through the runner (`op scrub`) before the model reads it, so a file the
  approved command wrote or a log it left cannot leak a value. A runner that cannot answer leaves the text unchanged (stated limit).
- **Gating:** board children and work-space sessions are refused; the tools exist only in sessions of an owner (`CODE_OWNERS`) because only those sessions
  exist; a normal chat has no such tool.

Not built: the optional `.env*` file target on the card (the helper exists, `project_secrets.write_env_var`), Android and iOS rendering of the card (now built: §838.12).

### 838.10 Level 3: typed host changes, proposed by the chat, approved by the administrator, applied by a command the person types (phase 5)

Off unless `SETUP_HOST_CHANGES=1`; offered only to an **administrator**, only after a **discovery file** is loaded (its networks and its root are the only
network names and the only folder a proposal may name). **No privileged container exists and nothing on the host listens:** the chat cannot touch the host at
all. The tool `propose_host_change(kind, params)` stores a typed proposal (`assist/hostchanges.py`: closed parameters per kind, the exact preview, a rollback
line); the administrator approves it on its card in the Settings chat (`GET /v1/setup/host-changes`, `POST …/{id}/approve|reject`); `GET …/changeset` exports
the approved ones as a JSON file valid for 30 minutes; the person applies it with `./install.sh --apply-changes FILE`, which loads the SAME `hostchanges.py`,
re-validates every proposal, prints the diff again and asks a second yes.

Implemented kinds: `add_bind_mount` (read-only, into `mem0-ingest`, source inside the discovery root, denylist applied), `attach_network` (an existing network
found by discovery; never `host`), `set_env_nonsecret` (a short allow-list of settings; a secret-class key or a value that looks secret is refused),
`publish_port` (`mem0-dashboard` only, 127.0.0.1 unless `lan` is set, host port ≥ 1024), `enable_profile` (`search`, `calendar`, `convert`, `rerank`; never a
host profile), `create_path` (a folder inside the root), `recreate_service` and `pull_image` (one named ERI service; the argv is fixed:
`docker compose up -d S` / `docker compose pull S`). Not offered yet (refused as `kind.not_implemented`): `add_healthcheck`, `create_named_volume`,
`add_proxy_route`, `enable_jobs_timer`. The only compose file ever written is `docker-compose.override.yml`, rendered from a state kept in its own header (apply
twice is a no-op; a file edited by hand, or not written by ERI, is refused untouched); `.env` only gets a `COMPOSE_PROFILES` entry.

Deviation from the first design (§19.2): instead of an ephemeral broker container with a TTL, the **host-side command is the broker** and the TTL is the
change set's 30 minutes. It removes the standing privileged component; the cost is that the person types one command. The red banner is shown in the Settings
chat while proposals are open; a banner on every dashboard page is not built.

### 838.11 Android and iOS: the shared core of the card (phase 6, first slice)

`:core:chatui` (`commonMain`, package `chatui.secretcard`): `SecretCardState.kt`, the PURE part of the card for both apps, mirrored from the web card and covered by
`commonTest/.../SecretCardStateTest.kt`: the id/nonce shape check, the field list from the server's card view, the form that sends only filled fields (a blank secret
means «keep»), wipes every value when the request body is built, never prints a value, and refuses Save unless the card is open; the closed outcome vocabulary; an
http(s)-only docs link. **Built since in §838.12 (was not built here):** the Compose view, the iOS host, the socket `hello` that declares `cards: ["secret"]`, reading `done.secret_card` /
`meta.secret_card` into the message model, and the API calls (`GET/POST /v1/secret-cards/{id}[/save|/cancel]`). The rules for those, from the design: the value never in
`rememberSaveable`, a saved-instance-state bundle or a view-model that survives a configuration change; `FLAG_SECURE` and a password input type with autofill and the IME's
learning off on Android; secure text entry and no snapshot on iOS; the follow-up turn carries only `secret_card_id`. This slice was written WITHOUT a JDK or Gradle on the
machine: it has not been compiled, and the CI build is the first compiler it meets.

### 838.12 The card in ERI Chat (Android and iOS, shared Kotlin)

The apps draw the card natively and declare `cards: ["mail", "secret"]` (Android's `MainActivity` hello; `ChatHost` for iOS and desktop, only when the host has a `SecretCardRegistry`). Declaring `secret` also makes the server use the card path for a share link's password and result (§863), so the app draws all three kinds: `connector_setup`, `share_password`, `share_result`; any other kind is never drawn.

- **Wire.** `done.secret_card` and the stored message's `secret_card` (`{id, nonce, kind, connector}`) decode into `SecretCardWire` (`:core:model`, `shared.secretcard`); `UiMessage.secretCard` carries it only when the ids are well formed and the kind is drawable. `SecretCardsHttp` (`:core:network`) calls `GET /v1/secret-cards/{id}`, `POST …/save`, `POST …/cancel`; `/v1/secret-cards` never carries the work-space header. A refusal is reported by its code only; the response body is never copied into an error.
- **Where a value lives.** In the field's own text, held by `SecretCardForm` inside `SecretCardController` (a plain holder, never `rememberSaveable`, never a saved-instance-state bundle), then in the one request body. `toBody()` wipes the form as it builds the request; a failed check keeps only the non-secret values (the address), so the key is typed again; a card that leaves the screen wipes its form (`DisposableEffect`), and the registry is `remember`ed by the screen, NOT held by a view-model (§838.11 rule: no typed value survives a configuration change, so a rotation drops what was typed). Nothing is logged, shown in a notification or put in the conversation.
- **Screen security.** While a card is on screen the window is `FLAG_SECURE` on Android (`WindowSecureScreen`, counted): no screenshot, no recording, a blank recents thumbnail, which also covers a locked screen's preview. iOS: the hook `LocalSecureScreen` exists but the SwiftUI host provides none yet (no snapshot protection there; see «not verified»).
- **The next turn.** When the person's Save or «Not now» leaves the card final, the host sends ONE turn with an empty text and `secret_card_id`; the server writes the note from the card row (§838.1). The bubble says «Done in the card.» (en/it). A card found already final, and a share result, ask for no turn. Never queued offline and never kept in the outbox (a resend without the id would be an empty message); refused on the phone's own model.
- **Tests.** `SecretCardModelsTest` (wire, kinds, the follow-up body, no value in `toString`), `SecretCardsHttpTest` (routes, nonce in the body only, no echo), `SecretCardControllerTest` (save wipes, failed check keeps the address, refusal, cancel once, final card, share result, malformed ref, registry), `ConversationViewModelTest.aFinishedSecretCardMakesATurnWithNoTextOfItsOwn`.
- **Not verified on a device:** the look of the card and the keyboard (no suggestions on a password field), `FLAG_SECURE` and the recents thumbnail, the iOS host (no snapshot protection yet; the hook is there), a real save against a live connector from a phone, TalkBack.
