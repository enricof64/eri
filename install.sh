#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# ─────────────────────────────────────────────────────────────────────────────
# install.sh — ERI Brain on a fresh machine: core, full or custom (#377).
#
#   ./install.sh                  asks for the model endpoint, then installs
#   ./install.sh --help           every option
#
# What it does, in order (docs/install/quickstart.md tells the same story):
#   1. checks Docker, Docker Compose and the machine;
#   2. writes `.env` (from install/minimal.env.example) and `brain-assist.env`:
#      internal secrets GENERATED here, model endpoint ASKED (or read from the
#      environment), nothing secret ever printed;
#   3. gets the images: pull from the registry, or build them here when the
#      pull is refused (or with --build);
#   4. starts the minimal profile: postgres, mem0-api, eri-rag-api,
#      mem0-mcp, brain-assist, mem0-dashboard, mem0-ingest;
#   5. waits for every health check, then runs the smoke checks
#      (install/smoke.py inside the containers: model, embeddings, a memory
#      written, found and deleted);
#   6. prints what to do next.
#
# Idempotent: re-running keeps `.env` (and the database), fills only what is
# missing, re-syncs brain-assist.env from `.env`, pulls/builds again and
# re-checks. It is also how you apply a change made to `.env` by hand.
#
# Portable on purpose: macOS bash 3.2 and BSD tools (no associative arrays,
# no `sed -i`, no GNU-only flags), Linux bash 4/5.
# ─────────────────────────────────────────────────────────────────────────────
set -eu
set -o pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"
ENV_FILE="$ROOT/.env"
BA_FILE="$ROOT/brain-assist.env"
TEMPLATE="$ROOT/install/minimal.env.example"
SMOKE="$ROOT/install/smoke.py"

CORE="postgres mem0-api eri-rag-api mem0-mcp brain-assist mem0-dashboard mem0-ingest"
BUILT="mem0-api eri-rag-api mem0-mcp brain-assist mem0-dashboard mem0-ingest"

CHOICE="${ERI_PROFILE:-}"; INTERACTIVE=1; MODE=auto; RERANK=0; SEARCH=0; CALENDAR=0; CONVERT=0; LAN=0; SMOKE_ON=1; WAIT_S=420
HARDEN=auto; HARDEN_ONLY=0

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

  -y, --non-interactive   never ask: take values from the environment / .env
      --build             build the images on this machine (no registry needed)
      --pull              only pull the images, never build
      --profile NAME      what to install: core (the default: ERI Brain alone),
                          full (core + web search, calendar and tasks on a
                          bundled CalDAV server, file conversion: nothing of
                          yours behind them) or custom (asks one by one)
      --with-rerank       also start the reranker (~5 GB, amd64 only)
      --with-convert      also start file conversion (PDF and Office, ~1 GB)
      --with-search       also start SearXNG, so ERI can search the web
      --with-calendar     also start a CalDAV server (calendar + tasks, no Nextcloud needed)
      --lan               publish the ports on all interfaces (default: 127.0.0.1)
      --skip-smoke        start the services, skip the smoke checks
      --no-harden         leave REST auth in `log` (a missing token only logs a warning)
      --harden            only harden a running stack: connector key + REST auth `enforce`
                          (what a fresh install does by itself; see docs/operate/upgrade.md)
      --wait SECONDS      how long to wait for the health checks (default 420)
  -h, --help              this help

Values can come from the environment (first) or from .env (then):
  LLM_BASE_URL  LLM_API_KEY  LLM_MODEL  LLM_MODEL_DEEP  LLM_MODEL_FAST
  EMBED_MODEL  EMBED_BASE_URL  EMBED_API_KEY
  ERI_USER  ERI_NAME  ERI_EMAIL  TZ  SB_TAG  COMPOSE_PROJECT_NAME  ERI_PROFILE

Example, without questions:
  LLM_BASE_URL=https://api.example.com/v1 LLM_API_KEY=... LLM_MODEL=my-model \
    ./install.sh -y
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    -y|--non-interactive) INTERACTIVE=0 ;;
    --build) MODE=build ;;
    --pull) MODE=pull ;;
    --profile) shift; CHOICE="${1:?--profile needs core, full or custom}" ;;
    --with-rerank) RERANK=1 ;;
    --with-convert) CONVERT=1 ;;
    --with-search) SEARCH=1 ;;
    --with-calendar) CALENDAR=1 ;;
    --lan) LAN=1 ;;
    --skip-smoke) SMOKE_ON=0 ;;
    --no-harden) HARDEN=0 ;;
    --harden) HARDEN_ONLY=1 ;;
    --wait) shift; WAIT_S="${1:?--wait needs a number}" ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
