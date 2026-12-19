#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ─────────────────────────────────────────────────────────────────────────────
# install.sh — ERI Brain on a fresh machine: essential, full or custom (#377).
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
#   4. starts the minimal profile: postgres, eri-brain-api, eri-rag-api,
#      eri-mcp, brain-assist, eri-brain-dashboard, eri-brain-ingest
#      (`--profile memory`: the same without brain-assist, and without
#      eri-brain-ingest unless --with-documents: docs/install/memory-profile.md);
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

CORE="postgres eri-brain-api eri-rag-api eri-mcp brain-assist eri-brain-dashboard eri-brain-ingest"
BUILT="eri-brain-api eri-rag-api eri-mcp brain-assist eri-brain-dashboard eri-brain-ingest"

CHOICE="${ERI_PROFILE:-}"; INTERACTIVE=1; MODE=auto; RERANK=0; SEARCH=0; CALENDAR=0; CONVERT=0; LAN=0; SMOKE_ON=1; WAIT_S=420
ADD_NAME=; ADD_URL=; ADD_TOKEN_FILE=
MEMORY=0; WITH_CODING_MCP=0; WITH_DOCUMENTS=0; TOPOLOGY_ARG=""; SEPARATE_MCP=0
HARDEN=auto; HARDEN_ONLY=0; DISCOVER=0; DISCOVER_ROOT=; APPLY_CHANGES=
DRY_RUN=0; DEMO=0; DEMO_RESET=0; DEMO_FORCE=0; DEMO_ASK=""; DEMO_Q=""
MODELS=0; WITH_EMB=0; EMBED_ONLY=0; VOICE=0; MODELS_TIER_ARG=""; MODELS_NO_GPU=0; MODELS_ADD=""; MODELS_ACCEPT_ARG=""

usage() {
  cat <<'EOF'
Usage: ./install.sh [options]

  -y, --non-interactive   never ask: take values from the environment / .env
      --build             build the images on this machine (no registry needed)
      --pull              only pull the images, never build
      --profile NAME      what to install: essential (the default; `core` is accepted as an old name: ERI Brain alone),
                          full (essential + web search, calendar and tasks on a
                          bundled CalDAV server, file conversion: nothing of
                          yours behind them), custom (asks one by one) or
                          memory (the memory layer without the assistant:
                          memories, document search, dashboard and the MCP
                          endpoint for your AI clients; docs/install/memory-profile.md)
      --with-coding-mcp   also serve the Coding MCP (code graph, coding sessions) from the eri-mcp container
      --topology T        core (the API, document search, dashboard and MCP in ONE container, `eri-core`: a memory install is then
                          2 containers) or split (one container each, what every install made before this option has). A NEW memory
                          install defaults to core, every other install stays as it is: docs/operate/modular-core.md
      --separate-mcp      with the core topology: the MCP in a container of its own (same image, ERI_ROLES=mcp), for an MCP you
                          publish to the internet
      --with-documents    with --profile memory: also start the ingest container (connectors, folder of notes)
      --with-rerank       also start the reranker (~5 GB, amd64 only)
      --with-convert      also start file conversion (PDF and Office, ~1 GB)
      --with-search       also start SearXNG, so ERI can search the web
      --with-calendar     also start a CalDAV server (calendar + tasks, no Nextcloud needed)
      --with-models       also run the language and embedding models on this machine
                          (llama.cpp + llama-swap, no external endpoint needed; the
                          hardware is detected and a tier of open-weight models is
                          downloaded at first start: docs/install/models.md)
      --with-embeddings   only the embedding model on this machine (bge-m3, ~1 GB download, ~1.5 GB
                          RAM, CPU): for an endpoint that serves chat but not bge-m3
                          (docs/install/embeddings.md). Not with --with-models (which has it)
      --models-tier T     force the tier: tiny, cpu, cpu-moe, 8gb, 16gb, 24gb or 32gb (default: detected)
      --models-no-gpu     run the bundled models on the CPU even if a GPU is found
      --models-add ID     add a model of the curated catalog (models/catalog.json) to an
                          install made with --with-models, download it and reload
      --accept-licence ID the licence of catalog model ID is accepted (only needed for
                          entries that are not plain Apache-2.0/MIT; repeatable)
      --with-voice        also run speech-to-text (faster-whisper, CPU); no TTS is bundled
      --lan               publish the ports on all interfaces (default: 127.0.0.1)
      --skip-smoke        start the services, skip the smoke checks
      --no-harden         leave REST auth in `log` (a missing token only logs a warning)
      --harden            only harden a running stack: connector key + REST auth `enforce`
                          (what a fresh install does by itself; see docs/operate/upgrade.md)
      --discover [--root P]  write a sanitised description of this host (container names, known
                          services, folder names under ONE root) for the Settings setup chat, then stop
      --apply-changes F   apply the host changes you approved in the setup chat (a change-set file): shows the
                          exact diff, asks a second yes, writes only docker-compose.override.yml and the
                          COMPOSE_PROFILES line, then stops
      --demo              also load a small SYNTHETIC household (Alice, Bob, a shared family
                          scope, 10 invented documents) to try ERI in a minute; refuses an
                          install that already holds data (docs/install/quickstart.md#demo-mode)
      --force-demo        with --demo: add it anyway; still touches only the demo accounts
      --demo-reset        only remove what --demo created (demo-* accounts), then stop
      --demo-ask WHO Q    search as alice or bob (their scope + the family) and show the sources, then stop
      --add NAME          register an add-on (finance, health, chef...) with --addon-url URL [--addon-token-file FILE]
                          (writes .env and brain-assist.env, starts nothing; docs/design SPEC «Add-on manifest»)
      --wait SECONDS      how long to wait for the health checks (default 420)
      --dry-run, --check  validate the options, print what would be done (profile, topology, project, ports, compose files,
                          images, what is written to .env) and exit 0: nothing is written, pulled or started
  -h, --help              this help

Values can come from the environment (first) or from .env (then):
  LLM_BASE_URL  LLM_API_KEY  LLM_MODEL  LLM_MODEL_DEEP  LLM_MODEL_FAST
  EMBED_MODEL  EMBED_BASE_URL  EMBED_API_KEY  EMBED_DIMENSIONS_MODE (auto|api|truncate|off)
  ERI_USER  ERI_NAME  ERI_EMAIL  TZ  SB_TAG  COMPOSE_PROJECT_NAME  ERI_PROFILE
  SB_RESTART_POLICY (restart policy of every service, default unless-stopped; no, on-failure, always)
  ERI_HARDEN_WAIT (seconds the hardening step waits for the stack, default 300)  ERI_SMOKE_DASHBOARD=container (smoke-check the dashboard from inside the network)
  ERI_ALLOW_WEAK_SECRETS=1 (weak generated/entered secrets become a warning; throw-away stacks only)
  SB_POSTGRES_MEM_LIMIT  SB_ASSIST_MEM_LIMIT  SB_INGEST_MEM_LIMIT  ERI_CORE_MEM_LIMIT  (memory limits, docs/operate/env/)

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
    --profile) shift; CHOICE="${1:?--profile needs essential, full, custom or memory}" ;;
    --with-coding-mcp) WITH_CODING_MCP=1 ;;
    --with-documents) WITH_DOCUMENTS=1 ;;
    --topology) shift; TOPOLOGY_ARG="${1:?--topology needs core or split}" ;;
    --separate-mcp) SEPARATE_MCP=1 ;;
    --with-rerank) RERANK=1 ;;
    --with-convert) CONVERT=1 ;;
    --with-search) SEARCH=1 ;;
    --with-calendar) CALENDAR=1 ;;
    --with-models) MODELS=1 ;;
    --with-embeddings) WITH_EMB=1 ;;
    --with-voice) VOICE=1 ;;
    --models-tier) shift; MODELS_TIER_ARG="${1:?--models-tier needs tiny, cpu, cpu-moe, 8gb, 16gb, 24gb or 32gb}" ;;
    --models-no-gpu) MODELS_NO_GPU=1 ;;
    --models-add) shift; MODELS_ADD="${1:?--models-add needs a catalog id}"; MODELS=1 ;;
    --accept-licence|--accept-license) shift; MODELS_ACCEPT_ARG="${MODELS_ACCEPT_ARG:+$MODELS_ACCEPT_ARG,}${1:?--accept-licence needs a catalog id}" ;;
    --lan) LAN=1 ;;
    --skip-smoke) SMOKE_ON=0 ;;
    --no-harden) HARDEN=0 ;;
    --harden) HARDEN_ONLY=1 ;;
    --discover) DISCOVER=1 ;;
    --apply-changes) shift; APPLY_CHANGES="${1:?--apply-changes needs the change-set file}" ;;
    --root) shift; DISCOVER_ROOT="${1:?--root needs a folder}" ;;
    --demo) DEMO=1 ;;
    --force-demo) DEMO_FORCE=1 ;;
    --demo-reset) DEMO_RESET=1 ;;
    --demo-ask) shift; DEMO_ASK="${1:?--demo-ask needs alice or bob, then the question}"; shift; DEMO_Q="${1:?--demo-ask needs the question}" ;;
    --add) shift; ADD_NAME="${1:?--add needs the add-on name}" ;;
    --addon-url) shift; ADD_URL="${1:?--addon-url needs an address}" ;;
    --addon-token-file) shift; ADD_TOKEN_FILE="${1:?--addon-token-file needs a file}" ;;
    --wait) shift; WAIT_S="${1:?--wait needs a number}" ;;
    --dry-run|--check) DRY_RUN=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
if [ -n "$ADD_NAME" ]; then
  [ -f "$ROOT/install/add-addon.sh" ] || { echo "run ./install.sh --add from a clone of the repository." >&2; exit 1; }
  ADD_NAME="$ADD_NAME" ADD_URL="$ADD_URL" ADD_TOKEN_FILE="$ADD_TOKEN_FILE" ROOT="$ROOT" exec sh "$ROOT/install/add-addon.sh"
