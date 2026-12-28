# Purging one source from the document index

For a source that was switched off (the `INGEST_SOURCES_OFF` list) but whose indexed copy is still in the document index, for
example the old CRM after the contacts moved to eri-pim. Nothing re-creates that copy, nothing reconciles it with the new
data, and an edit or a deletion in the new store never reaches it. This removes it, on purpose, once you decide.

**Nothing is deleted until you confirm with the exact source name.** Every run is counted first.

## 1. Look (dry run, changes nothing)

From the host, inside the eri-brain-api container (the same break-glass route as [`second-factor.md`](second-factor.md)):

```
docker exec eri-brain-api python -m brain_api.admin_cli rag-purge-source <source>
```

`<source>` is the source id of the indexed documents (the `source` column the Documents screen shows, lower case). The answer is
counts only: `chunks`, `documents`, `queued_jobs` (ingest jobs of that source still waiting) and `status_rows`. Add `--user <id>` to
look at one person's documents only.

The same from the API, as an administrator signed in as themselves:

```
POST /v1/admin/rag/purge-source   {"source": "<source>"}
```

## 2. Remove

```
docker exec eri-brain-api python -m brain_api.admin_cli rag-purge-source <source> --apply --confirm <source>
```

or `POST /v1/admin/rag/purge-source {"source": "<source>", "confirm": "<source>"}`. `--confirm` must be the exact source name; a
different one is refused. The call is repeatable: a second run finds nothing and removes nothing.

What goes: every indexed chunk and vector of the source (for all people, or for `--user`), the queued ingest jobs of the source, and,
when no user is given, the source's status row. Two audit rows are written (`rag.purge_source.begin` and `.done`) with the source name
and the counts, never a title or a document id.

## 3. What is NOT removed (the answer says so every time)

- **The Markdown mirror** of the source, `markdown/<source>/` under the ingest volume. The ingest container owns that folder, so the
  purge does not reach it. Remove the folder by hand once the purge is done.
- **Tombstones.** They record documents a person deleted on purpose, so they do not come back. A purge keeps them.
- **Backups** (database dumps, offsite snapshots) until they age out.

## Why this exists

The "forget this contact" action looks documents up by id. With the contacts in eri-pim the contact has a new id and the old one is
kept as its legacy reference, so the action now resolves both (the old id for the frozen copy, the new id for eri-pim's own
documents) and never deletes a document on a guess. A frozen copy that nobody reconciles is better removed as a whole.