if [ "$LAN" = 1 ] && [ "$HARDEN" = 0 ]; then
  echo "--lan and --no-harden do not go together: opening the ports to the network with REST auth in \`log\` lets anyone read and write your memories without a token." >&2
  exit 2
fi
case "$CHOICE" in ""|core|full|custom) ;; *) echo "Unknown --profile '$CHOICE' (core, full or custom)" >&2; exit 2 ;; esac
NO_TTY=0
if [ "$INTERACTIVE" = 1 ] && ! ( : < /dev/tty ) 2>/dev/null; then INTERACTIVE=0; NO_TTY=1; fi

# ── output ──────────────────────────────────────────────────────────────────
if [ -t 1 ]; then B=$(printf '\033[1m'); G=$(printf '\033[32m'); Y=$(printf '\033[33m'); R=$(printf '\033[31m'); N=$(printf '\033[0m')
else B=; G=; Y=; R=; N=; fi
T0=$(date +%s)
step() { echo; echo "${B}==> $*${N}  (+$(( $(date +%s) - T0 ))s)"; }
say()  { echo "    $*"; }
ok()   { echo "    ${G}ok${N}  $*"; }
warn() { echo "    ${Y}!!${N}  $*"; }
die()  { echo; echo "${R}STOP:${N} $*" >&2; exit 1; }

# .env helpers (get_kv, set_kv, has_key, gen_secret): install/lib.sh
. "$ROOT/install/lib.sh"

# ask VAR "question" DEFAULT [secret]
# Precedence: environment > .env > answer > DEFAULT. Writes the result to .env.
ask() {
  _var="$1"; _q="$2"; _def="$3"; _secret="${4:-}"
  eval "_env=\${$_var:-}"
  _cur="$(get_kv "$ENV_FILE" "$_var")"
  if [ -n "$_env" ]; then _val="$_env"
    # The shell wins, as before; say so when it differs from .env (never print the values).
    if [ -n "$_cur" ] && [ "${_env%/}" != "${_cur%/}" ]; then
      case "$_var:$_env" in
        LLM_BASE_URL:*://localhost*|LLM_BASE_URL:*://127.0.0.1*) ;;
        *) warn "$_var: the value exported in your shell wins and differs from .env (unset $_var to use the .env one)." ;;
      esac
    fi
  elif [ -n "$_cur" ]; then _val="$_cur"
  elif [ "$INTERACTIVE" = 1 ]; then
    if [ -n "$_secret" ]; then
      printf '    %s: ' "$_q" > /dev/tty
      stty -echo < /dev/tty 2>/dev/null || true
      IFS= read -r _val < /dev/tty || _val=""
      stty echo < /dev/tty 2>/dev/null || true
      echo > /dev/tty
    else
      if [ -n "$_def" ]; then printf '    %s [%s]: ' "$_q" "$_def" > /dev/tty
      else printf '    %s: ' "$_q" > /dev/tty; fi
      IFS= read -r _val < /dev/tty || _val=""
    fi
    [ -n "$_val" ] || _val="$_def"
  else _val="$_def"; fi
  set_kv "$ENV_FILE" "$_var" "$_val"
  eval "$_var=\$_val"
}

compose() { docker compose "$@"; }
port_of() { echo "${1##*:}"; }   # "127.0.0.1:8769" -> 8769

# ═════════════════════════════════════════════════════════════════════════════
step "1/6 Checking the machine"
OS="$(uname -s)"; ARCH="$(uname -m)"
say "system: $OS $ARCH"
command -v docker >/dev/null 2>&1 || die "Docker is not installed. macOS: install Docker Desktop (https://docs.docker.com/desktop/). Linux: Docker Engine + the compose plugin."
docker info >/dev/null 2>&1 || die "Docker is installed but not running (Docker Desktop: open it and wait for 'Engine running'), or this user cannot use it."
CV="$(docker compose version --short 2>/dev/null || true)"
[ -n "$CV" ] || die "'docker compose' (v2) is missing. Docker Desktop includes it; on Linux install docker-compose-plugin."
CV="${CV#v}"; CMAJ="${CV%%.*}"; CREST="${CV#*.}"; CMIN="${CREST%%.*}"
if [ "$CMAJ" -lt 2 ] 2>/dev/null || { [ "$CMAJ" -eq 2 ] && [ "$CMIN" -lt 24 ]; } 2>/dev/null; then
  die "Docker Compose $CV is too old: 2.24 or newer is needed (env_file with 'required: false')."
fi
ok "docker compose $CV"
command -v curl >/dev/null 2>&1 || die "curl is missing."
MEM="$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)"
MEM_GB=$(( MEM / 1024 / 1024 / 1024 ))
if [ "$MEM_GB" -lt 6 ]; then
  warn "Docker can use only ${MEM_GB} GB of RAM: give it at least 6 GB (Docker Desktop → Settings → Resources)."