fi
if [ -n "$APPLY_CHANGES" ]; then
  command -v python3 >/dev/null 2>&1 || { echo "--apply-changes needs python3." >&2; exit 1; }
  [ -f "$ROOT/install/apply_changes.py" ] || { echo "run ./install.sh --apply-changes from a clone of the repository." >&2; exit 1; }
  exec python3 "$ROOT/install/apply_changes.py" "$APPLY_CHANGES"
fi
if [ "$DISCOVER" = 1 ]; then
  [ -f "$ROOT/install/discover.py" ] || { echo "run ./install.sh --discover from a clone of the repository." >&2; exit 1; }
  # A one-shot, read-only look at this host (docs/design/2026-11-17-conversational-setup.md §19.1): nothing is installed.
  command -v python3 >/dev/null 2>&1 || { echo "--discover needs python3." >&2; exit 1; }
  exec python3 "$ROOT/install/discover.py" ${DISCOVER_ROOT:+--root "$DISCOVER_ROOT"}
fi
# --wait feeds shell arithmetic: a word there used to abort in step 5, after everything was started.
case "$WAIT_S" in ''|*[!0-9]*) echo "--wait needs a whole number of seconds (got '$WAIT_S')" >&2; exit 2 ;; esac
if [ "$LAN" = 1 ] && [ "$HARDEN" = 0 ]; then
  echo "--lan and --no-harden do not go together: opening the ports to the network with REST auth in \`log\` lets anyone read and write your memories without a token." >&2
  exit 2
fi
case "$TOPOLOGY_ARG" in ""|core|split) ;; *) echo "Unknown --topology '$TOPOLOGY_ARG' (core or split)" >&2; exit 2 ;; esac
case "${SB_RESTART_POLICY:-}" in ""|no|always|unless-stopped|on-failure|on-failure:[0-9]*) ;; *) echo "Unknown SB_RESTART_POLICY '$SB_RESTART_POLICY' (no, always, unless-stopped or on-failure)" >&2; exit 2 ;; esac
case "$MODELS_TIER_ARG" in ""|tiny|cpu|cpu-moe|8gb|16gb|24gb|32gb) ;; *) echo "Unknown --models-tier '$MODELS_TIER_ARG' (tiny, cpu, cpu-moe, 8gb, 16gb, 24gb or 32gb)" >&2; exit 2 ;; esac
[ "$CHOICE" = core ] && CHOICE=essential   # `core` is the former name of `essential`, still accepted
case "$CHOICE" in ""|essential|full|custom|memory) ;; *) echo "Unknown --profile '$CHOICE' (essential, full, custom or memory)" >&2; exit 2 ;; esac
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
. "$ROOT/install/models.sh"
. "$ROOT/install/demo.sh"

# The profile is remembered: re-running ./install.sh (how a change is applied) must not turn a memory install into an
# essential one and start brain-assist. An explicit --profile of another kind switches it (below, in step 2).
PERSISTED_PROFILE="$(get_kv "$ENV_FILE" ERI_PROFILE)"
[ -n "$CHOICE" ] || CHOICE="$PERSISTED_PROFILE"
[ "$CHOICE" = core ] && CHOICE=essential
case "$CHOICE" in ""|essential|full|custom|memory) ;; *) die "ERI_PROFILE='$CHOICE' in .env is not one of essential, full, custom, memory." ;; esac
[ "$CHOICE" = memory ] && MEMORY=1
if [ "$MEMORY" = 1 ]; then
  TEMPLATE="$ROOT/install/memory.env.example"
  CORE="postgres eri-brain-api eri-rag-api eri-mcp eri-brain-dashboard"
  BUILT="eri-brain-api eri-rag-api eri-mcp eri-brain-dashboard"
  [ "$SEARCH$CALENDAR$CONVERT" = 000 ] || die "--with-search, --with-calendar and --with-convert belong to the assistant, which a memory install does not run. Use --profile essential or full."
fi

FIRST_DB=1
# (grep without -q: with pipefail an early exit of grep fails the pipe)
PROJECT="${COMPOSE_PROJECT_NAME:-$(get_kv "$ENV_FILE" COMPOSE_PROJECT_NAME)}"; PROJECT="${PROJECT:-second_brain}"
if docker volume ls -q 2>/dev/null | grep -x "${PROJECT}_postgres-data" > /dev/null; then FIRST_DB=0; fi

# The topology (docs/operate/modular-core.md): core = ONE container (eri-core) runs the API, the search, the dashboard and the MCP
# as roles of one image; split = one container each (every install made before this option). Decided ONCE: an explicit
# --topology wins, then what .env remembers, then the default, which is core for a NEW memory or essential install (the two
# profiles tested on core; full and custom stay split). An existing install is never moved without being asked: its volumes
# would need a new owner (see the note printed when it is).
PERSISTED_TOPOLOGY="$(get_kv "$ENV_FILE" ERI_TOPOLOGY)"
TOPOLOGY="${TOPOLOGY_ARG:-$PERSISTED_TOPOLOGY}"
if [ -z "$TOPOLOGY" ]; then
  if [ "$FIRST_DB" = 1 ] && [ "$MODELS" = 0 ] && [ -f "$ROOT/docker-compose.core.yml" ] \
     && { [ "$MEMORY" = 1 ] || [ -z "$CHOICE" ] || [ "$CHOICE" = essential ]; }; then TOPOLOGY=core; else TOPOLOGY=split; fi
fi
if [ "$TOPOLOGY" = core ]; then
  [ -f "$ROOT/docker-compose.core.yml" ] || die "docker-compose.core.yml is missing: run ./install.sh from a clone of the repository."
  [ "$MODELS" = 0 ] || die "--with-models does not combine with the core topology yet (the bundled models would not be waited for): use --topology split."
  [ "$SEPARATE_MCP" = 0 ] || [ -f "$ROOT/docker-compose.core-mcp.yml" ] || die "docker-compose.core-mcp.yml is missing."
elif [ "$SEPARATE_MCP" = 1 ]; then die "--separate-mcp is for the core topology (--topology core); the split topology already has the MCP in its own container."; fi
if [ "$TOPOLOGY" = core ]; then
  if [ "$MEMORY" = 1 ]; then CORE="postgres eri-core"; BUILT="eri-core"
  else CORE="postgres eri-core brain-assist eri-brain-ingest"; BUILT="eri-core brain-assist eri-brain-ingest"; fi
  [ "$SEPARATE_MCP" = 0 ] || CORE="$CORE eri-core-mcp"
fi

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
      # Ctrl-C while the key is typed must not leave the terminal with echo off.
      trap 'stty echo < /dev/tty 2>/dev/null || true; exit 130' INT TERM
      stty -echo < /dev/tty 2>/dev/null || true
      IFS= read -r _val < /dev/tty || _val=""
      stty echo < /dev/tty 2>/dev/null || true
      trap - INT TERM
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
# GB of RAM a new stack can really use: what Docker is given, capped by what the host has free
# (Linux: MemAvailable). 0 when unknown.
free_ram_gb() {
  _d="$MEM_GB"
  if [ -r /proc/meminfo ]; then
    _a="$(awk '/^MemAvailable:/{print int($2/1024/1024)}' /proc/meminfo 2>/dev/null || true)"
    [ -n "$_a" ] && [ "$_a" -lt "$_d" ] && _d="$_a"
  fi
  echo "${_d:-0}"
}
eff_kv() { eval "_ev=\${$1:-}"; [ -n "$_ev" ] || _ev="$(get_kv "$ENV_FILE" "$1")"; printf '%s' "$_ev"; }   # the value Compose will use: shell, then .env
port_of() { echo "${1##*:}"; }   # "127.0.0.1:8769" -> 8769

