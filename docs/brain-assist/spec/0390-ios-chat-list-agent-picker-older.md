## 390. ERI Chat iOS: polished chat list, agent picker, «continue as a chat», older messages (2026-11-18, branch `feat/ios-chat-list-agent`)

Rows 12, 13 and 15 of the iOS parity gap table (`docs/design/2026-11-16-ios-parity-chat.md`, "Update 2026-11-18") and the paging of older
messages that §381.3 left open. **No server change**: `GET /v1/history/conversations` (`scope`, `category`), `GET …/messages?before_seq`,
`PATCH …/conversations/{id}` with `agent_id` and `POST …/promote` already exist (§16); iOS only did not call them. ERI Brain's Chat tab and
Android's `app-chat` are unchanged: everything below is behind `ChatBackend.supportsLibrary` / `supportsMessageActions`, both true only on
`RepositoryChatBackend(filters = true)` (ERI Chat on iOS).

### 390.1 Contract

- **Where.** Common Kotlin in `:core:chatui`. New files: `ChatListView.kt` (pure: the view of the list, the sections, the «seen» store and the unread
  rule), `ChatListUi.kt` (dots, section heading, «More filters»), `AgentPicker.kt` (pure) and `ChatConversationExtras.kt` (header line, sheet,
  read-only bar, «older» row). Strings: `list_strings.xml` (en + it). Shared files change additively: `ChatBackend` (`conversations(q, view)`,
  `older`, `promote`, `agents`), `ChatController` (scope, category, seen, `loadOlder`, `revealQuote`, agents, `pickAgent`, `promote`),
  `ChatScreens.kt`, `DevFixture.kt`; `:app-ios-chat` gets the device store for the «seen» times (`ChatAppEnv.seenStore`).
- **List sections.** When something is pinned the list has «Pinned» then «Recent» headings; with nothing pinned, or while searching (the server's
  relevance order), no headings.
- **Dots.** A pulsing amber dot after the title = a turn of that chat is running on the server (`running`; it stays still under iOS Reduce Motion);
  a white dot = «unread»: the chat changed after the person last opened it. Seen times live on the device (UserDefaults, 300 chats at most); the
  first launch sets a baseline so an upgrade does not light every row. Opening a chat, and leaving it, mark it seen. The open chat and a running one
  are never «unread». Both dots carry a spoken description.
- **Shared.** A shared chat (`shared`) has a people icon and «Shared · <owner>» on the row, and the same line plus «Read only» (when it is) under the
  chat's title.
- **Filters.** The All / Chat / Voice / Code segment stays. «More filters» opens two chip rows: whose chats (All, Mine, Shared =
  `scope=all|mine|shared`) and the categories the segment has no room for (WhatsApp, Secretary, API, Imported = `category=`). An extra category
  replaces the segment (no segment is lit), tapping a segment clears it, tapping the lit chip clears it. A dot on «More filters» says something is
  narrowing the list. The search runs inside the same view.
- **Agent picker.** Under the title of a chat the person can write in: the agent it talks to (the assistant, ERI, by default) with a chevron. A tap
  opens a sheet (Android's `AgentPickerSheet`): search, the assistant, up to 3 recently used agents, all agents (archived and hidden ones left
  out, as in the Agents page). Picking one on a chat that exists is `PATCH {agent: …}` (`null` = the assistant) and the title line updates; on a new
  chat it is remembered for the first message (`agent_id`, `none` for the assistant so a project's default agent does not apply). A failure shows
  the shared sentence of §312 on the notice line, the chat stays as it was. Not offered on a read-only chat.
- **Continue as a chat.** A conversation the app cannot continue (a quick request of the Assist, an API chat) shows «This conversation can be read
  here but not continued.» above the composer, with «Continue as a chat» when the server allows it (`canPromote`: not read-only, category
  assistant or API): `POST …/promote` from the first question to the last turn, as Android does, then the new chat opens. A shared chat of someone
  else has no button.
- **Older messages.** A chat opens with its newest 40 messages. When more exist, a row at the top loads the next page by itself as it scrolls into
  view («Loading older messages…»), and shows a «Load older messages» button after a failure (the failure is the shared sentence on the notice
  line). A tap on a quote of a message that is not loaded pages back until it is there, then scrolls to it and flashes it; only if it is on another
  branch or was removed, or 40 pages did not find it, the notice «The original message could not be found…» appears.

### 390.2 Tests and what is verified

- `ChatListPolishTest` (`:core:chatui:testDebugUnitTest`): the query (scope, extra category, voice), sections, unread rule, the device store
  (baseline kept, newest time wins), opening and leaving a chat marks it seen, no dots without the library, scope and category chips (and the
  segment clearing them), search inside the scope, older pages (3 pages, nothing left = no change), a quote of message 5 found after two pages, a
  quote nowhere gives up, no paging without message actions, agent switch both ways, a new chat remembers the agent, no picker without the library,
  picker sections, «continue as a chat» on an API chat and none on a shared read-only one.
- Linux: JVM tests of `:core:chatui`, `compileKotlinIosSimulatorArm64` and `compileIosMainKotlinMetadata` of `:core:chatui` and `:app-ios-chat`,
  `:app-ios-brain:compileKotlinIosSimulatorArm64`, `:app-chat:compileDebugKotlin`.
- NOT verified (needs the Mac and a real server): how it looks and feels (pulsing dot, sheet, chips, scrolling while pages arrive, Italian, dark
  mode), a real server's `scope` / `category` answers, `promote` on a real quick request, `PATCH agent` on a real chat, the «seen» times in UserDefaults.

### 390.3 Mac checklist (on the phone look at…)

Launch with `-eriDevFixture YES` (simulator; `-eriDevFilter` still picks a segment). The fixture adds: a pinned chat, a running one, a shared read-only one (by «Chiara»), a read-only
API chat and a long chat `fx-history` (120 messages, its last question quotes message 3).
1. List: «Pinned» and «Recent» headings; «Summarising the lease» has a pulsing amber dot; the newest chats have a white dot until opened; «Summer
   holiday plan» has a people icon and «Shared · Chiara». Open one with a dot, go back: the dot is gone.
2. «More filters»: Shared shows only the holiday plan, Mine hides it; WhatsApp is empty, API shows «Nightly report»; tapping Chat clears the API chip.
3. Open a normal chat: under the title «ERI ⌄»; tap it, pick «Chef»: the line says Chef; reopen the chat from the list, still Chef; pick the assistant.
   On `-eriDevNewChat YES` pick an agent before the first message.
4. «Nightly report»: the bar «can be read here but not continued» and «Continue as a chat»: it opens a normal chat with a composer. «Summer
   holiday plan»: «Shared · Chiara», «Read only», no button.
5. `-eriDevOpenChat fx-history`: scroll up, older pages arrive without a jump; tap the quote on the last question (message 3): it pages back, scrolls
   to message 3 and flashes it, no notice. VoiceOver reads the dots («Answering», «Unread»).