else ok "${MEM_GB} GB of RAM for Docker"; fi
[ -f docker-compose.yml ] && [ -f "$TEMPLATE" ] || die "run ./install.sh from a clone of the repository (docker-compose.yml and install/ missing)."

# ═════════════════════════════════════════════════════════════════════════════
if [ "$HARDEN_ONLY" = 1 ]; then
  step "Hardening a running stack (connector key, REST auth)"
  [ -f "$ENV_FILE" ] || die ".env is missing: run ./install.sh first."
  say "take a database backup first (docs/deploy/backup-restore.md §4): the key and the token change what mem0-api reads."
  bash "$ROOT/install/harden.sh" key adopt || die "connector key step failed."
  compose up -d mem0-api >/dev/null || die "docker compose up mem0-api failed."
  bash "$ROOT/install/harden.sh" auth || exit 1
  exit 0
fi

# ═════════════════════════════════════════════════════════════════════════════
step "2/6 Configuration (.env, brain-assist.env)"
if [ "$NO_TTY" = 1 ]; then
  say "no terminal: non-interactive mode (values from the environment, then .env, then the defaults)."
fi
if [ -f "$ENV_FILE" ]; then
  say ".env exists: keeping every value in it, filling only what is empty."
else
  cp "$TEMPLATE" "$ENV_FILE"; chmod 600 "$ENV_FILE"
  ok "created .env from install/minimal.env.example"
fi
umask 077

FIRST_DB=1
# (grep without -q: with pipefail an early exit of grep fails the pipe)
PROJECT="${COMPOSE_PROJECT_NAME:-$(get_kv "$ENV_FILE" COMPOSE_PROJECT_NAME)}"; PROJECT="${PROJECT:-second_brain}"
if docker volume ls -q 2>/dev/null | grep -x "${PROJECT}_postgres-data" > /dev/null; then FIRST_DB=0; fi
for k in POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN ASSIST_PROXY_SECRET ASSIST_INTERNAL_TOKEN; do
  if [ -z "$(get_kv "$ENV_FILE" "$k")" ]; then
    [ "$k" = POSTGRES_PASSWORD ] && [ "$FIRST_DB" = 0 ] && \
      warn "a postgres-data volume already exists: a NEW password will not match it (see quickstart, 'Start over')."
    set_kv "$ENV_FILE" "$k" "$(gen_secret)"; ok "$k generated"
  fi
done
# A value already in .env (copied from a tutorial, a test stack) is kept as it is... unless it is an
# example or weak: the stack would run in production with it. Refuse, and say how to fix it.
check_weak_secrets "$ENV_FILE" "$FIRST_DB"

# The connector key (credentials of the connected modules, encrypted at rest).
# Only for a NEW database: an existing install adopts it with `./install.sh --harden`.
# Never regenerated: harden.sh stops if .env names a key file that is gone.
if [ "$FIRST_DB" = 1 ] || [ -n "$(get_kv "$ENV_FILE" CONNECTOR_KEY_FILE)" ]; then
  bash "$ROOT/install/harden.sh" key fresh || die "the connector key step failed (above)."
else
  warn "this database already exists and has no connector key: connector credentials stay stored in clear. Adopt encryption with ./install.sh --harden (docs/operate/upgrade.md)."
fi

say "The language model: any OpenAI-compatible endpoint (OpenAI, OpenRouter, LiteLLM, vLLM, llama.cpp, Ollama…)."
ask LLM_BASE_URL "Base URL of the endpoint (ends with /v1)" ""
LLM_BASE_URL="${LLM_BASE_URL%/}"
case "$LLM_BASE_URL" in
  http://*|https://*) ;;
  *) die "LLM_BASE_URL must start with http:// or https:// (got '${LLM_BASE_URL}'). Edit .env or pass it in the environment." ;;
esac
case "$LLM_BASE_URL" in
  *://localhost*|*://127.0.0.1*)
    NEW="$(echo "$LLM_BASE_URL" | sed -e 's#://localhost#://host.docker.internal#' -e 's#://127\.0\.0\.1#://host.docker.internal#')"
    warn "localhost inside a container is the container itself: using $NEW"
    [ "$OS" = Linux ] && warn "on Linux host.docker.internal needs Docker 20.10+ and an extra_hosts entry; a LAN IP is simpler."
    LLM_BASE_URL="$NEW" ;;