# ═════════════════════════════════════════════════════════════════════════════
# --dry-run / --check: say what would happen, change nothing (no file written, no image pulled, no container started).
# The options were validated above; the profile, topology, project and ports are the ones the real run would use.
if [ "$DRY_RUN" = 1 ]; then
  _eff() { # VAR DEFAULT -> environment, then .env, then the default
    eval "_e=\${$1:-}"; [ -n "$_e" ] || _e="$(get_kv "$ENV_FILE" "$1")"; echo "${_e:-$2}"
  }
  _base="${CHOICE:-essential}"
  _cf="$(get_kv "$ENV_FILE" COMPOSE_FILE)"; _cf="${_cf:-${COMPOSE_FILE:-docker-compose.yml}}"
  if [ "$MEMORY" = 1 ]; then case ":$_cf:" in *":docker-compose.memory.yml:"*) ;; *) _cf="$_cf:docker-compose.memory.yml" ;; esac; fi
  if [ "$TOPOLOGY" = core ]; then
    case ":$_cf:" in *":docker-compose.core.yml:"*) ;; *) _cf="$_cf:docker-compose.core.yml" ;; esac
    if [ "$SEPARATE_MCP" = 1 ]; then case ":$_cf:" in *":docker-compose.core-mcp.yml:"*) ;; *) _cf="$_cf:docker-compose.core-mcp.yml" ;; esac; fi
  fi
  if [ -f "$ROOT/docker-compose.override.yml" ]; then case ":$_cf:" in *":docker-compose.override.yml:"*) ;; *) _cf="$_cf:docker-compose.override.yml" ;; esac; fi
  _prefix="$(_eff SB_IMAGE_PREFIX ghcr.io/enricof64/eri)"; _tag="$(_eff SB_TAG "")"
  [ -n "$_tag" ] || _tag="<pinned to this checkout when installing>"
  _img=""; for _s in $BUILT; do _img="$_img $_prefix/$_s:$_tag"; done
  _mem="postgres $(_eff SB_POSTGRES_MEM_LIMIT 1g)"
  [ "$TOPOLOGY" != core ] || _mem="$_mem, eri-core $(_eff ERI_CORE_MEM_LIMIT 3g)"
  _ports="REST 127.0.0.1:$(port_of "$(_eff SB_API_PORT 8050)"), dashboard $(_eff SB_DASHBOARD_PORT 127.0.0.1:8769), MCP $(_eff SB_BRAIN_MCP_PORT 127.0.0.1:8767)"
  _secrets="POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN"
  if [ "$MEMORY" = 1 ]; then _secrets="$_secrets BRAIN_PROXY_SECRET"
  else
    _secrets="$_secrets ASSIST_PROXY_SECRET ASSIST_INTERNAL_TOKEN"
    _mem="$_mem, brain-assist $(_eff SB_ASSIST_MEM_LIMIT 1g), ingest $(_eff SB_INGEST_MEM_LIMIT 2g)"
    _ports="$_ports, assistant $(_eff SB_BRAIN_ASSIST_PORT 127.0.0.1:8790)"
  fi
  echo "${B}ERI install: dry run${N} (nothing is written, pulled or started)"
  echo
  echo "  Profile        $_base$([ -n "$CHOICE" ] || echo " (the default)")"
  echo "  Topology       $TOPOLOGY"
  echo "  Services       $CORE"
  echo "  Project        $PROJECT"
  echo "  Compose files  $_cf"
  echo "  Images        $_img  (+ postgres: pgvector, pinned in docker-compose.yml)"
  echo "  Restart policy $(_eff SB_RESTART_POLICY unless-stopped)"
  echo "  Mem limits     $_mem"
  echo "  Ports (host)   $_ports"
  [ "$LAN" = 0 ] || echo "  Network        --lan: ports opened to your network (REST auth is enforced after the install)"
  echo "  Model endpoint $(_eff LLM_BASE_URL "(asked at install time)")"
  echo
  if [ -f "$ENV_FILE" ]; then echo "  Would write    $ENV_FILE (exists: only empty values are filled)"
  else echo "  Would write    $ENV_FILE (new, from install/$(basename "$TEMPLATE"))"; fi
  echo "                 keys: ERI_PROFILE, ERI_TOPOLOGY, COMPOSE_FILE, ERI_MODULES, SB_TAG, LLM_*, EMBED_*"
  echo "                 generated secrets (never printed): $_secrets"
  if [ "$MEMORY" = 0 ]; then echo "                 $BA_FILE (brain-assist settings, synced from .env)"; fi
  echo "                 secrets/connectors/connector.key (a new database only)"
  echo
  if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then echo "  Docker         reachable (compose $(docker compose version --short 2>/dev/null || echo missing))"
  else echo "  Docker         NOT reachable here: the real install would stop at step 1"; fi
  echo "  Then           run the same command without --dry-run."
  exit 0
fi

# ═════════════════════════════════════════════════════════════════════════════
step "1/7 Checking the machine"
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
  say "take a database backup first (docs/deploy/backup-restore.md §4): the key and the token change what eri-brain-api reads."
  bash "$ROOT/install/harden.sh" key adopt || die "connector key step failed."
  compose up -d "$(svc_of eri-brain-api)" >/dev/null || die "docker compose up $(svc_of eri-brain-api) failed."
  bash "$ROOT/install/harden.sh" auth || exit 1
  exit 0
fi

if [ -n "$DEMO_ASK" ]; then
  demo_run ask "$DEMO_ASK" "$DEMO_Q"; exit $?
fi
if [ "$DEMO_RESET" = 1 ]; then
  step "Removing the demo data (demo-* accounts only)"
  demo_run reset; exit $?
fi

# ═════════════════════════════════════════════════════════════════════════════
step "2/7 Configuration (.env, brain-assist.env)"
if [ "$NO_TTY" = 1 ]; then
  say "no terminal: non-interactive mode (values from the environment, then .env, then the defaults)."
fi
if [ -f "$ENV_FILE" ]; then
  say ".env exists: keeping every value in it, filling only what is empty."
else
  cp "$TEMPLATE" "$ENV_FILE"; chmod 600 "$ENV_FILE"
  ok "created .env from install/$(basename "$TEMPLATE")"
fi
umask 077

# ── profile bookkeeping: what this install IS lives in .env (ERI_PROFILE, COMPOSE_FILE, ERI_MODULES, MCP_ENDPOINTS) ──
MEMORY_OVERLAY="docker-compose.memory.yml"
_cf="$(get_kv "$ENV_FILE" COMPOSE_FILE)"; _cf="${_cf:-${COMPOSE_FILE:-docker-compose.yml}}"   # a COMPOSE_FILE of your shell is kept
if [ "$MEMORY" = 1 ]; then
  [ -f "$ROOT/$MEMORY_OVERLAY" ] || die "$MEMORY_OVERLAY is missing: run ./install.sh from a clone of the repository."
  case ":$_cf:" in *":$MEMORY_OVERLAY:"*) ;; *) _cf="$_cf:$MEMORY_OVERLAY" ;; esac
  set_kv "$ENV_FILE" ERI_PROFILE memory
  set_kv "$ENV_FILE" COMPOSE_FILE "$_cf"
  has_key "$ENV_FILE" ERI_MODULES && [ -n "$(get_kv "$ENV_FILE" ERI_MODULES)" ] || set_kv "$ENV_FILE" ERI_MODULES memory
  # no assistant: no token to reach it with (the erase and export layers key off it); `essential` generates a new one
  [ -z "$(get_kv "$ENV_FILE" ASSIST_INTERNAL_TOKEN)" ] || { set_kv "$ENV_FILE" ASSIST_INTERNAL_TOKEN ""; say "memory profile: ASSIST_INTERNAL_TOKEN cleared (no brain-assist here; stop the old container with: docker compose stop brain-assist)"; }
  export COMPOSE_FILE="$_cf"
elif [ "$PERSISTED_PROFILE" = memory ]; then
  # `--profile essential|full|custom` on a memory install: the assistant comes back (its secrets are generated below)
  _cf="$(echo ":$_cf:" | sed "s#:$MEMORY_OVERLAY:#:#; s#^:##; s#:\$##")"
  set_kv "$ENV_FILE" COMPOSE_FILE "${_cf:-docker-compose.yml}"
  set_kv "$ENV_FILE" ERI_PROFILE ""
  set_kv "$ENV_FILE" ERI_MODULES "$(modules_without_memory "$(get_kv "$ENV_FILE" ERI_MODULES)")"
  export COMPOSE_FILE="${_cf:-docker-compose.yml}"
  warn "switching from the memory profile to $CHOICE: brain-assist starts too (ERI_MODULES cleared)."
fi

# ── topology bookkeeping: ERI_TOPOLOGY and the overlays in COMPOSE_FILE ──
CORE_OVERLAY="docker-compose.core.yml"; CORE_MCP_OVERLAY="docker-compose.core-mcp.yml"
_cf="$(get_kv "$ENV_FILE" COMPOSE_FILE)"; _cf="${_cf:-${COMPOSE_FILE:-docker-compose.yml}}"
_drop_overlay() { echo ":$1:" | sed "s#:$2:#:#; s#^:##; s#:\$##"; }
if [ "$TOPOLOGY" = core ]; then
  case ":$_cf:" in *":$CORE_OVERLAY:"*) ;; *) _cf="$_cf:$CORE_OVERLAY" ;; esac
  if [ "$SEPARATE_MCP" = 1 ]; then case ":$_cf:" in *":$CORE_MCP_OVERLAY:"*) ;; *) _cf="$_cf:$CORE_MCP_OVERLAY" ;; esac; fi
  set_kv "$ENV_FILE" ERI_TOPOLOGY core
  set_kv "$ENV_FILE" COMPOSE_FILE "$_cf"
  export COMPOSE_FILE="$_cf"
  if [ "$PERSISTED_TOPOLOGY" != core ] && [ "$FIRST_DB" = 0 ]; then
    warn "moving an existing install to the core topology: stop the old containers first (docker compose stop eri-brain-api eri-rag-api eri-mcp eri-brain-dashboard; they hold the same ports), and the kuzu and wiki volumes keep root as owner, which is what the API role runs as. docs/operate/modular-core.md"
  fi
elif [ -n "$PERSISTED_TOPOLOGY" ] && [ "$PERSISTED_TOPOLOGY" != split ] || [ "$TOPOLOGY_ARG" = split ]; then
  _cf="$(_drop_overlay "$_cf" "$CORE_MCP_OVERLAY")"; _cf="$(_drop_overlay "$_cf" "$CORE_OVERLAY")"
  set_kv "$ENV_FILE" ERI_TOPOLOGY split
  set_kv "$ENV_FILE" COMPOSE_FILE "${_cf:-docker-compose.yml}"
  export COMPOSE_FILE="${_cf:-docker-compose.yml}"
  [ "$PERSISTED_TOPOLOGY" != core ] || warn "split topology: stop the core container first (docker compose stop eri-core eri-core-mcp): the ports are the same."
fi
# docker-compose.override.yml: Compose reads it by itself only when COMPOSE_FILE is not set, and this script always sets it. So it
# is listed here, last (it wins over every overlay), whenever the file exists; settle_override re-applies that after a later overlay.
settle_override() {
  [ -f "$ROOT/docker-compose.override.yml" ] || return 0
  _cf="$(get_kv "$ENV_FILE" COMPOSE_FILE)"; _cf="${_cf:-docker-compose.yml}"
  _cf="$(_drop_overlay "$_cf" docker-compose.override.yml):docker-compose.override.yml"
  set_kv "$ENV_FILE" COMPOSE_FILE "$_cf"
  export COMPOSE_FILE="$_cf"
}
settle_override
SECRET_KEYS="POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN ASSIST_PROXY_SECRET ASSIST_INTERNAL_TOKEN"
[ "$MEMORY" = 1 ] && SECRET_KEYS="POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN BRAIN_PROXY_SECRET"
for k in $SECRET_KEYS; do
  if [ -z "$(get_kv "$ENV_FILE" "$k")" ]; then
    [ "$k" = POSTGRES_PASSWORD ] && [ "$FIRST_DB" = 0 ] && \
      warn "a postgres-data volume already exists: a NEW password will not match it (see quickstart, 'Start over')."
    set_kv "$ENV_FILE" "$k" "$(gen_secret)"; ok "$k generated"
  fi
