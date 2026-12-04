#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Nightly restic backup of the host, hardened after the reliability audit of 2026-12-04:
#
#  * LOCK: `flock` on a file descriptor. The kernel drops it when the process dies (SIGKILL,
#    OOM kill), so a dead run can never leave a lock that makes every later night skip. The old
#    `[ -f /tmp/lock ] && exit 0` reported success for weeks.
#  * A SKIPPED run is a failure: it exits 75 (EX_TEMPFAIL), pushes `<prefix>_exit_code 75`
#    and alerts. Only a run that really backed up exits 0.
#  * The database is backed up through its CONSISTENT DUMP, never through the live data
#    directory: every directory in PG_DATA_DIRS is excluded, and the run refuses to start when
#    the dump directory has no dump younger than DUMP_MAX_AGE_H (a backup without the dump is
#    a backup without the database). A live PGDATA copy is not atomic, bloats the repository
#    with index churn and carries the raw tables the dump leaves out on purpose (SPEC §822.3).
#
# Settings (environment or the SB_HOST_ENV file, plain KEY=value; no secrets in that file):
#   RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE   the repository
#   BACKUP_PATHS         space-separated paths to back up                           [required]
#   BACKUP_EXCLUDES      space-separated --exclude patterns                          [empty]
#   PG_DATA_DIRS         space-separated live Postgres data dirs: always excluded   [empty]
#   DUMP_DIR             where the nightly dumps land (must be in BACKUP_PATHS)      [required]
#   DUMP_MAX_AGE_H       newest dump must be younger than this                      [30]
#   BACKUP_LOCK          lock file                          [/var/lock/restic-backup.lock]
#   BACKUP_LOG           log file                           [/var/log/restic-backup.log]
#   BACKUP_METRIC_PREFIX Pushgateway metric prefix                     [backup]
#   PUSHGATEWAY_URL      e.g. http://127.0.0.1:9091                    [empty = no metrics]
#   ERI_INFRA_URL, HERMES_INFRA_SECRET  brain-assist infra webhook (signed)    [empty = no alert]
#   RESTIC_KEEP          forget flags       [--keep-last 7 --keep-weekly 4 --keep-monthly 6]
set -uo pipefail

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
# Secrets live in a separate 0600 file (never in SB_HOST_ENV)
[ -n "${BRAIN_ENV_FILE:-}" ] && [ -f "$BRAIN_ENV_FILE" ] && { set +u; . "$BRAIN_ENV_FILE" 2>/dev/null; set -u; }

LOCK="${BACKUP_LOCK:-/var/lock/restic-backup.lock}"
LOG="${BACKUP_LOG:-/var/log/restic-backup.log}"
PREFIX="${BACKUP_METRIC_PREFIX:-backup}"
KEEP="${RESTIC_KEEP:---keep-last 7 --keep-weekly 4 --keep-monthly 6}"
DUMP_MAX_AGE_H="${DUMP_MAX_AGE_H:-30}"

_log() { echo "[$(date '+%F %T')] $*" >> "$LOG" 2>/dev/null || echo "$*" >&2; }

_notify() {   # $1 = ok|failed, $2 = text. Signed like every other host job; silent when not configured.
    [ -n "${ERI_INFRA_URL:-}" ] && [ -n "${HERMES_INFRA_SECRET:-}" ] || return 0
    local st="$1" txt body sig
    txt="$(printf '%s' "$2" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr '\n' ' ')"
    body=$(printf '{"name":"backup","status":"%s","source":"cron","priority_hint":"%s","output":"%s","error":"","timestamp":"%s"}' \
        "$st" "$([ "$st" = failed ] && echo high || echo normal)" "$txt" "$(date -u +%FT%TZ)")
    sig=$(printf '%s' "$body" | openssl dgst -sha256 -hmac "$HERMES_INFRA_SECRET" | awk '{print $NF}')
    curl -s --max-time 8 -X POST "$ERI_INFRA_URL" -H "Content-Type: application/json" \
        -H "X-Hub-Signature-256: sha256=${sig}" -d "$body" >/dev/null 2>&1 || true
}

