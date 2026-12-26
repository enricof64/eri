# Notes and wiki on your Files

ERI keeps three kinds of your own writing in ERI Files, as ordinary files you can open with any editor: your **files**, your
**notes** (ERI Note) and your **wiki**. Each has its own space, and each can be tied to a **project**. The rule to remember: the
files are the truth, ERI's search and the apps are an index built from them. Sharing works the same way for all three.

*Status: notes on Files and sharing one note work today when your administrator turns them on. The wiki on Files and sharing by
project are being built; the sections say so.*

## The three spaces

| Space | What is in it | How it looks on disk |
|---|---|---|
| Files | your documents | folders and files |
| Notes | your notes | one Markdown file per note: `<Category>/<Title>.md`, `Inbox/` for a note with no category, pictures in `_attachments/` |
| Wiki | your wiki pages | one folder per wiki, one Markdown file per page |

Because they are plain files, you can open the Notes space in any Markdown editor through the Files sync, and your history,
trash and backups are the ones of ERI Files. Your phone keeps working as before: a note keeps the same number, so nothing
disappears from the apps when notes move onto Files.

## Notes

- **Writing**: nothing changes in ERI Note. Saves go through the server, and if two devices save at the same time the
  second one is told and keeps your text, it does not overwrite.
- **A note is never lost to a glitch**: if a rescan of the folder would suddenly make most of your notes disappear, ERI does not
  apply it and reports an error instead of showing an empty list.
- **Moving to Files** is a choice your administrator makes for you, with a dry run first. It adopts copies you already have
  without making twins and leaves files nobody claims where they are.
- **Share one note**: give a person *read* or *write* on a single note. They see that note (and its pictures) and nothing else
  of your space. In their app it appears under *Shared with me*, read only for now. Only you, as the owner, manage who has it.
- **Keep a note away from the assistant**: put it in a folder that has a `.nobrain` file.

## Wiki

Each wiki is a folder of pages in the Wiki space. A wiki tied to no project is yours; you decide, wiki by wiki, whether to share
it. Moving an existing wiki onto Files is planned and will keep its pages, links and search.

## Projects

A project can point to **where its files, notes and wikis live**: a space or folder for files, the folder `Projects/<name>` of
your Notes space, and one or more wikis. Putting a note or a wiki in a project means moving it into that project's folder, and
unlinking means moving it out, so what you see in the folder is what is shared. A person who cannot read a linked folder sees
that the link exists and nothing else. *Planned:* every note and wiki linked to a project is shared automatically with that
project's members, and stops being shared when a person leaves the project. Until then, share a note or a folder by hand.

## Roles

| Role | Can |
|---|---|
| Read | open and search |
| Write | edit and add |
| Owner of the space | share, remove people, restore from the trash |

The strongest role you have on a folder or any folder above it applies. Revoking takes effect at once; a session already open
may last a few minutes more.

## Good to know

- A name that is already taken in a folder gets `-2`, `-3` on the file only; the note's title does not change.
- Notes on Files are not yet part of the Brain's document search; while you are on Files, the old notes feed is kept as it was
  until a new one reads the Notes space. Ask your administrator before archiving the old copies.
- Work spaces keep their own notes as before.
