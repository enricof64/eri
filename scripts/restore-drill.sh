#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Monthly restore drill: prove the nightly pg_dump is actually restorable.
# A backup you never restore is a hope, not a backup. This restores the latest
# dump into a throwaway database, checks the key tables have plausible row
# counts vs the live DB, then drops the scratch DB. Fails loudly if anything
# is off so the ntfy-run wrapper alerts.
#
# Settings (environment or SB_HOST_ENV file): BACKUP_DIR [$BRAIN_DIR/backups],
# PG_CONTAINER [second_brain-postgres-1], MONICA_CONTAINER [monica-db; skipped when neither the
# container nor a monica dump exists], CRON_MONITOR. The postgres dump is
# found as mem0-*.sql.gz or mem0_*.sql.gz, so a dump made by another job that
# names files with an underscore is accepted too.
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
DRILL_DB=mem0_drill
LIVE_DB=mem0
# The drill only ever writes into the scratch database. Belt and braces: the two
# names must differ whatever somebody edits above.
[ "$DRILL_DB" != "$LIVE_DB" ] || { echo "restore-drill: scratch database == live database, refusing"; exit 2; }
# The postgres container: PG_CONTAINER, otherwise the name Compose gives the
# repo's `postgres` service. Another name: set PG_CONTAINER.
PG_CONTAINER="${PG_CONTAINER:-second_brain-postgres-1}"
TOLERANCE=50   # live grows between dump and drill (esp. RAG ingest); only a
               # gross shortfall (truncated/corrupt dump) should fail the drill

_START=$(date +%s)
cron_start "second_brain_restore_drill"

_cleanup() { docker exec "$PG_CONTAINER" dropdb -U mem0 --if-exists "$DRILL_DB" 2>/dev/null || true; }
_exit_handler() {
    local rc=$?
    _cleanup
    cron_end "second_brain_restore_drill" "$rc" "$_START"
}
trap _exit_handler EXIT

LATEST=$(ls -1t "$BACKUP_DIR"/mem0[-_]*.sql.gz 2>/dev/null | head -1 || true)
if [ -z "$LATEST" ]; then
    echo "restore-drill: no backup found in $BACKUP_DIR"; exit 1
fi
echo "restore-drill: using $LATEST"

# A dump written by `pg_dumpall` (the "mem0_*.sql.gz" names this script accepts
# are the other job's) carries `\connect <db>` and CREATE/DROP DATABASE lines.
# Fed to psql -d mem0_drill they would silently switch to the LIVE database and
# load the data again into production tables. Refuse such a file before any
# byte of it reaches psql: the drill needs a single-database dump.
if gunzip -c "$LATEST" | grep -qaE '^(\\(connect|c)[[:space:]]|(CREATE|DROP)[[:space:]]+DATABASE[[:space:]])'; then
    echo "restore-drill: $LATEST contains \\connect or CREATE/DROP DATABASE (a pg_dumpall dump): refusing, it could write into the live database. Drill a pg_dump of the single database."
    exit 1
fi

# fresh scratch DB, then restore into it
_cleanup
docker exec "$PG_CONTAINER" createdb -U mem0 "$DRILL_DB"
RESTORE_LOG="$(mktemp)"
trap 'rm -f "$RESTORE_LOG"; _exit_handler' EXIT
if ! gunzip -c "$LATEST" | docker exec -i "$PG_CONTAINER" psql -U mem0 -d "$DRILL_DB" -q >/dev/null 2>"$RESTORE_LOG"; then
    echo "restore-drill: psql restore FAILED"; exit 1
fi
# psql goes on after an error: a dump that loads "except for" a table used to PASS
# as long as the two counted tables were fine. Any ERROR is a failed drill.
RESTORE_ERRORS=$(grep -c 'ERROR:' "$RESTORE_LOG" || true)
if [ "${RESTORE_ERRORS:-0}" -gt 0 ] && [ "${RESTORE_DRILL_TOLERATE_ERRORS:-0}" != 1 ]; then
    echo "restore-drill: the restore printed $RESTORE_ERRORS error(s), first ones:"
    grep 'ERROR:' "$RESTORE_LOG" | head -5 | sed 's/^/    /'
    exit 1
