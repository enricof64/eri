#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ─────────────────────────────────────────────────────────────────────────────
# install/upgrade.sh — move a running stack to the images of THIS checkout.
#
#   git pull                       # or: git checkout vX.Y.Z  (the code you want to run)
#   bash install/upgrade.sh        # shows the plan, asks, backs up the .env, pins SB_TAG
#   bash install/upgrade.sh --yes  # no questions (you already took the database backup)
#   bash install/upgrade.sh 1.0.80 # an exact tag instead of the one of this checkout
#   bash install/upgrade.sh --no-migrate    # skip the database migrations (run migrate.py yourself)
#   bash install/upgrade.sh --check-names   # read-only pre-flight of the mem0-* -> eri-* rename (SPEC 947.5)
#
# It does NOT take the database backup for you (it prints the command and asks
# you to confirm it): migrations are mostly forward-only. It then writes
# SB_TAG=<tag> in .env (previous .env kept as .env.pre-upgrade), pulls, recreates
# the services and waits for them. Between the pull and the recreate it applies the pending
# versioned database migrations (packages/brain_core/db, idempotent) with the NEW image. The way back is printed at the end and written
# in docs/operate/upgrade.md §5 (images AND schema).
# ─────────────────────────────────────────────────────────────────────────────
set -eu
set -o pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
ENV_FILE="$ROOT/.env"
BUILT="eri-core eri-brain-api eri-rag-api eri-mcp brain-assist eri-brain-dashboard eri-brain-ingest"
YES=0; WANT=""; CHECK_NAMES=0; MIGRATE=1
for a in "$@"; do
  case "$a" in
    -y|--yes) YES=1 ;;
    --check-names) CHECK_NAMES=1 ;;
    --no-migrate) MIGRATE=0 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    -*) echo "unknown option $a" >&2; exit 2 ;;
    *) WANT="$a" ;;
  esac
done
die() { echo "STOP: $*" >&2; exit 1; }
say() { echo "    $*"; }
. "$ROOT/install/lib.sh"

# ── --check-names: read-only pre-flight of the mem0-* -> eri-* rename (SPEC 947.5) ─────────────
# Changes nothing. Exit 1 only for a blocking finding (a name taken outside the project, no dump).
if [ "$CHECK_NAMES" = 1 ]; then
  OLDSVC="mem0-api mem0-ingest mem0-mcp mem0-dashboard"            # compat:old-name
  NEWSVC="eri-brain-api eri-brain-ingest eri-brain-mcp eri-brain-dashboard"
  OLDVARS="MEM0_API_URL MEM0_API MEM0_API_CONTAINER MEM0_PG_CONTAINER SB_MEM0_MCP_PORT SB_MEM0_MCP_OAUTH_PORT MEM0_TECH_TERMS"  # compat:old-name
  BAD=0
  echo "1. Services of this project:"
  PS="$(docker compose ps --format '{{.Service}}' 2>/dev/null || true)"
  for s in $OLDSVC; do
    if printf '%s\n' "$PS" | grep -qx "$s"; then say "still on the old name: $s (the release with the compose switch renames it)"; fi
  done
  [ -n "$PS" ] || say "no running service found (or docker compose cannot read this project)."
  echo "2. Names the new services need, taken outside this project:"
  PROJECT="$(docker compose config --format json 2>/dev/null | sed -n 's/^  "name": "\(.*\)",$/\1/p' | head -1)" || PROJECT=""
  for n in $NEWSVC; do
    owner="$(docker ps -a --filter "name=^/${n}$" --format '{{.Label "com.docker.compose.project"}}' 2>/dev/null | head -1)"
    if docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qx "$n" && [ "$owner" != "$PROJECT" ]; then
      say "BLOCKING: a container named $n exists outside this project (project label: '${owner:-none}'): rename or remove it first."; BAD=1
    fi
  done
  if [ "$BAD" = 0 ]; then say "none."; fi
  echo "3. Old names in your files (they keep working through network aliases for one release, except where noted):"
  FILES="$ENV_FILE $(ls "$ROOT"/docker-compose.override.y*ml "$ROOT"/compose.override.y*ml 2>/dev/null | tr '\n' ' ' || true)"
  for f in $FILES; do
    [ -f "$f" ] || continue
    for v in $OLDVARS; do
      if grep -qE "^[[:space:]]*${v}[=:]" "$f" 2>/dev/null; then say "$f sets $v: still read as a fallback, but rename it to the ERI_/BRAIN_ name (docs/operate/configuration.md)."; fi
    done
    for s in $OLDSVC; do
      if grep -q "$s" "$f" 2>/dev/null; then say "$f mentions the hostname $s: resolves through the alias for one release, then edit it."; fi
    done
  done
  say "Not visible from here, check by hand: host crontabs and scripts that run 'docker exec mem0-*' (aliases do NOT cover container names; set ERI_BRAIN_API_CONTAINER / ERI_POSTGRES_CONTAINER), reverse-proxy upstreams that name a service, Prometheus rules (old metrics are emitted too for two releases)."  # compat:old-name
  echo "4. Room and backup:"
  free_kb="$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2{print $4}')"
  if [ -n "$free_kb" ] && [ "$free_kb" -lt 4194304 ]; then say "BLOCKING: less than 4 GiB free on the project disk (the new images are pulled next to the old ones)."; BAD=1
  else say "free disk ok (${free_kb:-?} KiB)."; fi
  if ls "$ROOT"/backup-"$(date +%Y%m%d)"*.sql.gz >/dev/null 2>&1 || find "$ROOT" -maxdepth 2 -name "*.sql.gz" -mtime -1 2>/dev/null | grep -q .; then say "a database dump from the last day exists."
  else say "BLOCKING: no database dump from today (the command is in the plan printed by this script, docs/operate/upgrade.md §4)."; BAD=1; fi
  exit "$BAD"
