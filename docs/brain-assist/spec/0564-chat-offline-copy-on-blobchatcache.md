## 564. ERI Chat on Android: the offline chat copy is `BlobChatCache` (2026-11-26, branch `refactor/chat-blobcache`)

`FileChatCache` (java.io twin, 62 lines) is replaced by the shared `BlobChatCache` over a new Android `FileBlobStore`. The user's existing cache is not lost.

### 564.1 Migration
- The old layout (`list-*.json`, `conv-*.json`, no index; same names, same JSON, same `safe()`) is read as it is: `loadPage` / `loadList` go straight to the file.
- `BlobChatCache` adopts files without `index.json` / `lists.json` on first use: `BlobStore.names()` (new, default empty, so iOS is unaffected) lists them newest first, they enter the index in that order and the usual prune (30) applies.
- `clear()` (logout) also deletes unindexed `conv-*` / `list-*` files, so nothing of the person's chats stays. A work space's own cache is a sub-folder and is never touched by the personal one (`isFile` only).
- Writes stay tmp + rename.

### 564.2 Differences, on purpose
Two small index blobs (`index.json`, `lists.json`) now sit next to the files. The order for pruning is the index, not `lastModified`.

### 564.3 Tests
`BlobChatCacheTest` (adoption, prune, clear with orphans), `FileBlobStoreTest` (real files in the old format, sub-folders, no `.tmp` left).
