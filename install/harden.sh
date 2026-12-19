#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ─────────────────────────────────────────────────────────────────────────────
# install/harden.sh — the two hardening steps of a fresh install (and how an
# existing install adopts them). install.sh runs them for you; by hand:
#
#   ./install.sh --harden              (the same, on a stack that is running)
#   bash install/harden.sh key  [fresh|adopt]
#   bash install/harden.sh auth
#
# key    creates the connector encryption key (random, mode 600, in
#        ./secrets/connectors, mounted read-only into eri-brain-api) and tells .env to
#        use it. NEVER overwrites or regenerates a key: a lost key means every
#        stored connector credential is gone.
#          fresh  new install: CONNECTOR_ENCRYPTION=required (eri-brain-api refuses to
#                 start without the key, instead of storing secrets in clear)
#          adopt  existing install: CONNECTOR_ENCRYPTION=warn; encrypt what is
#                 already stored with the commands in docs/deploy/backup-restore.md §6.2
#
# auth   two phases. Phase 1 is how the stack starts: REST_AUTH_MODE=log (the
#        bearer token is checked, a missing one only logs). This is phase 2:
#          1. makes BRAIN_REST_TOKEN a real row of mcp_tokens (`internal-services`,
#             scope all, no expiry): the token every container presents to the
#             others. eri-brain-api also registers it at start-up (tokens.py,
#             register_service_token), so this step is a belt-and-braces check;
#          2. checks it against /v1/mcp-tokens/verify;
#          3. sets REST_AUTH_MODE=enforce, recreates eri-brain-api and eri-rag-api;
#          4. probes with real requests: no token = 401, service token = 200,
#             the dashboard proxy, brain-assist, the memory write/search/delete;
#          5. any probe fails -> back to REST_AUTH_MODE=log, services recreated,
#             exit 1. The minted token stays: it works in both modes.
#
# Test only: ERI_HARDEN_TEST_FAIL=1 makes the probes fail on purpose, to prove
# the rollback (install-smoke does this once).
#
# Portable on purpose: macOS bash 3.2 and BSD tools.
# ─────────────────────────────────────────────────────────────────────────────
set -eu
set -o pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
ENV_FILE="$ROOT/.env"
TOKEN_PY="$ROOT/install/harden_token.py"
SMOKE="$ROOT/install/smoke.py"
KEY_IN_CONTAINER=/run/secrets/connectors/connector.key
WAIT_S="${ERI_HARDEN_WAIT:-300}"

if [ -t 1 ]; then B=$(printf '\033[1m'); G=$(printf '\033[32m'); Y=$(printf '\033[33m'); R=$(printf '\033[31m'); N=$(printf '\033[0m')
else B=; G=; Y=; R=; N=; fi
say()  { echo "    $*"; }
ok()   { echo "    ${G}ok${N}  $*"; }
warn() { echo "    ${Y}!!${N}  $*"; }
die()  { echo; echo "${R}STOP:${N} $*" >&2; exit 1; }
# shellcheck source=install/lib.sh
. "$ROOT/install/lib.sh"
compose() { docker compose "$@"; }

[ -f "$ENV_FILE" ] || die ".env is missing: run ./install.sh first."