fi

_count() {  # $1 = db, $2 = table
    docker exec "$PG_CONTAINER" psql -U mem0 -d "$1" -tAc \
        "SELECT count(*) FROM $2" 2>/dev/null | tr -d '[:space:]' || echo 0
}

FAIL=0
for TBL in mem0_memories eri_rag; do
    LIVE=$(_count "$LIVE_DB" "$TBL"); REST=$(_count "$DRILL_DB" "$TBL")
    echo "restore-drill: $TBL live=$LIVE restored=$REST"
    if ! [[ "$REST" =~ ^[0-9]+$ ]] || [ "$REST" -eq 0 ]; then
        echo "restore-drill: $TBL restored empty/invalid"; FAIL=1; continue
    fi
    # restored should be within TOLERANCE% below live (live only grows)
    if [ "$LIVE" -gt 0 ]; then
        MIN=$(( LIVE * (100 - TOLERANCE) / 100 ))
        [ "$REST" -lt "$MIN" ] && { echo "restore-drill: $TBL drift too large ($REST < $MIN)"; FAIL=1; }
    fi
done

# --- Monica (MariaDB) drill: restore latest dump into a scratch DB ---
MONICA_DRILL_DB=monica_drill
# Monica's MariaDB container (an install without the contacts overlay has none; its dump is then not needed)
MONICA_CONTAINER="${MONICA_CONTAINER:-monica-db}"
_monica_sql() {  # root creds from the container's own env; $1 = optional db
    docker exec -i "$MONICA_CONTAINER" sh -c "MYSQL_PWD=\"\$MYSQL_ROOT_PASSWORD\" exec mariadb -uroot ${1:-}"
}
_monica_cleanup() { echo "DROP DATABASE IF EXISTS $MONICA_DRILL_DB;" | _monica_sql 2>/dev/null || true; }

LATEST_MONICA=$(ls -1t "$BACKUP_DIR"/monica-*.sql.gz 2>/dev/null | head -1 || true)
if [ -z "$LATEST_MONICA" ] && ! docker inspect "$MONICA_CONTAINER" >/dev/null 2>&1; then
    echo "restore-drill: no Monica container and no monica dump: skipped"
elif [ -z "$LATEST_MONICA" ]; then
    echo "restore-drill: no monica backup found"; FAIL=1
else
    echo "restore-drill: using $LATEST_MONICA"
    _monica_cleanup
    echo "CREATE DATABASE $MONICA_DRILL_DB;" | _monica_sql
    if ! gunzip -c "$LATEST_MONICA" | _monica_sql "$MONICA_DRILL_DB" >/dev/null; then
        echo "restore-drill: monica restore FAILED"; FAIL=1
    else
        M_LIVE=$(echo "SELECT count(*) FROM contacts;" | _monica_sql "-N monica" | tr -d '[:space:]' || echo 0)
        M_REST=$(echo "SELECT count(*) FROM contacts;" | _monica_sql "-N $MONICA_DRILL_DB" | tr -d '[:space:]' || echo 0)
        echo "restore-drill: monica contacts live=$M_LIVE restored=$M_REST"
        if ! [[ "$M_REST" =~ ^[0-9]+$ ]] || [ "$M_REST" -eq 0 ] || [ "$M_REST" -lt $(( M_LIVE * (100 - TOLERANCE) / 100 )) ]; then
            echo "restore-drill: monica contacts restored empty/short"; FAIL=1
        fi
    fi
    _monica_cleanup
fi

if [ "$FAIL" -ne 0 ]; then
    "$SB_NOTIFY_CMD" -s "Second Brain restore drill FAILED" \
        -d "Restore of $LATEST / ${LATEST_MONICA:-no-monica-dump} did not verify. Check backups $(date)" -i alert
    exit 1
fi
echo "restore-drill: PASS — $LATEST and $LATEST_MONICA are restorable"
