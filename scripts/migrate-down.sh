#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ─────────────────────────────────────────────────────────────────────────────
# scripts/migrate-down.sh — undo the N newest database migrations of a compose
# project, with a backup as a PRE-CONDITION.
#
#   bash scripts/migrate-down.sh -n 2 --dry-run                 # the plan, nothing written
#   bash scripts/migrate-down.sh -n 2 --backup-file backup.sql.gz
#
# Run it in the directory that holds docker-compose.yml and .env, from a
# checkout of the version you are going BACK TO or newer (the down files live in
# packages/brain_core/db/rollback/ and are read from this checkout).
#
# It refuses to write unless --backup-file names a gzip dump made in the last
# 24 hours. The exact command (docs/operate/upgrade.md §2, backup-restore.md §4.1):
#
#   docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > backup-$(date +%Y%m%d-%H%M).sql.gz
#
# What it does: reads schema_migrations (newest first), takes the N newest,
# checks each has a rollback file (an irreversible one stops the plan: the way
# back is the backup), STOPS eri-brain-api (a newer eri-brain-api re-applies migrations
# 0006+ when it starts, which would undo your undo), applies each down in its own
# transaction with ON_ERROR_STOP, and prints what to do next. It never starts
# eri-brain-api again: put the old SB_TAG in .env first, then docker compose up -d.
# Only packages/brain_core/db migrations: the SQLite stores of brain-assist
# (history, agents, skills) have their own runner and no down.
# ─────────────────────────────────────────────────────────────────────────────
set -eu
set -o pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
RB="$HERE/packages/brain_core/db/rollback"
N=1; DRY=0; BACKUP=""
while [ $# -gt 0 ]; do
  case "$1" in
    -n) shift; N="${1:?-n needs a number}" ;;
    --backup-file) shift; BACKUP="${1:?--backup-file needs a path}" ;;
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
case "$N" in ''|*[!0-9]*) echo "-n must be a positive number" >&2; exit 2 ;; esac
[ "$N" -ge 1 ] || { echo "-n must be at least 1" >&2; exit 2; }
die() { echo "STOP: $*" >&2; exit 1; }

get_env() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 | tr -d "'\"" || true; }
PGU="$(get_env POSTGRES_USER)"; PGU="${PGU:-mem0}"
PGD="$(get_env POSTGRES_DB)"; PGD="${PGD:-mem0}"
psql_() { docker compose exec -T postgres psql -U "$PGU" -d "$PGD" -v ON_ERROR_STOP=1 "$@"; }

[ -f docker-compose.yml ] || die "run this in the directory with docker-compose.yml and .env."
APPLIED="$(psql_ -qAt -c "SELECT version FROM schema_migrations ORDER BY version DESC" 2>/dev/null)" \
  || die "cannot read schema_migrations (is postgres up? docker compose ps)."
[ -n "$APPLIED" ] || die "schema_migrations is empty: nothing to undo (migrations run by eri-brain-api at start may not be registered here)."

PLAN=""; i=0
for v in $(echo "$APPLIED"); do
  [ "$i" -lt "$N" ] || break
  if [ ! -f "$RB/$v.sql" ]; then
    echo "!! $v has no rollback file in this checkout (irreversible, or this checkout is older than the migration)." >&2
    echo "   The way back past it is a restore: docs/deploy/backup-restore.md §5.2. Table of irreversible migrations: docs/operate/upgrade.md §5." >&2
    [ -n "$PLAN" ] && echo "   Nothing was undone. Ask for fewer steps to stay above it (-n ${i}; that would undo:$PLAN)." >&2
    exit 1
  fi
  PLAN="$PLAN $v"; i=$((i + 1))
done
echo "Newest first, would undo:$PLAN"
for v in $PLAN; do echo "  - $v   (rollback/$v.sql: read its header for what is lost)"; done

BACKUP_CMD='docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "backup-$(date +%Y%m%d-%H%M).sql.gz"'
if [ -z "$BACKUP" ]; then
  echo
  echo "PRE-CONDITION: a fresh backup. Take it now:"
  echo "  $BACKUP_CMD"
  echo "then run again with --backup-file <that file>."
  [ "$DRY" = 1 ] && exit 0
  exit 2
fi
[ -s "$BACKUP" ] || die "$BACKUP does not exist or is empty."
gzip -t "$BACKUP" 2>/dev/null || die "$BACKUP is not a valid gzip file."
gzip -dc "$BACKUP" 2>/dev/null | head -c 4096 | grep -q 'PostgreSQL database dump' || die "$BACKUP does not look like a pg_dump (no 'PostgreSQL database dump' header)."
if [ -n "$(find "$BACKUP" -mtime +0 2>/dev/null)" ]; then die "$BACKUP is older than 24 hours: take a fresh one."; fi
echo "backup: $BACKUP ($(wc -c < "$BACKUP" | tr -d ' ') bytes, gzip ok)"
if [ "$DRY" = 1 ]; then echo "(dry run: nothing written)"; exit 0; fi

echo "stopping eri-brain-api (a newer one would re-apply migrations when it starts)..."
docker compose stop eri-brain-api >/dev/null
for v in $PLAN; do
  echo "undoing $v ..."
  psql_ --single-transaction -q -f - < "$RB/$v.sql" || die "$v failed: nothing of it was applied (single transaction). eri-brain-api is still stopped."
done
echo
echo "Done: undone$PLAN. eri-brain-api is STOPPED on purpose. Next:"
echo "  1. put the SB_TAG of the version you are going back to in .env (git checkout its tag, bash install/upgrade.sh <tag>, or by hand)"
echo "  2. docker compose up -d"
echo "  3. docker compose exec -T postgres psql -U $PGU -d $PGD -c 'SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 5'"
echo "If connector encryption was turned on after that release: docs/deploy/backup-restore.md §6.4 FIRST."
