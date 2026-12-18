# SPDX-License-Identifier: MPL-2.0
# install/lib.sh — .env helpers shared by install.sh and install/harden.sh.
# Sourced, never executed. The caller defines die() and warn().
# Portable on purpose: macOS bash 3.2 and BSD tools (no `sed -i`, no GNU-only flags).

# ── .env helpers (no sed -i: BSD and GNU disagree) ──────────────────────────
# get_kv FILE KEY -> the value, quotes removed; empty when absent
get_kv() {
  [ -f "$1" ] || return 0
  K="$2" awk -F= '
    $1 == ENVIRON["K"] { sub(/^[^=]*=/, ""); v = $0 }
    END { if (v ~ /^'\''.*'\''$/ || v ~ /^".*"$/) v = substr(v, 2, length(v) - 2); printf "%s", v }' "$1"
}
# set_kv FILE KEY VALUE -> replaces the KEY= line, or appends it
set_kv() {
  _f="$1"; _k="$2"; _v="$3"
  # A newline would start a second KEY=VALUE line in the file: a value typed or pasted
  # with one in it could add any variable (COMPOSE_FILE, a token...) to .env.
  case "$_v" in
    *"
"*) die "the value of $_k contains a line break: not supported in $(basename "$_f")" ;;
  esac
  case "$_v" in
    *"'"*) die "the value of $_k contains a single quote: not supported in $(basename "$_f")" ;;
    *[[:space:]\$\#\"\\]*) _v="'$_v'" ;;
  esac
  _tmp="$(mktemp "${_f}.XXXXXX")"
  K="$_k" V="$_v" awk '
    BEGIN { done = 0 }
    index($0, ENVIRON["K"] "=") == 1 { if (!done) print ENVIRON["K"] "=" ENVIRON["V"]; done = 1; next }
    { print }
    END { if (!done) print ENVIRON["K"] "=" ENVIRON["V"] }' "$_f" > "$_tmp"
  chmod 600 "$_tmp"
  mv "$_tmp" "$_f"
}
has_key() { [ -f "$1" ] && grep -q "^$2=" "$1"; }

gen_secret() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex 32
  else od -An -tx1 -N32 /dev/urandom | tr -d ' \n'; fi
}

# resolve_tag PREFIX MODE "SERVICES" -> sets RESOLVE_TAG (the image tag to pin) and RESOLVE_WHY; no subshell, so both survive.
# Installer and checkout must match, so the tag is read from the CHECKOUT:
#   --build     local-<short sha>   (built here from this very tree; nothing pulled)
#   a release   <x.y.z>             when HEAD is exactly a `vX.Y.Z` tag
#   otherwise   sha-<short sha>     only if EVERY image has it (after a merge only
#                                   the changed services get a new sha- tag)
#   else        latest              (offline, private registry, no git): RESOLVE_WHY says why
# Never an older release: its images would not match this compose file.
resolve_tag() {
  _prefix="$1"; _mode="$2"; _svcs="$3"; RESOLVE_WHY=""; RESOLVE_TAG=latest
  _sha="$(git -C "$ROOT" rev-parse --short=7 HEAD 2>/dev/null || true)"
  if [ -z "$_sha" ]; then RESOLVE_WHY="this is not a git checkout"; return 0; fi
  if [ "$_mode" = build ]; then RESOLVE_TAG="local-$_sha"; return 0; fi
  _cands=""
  _exact="$(git -C "$ROOT" describe --tags --exact-match --match 'v[0-9]*' HEAD 2>/dev/null || true)"
  [ -z "$_exact" ] || _cands="${_exact#v}"
  _cands="$_cands sha-$_sha"
  for _t in $_cands; do
    _all=1
    for _s in $_svcs; do
      docker manifest inspect "$_prefix/$_s:$_t" >/dev/null 2>&1 || { _all=0; break; }
    done
    if [ "$_all" = 1 ]; then RESOLVE_TAG="$_t"; return 0; fi
  done
  RESOLVE_WHY="no release or sha-$_sha tag found on $_prefix for every image (offline, private packages, or a commit between releases)"
}

