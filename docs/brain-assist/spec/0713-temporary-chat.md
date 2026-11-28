## 713. Temporary chat: a conversation that leaves nothing behind (2026-11-28, branch `feat/temp-chat`)

A person opens a chat that is gone when it ends: not the conversation, not the answers, not what ERI would have
remembered. Like the «temporary chat» of Open WebUI, and a little stricter: the server keeps the text of the chat in
ONE in-memory session that dies with the WebSocket, and refuses everything that would write something somewhere else.
The client part (Android and iOS, `core/chatui`, package `chat/temporary`) is described in 713.4; the full inventory of
what could persist a chat, with the verdict for each place, is `docs/operate/temporary-chat.md`.

Not done, on purpose (v1): images and artifacts (they live in the artifact store, keyed by a conversation; an «inline,
in memory» channel would be a second way to read artifacts), attachments, voice turns, Deep Search, agents, branches,
question cards, the phone's tools, models that are paid (cloud/BYOK), and any WRITING tool, even with a confirmation.
Each of these is refused with `ephemeral.unsupported` (400) or silently not offered; none is a way to «keep» the chat.

### 713.1 Contract

- **Opening.** WebSocket `hello` with `ephemeral: true`, or `POST /v1/assist` with `ephemeral: true`. The server answers
  `ready` with `ephemeral: true` (and lists `ephemeral` in `features`). **A client must send nothing before it has read
  `ready.ephemeral == true`**: a server that does not know the flag ignores it and would record the chat, so the answer
  is the only proof. REST: the first call has no `session_id`; the answer carries `session_id` and `ephemeral: true`; the
  next calls name it with `ephemeral: true` again. `POST /v1/assist/end` throws it away.
- **What the hello may not carry.** `conversation_id`, `session_id` (400 `ephemeral.unsupported`). A `space_id` is accepted: the
  apps' socket factory adds the active work space itself, and it only narrows who is asking (nothing of the chat is written in
  the space either). The session
  id is the server's own, random, never reusable: `get_session` refuses (409 `ephemeral.session_mismatch`) to continue a
  temporary session as a normal one and the reverse; `GET /v1/assist/debug/{id}` therefore cannot read it. `device_tools`
  and `cards` are ignored: no phone action, no email card.
- **What a turn may not carry** (WebSocket `text`, REST body): `conversation_id`, `parent_id`, `regenerate_of`,
  `agent_id`, `agent_draft`, `ask_answer`, `reply_to`, `mode` (Deep Search, image), and every audio message
  (`audio_start`, `audio_pause`, `audio_resume`, `audio_end`, `played`, `first_audio`), and `attach`. 400
  `ephemeral.unsupported`, before any model call.
- **No binding.** The turn has no conversation, like an eval turn (§162.3) and a consult sub-turn (§117): `history.record_turn`
  is never called, so there is no message row, no `meta.trace`/`meta.voice`, no attachment file, no artifact or timer link,
  no context-usage row, no title, no end-of-conversation episode (`memory_end.note_turn` also checks `Session.ephemeral`),
  no interruption note and no suspended turn (`suspended.eligible` already says «no conversation»). `done` has no
  `conversation_id` and no `message_id`; no `turn_started`, no `conversation_updated`.
- **The context** between two turns is `Session.history`, in memory. The session is dropped when the socket closes (and its
  history, attachments and summary emptied), by `POST /v1/assist/end`, or after `EPHEMERAL_TTL_S` (1800) idle, whichever
  first. A reconnection is a NEW chat: the client says so (713.4).
- **The turn dies with the socket.** `TurnRun.background` is false: closing the socket cancels the running turn, like the
  Assist pill; nothing is notified, nothing is attached to later. The connection is not registered in `turns._CONNS`: it
  is not «showing» any conversation (no push of the person's other chats is suppressed, none of their `turn_state` or
  `conversation_updated` events reaches it) and `_replay_approvals` is not called (no approval card of another chat).
- **Tools.** Only `assist/ephemeral.py::READ_ONLY`: the eval's read-only set (§162.3) minus `python` (chart artifacts),
  `ask_user`, `consult_agent`, `estrai_da_documenti` (a background job), `research_status` and `background_task_status`;
  plus an MCP/OpenAPI tool its server declares `readOnlyHint`. Two lines of defence: the tools declared to the model are
  filtered (so it cannot even name a writing one), and `_exec_tool` refuses everything else BEFORE its handler
  (`source: ephemeral-denied`), so a forced call, `use_tool`, a pack or a sub-turn (the flag travels in `channel`) cannot
  reach a handler, an idempotency row, an undo-log row, an approval card or a job. The user message of every turn carries a
  short block telling the model the chat is temporary and that it must never promise to remember (system prompt unchanged).
- **Models.** A paid model (`model_registry.is_paid`: cloud, BYOK) is refused with 409 `ephemeral.cloud_model`, checked on the
  model the turn RESOLVED to (client choice, router, agent, default), because the chat would leave the server and the paid
  ledger would record the call. The local model is the only one.
- **Logs.** `toollog` writes `args="-"` for an ephemeral turn (a search query is the person's text; `toollog.QUIET`, a context
  variable set by `start_turn` and read by `emit`). No other log line of the turn carries question, answer or arguments
  (`verify` logs counts only, §698). A traceback of an unexpected exception can carry text: it is not scrubbed.