done
# A value already in .env (copied from a tutorial, a test stack) is kept as it is... unless it is an
# example or weak: the stack would run in production with it. Refuse, and say how to fix it.
check_weak_secrets "$ENV_FILE" "$FIRST_DB"

# Which MCP servers the eri-mcp container holds. The compose default is both (what a bare `docker compose up -d` always
# started); an install made by this script has always started the Brain MCP alone, so a NEW database gets `brain`, and
# --with-coding-mcp (on any profile) adds the Coding MCP. An existing install is never changed unless asked.
if [ "$WITH_CODING_MCP" = 1 ]; then set_kv "$ENV_FILE" MCP_ENDPOINTS "brain,coding"; ok "MCP: Brain and Coding servers (MCP_ENDPOINTS=brain,coding)"
elif [ -z "$(get_kv "$ENV_FILE" MCP_ENDPOINTS)" ] && [ "$FIRST_DB" = 1 ]; then set_kv "$ENV_FILE" MCP_ENDPOINTS brain; fi

# The connector key (credentials of the connected modules, encrypted at rest).
# Only for a NEW database: an existing install adopts it with `./install.sh --harden`.
# Never regenerated: harden.sh stops if .env names a key file that is gone.
if [ "$FIRST_DB" = 1 ] || [ -n "$(get_kv "$ENV_FILE" CONNECTOR_KEY_FILE)" ]; then
  bash "$ROOT/install/harden.sh" key fresh || die "the connector key step failed (above)."
else
  warn "this database already exists and has no connector key: connector credentials stay stored in clear. Adopt encryption with ./install.sh --harden (docs/operate/upgrade.md)."
fi

# ── bundled models (profile `models`, off unless asked) ──────────────────────
# A re-run keeps what .env says (ERI_MODELS=1). With the profile on, the
# endpoint is the one this stack runs; an own endpoint already set is NEVER
# overwritten: the two cannot be mixed by accident.
[ "$(get_kv "$ENV_FILE" ERI_MODELS)" = 1 ] && MODELS=1
[ "$(get_kv "$ENV_FILE" ERI_MODELS_EMBED_ONLY)" = 1 ] && WITH_EMB=1
if [ "$MODELS" = 1 ]; then
  BUNDLED_URL="http://models:8080/v1"
  for _v in LLM_BASE_URL EMBED_BASE_URL; do
    eval "_shell=\${$_v:-}"; _file="$(get_kv "$ENV_FILE" "$_v")"
    for _x in "$_shell" "$_file"; do
      case "${_x%/}" in ""|"$BUNDLED_URL") ;;
        *) die "--with-models: $_v already points to your own endpoint. Remove it from .env (and unset it in the shell) to use the bundled models, or drop --with-models." ;;
      esac
    done
  done
  _emb="$(get_kv "$ENV_FILE" EMBED_MODEL)"
  case "$_emb" in ""|bge-m3) ;; *) die "--with-models: EMBED_MODEL=$_emb in .env. The bundled embedder is bge-m3 (1024 dimensions); a different model would not match your indexed data (docs/install/models.md)." ;; esac
  [ "$FIRST_DB" = 0 ] && warn "this database already exists: the bundled bge-m3 (Q8_0 build) is NOT bit-identical to an FP16 bge-m3 you used before. Same model family, vectors differ slightly (cosine ~0.999); if your old embedder was another model, re-embed first."
  VRAM_MB="$(models_detect_vram_mb)"; RAM_MB="$(models_detect_ram_mb)"
  GPU=0
  if [ "${VRAM_MB:-0}" -gt 0 ] && [ "$MODELS_NO_GPU" = 0 ]; then
    case "$ARCH" in
      x86_64|amd64) if models_have_nvidia_runtime; then GPU=1; else warn "NVIDIA GPU found but Docker has no nvidia runtime: install the NVIDIA Container Toolkit, then re-run. Using the CPU for now."; fi ;;
      *) warn "NVIDIA GPU on $ARCH: the bundled CUDA image is amd64 only, using the CPU image." ;;
    esac
  fi
  if [ "$OS" = Darwin ]; then
    warn "macOS: Docker has no access to the Apple GPU, the bundled models would run on the CPU. Better: run llama.cpp or Ollama natively on the Mac and point LLM_BASE_URL at it (drop --with-models)."
  fi
  TIER="${MODELS_TIER_ARG:-$(get_kv "$ENV_FILE" ERI_MODELS_TIER)}"
  [ -n "$TIER" ] || TIER="$(models_pick_tier "$GPU" "${VRAM_MB:-0}" "${RAM_MB:-0}")"
  ok "bundled models: tier $TIER ($( [ "$GPU" = 1 ] && echo "GPU ${VRAM_MB} MB VRAM" || echo "CPU, ${RAM_MB} MB RAM" ))"
  case "$TIER" in 32gb|24gb|16gb|8gb) [ "$GPU" = 1 ] || warn "tier $TIER on the CPU will be very slow." ;; esac
  # Disk: the weights go to the Docker volume; check where Docker keeps its data.
  _root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  _need="$(models_need_gb "$TIER")"; _free=""
  [ -n "$_root" ] && [ -d "$_root" ] && _free="$(models_free_gb "$_root")"
  if [ -n "$_free" ]; then
    if [ "$_free" -lt $(( _need + 2 )) ]; then die "not enough disk space for the models: ${_free} GB free in $_root, about $(( _need + 2 )) GB needed. Free some space or pick a smaller tier (--models-tier)."; fi
    ok "disk: ${_free} GB free, about ${_need} GB of models"
  else say "disk space of Docker's data directory not readable from here (remote Docker, Docker Desktop VM): models-init checks it again before downloading."; fi
  set_kv "$ENV_FILE" ERI_MODELS 1
  set_kv "$ENV_FILE" ERI_MODELS_TIER "$TIER"
  set_kv "$ENV_FILE" ERI_MODELS_GPU "$GPU"
  [ -z "$MODELS_ADD" ] || { _x="$(get_kv "$ENV_FILE" ERI_MODELS_EXTRA)"; case ",$_x," in *",$MODELS_ADD,"*) ;; *) set_kv "$ENV_FILE" ERI_MODELS_EXTRA "${_x:+$_x,}$MODELS_ADD" ;; esac; }
  if [ -n "$MODELS_ACCEPT_ARG" ]; then
    _x="$(get_kv "$ENV_FILE" ERI_MODELS_ACCEPT)"; set_kv "$ENV_FILE" ERI_MODELS_ACCEPT "${_x:+$_x,}$MODELS_ACCEPT_ARG"
  fi
  # COMPOSE_FILE: add the overlays to what is there (default: the main file only)
  _cf="$(get_kv "$ENV_FILE" COMPOSE_FILE)"; _cf="${_cf:-docker-compose.yml}"
  case ":$_cf:" in *":docker-compose.models.yml:"*) ;; *) _cf="$_cf:docker-compose.models.yml" ;; esac
  case ":$_cf:" in *":docker-compose.models-gpu.yml:"*) _cf="$(echo ":$_cf:" | sed 's#:docker-compose.models-gpu.yml:#:#; s#^:##; s#:$##')" ;; esac
  [ "$GPU" = 1 ] && _cf="$_cf:docker-compose.models-gpu.yml"
  set_kv "$ENV_FILE" COMPOSE_FILE "$_cf"
  export COMPOSE_FILE="$_cf"
  [ -n "$(get_kv "$ENV_FILE" LLM_BASE_URL)" ] || set_kv "$ENV_FILE" LLM_BASE_URL "$BUNDLED_URL"
  [ -n "$(get_kv "$ENV_FILE" LLM_MODEL)" ] || set_kv "$ENV_FILE" LLM_MODEL "local-chat"
  # thinking alias for the "deep" mode and long jobs (same weights, thinking on)
  [ -n "$(get_kv "$ENV_FILE" LLM_MODEL_DEEP)" ] || set_kv "$ENV_FILE" LLM_MODEL_DEEP "local-think"
  [ -n "$(get_kv "$ENV_FILE" LLM_MODEL_FAST)" ] || set_kv "$ENV_FILE" LLM_MODEL_FAST "local-chat"
  set_kv "$ENV_FILE" EMBED_MODEL "bge-m3"
  say "The language model: the bundled one (llama.cpp), no question to answer."
fi

[ "$MODELS" = 1 ] || say "The language model: any OpenAI-compatible endpoint (OpenAI, OpenRouter, LiteLLM, vLLM, llama.cpp, Ollama…)."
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
    [ "$OS" = Linux ] && warn "on Linux host.docker.internal does not exist by default: use the docker0 gateway IP ('ip addr show docker0'), a LAN IP, or add extra_hosts host.docker.internal:host-gateway in docker-compose.override.yml (docs/install/quickstart.md)."
    LLM_BASE_URL="$NEW" ;;