esac
set_kv "$ENV_FILE" LLM_BASE_URL "$LLM_BASE_URL"
ask LLM_API_KEY "API key (input hidden; empty if the endpoint needs none)" "" secret
ask LLM_MODEL "Chat model name, as the endpoint calls it" ""
[ -n "$LLM_MODEL" ] || die "LLM_MODEL is required (the model name your endpoint expects)."
ask LLM_MODEL_DEEP "Reasoning model (Enter = same as chat)" "$LLM_MODEL"
ask LLM_MODEL_FAST "Fast model for background tasks (Enter = same as chat)" "$LLM_MODEL"
ask EMBED_MODEL "Embedding model, 1024 dimensions (cannot be changed later)" "bge-m3"
EMBED_BASE_URL="$(get_kv "$ENV_FILE" EMBED_BASE_URL)"

DEF_USER=owner
BRAIN_DEFAULT_USER="${ERI_USER:-${BRAIN_DEFAULT_USER:-}}"
ask BRAIN_DEFAULT_USER "Your user id (short, lowercase letters/digits; appears in logs)" "$DEF_USER"
BRAIN_DEFAULT_USER="$(echo "$BRAIN_DEFAULT_USER" | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9_-')"
[ -n "$BRAIN_DEFAULT_USER" ] || die "the user id is empty after removing invalid characters."
set_kv "$ENV_FILE" BRAIN_DEFAULT_USER "$BRAIN_DEFAULT_USER"
say "user id: $BRAIN_DEFAULT_USER"
BRAIN_PRIMARY_NAME="${ERI_NAME:-${BRAIN_PRIMARY_NAME:-}}"
ask BRAIN_PRIMARY_NAME "Your name" "$BRAIN_DEFAULT_USER"
BRAIN_PRIMARY_EMAIL="${ERI_EMAIL:-${BRAIN_PRIMARY_EMAIL:-}}"
ask BRAIN_PRIMARY_EMAIL "Your e-mail (only used to recognise you in the web chat)" "${BRAIN_DEFAULT_USER}@localhost.localdomain"
set_kv "$ENV_FILE" ASSIST_LAN_EMAIL "$BRAIN_PRIMARY_EMAIL"

if [ -z "${TZ:-}" ] && [ -z "$(get_kv "$ENV_FILE" TZ)" ]; then
  TZ="$(readlink /etc/localtime 2>/dev/null | sed -n 's#.*zoneinfo/##p')"
  [ -n "$TZ" ] || TZ="$(cat /etc/timezone 2>/dev/null || true)"
fi
ask TZ "Time zone" "UTC"

if [ "$LAN" = 1 ]; then
  for k in SB_DASHBOARD_PORT SB_BRAIN_ASSIST_PORT SB_MEM0_MCP_PORT SB_CODING_MCP_PORT; do
    v="$(get_kv "$ENV_FILE" "$k")"; set_kv "$ENV_FILE" "$k" "$(port_of "${v:-8769}")"
  done
  warn "--lan: the dashboard port gives ADMIN rights to anyone on your network, and ASSIST_LAN_IDENTITY lets them chat as you (docs/deploy/reverse-proxy.md, docs/operate/hardening.md)."
  warn "--lan: Docker-published ports bypass ufw/firewalld: restrict them with the DOCKER-USER chain or a router rule."
fi
# COMPOSE_PROFILES is a comma list: the flags ADD to what .env already has
# (never overwrite a profile you set by hand).
PROFILES="$(get_kv "$ENV_FILE" COMPOSE_PROFILES)"
has_profile() { case ",$PROFILES," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
add_profile() { has_profile "$1" || PROFILES="${PROFILES:+$PROFILES,}$1"; }

# Core / Full / Custom. core = ERI Brain alone (the services above). full = core
# plus what makes the «What you get» rows work with NOTHING of yours behind
# them. It never includes `auth` (needs an identity provider) or `rerank`
# (~5 GB, amd64): ask for those with --with-rerank or in custom.
FULL_SET="search calendar convert"
# A re-run keeps what .env already says; the question is for a fresh install.
if [ -z "$CHOICE" ] && [ -z "$PROFILES" ] && [ "$RERANK$SEARCH$CALENDAR$CONVERT" = 0000 ] && [ "$INTERACTIVE" = 1 ]; then
  echo "    What do you want to install?" > /dev/tty
  echo "      1) core    ERI Brain alone: chat, memories, documents, MCP [default]" > /dev/tty
  echo "      2) full    core + web search, calendar and tasks (bundled CalDAV), file conversion" > /dev/tty
  echo "      3) custom  choose each piece" > /dev/tty
  printf '    Choice [1]: ' > /dev/tty; IFS= read -r _c < /dev/tty || _c=""
  case "$_c" in 2|full|f) CHOICE=full ;; 3|custom|c) CHOICE=custom ;; *) CHOICE=core ;; esac
