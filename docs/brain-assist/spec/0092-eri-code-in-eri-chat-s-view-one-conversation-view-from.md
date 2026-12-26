## 92. ERI Code in ERI Chat's view: one conversation view, from every entry point (2026-10-20, branch `feat/eri-code-unified`)

Before: an ERI Code conversation looked and behaved differently depending on where it was opened. From the Code
section it had its own screen (tabs «Attività» / «Modifiche», its own composer); from Recenti, a notification or
`brain://chat/<id>` it opened in the chat's view **read-only** («si legge qui ma non si continua»), because the
clients only continue the categories `chat` and `imported`. Now there is ONE view, the chat's, and a Code
conversation is the chat plus Code's extras, whatever the entry point.

### 92.1 Routing (clients only, no server change)

- A conversation of the lists with `category: "code"` and `code.session_id` (already sent by `public_conversation`,
  §25) is a Code conversation. Opening it from **Recenti, a project, a notification, `brain://chat/<id>`**
  opens it in the chat's pane and follows its session (`GET /v1/code/sessions/{id}` + the event
  stream, §25.5). Its messages are the session's turns once they are loaded; until then (or if the session is gone)
  the conversation's archive.
- A session opened **from the Code section, `brain://code/<id>`, the web's `?code=<id>` or right after «Nuova
  sessione»** opens its conversation (`CodeSession.conversation_id`) in the same pane. Only a session without a
  conversation (an old server) still opens as the Code page's session view on the web.
- Leaving the conversation (another chat, a new chat) stops following the session; it goes on on the server (§25).
- A person without Code (403 `code.*`) sees a Code conversation as before: read-only.

### 92.2 The view

The chat's own parts: top bar (☰, name, title; ⋮ = rename, pin, archive, export, delete), messages (user bubble,
ERI's answer with the «N passaggi» steps pill, Markdown and code blocks, copy / read aloud / share), the composer
(attachments, dictation with its live transcript hooks untouched). Code's extras plug into them:

- **name**: «ERI Code» where a chat shows its agent; tapping it opens the Code section;
- **header** under the top bar: status, session mode chip (Classico ▾ → «Cambia modalità»), «Modifiche (n)» and,
  with a plan, «Piano», then project · branch · model in mono, budget / cost / parked notes;
- **QuERI's banner** (§90.3) as the first item, then the ready / waiting-for-approval notes;
- under each answer, **how its turn ended** (timeout, stall, loop…), «sta ragionando…» only without an `activity`;
- after the messages: approvals, check, the end of the session (kept, PR…), the queue, the session's error, summary;
- above the composer: the **live status line** with tok/s (§90), the terminal, «Riprendi» when it can go on;
- in the composer: the **permission chip** (Chiedi / Auto / Plan…, §25.17) and the context ring; the placeholder
  says what a message does now (first message, a steer while the agent works, a follow-up). A message typed while
  the agent works is sent (it steers); with an empty field the button is «stop».
- «Modifiche» / «Piano» replace the messages on a phone; on a wide window (≥ 840 dp on Android) the changes sit
  next to the conversation.
- When nothing can be sent (closed session, start approval pending, the session did not load) a bar says why;
  «Riprova» reloads a session that did not load.
- Delete: the session (and its workspace) is deleted, then the conversation goes to the bin.

The prompt line `❯ …` of §90.3 is gone (the person's message is the chat's bubble); the terminal flavour stays as
accents (banner, mono project/model, status line, terminal pane).

### 92.3 No spinner forever

- `code-runner`: `wait_events` waits for an event newer than `after`, not for `seq > after` (old PR 330): after a restart
  `seq` jumps `ACTIVITY_SEQ_GAP` past the log, and a client inside that gap made the SSE loop spin without yielding,
  freezing the whole runner (every Code screen stayed on its spinner).
- Clients give opening a session (session + event snapshot) **30 s**; then the view says the session did not load
  and offers «Riprova», still showing the conversation's archive.

### 92.4 Code

Android `app-chat`: `code/CodeChat.kt` (pure: conversation → session, turns → chat messages, can send / resume,
the chat state), `ui/ConversationPane.kt` (`ConversationExtras`, the slots), `ui/CodeScreens.kt` (`codeExtras`,
the Code page lists sessions only), `ui/ChatHome.kt` (routing), `Composer.kt` / `MessageItem.kt` (additive slots);
debug gallery `code-session[-…]` renders the session in the chat pane. Web: `js/chat/code.js`
(`sessionOfConversation`, `chatMessages`, `turnOf`), `js/chat/code-ui.js` (embedded mode: `attach`, `detach`,
`embedView`, `openInChat`), `js/tabs/chat.js` (routing, `renderCodeMain`, `renderCodeComposer`).

