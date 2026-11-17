## 296. ERI Chat iOS: link folders from the composer (2026-11-17, branch `feat/ios-chat3-attach-3x`)

«Link folders» in the «+» menu of the iOS composer, as in Android's and the web composer: the folders a chat works with
(SPEC §21.11), from the person's Nextcloud or the server folders. Not done on purpose: the chat's own files screen and the
project's folders (they come with the Projects area); the project's inherited folders are not drawn as chips here.

### 296.1 Contract

- Shared code, nothing Android-only moved: the pure picker state machine `FolderPicker` / `FolderPickerState` (core/model, already
  tested) is driven by the new `FolderLink` (core/chatui, plain coroutine scope, 300 ms search debounce, automatic switch to the first
  connected source). The sheet (`FolderPickerSheet`) has the source tabs (a Nextcloud that is not connected says how to connect it),
  search, breadcrumb, up, sub-folders with «Choose», «Choose this folder», the chosen list (max 5), Cancel and Done.
- Server calls (the same Android uses): `GET /v1/history/folders?owner&path&q&provider` for browsing; the chosen folders are
  `PATCH /v1/history/conversations/{id}` with `knowledge_folders` (null = unchanged, `[]` = unlink all) on an open chat, or
  `knowledge_folders` in `POST /v1/history/conversations` when the chat does not exist yet (first message), so the first answer can use them.
- The chat's folders show as chips above the field (the open conversation's `knowledge_folders`, or the ones picked for the new chat); the X unlinks.
  A failed link says so in one line.
- Debug fixture: a small Nextcloud tree (Documents, Photos, Work/...) so the flow runs without a server.

### 296.2 Tests and what is verified

- `FolderLinkTest`: root listing, browse/choose/up/remove/done, debounced search and blank goes back, failed listing, unconnected source,
  the 5-folder cap; the controller: folders picked before the first message go with the create, folders of an open chat are patched and update it.
- Simulator, fixture: the menu with the fourth entry, the picker at the root (en light, and it dark with a folder chosen), the picker inside a folder with two chosen, the chips in the composer.
- NOT verified: a real Nextcloud or server-folder listing, the dialog's look over the status bar (the sheet is a Compose dialog: it does not
  paint under the system bars), a real server accepting the patch.