_metrics() {  # $1 = exit code, $2 = duration
    [ -n "${PUSHGATEWAY_URL:-}" ] || return 0
    local now; now=$(date +%s)
    printf '# TYPE %s_exit_code gauge\n%s_exit_code %s\n# TYPE %s_duration_seconds gauge\n%s_duration_seconds %s\n# TYPE %s_last_run_timestamp gauge\n%s_last_run_timestamp %s\n' \
        "$PREFIX" "$PREFIX" "$1" "$PREFIX" "$PREFIX" "$2" "$PREFIX" "$PREFIX" "$now" |
        curl -s --max-time 5 --data-binary @- "$PUSHGATEWAY_URL/metrics/job/${PREFIX}" >/dev/null 2>&1 || true
    if [ "$1" -eq 0 ]; then
        printf '# TYPE %s_last_success_timestamp gauge\n%s_last_success_timestamp %s\n' "$PREFIX" "$PREFIX" "$now" |
            curl -s --max-time 5 --data-binary @- "$PUSHGATEWAY_URL/metrics/job/${PREFIX}_status" >/dev/null 2>&1 || true
    fi
}

# ── lock ────────────────────────────────────────────────────────────────────
exec 9>"$LOCK" || { _log "cannot open lock $LOCK"; _notify failed "backup: cannot open the lock file $LOCK"; exit 1; }
if ! flock -n 9; then
    _log "another backup run holds the lock: SKIPPED (exit 75)"
    _metrics 75 0
    _notify failed "Backup SKIPPED: the previous run is still holding the lock. If it is not running, check the process list for a stuck restic."
    exit 75
fi

START=$(date +%s)
fail() { local rc="$1"; shift; _log "FAILED: $*"; _metrics "$rc" $(( $(date +%s) - START )); _notify failed "Backup FAILED: $*"; exit "$rc"; }

[ -n "${BACKUP_PATHS:-}" ] || fail 2 "BACKUP_PATHS is not set"
[ -n "${DUMP_DIR:-}" ] || fail 2 "DUMP_DIR is not set"
command -v restic >/dev/null || fail 2 "restic not found"

# A backup without a fresh dump is a backup without the database.
if [ -z "$(find "$DUMP_DIR" -type f -mmin "-$(( DUMP_MAX_AGE_H * 60 ))" -print -quit 2>/dev/null)" ]; then
    fail 3 "no database dump younger than ${DUMP_MAX_AGE_H}h in the dump directory: refusing a backup without it"
fi

EXCL=()
for p in ${PG_DATA_DIRS:-}; do EXCL+=(--exclude="$p"); done      # never the live data directory
for p in ${BACKUP_EXCLUDES:-}; do EXCL+=(--exclude="$p"); done

_log "=== backup start ==="
# shellcheck disable=SC2086
restic backup $BACKUP_PATHS --group-by host "${EXCL[@]}" --verbose=1 >> "$LOG" 2>&1
RC=$?
_log "restic backup exit=$RC"

# The flock above guarantees no other run is alive: any repository lock left over is stale.
restic unlock >> "$LOG" 2>&1 || true
# shellcheck disable=SC2086
restic forget --group-by host $KEEP --prune >> "$LOG" 2>&1
FRC=$?
[ "$FRC" -ne 0 ] && { _log "retention failed (exit=$FRC)"; [ "$RC" -eq 0 ] && RC=$FRC; }

DUR=$(( $(date +%s) - START ))
_metrics "$RC" "$DUR"
if [ "$RC" -eq 0 ]; then
    _log "backup OK in ${DUR}s"; _notify ok "Backup completed in ${DUR}s."
else
    _log "backup FAILED exit=$RC"; _notify failed "Backup FAILED (exit=$RC) after ${DUR}s."
fi
exit "$RC"