fi
ask_yn() { # question default(y|n) -> 0 for yes
  printf '    %s [%s]: ' "$1" "$2" > /dev/tty; IFS= read -r _a < /dev/tty || _a=""
  case "${_a:-$2}" in y|Y|yes|s|S|si) return 0 ;; *) return 1 ;; esac
}
case "$CHOICE" in
  full) for _p in $FULL_SET; do add_profile "$_p"; done ;;
  custom)
    if [ "$INTERACTIVE" = 1 ]; then
      ask_yn "Web search (SearXNG, ~512 MB)?" n && add_profile search
      ask_yn "Calendar and tasks without Nextcloud (CalDAV server, small)?" n && add_profile calendar
      ask_yn "File conversion to PDF (~1 GB)?" n && add_profile convert
      ask_yn "Better ranking of search results (reranker, ~5 GB, amd64 only)?" n && add_profile rerank
    else say "--profile custom needs a terminal: use --with-search, --with-calendar, --with-convert, --with-rerank."; fi ;;
  core|"") : ;;
esac
[ "$CONVERT" = 1 ] && add_profile convert
[ "$RERANK" = 1 ] && add_profile rerank
[ "$SEARCH" = 1 ] && add_profile search
[ "$CALENDAR" = 1 ] && add_profile calendar
[ -z "$PROFILES" ] || set_kv "$ENV_FILE" COMPOSE_PROFILES "$PROFILES"
RERANK=0; has_profile rerank && RERANK=1
SEARCH=0; has_profile search && SEARCH=1
CALENDAR=0; has_profile calendar && CALENDAR=1
CONVERT=0; has_profile convert && CONVERT=1
if [ "$CONVERT" = 1 ] && [ -z "$(get_kv "$ENV_FILE" CONVERT_URL)" ]; then
  set_kv "$ENV_FILE" CONVERT_URL "http://gotenberg:3000"
fi
if [ -n "$PROFILES" ]; then say "installing: core + $PROFILES"; else say "installing: core"; fi
if [ "$RERANK" = 1 ]; then set_kv "$ENV_FILE" RERANK_URL "http://reranker:7997"; fi
if [ "$SEARCH" = 1 ] && [ -z "$(get_kv "$ENV_FILE" SEARXNG_SECRET)" ]; then
  set_kv "$ENV_FILE" SEARXNG_SECRET "$(gen_secret)"
fi

# Image tag. An EMPTY SB_TAG (the template's) is pinned to an immutable tag matching this checkout
# (install/lib.sh resolve_tag): `latest` moves under you and upgrades are
# mostly forward-only migrations. A tag you set (environment or .env) is kept;
# an existing .env that says `latest` is left alone (bash install/upgrade.sh pins it).
PREFIX="${SB_IMAGE_PREFIX:-$(get_kv "$ENV_FILE" SB_IMAGE_PREFIX)}"; PREFIX="${PREFIX:-ghcr.io/enricof64/eri}"
SB_TAG="${SB_TAG:-$(get_kv "$ENV_FILE" SB_TAG)}"
if [ -z "$SB_TAG" ]; then
  resolve_tag "$PREFIX" "$MODE" "$BUILT"; SB_TAG="$RESOLVE_TAG"
  if [ "$SB_TAG" = latest ]; then
    warn "SB_TAG=latest: $RESOLVE_WHY. \`latest\` moves: pin a release or sha- tag before you keep this install (docs/operate/upgrade.md)."
  else ok "images pinned to SB_TAG=$SB_TAG (this checkout)"; fi
elif [ "$SB_TAG" = latest ]; then
  warn "SB_TAG=latest in .env: it moves under you. Pin it with: bash install/upgrade.sh"
fi
case "$ARCH" in
  arm64|aarch64)
    if [ "$SB_TAG" = latest ] && [ "$MODE" != build ]; then
      if docker manifest inspect "$PREFIX/mem0-api:multiarch" >/dev/null 2>&1; then
        SB_TAG=multiarch; ok "arm64: using the multi-arch images (SB_TAG=multiarch)"
      else
        say "arm64: no multi-arch images published yet: trying the amd64 ones (emulated, slower); if the pull is refused they are built here, natively (--build skips the pull)."
      fi
    fi ;;
esac
set_kv "$ENV_FILE" SB_TAG "$SB_TAG"

