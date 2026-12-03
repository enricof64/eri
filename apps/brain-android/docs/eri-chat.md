# ERI Chat

Back to the [README](../README.md).

## ERI Chat

Contract: SPEC §16 (history) + §13.1 (files in the turn). Pure logic, tested
without Android: `ConversationReducer` / `ConversationViewModel`
(WS turns always with `hello.client = "chat"` and `conversation_id`; the new chat
is created at the first message, also inside a project; edit =
`parent_id` of the message, `root` for the first), `HistoryViewModel` /
`HistoryPaging` (`next_before` pagination, filter by category also on servers
that ignore `category=`). Models and API in `core:model/history` and
`core:network/HistoryApi`; the chat's Markdown in `core:designsystem/ChatMarkdown`.
Assistant name from `/v1/me` (`assistant_name`) or `brain.assistantName`;
"Reason" model from `brain.chat.reasoningModel` (default `eri-high`,
it must be in the server's `models_allowed`). Under 600 dp the panel is a
drawer, from 600 dp two side-by-side panes. Without a network: latest lists and
opened conversations from a local copy, read-only.

### Share with ERI and widgets (ERI Chat)

- **Share sheet** (`share/ShareActivity`): target of
  `ACTION_SEND` / `SEND_MULTIPLE` (text, link, images, PDF, audio, files).
  Intent reading with `ShareParser` from `core:model` (the same as Second
  Brain), pure choices in `share/ShareRouting.kt` (tested in
  `ShareRoutingTest`): "Ask ERI" or an agent (first those the
  content suggests: recipe/reel → chef, receipt → finance, report →
  health, then the recent ones) open a new chat with the files attached (copied to
  `cache/shared/`, the URI permission ends with the sheet) and the phrase: with a
  phrase it starts at once, without one it stays in the composer. "Save to ERI Brain" /
  "Add as a task": text and links go to `/v1/app/memories` and
  `/v1/app/tasks`; with files they become a multipart Assist turn. Several profiles:
  you choose in the sheet.
- **Direct Share and shortcuts**: the active profile's recent agents
  (`share/AgentShortcuts`, at most 4) are dynamic shortcuts
  (long press on the icon) and targets in the system sheet
  (`res/xml/shortcuts.xml`); the id carries profile and agent.
- **Widgets** (Jetpack Glance, Material You colours, 2x1 → 4x2):
  "ERI quick": microphone (the Assist pill of ERI Brain via
  `assist.AssistLaunchActivity`, signature permission; without ERI Brain ERI Chat's
  voice), "Ask ERI…" (new chat with the keyboard open: a widget
  cannot host text fields) and three recent agents. "Today": next appointments,
  overdue or today's tasks (`/v1/app/today`) and tonight's dinner
  (`/v1/agenda/tonight`), from the cache immediately and refreshed every 30 minutes or with the
  button; data in `widget/WidgetData.kt` (tested in `WidgetDataTest`).

## ERI Chat offline (SPEC §16.9)

Without a server ERI Chat **borrows** from ERI Brain the model on the
phone and the **brain cache**, with no copy of the model in the other app:

- **ERI Brain** exposes `localbrain/LocalBrainService` (Messenger, protocol in
  `core:model/…/localbrain/LocalBrainProtocol.kt`): `status`, `search` on the cache,
  `generate` streaming and cancellable. Exported only behind the
  `signature` permission `…permission.LOCAL_BRAIN` (defined in `core:onboarding`, name from
  `BrainBuild.localBrainPermission`), and every message re-checks the sender's
  signature. Generation uses **the same** `LiteRtLocalModel` as the Assist: a
  single engine in memory, one turn at a time (same mutex), same unloading
  policy (inactivity, `onTrimMemory`).
- **Brain cache** (`localbrain/BrainCacheStore`): one JSON per profile in
  `noBackupFilesDir/brain-cache/` with Today (events, due tasks,
  birthdays, reminders), 150 recent memories, open tasks, 300 contacts,
  30 notifications. It is refreshed in the background when the server answers and the copy
  is more than 6 hours old (at most every 10 minutes); each type fails on its own.
  Word search (accent-insensitive, prefixes, boost for "today/tomorrow").
- **ERI Chat**: "server reachable?" is the common rule
  `core:network/ServerReachability` (validated network + server failed less than
  60 s ago), the same as the Assist router. Offline the composer says
  "Offline · local model"; the turn takes up to ~1,500 tokens of fragments from the
  cache, puts them in the prompt (short, without tools) and cites "From the cache
  of …". If the server drops mid-send, the same turn passes to the phone (never
  on both). Offline turns go into a per-profile queue and, on return
  online, to the server as they are (`offline: true`), never re-run.
- **Trying it on the emulator** (debug only): a `.litertlm` in
  `/sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm` and
  a fake cache in `…/files/brain-cache-test.json` (same format as
  `BrainCacheSnapshot`) replace the real ones.