esac
set_kv "$ENV_FILE" LLM_BASE_URL "$LLM_BASE_URL"
ask LLM_API_KEY "API key (input hidden; empty if the endpoint needs none)" "" secret
ask LLM_MODEL "Chat model name, as the endpoint calls it" ""
[ -n "$LLM_MODEL" ] || die "LLM_MODEL is required (the model name your endpoint expects)."
if [ "$MEMORY" = 1 ]; then LLM_MODEL_DEEP="$LLM_MODEL"   # the reasoning model belongs to the assistant: not asked
else ask LLM_MODEL_DEEP "Reasoning model (Enter = same as chat)" "$LLM_MODEL"; fi
ask LLM_MODEL_FAST "Fast model for background tasks (Enter = same as chat)" "$LLM_MODEL"
# Embeddings (SPEC §830.1). The template carries EMBED_MODEL=bge-m3, so `ask` would never
# stop here: on a NEW database, with a terminal and nothing chosen yet, offer the paths that
# work with the endpoint you have. Existing installs are never asked (the index is built).
if [ "$MODELS" = 0 ] && [ "$WITH_EMB" = 0 ] && [ "$INTERACTIVE" = 1 ] && [ "$FIRST_DB" = 1 ] \
   && [ -z "$(get_kv "$ENV_FILE" ERI_EMBED_CHOSEN)" ] && [ -z "${EMBED_MODEL:-}" ] && [ -z "${EMBED_BASE_URL:-}" ] \
   && [ -z "$(get_kv "$ENV_FILE" EMBED_BASE_URL)" ]; then
  _edef=1; case "$LLM_BASE_URL" in *api.openai.com*) _edef=2 ;; esac
  {
    echo "    Embeddings: the search index. Chosen once (changing it later means re-indexing everything)."
    echo "      1) bge-m3 from the same endpoint as the chat model (1024 dimensions)"
    echo "      2) OpenAI text-embedding-3-small (ERI asks it for 1024 dimensions; needs an OpenAI key)"
    echo "      3) a small bge-m3 on this machine (--with-embeddings: ~1 GB download, ~1.5 GB RAM, no account)"
    echo "      4) another model, the name is asked next (it must answer 1024 dimensions)"
  } > /dev/tty
  printf '    Choice [%s]: ' "$_edef" > /dev/tty; IFS= read -r _ec < /dev/tty || _ec=""
  case "${_ec:-$_edef}" in
    2) set_kv "$ENV_FILE" EMBED_MODEL "text-embedding-3-small"
       case "$LLM_BASE_URL" in *api.openai.com*) ;;
         *) ask EMBED_BASE_URL "OpenAI embeddings endpoint (ends with /v1)" "https://api.openai.com/v1"
            ask EMBED_API_KEY "OpenAI API key for embeddings (input hidden)" "" secret ;;
       esac ;;
    3) WITH_EMB=1 ;;
    4) set_kv "$ENV_FILE" EMBED_MODEL "" ;;
  esac
  set_kv "$ENV_FILE" ERI_EMBED_CHOSEN 1
fi
if [ "$WITH_EMB" = 1 ] && [ "$MODELS" = 0 ]; then
  EMBED_ONLY=1
  say "Embeddings: a small bge-m3 on this machine (CPU, models profile). Chat stays on your endpoint."
else
  ask EMBED_MODEL "Embedding model, 1024 dimensions (cannot be changed later)" "bge-m3"
fi
EMBED_BASE_URL="$(get_kv "$ENV_FILE" EMBED_BASE_URL)"
# The wall most people hit: a hosted endpoint that has no bge-m3 (OpenAI says 404 at the smoke test).
if [ "$EMBED_ONLY" = 0 ] && [ "$MODELS" = 0 ] && [ -z "$EMBED_BASE_URL" ]; then
  case "$LLM_BASE_URL:$EMBED_MODEL" in
    *api.openai.com*:bge-m3*) warn "api.openai.com does not serve bge-m3. Set EMBED_MODEL=text-embedding-3-small in .env (sent with 1024 dimensions), or re-run with --with-embeddings: docs/install/embeddings.md" ;;
  esac
fi
if [ "$EMBED_ONLY" = 1 ]; then
  # Same rules as --with-models, for the embedder alone: the endpoint is the one this stack runs,
  # an embeddings endpoint of your own is never overwritten.
  BUNDLED_URL="http://models:8080/v1"
  eval "_shell=\${EMBED_BASE_URL:-}"
  case "${_shell%/}" in ""|"$BUNDLED_URL") ;;
    *) die "--with-embeddings: EMBED_BASE_URL already points to your own endpoint. Remove it from .env (and unset it in the shell), or drop --with-embeddings." ;;
  esac
  _emb="$(get_kv "$ENV_FILE" EMBED_MODEL)"
  case "$_emb" in ""|bge-m3) ;; *) die "--with-embeddings: EMBED_MODEL=$_emb in .env. The bundled embedder is bge-m3 (1024 dimensions); remove the line or drop --with-embeddings." ;; esac
  [ "$FIRST_DB" = 0 ] && warn "this database already exists: the bundled bge-m3 (Q8_0 build) is NOT bit-identical to an FP16 bge-m3 you used before (cosine ~0.999); if your old embedder was another model, re-embed first."
  _root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"; _free=""
  [ -n "$_root" ] && [ -d "$_root" ] && _free="$(models_free_gb "$_root")"
  if [ -n "$_free" ] && [ "$_free" -lt 3 ]; then die "not enough disk space for the embedding model: ${_free} GB free in $_root, about 3 GB needed."; fi
  set_kv "$ENV_FILE" ERI_MODELS_EMBED_ONLY 1
  set_kv "$ENV_FILE" ERI_MODELS_TIER embed
  set_kv "$ENV_FILE" ERI_MODELS_GPU 0
  _cf="$(get_kv "$ENV_FILE" COMPOSE_FILE)"; _cf="${_cf:-docker-compose.yml}"
  case ":$_cf:" in *":docker-compose.models.yml:"*) ;; *) _cf="$_cf:docker-compose.models.yml" ;; esac
  set_kv "$ENV_FILE" COMPOSE_FILE "$_cf"
  export COMPOSE_FILE="$_cf"
  set_kv "$ENV_FILE" EMBED_BASE_URL "$BUNDLED_URL"
  set_kv "$ENV_FILE" EMBED_MODEL "bge-m3"
  set_kv "$ENV_FILE" EMBED_API_KEY "none"   # the chat key must not travel to this container
  EMBED_MODEL=bge-m3; MODELS=1
  ok "bundled embedder: bge-m3 on the CPU (about 0.7 GB download, ~1.5 GB RAM)"
fi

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
if [ "$MEMORY" = 1 ]; then
  ask BRAIN_PRIMARY_EMAIL "Your e-mail (names you in the registry; maps a sign-in to you with the auth profile)" "${BRAIN_DEFAULT_USER}@localhost.localdomain"
else
  ask BRAIN_PRIMARY_EMAIL "Your e-mail (only used to recognise you in the web chat)" "${BRAIN_DEFAULT_USER}@localhost.localdomain"
  set_kv "$ENV_FILE" ASSIST_LAN_EMAIL "$BRAIN_PRIMARY_EMAIL"
fi

if [ -z "${TZ:-}" ] && [ -z "$(get_kv "$ENV_FILE" TZ)" ]; then
  TZ="$(readlink /etc/localtime 2>/dev/null | sed -n 's#.*zoneinfo/##p')"
  [ -n "$TZ" ] || TZ="$(cat /etc/timezone 2>/dev/null || true)"
fi
ask TZ "Time zone" "UTC"

if [ "$LAN" = 1 ]; then
  # Bare port = all interfaces. Each key keeps its own default port (the old loop gave every key 8769).
  for kd in SB_DASHBOARD_PORT:8769 SB_BRAIN_ASSIST_PORT:8790 SB_BRAIN_MCP_PORT:8767 SB_CODING_MCP_PORT:8768 SB_HOOKS_PUBLISH:8791; do
    k="${kd%%:*}"; d="${kd##*:}"
    v="$(get_kv "$ENV_FILE" "$k")"; set_kv "$ENV_FILE" "$k" "$(port_of "${v:-$d}")"
  done
  if [ "$MEMORY" = 1 ]; then warn "--lan: the dashboard port gives ADMIN rights to anyone on your network (docs/deploy/reverse-proxy.md, docs/operate/hardening.md)."
  else warn "--lan: the dashboard port gives ADMIN rights to anyone on your network, and ASSIST_LAN_IDENTITY lets them chat as you (docs/deploy/reverse-proxy.md, docs/operate/hardening.md)."; fi
  warn "--lan: Docker-published ports bypass ufw/firewalld: restrict them with the DOCKER-USER chain or a router rule."
fi
# COMPOSE_PROFILES is a comma list: the flags ADD to what .env already has
# (never overwrite a profile you set by hand).
settle_override   # the bundled-models overlays above were added after the first call
PROFILES="$(get_kv "$ENV_FILE" COMPOSE_PROFILES)"
has_profile() { case ",$PROFILES," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }
add_profile() { has_profile "$1" || PROFILES="${PROFILES:+$PROFILES,}$1"; }

# Essential / Full / Custom (`core` is accepted as an old name of essential). essential = ERI Brain alone (the services above). full = essential
# plus what makes the «What you get» rows work with NOTHING of yours behind
# them. It never includes `auth` (needs an identity provider) or `rerank`
# (~5 GB, amd64): ask for those with --with-rerank or in custom.
FULL_SET="search calendar convert"
# A re-run keeps what .env already says; the question is for a fresh install.
if [ -z "$CHOICE" ] && [ -z "$PROFILES" ] && [ "$RERANK$SEARCH$CALENDAR$CONVERT" = 0000 ] && [ "$INTERACTIVE" = 1 ]; then
  # Recommend `full` when the machine has room for it (about 1.9 GB of limits on top of essential):
  # at least 8 GB free. Only a recommendation, only here: `-y` and --profile keep their meaning.
  _free="$(free_ram_gb)"; _fdef=1; _frec=""
  if [ "${_free:-0}" -ge 8 ]; then _fdef=2; _frec=" [recommended: ${_free} GB of RAM free]"; fi
  echo "    What do you want to install?" > /dev/tty
  echo "      1) essential  ERI Brain alone: chat, memories, documents, MCP (no web search, calendar or tasks)" > /dev/tty
  echo "      2) full       essential + web search, calendar and tasks (bundled CalDAV), file conversion${_frec}" > /dev/tty
  echo "      3) custom  choose each piece" > /dev/tty
  printf '    Choice [%s]: ' "$_fdef" > /dev/tty; IFS= read -r _c < /dev/tty || _c=""
  case "${_c:-$_fdef}" in 2|full|f) CHOICE=full ;; 3|custom|c) CHOICE=custom ;; *) CHOICE=essential ;; esac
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
  essential|"") : ;;
