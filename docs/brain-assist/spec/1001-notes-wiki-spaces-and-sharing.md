## 1001. Three storage areas, one sharing model: Files, native Notes, native Wiki, each linkable to projects (2026-12-25, branch `docs/notes-wiki-spaces-sharing`)

**Status: design plus the first two slices (S1, S2: data and API, behind a flag that is off). Everything else is a plan.** Every statement
about the code was read on `origin/main` on 2026-12-25. «Files space» always means an ERI Files space (`/v1/files/spaces`); a *work space*
(§54) is another thing. Amends, explicitly: §806.4 (wiki and folder sharing), §784.2b / §246.3 (no Markdown-folder backend for notes),
§809.4 (the hub never consults folder sharing). Each amendment is argued in 1001.3. Examples are invented (Alice, Bob, Acme, example.org).

**Owner requirement (2026-12-25).** Three separate storage areas: (1) ERI Files, the person's files in spaces and folders; (2) native
Notes (ERI Note) with their own space; (3) native Wiki with its own space. Each can be linked to **projects**. The sharing model is the same
in spirit for all three: Files share a whole space or a folder (exists); Notes share one note, or all the notes of a project (every note
linked to a project is shared with that project's members automatically); Wiki shares a whole wiki, or the wikis of a project go to the
project's people, and a wiki with no project can be shared or not, one by one.

### 1001.1 Audit: what exists today

| Capability | Files | Notes | Wiki |
|---|---|---|---|
| Storage | Files space = directory tree + SQLite index, written only through the Files server (`docs/dev/eri-files.md`; 409 `external_change` for outside writers) | Postgres rows `brain_notes` + attachments (`notes_store.py`), or Nextcloud Notes (`notes_backend`: record written once, never flips) | Markdown files with front matter in a server vault `<WIKI_ROOT>/<space>/<wiki>/` + rebuildable Postgres index (`wikilib`, §806.3). **Not** in a Files space |
| Own storage space | exists (spaces `notes`, `wiki` were created in production on 25/12, private, scope `enrico`, **empty and unused**) | **missing** (rows, not files) | **partial** (own vault, but not a Files space) |
| Plain-file principle | exists | **missing** (export/import zip and a nightly one-way mirror exist, `notes_markdown.py`) | exists |
| Share a whole space | exists (`space_member`, §992.13) | missing | missing for personal wikis; work wikis follow the Work role (`wikilib/access.py`) |
| Share a folder | exists, flag `ERI_FILES_FOLDER_SHARING` (off); grants keyed by item uid, role = max over ancestors; **folders only**; `granted_by` column | missing | missing |
| Share a single item | missing (a grant needs a folder) | **missing** (a note has `readonly`, no share) | missing (page level not needed) |
| Partner / household access | `family` is a scope: grant it like a person | only through the shared scope's own notes: none (a shared group has no notes, `notes_store`) | `shared:<scope>` space, members of the group |
| Link to a project | missing (`nextcloud_folder`, `note_folder`, `siyuan_doc` links exist; none points at a Files space) | partial: `note_folder` = a Nextcloud Notes category, work spaces own their notes under the space scope (§989) | partial: wiki has `project_id` (front matter) and the hub row «Wiki · N» (§809) |
| Project members and roles | n/a | `brain_project_members(project, user, role admin\|member\|guest\|guest_readonly)`, only for `project_scope = selected` in a **work** space; a personal space has only its owner | same |
| Capabilities from links | `project_capabilities(links)` derives code/tickets from link kinds; the base has chats, memory, files, wiki, members | same | same |
| Screens | web `eri-brain-dashboard/js/files/` (browse, **share sheet** `share.js`); apps S5 pending | web tab `note.js`; Android/iOS ERI Note; work project «Note» tab | web `/wiki` + `js/wiki/`, Android `core/wiki`, SiYuan connector tab `wiki-siyuan.js` |
| Indexing | Files stage 6 (writes `source=files` to the RAG) exists, **off** | source `notes` feed (the `nobrain` folder rule, `NotesCapabilities.nobrain`) | source `wiki` (`wikilib/rag.py`), `graph:false`; work wikis **not pushed** (per-project access is not one scope) |
| Import / export | n/a | zip export/import, Nextcloud → internal (`notes_migrate`) | Obsidian, SiYuan, PDF import and zip export (`wikilib/transfer.py`) |
| Filing assistant (§999) | space policy `.eri-filing.json`; skips `.eri-*` | n/a | n/a |

Take-aways: the pieces are all there, in three different shapes. Notes are the odd one (rows, not files), the wiki is files in the wrong
place (a private vault, not a Files space), and no project can say «my files / notes / wiki are over there».

### 1001.2 Decisions in one table

| # | Decision | Why |
|---|---|---|
| D1 | **Files is the storage of all three.** A notes space and a wiki space are Files spaces with a `purpose` (`files`, `notes`, `wiki`) | One tree of plain files per area, backup/sync/quota/versions/trash for free; the apps' Files sync (§991) carries them |
| D2 | **The tree of files is the truth; Postgres is an index** (rebuildable) for notes and wiki | The plain-file principle of §806.3, extended to notes |
| D3 | **Writes go through the Files API, server as the only writer** (a `FilesVault` for the wiki, a `files` notes provider) | `docs/dev/eri-files.md`: a managed space refuses outside writers |
| D4 | **A project's link to an area is a `brain_project_links` row**: kinds `files_ref`, `notes_ref`, `wiki_ref`, ref = `<files-space>` or `<files-space>:<item_uid>` | No new table, no migration (no CHECK on `kind`), and capabilities already derive from links |
| D5 | **Content linked to a project lives under the project's folder** (`Projects/<slug>/` in the notes and wiki spaces). Linking a note or a wiki to a project is a *move* | Folder grants are inherited down: placing = sharing; unlinking = moving out |
| D6 | **No new permission engine.** Sharing is Files grants: `space_member` and `folder_member` | Same table and same read-time checks for all three areas |
| D7 | **Project membership is the authority; project grants are a derived, rebuildable projection** (`granted_by = 'project:<pr_id>'`) | See 1001.4: the top open question, recommended option (a) |
| D8 | A note can be shared **alone** through a **file-level grant** (new Files capability) | Needed for «share a single note» without folder-per-note |
| D9 | Notes and wiki spaces are **not filed into** and **not indexed by Files stage 6**; their own feeds index them | No double indexing, no surprise moves |

### 1001.3 Data model and storage layout

**The storage reference of a project** (D4). Three new link kinds in `LINK_KINDS`, all optional, 0..n like every link:

| kind | ref | meaning |
|---|---|---|
| `files_ref` | `<space>` or `<space>:<item_uid>` | the project's files: a whole Files space (a project that is also a Files space, e.g. `acme`), or one folder of it |
| `notes_ref` | same grammar | where the project's notes live: normally the folder `Projects/<slug>` of the notes space; at most one per project (route rule) |
| `wiki_ref` | same grammar | a wiki of the project: the wiki folder `Projects/<slug>/<wiki>` of the wiki space; several allowed (§806 lets a project have more than one) |

`item_uid` is the Files uid (hex), **not a path**: the link survives renames and moves, exactly like folder grants (`eri-files-folder-sharing.md`).
`meta` carries `{"name": "<last known path>"}` for display only. Existence and access are resolved at read time through the person's own Files
session (`files_session.mint`): a person who cannot see the folder sees that a link exists and nothing else. The link is stored in the
project's space (personal or work), the Files space is owned by a scope: the person for a personal project, the **work scope** (`w-xxxxxxxx`) for a
work space, as `notes_store` already does for §989. `project_capabilities` gains `files`, `notes`, `wiki` (true when a ref of that kind exists)
so that clients show the tab only when linked: progressive capabilities, the single definition stays in `brain_core`.
Flag: `PROJECT_STORAGE_REFS` (env on eri-brain-api), **off**: with it off the route answers 422 `project.storage_refs_off` and nothing else changes.

**Space purpose.** `<space root>/.eri-space.json` = `{"schema": 1, "purpose": "notes"}` (`files` when absent). A name starting with `.eri-` is
never indexed, filed or exported (the rule of §999.2a). Two consumers read it: the filer and Files stage 6.

**Notes space layout** (purpose `notes`):

```
.eri-space.json
Inbox/                            notes with no project and no category
<Category>/<Title>.md             a category = a folder (what the apps call «folder»), any depth the apps allow
Projects/<project-slug>/<Title>.md   notes linked to the project (notes_ref points at this folder)
_attachments/<note-ulid>/<file>   pictures, drawings (a visible folder: Obsidian does not resolve dot-folders)
```

A note file is exactly the export format of `notes_markdown.py` (front matter `title`, `modified`, `favorite`, `eri_id`; images as relative
links), so the existing zip export, import and mirror keep working and an Obsidian user can open the space. `eri_id` is the integer id the apps
already know: **it is kept**, so phones do not see their notes vanish (unlike a Nextcloud migration, whose ids change). The index
(`brain_notes` stays as the index: `id`, owner scope, `(space, item_uid)`, rev, etag, title, category, favorite, modified, trashed) is
rebuilt from the tree by a scan keyed on `eri_id`; a file without one gets the next id and the file is rewritten with it.

**Wiki space layout** (purpose `wiki`): exactly §806.3 (`<wiki>/.wiki.yml`, `<page>.md`, `_index.md`, `_assets/`, `_templates/`), with the wiki
folders either at the root (a wiki with no project) or under `Projects/<project-slug>/` (a project wiki). `FilesVault` implements the `Vault` contract of
`wikilib/vault.py` (the same contract `FsVault` and `MemVault` implement) over the Files API; paths are still validated component by component,
the page cap and the file cap are unchanged.

**Hazards of the three amended specs, and how each is neutralised**

- *§806.4 «a wiki never uses folder sharing: two sources of truth».* The objection was two sources for «who may read». In this design there is **one
  read-time authority, the Files grants**. The wiki's old rule (Work role + `project_id`) is not consulted for a Files-backed wiki: the Work role
  *writes* project grants (D7), it is never read at request time. A wiki still on the old vault keeps the old rule until it is moved (1001.9).
- *§784.2b / §246.3 «a note missing from the list is deleted on every phone; a folder rewritten by editors can empty the list».*
  (1) The server is the only writer; editors reach the space through Files (WebDAV/sync) and their writes are Files commits with revisions.
  (2) **The list comes from the index, never from a directory walk**, and the index is advanced only by the Files `changes` feed with its cursor.
  (3) A note leaves the list only on an explicit Files delete event or a trash entry; a `410` on the cursor triggers a full rescan, and a rescan that
  would remove more than `ERI_NOTES_STALE_MAX_RATIO` (0.2, the Files scanner's value) of the notes, or any when a folder vanished while listing, is **not applied**
  and reported, never an empty list. (4) The person's backend record (`notes_backend.record`) never flips on its own: the provider `files` is chosen by `assist.notes_migrate --to files` only.
  `tests/test_notes_contract.py` runs the new provider like the other two.
- *`docs/dev/eri-files.md` «writable only through ERI Files».* Hence D3: no `FsVault` pointed at the space directory.
- *§809.4 «the hub never consults folder sharing».* The hub counts are computed **as the caller**; for Files-backed items "as the caller" is a Files listing with
  the caller's session, which is the same rule («a count never reveals what the caller cannot read»), so the amendment is the wording «never consults the *chat-folder*
  sharing of §805; may ask Files as the caller».

### 1001.4 Who is the authority: the decision to be confirmed

Files members are **scopes** (`folder_member.member`, a scope); project members are **users** (`brain_project_members`, roles `admin | member |
guest | guest_readonly`). «Every note linked to a project is shared with its members» can mean two things:

- **(a) Project membership is the authority; Files grants are a derived cache.** A reconciler (`project_storage.reconcile(project)`) computes
  `{scope → role}` from the project's members and writes `folder_member` rows on the project's folder(s) with `granted_by = 'project:<pr_id>'`; it removes the rows with
  that prefix that are no longer wanted and **never touches a grant with another `granted_by`** (a manual share is not clobbered). It runs on every
  membership change, on link/unlink, on a move of the folder, and nightly (drift repair); idempotent; revocation is as fast as the hook, bounded by the nightly pass.
- **(b) The Rust Files server consults project membership.** Single authority, immediate; but a new authz path in `eri-authz`, the Files server learning
  about Postgres projects, and the Files golden authz matrix (`shared/authz-golden/`) to extend. Large, and it couples a standalone product to the Brain.

**Recommendation: (a).** It uses only what exists (folder grants, `granted_by`), keeps Files independent of the Brain, and the drift risk is bounded by a nightly check and a
visible «last reconciled» in the Share sheet. If the owner wants (b) later, (a) is its migration path (the projection becomes the cache of the authority).

Role map (project role → Files role on the project folder), a single table in code, tested:

| project role | Files grant | Notes |
|---|---|---|
| `admin` | `write` | `admin` on a folder (re-share) is withheld on purpose: who is in a project is decided in the project, not in Files |
| `member` | `write` | |
| `guest` | `write` | guests are always `selected` and have full rights inside their projects (spaces design §1) |
| `guest_readonly` | `read` | |
| space owner (work scope owner) / the person for a personal project | space owner | not a grant |

**Personal-space projects have no members** (`brain_project_members` is for `project_scope = selected` of a *work* space; a personal space has only its owner). So
«share a project's notes» has no member list to project from for a personal project. This goes to the open questions (Q2). Until decided, a personal project is
shared through direct grants on its folder (the Share sheet) to a person or to the `family` scope.

### 1001.5 Sharing rules per area

| | Whole area / unit | One item | By project |
|---|---|---|---|
| **Files** | space (`space_member`), folder (`folder_member`), both exist | folder only today | a project's `files_ref` folder or space gets the project grants (D7) |
| **Notes** | a notes space or a category folder: a grant on the folder | **one note**: a **file-level grant** on its `.md` (new, F2) plus the same role on `_attachments/<note-ulid>/` (done by the same operation) | every note under `Projects/<slug>/` is shared by the project grants; moving a note in or out is link/unlink |
| **Wiki** | a wiki = a folder: a grant on it | not offered (a page inherits from its wiki) | `Projects/<slug>/<wiki>` inherits the project grants; a wiki at the root has **no project: shared or not, one by one**, by a direct grant (a person or `family`) |

Rules, all inherited from the Files engine rather than re-invented: the effective role is the **maximum** over the grants on the path (a lower direct grant is a no-op, and the sheet says
so); a request outside every granted subtree is 404 (existence does not leak); only the space owner (and, later, a folder admin) creates or removes grants; revocation is read per request. A
shared note appears in the recipient's notes list under «Shared with me» (the recipient's own space is untouched: the shared item is a root of a Files `shared_roots`, §992.13); it is **read-only**
when the grant is `read` (the existing `readonly` field of the note contract). A recipient never learns the owner's other notes, categories or folder names.

**What the person writes, what the server writes.** The assistant tools that create notes or pages choose the folder from the project link: «a note about the Acme kitchen» in a chat
whose project has a `notes_ref` lands in `Projects/acme-kitchen/`. Without a project it lands in `Inbox/`.

### 1001.6 Link, unlink, invite

- **Link** (`POST /v1/spaces/{id}/projects/{pid}/links` with `kind: notes_ref`, ref `notes:<item_uid>`): the route checks, through the person's Files session, that the folder exists and that the person
  may *manage* it (owner of the space); the first link of a project to an area creates `Projects/<slug>/` if the ref is just a space; then `reconcile`. Existing items are **not** moved by linking
  a folder: the sheet says «N notes already in this folder will be shared with 3 people» before it asks to confirm (a plain count, no names of the outsiders' notes).
- **Move into a project** (a note, a wiki): the Files move; the sheet says who will see it. Moving out removes the project grants by inheritance, no reconcile needed.
- **Unlink**: removes the link row and **all grants with `granted_by = 'project:<pr_id>'` on that folder**; the files stay where they are; direct grants stay. The sheet: «3 people will stop seeing 12 notes».
- **A project member added/removed** (the existing invite flow, `docs/dev/eri-files-identity-and-invites.md`): the membership hook calls `reconcile`; a person who has no Files scope yet is listed as «invited, will see it
  after accepting» and gets the grant when the scope exists (the reconciler is idempotent, so the nightly pass also catches it). A guest never gets a grant outside the projects they belong to.
- **Project deleted or archived**: links go (FK cascade), grants with the project prefix are removed by the reconciler's next pass (and by the delete hook); the content stays.
- **Project slug renamed**: the folder is renamed by the same hook (a Files move: grants and links are keyed by uid, nothing else changes).
- **Delete protection**: unlinking a space never deletes it, and a work space's notes are not deleted when its last project is.

### 1001.7 Indexing, `nobrain`, filing

- **One exclusion function** `exclusion(item) → none | graph | brain`, one implementation shared by the three feeds, replacing three mechanisms:
  `brain` = no RAG, no memory, no graph: a **`.nobrain` marker file in the item's folder or any ancestor** (the Files-wide rule of §999.2), a front-matter `nobrain: true`, and, for compatibility with
  today's notes, a folder **named** `nobrain` (still honoured; the export writes the marker file too); `graph` = searchable, never a graph node: `graph: false` in front matter or the wiki's graph policy (§808.4).
  **Notes and wiki are indexed by default** (owner decision); Files stays `nobrain`-by-default (stage 6 off).
- **Two feeds, never three.** Notes and wiki spaces are fed by their own sources (`notes`, `wiki`). **Files stage 6 skips every space whose purpose is not `files`** and every `.eri-*` name, so nothing is indexed twice.
- **Retrieval filtered by access.** Today a work wiki is not pushed to the RAG because per-project access is not one scope (`wikilib/rag.py`). Project-shared notes hit the same limit. Rule: documents of a notes or wiki
  space are indexed under the **space's scope** with `meta.space` and `meta.item_uid`; every hit is **re-checked** against the caller's Files visibility in one batched call (F3, `POST /v1/files/{space}/visible` with up
  to 100 uids → the visible ones) before it is returned or cited. Being in the index never grants access (the §806.5 rule, now with a single checker).
- **Filing (§999).** A notes or wiki space has no `filers` and its policy is absent, so **the filer refuses it as a source and as a destination by default** (`allow: false` is the default for purpose ≠ `files`); a person may switch it
  on in the policy, and then the filer still obeys «`.eri-*` skipped». No filing code is touched by this spec.

### 1001.8 The Condividi sheet (ADHD / dyslexia friendly)

One sheet, same in Files, Notes and Wiki (a shared component, as «Componenti condivisi Chat/Code» asks), opened from the item's «⋯» or the people mark:

1. **A sentence first**, in plain words: «Only you can see this.» / «Alice and Bob can see this.» / «This is in the project Acme kitchen, so the 3 people of the project can see it.» No jargon (no «grant», «ACL», «scope»).
2. **Who sees it**: a short list, one line per person, with their words «can read» / «can change», and a small tag **«from the project»** or **«from the folder Kitchen»** when it is inherited. A sentence says when a lower setting changes nothing.
3. **One action at a time**: «Add a person» (a picker of known people, the partner first), «Add the project» (only if the item has no project), «Stop sharing» (one button, confirms with the count: «3 people will stop seeing 12 notes»). Big targets, no nested menus, no countdowns.
4. **No surprise**: each change shows the result sentence before it is applied, then a plain «Done: Bob can now read it». «Undo» for 30 seconds. Dyslexia: sans-serif at a comfortable size, no all-caps, short lines; strings in the i18n catalogue (never baked).
5. **Where the project grants come from** is one tap: «Managed by the project. Change it in the project.»

### 1001.9 Offline-first on the apps

The apps keep their local store (notes SQLite, §210) and sync with the **Files `changes` cursor** of the notes/wiki space (§991) instead of the `/v1/notes` poll; the public `/v1/notes` contract does not change (the `files` provider answers it), so a build that does not know the new
provider keeps working. Writes are Files commits with the base revision and an `op_id` (idempotent retry, §994); a revision mismatch is the contract's 412 with the current note; **a conflict keeps both**: the server's text stays, the local text is saved as a second note «Title (conflict, 25/12 10:41)» and shown, never silently lost. A shared note that stops being visible (404 on its uid) leaves
the local copy with a banner «Not shared with you any more», and is removed from the device after the person confirms. Offline reading of shared items needs the same cache rules as personal ones; the cache is encrypted like the rest of the app store.

### 1001.10 Migration from today

Nothing moves until the owner says so, and each step has a rollback. **No production change is part of this spec.**

1. **Spaces**: write `.eri-space.json` (`purpose: notes` / `wiki`) in the two existing spaces; the filer and stage 6 then skip them.
2. **Wiki (first, it is already files):** `python -m wikilib.move_to_files --wiki <slug> [--apply]`, dry-run by default: copy the wiki folder through the Files API with a hash check per file, switch that wiki's store to `files` in the index, keep the old vault read-only for 30 days. Rollback: switch back. Page ids are the front-matter ULIDs, so links, versions and the RAG survive.
3. **Notes**: `python -m assist.notes_migrate --to files [--apply]`: every live note becomes `<Category>/<Title>.md` with front matter (`eri_id` = its current id), attachments to `_attachments/<ulid>/`; idempotent, keyed by `eri_id`; at the end the record switches to `files` and the old rows are archived (kept, out of the lists), as the internal → Nextcloud path does. Because ids are kept, no phone drops its notes. A note whose title would collide gets `-2` and keeps its id.
4. **Nextcloud Notes → files**: `notes_migrate` gains the source; it reads Nextcloud Notes (ids change, as documented there) and writes into the notes space.
5. **SiYuan → wiki**: the existing `wikilib/transfer.py` import (dry run, `imported-<date>/` on collision) writes through the vault interface, so with `FilesVault` it lands in the wiki space; the dashboard SiYuan tab and the SiYuan ingest are untouched (§806 non-goals).
6. **Projects**: existing `note_folder` and `siyuan_doc` links stay; `notes_ref` / `wiki_ref` are added by the owner per project (a one-line action in the project, never a batch).

### 1001.11 Slices (PR sizes) and the gap list

| Slice | What | Size | Where | Gate |
|---|---|---|---|---|
| **S0** | this spec | XS (docs) | `docs/` | none |
| **S1** | storage-ref link kinds, route gate, `project_capabilities` flags, tests | S (~150 lines + tests) | `packages/brain_core/scopes/spaces.py`, `eri-brain-api/projects.py` | `PROJECT_STORAGE_REFS` off |
| **S2** | link grammar helpers and the `reconcile` **pure planner** (`plan(members, links, existing grants) → add/remove`), role map, no I/O | S | `brain_core/scopes/project_storage.py` | none (pure) |
| F1 | Files: space `purpose` read from `.eri-space.json`; stage 6 skips purpose ≠ files | S (Rust) | `rust/crates/eri-files-core` | with stage 6 |
| F2 | Files: **file-level grants** (a grant on a file, role max over ancestors still holds) and a service route to write grants with `granted_by` | M (Rust, extend the golden authz matrix) | `eri-files-server` | `ERI_FILES_FOLDER_SHARING` |
| F3 | Files: `POST /v1/files/{space}/visible` | S (Rust) | same | same |
| P1 | `reconcile` executor + membership hooks + nightly drift check + audit | M | brain-assist / eri-brain-api | `PROJECT_STORAGE_REFS` |
| P2 | link/unlink routes with Files existence/manage check, hub rows «Notes · N», «Files · N» | M | `project_hub.py` | same |
| W1 | `FilesVault` + store switch per wiki + stale guard | M | `wikilib` | per wiki |
| W2 | `wikilib.move_to_files` + `.eri-space.json` | S | `wikilib` | CLI |
| W3 | Condividi sheet on web (Files share sheet generalised) | M | `eri-brain-dashboard` | `SHARE_FOLDER` capability |
| N1 | provider `files` for notes (index from the `changes` feed, contract tests, stale-ratio guard) | L | `brain-assist` | per person record |
| N2 | `notes_migrate --to files`, Nextcloud source | M | `brain-assist` | CLI |
| N3 | single-note share + «Shared with me» in apps/web | M each (web, Android, iOS) | apps | capability flag |
| X1 | `exclusion()` unification and stage-6 skip tests | S | shared | none |
| X2 | filer refusal default for purpose ≠ files | S | after #498/#499 land | none |

**Gap list** (everything above «exists» is missing): project storage refs (S1); a project-members projection (S2, P1); file-level grants (F2); batch visibility (F3); `purpose` in a Files space (F1); a `FilesVault` (W1); a notes provider on files (N1); a Share sheet shared by the three areas (W3, N3); the exclusion unification (X1); personal-project members (Q2).

### 1001.12 Decisions of the owner (2026-12-25)

All six questions are closed; they are binding and the sections above are read through them.

1. **Authority (D7): option (a).** Project membership writes derived Files grants (`granted_by = 'project:<pr_id>'`); the pure planner is `brain_core/scopes/project_storage.py`.
2. **Personal projects are shared through a project list.** A personal-space project has no `brain_project_members` (its space has only its owner). Its people are a **project list**: a small per-project list of
   `{scope, role}` (a person, or the `family` scope) kept by the project, with the same four roles as a work project. The reconciler reads the list exactly like the member table (`members` argument of `plan`), so
   nothing in the Files side differs. The list is edited in the same «Condividi» sheet («Add a person» on a project); it does not make the personal space shared, and a person on the list sees only this project.
3. **One storage space per scope, not per project.** A person has one notes space and one wiki space (their scope); a work scope has its own notes space and wiki space (`w-xxxxxxxx`, like §989). Projects are
   **folders** `Projects/<slug>/` inside the scope's space (1001.3), never spaces of their own. The `notes_ref` / `wiki_ref` of a project always point at a folder of its scope's space.
4. **File-level grants in the Files server: accepted.** A grant on a single file is allowed (role `read` or `write`, never `admin`); everything else is the existing engine (maximum over the ancestors, 404 outside, immediate revocation). Slice F1.
5. **`eri_id` is kept** (no renumbering: phones do not drop notes).
6. **Wiki and notes proceed in parallel** (W1-W3, N1-N3, with F1-F3 and P1-P2 as needed).
