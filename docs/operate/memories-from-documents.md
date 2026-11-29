# Memories from documents: what the distiller does, and how to keep a folder out of it

ERI reads your documents (Nextcloud, Paperless, ...) twice: it **indexes** them so you can search them, and, once a week, it
**distils** them into memories about you. Distilling is the part that can go wrong: a quiz, a mock-up screenshot or somebody
else's contact sheet is not a fact about you. Design and numbers: [`../design/2026-11-29-memories-from-documents.md`](../design/2026-11-29-memories-from-documents.md).

## What happens to a document

1. A **classifier** decides what it is (a payslip, a note of yours, a contact sheet, a quiz, a screenshot, a template, a credentials file...).
   Only documents that are about you produce memories. The others stay searchable and never become memories.
2. The **extractor** returns facts, each with its subject, a quote copied from the document and whether the document *asserts* it.
3. A **gate** checks the quote and the numbers against the text, drops secrets, and sorts what is left:
   plain facts become memories; preferences, health, identity, relationships and facts about other people become **proposals**.
4. **Proposals** wait in *Memories → Proposals from documents*. You see at most 5 documents a day (`MEMORY_PROPOSAL_DAILY_DOCS`).
   A proposal becomes a memory only when you say yes (one fact, or *all right for this document*); a no is remembered for that
   version of the document; an unanswered one expires after 60 days and never becomes a memory.

## Keeping a document, a folder or a course out of the distiller (`nodistill`)

`nobrain` removes a document from the search as well. `nodistill` keeps it searchable and only stops it from becoming memories or proposals.

- **Nextcloud tag**: give the folder (or a single file) the system tag `nodistill` from any Nextcloud client. A tagged folder covers
  everything under it. Works from the next ingest round, no server change. The tag name can be changed with `INGEST_NODISTILL_TAGS`.
- **Paperless tag**: tag the document `nodistill`.
- **Path list (server side)**: `DISTILL_EXCLUDE_PATHS` on `mem0-ingest`, comma-separated, case-insensitive substrings of the Nextcloud path,
  e.g. `/downloads/design-exports/,/university/`. It also closes documents that were queued before you added the path (they are
  completed without being read).

Good candidates: folders of design exports and screenshots, university courses (quizzes, interviews, lecture notes), downloaded
guides and templates. Memories already made from those folders are **not** removed by this; they are listed by the dry run (`scripts/memory-doc-classify-dryrun.py`)
for you to decide.

## Settings (on the `mem0-ingest` container, and one on `mem0-api`)

| Variable | Default | |
|---|---|---|
| `DISTILL_CLASSIFY` | `on` | `on`, `shadow` (classify and record, extract as before), `off` |
| `DISTILL_EXTRACT` | `v6` | `v6` (proposals + gate) or `v5` (previous prompt) |
| `DISTILL_EXTRACT_VARIANT` | `recall` | `recall` or `strict` wording of the extraction prompt |
| `DISTILL_OWNER_ALIASES` | empty | first names or nicknames the owner is called in documents |
| `DISTILL_EXCLUDE_PATHS` | empty | `nodistill` by path |
| `INGEST_NODISTILL_TAGS` | `nodistill` | tag names that mean `nodistill` |
| `MEMORY_PROPOSAL_DAILY_DOCS` (mem0-api) | `5` | documents shown per day |

**Deploy order**: apply migrations `0020_distill_classification` and `0021_memory_proposals`, then `mem0-api`, then `mem0-ingest`.
If the ingest has to go first, start it with `DISTILL_CLASSIFY=shadow`.
