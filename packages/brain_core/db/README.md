# brain_core/db: versioned migrations

Before this module ERI's schema was built with `CREATE TABLE IF NOT EXISTS` and
`ALTER TABLE ... ADD COLUMN IF NOT EXISTS` scattered inside the `_ensure_*`
functions of `eri-brain-api/server.py` and `_ensure_schema()` of `eri-rag-api/server.py`,
re-run at every start. It works on a single machine, but there is no way to know
where an installation stands: no version number, no history, no way to
say "this database is at 0007 and is missing 0008 and 0009".

Here is the replacement: numbered SQL files, applied once and
recorded in a `schema_migrations` table.

```
db/
├── migrate.py                        the runner
├── test_migrate.py                   tests, they do not require a database
├── migrations/
│   ├── 0001_baseline.sql             the production schema at 2026-07-28
│   ├── 0002_example.sql.template     commented example, NOT executed
│   ├── 0003…0005                     grants, insights, agent owners
│   └── 0006_spaces.sql               spaces (spaces-and-work design §2.3)
├── rollback/
│   ├── NNNN_name.sql                 the "down" of migration NNNN, by hand only
│   └── IRREVERSIBLE                  the old migrations declared irreversible
└── README.md
```

---

## Naming convention

```
NNNN_short_description.sql
```

* `NNNN`: four digits, zero-padded, progressive. It is the order of
  application. The runner sorts by **number**, not alphabetically, so
  `0010` comes after `0009` and not between `0001` and `0002`.
* `short_description`: snake_case, in Italian or English, it must say what it does:
  `0004_adds_expires_at_to_tokens.sql`, not `0004_fix.sql`.
* Extension **`.sql`**. The runner ignores any other extension: this is how
  `0002_example.sql.template` stays an example and is never executed.
* The `version` written to `schema_migrations` is the file name without `.sql`.

Two files with the same number are a fatal error: the order would be
ambiguous and the runner refuses to start.

---

## How to add a migration

1. Look at the last number in `migrations/` and take the next one.
2. Copy the template:
   ```sh
   cp migrations/0002_example.sql.template migrations/0002_adds_project_tags.sql
   ```
3. Write plain SQL. **No `BEGIN` / `COMMIT`**: the runner already wraps every
   file in a single transaction.
   **Every new migration has its down or declares it has none**
   (see "Reversible or irreversible" below): without one of the two CI is red.
4. Dry run:
   ```sh
   python3 migrate.py --dry-run
   ```
5. Apply:
   ```sh
   python3 migrate.py
   ```
6. Re-run the dry run: it must say *"database aligned, nothing to apply"*.
   If it still says there is something to do, the migration is not idempotent.

### Writing tips

* Use `IF NOT EXISTS` wherever the dialect allows. It costs nothing and makes a
  rerun safe after a mid-way interruption.
* `ADD COLUMN` on a populated table: always nullable or with a
  `DEFAULT`. A `NOT NULL` column without a default fails.
* `ADD CONSTRAINT` does not support `IF NOT EXISTS`: check `pg_constraint`
  inside a `DO $$ ... $$` block (see the template, example 4).
* `CREATE INDEX CONCURRENTLY`, `VACUUM` and the like do **not** work inside a
  transaction. On large tables (`eri_rag` has tens of thousands of chunks)
  create the index by hand outside the migration and leave in the file a
  `CREATE INDEX IF NOT EXISTS` that will be a no-op.
* Data backfill: fine in the same file *if it is small*. An `UPDATE` on
  hundreds of thousands of rows keeps the transaction open, and with it
  the advisory lock, blocking all the other containers.

---

## How to run

```sh
python3 migrate.py --dry-run          # lists, writes nothing
python3 migrate.py                    # applies what is pending
python3 migrate.py --database-url postgresql://mem0:...@postgresql16-mem0:5432/mem0
```

The connection is resolved in this order: `--database-url`, then
`DATABASE_URL`, then the `POSTGRES_HOST` / `POSTGRES_PORT` / `POSTGRES_USER` /
`POSTGRES_PASSWORD` / `POSTGRES_DB` already used by the rest of the stack.

Exit codes: `0` all fine, `1` inconsistent checksum or failed migration,
`2` usage or connection error.

### What it does, in order

1. Reads the `.sql` files from `migrations/` and sorts them by number.
2. Takes `pg_advisory_lock()` on a fixed key. Several containers start
   together; the lock makes only one migrate while the others wait instead of
   applying the same migration in parallel.
3. Creates `schema_migrations(version, applied_at, checksum)` if missing.
4. Compares the files on disk with the recorded rows.
5. Applies the missing ones, **one per transaction**. The `INSERT` into
   `schema_migrations` is in the same transaction as the SQL body: if the
   migration fails the registration is rolled back too, so there are no
   "half-applied" states.
6. Releases the lock, always, even on error.