# brain-assist reads its own env file. The keys below are DERIVED from .env and
# rewritten on every run; any other line you add to brain-assist.env is kept.
[ -f "$BA_FILE" ] || { printf '# brain-assist settings. Keys marked in install.sh are rewritten from .env on every run.\n' > "$BA_FILE"; chmod 600 "$BA_FILE"; }
LLM_API_KEY="$(get_kv "$ENV_FILE" LLM_API_KEY)"
set_kv "$BA_FILE" LITELLM_BASE "$LLM_BASE_URL"
set_kv "$BA_FILE" LITELLM_KEY "$LLM_API_KEY"
set_kv "$BA_FILE" INTERNAL_TOKEN "$(get_kv "$ENV_FILE" ASSIST_INTERNAL_TOKEN)"
set_kv "$BA_FILE" ASSIST_MODEL "$LLM_MODEL"
set_kv "$BA_FILE" ASSIST_MODEL_DEEP "$LLM_MODEL_DEEP"
if [ "$LLM_MODEL_DEEP" = "$LLM_MODEL" ]; then set_kv "$BA_FILE" ASSIST_MODELS_ALLOWED "$LLM_MODEL"
else set_kv "$BA_FILE" ASSIST_MODELS_ALLOWED "$LLM_MODEL,$LLM_MODEL_DEEP"; fi
# The aliases of the reference deployment (eri-nothink, eri-high…) mapped to
# your models: every role that has its own variable gets one of the three.
for k in CALLS_MODEL MEMORY_END_SESSION_MODEL CODE_MODEL; do set_kv "$BA_FILE" "$k" "$LLM_MODEL_FAST"; done
set_kv "$BA_FILE" BG_MODEL "$LLM_MODEL_DEEP"
set_kv "$BA_FILE" ASSIST_TZ "$TZ"
# Web search and research need services the minimal profile does not run:
# empty = off (your own SearXNG / Firecrawl can go here later).
has_key "$BA_FILE" SEARXNG_URL || set_kv "$BA_FILE" SEARXNG_URL ""
# The `search` profile ships one: point ERI at it (an URL of your own that was
# already there is kept).
if [ "$SEARCH" = 1 ] && [ -z "$(get_kv "$BA_FILE" SEARXNG_URL)" ]; then
  set_kv "$BA_FILE" SEARXNG_URL "http://searxng:8080"
fi
has_key "$BA_FILE" FIRECRAWL_URL || set_kv "$BA_FILE" FIRECRAWL_URL ""
ok ".env and brain-assist.env ready (mode 600, not printed)"
say "chat=$LLM_MODEL deep=$LLM_MODEL_DEEP fast=$LLM_MODEL_FAST embeddings=$EMBED_MODEL"
say "endpoint=$LLM_BASE_URL${EMBED_BASE_URL:+ embeddings endpoint=$EMBED_BASE_URL}"

SERVICES="$CORE"
[ "$RERANK" = 1 ] && SERVICES="$SERVICES reranker"
[ "$SEARCH" = 1 ] && SERVICES="$SERVICES searxng"
[ "$CALENDAR" = 1 ] && SERVICES="$SERVICES radicale caldav"
[ "$CONVERT" = 1 ] && SERVICES="$SERVICES gotenberg"
compose config -q || die "docker compose rejects the configuration (see the message above)."

# ═════════════════════════════════════════════════════════════════════════════
step "3/6 Images (tag $SB_TAG)"
# 0 when every image of $BUILT already exists on this machine (built before)
# Every image is published under its compose service name.
have_local_images() {
  for s in $BUILT; do docker image inspect "$PREFIX/$s:$SB_TAG" >/dev/null 2>&1 || return 1; done
}
build_images() {
  if have_local_images; then
    say "rebuilding $BUILT from the local cache (a few seconds when nothing changed)…"
  else
    say "building $BUILT here (first time: 5-15 minutes)…"
  fi
  compose build $BUILT || die "the build failed (see above)."
  THIRD="postgres"
  [ "$RERANK" = 1 ] && THIRD="$THIRD reranker"
  [ "$SEARCH" = 1 ] && THIRD="$THIRD searxng"
  [ "$CALENDAR" = 1 ] && THIRD="$THIRD radicale caldav"
  [ "$CONVERT" = 1 ] && THIRD="$THIRD gotenberg"
  compose pull $THIRD || die "cannot pull $THIRD from Docker Hub (network?)."
}
case "$MODE" in
  build) build_images ;;
  *)
    if compose pull $SERVICES; then ok "images pulled"
    elif [ "$MODE" = pull ]; then
      die "the pull failed. If the images are private: docker login ghcr.io (a token with read:packages), or run with --build."
    elif have_local_images; then
      say "the registry did not give the images (not public yet, or offline): using the ones built on this machine."
      build_images
    else
      warn "the pull failed (images not public yet, or no network to the registry): building locally instead."
      build_images
    fi ;;
esac

