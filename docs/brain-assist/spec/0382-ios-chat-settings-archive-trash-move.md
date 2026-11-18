## 382. ERI Chat iOS: minimal Settings, archive and trash with restore, «Move to project» (2026-11-18, branch `feat/ios-chat-settings`)

Row 14 of the iOS parity gap table (Settings) and the two list actions Android has and iOS lacked: a way back from an archive or a delete
made by mistake, and filing a chat into a project. Same server API as Android (`HistoryApi`, `ChatPrefs`, §16, §74), no server change.
Not done on purpose: the rest of Android's settings (links, server functions, notifications, appearance, ironic tone, show thinking):
the owner's rule is «settings are edited on the web», so iOS has the few a person changes often and a link to the rest.

### 382.1 Contract

- **Where the code is.** Common Kotlin in `:core:chatui`, package `io.github.enricof64.eri.chatui.more`: `ChatSettingsModel` and
  `ChatSettingsRules` (pure), `ChatLibraryModel` (archive and trash), `ChatMoreUi` (the three pages and the move dialog), `ChatMore`
  (`ChatPage`, `ProjectChoices`). Strings: `more_strings.xml` (en + it) next to the other chat strings. Shared files change additively:
  `ChatBackend` gets `supportsLibrary` (false by default) and the calls behind it; `ChatController` gets `more` (null when the backend
  has no library), `projectChoices()` and `moveToProject()`; `ChatListScreen` a `⋮` button next to «New chat» and one menu item in each row.
  ERI Brain's Chat tab and Android are unchanged: `RepositoryChatBackend.supportsLibrary` is true only with `filters = true` (ERI Chat on iOS).
- **List menu (`⋮`).** «Archived chats», «Trash», «Settings».
- **Archived chats.** `GET /v1/history/conversations?archived=true`. A tap opens the chat; «Unarchive» is `PATCH {archived:false}` and
  reloads the main list.
- **Trash** (§74). `GET /v1/history/trash`, «N days left» from `purge_after`, «Restore» (`POST …/restore`, then the main list reloads),
  «Delete forever» and «Empty trash» (both behind a confirmation). A row leaves at once; a failure reloads the page as the server has it and
  shows the reason under the title.
- **Settings.** An account card (the shared `AccountSection` of `:core:onboarding`: who is signed in, change token, **sign out**, **switch
  or remove a profile**; logging out of the last profile returns to the onboarding), then «Chat»: **default model** (the available models of
  `GET /v1/models/registry?use=chat`, or «Automatic»), **thinking on in new chats** (`reasoning_default`) and **thinking level** (the levels of the
  chosen model), saved with `PUT /v1/app/chat/prefs` carrying only the changed field (`""` clears), as Android does; the screen shows the
  change at once and puts the stored value back, with the reason, if the save fails. An older server that sends no `reasoning_default` gets a
  line saying so instead of controls that would do nothing. Finally «More settings on the web» opens `<server>/?settings=chat`.
  **Spending caps and model access are not here**: they are admin-only and stay on the web; the PUT never carries them.
- **Move to project.** A row menu item (not for a Code session, not for a read-only chat): a dialog with «No project» and the projects the
  side panel lists (not system, not archived); `PATCH {project_id}` (`null` takes it out). The row updates at once; a failure puts the list back.
- **Errors** are the shared sentences of §312 (`ChatErrorTexts`: what failed, the likely cause, what to do), never the exception text.
- **Debug seam.** `-eriDevPage settings|archived|trash` opens a page at launch (with `-eriDevFixture` the fixture has an archived chat, two
  trashed ones and stored preferences).

### 382.2 Tests and what is verified

- `ChatMoreTest` (`:core:chatui:testDebugUnitTest`): model and level choices, the PUT body of each edit (only the changed field, `""` to clear,
  «show thinking» kept), the older-server check, the web link (only http/https), settings load/save and the restore after a failed save,
  archive → unarchive and delete → restore reload the main list, purge and empty, a failed restore keeps the reason, no menu models without
  `supportsLibrary`, move to a project and out of it, the move list leaves out system and archived projects.
- Linux: JVM tests of `:core:chatui`, `compileKotlinIosSimulatorArm64` and `compileIosMainKotlinMetadata` of `:core:chatui` and `:app-ios-chat`,
  `:app-chat:compileDebugKotlin`.
- NOT verified (needs the Mac and a real server): how it looks and feels on the simulator and the phone (drop-down menus, dialogs, safe areas,
  dark mode, Italian), the account card on iOS (change token, sign out, switch profile), the web link opening Safari, a real server's
  trash and registry answers.
