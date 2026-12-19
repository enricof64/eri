## 713. Temporary chat: a conversation that leaves nothing behind (2026-11-28, branch `feat/temp-chat`)

A person opens a chat that is gone when it ends: not the conversation, not the answers, not what ERI would have
remembered. Like the «temporary chat» of Open WebUI, and a little stricter: the server keeps the text of the chat in
ONE in-memory session that dies with the WebSocket, and refuses everything that would write something somewhere else.
The client part (Android and iOS, `core/chatui`, package `chat/temporary`) is described in 713.4; the full inventory of
what could persist a chat, with the verdict for each place, is `docs/operate/temporary-chat.md`.

Decided 2026-11-28 (the owner): a temporary chat is meant to be a COMPLETE chat that is not saved. Images, artifacts, cloud models
and a 5-minute grace are in (713.5). What is still off, and why, is listed in 713.6 with the way to turn each on; none of it is
a way to «keep» the chat.

### 713.1 Contract

- **Opening.** WebSocket `hello` with `ephemeral: true`, or `POST /v1/assist` with `ephemeral: true`. The server answers
  `ready` with `ephemeral: true` (and lists `ephemeral` in `features`). **A client must send nothing before it has read
  `ready.ephemeral == true`**: a server that does not know the flag ignores it and would record the chat, so the answer
  is the only proof. REST: the first call has no `session_id`; the answer carries `session_id` and `ephemeral: true`; the
  next calls name it with `ephemeral: true` again. `POST /v1/assist/end` throws it away.
- **What the hello may not carry.** `conversation_id` (400 `ephemeral.unsupported`). A `session_id` is accepted ONLY to take up a
  temporary session again (713.5); an unknown one is 404 `session.not_found`, a normal one 409. A `space_id` is accepted: the
  apps' socket factory adds the active work space itself, and it only narrows who is asking (nothing of the chat is written in
  the space either). The session
  id is the server's own, random, never reusable: `get_session` refuses (409 `ephemeral.session_mismatch`) to continue a
  temporary session as a normal one and the reverse; `GET /v1/assist/debug/{id}` therefore cannot read it. `cards` is ignored (no email card); `device_tools` is honoured (713.9).
- **What a turn may not carry** (WebSocket `text`, REST body): `conversation_id`, `regenerate_of`,
  `agent_id`, `agent_draft`, `ask_answer`, `reply_to`, an unknown `mode`, and `attach`. 400
  `ephemeral.unsupported`, before any model call.
- **No binding.** The turn has no conversation, like an eval turn (§162.3) and a consult sub-turn (§117): `history.record_turn`
  is never called, so there is no message row, no `meta.trace`/`meta.voice`, no attachment file, no artifact or timer link,
  no context-usage row, no title, no end-of-conversation episode (`memory_end.note_turn` also checks `Session.ephemeral`),
  no interruption note and no suspended turn (`suspended.eligible` already says «no conversation»). `done` has no
  `conversation_id` and no `message_id`; no `turn_started`, no `conversation_updated`.
