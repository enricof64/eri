## 21. Project folders — link a chat project to Nextcloud folders (2026-10-07, branch `feat/progetti-cartelle-nextcloud`)

«It would be great to link the projects to folders inside Nextcloud.» A chat project (§16)
can name one or more **knowledge folders**; inside that project the chat retrieves from those
folders, can list and read their files, saves attachments and answers there, and can refresh
their index on demand. Nextcloud is an **optional provider**: without a Nextcloud connector
the field is simply unavailable. Code: `assist/project_folders.py` (logic + `project_files`
tool), `assist/project_folders_routes.py` (API); tests `tests/test_project_folders.py`,
`eri-rag-api/test_search.py` (prefix filter).

### 21.1 Model
`projects.knowledge_folders` (history migration 5, JSON list, ≤ 5 items):
`[{provider: "nextcloud", path: "/Work/ClientX"}]`. `path` is relative to the Nextcloud
account the project uses (§21.2), absolute-looking, normalised (`/` separators, no `.`/`..`,
no control characters, ≤ 500 chars). `POST`/`PATCH /v1/history/projects` accept it (`[]`
clears it); every project carries `knowledge_folders` (default `[]`). 422
`projects.folders_invalid`. System projects cannot have folders (409 `history.system_project`).

### 21.2 Which Nextcloud account
The project **owner's** connector (`docstores.nextcloud_conf(owner)`, the same as
`nextcloud_upload`, §13.3): a personal project uses its owner's own account; a project of a
shared account (e.g. `family`) has no account of its own and works only if
`NEXTCLOUD_FALLBACK_ROOTS` gives that account a folder (e.g. `family=Shared`) inside the
primary user's account — every path of the project is then under that root. Members of a
shared account reach its project folders like its conversations (§16.6); nobody else (404).

### 21.3 API (Bearer or the dashboard proxy; under `/v1/history`, so nginx already forwards it)
| Method and path | |
|---|---|
| `GET /v1/history/folders?owner=&path=&q=` | folder picker: `{provider: "nextcloud", configured, owner, path, parent, folders: [{name, path}]}` — the sub-folders of `path` (default `/`, PROPFIND depth 1, directories only, sorted case-insensitively). With `q`: a case- and accent-insensitive search of folder names below `path` (breadth-first, ≤ 4 levels, ≤ 60 listings, ≤ 30 results). `configured: false` (200, empty list) when the owner has no Nextcloud. 404 `folders.not_found`; `owner` must be the caller or one of its shared accounts (403 `scope.denied`) |
| `GET /v1/history/projects/{id}/files?folder=&path=` | the project's folder `folder` (index, default 0) or its sub-folder `path`: `{configured, folders: [{index, provider, path}], folder, path, entries: [{name, path, is_dir, size, mime, modified, link}]}` (directories first, ≤ 500) |
| `GET /v1/history/projects/{id}/files/preview?path=` | `{name, path, mime, size, kind: text\|pdf\|image\|other, text?, truncated, link}`: text-like files and PDFs (pypdf, first pages) as text, ≤ `PROJECT_FILES_PREVIEW_CHARS` (20 000) |
| `GET /v1/history/projects/{id}/files/raw?path=` | the bytes (≤ `PROJECT_FILES_RAW_MAX_BYTES`, 25 MB, else 413 `projects.file_too_large`). Inline only for PNG/JPEG/GIF/WebP/PDF; everything else `application/octet-stream` as attachment; always `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox` (a Nextcloud HTML/SVG file must never run on the dashboard's origin) |
| `POST /v1/history/projects/{id}/reindex` | «Refresh folder index» → 202 `{status: "running", …}`; 429 `projects.reindex_rate_limited` (`retry_after`) within `PROJECT_REINDEX_COOLDOWN_S` (600) of the last start for that project, 409 `projects.reindex_running` |
| `GET /v1/history/projects/{id}/reindex` | `{status: idle\|running\|done\|error, started_at, finished_at, files, queued, unchanged, skipped: [{name, reason}], error, retry_after}` |
| `POST /v1/history/conversations/{cid}/messages/{mid}/save-to-project` | «Save this answer as a file in the project folder»: `{folder?: index, filename?, dry_run?}`. `dry_run: true` → `{folder, filename, exists}` (what would be written: the UI asks the user to confirm); otherwise writes a Markdown file and answers 201 `{saved: true, folder, filename, link}`. Never overwrites (`name (2).md`, `If-None-Match: *`). Assistant messages only (422 `projects.not_an_answer`), conversation in a project with folders (409 `projects.no_folders`) |

Every `path` parameter is a path **inside** one of the project's folders (the API refuses
anything else with 404 `projects.path_outside`): a project is not a way to browse the whole
account. Errors of the provider: 502 `projects.provider_error` with a readable message, 503
`projects.not_configured`.

