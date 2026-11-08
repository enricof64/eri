#!/bin/bash
# Nightly consistent dump of the Second Brain databases: postgres (memories +
# RAG) and Monica's MariaDB (CRM). RAID-1 and file-level appdata backups don't
# protect against corruption or accidental deletes of a *running* DB dir —
# pg_dump / mariadb-dump do.
set -euo pipefail

# Monitoring hooks (cron_start/cron_end): CRON_MONITOR points at the library.
# Without it the job still runs, but says so on stderr — it is not monitored.
CRON_MONITOR="${CRON_MONITOR:-/etc/second-brain/cron-monitor.sh}"
if [ -f "$CRON_MONITOR" ]; then
    source "$CRON_MONITOR"
else
    echo "WARNING: $CRON_MONITOR not found (set CRON_MONITOR): job not monitored" >&2
    cron_start() { :; }; cron_end() { :; }
fi

# Cartella dell'installazione: BRAIN_DIR, altrimenti quella che contiene scripts/.
BRAIN_DIR="${BRAIN_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
BACKUP_DIR="${BACKUP_DIR:-$BRAIN_DIR/backups}"
KEEP_DAYS=14
mkdir -p "$BACKUP_DIR"
STAMP=$(date +%Y%m%d-%H%M)
OUT="$BACKUP_DIR/mem0-$STAMP.sql.gz"
OUT_MONICA="$BACKUP_DIR/monica-$STAMP.sql.gz"

_START=$(date +%s)
cron_start "second_brain_db"

_exit_handler() {
    local rc=$?
    rm -f "${OUT}.tmp" "${OUT_MONICA}.tmp" 2>/dev/null || true
    cron_end "second_brain_db" "$rc" "$_START"
}
trap _exit_handler EXIT

FAIL=0

# The postgres container: PG_CONTAINER, otherwise the name Compose gives the
# repo's `postgres` service (project `second_brain`). The reference install
# keeps its historical name: PG_CONTAINER=postgresql16-mem0.
PG_CONTAINER="${PG_CONTAINER:-second_brain-postgres-1}"

if docker exec "$PG_CONTAINER" pg_dump -U mem0 mem0 | gzip > "$OUT"; then
    find "$BACKUP_DIR" -name 'mem0-*.sql.gz' -mtime +$KEEP_DAYS -delete
else
    rm -f "$OUT"
    /usr/local/emhttp/webGui/scripts/notify -s "Second Brain backup FAILED" \
        -d "pg_dump of $PG_CONTAINER failed $(date)" -i alert
    FAIL=1
fi

# Monica CRM (MariaDB). Password comes from the container's own env so no
# credential lives in this script.
if docker exec monica-db sh -c \
    'mariadb-dump --single-transaction --quick -umonica -p"$MYSQL_PASSWORD" monica' \
    | gzip > "$OUT_MONICA"; then
    find "$BACKUP_DIR" -name 'monica-*.sql.gz' -mtime +$KEEP_DAYS -delete
else
    rm -f "$OUT_MONICA"
    /usr/local/emhttp/webGui/scripts/notify -s "Second Brain Monica backup FAILED" \
        -d "mariadb-dump of monica-db failed $(date)" -i alert
    FAIL=1
fi

exit "$FAIL"
