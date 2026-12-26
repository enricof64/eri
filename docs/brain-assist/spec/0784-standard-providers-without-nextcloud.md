## 784. Standard providers: ERI without Nextcloud (2026-11-30, branch `docs/standard-providers-20261130`)

> **Block B implemented (2026-12-19).** `packages/brain_core/files/` (`FileStore`, `WebDavStore`, `NextcloudStore`, `LocalDirStore`, typed errors,
> capability flags, an in-memory WebDAV server and one conformance suite for every provider), `docstores.py` as a facade over it,
> the `webdav` connector and ingest source, `files_conf()` (order `FILES_PROVIDER_ORDER`), `file_*` accepted aliases of the `nextcloud_*`
> tools. Stored project-folder provider id stays `nextcloud` (it means «the person's remote file account»). Not done: the work-project
> `files_folder` link, `file:` references in mail/share, the Settings «Test» button, rclone/SFTPGo CI jobs.
>
> **Update 2026-12-19.** ERI is agnostic about the file service: Nextcloud is **one** provider (the one the owner runs), next to
> a generic WebDAV one, a local folder and, later, S3; ERI's own file system (ERI Files) will come after. Block B is split in
> two steps: documentation first (README, quickstart, features guide say what is true), then `packages/brain_core/files/`
> with `FileStore`. **Acceptance imposed on block B:** the `doc_id` of the `nextcloud` source stays the WebDAV href, byte for
> byte (a golden test), so the existing index is never re-embedded.

Design and plan. **Blocks C and D are implemented** (§784.8, branch `track/providers`), and the **local folder connector is available** (§784.9); A and the generic WebDAV part of B are not. The repository is public (MPL-2.0 since 2026-12-13, ADR 0011; it was AGPL-3.0-only when this section was written). Someone who clones it should not need
Nextcloud, and we should not build our own file manager, address book or note editor to make that true (ERI Task and ERI Note
were internalised on purpose; files are not). The rule of this section: **speak a standard (WebDAV, CardDAV, CalDAV,
IMAP/SMTP, S3), say what it was tried with, and prove it in CI against a light server.** Nothing here is implemented; every
statement about the code was read on `origin/main` (86cc5c98c) on 2026-11-30.

Non-goals, on purpose: no new file UI, no sync engine, no replacement of Paperless / Immich / Home Assistant (they are
already separate providers), no change to ERI Task (§36) or to the internal notes store (§246) beyond what is listed.

### 784.1 The honest map: what each capability uses today

State: **free** = works with nothing of Nextcloud; **tied** = Nextcloud is the only provider; **mixed** = a standard path
exists but a Nextcloud assumption leaks. «Separable» = how much code has to move to put a second provider behind it.

| Capability | Provider(s) today | The boundary in the code | State · separable |
|---|---|---|---|
| Files to index (the RAG sees them) | Nextcloud WebDAV only. Other sources are separate and do not need it: Paperless, Immich, SiYuan, AFFiNE, internal notes, calendar, Monica | `eri-brain-ingest/ingest_core/sources/nextcloud.py:47` (pass per linked account). Three Nextcloud-only bits in an otherwise plain WebDAV walk: the URL `…/remote.php/dav/files/<user>` (`:78`), the `/files/<user>/` marker that keeps accounts apart (`:68`), `nc:system-tags` for the exclusion tags (`:93`). doc_id = the WebDAV href; `source` is the literal string `nextcloud` (also `eri-rag-api/server.py:689`, `project_folders.py:49`). The `brain_core.connectors.Nextcloud` class (`packages/brain_core/connectors/nextcloud.py`) is a stub: `list`/`fetch` raise `NotImplementedError` («migrazione»), as in every connector | tied · **high** (one 270-line module, three constants) |
| Attachments «save to my cloud» | Nextcloud only (Paperless is the other target, for documents) | `brain-assist/assist/docstores.py:221-456` (`NextcloudConf`, `list_dir`, `resolve_folder`, `make_folders`, `free_name`, `put_new`, `put_replace`, `nextcloud_link`); tool `nextcloud_upload` `tools/files.py:277-413`; the name is also in `tools/__init__.py:229`, `tools/packs.py:148`, `ephemeral.py:63`, `undo_log.py:132`, `eval/policy.py:19` | tied · **high** (about ten functions behind one dataclass; the tool name is the wide part) |
| Project folders (chat projects, §21) | Nextcloud **and `local`** | `project_folders.py:49-51` already has `PROVIDERS = (nextcloud, local)` and the stored model carries `provider` (`knowledge_folders[{provider,path}]`). `local` (`project_local.py`, §21.10) is **read-only server folders**, admin roots `PROJECT_FOLDER_LOCAL_ROOTS`, allowed people `PROJECT_FOLDER_LOCAL_USERS`, realpath containment, secret files never listed: it was built for code repositories and nobody remembers it is a ready-made «local folder» provider. The rest of the module is typed on `NextcloudConf` (`conf_for :261`, `_propfind :288`, `ProjectFolders :664`, reindex `:1230+`); saving an answer writes to Nextcloud only | mixed · **medium** (~30 call sites, but the data model is already provider-aware) |
| Work project links (ERI Work §62, §104) | Nextcloud (`nextcloud_folder`) and ERI Note folder (`note_folder`) | `work_hub.py:587-720`, `work_merge.py:271`. They use the **space's** Nextcloud connector, never the person's. `note_folder` calls the Nextcloud Notes API directly (`work_hub.py:588,613`), so a work project's «Note» tab needs Nextcloud even for a person whose notes live in the internal store: §246.3 says work spaces have **no** notes (`work_space`) | tied · **medium** |
| Notes | Nextcloud Notes **or ERI's own store** (§246) | Selector `assist/notes_backend.py`, routes `assist/notes.py`, store `eri-brain-api/notes_store.py` (migration 0014), `assist/notes_migrate.py`, one contract suite run per backend (`tests/test_notes_contract.py`). Written-once choice: a person is never flipped by a lookup (§246.3). First use without a connector records `internal`. The quickstart/README still say «Nextcloud only today»: wrong; **Settings → Features is wrong too**: `features.py:100` ties the `notes` row to the Nextcloud connector, so a person on the internal store sees «missing». **Since block D** there is a Markdown/Obsidian export and import and an optional one-way mirror (§784.8) | **free** (except work-space note folders and the Features row) |
| Tasks | CalDAV (any), Vikunja | `assist/tasks/backend.py` (`TaskBackend`), `tasks/caldav.py`, `tasks/vikunja.py`, `tasks/resolve.py:85` (credentials: `tasks`, else `caldav`, else `nextcloud` connector). `profile calendar` ships Radicale + a Caddy that adds the `/dav/` prefix (`docker-compose.yml:1234-1296`, config `:1489-1535`). **Leak:** `tasks/caldav.py:133-134` and `connectors/caldav.py:83,97` read a URL that contains `/dav/` as the calendar home and any other URL as Nextcloud, appending `/remote.php/dav/calendars/<user>/`. A server whose DAV root is not `/dav/` (e.g. a `/dav.php/` or `/caldav/` layout) is mangled. Radicale only works because of the proxy trick. **Fixed in block C**: RFC 6764 discovery runs first, the legacy rule is the last resort (§784.8) | **free** · fixed |
| Calendar, «Today» | CalDAV (same code path as tasks), Google accounts mirror | `eri-brain-api/brain_api/calendar.py`, `ask.py:388`, `connectors/caldav.py`, ingest `sources/calendar.py`; Google: `brain_api/google_*.py` (self-only «Connect Google») | **free**, URL leak fixed in block C |
| Contacts | Monica CRM only | Reads/writes through `eri-brain-api/brain_api/crm.py` (Monica REST, 516 lines) and `ask.py:269`. The only link to an address book is `vdirsyncer/`: **one global pair**, Nextcloud master, `a wins` (`config.tmpl:12-16`), the Nextcloud CardDAV URL hard-coded (`config.tmpl:18`), env-driven (`entrypoint.sh`), the second-user block is commented out (`config.tmpl:30-48`). So the sync was neither per person nor generic: **block C** makes it both (§784.8; the old single pair still works unchanged). Monica itself is an overlay (`docker-compose.contacts.yml`: Monica + MariaDB, 1 GB limit each) | tied to Monica · CardDAV side **high**, Monica side **low** |
| Mail | IMAP/SMTP per person | `connectors/email.py:92` (+ `assist/tools/mail.py`, tests with `fake_himalaya.py`) | **free** (standard already) |
| Photos | Immich | `connectors/immich.py`, ingest `sources/immich.py` | free; no second provider, out of scope |
| Scanned documents | Paperless-ngx; scans on any WebDAV are OCR'd by the ingest (`ocr-proxy`) | `connectors/paperless.py`, ingest `sources/paperless.py` | free |
| Home automation | Home Assistant | `connectors/home_assistant.py` | free |
| Agents backup (§186) | Nextcloud only | `agents/backup.py`, `agents/routes.py:427-461` (`agents.backup_no_nextcloud`) | tied · high; another consumer of the same file interface |
| Notes trash | Nextcloud's own trash bin for Nextcloud notes (§74.5) | `notes.py:288`; the internal store has its own trash | free per backend |

**Outbound network guard:** `assist/mcp_client/netguard.py` (public-address check, `MCP_ALLOWED_NETWORKS`, vetted-IP
connection, no redirects) is used for MCP servers and `read_url` only. `docstores._dav`, `tasks/caldav.py`, the ingest
and the registry-driven connectors did not use it when this section was written. **Block C** moved it to `packages/brain_core/netguard.py` and put discovery, the task backend and the contacts plan behind it (§784.8). That was acceptable while the URL was the
owner's own Nextcloud; it is not acceptable once a person types a WebDAV/CardDAV URL (§784.5).

### 784.2 The provider design

One small interface per kind of data, **in `packages/brain_core`** (shared by brain-assist, eri-brain-ingest, eri-brain-api, which are
separate images), one adapter per standard, and the existing Nextcloud code as the first adapter. The
`brain_core.connectors` registry stays the place a person configures things; its `list/fetch` stubs are **not** used (a
migration of the whole ingest into them is a separate, larger refactor and not needed here).

#### (a) Files: `FileStore`

```
FileStore (async, one instance per person+connection)
  stat(path) -> Entry | None            children(path) -> [Entry]          # Depth:1, never infinity
  walk(path, limits) -> iterator[Entry] # bounded breadth-first, for the indexer
  read(path, max_bytes) -> bytes        write_new(folder, name, data)->name  # never overwrite: `name (2).ext`
  write_replace(path, data)             mkdirs(path)                         delete(path)  # for undo
  link(path) -> url | None              capabilities: {etag, tags, trash, public_link}
Entry = {name, path, is_dir, size, mime, modified, etag}
```

It is exactly what `docstores.py` and `project_folders.py` already do against one dataclass; the work is lifting it, not
inventing it. Adapters:

1. **`WebDavStore`** (generic; covers Nextcloud, ownCloud/oCIS, SFTPGo, Synology/QNAP WebDAV, `rclone serve webdav`,
   Apache `mod_dav`). Config: a **base URL that is the person's WebDAV root as the server shows it** (no URL
   construction), user, app password/password, optional sub-folder. `flavor` is a preset, not a mode: `nextcloud` builds
   `…/remote.php/dav/files/<user>/` from the server URL as today (existing connector unchanged, zero migration),
   `owncloud` accepts the same (oCIS answers `/remote.php/dav/files/<user>` and `/dav/files/<user>`),
   `generic` takes the URL as given. Change detection: `getetag`, falling back to `getlastmodified`+`getcontentlength`.
   Exclusion: Nextcloud keeps its system tags (capability `tags`); every flavor also honours a **`.nobrain` marker file**
   in a folder (same name as the notes rule §246.5; one file excludes the subtree), so exclusion never depends on a server
   feature. Same-origin href check stays (`nextcloud.py:57`: a hostile server must not get Basic credentials sent
   elsewhere). `Depth: 1` only, `NEXTCLOUD_MAX_DIRS`-style limit kept as `FILES_MAX_DIRS`.
