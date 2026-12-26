[Index](README.md)

# Notes and wiki on ERI Files: operator notes

User view: [Notes and wiki on your Files](../guide/notes-and-wiki.md). Design: SPEC §1001 and
[notes-on-files.md](../dev/notes-on-files.md). Everything here is off until you choose it; names are invented (`alice`).

## Prepare the spaces

Create a Files space for notes and one for the wiki (private to the person, purpose `notes` and `wiki`). A name that starts
with `.eri-` in a space is never indexed, filed or exported.

## Move a person's notes onto Files

    python -m assist.notes_migrate --user alice --to files            # dry run, writes nothing
    python -m assist.notes_migrate --user alice --to files --apply
    python -m assist.notes_migrate --user alice --to files --apply --archive-old   # only once a feed reads the notes space

It is repeatable and keyed by the note id. The report lists `created`, `adopted`, `already`, `differs`, `path_taken`,
`unclaimed`, `files` and `errors`; the person's record switches only when there were no errors. Read the dry run first, and read
`unclaimed` and `path_taken` before `--apply`. Do not use `--archive-old` yet: the old rows keep feeding the Brain until a feed reads
the Notes space.

## Settings

| Variable | Meaning |
|---|---|
| `ERI_NOTES_STALE_MAX_RATIO` (0.2), `ERI_NOTES_STALE_MAX_COUNT` (3) | a rescan that would remove more than both is not applied and the list answers an error instead of an empty list |
| `ERI_FILES_FOLDER_SHARING` | on the Files server: folder and single-file grants, needed to share a note or a folder (off by default) |
| `PROJECT_STORAGE_REFS` | on the Brain API: lets a project link a Files space, a notes folder or a wiki; off answers 422 `project.storage_refs_off` |

## Check

1. Create a note in the app; the Markdown file appears under the Notes space in the Files web page.
2. Edit the file in an editor over WebDAV; the app shows the change within about a minute.
3. Share the note with a second person; they see only that note; revoke and it vanishes.
4. There is no one-step undo: the old rows are kept (unless you used `--archive-old`) and nothing is deleted, so test on one person first.