# ═════════════════════════════════════════════════════════════════════════════
step "4/6 Starting: $SERVICES"
# A first start can trip over itself (a dependency still creating its tables
# when the next one checks it): `restart: unless-stopped` heals that, so retry
# `up` a few times before calling it broken.
UP_FAILED=1
for attempt in 1 2 3; do
  if compose up -d $SERVICES; then UP_FAILED=0; break; fi
  [ "$attempt" = 3 ] || { warn "docker compose up failed (attempt $attempt/3): retrying in 20 s…"; sleep 20; }
done
[ "$UP_FAILED" = 0 ] || warn "docker compose up still fails: checking each service…"

# ═════════════════════════════════════════════════════════════════════════════
step "5/6 Waiting for the health checks (up to ${WAIT_S}s; the first start is the slowest)"
deadline=$(( $(date +%s) + WAIT_S ))
while :; do
  pending=""; broken=""
  for s in $SERVICES; do
    [ "$s" = reranker ] && continue   # no health check: it downloads ~2 GB first
    cid="$(compose ps -q "$s" 2>/dev/null | head -1)"
    if [ -z "$cid" ]; then broken="$broken $s"; continue; fi
    st="$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null || echo "gone none")"
    case "$st" in
      "running healthy"|"running none") ;;
      "running starting") pending="$pending $s" ;;
      "running unhealthy") pending="$pending $s(unhealthy)" ;;
      restarting*|exited*|dead*|gone*) broken="$broken $s" ;;
      *) pending="$pending $s" ;;
    esac
  done
  if [ -z "$pending" ] && [ -z "$broken" ]; then ok "all services healthy"; break; fi
  if [ -n "$broken" ] || [ "$(date +%s)" -ge "$deadline" ]; then
    for s in $broken $pending; do
      s="${s%(unhealthy)}"
      echo; warn "last log lines of $s:"; compose logs --no-color --tail 25 "$s" 2>&1 | sed 's/^/      /'
    done
    die "not healthy:${broken}${pending}. Logs above; full logs: docker compose logs <service>."
  fi
  say "waiting for:$pending"
  sleep 10
done

# ── calendar profile: one account per person, linked as their `caldav` connection ──
# For every active person who has neither a CalDAV nor a Nextcloud connection:
# a random password goes (bcrypt-hashed) into the server's users file and,
# sealed, into the registry; the calendar `Personal` (events and tasks) is
# created. Passwords travel on stdin only: never in a command line, never printed.
CAL_PY="$ROOT/install/calendar_provision.py"
provision_calendar() {
  [ -f "$CAL_PY" ] || { warn "install/calendar_provision.py is missing: calendar accounts not created."; return 1; }
  people="$(compose exec -T mem0-api python -c "$(cat "$CAL_PY")" pending)" || return 1
  n=0
  for u in $people; do
    case "$u" in *[!a-z0-9_-]*|"") warn "calendar: skipping the id '$u' (only a-z, 0-9, - and _ are allowed)"; continue ;; esac
    pw="$(gen_secret)"
    if printf '%s\n' "$pw" | compose exec -T radicale htpasswd -B -i /var/lib/radicale/users "$u" >/dev/null 2>&1 \
       && printf '%s' "$pw" | compose exec -T mem0-api python -c "$(cat "$CAL_PY")" link "$u" >/dev/null; then
      ok "calendar: account created for $u (password sealed in Settings → Connected modules, not shown)"
      n=$((n + 1))
    else
      warn "calendar: could not create the account for $u (docker compose logs radicale caldav)"
    fi
    pw=""
  done
  [ "$n" -gt 0 ] || say "calendar: every person already has a calendar."
}

FAIL=0
if [ "$CALENDAR" = 1 ]; then
  step "5b/6 Calendar accounts (CalDAV server of this stack)"
  provision_calendar || { warn "calendar accounts are not ready; re-run ./install.sh once the services are healthy."; FAIL=1; }