fi
[ -f "$ENV_FILE" ] || die ".env is missing: this is not an installed stack."
command -v docker >/dev/null 2>&1 || die "Docker is missing."

# Only the images this install runs: a memory install (docker-compose.memory.yml in COMPOSE_FILE) has no brain-assist, and
# no eri-brain-ingest until `documents` is on. `docker compose config --services` already knows (profiles, overlays).
_active="$(docker compose config --services 2>/dev/null | tr '\n' ' ' || true)"
if [ -n "$_active" ]; then
  _b=""
  for s in $BUILT; do case " $_active " in *" $s "*) _b="$_b $s" ;; esac; done
  [ -z "$_b" ] || BUILT="${_b# }"
fi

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
# MCP containers of the pre-merge compose (eri-brain-mcp...) hold eri-mcp's ports and are orphans: replace them first
PROJECT="${COMPOSE_PROJECT_NAME:-$(get_kv "$ENV_FILE" COMPOSE_PROJECT_NAME)}"; PROJECT="${PROJECT:-second_brain}"
retire_old_mcp_containers "$PROJECT"
if [ -n "$OLD_MCP_RETIRED" ] && [ -z "$(get_kv "$ENV_FILE" MCP_ENDPOINTS)" ]; then
  if [ "$OLD_CODING_MCP" = 1 ]; then set_kv "$ENV_FILE" MCP_ENDPOINTS "brain,coding"; else set_kv "$ENV_FILE" MCP_ENDPOINTS brain; fi
fi
# Only what is running: a bare `up -d` would also start services of the full stack
# that were stopped on purpose (or never started by the minimal install).
RUNNING="$(keep_known_services "$(docker compose ps --services --status running | tr '\n' ' ')")"
[ -n "$RUNNING" ] || die "no service is running: start the stack first (./install.sh)."
umask 077
rm -f "$ENV_FILE.pre-upgrade"   # cp onto an existing file keeps ITS mode, whatever the umask
cp "$ENV_FILE" "$ENV_FILE.pre-upgrade"
set_kv "$ENV_FILE" SB_TAG "$NEW"
# shellcheck disable=SC2086
docker compose pull $RUNNING || { cp "$ENV_FILE.pre-upgrade" "$ENV_FILE"; die "pull failed: .env restored (SB_TAG=$OLD)."; }
# Versioned database migrations, with the new image and BEFORE the services are recreated (the backup was confirmed above).
# Idempotent and one transaction per file: a failure leaves the running containers and the schema as they were.
if [ "$MIGRATE" = 1 ]; then
  MIG_SVC="$(svc_of eri-brain-api)"
  case " $RUNNING " in *" $MIG_SVC "*|*" postgres "*)
    echo "Applying pending database migrations (new image) ..."
    if ! docker compose run --rm --no-deps -T "$MIG_SVC" python /app/packages/brain_core/db/migrate.py; then
      cp "$ENV_FILE.pre-upgrade" "$ENV_FILE"
      die "the database migrations failed (output above): .env restored (SB_TAG=$OLD), containers untouched. Each migration runs in one transaction, so nothing is half-applied. Fix the cause and run again, or use --no-migrate to apply them by hand."
    fi ;;
  *) echo "No $MIG_SVC / postgres in this stack: database migrations skipped." ;;
  esac
fi
# shellcheck disable=SC2086
docker compose up -d $RUNNING
docker compose ps
cat <<EOT

Upgraded to SB_TAG=$NEW. Watch it: docker compose ps  /  docker compose logs -f eri-brain-api
Way back (images AND schema): docs/operate/upgrade.md §5.  Short form, only if no
migration ran or the new schema is compatible:  restore .env.pre-upgrade (SB_TAG=$OLD)
and docker compose up -d. The previous .env is in .env.pre-upgrade (it holds
every secret: delete it once the new version has settled).
EOT