esac
# memory profile: documents (the ingest container) is an add-on. The flag, or the answer here on a first install, adds it.
if [ "$MEMORY" = 1 ]; then
  if [ "$WITH_DOCUMENTS" = 0 ] && ! has_profile documents && [ "$INTERACTIVE" = 1 ] && [ "$FIRST_DB" = 1 ]; then
    ask_yn "Index documents and notes too (adds the ingest container: connectors, a folder of notes; ~1.2 GB image)?" y && WITH_DOCUMENTS=1
  fi
  [ "$WITH_DOCUMENTS" = 1 ] && add_profile documents
  if has_profile documents; then CORE="$CORE eri-brain-ingest"; BUILT="$BUILT eri-brain-ingest"; fi
fi
[ "$CONVERT" = 1 ] && add_profile convert
[ "$MODELS" = 1 ] && add_profile models
[ "$VOICE" = 1 ] && add_profile voice
[ "$RERANK" = 1 ] && add_profile rerank
[ "$SEARCH" = 1 ] && add_profile search
[ "$CALENDAR" = 1 ] && add_profile calendar
[ -z "$PROFILES" ] || set_kv "$ENV_FILE" COMPOSE_PROFILES "$PROFILES"
RERANK=0; has_profile rerank && RERANK=1
SEARCH=0; has_profile search && SEARCH=1
CALENDAR=0; has_profile calendar && CALENDAR=1
CONVERT=0; has_profile convert && CONVERT=1
VOICE=0; has_profile voice && VOICE=1
MODELS=0; has_profile models && MODELS=1
if [ "$CONVERT" = 1 ] && [ -z "$(get_kv "$ENV_FILE" CONVERT_URL)" ]; then
  set_kv "$ENV_FILE" CONVERT_URL "http://gotenberg:3000"
fi
# ASSIST_LAN_IDENTITY: the web chat, the setup chat and the interview answer 401 `auth.lan_identity_off` unless brain-assist
# accepts the dashboard's fixed LAN identity (ASSIST_LAN_EMAIL above). That identity is "whoever reaches the dashboard port is
# you", which is only true while every published port is loopback-only and there is no sign-in layer. So it is switched on
# for a first install ONLY then. --lan, a published port that is not 127.0.0.1/::1/localhost, or the `auth` profile (a real
# identity provider) leave it off; a value you already put in .env is never changed (docs/install/quickstart.md).
is_loopback_spec() { # "127.0.0.1:8769" -> 0; "8769" (all interfaces) or "0.0.0.0:8769" or a LAN ip -> 1; "" -> 0 (the default is loopback)
  case "$1" in
    "") return 0 ;;
    127.*|localhost:*|"[::1]:"*) return 0 ;;
    *) return 1 ;;
  esac
}
EXPOSED=0
[ "$LAN" = 1 ] && EXPOSED=1
has_profile auth && EXPOSED=1
for k in SB_API_PORT SB_DASHBOARD_PORT SB_BRAIN_ASSIST_PORT SB_BRAIN_MCP_PORT SB_CODING_MCP_PORT SB_HOOKS_PUBLISH SB_CALENDAR_PORT SB_AUTH_PORT; do
  _v="$(get_kv "$ENV_FILE" "$k")"
  # SB_API_PORT is a bare port in the compose file ("127.0.0.1:${SB_API_PORT}:8050"): always loopback, never exposes
  [ "$k" = SB_API_PORT ] && continue
  is_loopback_spec "$_v" || EXPOSED=1
done
_li="$(get_kv "$ENV_FILE" ASSIST_LAN_IDENTITY)"
if [ "$MEMORY" = 1 ]; then :   # no web chat in a memory install: nothing to switch on
elif [ -z "$_li" ] && [ "$EXPOSED" = 0 ]; then
  set_kv "$ENV_FILE" ASSIST_LAN_IDENTITY 1
  ok "web chat enabled for this machine (ASSIST_LAN_IDENTITY=1: every port is loopback-only, so only you reach it)"
elif [ "$EXPOSED" = 1 ] && [ "${_li:-0}" != 0 ]; then
  warn "ASSIST_LAN_IDENTITY=$_li while ports are published beyond loopback or the auth profile is on: anyone who reaches the dashboard chats as you. Set it to 0 unless a proxy that authenticates sits in front."
elif [ "$EXPOSED" = 1 ] && [ -z "$_li" ]; then
  say "ports are not loopback-only (or the auth profile is on): ASSIST_LAN_IDENTITY stays off; sign in through your identity provider (docs/deploy/oidc.md)."
fi
_base=essential; [ "$MEMORY" = 1 ] && _base=memory
if [ -n "$PROFILES" ]; then say "installing: $_base + $PROFILES"; else say "installing: $_base"; fi
if [ -z "$PROFILES" ] && [ "$INTERACTIVE" = 0 ] && [ -z "$CHOICE" ]; then
  say "(unattended installs take essential: no web search, calendar or tasks. --profile full adds them, ~1.9 GB more RAM limits.)"
fi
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
      if docker manifest inspect "$PREFIX/eri-brain-api:multiarch" >/dev/null 2>&1; then
        SB_TAG=multiarch; ok "arm64: using the multi-arch images (SB_TAG=multiarch)"
      else
        say "arm64: no multi-arch images published yet: trying the amd64 ones (emulated, slower); if the pull is refused they are built here, natively (--build skips the pull)."
      fi
    fi ;;
esac
set_kv "$ENV_FILE" SB_TAG "$SB_TAG"

