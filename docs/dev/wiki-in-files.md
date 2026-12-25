# The wiki in ERI Files (SPEC 1001, slices W1-W3)

A wiki can live in the **wiki space of ERI Files** instead of the server's private vault folder. The choice is made **per wiki**, so
nothing moves until you say so. Code: `eri-brain-api/wikilib/` (`files_vault.py`, `stores.py`, `move_to_files.py`).

## How the store is chosen

* The record lives in the wiki's index row: `meta.store = {"kind": "files", "files_space": "wiki", "dir": "", "moved_at": <epoch>}`.
  No record means the old vault, exactly as before.
* `RoutedVault` has the vault contract and reads that record **live on every call** (no cache), so the running server stops writing the
  old folder the moment the record is set, and a rollback is as immediate. If Files cannot be reached the call fails with
  `503 wiki.store_unavailable`; it never falls back to the old copy, which is stale.
* A project wiki lives under `Projects/<project-slug>/<wiki>` in the wiki space (`dir`); a wiki with no project is at the root.
* The record is only in the index: a rescan keeps it (tested), but a **full index rebuild from nothing** would lose it. The old folder
  carries a tombstone `.eri-moved-to-files.json` that says where the wiki went.

## Moving a wiki

```
python -m wikilib.move_to_files --space personal:alice --wiki kitchen              # dry run (default)
python -m wikilib.move_to_files --space personal:alice --wiki kitchen --apply
python -m wikilib.move_to_files --space personal:alice --wiki kitchen --apply --project-slug acme-kitchen   # a project wiki
python -m wikilib.move_to_files --space personal:alice --wiki kitchen --rollback [--copy-back | --force]
```

It needs `WIKI_FILES_URL`, `WIKI_FILES_TOKEN` (the owner's Files session) and, if not `wiki`, `WIKI_FILES_SPACE`.

1. Copies every file (pages, `.trash`, `_assets`, `_templates`, views), writes `.eri-space.json` (`purpose: wiki`) if absent.
2. Reads each file back and compares the SHA-256 of the **bytes** (never the etag).
3. Refuses (exit 1, nothing flipped) if a target exists with other content.
4. Sets the store record, then runs a second pass that re-copies what the server wrote to the old folder in between (the tool is a
   separate process and cannot take the server's write lock).
5. Idempotent: a rerun skips identical files. **The old folder is never deleted**; keep it 30 days as the rollback copy.

Rollback compares Files with the old folder and refuses while Files holds changes made since the move: `--copy-back` brings them back
into the old folder first, `--force` drops them.

## Sharing a wiki (W3)

A wiki in Files is a folder, so sharing it is a Files folder grant (`docs/dev/eri-files-folder-sharing.md`). `wikilib/share.py`:

* **A wiki with no project** is shared one by one: a person or the `family` scope, `read` or `write`. Only the owner of the space
  changes it.
* **A wiki linked to a project** is shared with the project's people: `reconcile` writes the grants from the project's member list with the pure
  planner `brain_core.scopes.project_storage.plan` (`granted_by = 'project:<id>'`, written through the Files service route so the tag sticks, never touching a manual grant). The sheet shows them
  read-only: «Managed by the project. Change it in the project.»
* A Files grant does not by itself open the wiki in the wiki UI, so `SharedWikis` matches a grant to the wiki by the folder id recorded in its store record (never by name) and reads the recipient's own `GET /v1/files/shared` (cached 5 s,
  fail closed) and `WikiService` takes the **maximum** of the space rule and the grant, for Files-backed wikis only. Revocation shows at the next request.
* Routes under `/v1/wiki/wikis/{space}/{slug}/share`: `GET` (the sheet), `POST preview` (the sentence, nothing written), `PUT/DELETE members/{m}`,
  `POST reconcile`. `GET /v1/wiki/wikis` carries `store: files|vault`.
* Web sheet `js/wiki/share.js` (+ `share-model.js`, pure): one sentence first, who sees it with a tag when inherited, one action at a time,
  the result shown before it is applied, a plain «Done», Undo for 30 s. Strings in the IT+EN catalogue (`nwiki.share_*`).

## What is not wired yet

The server builds a `RoutedVault` only when the owner's Files bearer can be minted for a request; that wiring, the real source of a project's people for `reconcile`, and the Files service route (#534, `service-members`, which `reconcile` calls for project grants) belong to the Files service route of SPEC 1001 F2.
