# ERI Files: sharing a folder (server plan, before S5)

**Status: server side built behind `ERI_FILES_FOLDER_SHARING` (off), in three steps: rights and schema, subtree filters, routes (all three are in). See "What the server does" at the end.** The text below is the plan it was built from. Decision of the owner (2026-12-21): ERI Files shares **both per space and per folder**, the way a
shared folder works in a file manager: the owner picks one folder, picks who sees it, and that person gets exactly that
subtree, nothing around it. Today only the space can be shared (`space_member`, spec 992.13; `docs/dev/eri-files-app.md`,
GAP 1). This page says what the server needs, so the app (S5) can be built against a contract. Nothing here is implemented,
and the app must not fake it: until the server has it, the capability `SHARE_FOLDER` is absent and the UI offers the space only.

## What the person sees

- In the owner's tree a folder has a "Share" action. The sheet lists who has access (per person, `read` or `write`) and
  whether it is inherited from a parent folder or from the space.
- The other person sees the folder in a **Shared** tab, as a root, with its name. They never see its parents, its siblings or
  the owner's other folders, not even their names.
- A shared folder shows a small people mark in the owner's own tree.
- Revocation is immediate, like the space grants.

## Schema (a migration after v4)

```sql
CREATE TABLE folder_member(
  space      INTEGER NOT NULL,   -- the space the folder lives in
  item_uid   BLOB    NOT NULL,   -- the FOLDER's uid, not its path
  member     TEXT    NOT NULL,   -- a scope, as in space_member
  role       TEXT    NOT NULL CHECK (role IN ('read','write')),
  granted_by TEXT    NOT NULL,
  ts         INTEGER NOT NULL,
  PRIMARY KEY (space, item_uid, member)
);
CREATE INDEX folder_member_member ON folder_member(member);
```

The grant is keyed by the **item id, not the path**, so it survives a rename or a move of the folder or of a parent. The row is
read from SQLite on every request, never cached (same rule as `space_member`).

## Who may do what (authz)

1. **Effective role** on an item = the **maximum** of the role the principal has in the space (owner scope, `space_member`) and
   the roles of **all** grants on the path from the item up to the space root (the item itself included). It is not "the nearest
   grant": with `write` on `A` and `read` on `A/B`, the member keeps `write` inside `B`. A grant lower than an inherited one is
   therefore a no-op, and the Share sheet says so (the `members` route already lists the inherited grants next to the direct
   ones). `write` implies `read`; as for spaces a read-only token never gains write through a `write` grant.
2. **Only the space's owner** (`manage`) creates, changes or removes a folder grant. A member with `write` on a folder cannot
   re-share it.
3. **Every route checks the ancestry**, not only the tree routes: item, content, thumbnail, preview, versions, `ops` (both
   sides of a move), uploads (open, append, commit, abort: the grant is checked at each call), op lookup, locks, trash.
   A request for an item outside every granted subtree is **404 `not_found`**, the same as an item that does not exist, so
   existence does not leak.
4. **Moves across the boundary.** A move needs write on the source parent and write on the destination parent (both effective
   roles). Moving an item out of a shared folder removes the member's access to it; moving one in grants it. A member can move a
   shared folder only where they have write on the destination parent; the owner always has write, so the owner can move
   any item.
5. **Quota** stays the owner's space quota. A member's upload counts against it, and a full space answers 507 `quota` to them too.
6. **Locks and versions** follow the item: a member with `write` takes a lock and sees versions of items inside the subtree only.

## What must be filtered to the subtree (the hard part)

A folder-only member must learn nothing about the rest of the space. These routes need a subtree filter for a principal whose
access is folder grants only:

| Route | Rule |
|---|---|
| `GET /v1/files/{space}/changes` | only changes of items inside the granted subtree, and an item that **leaves** the subtree appears as a delete. The cursor and `head` stay opaque to the member: they never reveal how many changes happened outside |
| `GET /v1/files/search`, `/{space}/search` | the search runs over the granted subtrees only; `path` is returned **relative to the granted folder** |
| `GET /v1/files/{space}/tree` | `parent` must be inside a granted subtree; the root of the space is not listable to a folder-only member |
| `GET /v1/files/{space}/ops/{op_id}` | a stored operation is visible only to the principal that sent it, as today, and never discloses a path outside the subtree |
| `GET /v1/files/{space}/trash` | entries whose former place was inside the subtree only |
| `GET /v1/files/spaces` | a folder-only member's space entry is marked `shared_roots` (below), has no `root`, and carries no `used_bytes` or `head` of the whole space |