- **The context** between two turns is `Session.history`, in memory. The session is dropped by `end_session` (the client's «End»),
  by `POST /v1/assist/end`, or `EPHEMERAL_TTL_S` (default **300**) after its socket was last used or closed, whichever first. Dropping
  empties its history, attachments, summary and artifacts.
- **The turn dies with the socket.** `TurnRun.background` is false: closing the socket cancels the running turn, like the
  Assist pill; nothing is notified, nothing is attached to later. The connection is not registered in `turns._CONNS`: it
  is not «showing» any conversation (no push of the person's other chats is suppressed, none of their `turn_state` or
  `conversation_updated` events reaches it) and `_replay_approvals` is not called (no approval card of another chat).
- **Tools.** Only `assist/ephemeral.py::READ_ONLY`: the eval's read-only set (§162.3) minus `ask_user`, `consult_agent`,
  `estrai_da_documenti` (a background job), `research_status` and `background_task_status`, PLUS the artifact makers `python`,
  `artifact`, `generate_image`, `create_office_file`, `convert_file` (713.5);
  plus an MCP/OpenAPI tool its server declares `readOnlyHint`. Two lines of defence: the tools declared to the model are
  filtered (so it cannot even name a writing one), and `_exec_tool` refuses everything else BEFORE its handler
  (`source: ephemeral-denied`), so a forced call, `use_tool`, a pack or a sub-turn (the flag travels in `channel`) cannot
  reach a handler, an idempotency row, an undo-log row, an approval card or a job. The user message of every turn carries a
  short block telling the model the chat is temporary and that it must never promise to remember (system prompt unchanged).
- **Models.** Any model, cloud/BYOK included (see 713.5: the owner accepts the risk). The paid ledger records tokens and cost with no
  conversation id and no text.
- **Logs.** `toollog` writes `args="-"` for an ephemeral turn (a search query is the person's text; `toollog.QUIET`, a context
  variable set by `start_turn` and read by `emit`). No other log line of the turn carries question, answer or arguments
  (`verify` logs counts only, §698). A traceback of an unexpected exception can carry text: it is not scrubbed.
- **Web search and URL reads stay.** They are reads, and the query leaves the server (713.3).

### 713.5 Decisions of 2026-11-28 (the owner), and how they hold

- **Artifacts and images.** `artifacts.store.store()` returns an IN-MEMORY store (a shared-cache `:memory:` SQLite, no file) while a
  temporary turn runs (`ephemeral.QUIET`), so every tool that makes an artifact (`artifact`, `python` charts, `generate_image` and the
  composer's image mode §712, Office files, `convert_file`) writes there, under a conversation id `eph-<session id>` that the turn's
  `ctx.conversation` carries. The ordinary routes (`/v1/artifacts/{id}`, `/download`, `/render`) read it while that session lives and
  the caller is its person (else 404); `Cache-Control: no-store` (nothing in an HTTP cache); a card action (it would become an
  approval) is 409. The artifact is deleted when the session is dropped. It is in no list, library or archive.
- **Cloud/BYOK models are allowed**, with no warning in the app: the text goes to the provider (**risk accepted by the owner;
  documented in `docs/operate/temporary-chat.md`**).
- **5 minutes.** A network drop or the app in the background does not end the chat: the session lives `EPHEMERAL_TTL_S` = 300 s after
  the socket's last use; a `hello` with `ephemeral: true` and that `session_id` takes it up again (same user and token; the context and
  artifacts are there; a turn that was running was cancelled with the socket). After that: gone.
- **No FLAG_SECURE** (screenshots are not blocked); autocorrect stays off in the temporary chat's field (it only affects that field).

### 713.7 Writes with an explicit confirmation (S1 and S1b, 2026-11-28)

Two groups, one rule: nothing runs until the person's NEXT message is an explicit yes, and nothing of the chat is kept.
- `ephemeral.CONFIRMED_WRITES` = `calendar_add`, `calendar_move`, `paperless_upload`, `nextcloud_upload`: tools with their own two-step
  (a draft in the process's memory for 10 minutes).
- `ephemeral.DRAFTED` = `task_add`, `task_update`, `home_control`: no confirmation of their own, so `_exec_tool` holds the FIRST call as a
  draft in memory (`tools/ephemeral_confirm.py`, 10 minutes, per session) and answers the model «DRAFT, NOT DONE YET», setting `ctx.confirm`
  (the app's Yes/No). The write runs only through the `confirm_action(confirm_id)` tool (offered only in a temporary turn that offers a drafted
  tool), in a LATER turn, when the user's message is an explicit yes (`mail_rules.is_confirmation`); a draft is single use, never confirmed in
  the turn that made it, and dies with the session.
Neither group creates an approval row, a conversation or a log of the arguments; the effect (an event, a task, a light) is the person's own
action towards another system and stays there. The idempotency store records an HMAC key, the tool name and a status for the write (no text).
Tests: draft writes nothing, yes writes once, no yes or same turn writes nothing, drafts die with the session, sweep with control, mutation check.
Still off: `mail_send` (its card is stored with a conversation id), server `timer` and `follow_up` (rows with the conversation id),
`remember` (owner's decision), phone tools (S2).

### 713.8 Voice (S3, 2026-11-28)

Audio turns over the WebSocket work in a temporary chat (`audio_start`/`audio_end`...; REST audio is refused because its STT runs before
the session is known). The transcript is in memory only; `voice_metrics` persist only against a stored message id (none here); the task's
logs are quiet from its first line (`ephemeral.QUIET` is set in `Conn.guard`), so the STT lines (`llm._said`) carry no text. The audio itself
goes to the STT service and the answer to the TTS service: outside ERI, said in `docs/operate/temporary-chat.md`. Test: a voice turn with
sweep + control. Not tested: the real STT/TTS services.

### 713.9 Phone tools (S2, 2026-11-28)

A temporary hello's `device_tools` are honoured (the client declares only what it will confirm with the person first; a resume declares them
again). A call becomes a `device_action` on the same socket and the phone's `action_result` comes back on it. Nothing is persisted: a turn
waiting for the phone is not stored (`suspended.eligible`: no conversation), the idempotency store keeps an HMAC key and a status, `toollog`
is quiet, and there is no conversation. The phone's own effect (a Clock timer, a message sent) is the person's action. The server cannot ask the
person: the confirmation is the client's (plan B8). Tests: a phone action round trip with sweep + control + mutation check, and a waiting turn
is not in the suspended store even with `ASSIST_SUSPENDED_TURNS=1`.

### 713.10 iOS on the shared pane, and voice in the client (B6, B9; 2026-11-28)

iOS ERI Chat and ERI Brain's Chat tab show a temporary chat on the same `ChatPane` as Android's: `ChatHost.startTemporaryChat()` asks the
conversation view model for a temporary one (`startTemporaryVm`), and the host's wrappers the pane calls (send, stop, attach, remove,
pick, paid-model confirm, error line, draft) act on `ChatHost.active` = the temporary view model while it is up. Same rules as Android (B3/B4/B8):
banner with «End», back arrow with a confirmation, ended pane, nothing that needs a stored message, the phone dialog. Not verified on a
screen: the Mac is not used by this work; klibs compile on Linux.
**Voice.** The dictation button of the composer (live transcription into the field, `/v1/app/transcribe/ws`) works in a temporary chat: nothing
is stored and the server logs only the duration. The hands-free voice mode works there too (713.17): a socket of its own that takes up the chat's session, started only after the
server says `ephemeral: true` on it. The WebSocket audio turn is the server's 713.8.

### 713.11 The viewer on a temporary chat's artifacts (B5)

The apps open an artifact by id (`/v1/artifacts/{id}`, `/render`), which already works for a temporary chat's in-memory artifacts (713.5). The viewer's
switcher between the chat's artifacts calls `GET /v1/history/conversations/{cid}/artifacts` with the artifact's made-up conversation id
(`eph-<session>`): it now answers from the in-memory store for the person of that live session (404 otherwise, and after the session is gone).
Nothing is cached (`no-store`). Test: list for its person, 404 for another person and after the session, mutation-checked. The viewer's own code
needed no change (its list is optional and its failure silent); not verified on a device.

### 713.12 Question cards (S4a)

`ask_user` is allowed and `ask_answer` is accepted in a temporary chat. The card is the tool result carried in `done.ask`; the person's answer comes
back as `ask_answer` and is rewritten into the turn's text (`ask_user.parse_answer`, stateless); neither is stored. Test: card, answer, the model sees
it, nothing in a file or a log, control in a normal chat, mutation-checked. The apps need no change (the pane already draws and answers cards).

### 713.13 Agents (S4b)

`agent_id` (and an «@alias» mention) work in a temporary chat for an agent the person may use. Its instructions, model and knowledge apply; its tools
are the INTERSECTION with the temporary list (no memory, no agent notes, MCP only if the server says read-only); `note_use` (the gallery's «recent»)
writes nothing in a temporary turn. `agent_draft` (the Studio's unsaved agent) stays refused. Test: instructions reach the prompt, `remember` and
`agent_notes_rewrite` are refused, no `agent_prefs` row, sweep, control in a normal chat (writes the row and the text), mutation-checked.

### 713.14 Deep Search (S4c)

The composer's Deep Search and the `deep_research` tool work in a temporary chat, but not as a background job: `tools/web.py::_research_inline` runs
`research.run` INSIDE the turn (its stages are `status` lines on the socket, the finished report is the tool's result and the model answers with
it). No `bg_tasks` row, no report written into a conversation, no push. The turn is cancelled with the socket like any other, so a research cut by a
dropped connection is asked again (it does not outlive the socket; the 5-minute resume keeps the chat, not a running research). Test: no job row, the
stages and the report reach the model, sweep with spy, control in a normal chat (a row with the topic), mutation-checked.

### 713.15 Branches, regenerate and edit (S4d)

The session keeps a message tree in memory (`Session.tree`, `leaf`; `assist/ephemeral.py` `begin/path/commit`). Each finished turn is a node
`e-<turn_id>` under the turn's parent; `done.message_id` carries it (session-local, never stored; the client uses it as the answer's id).
A text with `parent_id` (an answer's id, or `root`) makes the model see only root..parent: an edit sends the id of the answer BEFORE the edited
message, a regenerate re-sends the same text with the same parent. Without `parent_id` the turn continues the shown branch (the `leaf`). An unknown
id is `ephemeral.unknown_parent` (400), nothing runs. The tree dies with the session. `regenerate_of` stays refused. Test: the abandoned branch never
reaches the model, sweep with spy strings, control in a normal chat, mutation-checked (rebuilding the path removed).

### 713.17 Hands-free voice on the clients (B9b)

The hands-free voice of a temporary chat is a SECOND socket on the same session: its `hello` is `ephemeral: true` with the `session_id` the text socket
got from `ready` (a resume, §713.1), no conversation, no phone tools. The client starts the microphone only after THIS socket's `ready` says
`ephemeral: true`; any other answer (an older server, an error) closes it and nothing is spoken (`connectTemporaryVoice`). `audio_end` carries
`parent_id` like `text` (§713.15), so a spoken turn continues the branch shown, and `done.message_id` is the session-local `e-…`. Nothing about the
spoken turn is reloaded or stored: the client registers it in its in-memory tree. Server side nothing new: the turn is the §713.8 one; test: a voice
socket resumes the session, sees the text socket's turn, honours `parent_id`, leaves no byte (sweep). The audio goes to the STT service as said in §713.8.

### 713.6 Still off, and why (nothing here keeps the chat)

| Function | Why it is off | What it takes |
|---|---|---|
| `consult_agent` (an agent consulted by ERI) | a sub-turn with its own tool lists | audit |

| Agents, `consult_agent` | agents have notes/memory tools and server-side state of their own | audit per agent |
| Writing tools (calendar/mail/task/Brain) | their two-step approval records the action text and the conversation (`approvals`) | an approval that carries no conversation |
| Timers, follow-ups | rows in the timers/follow-ups stores with the conversation id | same |

### 713.16 Security audit fixes (2026-11-29)

- `python` in a temporary turn sends an EMPTY `scope` to code-runner (it keeps no scratch folder; the fake `eph-` conversation never
  reaches the runner). Files come back as in-memory artifacts. Normal chats keep their scope.
- `POST /v1/assist/end` calls `drop_session` (artifacts and drafts of the chat go too), as the WebSocket already did.
- Expiry is no longer only lazy: `ephemeral.start_sweeper` purges expired sessions and drafts every 60 s.
- 713.7 corrected in the operator page: calendar, task, home and the two uploads run after an explicit yes; an upload to Paperless/Nextcloud
  is indexed by the Second Brain ingest (declared, not prevented).
- Tests: `test_python_tool_sends_no_scope...` (control: normal chat has a scope), `test_rest_end_drops...`, `test_expired_temporary_sessions...`,
  `test_the_sweeper_task_runs_and_stops`; code-runner `test_pool_empty_scope_writes_no_scratch`.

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
- **Reverse proxies and MCP servers the person connected** keep their own logs. **Voice** crosses the STT and TTS services (713.8).
- The phone: what the person copies, shares or dictates with the system keyboard is the system's.

### 713.4 Client (Android and iOS)

**Superseded by 713.10 and the blocks B1-B9.** The first client (a separate `chat/temporary` module: a controller over one socket and a text-only
screen, PRs `741ebea38`/`18648d054`) was removed on 2026-11-28 once the temporary chat ran in `ConversationViewModel` on the shared pane. What holds
today: `ConversationViewModel(temporaryMode = true)` with every persistence cut (`TemporaryMode.kt`: `EphemeralSource`, `NoSaveChatCache`,
`NoSaveOutbox`, read-only prefs, in-memory model choice, private bus; the constructor refuses real stores), the transport rules (nothing sent before
`ready.ephemeral == true`, no conversation, resume of the same RAM session for five minutes, «End» sends `end_session`), the pane (banner with
End, back with a confirmation, ended pane, no `rememberSaveable`), the phone dialog (713.9), and the guard tests
(`TemporaryChatPersistenceGuardTest`, `TemporaryModeIsolationTest`, `TemporaryTransportTest`, `TemporaryHostTest`). Screenshots are not blocked;
autocorrect is not controlled by the pane. iOS is not verified on a screen.
