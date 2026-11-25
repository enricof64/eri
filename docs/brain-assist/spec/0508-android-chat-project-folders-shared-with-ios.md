## 508. Android Chat uses the shared project-folders screens (2026-11-25, branch `refactor/chat-ui-shared`)

Step 4 of the code-sharing audit (Chat, UI), first slice. No visible change on Android: the project-folders screens and the chat chips were Android's own copy; they now live in `:core:chatui` `commonMain` and `:app-chat` uses them.

### 508.1 What moved
- `ProjectFoldersUi.kt` (linked-folders field, folder picker, folders panel, «Files» screen with the index refresh bar, file preview, citation chips, «Save in the project folder» dialog), `ProjectFoldersViewModel` (+ `ProjectFilesUi`, `FolderPanelUi`, `PreviewUi`, `SaveUi`, `ProjectFoldersState`, `ProjectFoldersEvent`), `ProjectFolderSource` / `ApiProjectFolderSource` and `ChatKit.kt` (`ChatChip`, `MessageAction`, agent glyphs). Same packages, so no import changes in `:app-chat`.
- Strings: `pf_*` used by the moved screen are `composeResources/values{,-it}/project_folders_strings.xml`; Android keeps its own copies only of the ones its remaining screens use (`pf_close`, `pf_link_folder`, `pf_link_chat`, `pf_chat_files`, `pf_chat_picker_title`, `pf_project_files`, `pf_save_action`, `pf_saved`, `pf_reindex_started`). `R.string.cancel` / `retry` became the shared `cancel` / `chat_retry`.
- `ProjectFilesScreen` gets a `back` slot (as `McpScreen`): ChatHome passes `{ h -> BackHandler(onBack = h) }`, iOS has none.
- `humanSize` no longer uses `String.format` (not in common Kotlin): one decimal, comma for it/fr/de/es/pt/nl, point otherwise.

### 508.2 Tests
`ProjectFoldersViewModelTest` (9 tests) moved to `core/chatui` `commonTest` unchanged.

### 508.3 Not moved (yet)
`HistoryPane`, `ChatHome`, `ConversationPane`, `Composer`, `CodeScreens`, `MessageItem` and the other class-A files: they read `R.string` from the 1533 Android strings, which the strings-to-composeResources work moves first; and they sit on the `ConversationViewModel` that the controller merge is changing.
