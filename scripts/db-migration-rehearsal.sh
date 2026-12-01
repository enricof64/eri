#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Rehearse the pending migrations, and a rollback, on a COPY of the live schema.
#
#   scripts/db-migration-rehearsal.sh [VERSION]      # e.g. 0006_spaces
#
# The live database is only READ (pg_dump --schema-only, plus the rows of
# schema_migrations so the copy is at the same version). Everything else runs in
# a throwaway container started from the SAME image as the live one, with a
# memory cap, on a random localhost port, removed on exit. No personal data is
# copied: the registry of the copy is a fictional one (alice, bob, a household
# group, an agent), enough to exercise backfills.
#
# Steps: restore the schema copy → apply every migration BEFORE VERSION (what
# production is still missing) → dump «before» → migrate.py --dry-run, apply,
# --dry-run again (must be aligned) → re-run VERSION's SQL by hand (must be a
# no-op) → the queries old images run (registry read, INSERTs with named
# columns, deleting a person) → apply rollback/VERSION.sql → dump «rolled back»
# and diff it with «before» (must be identical) → apply again.
#
# Env: SRC_CONTAINER (default PG_CONTAINER, then second_brain-postgres-1; the reference
# install sets postgresql16-mem0), SRC_DB / SRC_USER (default
# mem0), MEM_LIMIT (default 1g), REHEARSAL_CHECK (a command run against the
# migrated copy, see below), MIGRATE_FLAGS (extra migrate.py flags, e.g.
# --allow-checksum-drift when the live database recorded an older text of an
# already-applied migration — the rehearsal then reproduces what the operator
# will have to run). Needs docker, python3 with psycopg2.
set -euo pipefail

VERSION="${1:-0006_spaces}"
SRC_CONTAINER="${SRC_CONTAINER:-${PG_CONTAINER:-second_brain-postgres-1}}"
SRC_DB="${SRC_DB:-mem0}"
SRC_USER="${SRC_USER:-mem0}"
MEM_LIMIT="${MEM_LIMIT:-1g}"
read -r -a FLAGS <<< "${MIGRATE_FLAGS:-}"

HERE="$(cd "$(dirname "$0")/.." && pwd)"
DB_DIR="$HERE/packages/brain_core/db"
UP="$DB_DIR/migrations/$VERSION.sql"
DOWN="$DB_DIR/rollback/$VERSION.sql"
[ -f "$UP" ] || { echo "rehearsal: $UP not found"; exit 2; }
[ -f "$DOWN" ] || { echo "rehearsal: $DOWN not found"; exit 2; }

WORK="$(mktemp -d)"
NAME="sb-migration-rehearsal-$$"
PW="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

step() { printf '\n== %s\n' "$*"; }
q() { docker exec -i -e PGOPTIONS="-c client_min_messages=warning" "$NAME" psql -U rehearsal -d rehearsal -v ON_ERROR_STOP=1 -qAt "$@"; }
schema() { docker exec "$NAME" pg_dump -U rehearsal -d rehearsal --schema-only --no-owner \
             --no-privileges | grep -v '^--' | grep -v '^$' | grep -v '^\\\(un\)\?restrict '; }

step "read-only dump of the live schema ($SRC_CONTAINER/$SRC_DB)"
docker exec "$SRC_CONTAINER" pg_dump -U "$SRC_USER" -d "$SRC_DB" --schema-only \
    --no-owner --no-privileges > "$WORK/schema.sql"
docker exec "$SRC_CONTAINER" pg_dump -U "$SRC_USER" -d "$SRC_DB" --data-only \
    --table=schema_migrations > "$WORK/versions.sql" 2>/dev/null || : > "$WORK/versions.sql"
IMAGE="$(docker inspect "$SRC_CONTAINER" --format '{{.Image}}')"
echo "schema: $(grep -c '^CREATE TABLE' "$WORK/schema.sql") tables; image $IMAGE"

step "throwaway container ($MEM_LIMIT)"
docker run -d --rm --name "$NAME" --memory "$MEM_LIMIT" -e POSTGRES_USER=rehearsal \
    -e POSTGRES_PASSWORD="$PW" -e POSTGRES_DB=rehearsal -p 127.0.0.1::5432 "$IMAGE" >/dev/null
for _ in $(seq 60); do
    docker exec "$NAME" pg_isready -U rehearsal -d rehearsal -q 2>/dev/null && break; sleep 1
done
sleep 2   # the entrypoint restarts the server once after init
for _ in $(seq 30); do
    docker exec "$NAME" psql -U rehearsal -d rehearsal -qAtc 'select 1' >/dev/null 2>&1 && break; sleep 1
done
PORT="$(docker port "$NAME" 5432/tcp | head -1 | sed 's/.*://')"
DSN="postgresql://rehearsal:$PW@127.0.0.1:$PORT/rehearsal"
q < "$WORK/schema.sql" >/dev/null
q < "$WORK/versions.sql" >/dev/null
echo "applied on the copy: $(q -c "select string_agg(version, ' ' order by version) from schema_migrations" 2>/dev/null || echo none)"