`--dry-run` is **purely read-only**: it does not take the lock, does not create
`schema_migrations` (if missing it reads zero applied migrations) and does not write
a row. It can be run against production without a second thought.

### Checksum verification

For every applied migration the SHA-256 of the file is saved (with line endings
normalised, so a CRLF checkout does not look like tampering). At every
run the checksums are compared again: if someone modified a migration
**already applied**, the runner reports it and stops with exit 1.

```
!! CHECKSUM DIFFERENT: these migrations were modified
!! after being applied. They must never be touched.
  [drift]   0003_something: in DB a1b2c3d4e5f6, on disk 998877665544
```

`--allow-checksum-drift` proceeds anyway. It is only meant to bring an
already broken environment back in line, it is not a shortcut.

**Single exception: comment-only edits.** `ACCEPTED_CHECKSUMS` in
`migrate.py` lists, per version, the earlier checksums that stay valid
because the file changed only in comments (the executed SQL is identical). Today
this covers `0001_baseline` and `0003_scope_grants`, cleaned of example names
before publication: a database that recorded them with the old checksum
reports no drift. `test_migrate.py` pins the hash of the comment-free SQL,
so a real change to the SQL makes the tests fail instead of going
unnoticed. Any other correction needs a new migration.

The runner also reports the opposite case: a version recorded in the database
whose file is no longer on disk (`[missing]`), a typical symptom of a code
downgrade.

---

## What NOT to do

**Never modify an already released migration.** Not even for a typo,
not even to add a comment. On your database it has already run: your
fix will never be executed there, while on a new installation it will.
From that moment the two databases have different schemas while declaring the same
version, which is exactly the problem this system exists to
eliminate. The checksum check is there to notice it, not to be
bypassed.

"Already released" means: it has left this machine. As long as the migration
is only yours and you have not shared it yet, fixing it and re-running is fine
(delete the row in `schema_migrations` and start from a clean database).

**Never reuse a number.** If two branches both add `0005`, whoever
merges second renumbers theirs to `0006`.

**Never put `BEGIN` / `COMMIT` in a file.** The runner takes care of it; an explicit commit
mid-file breaks atomicity.

**Never do `DROP TABLE` or `DROP COLUMN` lightly.** In here there is
personal data of two people and no staging environment. If a column
has to go, first stop reading it in the code, release, and only in a later
migration drop it.

**Never delete rows from `schema_migrations` in production** to "re-run"
a migration. The right way is below.

---

## Reversible or irreversible (since 2026-11-16)

Every migration has **one** of these two:

* `rollback/NNNN_name.sql`: its down. It undoes exactly what the up
  added and, **as its last statement**, does
  `DELETE FROM schema_migrations WHERE version = 'NNNN_name';` (otherwise on
  restart the up would appear already applied and be skipped). The header
  says what is lost (the rows of the dropped tables). A down invents
  nothing destructive: if going back would require throwing away data that
  cannot be regenerated, the migration is irreversible.
* a comment line `-- irreversible: <reason, at least 10 characters>` inside
  the migration itself (the way back is restoring the backup).

Migrations released before the convention (up to 0005) are not touched
(the checksum would change): the irreversible ones are listed in
`rollback/IRREVERSIBLE`, `version: reason`. They are `0001_baseline` and
`0003_scope_grants`; the updated table is in `docs/operate/upgrade.md` §5 and is
regenerated with `python3 scripts/migrations_gate.py --table`.

Two checks, both in CI:

* **gate** (`scripts/migrations_gate.py`, in the Gates job of `checks.yml`):
  fails if a migration has neither the down nor the marker, if it has both,
  if the down does not delete its own `schema_migrations` row or has no
  matching migration. With `--base origin/main` it indicates which migrations
  the branch adds. Test: `tests/test_migrations_gate.py`.
* **round trip on a real Postgres** (`scripts/migrations_roundtrip.py`,
  workflow `migrations.yml`): applies all the migrations (and the second time
  each one, for idempotence), then the downs from the most recent, stopping at
  the first irreversible one, comparing the schema at each step (`pg_dump
  --schema-only`) with that before the migration, and finally re-applies
  the ups. It can also be run by hand: only Docker is needed.

To go back on an installation: `scripts/migrate-down.sh` (see
`docs/operate/upgrade.md` §5): it demands a fresh backup, stops eri-brain-api and
applies the downs one per transaction.

*Before the convention* this said "there are no `down`s, fix forward". It remains true for
data: a down does not bring back what the up discarded. But a migration that only adds can
be removed, and knowing it through a test is worth more than a sentence.

## Fixing forward

When the down is not enough (or the migration is irreversible) you fix **forward**,
with a new migration.

If `0005` added a wrong column:

```sql
-- 0006_undo_wrong_column.sql
-- 0005 had added projects.owner with the wrong type (integer
-- instead of text, which is the type of brain_users.user_id). It is fixed here,
-- 0005 stays as it is.

ALTER TABLE projects DROP COLUMN IF EXISTS owner;
ALTER TABLE projects ADD COLUMN IF NOT EXISTS owner text;
```

