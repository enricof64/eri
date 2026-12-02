# What the project used to be called, and what was renamed

This is the one page of the repository that may name the project's former name
(the word guard, `scripts/word-guard.py`, allows it here and nowhere else). The
project is **ERI**. Nothing in the code or the docs keeps the old name as an alias.

## 1. The wake word (2026-12-02)

The phone's keyword-spotting model is generic (English, open vocabulary): the
phrases are keyword lines in `VoicePacks.kt`, not part of the downloaded pack. The
default phrase was «Jarvis»; it is now «Hey ERI» (`eri`), with «Ehi ERI» (`ehi-eri`)
as the alternative. Measured recognition is lower (SPEC §178: about a third of the
time for «Ehi ERI», against more than nine in ten for the old word), and the settings
say so. A configurable assistant name is planned.

| What | Before | After | Migration |
|---|---|---|---|
| `VoicePacks` catalogue | `JARVIS`, `EHI_ERI` | `ERI`, `EHI_ERI` | none |
| KWS pack id | `kws-` + the old word | `kws-wake-word` | none: on disk the pack is stored under the model's own folder name, so phones do not download it again |
| stored `wake_phrase` on a phone | the old word | `eri` | `VoicePacks.migrateWakeWordId`: any stored value the catalogue does not have becomes the default |
| stored `wake_phrase` on the server (`/data/app_settings.json`) | the old word | `eri` | `app_settings._heal_wake_phrase`, once at startup (`heal_store`) and under the lock in every write: any value outside `WAKE_PHRASES` is rewritten to the default |
| web/app text | «recommended» label on the old word | a note that recognition is lower for now | none |

No host action. To undo, deploy the previous images: the rewritten values are
valid for them only if the old word is chosen again in the settings.

## 2. The RAG table: `jarvis_rag` → `eri_rag` (migration 0026)

`packages/brain_core/db/migrations/0026_rename_rag_table.sql` renames the table and
every index, constraint and sequence whose name starts with `jarvis_rag_` to
`eri_rag_` (the 11 indexes of a production database: the primary key, 7 from the
baseline, 3 created by `eri-rag-api`). A rename is metadata only: same rows, same
definitions, a lock of a few milliseconds. No compatibility view is left behind. The
down file is `packages/brain_core/db/rollback/0026_rename_rag_table.sql`.

The baseline (`0001_baseline.sql`) still creates `jarvis_rag`: a released migration
cannot change (its checksum is recorded), so a new install creates the old name and
0026 renames it. That file, the two 0026 files and one test of the baseline are the
only places of the repository where the old table name remains, and the word guard
allows exactly those.

`eri-rag-api` no longer creates the old table, and **refuses to start** while it
exists (`guard_legacy_table`): a second, empty table beside the full one would hide
every document. If both exist, 0026 drops the empty one; if both hold rows it stops
and changes nothing.

Rollout order, rollback and the host-side checklist: `docs/operate/rename-rag-table.md`.
