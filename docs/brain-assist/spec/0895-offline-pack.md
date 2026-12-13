## 895. The pocket pack: `GET /v1/app/offline-pack` (2026-12-12)

The «Brain in your pocket» of SPEC 1.2 and phase P4: one JSON the apps keep on the phone, so the person's own data answers without the server. This section is the server side. No app downloads it yet.

### 895.1 Contents (`version: 1`)

`generated_at`, `cursor`, `user_id`, `incremental`, `truncated`, `errors`, and:

- `person`: the persona text (L3, SPEC 1.2).
- `contacts`: the first 100 Monica contacts, as the contacts route returns them.
- `memories.pinned`: memories tagged `pinned` (up to 100). `memories.recent`: the latest others (up to 200). Text cut at 1,500 characters; type `memory` only (no diary entries).
- `tasks`: open tasks of the person's own store (up to 300), in the shape of `GET /v1/app/tasks`.
- `calendar`: events from today to +30 days (up to 500).
- `documents`: references (`doc_id`, `title`, `source`, `note`) of the memories tagged `key-document` (up to 50); the app opens the text with `GET /v1/app/documents/{id}` when online. The RAG has no «important» flag, so the tag is how a document is marked.

### 895.2 Scope, failures, size

- Always the caller's OWN user (`ensure_own`): a read grant never brings another person's contacts, calendar or tasks into the pack.
- A section that fails comes back empty and is named in `errors` (`{"calendar": "<code>"}`); the rest is served.
- Over 5 MB the oldest recent memories, then the oldest pinned ones, are dropped and `truncated` is `true`.

### 895.3 Incremental pull

`?since=<cursor>` (the `cursor` of an earlier pack, an ISO UTC instant; anything else is 422 `offline_pack.bad_cursor`). `incremental` is then `true` and `memories.recent` holds only what changed since; person, contacts, pinned memories, tasks, calendar and documents are always complete (small, so the app replaces them). A deletion of a recent memory is not announced: the app takes a full pack (no `since`) now and then.

### 895.4 Not built

The app side (download, store, offline answers), and a way to pin a memory or a document from the apps (today by tag).