# ── weak or example secrets (SPEC §788) ─────────────────────────────────────
# weak_secret VALUE -> returns 0 and prints WHY when VALUE is not a secret worth the name:
# shorter than 16 characters, a single repeated character, or one of the placeholders that
# end up in a `.env` copied from a tutorial. The generated secrets (64 hex characters) never match.
# bash 3.2 safe: `case` patterns and `tr`, no ${var,,}.
weak_secret() {
  _v="$1"
  _l="$(printf '%s' "$_v" | tr '[:upper:]' '[:lower:]')"
  if [ "${#_v}" -lt 16 ]; then echo "shorter than 16 characters"; return 0; fi
  case "$_l" in
    *changeme*|*change-me*|*change_me*|*replace*|*example*|*placeholder*|*dummy*|*your-*|*your_*|*insert*|*password*|*passw0rd*|*secret*|*"<"*|*">"*|*xxxx*|*1234567*|*abcdef*|*qwerty*|*todo*|*test-*|*test_*|*sample*)
      echo "looks like a placeholder"; return 0 ;;
  esac
  if awk -v s="$_v" 'BEGIN { c = substr(s, 1, 1); for (i = 2; i <= length(s); i++) if (substr(s, i, 1) != c) exit 1; exit 0 }'; then
    echo "one repeated character"; return 0
  fi
  return 1
}

# check_weak_secrets ENV_FILE FIRST_DB -> dies on a weak internal secret, with the rotation steps.
# POSTGRES_PASSWORD of an EXISTING database is only a warning: changing .env alone would lock
# eri-brain-api out of it, so the person has to rotate it deliberately.
# ERI_ALLOW_WEAK_SECRETS=1 downgrades everything to a warning (throw-away test stacks).
check_weak_secrets() {
  _env="$1"; _first="$2"; _bad=0
  for _k in POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN BRAIN_PROXY_SECRET ASSIST_PROXY_SECRET ASSIST_INTERNAL_TOKEN; do
    _val="$(get_kv "$_env" "$_k")"
    [ -n "$_val" ] || continue
    if _why="$(weak_secret "$_val")"; then
      if [ "$_k" = POSTGRES_PASSWORD ] && [ "$_first" = 0 ]; then
        warn "$_k is $_why (the database already exists, so it was not refused). Rotate it: docker compose exec postgres psql -U \"\$POSTGRES_USER\" -c \"ALTER ROLE \$POSTGRES_USER PASSWORD '<new>'\", THEN set the same value in .env and run ./install.sh. Editing .env alone breaks the connection."
      elif [ "${ERI_ALLOW_WEAK_SECRETS:-0}" = 1 ]; then
        warn "$_k is $_why (ERI_ALLOW_WEAK_SECRETS=1: kept)."
      else
        echo "    !!  $_k in .env is $_why." >&2
        _bad=1
      fi
    fi
  done
  if [ "$_bad" = 1 ]; then
    die "refusing to start with example or weak secrets. Delete the line(s) above from .env and run ./install.sh again: it generates a strong value. For BRAIN_REST_TOKEN on a stack that is already running, run ./install.sh --harden afterwards so the new token is registered (otherwise REST auth in enforce blocks the containers' own traffic). Throw-away test stack only: ERI_ALLOW_WEAK_SECRETS=1."
  fi
}