# ── connector key ───────────────────────────────────────────────────────────
KEY_DIR="${CONNECTOR_SECRETS_DIR:-$(get_kv "$ENV_FILE" CONNECTOR_SECRETS_DIR)}"
KEY_DIR="${KEY_DIR:-$ROOT/secrets/connectors}"
case "$KEY_DIR" in /*) ;; *) KEY_DIR="$ROOT/${KEY_DIR#./}" ;; esac
KEY_FILE="$KEY_DIR/connector.key"

cmd_key() {
  mode="${1:-fresh}"
  case "$mode" in fresh|adopt) ;; *) die "key: 'fresh' or 'adopt', not '$mode'." ;; esac
  conf="$(get_kv "$ENV_FILE" CONNECTOR_KEY_FILE)"
  if [ -n "$conf" ]; then
    # Already configured. If it is the mounted path, the file MUST be there:
    # starting without it would be the silent plaintext this step exists to prevent,
    # and generating a new one would orphan everything sealed with the old.
    if [ "$conf" = "$KEY_IN_CONTAINER" ] && [ ! -s "$KEY_FILE" ]; then
      die "CONNECTOR_KEY_FILE is set in .env but $KEY_FILE is missing or empty. Restore it from your backup. Do NOT generate a new one: the credentials already stored are readable only with the old key."
    fi
    [ "$conf" = "$KEY_IN_CONTAINER" ] && check_key_perms
    ok "connector key: already configured (CONNECTOR_KEY_FILE)"
    return 0
  fi
  if [ -s "$KEY_FILE" ]; then
    check_key_perms
    ok "connector key: using the existing $KEY_FILE (never overwritten)"
  else
    old_umask="$(umask)"; umask 077
    mkdir -p "$KEY_DIR"; chmod 700 "$KEY_DIR"
    if command -v openssl >/dev/null 2>&1; then raw="$(openssl rand -base64 32)"
    else raw="$(head -c 32 /dev/urandom | base64)"; fi
    raw="$(printf '%s' "$raw" | tr -d '\r\n' | tr '+/' '-_')"
    [ "${#raw}" -eq 44 ] || die "could not generate the connector key (got ${#raw} characters instead of 44)."
    tmp="$(mktemp "$KEY_DIR/.key.XXXXXX")"
    printf 'k1:%s\n' "$raw" > "$tmp"; raw=""
    chmod 600 "$tmp"; mv "$tmp" "$KEY_FILE"
    umask "$old_umask"
    ok "connector key generated: $KEY_FILE (mode 600, never printed)"
  fi
  set_kv "$ENV_FILE" CONNECTOR_KEY_FILE "$KEY_IN_CONTAINER"
  if [ "$mode" = fresh ]; then
    set_kv "$ENV_FILE" CONNECTOR_ENCRYPTION required
  else
    has_key "$ENV_FILE" CONNECTOR_ENCRYPTION || set_kv "$ENV_FILE" CONNECTOR_ENCRYPTION warn
    warn "existing install: from now on new connector secrets are encrypted; the ones already stored stay in clear until you run the migration (docs/deploy/backup-restore.md §6.2: back up the database first). Then set CONNECTOR_ENCRYPTION=required."
  fi
  echo
  echo "    ${Y}${B}BACK UP $KEY_FILE NOW.${N}"
  echo "    ${Y}If it is lost, every stored connector credential (tokens, passwords of the${N}"
  echo "    ${Y}connected modules) is unrecoverable: you re-enter them. Keep a copy outside${N}"
  echo "    ${Y}this machine and NOT next to the database dump (docs/deploy/backup-restore.md §6.1).${N}"
  echo
}

check_key_perms() {
  # world/group-accessible key: tighten it, say so.
  # (find -perm -077 would match only when ALL six bits are set: not what we want)
  case "$(ls -ld "$KEY_FILE" | cut -c5-10)" in
    ------) ;;
    *) chmod 600 "$KEY_FILE"; warn "the connector key was readable by others: mode set to 600." ;;
  esac
  case "$(ls -ld "$KEY_DIR" | cut -c5-10)" in ------) ;; *) chmod 700 "$KEY_DIR" ;; esac
}

# ── auth ────────────────────────────────────────────────────────────────────
svc_exec() { # service script command   (the service is a role name: svc_of says where it runs)
  compose exec -T "$(svc_of "$1")" python - "$3" < "$2"
}

wait_healthy() { # services...   (role names: each container is waited for once)
  # shellcheck disable=SC2046
  set -- $(map_svcs "$@")
  deadline=$(( $(date +%s) + WAIT_S ))
  while :; do
    pending=""
    for s in "$@"; do
      cid="$(compose ps -q "$s" 2>/dev/null | head -1)"
      [ -n "$cid" ] || { pending="$pending $s"; continue; }
      st="$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null || echo "gone none")"
      case "$st" in "running healthy"|"running none") ;; *) pending="$pending $s" ;; esac
    done
    [ -z "$pending" ] && return 0
    if [ "$(date +%s)" -ge "$deadline" ]; then warn "not healthy after ${WAIT_S}s:$pending"; return 1; fi
    sleep 5
  done
}

effective_mode() { # service -> the mode the process really runs with
  compose exec -T "$(svc_of "$1")" printenv REST_AUTH_MODE 2>/dev/null | tr -d '\r\n'
}

# is_running SERVICE -> 0 when it is in $RUNNING (set by cmd_auth). A stack without the assistant (`--profile memory`)
# has no brain-assist: asking it anything would roll a healthy install back to `log` forever.
is_running() { case " ${RUNNING:-} " in *" $(svc_of "$1") "*) return 0 ;; *) return 1 ;; esac; }

# the services of the core that this stack runs and that must be healthy after a change
core_running() {
  out=""
  for s in eri-brain-api eri-rag-api brain-assist eri-brain-dashboard eri-mcp; do
    is_running "$s" && out="$out $s"
  done
  echo "$out"
}

# Real requests. Prints one line per probe. Non-zero if any fails.
run_probes() {
  rc=0
  for pair in "eri-brain-api:probe-mem0" "eri-brain-api:probe-rag" "brain-assist:probe-peer" "eri-mcp:probe-mcp"; do
    svc="${pair%%:*}"; cmd="${pair#*:}"
    is_running "$svc" || { echo "      skip $cmd: $svc is not part of this install"; continue; }
    svc_exec "$svc" "$TOKEN_PY" "$cmd" 2>&1 | sed 's/^/      /' || rc=1
  done
  m="$(effective_mode eri-brain-api)"; r="$(effective_mode eri-rag-api)"
  if [ "$m" = enforce ] && [ "$r" = enforce ]; then echo "      ok   REST_AUTH_MODE inside the containers: eri-brain-api=$m eri-rag-api=$r"
  else echo "      FAIL REST_AUTH_MODE inside the containers: eri-brain-api=${m:-?} eri-rag-api=${r:-?} (wanted enforce)"; rc=1; fi
  # The dashboard proxy: what your browser does. nginx adds the service token.
  puser="$(get_kv "$ENV_FILE" BRAIN_DEFAULT_USER)"; puser="${puser:-owner}"
  for p in "/api/v1/stats?user_id=$puser" /rag/sources; do
    if http_ok eri-brain-dashboard "http://127.0.0.1:8769$p"; then echo "      ok   dashboard proxy $p"
    else echo "      FAIL dashboard proxy $p"; rc=1; fi
  done
  out="$(compose exec -T "$(svc_of eri-brain-api)" python - memory < "$SMOKE" 2>&1 | tail -1)" || true
  case "$out" in ok*) echo "      ok   ${out#ok }" ;; *) echo "      FAIL $out"; rc=1 ;; esac
  if [ "${ERI_HARDEN_TEST_FAIL:-}" = 1 ]; then echo "      FAIL (ERI_HARDEN_TEST_FAIL: failure injected on purpose)"; rc=1; fi
  return "$rc"
}

set_mode_and_recreate() { # log|enforce
  set_kv "$ENV_FILE" REST_AUTH_MODE "$1"
  # shellcheck disable=SC2046
  compose up -d --force-recreate $(map_svcs eri-brain-api eri-rag-api) >/dev/null
  wait_healthy eri-brain-api eri-rag-api
}

cmd_auth() {
  [ -n "$(compose ps -q "$(svc_of eri-brain-api)" 2>/dev/null | head -1)" ] || die "the stack is not running: ./install.sh first."
  [ -z "${REST_AUTH_MODE:-}" ] || die "REST_AUTH_MODE is exported in your shell and would override .env for docker compose: unset it and run again."
  prev="$(get_kv "$ENV_FILE" REST_AUTH_MODE)"; prev="${prev:-log}"
  [ "$prev" != off ] || warn "REST_AUTH_MODE was 'off' in .env (no checks at all); the rollback target is 'log'."
  [ "$prev" = off ] && prev=log
  cur="$(effective_mode eri-brain-api)"
  # Only what is running now: a bare `up -d` would also start the services of the
  # full stack that this install never started (or that the operator stopped).
  RUNNING="$(keep_known_services "$(compose ps --services --status running | tr '\n' ' ')")"
  [ -n "$RUNNING" ] || die "no service is running."

  # 1-2. the service token
  if svc_exec eri-brain-api "$TOKEN_PY" verify >/dev/null 2>&1; then
    ok "service token: BRAIN_REST_TOKEN is already a valid row of mcp_tokens"
  else
    [ "$cur" != enforce ] || die "REST_AUTH_MODE is already enforce and the service token is not registered: nothing can mint one through the API. Set REST_AUTH_MODE=log in .env, recreate eri-brain-api, run this again."
    say "registering the service token (internal-services, scope all, no expiry)…"
    old_umask="$(umask)"; umask 077
    rm -f "$ENV_FILE.pre-harden"   # cp onto an existing file keeps ITS mode, whatever the umask
    cp "$ENV_FILE" "$ENV_FILE.pre-harden"
    umask "$old_umask"
    new="$(svc_exec eri-brain-api "$TOKEN_PY" mint | tr -d '\r\n')" \
      || die "could not create the service token (see above). If 'internal-services' already exists, revoke it in the dashboard (Connect → tokens) and run this again. .env is untouched."
    case "$new" in sbmcp_*) ;; *) die "unexpected answer while creating the service token." ;; esac
    set_kv "$ENV_FILE" BRAIN_REST_TOKEN "$new"; new=""
    ok "BRAIN_REST_TOKEN replaced in .env by the registered token (the old one never was)"
    warn "anything OUTSIDE this compose project that holds the old BRAIN_REST_TOKEN (host cron scripts, session hooks, another compose file) now gets 401: give it the new value from .env. Never revoke the token internal-services from the dashboard: every internal call would answer 401 (recovery: REST_AUTH_MODE=log, ./install.sh --harden)."
    say "recreating the services that carry it…"
    # shellcheck disable=SC2086
    compose up -d $RUNNING >/dev/null || die "docker compose up failed after the token change (.env.pre-harden has the previous .env)."
    # shellcheck disable=SC2046
    wait_healthy $(core_running) || die "services not healthy after the token change (.env.pre-harden has the previous .env)."
    svc_exec eri-brain-api "$TOKEN_PY" verify >/dev/null 2>&1 || die "the new token does not verify: .env.pre-harden has the previous .env."
    ok "service token verified against /v1/mcp-tokens/verify (valid, scope all, no expiry)"
  fi

  # 3. flip
  say "REST_AUTH_MODE=enforce: recreating eri-brain-api and eri-rag-api…"
  if ! set_mode_and_recreate enforce; then
    warn "the services did not come back healthy in enforce: rolling back."
    set_mode_and_recreate "$prev" || true
    die "rolled back to REST_AUTH_MODE=$prev; auth is NOT hardened. docker compose logs eri-brain-api"
  fi

  # 4. probe
  say "probing with real requests:"
  if run_probes; then
    rm -f "$ENV_FILE.pre-harden"
    ok "REST auth is ENFORCED: no token = 401, internal traffic passes with the service token"
    return 0
  fi
  # 5. rollback
  warn "a probe failed: back to REST_AUTH_MODE=$prev"
  set_mode_and_recreate "$prev" || warn "the services are not healthy after the rollback: docker compose ps"
  echo
  echo "${R}${B}REST auth is NOT enforced${N}: the stack stays in REST_AUTH_MODE=$prev (a missing token only logs)."
  echo "The service token stays registered. Fix what the probes reported, then ./install.sh --harden"
  return 1
}

case "${1:-}" in
  key) shift; cmd_key "$@" ;;
  auth) cmd_auth ;;
  *) echo "usage: bash install/harden.sh key [fresh|adopt] | auth" >&2; exit 2 ;;
esac
