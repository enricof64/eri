#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# ─────────────────────────────────────────────────────────────────────────────
# install/upgrade.sh — move a running stack to the images of THIS checkout.
#
#   git pull                       # or: git checkout vX.Y.Z  (the code you want to run)
#   bash install/upgrade.sh        # shows the plan, asks, backs up the .env, pins SB_TAG
#   bash install/upgrade.sh --yes  # no questions (you already took the database backup)
#   bash install/upgrade.sh 1.0.80 # an exact tag instead of the one of this checkout
#
# It does NOT take the database backup for you (it prints the command and asks
# you to confirm it): migrations are mostly forward-only. It then writes
# SB_TAG=<tag> in .env (previous .env kept as .env.pre-upgrade), pulls, recreates
# the services and waits for them. The way back is printed at the end and written
# in docs/operate/upgrade.md §5 (images AND schema).
# ─────────────────────────────────────────────────────────────────────────────
set -eu
set -o pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
ENV_FILE="$ROOT/.env"
BUILT="mem0-api eri-rag-api mem0-mcp brain-assist mem0-dashboard mem0-ingest"
YES=0; WANT=""
for a in "$@"; do
  case "$a" in
    -y|--yes) YES=1 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    -*) echo "unknown option $a" >&2; exit 2 ;;
    *) WANT="$a" ;;
  esac
done
die() { echo "STOP: $*" >&2; exit 1; }
say() { echo "    $*"; }
. "$ROOT/install/lib.sh"
[ -f "$ENV_FILE" ] || die ".env is missing: this is not an installed stack."
command -v docker >/dev/null 2>&1 || die "Docker is missing."

PREFIX="$(get_kv "$ENV_FILE" SB_IMAGE_PREFIX)"; PREFIX="${PREFIX:-ghcr.io/enricof64/eri}"
OLD="$(get_kv "$ENV_FILE" SB_TAG)"; OLD="${OLD:-latest}"
if [ -n "$WANT" ]; then
  NEW="${WANT#v}"; WHY=""
  for s in $BUILT; do docker manifest inspect "$PREFIX/$s:$NEW" >/dev/null 2>&1 || die "$PREFIX/$s:$NEW does not exist (or the registry needs a login)."; done
else
  resolve_tag "$PREFIX" auto "$BUILT"; NEW="$RESOLVE_TAG"; WHY="$RESOLVE_WHY"
  [ "$NEW" != latest ] || die "cannot pin a tag for this checkout: $WHY. Name one: bash install/upgrade.sh <x.y.z|sha-xxxxxxx>."
fi
echo "Current SB_TAG: $OLD"
echo "Target  SB_TAG: $NEW   (checkout: $(git rev-parse --short HEAD 2>/dev/null || echo '?'))"
[ "$OLD" != "$NEW" ] || { echo "Already on $NEW: nothing to change (docker compose pull && docker compose up -d re-applies it)."; exit 0; }
cat <<EOT

Before you continue:
  1. Read the migration notes: docs/operate/upgrade.md (§4 how migrations run,
     §5 rollback, the table of irreversible migrations) and what changed:
       git log --oneline -- packages/brain_core/db/migrations
  2. Take a database backup. It is the only way back from a migration that cannot be undone:
       docker compose exec -T postgres pg_dump -U "\$(grep ^POSTGRES_USER= .env | cut -d= -f2)" "\$(grep ^POSTGRES_DB= .env | cut -d= -f2)" | gzip > "backup-\$(date +%Y%m%d-%H%M).sql.gz"
     (the full procedure and what it does not cover: docs/deploy/backup-restore.md §4)
EOT
if [ "$YES" != 1 ]; then
  ( : < /dev/tty ) 2>/dev/null || die "no terminal to ask: run again with --yes once the backup is done."
  printf 'Backup done and notes read? Type "yes" to upgrade %s -> %s: ' "$OLD" "$NEW" > /dev/tty
  IFS= read -r ans < /dev/tty || ans=""
  [ "$ans" = yes ] || die "not confirmed."
fi
# Only what is running: a bare `up -d` would also start services of the full stack
# that were stopped on purpose (or never started by the minimal install).
RUNNING="$(docker compose ps --services --status running | tr '\n' ' ')"
[ -n "$RUNNING" ] || die "no service is running: start the stack first (./install.sh)."
umask 077
rm -f "$ENV_FILE.pre-upgrade"   # cp onto an existing file keeps ITS mode, whatever the umask
cp "$ENV_FILE" "$ENV_FILE.pre-upgrade"
set_kv "$ENV_FILE" SB_TAG "$NEW"
# shellcheck disable=SC2086
docker compose pull $RUNNING || { cp "$ENV_FILE.pre-upgrade" "$ENV_FILE"; die "pull failed: .env restored (SB_TAG=$OLD)."; }
# shellcheck disable=SC2086
docker compose up -d $RUNNING
docker compose ps
cat <<EOT

Upgraded to SB_TAG=$NEW. Watch it: docker compose ps  /  docker compose logs -f mem0-api
Way back (images AND schema): docs/operate/upgrade.md §5.  Short form, only if no
migration ran or the new schema is compatible:  restore .env.pre-upgrade (SB_TAG=$OLD)
and docker compose up -d. The previous .env is in .env.pre-upgrade (it holds
every secret: delete it once the new version has settled).
EOT