2. **`LocalDirStore`**: a directory of the server (a bind mount). Roots are **admin-declared** and mapped to a person
   or a shared scope: `FILES_LOCAL_ROOTS="alice=/srv/alice;family=/srv/family"`, `FILES_LOCAL_RW=…` for write roots
   (default read-only, as `project_local.py`). It reuses `project_local.py`'s rules as a library (realpath containment,
   skip dirs, secret-file names, token redaction) instead of copying them. This is the zero-service option for
   «I have a folder of PDFs»: it needs no server at all, and the ingest walks it with mtime+size as the version.
3. **`S3Store`** (later phase): `list_objects_v2` with prefix = folder, ETag as version, `put_object` with
   `If-None-Match: *` for never-overwrite. Config: endpoint, region, bucket, access key id/secret, prefix, path-style flag.
   Servers to try, by licence (we only talk to them over the network, we do not link or ship them, so their licence
   does not reach ERI; it matters to someone who bundles them): **Garage** (AGPL-3.0, tiny), **SeaweedFS**
   (Apache-2.0), **Ceph RGW / Backblaze B2 / Cloudflare R2 / AWS** (managed or large). MinIO is **not** the default
   test target: AGPL-3.0 and its community edition has been cut back; re-check before ever picking it.

**The boundary that must stay clear.** Two different jobs use the same interface and must not be merged:

| | Source of files to index | Project folders and attachments |
|---|---|---|
| Direction | read-only, recursive, scheduled (every 6 h) | interactive: browse, read, **write-new**, never overwrite |
| Where it runs | eri-brain-ingest | brain-assist |
| Scope | the whole configured root, per person (or shared account with folder rules) | a **chosen** folder inside a store, per project / per turn |
| Identity of a document | `source` + doc_id = path (stable across runs) | the same doc_id, because project scoping filters the RAG by doc_id prefix (§21.4) |
| Failure | a pass is skipped and logged | an `ApiError` the app shows |

The link between them is only the doc_id convention. **New `source` values:** `nextcloud` stays for the Nextcloud flavor
(no re-index, no change for the owner's install); `webdav` and `local` are new sources; `eri-rag-api/server.py:689`'s
default list gains them; `project_folders.PROVIDERS` grows from `(nextcloud, local)` to `(nextcloud, webdav, local[, s3])`
with a provider id **plus a connection name** (`{provider:"webdav", connection:"office", path:"/Work"}`), because a
person may have two WebDAV stores. **Never link the same server twice** (once as `nextcloud`, once as `webdav`): two sources
would index the same files twice. The connector form says so, and the ingest refuses a `webdav` URL that equals a linked
`nextcloud` URL.

Tool and link names: a provider-neutral **`file_upload`** replaces `nextcloud_upload` as the canonical tool name;
`nextcloud_upload` stays as an alias for one release (the name sits in the prompt, the confirm lock, the undo log and the
eval policy; renaming without an alias breaks stored confirmations). Work links: `nextcloud_folder` keeps working and
gains a sibling **`files_folder`** (`{connection, path}`); `note_folder` is decided in (b).

#### (b) Notes: is a «Markdown folder» backend needed?

**Recommendation: no live Markdown-folder backend. Internal store plus Markdown import/export is enough.** Reasons:

- The public contract `/v1/notes/*` (§246.2) is strict: strong ETag/`If-Match`, `prune_before` («a note missing from the
  list was deleted»), list ETag, trash with restore under the same id, per-note images and ink strokes. A folder of `.md`
  files edited by Obsidian, Syncthing or a git client at the same time breaks those guarantees: the file can change under
  us between two phone syncs, a vault re-sync can delete notes and the phones would **throw their notes away** on the
  next list (exactly the failure §246.3 was designed to prevent). Making it safe means a third store plus a third column in
  the contract suite and a conflict policy, for a use case («I edit in Obsidian and in ERI at once») that is a sync problem.
- What people actually need is **not to be locked in**: export all notes as Markdown (one file per note, folders = categories,
  YAML frontmatter `title`, `created`, `modified`, `favorite`, `tags`, images beside the note in `.attachments.<id>/`, an
  Obsidian-compatible vault), and import the same shape. That is a few hundred lines on top of the existing
  `NoteService` and `notes_migrate.py`'s id/attachment rewriting.
- Optional, small, and honest about its direction: a **one-way mirror job** («write my notes into a Markdown folder on my
  store each night») through `FileStore.write_replace`, so Obsidian/Git/Syncthing users get read access. Read-only on the
  other side: ERI stays the source of truth. A git remote is just a folder that something else commits; ERI does not run git.
- Work-space note folders (`note_folder`, §62/§104): in a work space they need Nextcloud Notes today. With the internal
  store they would need a `space` dimension on `brain_notes`. This is the only real gap; it is **not** in this section's
  phases (notes stay personal, §246.3) and the work project's «Note» tab simply says «needs Nextcloud Notes» until a
  later decision.

#### (c) Contacts: CardDAV

What exists: Monica (REST) as the CRM, one global vdirsyncer pair Nextcloud ⇄ Monica. What the `calendar` profile gives:
**Radicale speaks CardDAV as well as CalDAV** (same server, the collection type decides), so the bundled server can host
the address book with no new container. **Not verified in this repository**: nothing creates an address-book
collection in Radicale today (`install/calendar_provision.py` creates only the `Personal` calendar). First task of the
phase is a probe: `MKCOL` with `addressbook` resourcetype, `PUT` a vCard 3.0 and 4.0, `REPORT`, through the same Caddy.
What would be needed:

1. **Keep Monica as the CRM** (relationships, notes, reminders, birthdays, the `crm` layer of `/v1/ask`); do not rewrite it.
   Make **CardDAV the sync/input**, generically: `vdirsyncer/config.tmpl` takes the side `a` URL from the connector
   (`carddav` connection: URL **as the person's address-book collection**, user, app password), one pair **per person**
   rendered from the registry (not from env), the Nextcloud URL no longer hard-coded. `a wins` stays the default (the
   address book is the master, Monica enriches), `monica wins`/`two-way` selectable. The Nextcloud preset still builds
   `/remote.php/dav/addressbooks/users/<user>/contacts/`.
2. **DAV discovery (RFC 6764)** as a shared helper for CardDAV and CalDAV: `/.well-known/{carddav,caldav}`, then
   `current-user-principal`, then `addressbook-home-set` / `calendar-home-set`. It also removes the CalDAV leak of
   §784.1 (a person pastes the server URL, ERI finds the collection) while an explicit collection URL still wins.
3. **Radicale provisioning**: `calendar_provision.py` also creates the `contacts` address book per person; the `crm`
   rows in Features stay «needs Monica» because the CRM is Monica.
4. **Later, only if asked:** a `ContactsBackend` that reads CardDAV directly (name, phone, e-mail, birthday) for people
   without Monica, feeding the same `crm` layer read-only (`/v1/crm/contacts` shape). Not in the phases: it duplicates
   half of Monica for people who may not need relationships/notes at all, and the caller-ID index (`/v1/crm/phone-index`)
   and birthday notify (`crm.py:315-372`) would need a second implementation.

#### (d) Registering a provider: how a person chooses

- **Connector** = one file in `packages/brain_core/connectors/` (`CONTRIBUTING.md` there: one file, appears in Settings
  after a restart, no migration). New: `webdav` (category `documenti`, fields `url`, `user`, `password` secret, `path`,
  `flavor`, `name`), `carddav` (category `contatti`), `s3` (phase 4). `local` was first planned as admin-only config (a typed
  server path is a hazard). **Superseded by §784.9**: the person types a path *relative to one operator-declared root*
  (`ERI_LOCAL_FOLDERS_ROOT`, mounted read-only from `ERI_FOLDERS_DIR`), which removes the hazard of a free server path (it does not make one person's folder private from another: see the user allowlist in §784.9);
  the roots-per-person map (`FILES_LOCAL_ROOTS`) stays planned for block B.
- **Where it appears:** Settings → Connected modules (the `collegamenti` section) lists the connectors; each row has the
  «Provato con» line from §784.3 and a **Test** button that runs the provider check (the same code as CI, §784.3).
- **Choosing**: capabilities whose data lives in the provider (notes, tasks) record the choice **once and never re-derive
  it** (§246.3 is the rule; tasks resolve by the `tasks` connector first, §36.1). Capabilities that only **read** from
  many sources (files to index) are additive: every linked source is indexed. Upload target and project folders are explicit:
  the folder carries its `{provider, connection, path}`; `nextcloud_upload`/`file_upload` without a folder uses the
  connection marked `default` in the connector.
- **Env and compose:** `FILES_LOCAL_ROOTS`, `FILES_LOCAL_USERS`, `FILES_LOCAL_RW`, `FILES_MAX_DIRS`, `FILES_MAX_BYTES`
  (the existing `PROJECT_FOLDER_LOCAL_*` names keep working as aliases). No new profile is needed for the providers
  themselves; test servers are CI-only (§784.3). A bundled file server is decision 3.

#### (e) Security model

- **Credentials** per person in the connector registry; secret fields are sealed by eri-brain-api like every connector secret
  (`registry.is_secret`, masked to the browser). `webdav`/`carddav` passwords are app passwords where the server has them.
  Logs and errors never carry the URL with userinfo, the password or the `Authorization` header: the existing messages
  («Nextcloud not reachable (TimeoutException)») are the pattern; a test asserts the shared client's exceptions are
  rewritten, and `X-Filename`-style headers are not logged. Shared accounts (`family`) never borrow somebody's connection
  (existing rule `docstores.py:237`).
- **SSRF:** move `netguard` to `packages/brain_core/netguard.py` (MCP keeps importing it). Every `FileStore`/CardDAV/CalDAV
  client resolves the host once, requires a public address **or** a CIDR/host in the allowlist, connects to the vetted IP
  with `Host`/SNI kept, no redirects, metadata addresses always refused. The allowlist variable becomes
  `OUTBOUND_ALLOWED_NETWORKS` / `OUTBOUND_ALLOWED_HOSTS` with `MCP_ALLOWED_*` as fallback so an install that already
  configured it is covered. Because home installs live on the LAN, the guard has two modes: **`warn`** (log only) for
  connections that existed before this section (Nextcloud, CalDAV, the owner's Monica) so nothing breaks on upgrade, and
  **`enforce`** for every new `webdav`/`carddav`/`s3` connection and for any URL typed by a non-admin; the installer
  prompts for the LAN CIDR once. `Test` runs the guard and says which rule refused.
- **Local roots:** admin-only, realpath containment, no symlink escape, secret-looking files skipped, binaries and
  oversize files skipped, writes only under `FILES_LOCAL_RW` roots and never overwrite.
- **Hostile server:** same-origin href check, size caps before download, Depth:1, directory-count limit, text extraction
  stays in the existing bounded paths. A project file served to the dashboard keeps `Content-Security-Policy: sandbox`
  and `nosniff` (§21.3).

#### (f) Migration between providers, where it makes sense

| Data | Move | How |
|---|---|---|
| Notes | exists, both ways | `assist.notes_migrate` (§246.4); add Markdown export/import (b) as the neutral format |
| Files | nothing moves (files stay where they are); the **index** is rebuilt | linking a new source indexes it; unlinking an old one must remove its documents: verify the ingest's stale-deletion handles a source that disappears (it deletes per source/account marker, `nextcloud.py:64-70`), add an explicit `purge source` otherwise |
| Project folders | rewrite the provider of a link | a script `assist.project_folders_move --from nextcloud --to webdav:<connection>` that rewrites `knowledge_folders` after a path check, dry run by default, like the notes migrator |
| Tasks | exists for Vikunja → CalDAV | `assist/tasks/migrate.py` (§36.7); CalDAV → CalDAV is a copy by UID, add if asked |
| Contacts | vdirsyncer is the migration (two-way) | one-off `vdirsyncer sync` between two storages; no custom code |
| Agents backup | the file moves with the files | `write_replace` to the new store |

### 784.3 «Tried with» matrix and automatic checks

Status words, used verbatim in the docs and in Settings: **CI** = exercised by an automated check against a real server
on every relevant change; **Used** = running in the maintainer's own installation, no automated check; **Mock** = unit
tests against a fake or mocked server only; **Untested**. A row is never promoted without a check that can fail.

Today:

| Provider | Standard | Status today |
|---|---|---|
| Nextcloud (files, notes, CalDAV, CardDAV via vdirsyncer) | WebDAV, CalDAV, CardDAV + its Notes API | **Used** (maintainer); CalDAV code is verified against sabre/dav; **Mock** in CI (`tests/fake_caldav.py`, `fake_notes.py`) |
| Radicale (calendar + tasks) | CalDAV | **CI** (`install-smoke.yml`, job «Profilo calendar»: event round-trip + task round-trip, `install/calendar_check.py`) |
| Vikunja (tasks) | its REST API | **Mock** (mocked API); migration tool exists |
| Paperless-ngx, Immich, Home Assistant, Stalwart (IMAP/SMTP) | their APIs / IMAP | **Used**; Mock for the mail client (`fake_himalaya.py`) |
| Google Calendar mirror | Google API | **Used** |
| Generic WebDAV, ownCloud/oCIS, SFTPGo, NAS over WebDAV | WebDAV | **Untested** (no adapter yet; planned) |
| Folder of notes on the server: Obsidian vault, Logseq graph, mounted NAS share, Markdown/text/PDF/docx (§784.9) | the file system | **Mock** (offline tests on a temporary directory: containment, symlinks, incremental, deletion, caps); no real vault or SMB/NFS mount exercised |
| Markdown export/import of notes (Obsidian vault) | Markdown + YAML front matter | **Mock** (unit tests over the real notes router); round trip proven, not opened in Obsidian itself |
| Radicale CardDAV (address book, vCard 3.0/4.0, discovery, vdirsyncer sync) | CardDAV | **CI** (`providers.yml`, `install/carddav_check.py`); probed by hand first, §784.8 |
| S3 | S3 | **Untested** (phase 4) |

Target CI matrix (one reusable check per provider, `install/provider_check.py`, run as a job of `install-smoke.yml` or its
own workflow `providers.yml`; each check is an ordinary script like `calendar_check.py`, so a person can run it against
their own server from Settings → **Test**):

| Check | Server image (pin by digest as the repo does) | Why this one | Size / memory (estimates, **measure in the PR**) | Licence of the server | Runs |
|---|---|---|---|---|---|
| WebDAV generic | `rclone/rclone` → `rclone serve webdav /data --user u --pass p` | lightest WebDAV there is, a different implementation from Nextcloud's sabre | ~60 MB image, <50 MB RAM, starts in <2 s | MIT | every PR touching files |
| WebDAV, a real file server | `drakkan/sftpgo` (WebDAV on its own port, per-user home) | what a self-hoster actually runs; users via API | ~100 MB image, ~80 MB RAM | AGPL-3.0 (server only talks over network) | every PR touching files |
| ownCloud / oCIS | `owncloud/ocis` (single binary; `/remote.php/dav/files/<user>`) | the `owncloud` flavor and a DAV layout different from both above | ~200 MB image, 300-600 MB RAM, 15-30 s to start | Apache-2.0 | nightly + PRs touching `webdav` |
| CardDAV + CalDAV | `kozea/radicale` (already in the repo, `calendar` profile) | already pinned and CI-proven for CalDAV | already in use (`mem_limit 256m`) | GPL-3.0 | every PR touching DAV |
| Nextcloud | `nextcloud:apache` + a DB, via `occ` | the reference implementation: flavor `nextcloud`, tags, Notes, trash bin | ~1.1 GB image + DB, 1-2 GB RAM, 1-3 min to install | AGPL-3.0 | **manual / weekly**, never per PR |
| S3 (phase 4) | `dxflrs/garage` (and SeaweedFS as second) | small, S3-compatible | ~25 MB image / ~80 MB | AGPL-3.0 / Apache-2.0 | PRs touching `s3` |

What each check does (same shape, one script): create the person's connection through the registry API (password sealed,
never printed), `children` an empty root, `write_new` twice with the same name (second becomes `name (2).ext`), `read` it
back, `walk` with a nested folder and a `.nobrain` marker (excluded), a changed file changes the version, `delete`, a
href pointing to another origin is ignored, an address inside a private range is refused in `enforce` mode, and the log
contains no password. For the indexer, one pass of `eri-brain-ingest` over the server and a search through `eri-rag-api`
that finds the file's sentence (the same «round-trip through ERI's own code» principle as `calendar_check.py`).
The CardDAV check does `MKCOL` addressbook, vCard in, vdirsyncer sync to a stub Monica API, vCard back. oCIS notes:
it disables HTTP Basic auth unless `PROXY_ENABLE_BASIC_AUTH=true` and uses app tokens otherwise; the check must say which it
used. None of the servers' data is real: synthetic names and files only.

The «Provato con» line in the docs is **generated** from the last green run of these checks (a small JSON written by CI,
`docs/install/tried-with.json`, rendered into the README table by `scripts/`), so it cannot drift into a claim nobody tests.

### 784.4 What to say in the README and in Settings → Features

Rule: every row says what works **without** Nextcloud, with the status word of §784.3. Replace the two README rows
«**today: Nextcloud only**» (lines 83-84) and the sentence in `docs/install/quickstart.md:27` with:

| Feature | Needs | Works today without Nextcloud? |
|---|---|---|
| Tasks | a CalDAV server or Vikunja | **Yes**: bundled Radicale (`calendar` profile, CI), any CalDAV server (address found by discovery, not guessed), Vikunja |
| Calendar, «Today» | CalDAV | **Yes**: same |
| Notes (ERI Note) | nothing, or Nextcloud Notes | **Yes**: ERI's own store (default for a person without Nextcloud); Nextcloud Notes optional; **Markdown / Obsidian export and import** (zip) and an optional nightly one-way mirror into a folder (block D) |
| Files in search | a file source | **Partly**: Paperless, Immich, SiYuan, AFFiNE, notes, calendar are indexed without it; **your folders of files need Nextcloud today**; WebDAV and server folders planned |
| «Save this to my cloud», project folders, agent backup | a file store | **No** today (Nextcloud); read-only server folders for projects exist (`local`); WebDAV planned |
| Scanned documents | Paperless-ngx | Yes, a separate service |
| Photos | Immich | Yes, a separate service |
| Contacts | Monica | Monica yes (own overlay); address-book sync **per person** with any CardDAV server: Nextcloud, Radicale (bundled, CI), Baikal, SOGo… (block C; Radicale is the one proven in CI) |
| E-mail | any IMAP/SMTP | Yes |
| Home | Home Assistant | Yes |

Settings → Features (`assist/features.py`): the `notes` row stops following the Nextcloud connector (ready when the person
has either store; this is a bug fix, §784.6 PR A); `files` splits into `files_index` («your files in search»), `files_save`
(«save to a cloud folder») and the contacts row gets a second state for the sync. Each `needs` key is a client-translated
string: new keys go through the i18n flow (en first, Weblate for the rest). Each row's action points to the connector card; a
`webdav` row says «provato con» from the generated JSON. The sentence «Honestly: without Nextcloud, about half of the
features are not available» (README line 104) is rewritten from the table, with the numbers recounted.

### 784.5 Phases: few, large pull requests

Estimates are agent-days (one agent, tests included, CI time excluded). Order matters: A is independent and can go first.

| PR | Content | Days | Depends on |
|---|---|---|---|
| **A. Honest docs and Features fix** | README table (§784.4), quickstart sentence (coordinate: another agent is already editing it), `features.py` `notes` row, i18n keys, contract test for the rows, `docs/install/tried-with.json` seed with today's statuses | 1 | none |
| **B. FileStore + WebDAV + local + checks** | `packages/brain_core/files/` (interface, `WebDavStore`, `LocalDirStore`), `brain_core/netguard.py` (moved), `webdav` connector, `docstores` rewritten over `FileStore` (Nextcloud flavor = same bytes on the wire), generic ingest source (`webdav`/`local`, `.nobrain`), `project_folders` provider+connection, `file_upload` + alias, agents backup over `FileStore`, provider check script + CI jobs for rclone, SFTPGo, oCIS, Settings **Test** button | 8-9 | A (docs), netguard decision in 784.2(e) |
| **C. CardDAV and DAV discovery** (done, with D, branch `track/providers`) | RFC 6764 helper, CalDAV URL leak fixed, `carddav` connector, per-person vdirsyncer pairs from the registry, Radicale address book in `calendar_provision.py`, CardDAV check in CI | 4-5 | none (B for the guard) |
| **D. Notes export/import (+ optional mirror)** (done, with C; the mirror writes to a local folder today, to a `FileStore` once B exists) | Markdown/Obsidian zip export and import over `NoteService`, one-way folder mirror job through `FileStore`, tests in the contract suite | 3 | B for the mirror only |
| **E. S3 (optional)** | `S3Store`, `s3` connector, Garage + SeaweedFS checks | 4 | B |

Total A-D about 16-18 days, E +4. **Conflicts with work in progress:**
- **Kanban / ERI Work (§778, §779, worktree `kanban-board`):** both touch `work_hub.py`/links; PR B adds `files_folder` and keeps
  `nextcloud_folder`, so it must land after the Kanban links change or rebase on it; do not rename link kinds.
- **Corpus docs-index (§781):** reads ZIM and repositories into its own index for the coding model, not through eri-brain-ingest or
  the RAG; no code overlap. Reuse of `*_LOCAL_ROOTS` naming only. If §781 adds a «local path» setting, align the variable
  name with `FILES_LOCAL_ROOTS` before either ships.
- **i18n (Weblate, resources moves):** PR A and B add Features/connector strings; add en keys and let Weblate carry the rest,
  do not hand-edit locales. Android resource moves in flight do not touch brain-assist.
- **Notifications (§775):** none (no notification path here).
- **Install smoke:** B and C add jobs to `install-smoke.yml`; the file is also touched by the CI-reduction branches
  (`ci/riduzione-build`, `ci/fail-fast`): rebase, and put the new checks in their own workflow `providers.yml` to avoid
  conflicts and to keep PR time down (path filters: `packages/brain_core/files/**`, `eri-brain-ingest/**`, `vdirsyncer/**`).

**Risks.** (1) WebDAV dialects differ (etag presence, href encoding, `getlastmodified` format, Depth rules, `PROPFIND` on
files): the three CI servers are chosen to differ; an adapter bug that changes a doc_id re-indexes everything, so the
Nextcloud flavor must reproduce today's doc_ids byte for byte (a golden test over a recorded PROPFIND). (2) oCIS basic-auth
and app-token behaviour may need a different credential flow: treated as a finding of the check, not hidden. (3) The SSRF
guard in `warn` mode is a deliberate softness for existing installs; documented, with the switch to `enforce`. (4) Two
connections to the same server index files twice (refused by the ingest). (5) Rewriting `docstores` touches the confirm
lock, undo log and eval policy through the tool name: the alias keeps the old name alive for a release. (6) Radicale's CardDAV
is untested here: if the probe fails, PR C ships without the bundled address book and says so. (7) A WebDAV account with
millions of files: bounded walk, per-pass cap, same as today.

### 784.6 Decisions for the owner (max three)

1. **Notes: no live Markdown-folder backend** (recommended). Internal store + Markdown/Obsidian export and import, and an
   optional one-way nightly mirror, instead of a third live store. Reason: the notes contract deletes what is missing from a
   list, and an external editor makes that dangerous; the need is to not be locked in, which export covers. Alternative:
   build the live folder store, at about +6 days and a third column in the contract suite.
2. **Contacts: keep Monica as the only CRM and make CardDAV the generic sync** (recommended), not a second contacts backend.
   People without Monica get CardDAV address-book sync only if they run Monica (two containers, 2 GB limit); a direct
   read-only CardDAV backend for them stays «if asked». Alternative: build that backend now (+4 days, a second
   implementation of caller-ID and birthdays).
3. **Do not bundle a file server in compose; ship the WebDAV/local providers and the checks** (recommended). The zero-service
   path is the `local` folder (a bind mount); anyone who wants a server picks one from the «provato con» list. Alternative:
   a `files` profile with SFTPGo (+1 day, AGPL server shipped as an optional container, one more thing to keep updated). The
   S3 phase (E) is deferred by the same reasoning, until someone asks.

### 784.7 Tests and what is verified

What was **verified** on 2026-11-30 by reading the code: the map in §784.1 (paths and lines as
quoted), that `docstores`/`tasks`/ingest do not use `netguard`, that no Markdown export of notes exists, that nothing created a
Radicale address book (until block C), that `features.py:100` ties the notes row to Nextcloud, that `nextcloud_upload`'s name is in the five
files listed. **Verified for C (2026-11-30):** Radicale 3.9.2 does CardDAV (`MKCOL` addressbook, `PUT` vCard 3.0 and 4.0, `REPORT`, `.well-known` and `current-user-principal`), see §784.8. **Not verified:** SFTPGo, oCIS, rclone or Garage with ERI's code, Nextcloud/Baikal/SOGo CardDAV discovery against the real servers (only mocked layouts), Obsidian opening the exported vault, image sizes
and memory (estimates), the licence states of third-party servers beyond the usual published ones (re-check before shipping a
bundle), and whether the ingest's stale-deletion removes the documents of a source that is unlinked.

### 784.8 Implementation of blocks C and D (branch `track/providers`, 2026-11-30)

**Radicale probe (first task of C, done).** Radicale 3.9.2 (pip, no container) with htpasswd and `owner_only` rights: `PROPFIND
/.well-known/carddav` answers `301 Location: /` (a **relative** redirect, which the discovery handles), `PROPFIND /` gives
`current-user-principal` `/alice/`, the principal gives `addressbook-home-set` `/alice/` and `calendar-home-set` `/alice/`,
`MKCOL /alice/contacts/` with the `addressbook` resourcetype is `201`, `PUT` of a vCard 3.0 and a 4.0 is `201`, `REPORT
addressbook-query` returns both. So **no new container**: the `calendar` profile's Radicale hosts the address books, and
`install/calendar_provision.py` now creates `contacts` next to `personal`. The check runs in CI (`providers.yml`, Radicale from a
hash-pinned lock, no Docker).

**DAV discovery (`packages/brain_core/dav.py`).** `url` → `/.well-known/<service>` → `current-user-principal` → `*-home-set` →
(CardDAV) the address books by `PROPFIND Depth:1`. Rules: credentials only to the typed origin (a redirect or a home-set on another
origin is refused), redirects followed by hand (5 hops), responses capped at 2 MB and refused with a DTD, errors carry the host and
the step, never the URL, user or password. Results are cached per (kind, URL, user), ten minutes, failures two. `DAV_DISCOVERY=off`
is the kill switch. The CalDAV leak of §784.1 is closed this way: `connectors/caldav.py` `collections_home` and `dav_root` read the
cache, `tasks/caldav.py` (`CalDavBackend.discover()`, called by the resolver), the calendar endpoints of eri-brain-api, the Google mirror
worker and the ingest run discovery first. An explicit `/dav/` CalDAV URL is used as typed, as always, and a server that does not
answer discovery keeps the Nextcloud layout: **nothing that worked stops working**.

**Guard (`packages/brain_core/netguard.py`).** Moved, not copied: `brain-assist/assist/mcp_client/netguard.py` is now a shim that
*is* the shared module. `OUTBOUND_ALLOWED_NETWORKS` / `_HOSTS` win, `MCP_ALLOWED_*` still count. Modes: `OUTBOUND_GUARD_MODE=auto`
(default) is **warn** for kinds that existed before (`caldav`, `nextcloud`) and **enforce** for new ones (`carddav`, later `webdav`,
`s3`); `warn`/`enforce` force one mode. Applied to discovery, to every request of the task backend, and to the contacts plan. **Known
limit, said plainly:** only discovery pins the vetted address; the later calendar/CardDAV requests re-check the host (cached 60 s) but
connect by name, so a DNS answer that changes in between is not caught, and `vdirsyncer` connects by itself. The same-origin rules and
the per-person credentials are what bound the damage.

**Contacts sync: vdirsyncer kept, rendered per person.** The simplest *safe* choice: Monica's CardDAV endpoint plus vdirsyncer already
does two-way sync with conflict rules; a direct implementation would be a second sync engine with a lossy vCard↔Monica mapping.
`vdirsyncer/syncer.py` (stdlib only) replaces `entrypoint.sh` + `config.tmpl`. It asks eri-brain-api for
`/v1/internal/contacts/sync-plan` (service token; `brain_core/contacts_sync.py`): one pair per person with a `carddav` connection **and**
their own Monica (token + the new field `dav_email`), named `p_<sha1(user)[:10]>`; a person without Monica is skipped with a reason,
never paired with somebody else's. `a wins` is the default, `master: monica` flips it. The historical environment pair is rendered
byte for byte as before (`nc_monica_<profile>`, so vdirsyncer's saved state still applies); a plan pair for the same Monica login is
dropped (one writer per book). Values are JSON-quoted in the config (a hostile value cannot add a line), the config is `0600`, and
vdirsyncer's output is logged only after every secret in it is replaced. `carddav` is a connector (`brain_core/connectors/carddav.py`):
URL (server or address book), user, app password, optional address-book name, `master`, `flavor` (`nextcloud` = fall back to
`/remote.php/dav/addressbooks/users/<user>/contacts/` when the server does not answer discovery). The **Test** button is the discovery
itself (outcome codes only). Proven against a real Radicale **and the real vdirsyncer** by `install/carddav_check.py --vdirsyncer`.

**Notes as Markdown (`brain-assist/assist/notes_markdown.py`).** `GET /v1/notes/export` → a zip that is an Obsidian vault: one `.md`
per note, folders = categories, front matter `title`, `modified` (ISO, UTC), `favorite`, `category`, `eri_id`; images and drawings in
`_attachments/<id>/` with links rewritten to relative paths. **Deviations from §784.2b, on purpose:** the attachment folder is
`_attachments/<id>/` and not `.attachments.<id>/` because Obsidian does not index dot-folders (the links would not render); there is no
`created` (the store keeps only `modified`) and no `tags` (the store has none). `POST /v1/notes/import` takes the same zip or any
Markdown/Obsidian vault: lenient YAML-subset front matter (no PyYAML dependency), `![](rel.png)` and `![[pic.png]]` found in the zip
become attachments, the folder is the category, `.obsidian/` and dot-folders are skipped, a hostile zip is bounded (members, unpacked
size, per-file size, no path is ever written to disk). **Dry run unless `apply=true`**; idempotent by a `source_ref` made of the vault id
and the note's ERI id or path. Only the **internal store** is covered: a person in Nextcloud Notes already has Markdown files in their
Notes folder, and gets `409 notes.internal_only` pointing to `assist.notes_migrate`. CLI: `python -m assist.notes_markdown export|import`.
**Mirror:** the `notes-mirror` job (host cron, like the others; off unless `NOTES_MIRROR_ROOTS=alice=/srv/…`) writes the same vault into
an admin-declared folder, per note only when its ETag changed, **overwrites only files it wrote** (manifest `.eri-mirror.json`), skips
and reports a file that is somebody else's, never follows a symlink out of the folder, and refuses to delete when the list is empty or
more than half would go (the failure the notes contract warns about). The target is a local folder today; block B adds a `FileStore`
sink next to `LocalDirSink`.

**Not done here, still open:** the `files_index`/`files_save` split of Features and the README/quickstart rows (another agent), the
Nextcloud-through-vdirsyncer path against a real Nextcloud, a `webdav` connector (block B), and the Features row for the contacts sync
state (the sync status is only in the vdirsyncer log for now).

### 784.9 Local folder connector (available, `local_folder`)

One file, `packages/brain_core/connectors/local_folder.py`, plus the ingest source `eri-brain-ingest/ingest_core/sources/local_folder.py`
(registered in `run_all` as `local_folder`). It is the zero-dependency way to use ERI on your own notes: no Nextcloud, no
account, no token, no network. It implements the «local» part of §784.2(a) for the **read-only indexing** side only; it is not
the `FileStore` (no write, no project folders) and does not replace block B.

- **Configuration.** Operator: `ERI_FOLDERS_DIR` (absolute host path, `.env`) is bind-mounted **read-only** at `/data/folders`
  in `eri-brain-ingest` (`ERI_LOCAL_FOLDERS_ROOT`); unset, a named empty volume is mounted and the core is unchanged. `ERI_LOCAL_FOLDERS_USERS` limits who may use it: compose defaults it to the primary user (`INGEST_USER`), `*` opens it to every
  person with an account (then mount only what all of them may read; a person may point at any sub-folder of the mount). Person: connector `local_folder` (category `note`, per-person, `multi` not used): `path` (relative to the root,
  required), `pdf`, `docx`, `ignore`, `max_mb` (default 25, hard 200), `max_files` (default 20 000, hard 200 000).
- **Containment.** The typed path and the root both go through `realpath` before comparing; `..`, NUL bytes, absolute paths
  outside the root and a configured folder that is a symlink out of it are refused. Inside the tree directory symlinks are never
  followed and a file symlink is listed only if its target is still under the root. `read_bytes()` re-checks at read time, so a
  forged or stale ref cannot read outside.
- **What is indexed.** `.md .markdown .txt .org .rst` (read by the connector), `.pdf` and `.docx` (read by the ingest through
  the existing `extract_text`: PDF text layer, then OCR through `ocr-proxy` when `OCR_PROXY_URL` is set, else the text layer
  only). No `.odt`: there is no dependency-free path in the repo.
- **Markdown.** Front matter (a small reader, not PyYAML: `title`, `tags`/`tag`, `date`/`created`, `nobrain`), `[[wikilinks]]`
  (`[[a|b]]` → `b`, `[[a#h]]` → `a > h`; targets kept in `metadata.links`), `![[embeds]]` and `%%comments%%` dropped, inline
  `#tags` (not in code, not `old PR 123`), Logseq `tags::`. The title is the front matter, else the first `# H1`, else the file name.
- **Exclusions.** Names starting with `.` (`.obsidian`, `.git`, `.trash`, `.stfolder`), `node_modules`, Synology/Windows
  recycle bins, Logseq `bak`, Office lock files `~$*`, secret-looking file names (list copied from `brain-assist/assist/project_local.py`, which a library cannot import, plus `*password*`), the operator's `INGEST_EXCLUDED_PATHS` (applied in the ingest source), extra names from `ignore`. A **`.nobrain`** file excludes the folder and
  its subtree (same name as §246.5 and the Nextcloud tag); `nobrain: true` or the tag `#nobrain` in a note excludes that note
  and removes it from the index if it was there.
- **Incremental.** `version = mtime_ns-size`; the ingest keeps it per person in `.ingest-state.json` (`_local_folder`) and does
  not even open an unchanged file (so an unchanged scanned PDF is not OCR'd again); a changed version is re-read and compared
  by content hash, so a `touch` re-embeds nothing. `doc_id = local_folder:<path relative to the root>`, so narrowing or moving
  the configured folder removes what falls outside it. A file or note that disappears, or becomes `nobrain`, has its chunks and
  Markdown mirror removed.
- **Failure rule.** An unusable folder, an unmounted root or more files than `max_files` skips the cycle with an error and
  **deletes nothing**: an empty list must never be read as «everything was deleted».
- **Distillation.** Indexed documents are queued for the weekly distiller exactly like Nextcloud files.
- **Still planned (block B, unchanged):** generic WebDAV (ownCloud, oCIS, SFTPGo, NAS over WebDAV), S3, the `FileStore`
  interface, `FILES_LOCAL_ROOTS` per person, local folders as chat-project folders.
- **Not verified:** a real Obsidian vault or Logseq graph, a real SMB/NFS mount, OCR of a scanned PDF through this source, the
  dashboard form rendering (it is generated from the field declarations), and a first sync of a very large folder on slow
  storage. CI covers the connector (`test_local_folder.py`) and the pipeline around it (`test_ingest_local_folder.py`) offline.
