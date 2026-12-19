#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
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
#   BACKUP_EXCLUDE_RAW    1 = leave the DATA of the raw-text tables out of the postgres dump
#                         (capture_events, brain_phone_sms, raw_*: SPEC §822.3; the schema is
#                         still dumped, a pattern that matches nothing is no error). 0 = dump
#                         them too (a backup that must be able to restore the raw text) [1]
#   PG_CONTAINER          postgres container [second_brain-postgres-1]
#   BACKUP_MONICA         auto = dump Monica when its container exists (an install without the contacts
#                         overlay has none: no dump, no alert); 1 = always dump, a missing container is a
#                         failure; 0 = never [auto]
#   MONICA_CONTAINER      Monica's MariaDB container [monica-db; Compose names the repo's service
#                         second_brain-monica-db-1]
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

# Installation folder: BRAIN_DIR, otherwise the one that contains scripts/.
BRAIN_DIR="${BRAIN_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
BACKUP_DIR="${BACKUP_DIR:-$BRAIN_DIR/backups}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
BACKUP_PG_DUMP="${BACKUP_PG_DUMP:-1}"
BACKUP_EXCLUDE_RAW="${BACKUP_EXCLUDE_RAW:-1}"

# The dumps hold every memory, document and contact: nobody but the owner reads
# them (files 0600, a folder this script creates 0700). Without this the mode was
# whatever the cron's umask said (0644 on most hosts).
umask 077

# Retention is a number of days: an empty or odd value used to reach `find` as it
# was (`-mtime +` is an error, `-mtime +1;x` a surprise), after the new dump was
# already written. Refuse before touching anything.
case "$KEEP_DAYS" in
    ''|*[!0-9]*) echo "ABORT: BACKUP_KEEP_DAYS must be a whole number of days, got '$KEEP_DAYS'" >&2; exit 2 ;;
esac

# Mandatory guard when BACKUP_REQUIRE_MOUNT is set: with the disk unmounted,
# mkdir -p would create the folder on the root filesystem (RAM on Unraid) and
# gigabytes of dump would fill it. Better to skip the backup than to lose the host.
if [ -n "${BACKUP_REQUIRE_MOUNT:-}" ] && ! mountpoint -q "$BACKUP_REQUIRE_MOUNT"; then
    logger -t second_brain_db -- "ABORT: $BACKUP_REQUIRE_MOUNT not mounted"
    echo "ABORT: $BACKUP_REQUIRE_MOUNT not mounted" >&2
    exit 1
fi

[ -d "$BACKUP_DIR" ] || { mkdir -p "$BACKUP_DIR"; chmod 700 "$BACKUP_DIR"; }
STAMP=$(date +%Y%m%d-%H%M)
OUT="$BACKUP_DIR/mem0-$STAMP.sql.gz"
OUT_MONICA="$BACKUP_DIR/monica-$STAMP.sql.gz"

_START=$(date +%s)
cron_start "second_brain_db"

# A dump is written to <name>.tmp and renamed only when it is complete and a valid
# gzip: a kill, a full disk or a docker hiccup mid-dump must never leave a file
# with the final name that restore-drill.sh (newest file wins) would trust.
_exit_handler() {
    local rc=$?
    rm -f "${OUT}.tmp" "${OUT_MONICA}.tmp" 2>/dev/null || true
    cron_end "second_brain_db" "$rc" "$_START"
}
trap _exit_handler EXIT

# _finish TMP FINAL -> 0 when TMP is a non-empty, intact gzip, moved onto FINAL
_finish() {
    [ -s "$1" ] && gzip -t "$1" 2>/dev/null && mv -f "$1" "$2"
}

# Retention only ever touches this script's own files: regular files directly in
# BACKUP_DIR named <prefix>-*.sql.gz (no subfolders, no symlinks, no .tmp).
_prune() {
    find "$BACKUP_DIR" -maxdepth 1 -type f -name "$1-*.sql.gz" -mtime "+$KEEP_DAYS" -delete
}

FAIL=0

# The postgres container: PG_CONTAINER, otherwise the name Compose gives the
# repo's `postgres` service (project `second_brain`). An install whose container
# has another name sets PG_CONTAINER (environment or SB_HOST_ENV file).
PG_CONTAINER="${PG_CONTAINER:-second_brain-postgres-1}"

if [ "$BACKUP_PG_DUMP" != "0" ]; then
    # SPEC §822.3: raw text with its own table stays out of the dump (the schema is
    # still dumped; no match is no error).
    PG_DUMP_ARGS=(-U mem0)
    if [ "$BACKUP_EXCLUDE_RAW" != "0" ]; then
        PG_DUMP_ARGS+=(--exclude-table-data=capture_events --exclude-table-data=brain_phone_sms
                       --exclude-table-data='raw_*')
    fi
    if docker exec "$PG_CONTAINER" pg_dump "${PG_DUMP_ARGS[@]}" mem0 | gzip > "${OUT}.tmp" \
       && _finish "${OUT}.tmp" "$OUT"; then
        _prune mem0
    else
        rm -f "$OUT" "${OUT}.tmp"
        "$SB_NOTIFY_CMD" -s "Second Brain backup FAILED" \
            -d "pg_dump of $PG_CONTAINER failed $(date)" -i alert
        FAIL=1
    fi
fi

# Monica CRM (MariaDB). Skipped when the container does not exist (BACKUP_MONICA=auto), so an install
# without Monica does not raise a failure alert every night. The password comes from the container's own env, so no
# credential lives in this script, and it reaches mariadb-dump through the
# environment (MYSQL_PWD), not as `-p<password>` on a command line that any
# process on the host can read with `ps` / `docker top`.
MONICA_CONTAINER="${MONICA_CONTAINER:-monica-db}"
BACKUP_MONICA="${BACKUP_MONICA:-auto}"
if [ "$BACKUP_MONICA" = "auto" ]; then
    if docker inspect "$MONICA_CONTAINER" >/dev/null 2>&1; then BACKUP_MONICA=1; else BACKUP_MONICA=0
        echo "backup-db: no container $MONICA_CONTAINER, Monica not dumped (BACKUP_MONICA=1 to require it)" >&2
    fi
fi
if [ "$BACKUP_MONICA" = "0" ]; then
    :
elif docker exec "$MONICA_CONTAINER" sh -c \
    'MYSQL_PWD="$MYSQL_PASSWORD" exec mariadb-dump --single-transaction --quick -umonica monica' \
    | gzip > "${OUT_MONICA}.tmp" \
   && _finish "${OUT_MONICA}.tmp" "$OUT_MONICA"; then
    _prune monica
else
    rm -f "$OUT_MONICA" "${OUT_MONICA}.tmp"
    "$SB_NOTIFY_CMD" -s "Second Brain Monica backup FAILED" \
        -d "mariadb-dump of $MONICA_CONTAINER failed $(date)" -i alert
    FAIL=1
fi

exit "$FAIL"
