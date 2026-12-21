# ERI Files: sharing a folder (server plan, before S5)

**Status: plan, not built.** Decision of the owner (2026-12-21): ERI Files shares **both per space and per folder**, the way a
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

## Order

1. Schema and the effective-role function, with the matrix, behind a switch that is off.
2. The filters above (the leak list is the acceptance test).
3. The routes and `GET /v1/files/shared`.
4. The app: S5 sharing UI and the Shared tab, which can also be built earlier against `FakeBackend` as a per-space tab.

Not in this plan: external links for people without an account (their own spec and the exposure decision), copy-on-share, and
a directory of people.