# Optional: a folder of notes to index (Settings -> Connected modules -> Folder of
# notes; docs/install/quickstart.md). Unset = nothing mounted, the core is unchanged.
# A path that does not exist would be created by Docker as a root-owned empty
# directory, and the folder you meant would silently never be read: say so now.
FOLDERS_DIR="${ERI_FOLDERS_DIR:-$(get_kv "$ENV_FILE" ERI_FOLDERS_DIR)}"
case "$FOLDERS_DIR" in
  "") ;;
  /*) if [ -d "$FOLDERS_DIR" ]; then ok "folder of notes: $FOLDERS_DIR (mounted read-only)"
      else warn "ERI_FOLDERS_DIR=$FOLDERS_DIR is not an existing directory: fix the path in .env (the notes folder will not be read)"; fi ;;
  *) warn "ERI_FOLDERS_DIR must be an absolute path (e.g. /srv/notes); got '$FOLDERS_DIR'" ;;
esac

if [ "$MEMORY" = 0 ]; then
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
  for k in CALLS_MODEL CODE_MODEL; do set_kv "$BA_FILE" "$k" "$LLM_MODEL_FAST"; done
  set_kv "$BA_FILE" BG_MODEL "$LLM_MODEL_DEEP"
  # Every batch/background job (summaries, triage, titles, news...): the fast tier, never a name the gateway lacks.
  set_kv "$BA_FILE" BATCH_MODEL "$LLM_MODEL_FAST"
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
  # Memory at the end of a conversation (SPEC §830.2). The code default is `dry_run` (log what it
  # would save) and an EXISTING install is never changed: this runs only for a NEW database and
  # only while the line is absent, so a value you set by hand (either way) is kept on every re-run.
  # No other switch is touched (mail replies, check-ins, triage stay as their defaults).
  if [ "$FIRST_DB" = 1 ] && ! has_key "$BA_FILE" MEMORY_END_SESSION_MODE; then
    set_kv "$BA_FILE" MEMORY_END_SESSION_MODE live
    MEMORY_LIVE_NEW=1
  fi
fi
if [ "$MEMORY" = 1 ]; then
  ok ".env ready (mode 600, not printed); no brain-assist.env: this install has no assistant"
  say "chat=$LLM_MODEL fast=$LLM_MODEL_FAST embeddings=$EMBED_MODEL"
else
  ok ".env and brain-assist.env ready (mode 600, not printed)"
  say "chat=$LLM_MODEL deep=$LLM_MODEL_DEEP fast=$LLM_MODEL_FAST embeddings=$EMBED_MODEL"
fi
say "endpoint=$LLM_BASE_URL${EMBED_BASE_URL:+ embeddings endpoint=$EMBED_BASE_URL}"

SERVICES="$CORE"
[ "$RERANK" = 1 ] && SERVICES="$SERVICES reranker"
[ "$SEARCH" = 1 ] && SERVICES="$SERVICES searxng"
[ "$CALENDAR" = 1 ] && SERVICES="$SERVICES radicale caldav"
[ "$CONVERT" = 1 ] && SERVICES="$SERVICES gotenberg"
[ "$MODELS" = 1 ] && SERVICES="$SERVICES models-init models"
[ "$VOICE" = 1 ] && SERVICES="$SERVICES speaches"
compose config -q || die "docker compose rejects the configuration (see the message above)."

# ═════════════════════════════════════════════════════════════════════════════
step "3/7 Images (tag $SB_TAG)"
# 0 when every image of $BUILT already exists on this machine (built before)
# Every image is published under its compose service name.
have_local_images() {
  for s in $BUILT; do docker image inspect "$PREFIX/$s:$SB_TAG" >/dev/null 2>&1 || return 1; done
}
build_images() {
  if have_local_images; then
    say "rebuilding $BUILT from the local cache (a few seconds when nothing changed)…"
  else
    say "building $BUILT here: 15-25 minutes the first time (Python and Node dependencies compile on this machine), a few seconds afterwards."
  fi
  compose build $BUILT || die "the build failed (see above)."
  THIRD="postgres"
  [ "$RERANK" = 1 ] && THIRD="$THIRD reranker"
  [ "$SEARCH" = 1 ] && THIRD="$THIRD searxng"
  [ "$CALENDAR" = 1 ] && THIRD="$THIRD radicale caldav"
  [ "$CONVERT" = 1 ] && THIRD="$THIRD gotenberg"
  [ "$MODELS" = 1 ] && THIRD="$THIRD models"
  [ "$VOICE" = 1 ] && THIRD="$THIRD speaches"
  compose pull $THIRD || die "cannot pull $THIRD from Docker Hub (network?)."
}
case "$MODE" in
  build) build_images ;;
  *)
    say "pulling the prebuilt images from $PREFIX (a few minutes, no build)…"
    if compose pull $SERVICES; then ok "images pulled (prebuilt, no local build)"
    elif [ "$MODE" = pull ]; then
      die "the pull failed. If the images are private: docker login ghcr.io (a token with read:packages), or run with --build."
    elif have_local_images; then
      say "the registry did not give the images (not public yet, or offline): using the ones built on this machine."
      build_images
    else
      warn "the pull failed: building locally instead, 15-25 minutes."
      say "why: the registry ($PREFIX) did not hand the images over. Either you have no network to it, or the packages are"
      say "still private (the owner of the repository sets each package to public: docs/install/images.md), or no image exists"
      say "for $ARCH under tag $SB_TAG. Nothing is wrong with your machine; the result is the same, only slower."
      build_images
    fi ;;
esac

# ── bundled models: fetch the weights first, with visible progress ────────────
# One-shot, resumable (partial files are kept), hash-checked, disk-guarded.
# The `models` service depends on its success, so `up` below also waits for it.
if [ "$MODELS" = 1 ]; then
  step "Models: downloading the weights of tier $(get_kv "$ENV_FILE" ERI_MODELS_TIER) (first time only; resumable)"
  say "from the official repositories on Hugging Face, into the models-data volume; sha256 checked."
  compose run --rm models-init || die "the model download failed (see above). Re-run ./install.sh: it resumes where it stopped. Licence prompts: --accept-licence ID."
  if [ -n "$MODELS_ADD" ]; then
    compose up -d --force-recreate models || die "could not restart the models service."
    ok "model $MODELS_ADD added; it is served under that id (the chat alias stays local-chat)."
    exit 0
  fi
fi

# ═════════════════════════════════════════════════════════════════════════════
step "4/7 Starting: $SERVICES"
# containers of the pre-merge MCP services hold the ports eri-mcp publishes (install/lib.sh)
retire_old_mcp_containers "$PROJECT"
if [ -n "$OLD_MCP_RETIRED" ]; then
  say "replaced by eri-mcp:$OLD_MCP_RETIRED"
  if [ -z "$(get_kv "$ENV_FILE" MCP_ENDPOINTS)" ]; then
    if [ "$OLD_CODING_MCP" = 1 ]; then set_kv "$ENV_FILE" MCP_ENDPOINTS "brain,coding"; say "the Coding MCP was running: MCP_ENDPOINTS=brain,coding"
    else set_kv "$ENV_FILE" MCP_ENDPOINTS brain; fi
  fi
elif [ -z "$(get_kv "$ENV_FILE" MCP_ENDPOINTS)" ]; then
  # an existing install without a value: the installer never served the Coding MCP; do not start serving it now
  set_kv "$ENV_FILE" MCP_ENDPOINTS brain
fi
# A first start can trip over itself (a dependency still creating its tables
# when the next one checks it): `restart: unless-stopped` heals that, so retry
# `up` a few times before calling it broken.
UP_FAILED=1
for attempt in 1 2 3; do
  # Retries recreate the containers: a half-failed `up` (a published port already taken, e.g. 8791) can leave a container
  # attached to the wrong networks; a plain `up -d` would keep it. Ports: docs/install/quickstart.md "Ports and project name".
  if [ "$attempt" = 1 ]; then _up="compose up -d $SERVICES"; else _up="compose up -d --force-recreate $SERVICES"; fi
  if $_up; then UP_FAILED=0; break; fi
  [ "$attempt" = 3 ] || { warn "docker compose up failed (attempt $attempt/3): retrying in 20 s…"; sleep 20; }
done
[ "$UP_FAILED" = 0 ] || warn "docker compose up still fails: checking each service…"

# ═════════════════════════════════════════════════════════════════════════════
step "5/7 Waiting for the health checks (up to ${WAIT_S}s; the first start is the slowest)"
deadline=$(( $(date +%s) + WAIT_S ))
while :; do
  pending=""; broken=""
  for s in $SERVICES; do
    [ "$s" = reranker ] && continue   # no health check: it downloads ~2 GB first
    [ "$s" = models-init ] && continue   # one-shot: it exits 0 when the weights are in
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
  if [ -z "$pending" ] && [ -z "$broken" ]; then break; fi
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

# "healthy" only says each process answers. brain-assist can be up yet attached to the internal network alone (a failed
# first `up`), so it cannot reach the model and every chat fails. Ask from INSIDE the container: any HTTP answer from the
# endpoint (even 401) proves the route; a connection error does not.
# A memory install has no brain-assist: the same probe runs in eri-brain-api, which is what calls the model there
# (it extracts the memories), with the variable names it has.
LLM_PROBE='import os,sys,urllib.request,urllib.error
b=(os.environ.get("LITELLM_BASE") or os.environ.get("LLM_BASE_URL") or "").rstrip("/")
try: urllib.request.urlopen(b+"/models",timeout=8)
except urllib.error.HTTPError: pass
except Exception as e: print(type(e).__name__+": "+str(e)[:160]); sys.exit(1)'
PROBE_SVC=brain-assist; [ "$MEMORY" = 1 ] && PROBE_SVC="$(svc_of eri-brain-api)"
llm_ok=0; llm_err=""
for _i in 1 2 3 4 5 6; do
  if llm_err="$(compose exec -T "$PROBE_SVC" python -c "$LLM_PROBE" 2>&1)"; then llm_ok=1; break; fi
  sleep 5
done
if [ "$llm_ok" = 0 ]; then
  warn "$PROBE_SVC cannot reach the model endpoint ($LLM_BASE_URL) from inside its container: $llm_err"
  say "networks of $PROBE_SVC: $(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$(compose ps -q "$PROBE_SVC" | head -1)" 2>/dev/null)"
  die "the services run but they cannot reach the LLM. A published port already in use (SB_HOOKS_PUBLISH 8791, SB_BRAIN_ASSIST_PORT 8790...)? Free it or set another in .env, then: docker compose up -d --force-recreate $PROBE_SVC. An endpoint on this machine: use host.docker.internal (Linux: the docker0 gateway IP or an extra_hosts entry), not localhost."
fi
if [ "$MEMORY" = 1 ]; then ok "all services healthy; $PROBE_SVC reaches the model endpoint"
else ok "all services healthy; brain-assist reaches the model endpoint"; fi

# ── database schema ───────────────────────────────────────────────────────────
# Nothing starts the versioned migrations (packages/brain_core/db/migrations) by itself: eri-brain-api only logs "N PENDING DATABASE
# MIGRATION(S)". A first install used to run without brain_scope_grants, memory_proposals, notes, wiki... (500s and Postgres
# errors in every log). The runner is idempotent and was written for exactly this (baseline "IF NOT EXISTS", 0026 copes with an
# eri-rag-api that started first). We apply when NOTHING is recorded yet (a new database); a database that already has some
# migrations recorded is an upgrade, and upgrades stay manual (docs/operate/upgrade.md §4: backup first).
MIG_PY='import json,sys,psycopg2
sys.path.insert(0,"/app/packages")
from brain_core.db import migrate
c=psycopg2.connect(migrate.resolve_dsn())
try: print(json.dumps(migrate.pending_report(c)))
finally: c.close()'
mig_report="$(compose exec -T "$(svc_of eri-brain-api)" python -c "$MIG_PY" 2>/dev/null || true)"
mig_n() { printf '%s' "$mig_report" | sed -n "s/.*\"$1\": *\([0-9]*\).*/\1/p"; }
if [ -z "$mig_report" ]; then
  warn "could not read the migration state from eri-brain-api; check: docker compose exec $(svc_of eri-brain-api) python /app/packages/brain_core/db/migrate.py --dry-run"
elif [ "$(mig_n pending)" -gt 0 ] 2>/dev/null; then
  if [ "$(mig_n applied)" = 0 ]; then
    step "Database schema: applying the $(mig_n pending) migrations of a new database"
    compose exec -T "$(svc_of eri-brain-api)" python /app/packages/brain_core/db/migrate.py || die "the database migrations failed (see above). Nothing is half-applied: each runs in one transaction. Re-run ./install.sh after fixing the cause."
    # eri-brain-api and the others probed the schema at start; restart them so they see the tables.
    compose restart "$(svc_of eri-brain-api)" >/dev/null 2>&1 || warn "could not restart $(svc_of eri-brain-api) after the migrations: docker compose restart $(svc_of eri-brain-api)"
    for _i in 1 2 3 4 5 6 7 8 9 10 11 12; do
      [ "$(docker inspect -f '{{.State.Health.Status}}' "$(compose ps -q "$(svc_of eri-brain-api)" | head -1)" 2>/dev/null)" = healthy ] && break; sleep 5
    done
    ok "database schema is up to date"
  else
    warn "$(mig_n pending) database migration(s) pending on an existing database: take a backup, then run python packages/brain_core/db/migrate.py --dry-run (docs/operate/upgrade.md §4)."
  fi
else
  ok "database schema is up to date"
fi

