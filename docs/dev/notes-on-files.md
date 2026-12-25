# ERI Note on ERI Files (SPEC 1001: N1 and N2)

A person's notes can be plain Markdown files in their ERI Files space `notes`. The apps do not change: `/v1/notes/*` is the same contract,
answered by a third provider, `files`, next to `internal` (ERI's own store) and `nextcloud`.

## Layout of the space

```
<Category>/<Title>.md            a category is a folder; no category = Inbox/
_attachments/<id>/<file>         pictures and drawings (a visible folder, editors do not resolve dot-folders)
.eri-trash/<id>.md               a deleted note, waiting out the retention (front matter `deleted:`)
.eri-notes.json                  {"next_id": N}: an id is never handed out twice, even after a purge
```

A note file is the export format of `notes_markdown.py`: front matter `title`, `modified`, `favorite`, `category`, `eri_id`, plus `updated`.
`eri_id` is the id the apps already know and it is **kept** by the migration. Over the API the text still carries `.attachments.<id>/<file>`;
in the file the link is relative (`../_attachments/<id>/<file>`) so an editor shows the picture. A title that is already taken in a folder
gets `-2`, `-3`, ... on the file name; the title and the id do not change.

## How it stays safe

- **The server writes, as the person.** Every call carries the person's short-lived Files session. A save names the version it read
  (`If-Match` on the commit): losing a race is the contract's 412 with the current note.
- **The list comes from an index**, not from a directory walk. The index advances only when the Files `changes` feed says something happened
  (or after 60 s); a rescan re-reads only files whose etag moved.
- **A rescan that would empty the list is not applied.** More than `ERI_NOTES_STALE_MAX_RATIO` (0.2) of the notes, and more than
  `ERI_NOTES_STALE_MAX_COUNT` (3), gone at once: the list fails (502 `notes.provider_error`, as every provider failure) and the index is kept. A phone that sees a note
  missing from the list deletes it, so an empty answer is never given on a doubt.
- **The record is never written on first use.** `files` is chosen only by `assist.notes_migrate --to files`. A connector that asks for it
  (`desired`) only shows as `migration_to`. The record lives in `brain_notes_backend`; migration 0041 widens its CHECK, nothing else.
- The provider answers `notes_internal.call` for the person it was bound to in this request, in eri-brain-api's own JSON, so every route of
  `notes.py` and the 412/304/ETag translation are shared with the internal provider. `tests/test_notes_contract.py` runs the whole contract
  against it.

## What it cannot do yet

- **RAG.** `notes_providers.files.capabilities.rag` is `false`: the Brain's notes feed reads the internal store only. Until a feed reads the
  notes space, a person on `files` is not searchable through the notes source. This is why the migration does **not** archive the old rows
  unless asked (`--archive-old`): they keep feeding the Brain, stale, until the new feed exists.
- Work spaces keep their notes where they are (`work_spaces: false`). Export/import/mirror (`notes_markdown`) are for the internal store:
  a person on `files` already has the Markdown.

## The migration (N2)

    python -m assist.notes_migrate --user alice --to files            # dry run, writes nothing
    python -m assist.notes_migrate --user alice --to files --apply
    python -m assist.notes_migrate --user alice --to files --apply --archive-old   # only once a feed reads the notes space

Idempotent, keyed by `eri_id`. A space that already holds a copy of the old folder (files with no `eri_id`) is handled without twins: a note is
**adopted** by the file with the same path and the same text, or by the only file with the same text (the file is rewritten in place with the
front matter, its Files id and history kept). The same path with a different text is never touched: the note is created next to it with `-2`
(`path_taken`). Files nobody claims stay as they are and are listed (`unclaimed`). The record switches last, and only when there were no errors.
The report lists `created`, `adopted`, `already`, `differs`, `path_taken`, `unclaimed`, `files`, `errors`.