# ── the four MCP containers that became `eri-mcp` ───────────────────────────
# An install made before the merge has eri-brain-mcp (and maybe eri-coding-mcp, brain-mcp-oauth, coding-mcp-oauth) running
# on the host ports 8767/8768/8777/8778 that eri-mcp now publishes. Left alone they make `up` fail with "port is already
# allocated", and they are orphans: `compose ps --services` lists them and `compose pull/up <name>` then says "no such service".
# retire_old_mcp_containers PROJECT: stops and removes THIS project's containers of those four services (by compose label,
# never by name pattern), and sets OLD_CODING_MCP=1 when the coding one was running (the person used it: keep serving it).
retire_old_mcp_containers() {
  _p="$1"; OLD_CODING_MCP=0; OLD_MCP_RETIRED=""
  for _s in eri-brain-mcp eri-coding-mcp brain-mcp-oauth coding-mcp-oauth; do
    _ids="$(docker ps -aq --filter "label=com.docker.compose.project=$_p" --filter "label=com.docker.compose.service=$_s" 2>/dev/null || true)"
    [ -n "$_ids" ] || continue
    if [ "$_s" = eri-coding-mcp ] && [ -n "$(docker ps -q --filter "label=com.docker.compose.project=$_p" --filter "label=com.docker.compose.service=$_s" 2>/dev/null)" ]; then
      OLD_CODING_MCP=1
    fi
    # shellcheck disable=SC2086
    docker stop $_ids >/dev/null 2>&1 || true
    # shellcheck disable=SC2086
    docker rm $_ids >/dev/null 2>&1 || true
    OLD_MCP_RETIRED="$OLD_MCP_RETIRED $_s"
  done
}

# keep_known_services "a b c" -> the words that are services of the current compose configuration
keep_known_services() {
  _known="$(docker compose config --services 2>/dev/null | tr '\n' ' ')"
  [ -n "$_known" ] || { echo "$1"; return 0; }
  _out=""
  for _s in $1; do case " $_known " in *" $_s "*) _out="$_out $_s" ;; esac; done
  echo "${_out# }"
}

# modules_without_memory LIST -> the ERI_MODULES list of a memory install turned into an essential one: `memory` removed,
# and `assist` added when something else is left (a list without `assist` would hide the assistant that now runs).
modules_without_memory() {
  _l="$(printf '%s' "$1" | tr ';' ',' | tr ' ' ',' | tr -s ',' | tr 'A-Z' 'a-z')"
  _out=""
  _oldifs="$IFS"; IFS=','
  for _w in $_l; do
    case "$_w" in ""|memory) ;; *) _out="${_out:+$_out,}$_w" ;; esac
  done
  IFS="$_oldifs"
  case "$_out" in ""|all) echo "" ;; *",assist,"*|"assist,"*|*",assist"|assist) echo "$_out" ;; *) echo "$_out,assist" ;; esac
}

# ── topology: which compose service runs a role ─────────────────────────────────────────────────────────────
# `.env` says (ERI_TOPOLOGY=core|split; absent = split, what every install made before the core image has). In the core
# topology the services eri-brain-api, eri-rag-api, eri-brain-dashboard and eri-mcp are ROLES of one container, `eri-core`
# (`eri-core-mcp` for the MCP when docker-compose.core-mcp.yml is in COMPOSE_FILE). The scripts keep speaking in the old names
# (they are the names of the roles, the names on the network, and the names in the docs); this is the one place that says where
# they run. Callers set ENV_FILE.
svc_of() { # NAME -> the compose service to exec into / inspect
  [ "$(get_kv "${ENV_FILE:-.env}" ERI_TOPOLOGY)" = core ] || { echo "$1"; return 0; }
  case "$1" in
    eri-brain-api|eri-rag-api|eri-brain-dashboard) echo eri-core ;;
    eri-mcp)
      case ":$(get_kv "${ENV_FILE:-.env}" COMPOSE_FILE):" in *":docker-compose.core-mcp.yml:"*) echo eri-core-mcp ;; *) echo eri-core ;; esac ;;
    *) echo "$1" ;;
  esac
}
map_svcs() { # NAMES... -> the services that run them, each once, in order
  _out=""
  for _s in "$@"; do
    _m="$(svc_of "$_s")"
    case " $_out " in *" $_m "*) ;; *) _out="${_out:+$_out }$_m" ;; esac
  done
  echo "$_out"
}

# http_ok SERVICE URL: GET from inside the container that runs SERVICE's role (the dashboard image has wget, the core image has curl).
# Callers define compose().
http_ok() {
  compose exec -T "$(svc_of "$1")" sh -c 'wget -q -O /dev/null "$0" 2>/dev/null || curl -fsS -o /dev/null "$0"' "$2"
}