- **Web search and URL reads stay.** They are reads, and the query leaves the server (713.3).

### 713.2 Tests and what is verified

`brain-assist/tests/test_ephemeral.py` (39 tests):

- **Pollution sweep with a negative control.** A unique string goes into the question, into the arguments of eight tool calls
  (`remember`, `journal_note`, `artifact`, `generate_image`, `task_add`, `home_control`, `deep_research`, `ask_brain`) and into the
  answer; afterwards every byte of every file of the stores' directory (SQLite pages and WAL included), every log record and
  the list of files are checked: the string is nowhere, no file appeared, no conversation, message or episode row, no write to
  mem0 or Home Assistant. The same turn in a normal chat IS found: without that control the sweep proves nothing. (Mutation
  check, 2026-11-28: with the no-binding line removed, three tests fail.)
- `_exec_tool` refuses twelve writing tools before their handler (handler spy: never called; no idempotency or mem0 write).
- The session lives across turns in memory and is gone when the socket closes; the turn is never `background`; no notification.
- The hello and the turn refuse what 713.1 lists; a paid model is refused even when nobody asked for it; REST session
  continuation, mismatch (409 both ways), `end`, and no trace.
- The toollog line has no arguments in an ephemeral turn and does in the control.

NOT tested: a real LLM following the «temporary» block (the fake LLM replays a script); iOS and Android clients (713.4).

### 713.3 What this does NOT cover (said in the app and in `docs/operate/temporary-chat.md`)

- **LiteLLM and llama-swap** see the text: LiteLLM may log request and response (its callbacks are the operator's); llama-server
  keeps a prompt cache in the host's RAM (`--cache-ram`), never on disk (checked 2026-11-28: no `/slots` save is ever
  requested; `--slot-save-path` is set and its folder does not exist). The text can stay in RAM until the model is unloaded.
- **Web search, URL reads, GIF search**: the query goes to a third party. **The Second Brain's own services** log the reads
  of the prefetch and `ask_brain`.
- **Reverse proxies and MCP servers the person connected** keep their own logs. **Voice** (not offered here) would cross STT/TTS.
- The phone: what the person copies, shares or dictates with the system keyboard is the system's.

### 713.4 Client (Android and iOS)

Shared code, `core/chatui`, package `chat/temporary`: `TemporaryChatController` (state and socket), `TemporaryChatScreen`. Tests:
`TemporaryChatTest` (the controller), `TemporaryChatIsolationTest` (it reaches nothing of the chat), and two Android parity states,
`temporary-chat` and `temporary-chat-menu`; every existing state is byte-identical to `main`.

- **Entry.** «Nuova chat temporanea» / «New temporary chat» in the chat's ⋮ menu (`ConversationPaneActions.onTemporaryChat`,
  default null: where a host does not pass it nothing changes). Android ERI Chat: the ⋮ popup of `ConversationPane`. iOS: the same pane's
  ⋮ and, for the legacy header (ERI Brain's Chat tab), a one-entry ⋮ next to the export button. Not in ERI Code's chat, and only
  while online. Android ERI Brain has no Chat tab.
- **It is not the chat.** A temporary chat is a separate screen over the chat, with its own controller. The controller is built from a
  connection factory and a hello and from NOTHING else: no `HistorySource`, no cache, no outbox, no offline queue, no preference
  store, no saved state, so none of them can be written. The screen has a «Temporary chat» title, a banner that never goes away,
  an «End» button, and a text-only composer: no attachments, models, reasoning, Deep Search, images, voice or artifacts.
- **The hello** carries `ephemeral: true`, `client: "chat"`, and none of `conversation_id`, `session_id`, `device_tools`, `cards`,
  `partials`; `tts` false. The socket factory may add the active `space_id`. **Nothing is sent before `ready.ephemeral == true`**;
  a server that answers without it (or with an error) is reported («this server does not support temporary chats yet») and
  the socket is closed with nothing sent.
- **Never queued, never resumed.** A message that cannot be sent is not kept; the offline copy and the phone's model are not
  used. A dropped socket or a server restart ends the chat, and so does «End»: the messages are wiped and the socket closed.
  A controller is single use: after any end `open()` does nothing, and a new chat is a new controller.
- **Leaving the app.** The chat is ended after the app has been out of the foreground for 2 seconds (a rotation or a fold
  recreates the activity, which is not in front for a moment, and the chat survives it). It is still over when the person
  comes back: the screen says so.
- **Where it lives.** In the conversation view model (`ConversationViewModel.temporary`), not in the screen, so a rotation keeps
  it, and never in a saved state: a ViewModel is not written to disk, `rememberSaveable` is not used (the text of the field is
  a plain `remember`), so a killed process loses it. Releasing the view model ends it; so does opening another chat or a new one.
- **Words.** The server's English sentence of `ephemeral.cloud_model` / `ephemeral.*` is shown in the person's language.
- **Android.** `FLAG_SECURE` while the screen is shown (no screenshot, a blank card in the recents) and autocorrect off. Whether
  the system keyboard learns from what is typed is not something an app can switch off from Compose: said, not promised.
- **iOS is not verified on a screen** (the Mac is unreachable): the klibs compile on Linux (`:core:chatui`, `:app-ios-chat`,
  `:app-ios-brain`, simulator and device), the link and the behaviour on a device or simulator are not checked. There is no
  equivalent of `FLAG_SECURE` here, so the app-switcher snapshot is not blanked.