# ── calendar profile: one account per person, linked as their `caldav` connection ──
# For every active person who has neither a CalDAV nor a Nextcloud connection:
# a random password goes (bcrypt-hashed) into the server's users file and,
# sealed, into the registry; the calendar `Personal` (events and tasks) is
# created. Passwords travel on stdin only: never in a command line, never printed.
CAL_PY="$ROOT/install/calendar_provision.py"
provision_calendar() {
  [ -f "$CAL_PY" ] || { warn "install/calendar_provision.py is missing: calendar accounts not created."; return 1; }
  people="$(compose exec -T "$(svc_of eri-brain-api)" python -c "$(cat "$CAL_PY")" pending)" || return 1
  n=0
  for u in $people; do
    case "$u" in *[!a-z0-9_-]*|"") warn "calendar: skipping the id '$u' (only a-z, 0-9, - and _ are allowed)"; continue ;; esac
    pw="$(gen_secret)"
    if printf '%s\n' "$pw" | compose exec -T radicale htpasswd -B -i /var/lib/radicale/users "$u" >/dev/null 2>&1 \
       && printf '%s' "$pw" | compose exec -T "$(svc_of eri-brain-api)" python -c "$(cat "$CAL_PY")" link "$u" >/dev/null; then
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
  step "5b/7 Calendar accounts (CalDAV server of this stack)"
  provision_calendar || { warn "calendar accounts are not ready; re-run ./install.sh once the services are healthy."; FAIL=1; }
fi
if [ "$SMOKE_ON" = 1 ]; then
  step "6/7 Smoke checks"
  DASH="$(port_of "$(eff_kv SB_DASHBOARD_PORT)")"; DASH="${DASH:-8769}"
  # From this machine, as your browser will. ERI_SMOKE_DASHBOARD=container
  # checks from inside the container instead (CI, where Docker runs elsewhere).
  for p in / /js/app.js /locales/en.json; do
    if [ "${ERI_SMOKE_DASHBOARD:-host}" = container ]; then
      if http_ok eri-brain-dashboard "http://127.0.0.1:8769$p"; then ok "dashboard $p (inside the container)"
      else warn "dashboard $p does not answer inside the container"; FAIL=1; fi
    elif curl -fsS -o /dev/null "http://127.0.0.1:$DASH$p"; then ok "dashboard $p"
    else warn "dashboard $p does not answer on http://127.0.0.1:$DASH (port published? see SB_DASHBOARD_PORT)"; FAIL=1; fi
  done
  run_check() { # service check
    out="$(compose exec -T "$(svc_of "$1")" python - "$2" < "$SMOKE" 2>&1 | tail -1)" || true
    case "$out" in ok*) ok "${out#ok }" ;; *) warn "$out"; FAIL=1 ;; esac
  }
  if [ "$MEMORY" = 1 ]; then run_check eri-brain-api llm
  else
    run_check brain-assist deep
    run_check brain-assist chat
  fi
  run_check eri-brain-api embed
  run_check eri-brain-api memory
  if [ "$CALENDAR" = 1 ] && [ "$MEMORY" = 0 ]; then
    user="$(get_kv "$ENV_FILE" BRAIN_DEFAULT_USER)"
    for c in "eri-brain-api events" "brain-assist tasks"; do
      out="$(compose exec -T "$(svc_of "${c% *}")" python - ${c#* } "$user" < "$ROOT/install/calendar_check.py" 2>&1 | tail -1)" || true
      case "$out" in ok*) ok "${out#ok }" ;; *) warn "$out"; FAIL=1 ;; esac
    done
  fi
else
  step "6/7 Smoke checks skipped (--skip-smoke)"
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

# The MCP endpoint is what a memory install is FOR: prove it (handshake + tool list with the service token, which
# is a registered token only once REST auth is enforced).
if [ "$MEMORY" = 1 ] && [ "$SMOKE_ON" = 1 ]; then
  if [ "$HARD_STATE" = enforce ]; then
    _out="$(compose exec -T "$(svc_of eri-mcp)" python - mcp < "$SMOKE" 2>&1 | tail -1)" || true
    case "$_out" in ok*) ok "${_out#ok }" ;; *) warn "$_out"; FAIL=1 ;; esac
  else
    say "MCP check skipped: it needs REST auth enforced (./install.sh --harden, then ./install.sh re-checks)."
  fi
fi

if [ "$DEMO" = 1 ]; then
  step "Demo data (synthetic household: Alice, Bob, a shared family scope)"
  if [ "$FAIL" != 0 ]; then warn "skipped: the checks above failed, fix them first."
  elif [ "$DEMO_FORCE" = 1 ]; then demo_run seed --force-demo || say "(the install itself is fine; the demo data is optional)"
  else demo_run seed || say "(the install itself is fine; the demo data is optional)"; fi
fi

# What this .env publishes beyond the machine (non-fatal: it only tells). Needs python3.
if command -v python3 >/dev/null 2>&1 && [ -f "$ROOT/install/check_exposure.py" ]; then
  step "Exposure check (what is reachable from the network)"
  python3 "$ROOT/install/check_exposure.py" --env "$ENV_FILE" | sed 's/^/    /' || true
fi

# ═════════════════════════════════════════════════════════════════════════════
DASH="$(port_of "$(eff_kv SB_DASHBOARD_PORT)")"; DASH="${DASH:-8769}"
MEMORY_NOTE=""
if [ "${MEMORY_LIVE_NEW:-0}" = 1 ]; then
  MEMORY_NOTE="  Memory         ERI saves the durable facts of your conversations (MEMORY_END_SESSION_MODE=live
                 in brain-assist.env). See or delete them in the Memories tab. To stop saving: set it
                 to dry_run, then docker compose up -d brain-assist (docs/install/quickstart.md)
"
fi
echo
if [ "$FAIL" = 0 ]; then echo "${G}${B}ERI is running${N}  ($(( $(date +%s) - T0 )) s)"
else echo "${Y}${B}ERI is running, but some checks failed${N} (see the !! lines above; quickstart → Troubleshooting)"; fi
MCP_BRAIN="$(port_of "$(eff_kv SB_BRAIN_MCP_PORT)")"; MCP_BRAIN="${MCP_BRAIN:-8767}"
MCP_CODING="$(port_of "$(eff_kv SB_CODING_MCP_PORT)")"; MCP_CODING="${MCP_CODING:-8768}"
API_PORT="$(port_of "$(eff_kv SB_API_PORT)")"; API_PORT="${API_PORT:-8050}"
_coding=""
case ",$(get_kv "$ENV_FILE" MCP_ENDPOINTS)," in *,coding,*) _coding="
  Coding MCP     http://localhost:$MCP_CODING/mcp   (code graph and coding sessions: add it the same way, name it eri-coding)" ;; esac
# The same MCP steps on every profile: eri-core / eri-mcp serves the Brain MCP in all of them.
MCP_BLOCK="  MCP endpoint   http://localhost:$MCP_BRAIN/mcp   (streamable-http, Bearer token)$_coding
  Token          Dashboard -> Settings -> Memory, access & spaces -> MCP tokens -> new token (shown once, one per client).
                 Then, for example:
                   claude mcp add --transport http eri-brain http://localhost:$MCP_BRAIN/mcp --header \"Authorization: Bearer <token>\"
                 or, in a client that reads a JSON file (.mcp.json, Cursor, Pi):
                   {\"mcpServers\": {\"eri-brain\": {\"type\": \"http\", \"url\": \"http://localhost:$MCP_BRAIN/mcp\",
                                                  \"headers\": {\"Authorization\": \"Bearer <token>\"}}}}
                 Call how_this_brain_works first, then search_memories (docs/guide/authentication.md)."
if [ "$MEMORY" = 1 ]; then
  _docs="not installed (./install.sh --profile memory --with-documents adds the connectors and the folder of notes)"
  has_profile documents && _docs="running (eri-brain-ingest: connectors and ERI_FOLDERS_DIR)"
  cat <<EOF

  Dashboard      http://localhost:$DASH        (memories, documents, search, journal, graph)
$MCP_BLOCK
  REST API       http://127.0.0.1:$API_PORT (loopback only; Authorization: Bearer <token>)
  Documents      $_docs
  Assistant      not installed (this is the memory profile): no chat, agents, tasks or voice.
                 Switch later:  ./install.sh --profile essential
  Status         docker compose ps
  Logs           docker compose logs -f $(map_svcs eri-brain-api eri-mcp)
  Stop / start   docker compose stop   |   ./install.sh  (re-checks everything)
  Settings       .env (secrets: never share it)
  REST auth      ${HARD_STATE:-log}      Images  SB_TAG=$(get_kv "$ENV_FILE" SB_TAG)
  Connector key  $([ -s "${CONNECTOR_SECRETS_DIR:-$ROOT/secrets/connectors}/connector.key" ] && echo "secrets/connectors/connector.key  <- BACK IT UP (lost = stored credentials lost)" || echo "none (credentials stored in clear): ./install.sh --harden")
  Guide          docs/install/memory-profile.md

  Next steps: create a token, plug your AI client in, ask it to remember something.
EOF
  exit "$FAIL"
fi
cat <<EOF

  Open           http://localhost:$DASH        (dashboard and Chat tab)
$MCP_BLOCK
  Status         docker compose ps
  Logs           docker compose logs -f brain-assist
  Stop / start   docker compose stop   |   ./install.sh  (re-checks everything)
  Settings       .env and brain-assist.env (secrets: never share them)
  REST auth      ${HARD_STATE:-log}      Images  SB_TAG=$(get_kv "$ENV_FILE" SB_TAG)
  Connector key  $([ -s "${CONNECTOR_SECRETS_DIR:-$ROOT/secrets/connectors}/connector.key" ] && echo "secrets/connectors/connector.key  <- BACK IT UP (lost = stored credentials lost)" || echo "none (credentials stored in clear): ./install.sh --harden")
  Guide          docs/install/quickstart.md

${MEMORY_NOTE}

  Next steps: ask something in the Chat tab, save a memory, add a task.
  Connect your services (calendar, files…) from Settings in the dashboard.
EOF
exit "$FAIL"