ALREADY=""
if q -c "select 1 from schema_migrations where version = '$VERSION'" 2>/dev/null | grep -q 1; then
    # The live database has VERSION already: there is nothing to rehearse,
    # only the extra checks (REHEARSAL_CHECK) on a copy of today's schema.
    ALREADY=1
    echo "$VERSION is already applied on the source: running the extra checks only"
fi

step "fictional registry"
q <<'SQL'
INSERT INTO brain_users (user_id, display_name, kind, is_primary, is_admin) VALUES
  ('alice', 'Alice', 'human', true, true), ('bob', 'Bob', 'human', false, false),
  ('family', 'Household', 'shared', false, false), ('assistant', 'Assistant', 'agent', false, false);
INSERT INTO brain_user_groups VALUES ('alice', 'family'), ('bob', 'family'), ('assistant', 'family');
SQL

if [ -n "$ALREADY" ]; then
    if [ -n "${REHEARSAL_CHECK:-}" ]; then
        step "extra check"
        REHEARSAL_CONTAINER="$NAME" REHEARSAL_DSN="$DSN" \
            REHEARSAL_DSN_INNER="postgresql://rehearsal:$PW@127.0.0.1:5432/rehearsal" \
            bash -c "$REHEARSAL_CHECK"
    fi
    printf '\nrehearsal of %s: OK (already applied on the source; extra checks only)\n' "$VERSION"
    exit 0
fi

step "migrations before $VERSION (what the live database is still missing)"
mkdir -p "$WORK/before"
for f in "$DB_DIR"/migrations/*.sql; do
    [[ "$(basename "$f")" < "$VERSION.sql" ]] && cp "$f" "$WORK/before/"
done
python3 "$DB_DIR/migrate.py" "${FLAGS[@]}" --database-url "$DSN" --migrations-dir "$WORK/before" | tail -3
schema > "$WORK/before.schema"

step "dry run, apply, dry run"
python3 "$DB_DIR/migrate.py" "${FLAGS[@]}" --database-url "$DSN" --dry-run | grep -E 'pending|drift|DRY'
python3 "$DB_DIR/migrate.py" "${FLAGS[@]}" --database-url "$DSN" | tail -2
python3 "$DB_DIR/migrate.py" "${FLAGS[@]}" --database-url "$DSN" --dry-run | grep 'DRY RUN: database allineato'
schema > "$WORK/after.schema"

step "re-running $VERSION by hand is a no-op"
q -1 -f - < "$UP" >/dev/null
schema | diff -u "$WORK/after.schema" - && echo "schema unchanged"

step "what the migration wrote"
q -c "select id || ' ' || kind || ' ' || scope_id from brain_spaces order by id" 2>/dev/null || true
q -c "select space_id || ' ' || user_id || ' ' || role from brain_space_members order by 1" 2>/dev/null || true
q -c "select key || ' ' || value::text from brain_settings where key like 'spaces.%'" 2>/dev/null || true

if [ -n "${REHEARSAL_CHECK:-}" ]; then
    # Extra checks against the migrated copy (e.g. a service's SQL), run with
    # the copy's coordinates: REHEARSAL_CONTAINER (to join its network
    # namespace), REHEARSAL_DSN (from the host), REHEARSAL_DSN_INNER (from
    # inside that namespace).
    step "extra check"
    REHEARSAL_CONTAINER="$NAME" REHEARSAL_DSN="$DSN" \
        REHEARSAL_DSN_INNER="postgresql://rehearsal:$PW@127.0.0.1:5432/rehearsal" \
        bash -c "$REHEARSAL_CHECK"
fi

step "queries of the previous images still work"
q <<'SQL'
SELECT user_id, display_name, kind, emails, is_primary, persona_prompt, active, is_admin, owner_id FROM brain_users;
INSERT INTO brain_users(user_id,display_name,kind,emails,is_primary,persona_prompt,is_admin)
  VALUES ('dave','Dave','human','{}',false,NULL,false);
INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by, expires_at)
  VALUES ('t1','h1','p1','dave','dave', now() + interval '1 day');
INSERT INTO mcp_tokens (name, token_hash, token_prefix, user_scope, created_by) VALUES ('t2','h2','p2','all','dave');
INSERT INTO brain_settings(key,value) VALUES('ingest','{}')
  ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, updated_at=now();
DELETE FROM mcp_tokens WHERE name IN ('t1','t2');
DELETE FROM brain_users WHERE user_id IN ('dave', 'bob');
SQL
echo "ok"

step "rollback, then compare with «before»"
q -1 -f - < "$DOWN" >/dev/null
schema > "$WORK/rolledback.schema"
if diff -u "$WORK/before.schema" "$WORK/rolledback.schema"; then
    echo "rolled-back schema identical to the schema before $VERSION"
else
    echo "rehearsal: rollback left differences (above)"; exit 1
fi

step "apply again after the rollback"
python3 "$DB_DIR/migrate.py" "${FLAGS[@]}" --database-url "$DSN" | tail -1
schema | diff -u "$WORK/after.schema" - && echo "same schema as the first apply"

printf '\nrehearsal of %s: OK\n' "$VERSION"