fi
if [ "$SMOKE_ON" = 1 ]; then
  step "6/6 Smoke checks"
  DASH="$(port_of "$(get_kv "$ENV_FILE" SB_DASHBOARD_PORT)")"; DASH="${DASH:-8769}"
  # From this machine, as your browser will. ERI_SMOKE_DASHBOARD=container
  # checks from inside the container instead (CI, where Docker runs elsewhere).
  for p in / /js/app.js /locales/en.json; do
    if [ "${ERI_SMOKE_DASHBOARD:-host}" = container ]; then
      if compose exec -T mem0-dashboard wget -q -O /dev/null "http://127.0.0.1:8769$p"; then ok "dashboard $p (inside the container)"
      else warn "dashboard $p does not answer inside the container"; FAIL=1; fi
    elif curl -fsS -o /dev/null "http://127.0.0.1:$DASH$p"; then ok "dashboard $p"
    else warn "dashboard $p does not answer on http://127.0.0.1:$DASH (port published? see SB_DASHBOARD_PORT)"; FAIL=1; fi
  done
  run_check() { # service check
    out="$(compose exec -T "$1" python - "$2" < "$SMOKE" 2>&1 | tail -1)" || true
    case "$out" in ok*) ok "${out#ok }" ;; *) warn "$out"; FAIL=1 ;; esac
  }
  run_check brain-assist deep
  run_check brain-assist chat
  run_check mem0-api embed
  run_check mem0-api memory
  if [ "$CALENDAR" = 1 ]; then
    user="$(get_kv "$ENV_FILE" BRAIN_DEFAULT_USER)"
    for c in "mem0-api events" "brain-assist tasks"; do
      out="$(compose exec -T ${c% *} python - ${c#* } "$user" < "$ROOT/install/calendar_check.py" 2>&1 | tail -1)" || true
      case "$out" in ok*) ok "${out#ok }" ;; *) warn "$out"; FAIL=1 ;; esac
    done
  fi
else
  step "6/6 Smoke checks skipped (--skip-smoke)"
fi

# ═════════════════════════════════════════════════════════════════════════════
# REST auth, phase 2 (phase 1 = the stack you just started, in `log`): only for a
# NEW database, unless you asked (--harden does it alone). Skipped when a check
# above failed: hardening a stack that does not work would only hide why.
HARD_STATE=""
if [ "$HARDEN" = auto ]; then
  if [ "$FIRST_DB" = 1 ]; then HARDEN=1; else HARDEN=0; HARD_STATE="existing database: left as it is"; fi
fi
if [ "$HARDEN" = 1 ] && [ "$FAIL" = 0 ] && [ "$(get_kv "$ENV_FILE" REST_AUTH_MODE)" != enforce ]; then
  step "7/7 Hardening REST auth (log → enforce, with probes and automatic rollback)"
  if bash "$ROOT/install/harden.sh" auth; then HARD_STATE=enforce
  else HARD_STATE="FAILED, rolled back to log"; FAIL=1; fi
elif [ "$(get_kv "$ENV_FILE" REST_AUTH_MODE)" = enforce ]; then HARD_STATE=enforce
elif [ "$HARDEN" = 0 ] && [ -z "$HARD_STATE" ]; then HARD_STATE="skipped (--no-harden)"
elif [ -z "$HARD_STATE" ]; then HARD_STATE="not run (a check above failed)"; fi
if [ "$HARD_STATE" != enforce ]; then
  echo
  warn "REST auth is in LOG mode ($HARD_STATE): a request without a valid token is only logged, not refused."
  warn "Do not expose this stack beyond this machine until: ./install.sh --harden"
  if [ "$LAN" = 1 ]; then
    warn "--lan is on and REST auth is not enforced: this stack is open to your network WITHOUT token checks. Run ./install.sh --harden now, or re-run without --lan."
    FAIL=1
  fi
fi

# What this .env publishes beyond the machine (non-fatal: it only tells). Needs python3.
if command -v python3 >/dev/null 2>&1 && [ -f "$ROOT/install/check_exposure.py" ]; then
  step "Exposure check (what is reachable from the network)"
  python3 "$ROOT/install/check_exposure.py" --env "$ENV_FILE" | sed 's/^/    /' || true
fi

# ═════════════════════════════════════════════════════════════════════════════
DASH="$(port_of "$(get_kv "$ENV_FILE" SB_DASHBOARD_PORT)")"; DASH="${DASH:-8769}"
echo
if [ "$FAIL" = 0 ]; then echo "${G}${B}ERI is running${N}  ($(( $(date +%s) - T0 )) s)"
else echo "${Y}${B}ERI is running, but some checks failed${N} (see the !! lines above; quickstart → Troubleshooting)"; fi
cat <<EOF

  Open           http://localhost:$DASH        (dashboard and Chat tab)
  Status         docker compose ps
  Logs           docker compose logs -f brain-assist
  Stop / start   docker compose stop   |   ./install.sh  (re-checks everything)
  Settings       .env and brain-assist.env (secrets: never share them)
  REST auth      ${HARD_STATE:-log}      Images  SB_TAG=$(get_kv "$ENV_FILE" SB_TAG)
  Connector key  $([ -s "${CONNECTOR_SECRETS_DIR:-$ROOT/secrets/connectors}/connector.key" ] && echo "secrets/connectors/connector.key  <- BACK IT UP (lost = stored credentials lost)" || echo "none (credentials stored in clear): ./install.sh --harden")
  Guide          docs/install/quickstart.md

  Next steps: ask something in the Chat tab, save a memory, add a task.
  Connect your services (calendar, files…) from Settings in the dashboard.
EOF
exit "$FAIL"
