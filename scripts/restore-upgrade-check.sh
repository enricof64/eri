#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Prove that a Postgres dump (an older release's backup) restores AND upgrades to the current schema.
#
#   scripts/restore-upgrade-check.sh /path/to/backup.sql.gz [--keep]
#
# restore-check.py proves the file is a complete dump; restore-drill.sh proves it loads. This is the missing
# step in between: after a restore the database is at the version the dump was taken, and the services
# expect the current one. In a throwaway container (named tmp-eri-restore-upgrade-pg, memory-capped, published
# on 127.0.0.1 only, removed on exit) it
#   1. loads the dump (plain SQL, optionally gzip; a custom-format dump needs pg_restore: not handled here),
#   2. runs `migrate.py --dry-run` to show what is pending,
#   3. applies the pending migrations,
#   4. runs `--dry-run` again: it must report 0 pending,
#   5. re-applies (must be a no-op) and checks that every table the current code needs exists.
# Nothing but the scratch container is touched; the dump is only read.
#
# Env: PG_IMAGE (default: the pgvector image named in docker-compose.yml), MEM_LIMIT (default 2g).
# Needs docker, python3 with psycopg2. Exit 0 = restored and upgraded cleanly, 1 = a step failed, 2 = usage.
set -euo pipefail

DUMP="${1:-}"; KEEP="${2:-}"
[ -n "$DUMP" ] && [ -r "$DUMP" ] || { echo "usage: $0 DUMP.sql[.gz] [--keep]" >&2; exit 2; }
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MIGRATE="$ROOT/packages/brain_core/db/migrate.py"
IMAGE="${PG_IMAGE:-$(sed -n 's/^[[:space:]]*image:[[:space:]]*\(pgvector\/pgvector:[^[:space:]]*\).*/\1/p' "$ROOT/docker-compose.yml" | head -1)}"
IMAGE="${IMAGE:-pgvector/pgvector:pg16}"
NAME="tmp-eri-restore-upgrade-pg"
PW="$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"

cleanup() { [ "$KEEP" = "--keep" ] || docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --rm --name "$NAME" --memory "${MEM_LIMIT:-2g}" -p 127.0.0.1::5432 \
    -e POSTGRES_PASSWORD="$PW" -e POSTGRES_USER=rt -e POSTGRES_DB=rt "$IMAGE" >/dev/null
PORT="$(docker port "$NAME" 5432/tcp | head -1 | awk -F: '{print $NF}')"
URL="postgresql://rt:$PW@127.0.0.1:$PORT/rt"

ok=0
for _ in $(seq 1 90); do                      # the image restarts once after its init scripts
    if docker exec "$NAME" pg_isready -U rt -q 2>/dev/null; then ok=$((ok + 1)); [ "$ok" -ge 2 ] && break; fi
    sleep 1
done
[ "$ok" -ge 2 ] || { echo "restore-upgrade-check: scratch postgres did not come up" >&2; exit 1; }

echo "== 1. restore"
docker exec "$NAME" psql -U rt -d rt -qc "CREATE ROLE mem0 LOGIN; CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null 2>&1 || true
case "$DUMP" in *.gz) CAT="gzip -dc" ;; *) CAT="cat" ;; esac
$CAT "$DUMP" | docker exec -i "$NAME" psql -U rt -d rt -q -v ON_ERROR_STOP=0 -o /dev/null 2>"${TMPDIR:-/tmp}/restore-upgrade.err" || true
ERRS="$(grep -c '^ERROR' "${TMPDIR:-/tmp}/restore-upgrade.err" || true)"
echo "   restore finished, $ERRS ERROR line(s) (roles/owners from another host are expected; see the file above)"

echo "== 2. pending"
python3 -I "$MIGRATE" --database-url "$URL" --dry-run || true
echo "== 3. apply"
python3 -I "$MIGRATE" --database-url "$URL"
echo "== 4. aligned?"
python3 -I "$MIGRATE" --database-url "$URL" --dry-run | tee "${TMPDIR:-/tmp}/restore-upgrade.dry"
grep -Eq "da applicare +: 0$" "${TMPDIR:-/tmp}/restore-upgrade.dry" || { echo "restore-upgrade-check: not aligned after applying" >&2; exit 1; }
echo "== 5. second run is a no-op, tables present"
python3 -I "$MIGRATE" --database-url "$URL"
for t in schema_migrations brain_users mcp_tokens eri_rag brain_scope_grants brain_admin_audit app_pairing; do
    [ "$(docker exec "$NAME" psql -U rt -d rt -Atc "SELECT to_regclass('public.$t') IS NOT NULL")" = "t" ] \
        || { echo "restore-upgrade-check: table $t missing after upgrade" >&2; exit 1; }
done
echo "restore-upgrade-check: OK (restored, upgraded to head, aligned, idempotent)"
