#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Nightly consistent dump of the Second Brain databases: postgres (memories +
# RAG) and Monica's MariaDB (CRM). RAID-1 and file-level appdata backups don't
# protect against corruption or accidental deletes of a *running* DB dir —
# pg_dump / mariadb-dump do.
#
# Settings (environment or SB_HOST_ENV file; defaults in brackets):
#   BACKUP_DIR            where the dumps go [$BRAIN_DIR/backups]
#   BACKUP_KEEP_DAYS      retention of the dumps [14]
#   BACKUP_PG_DUMP        1 = also dump postgres (mem0 + RAG); set 0 when another
#                         job already owns the postgres dumps [1]
#   BACKUP_REQUIRE_MOUNT  a mountpoint that must be mounted, or the job aborts
#                         instead of writing into the root filesystem (e.g. a
#                         disk of an array that may be stopped) [empty: no check]
#   PG_CONTAINER          postgres container [second_brain-postgres-1]
#   CRON_MONITOR          cron_start/cron_end library [/etc/second-brain/cron-monitor.sh]
set -euo pipefail

# Host configuration (second-brain-host.env.example): plain KEY=value lines, read
# only if the file exists. A variable already set in the environment wins.
SB_HOST_ENV="${SB_HOST_ENV:-/boot/config/second-brain-host.env}"  # privacy-guard: allow
if [ -f "$SB_HOST_ENV" ]; then
    while IFS= read -r _line || [ -n "$_line" ]; do
        [[ "$_line" == *=* ]] || continue
        _k="${_line%%=*}"; _v="${_line#*=}"
        _k="${_k#"${_k%%[![:space:]]*}"}"; _k="${_k#export }"; _k="${_k%"${_k##*[![:space:]]}"}"
        [[ "$_k" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
        _v="${_v#"${_v%%[![:space:]]*}"}"; _v="${_v%"${_v##*[![:space:]]}"}"
        _v="${_v#[\"\']}"; _v="${_v%[\"\']}"
        [ -z "${!_k+x}" ] && export "$_k=$_v"
    done < "$SB_HOST_ENV"
    unset _line _k _v
fi

# Command that raises an alert (Unraid notification by default); replace to test.
SB_NOTIFY_CMD="${SB_NOTIFY_CMD:-/usr/local/emhttp/webGui/scripts/notify}"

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
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
BACKUP_PG_DUMP="${BACKUP_PG_DUMP:-1}"

# Mandatory guard when BACKUP_REQUIRE_MOUNT is set: with the disk unmounted,
# mkdir -p would create the folder on the root filesystem (RAM on Unraid) and
# gigabytes of dump would fill it. Better to skip the backup than to lose the host.
if [ -n "${BACKUP_REQUIRE_MOUNT:-}" ] && ! mountpoint -q "$BACKUP_REQUIRE_MOUNT"; then
    logger -t second_brain_db -- "ABORT: $BACKUP_REQUIRE_MOUNT not mounted"
    echo "ABORT: $BACKUP_REQUIRE_MOUNT not mounted" >&2
    exit 1
fi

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
# repo's `postgres` service (project `second_brain`). An install whose container
# has another name sets PG_CONTAINER (environment or SB_HOST_ENV file).
PG_CONTAINER="${PG_CONTAINER:-second_brain-postgres-1}"

if [ "$BACKUP_PG_DUMP" != "0" ]; then
    if docker exec "$PG_CONTAINER" pg_dump -U mem0 mem0 | gzip > "$OUT"; then
        find "$BACKUP_DIR" -name 'mem0-*.sql.gz' -mtime +$KEEP_DAYS -delete
    else
        rm -f "$OUT"
        "$SB_NOTIFY_CMD" -s "Second Brain backup FAILED" \
            -d "pg_dump of $PG_CONTAINER failed $(date)" -i alert
        FAIL=1
    fi
fi

# Monica CRM (MariaDB). Password comes from the container's own env so no
# credential lives in this script.
if docker exec monica-db sh -c \
    'mariadb-dump --single-transaction --quick -umonica -p"$MYSQL_PASSWORD" monica' \
    | gzip > "$OUT_MONICA"; then
    find "$BACKUP_DIR" -name 'monica-*.sql.gz' -mtime +$KEEP_DAYS -delete
else
    rm -f "$OUT_MONICA"
    "$SB_NOTIFY_CMD" -s "Second Brain Monica backup FAILED" \
        -d "mariadb-dump of monica-db failed $(date)" -i alert
    FAIL=1
fi

exit "$FAIL"