The server returns **paths relative to the shared folder** to a folder-only member; the owner and space members keep the
space-relative paths. The client already carries the path down while browsing, so this needs no client rule.

## API (new routes, all under the existing auth)

| Route | Who | What |
|---|---|---|
| `GET /v1/files/{space}/items/{uid}/members` | owner | grants on this folder, plus the inherited ones (`from`: `space` or the ancestor's uid and name) |
| `PUT /v1/files/{space}/items/{uid}/members/{member}` | owner | body `{"role":"read"|"write"}`; the item must be a folder; idempotent |
| `DELETE /v1/files/{space}/items/{uid}/members/{member}` | owner | removes the grant at once |
| `GET /v1/files/shared` | anyone | the **Shared** tab in one call: `{"with_me":[{space, item, name, role, owner}], "by_me":[{space, item, name, members:[...]}]}`. It also closes GAP 3 (no "shared with me / by me" aggregate) for space grants |
| `GET /v1/files/spaces` | anyone | gains `shared_roots`: the granted folder ids of a folder-only member |

A folder-only member enters through `GET /v1/files/shared`: each entry gives `space` and `item` (the folder uid), and the app
lists it with `tree?parent=<item>`. Capabilities: the server advertises `SHARE_FOLDER` (when the capabilities route of GAP 6
exists; until then the app reads it from the presence of `GET /v1/files/shared`).

People are still **scopes** (GAP 2): the sheet picks from the scopes the owner can name. A directory of people is a separate
decision and is not part of this plan.

## The route list, as built

Everything below sits behind `ERI_FILES_FOLDER_SHARING` except the space routes and locks. With the switch off the folder routes and `GET /v1/files/shared` answer 404. "Owner" is the owner of the space (or a platform admin); a folder **admin** (PR "folder admin") is also allowed where the table says so. Statuses: 404 for what the person does not see, 403 for what they see and may not do.

| Route | Who | Notes |
|---|---|---|
| `GET /v1/files/shared` | anyone signed in | `{"with_me":[{kind,space,item,name,role,owner}],"by_me":[...]}`; `kind` is `space` or `folder` (`item` is null for a space); only the topmost grant of a nested set is listed, its `role` is the person's effective role there; a folder in the trash is in neither list; empty lists, never 404, when nothing is shared |
| `GET /v1/files/spaces` | anyone | a folder-only person's entry has `shared_roots` and no `root`, `used_bytes` or `head` |
| `GET /v1/files/{space}/members` | owner | space-level members |
| `PUT`, `DELETE /v1/files/{space}/members/{member}` | owner | `read` or `write` only |
| `GET /v1/files/{space}/items/{uid}/members` | owner, folder admin | direct grants and `inherited` ones (`from`: `"space"` or `{id,name}`) |
| `PUT /v1/files/{space}/items/{uid}/members/{member}` | owner, folder admin | `{"role":"read"\|"write"\|"admin"}` (`admin` needs the admin PR); the item must be a folder, not the space root; idempotent |
| `DELETE /v1/files/{space}/items/{uid}/members/{member}` | owner, folder admin | 204, or 404 when there was no such grant |
| `GET`, `POST /v1/files/{space}/locks`, `PUT`, `DELETE /v1/files/{space}/locks/{token}` | write where the file is | advisory; a lock outside a person's folders does not exist for them |
| `DELETE /v1/files/{space}/trash/{id}`, `DELETE /v1/files/{space}/trash` | write (see "Trash: delete for good") | one entry, or the whole trash; `?op_id=` makes a retry safe |
| `PUT /v1/files/{space}/items/{uid}/service-members/{member}` | installation owner credential only | `{"role","granted_by":"kind:id"}` (SPEC 1001 F2); works on a folder or one file; writes a grant tagged with the service tag, e.g. `project:<id>`, and **never replaces a row carrying another tag** (409 `held_by_other` with that tag), so a manual share is never clobbered |
| `DELETE /v1/files/{space}/items/{uid}/service-members/{member}?granted_by=` | same | removes the row only if it carries that tag: 204, 404 (no row), 409 (somebody else's) |
| `GET /v1/files/{space}/service-members?granted_by=` | same | every live grant of the space with that tag, `{item,member,role}`; lets a reconciler find the rows it wrote on a folder that is no longer linked |
| `POST /v1/files/{space}/visible` | anyone who sees the space or a folder in it | `{"uids":[...<=100]}` -> `{"visible":[...]}` (SPEC 1001 F3): the items the CALLER may read, same grants as everywhere; unknown, trashed, foreign and hidden uids are simply absent |

The routes converted to a `Scope` (see "What the server does") are the ones a folder-only person may use; every other route answers them 404.

## Tests to write with the server change

- A golden authz matrix (principal x route x item position: inside, at, above, beside the granted folder; read, write, none),
  extending the existing matrix in `shared/authz-golden/` (PR #150) so the routes above are covered by the same table.
- Inheritance is a maximum: `write` on `A` and `read` on `A/B` gives `write` inside `B`; `read` on `A` and `write` on `A/B` gives
  `write` in `B` and `read` elsewhere in `A`; a lower direct grant changes nothing.
- Rename and move of the granted folder and of its parent keep the grant; deleting the folder removes it; a restore from the
  trash does not bring a grant back that the owner removed.
- Revocation takes effect on the next request, including an upload session already open.
- `changes` never carries an id, a name or a sequence gap that belongs to the outside of the subtree (property test over random
  trees and random moves).
- Search, trash and `ops` answers of a folder-only member contain no path outside the subtree.

## Folder admin (a grant above `write`)

A folder grant can be `read`, `write` or `admin`. **Admin is write, plus the right to manage who else has that folder** (and every folder below it): the three members routes above, which until now were the owner's alone.

* **Effective role = the MAXIMUM over the space role and ALL grants on the folder and its ancestors.** An admin grant on `A` makes the person admin on `A/B` whatever lower grants say; an admin grant on `A/B` gives nothing on `A`. A read-only token never gains write or admin through a grant (the scope must be writable).
* **Who may call the members routes:** the owner of the space, or an admin on the folder's chain. A person who sees the space but is not an admin there gets 403, as before. A person who holds only folders and is not an admin of the folder gets 404 (the route does not exist for them); so does a folder they do not see. The space-level routes (`/members`) stay the owner's alone, and a space role is never `admin` (400).
* **Limits of an admin.** They cannot change or remove their own grant (403: no lock-out, no promotion through a second scope of theirs), cannot hand out write or admin without holding write themselves, and see in the sheet only what reaches the folder from their own grant downward (no parent above it, no space-level members).
* **Wire.** `PUT .../members/{member}` takes `{"role":"read"|"write"|"admin"}`; lists and `GET /v1/files/shared` report `admin` (the `role` of a folder in `with_me` is the person's effective role at the shared root).
* **Storage (schema v7, additive, one-way like v6).** One column, `folder_member.admin INTEGER NOT NULL DEFAULT 0`; an admin grant is `role='write'` with `admin=1`, so the v6 CHECK on `role` is untouched and every existing row stays valid. An older build refuses a v7 database.
* **Tests.** `shared/authz-golden/files-folder-manage.jsonl` (principal-by-position table of who may manage, over the same trees as the rights table) and `files-folder-admin-routes.jsonl` (status of the three routes, 8 principals by 5 positions); `tests/folder_admin.rs`.

## Order

1. Schema and the effective-role function, with the matrix, behind a switch that is off.
2. The filters above (the leak list is the acceptance test).
3. The routes and `GET /v1/files/shared`.
4. The app: S5 sharing UI and the Shared tab, which can also be built earlier against `FakeBackend` as a per-space tab.

Not in this plan: external links for people without an account (their own spec and the exposure decision), copy-on-share, and
a directory of people.

## What the server does (decisions taken while building it)

* **Default deny.** `Principal::access` still answers about the whole space. A person with only folder grants therefore gets 404 on every
  route that was not converted: documents, deadlines, scan, reconcile, anomalies, WebDAV. The converted routes ask for a `Scope`
  (`scope.rs`): `spaces`, `changes`, `tree`, both searches, item, content, thumbnail, preview, versions and version restore, path
  content and put, `ops`, the five upload calls, `ops/{id}` lookup, trash and trash restore, locks. `tests/folder_share.rs` and
  `shared/authz-golden/files-folder-routes.jsonl` hold the table.
* **Rights are a pair** `(read, write)`, the maximum over the space role and every grant on the item or its ancestors; a read-only
  scope never gains write (`shared/authz-golden/files-folder-rights.jsonl`). A person with the space as reader and a `write` grant writes
  in that folder; elsewhere in the space it is the old 403. Taking a granted folder itself out of its parent needs write in the parent,
  so a member never can.
* **Paths.** A person with only folders addresses paths RELATIVE to a granted folder and names it with `root=<uid>` (query on
  `content`, field on `ops` and `uploads`): a member can hold several granted folders in one space, so a relative path alone would be
  ambiguous. No `root`, a folder that is not granted, or a path that climbs out of it (`..`) is 404. Item and search answers carry
  `root` and a `path` below it. An upload stores the granted folder and the relative path and resolves them at EVERY call, so a folder
  renamed or moved since still receives its uploads, and a revoked grant ends an upload that is already open. An upload opened by a
  folder-only person belongs to that person.
* **Feed.** `changes` of a folder-only person: no cursor is a 410 that hands out a sealed cursor (the journal is never replayed from its
  start); the cursor is sealed (fresh nonce, MAC) and bound to the space and to the set of grants, so a change of grants is a 410;
  a page carries no `seq`, `head` or `epoch`. Each row is decided from its recorded parent (and, for a move, the folder it came from)
  by the current ancestors. A move out of the subtree is a blank delete (id only), a move in is a `create`, and a FOLDER that enters the
  subtree (moved in or restored) is a 410: its contents have no rows of their own, so the client lists the folder again.
  `dir_rev` and the folder `etag` are journal sequence numbers of the whole space, so a folder-only person sees a keyed hash of them
  and `base_dir_rev` is checked against it.
* **Limits.** An empty page with `more: true` still tells a folder-only person that something happened elsewhere (at most one batch of
  5000 journal rows per page). A journal row older than the compaction floor cannot say where a moved item came from: it is treated as
  "not inside before". Grants are not carried by a rebuild of the index from scratch (nor are `space_member` rows); access then fails
  closed. WebDAV is not part of folder sharing (it also stays read-only for a reader of the space who holds a folder `write` grant:
  it fails closed).
* **More limits, said plainly.** A 507 carries no numbers for a folder-only person, but the threshold itself still tells them how much
  room is left, which is inherent once a refusal exists. Trash and version ids are counters of the whole space (the app models them as
  numbers), so they are the same class of side channel as a sequence number and are not sealed. `ops/{id}` for an unknown id still
  carries the epoch and the retention floor. A write is authorised on a resolved path and then committed by path: if the owner moves
  and recreates the folder in the same instant, one write can land in the new folder; the member cannot trigger it.

## Trash: delete for good

Two routes, on top of the nightly age-based purge. Both need **write** (a reader of the space gets 403; so does a folder-only person on an entry whose former place is read-only). Both take an optional `?op_id=<uuid>`.

| Route | What |
|---|---|
| `DELETE /v1/files/{space}/trash/{id}` | removes one entry; answers `{"removed":1,"bytes":n}`; an unknown id, or one whose former place is outside what the person sees, is 404 |
| `DELETE /v1/files/{space}/trash` | empties the trash; a person who can write only in some folders empties just the entries that used to be inside them. An empty trash is `{"removed":0}`, not an error |

* **Idempotent.** With `op_id` the result is stored in the same transaction as the removal; a retry returns it (`removed` and `bytes` of the first call), the same id for another request is 409 `op_id_reused`. Without an id a second call on the same entry is 404.
* **Order.** Rows and the stored result first (one transaction), files after: a crash leaves an orphan file in `.eri/trash`, never a row that points at nothing. The items of the entry become `deleted = -2` and keep their uid and hash, so a client that is behind still reads the delete in the feed and `reconcile` still treats a stale copy of the bytes as deleted on purpose.
* **Versions are never touched.** They are separate files (own inode), so the version of a live item loses nothing; the versions of the purged items are left to the retention pass. Files are removed only inside `.eri/trash`, by names taken from the entry's own row.
* **Not journaled in the feed.** The delete already is (when the item went to the trash); a purge adds no row a client would have to interpret.