### 21.4 The turn inside a project with folders
- **Scoped retrieval.** Before the model runs, the turn searches `eri-rag-api` with
  `source: nextcloud` and `doc_id_prefixes` = the folders' WebDAV hrefs (the doc ids of
  mem0-ingest are the WebDAV hrefs; the prefix is read from the server with a depth-0
  PROPFIND, cached 10 min, so its URL encoding is exactly the one the ingest stored).
  `user_ids` = the scopes the caller can read. The excerpts (≤ `PROJECT_KNOWLEDGE_CHUNKS` 5,
  `PROJECT_KNOWLEDGE_CHARS` 3000 in total) go in the **user** message, each with its file
  name and path, with the instruction to cite file names. Results are **also filtered in
  brain-assist** by prefix, so an older RAG that ignores the field returns nothing wrong.
  Budget `PROJECT_KNOWLEDGE_TIMEOUT_S` (default `max(ASK_BUDGET_S, 6)`); a failure only drops
  the block.
- **Citations.** The files used (retrieved excerpts and files read with `project_files`) are
  returned as `citations: [{title, path, link?}]` on the REST answer and the WS `done`, and
  stored in the assistant message's `meta.citations` (history: `message.citations`). The UIs
  show them as chips under the answer.
- **`project_files(action: list|read, path?, offset?)`** — read-only: `list` = one level of a
  project folder (≤ 100 entries); `read` = a text-like file or a PDF (pypdf) inside a project
  folder, ≤ `PROJECT_FILES_READ_MAX_BYTES` (10 MB) downloaded, 3500 characters per call
  (`offset` continues). Offered **only** in conversations whose project has folders, and only
  to a person's profile (not a channel/secretary token); appended **after** every other tool
  so the cached prefix of the tool block is unchanged up to it (§17.3). An agent's allowlist
  applies as for any tool.
- **Attachments.** In such a project `nextcloud_upload` without `folder` defaults to the
  project's first folder (in the project's account, §21.2). The rules of §13 are unchanged:
  explicit order in the message, and confirmation whenever the user did not name the folder.

### 21.5 Freshness: «Refresh folder index»
New files reach the RAG with the nightly mem0-ingest run. The refresh runs **in brain-assist**
(no new service endpoint): it walks the project's folders (≤ 5 levels, ≤ 200 files,
≤ 20 MB per file), skips files whose indexed `content_hash` is current (`GET /v1/sources`),
extracts text-like files, PDFs with a text layer (pypdf) and DOCX, and queues them on the RAG
job queue (`POST /v1/jobs/ingest`, the mem0-ingest worker embeds them) with the ingest's own
`doc_id` (the WebDAV href), `content_hash` (same formula), owner (account owner, with the same
`NC_USER_RULES` folder rules as mem0-ingest) and `pipeline_version` `<RAG_PIPELINE_VERSION>+quick`.
The different version makes the next nightly run **replace** these chunks with its full
extraction (OCR, office formats…) instead of trusting them. Scans, images, media and other
formats are listed in `skipped` («waits for the nightly index»). One refresh at a time per
process; per project `PROJECT_REINDEX_COOLDOWN_S`.