The comment explaining *why* is part of the migration: six months from now
`0005` and `0006` will look like a contradiction without that line.

If a migration failed half way there is nothing special to do: the
transaction has already been rolled back and the version is not recorded as applied.
Fix the file (it is not yet "released", since it did not pass) and
re-run.

If instead the database has really gone out of sync, the restore is the usual
one: start again from the nightly restic backup. The schema is not fixed
by hand hoping it will match.

### Rollback of 0006 (spaces)

The rule above stands: fix forward. But 0006 opens a new
feature in phases (docs/design/spaces-and-work.md §9.1) and the design asks
every step to be **reversible**, so next to it there is `rollback/0006_spaces.sql`:

* `migrate.py` reads only `migrations/*.sql`, so `rollback/` is never
  applied by mistake;
* it removes exactly what 0006 adds (the six `brain_space*` /
  `brain_project*` tables, `mcp_tokens.space_id`, `brain_users.account_type`, the
  `spaces.*` rows of `brain_settings`) and last the `0006_spaces` row of
  `schema_migrations`, so 0006 can be applied again;
* going back to the previous image does **not** require it: old images
  ignore new tables and columns. It is needed only if the schema itself has to be removed.

```sh
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
     -f packages/brain_core/db/rollback/0006_spaces.sql
```

Per SPEC §49 eri-brain-api applies 0006 by itself at start (`spaces.ensure_spaces_tables`),
**executing this very file** only if the schema is not there yet, and records it in
`schema_migrations` with the same checksum as `migrate.py`.

### Rehearsal on a copy of the production schema

`scripts/db-migration-rehearsal.sh 0006_spaces` reads the live schema read-only
(`pg_dump --schema-only` + the rows of `schema_migrations`), restores it
in a throwaway container with the same image and a memory limit, puts a dummy
registry in it, applies, checks idempotence and the old images' queries, does the
rollback and compares the schema with the starting one.

On the reference installation the recorded `0001_baseline` had a checksum
different from the file on disk (the file was depersonalised after being applied,
commit `13ec7c55`, comments only). On 2026-10-14 it was realigned with an `UPDATE`
guarded by the old checksum before applying 0005 and 0006; an installation in the
same situation does the same (or uses `--allow-checksum-drift`, which however also hides
any real future drift). Today both checksums of `0001` are
accepted by `ACCEPTED_CHECKSUMS`, so this realignment is no longer needed.

If the migration is already applied on the source the rehearsal says so and runs
only the additional checks (`REHEARSAL_CHECK`, for example
`eri-brain-api/tests/pg_spaces_check.py`) on the copy of today's schema.

### Applying it in production

1. **Direct dump** of the `mem0` database (`docker exec <postgres> pg_dump -U mem0 mem0 |
   gzip > …`), verified (`gzip -t`, size, presence of `mem0_memories`). Do not
   rely on the installation's backup script: it may no longer include `mem0`.
2. Rehearsal on the schema copy (above).
3. Known checksum drift in comments only: realignment with a guarded `UPDATE`.
4. `migrate.py --dry-run` (no drift, only the expected pending ones), then without
   `--dry-run`, then `--dry-run` again (aligned).

---

## Tests

```sh
python3 test_migrate.py            # or: python3 -m pytest test_migrate.py
```

28 tests, **no database required**: the psycopg2 connection is replaced
by a double that records the SQL received. They cover numeric ordering,
exclusion of `.template` files, rejection of malformed names and duplicate numbers,
checksum stability, planning, idempotence of the second
round, drift detection, rollback on error, taking and releasing the
advisory lock, and the fact that `--dry-run` emits no writes.
There are also checks on the real `0001_baseline.sql`: that it is entirely
idempotent, that it contains no destructive statements and that it covers all 18
production tables.

---

## Note on the baseline

**Numbering gap: there is no `0028`.** The number was claimed by the memory shadow-mode work
when the project-faces migration was already written, so faces took `0029`; the
memory work shipped without a SQL migration. The runner orders by number and refuses only
duplicates, so the gap is harmless. A new migration takes the next free number after the
highest (`0031`), never `0028`. `test_migrate.py` pins the gap: any other hole fails.

`0001_baseline.sql` is the snapshot of the production schema at 2026-07-28,
taken from the live database and cross-checked with the `_ensure_*`. It was verified
by applying it to an empty, identical Postgres (`pgvector/pgvector:pg16`) and
comparing the resulting `pg_dump --schema-only` with that of
production: **identical output, line by line**.

On an existing database it changes nothing, by construction: all the
`CREATE TABLE` are `IF NOT EXISTS` with the constraints declared inline, so
an already present table is skipped as a whole without trying to re-add
its constraints.

The `_ensure_*` in the servers have **not yet been removed**: as long as they are there,
they and the baseline say the same thing and do no harm. Removal is
a later step, to be done when `migrate.py` runs at container start.