### 21.6 RAG: `doc_id_prefixes` on `POST /v1/search` (eri-rag-api)
Optional list (≤ 10, each ≤ 1000 chars) of doc id prefixes, OR-ed, applied to **both** legs
(`LIKE 'prefix%'` with `%`/`_`/`\` escaped). With the filter the vector leg scans the filtered
rows exactly (`OFFSET 0` fence) instead of the HNSW index: an HNSW scan returns its
`ef_search` nearest rows of the whole table and filters them afterwards, so a small folder
would almost always come back empty.
A new index `jarvis_rag_doc_prefix_idx` (`(payload->>'doc_id') text_pattern_ops`, created at
startup like the others) serves the prefix; no explicit `ESCAPE` clause, so the constant
prefix becomes an index range. Measured on the real index (2026-10-07, before that index):
a folder query returned 20 chunks from 7 files, **all** inside the folder, SQL 1.8 s
(unfiltered 0.17 s), plus ~3 s of cross-encoder rerank. With the production RAG of the time
(no field) the same request came back unfiltered and brain-assist's own prefix filter kept 0
of 20 — the safety net works, and recall needs the new RAG.

### 21.7 UI
- Project settings (web + Android), in «Nuovo progetto» too: «Cartelle collegate» — chips of
  the linked folders and «Collega cartella» opening the picker (browse, go up,
  case/accent-insensitive search, choose). Always shown (2026-10-08): a source that is not
  configured is not hidden, the picker says how to connect it.
- Picker: one tab per source the server offers (`providers` of `GET /folders`), each marked
  connected / «non collegato». It moves by itself to the first configured source only until
  the user picks a tab; a not configured Nextcloud then shows «Impostazioni → I miei
  collegamenti → Nextcloud» instead of a list.
- Project view (2026-10-08): section «Cartelle e file» at the TOP — empty state with a
  prominent «Collega cartella»; when linked, chips (source icon, path, ✕ unlinks at once)
  and the first level of the selected folder («Tutti i file» opens the full view).
- Full files view «File del progetto» — list (folders first, size), open a sub-folder,
  preview (text/PDF text; images inline), open in Nextcloud (`link`), download; «Aggiorna
  indice cartella» with its status.
- Answers: citation chips (file name, opens the preview/link); «Salva nella cartella del
  progetto» on an answer → confirmation dialog (folder and file name from `dry_run`) → save.

### 21.8 Configuration
| Variable | Default | |
|---|---|---|
| `PROJECT_FOLDERS_MAX` | `5` | folders per project |
| `PROJECT_KNOWLEDGE_CHUNKS` · `PROJECT_KNOWLEDGE_CHARS` · `PROJECT_KNOWLEDGE_SEARCH` | 5 · 3000 · 20 | excerpts in a turn, characters, RAG `limit` |
| `PROJECT_KNOWLEDGE_TIMEOUT_S` | `max(ASK_BUDGET_S, 6)` | |
| `PROJECT_FILES_READ_MAX_BYTES` · `PROJECT_FILES_PREVIEW_CHARS` · `PROJECT_FILES_RAW_MAX_BYTES` | 10 MB · 20 000 · 25 MB | |
| `PROJECT_REINDEX_COOLDOWN_S` · `PROJECT_REINDEX_MAX_FILES` · `PROJECT_REINDEX_MAX_BYTES` | 600 · 200 · 20 MB | |
| `NC_USER_RULES` | empty | same value as mem0-ingest's (`user=Folder,…;…`), so refreshed files get the owner the nightly run would give them |
| `NC_SHARED_ACCOUNTS` | empty | same value as mem0-ingest's: folder rules apply only on these brain users' (shared) accounts; on a personal account every file is the account owner's |
| `RAG_PIPELINE_VERSION` | `v1` | same value as mem0-ingest's |
| `PROJECT_FOLDER_LOCAL_ROOTS` · `PROJECT_FOLDER_LOCAL_USERS` | empty · empty | server folders (§21.10) |
| `PROJECT_FOLDER_LOCAL_MAX_BYTES` · `…_RAW_MAX_BYTES` · `…_GREP_FILES` · `…_GREP_MATCHES` · `…_GREP_TIMEOUT_S` · `…_SEARCH_DIRS` | 1 MB · 10 MB · 3000 · 40 · 5 · 3000 | |

### 21.9 ERI Brain's text first (2026-10-07, branch `feat/progetti-cartelle-rag-server`)
mem0-ingest already extracts every supported Nextcloud file into the RAG (scans through
`ocr-proxy`, office files, audio transcripts), with `doc_id` = the WebDAV href and
`content_hash` = md5 of the bytes decoded as UTF-8 with errors ignored (md5 of the raw
bytes for audio/video). `project_files read`, the preview and the listing use it:
- **Lookup**: `GET /v1/sources?user_id=&source=nextcloud&doc_id_prefix=` (new, optional
  parameter: an older RAG ignores it and brain-assist filters again), under the owner
  mem0-ingest gives the file (`NC_USER_RULES`, as in §21.5); the text is
  `GET /v1/document` with its chunks joined in order, the ~100-character chunk overlap
  written once. Lists cached 60 s, texts 10 min (keyed by content hash).
- **Freshness**: `read`/preview download the file (≤ `PROJECT_FILES_READ_MAX_BYTES`) and
  compare the ingest hash: equal → the indexed text (`text_source: "rag"`); different →
  the live extraction (pypdf/DOCX/text), unless it yields nothing (a scan): then the older
  indexed text, flagged. A file too big to download uses the indexed text if it was not
  modified after `indexed_at`. Not indexed → live extraction, as before.
- **Listing**: every Nextcloud file gets `index: {status: indexed|stale|not_indexed,
  indexed_at?}`; `stale` = WebDAV `getlastmodified` > `indexed_at` + 120 s (a date
  heuristic; `read` verifies with the hash). `indexed_at` = `MAX(created_at)` of the
  document's chunks, new in `/v1/sources`. RAG unreachable → `not_indexed`, never an error.
- The tool says where the text came from («testo dall'indice di ERI Brain, OCR
  incluso, indicizzato il …» / «estratto ora»), and `search` (new action) runs a RAG
  search restricted to the folder.

### 21.10 Server folders: provider `local` (2026-10-07, same branch)
Read-only directories mounted into brain-assist (typically the share of code repositories)
can be linked like a Nextcloud folder: `{provider: "local", path: "/<root>/a/b"}`.
- **Config**: `PROJECT_FOLDER_LOCAL_ROOTS="name=/dir;name2=/dir2"` (missing dirs ignored),
  `PROJECT_FOLDER_LOCAL_USERS="alice"`. Either empty → the provider does not exist. Mount
  read-only (`/host/dir:/srv/projects:ro`), never through a FUSE union path.
- **Who**: only a person listed in `PROJECT_FOLDER_LOCAL_USERS`, only in **their own**
  project (never a shared account's): `403 projects.provider_denied` when linking otherwise;
  for anyone else the folder is invisible (`404 projects.provider_unavailable` by index,
  absent from the turn). Folders already stored are kept if the env later changes.
- **Confinement**: realpath of every path must stay under its root's realpath; the
  RESOLVED path is checked again, so a symlink inside the root pointing outside, or at a
  hidden name, is unreadable and not listed. `..` is refused at normalisation.
- **Never shown**: `.git`/`.hg`/`.svn` (file or directory), dependency/build/cache dirs
  (`node_modules`, `__pycache__`, `.venv`, `dist`, `build`, `target`, `.gradle`, …),
  secret-looking names (`.env*`, `*.pem`, `*.key`, `id_*`, `*.keystore`, `*.jks`, `*.p12`,
  `credentials*`, `.netrc`, `.npmrc`, `*.tfstate`, …) and directories (`secrets/`, `.ssh/`,
  `.aws/`, …). Same 404 for missing, hidden and escaping paths.
- **Reading**: text files ≤ `PROJECT_FOLDER_LOCAL_MAX_BYTES` (1 MB), binaries (NUL / not
  UTF-8) refused, PDF/DOCX through the Nextcloud extraction; raw download ≤
  `PROJECT_FOLDER_LOCAL_RAW_MAX_BYTES` (10 MB), always as attachment. Every returned text
  is **redacted**: private-key blocks, GitHub/OpenAI/Slack/AWS/Google/JWT/`sbmcp_` token
  shapes, and quoted or env-style values of `password|secret|token|api_key|…` assignments
  (code such as `token = get_token()` is left alone).
- **`project_files`** (same tool, same stable description for both providers): `list`,
  `read` (offset), `search` = literal case-insensitive grep over text files and file names,
  bounded by `PROJECT_FOLDER_LOCAL_GREP_FILES` (3000), `…_GREP_MATCHES` (40) and
  `…_GREP_TIMEOUT_S` (5). Not in the RAG (by design): no retrieval block, the context line
  says so. Uploads, «save answer» and the index refresh only ever target Nextcloud folders.
  The code graph (eri-coding MCP) is not consulted: it is reachable only as a per-user
  MCP connection, not cheaply from here.
- **API**: `GET /v1/history/folders?provider=local` (roots at `/`, depth-1 dirs, search);
  every `/folders` answer carries `providers: [{id, configured}]`; `files/preview` and
  `files/raw` take an optional `provider` (default: the first usable folder containing the
  path); `files` answers `provider`.
- **UI**: the picker shows a source switch (Nextcloud / «Server: progetti») when the owner
  has both, and switches by itself to the available one; chips, folder tabs and the
  current path carry the source icon; Nextcloud files show «indicizzato il … / da
  aggiornare / non indicizzato»; the preview says when its text comes from the index.

### 21.11 Folders of a single conversation (2026-10-08, branch `feat/folders-discoverable`)
«Non vedo dove e come collegare cartelle […] né nei progetti né nelle singole chat.» A
conversation can name its own knowledge folders, with or without a project.
- **Model**: `conversations.knowledge_folders` (history migration 7), same JSON, same
  validation and limits as a project's (§21.1, `PROJECT_FOLDERS_MAX` per list). Every
  conversation carries `knowledge_folders` (default `[]`). `POST /v1/history/conversations`
  (a new chat linked before its first message is created with them) and `PATCH …/{cid}`
  accept it (`[]` clears); 422 `projects.folders_invalid`, 409 `history.read_only` for a
  read-only conversation, server folders only for their allowed person in their own
  conversation (403 `projects.provider_denied`), same visibility as the conversation (404).
- **Account**: the conversation owner's (§21.2); a conversation is always in a project of
  its own owner, so project and chat folders live in the same account.
- **Merge**: a turn, the files API and «save answer» use the project's folders first, then
  the conversation's, deduplicated; `GET …/conversations/{cid}/files` answers each folder
  with `origin: project|conversation`. The project's own API does not see a chat's folders.
- **API**: `GET /v1/history/conversations/{cid}/files`, `…/files/preview`, `…/files/raw`,
  `GET|POST …/reindex` — the same contract as the project endpoints (§21.3) on the merged
  list; the refresh state is keyed `conv:<cid>`. `save-to-project` accepts any conversation
  with a Nextcloud folder (its own or its project's).
- **Turn**: `project_files` and the scoped retrieval (§21.4) are offered in any recorded
  conversation with folders; the tool's description is unchanged (cached prefix, §17.3), the
  context line says «This conversation is linked to …».
- **UI** (web + Android): «Collega cartella…» in the chat's ⋮ menu (web: head button 🔗), in
  the composer's «+» menu (web: 📁 next to «Allega»); a strip of chips under the top bar —
  the project's folders («dal progetto», not removable there) and the chat's own (✕) — with
  «File della chat» and «+». Citation chips open the file through the conversation's API.

