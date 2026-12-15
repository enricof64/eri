#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# ============================================================================
#  verify.sh — status of the Second Brain identity chain
#
#  READ-ONLY. Writes no files, restarts no containers, does not touch the
#  database. Uses only GET/HEAD and inspection commands (docker inspect, and
#  docker exec of `cat`/`printenv` only).
#
#  Works both before and after activation and states where we stand:
#    STATE A  — pre-activation: identity off, the admin token rules
#    STATE B  — identity active and forgery does not pass
#    STATE !! — identity active BUT forgeable: authentication bypass
#
#  Usage:  bash docs/identity/verify.sh
# ============================================================================
set -u

DASH=${DASH:-http://192.0.2.10:8769}
API=${API:-http://192.0.2.10:8050}
AUTH=${AUTH:-http://192.0.2.10:4180}
PUB=${PUB:-https://brain.example.org}
ADMIN_EMAIL=${ADMIN_EMAIL:-owner@example.com}
OTHER_EMAIL=${OTHER_EMAIL:-second@example.com}

ok()   { printf '  \033[32m[ok]\033[0m   %s\n' "$*"; }
bad()  { printf '  \033[31m[!!]\033[0m   %s\n' "$*"; }
warn() { printf '  \033[33m[..]\033[0m   %s\n' "$*"; }
info() { printf '         %s\n' "$*"; }
hdr()  { printf '\n\033[1m%s\033[0m\n' "$*"; }

# jq is handy but not mandatory: fall back to grep/sed.
field() { # field <json> <key>
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$1" | jq -r --arg k "$2" '.[$k] // empty' 2>/dev/null
  else
    printf '%s' "$1" | sed -n "s/.*\"$2\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p"
  fi
}
boolfield() {
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$1" | jq -r --arg k "$2" '.[$k] // empty' 2>/dev/null
  else
    printf '%s' "$1" | sed -n "s/.*\"$2\"[[:space:]]*:[[:space:]]*\([a-z]*\).*/\1/p"
  fi
}

echo "==============================================================="
echo " Second Brain — identity chain — $(date '+%Y-%m-%d %H:%M:%S')"
echo "==============================================================="

# ── 1. Does nginx propagate or overwrite? ─────────────────────────────────────────
hdr "1. eri-brain-dashboard — does nginx propagate the client's X-Forwarded-* headers?"
NGINX_PROP=unknown
if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx eri-brain-dashboard; then
  # RENDERED config inside the container: it is the one nginx is really
  # using, not the template on disk (envsubst runs at startup).
  CONF=$(docker exec eri-brain-dashboard cat /etc/nginx/nginx.conf 2>/dev/null)
  if [ -z "$CONF" ]; then
    warn "config not readable"
  elif printf '%s' "$CONF" | grep -q 'X-Forwarded-Email[[:space:]]*\$http_x_forwarded_email'; then
    NGINX_PROP=yes
    bad "PROPAGATES: 'proxy_set_header X-Forwarded-Email \$http_x_forwarded_email'"
    info "the browser's header is copied through to eri-brain-api"
  elif printf '%s' "$CONF" | grep -q 'X-Forwarded-Email[[:space:]]*\$brain_identity_email'; then
    NGINX_PROP=no
    ok "OVERWRITES: identity taken from the \$brain_identity_email map"
    if printf '%s' "$CONF" | grep -q 'listen[[:space:]]*8770'; then
      ok "internal port 8770 listening (separate authenticated path)"
    else
      warn "map present but no 'listen 8770': identity always empty"
    fi
  else
    NGINX_PROP=no
    ok "no line copies X-Forwarded-Email"
    warn "nor one that sets it: check the file by hand"
  fi
  # Identity headers explicitly cleared?
  N=$(printf '%s' "$CONF" | grep -c 'proxy_set_header X-Auth-Request-[A-Za-z-]*[[:space:]]*""')
  [ "$N" -gt 0 ] && ok "X-Auth-Request-* cleared in $N places" \
                 || warn "X-Auth-Request-* never cleared (nginx forwards them by default)"
else
  warn "container eri-brain-dashboard not reachable via docker — section skipped"
fi

# ── 2. eri-brain-api: does it trust the header? ───────────────────────────────────────
hdr "2. eri-brain-api — BRAIN_TRUST_IDENTITY_HEADER"
TRUST=unknown
if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx eri-brain-api; then
  TRUST=$(docker exec eri-brain-api printenv BRAIN_TRUST_IDENTITY_HEADER 2>/dev/null)
  TRUST=${TRUST:-0}
  RMODE=$(docker exec eri-brain-api printenv REST_AUTH_MODE 2>/dev/null)
  case "$(printf '%s' "$TRUST" | tr 'A-Z' 'a-z')" in
    1|true|yes|si|sì|on) ok  "BRAIN_TRUST_IDENTITY_HEADER=$TRUST — identity ACTIVE"; TRUST=1 ;;
    *)                   info "BRAIN_TRUST_IDENTITY_HEADER=$TRUST — identity OFF"; TRUST=0 ;;
  esac
  info "REST_AUTH_MODE=${RMODE:-<not set, default log>}"
else
  warn "container eri-brain-api not reachable via docker"
fi

# ── 3. Who the actor is ─────────────────────────────────────────────────
hdr "3. /v1/me — who appears to be calling"
ME=$(curl -s --max-time 10 "$DASH/api/v1/me")
CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$DASH/api/v1/me")
VIA=$(field "$ME" via); UID_=$(field "$ME" user_id); ADM=$(boolfield "$ME" is_admin)
EMAIL=$(field "$ME" email)
info "LAN $DASH/api/v1/me -> HTTP $CODE"
if [ "$CODE" = "200" ]; then
  ok "actor: user_id=$UID_  via=$VIA  is_admin=$ADM  email='${EMAIL}'"
  [ "$VIA" = "admin-token" ] && info "expected on the LAN: 8769 produces no identity, the token decides"
else
  warn "unexpected response: $ME"
fi
CODE_API=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$API/v1/me")
if [ "$CODE_API" = "401" ] || [ "$CODE_API" = "403" ]; then
  ok "eri-brain-api direct ($API/v1/me) -> HTTP $CODE_API (bearer required)"
else
  bad "eri-brain-api direct -> HTTP $CODE_API: reachable without a token from the LAN"
  info "with identity on, this path bypasses nginx entirely"
fi

# ── 4. Header forgery ───────────────────────────────────────────
hdr "4. Forgery test — X-Forwarded-Email sent by the client (GET)"
FORGE_ADMIN=$(curl -s --max-time 10 -H "X-Forwarded-Email: $ADMIN_EMAIL" "$DASH/api/v1/me")
FORGE_OTHER=$(curl -s --max-time 10 -H "X-Forwarded-Email: $OTHER_EMAIL" "$DASH/api/v1/me")
C_ADMIN=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "X-Forwarded-Email: $ADMIN_EMAIL" "$DASH/api/v1/me")
C_OTHER=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "X-Forwarded-Email: $OTHER_EMAIL" "$DASH/api/v1/me")
V_ADMIN=$(field "$FORGE_ADMIN" via); U_OTHER=$(field "$FORGE_OTHER" user_id); V_OTHER=$(field "$FORGE_OTHER" via)
info "forging <$ADMIN_EMAIL> -> HTTP $C_ADMIN  via=$V_ADMIN"
info "forging <$OTHER_EMAIL> -> HTTP $C_OTHER  via=$V_OTHER user_id=$U_OTHER"
FORGERY=no
if [ "$V_ADMIN" = "oidc" ] || [ "$V_OTHER" = "oidc" ]; then
  FORGERY=yes
  bad "ACCEPTED: a client on the LAN chooses its own identity"
elif [ "$C_OTHER" = "403" ] && [ "$TRUST" = "1" ]; then
  FORGERY=partial
  bad "the header is READ (403 'nessun utente corrisponde') but the email is not in the registry"
  info "it means propagation is still open: with a valid email it would pass"
elif [ "$TRUST" = "1" ]; then
  ok "REJECTED: forgery does not change the actor"
elif [ "$NGINX_PROP" = "yes" ]; then
  warn "INCONCLUSIVE: with BRAIN_TRUST_IDENTITY_HEADER=0 eri-brain-api does not read"
  info "the header either, so the 'via=admin-token' outcome does not prove nginx"
  info "blocks it — and indeed section 1 says it propagates it. This test"
  info "becomes meaningful only with BRAIN_TRUST_IDENTITY_HEADER=1 (docs/deploy/oidc.md §5)."
else
  ok "no effect (identity off and nginx already overwrites)"
fi
# Underscore variant: nginx drops it if underscores_in_headers is off.
C_US=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "X_Forwarded_Email: $ADMIN_EMAIL" "$DASH/api/v1/me")
info "variant 'X_Forwarded_Email' (underscore) -> HTTP $C_US"

# ── 5. GHSA-7x63-xv5r-3p2x — X-Forwarded-Uri smuggling ───────────────────
hdr "5. brain-auth — bypass GHSA-7x63-xv5r-3p2x (oauth2-proxy 7.5.0–7.15.1)"
VER=$(docker inspect brain-auth --format '{{.Config.Image}}' 2>/dev/null)
info "image: ${VER:-unknown}"
SKIP=$(docker inspect brain-auth --format '{{json .Config.Cmd}}' 2>/dev/null | grep -c 'skip-auth-route')
UPS=$(docker inspect brain-auth --format '{{json .Config.Cmd}}' 2>/dev/null \
      | tr ',' '\n' | sed -n 's/.*--upstream=\([^"]*\).*/\1/p')
info "upstream: ${UPS:-unknown}   (expected after step 4: eri-brain-dashboard:8770)"
[ "$SKIP" -gt 0 ] && info "--skip-auth-route present: advisory precondition met"
SMUG=no
for TARGET in "$AUTH" "$PUB"; do
  BASE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$TARGET/api/v1/me")
  SMUGC=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H 'X-Forwarded-Uri: /sw.js' "$TARGET/api/v1/me")
  if [ "$SMUGC" = "200" ] && [ "$BASE" != "200" ]; then
    SMUG=yes
    bad "$TARGET : without header HTTP $BASE, with 'X-Forwarded-Uri: /sw.js' HTTP $SMUGC"
  else
    ok "$TARGET : without header HTTP $BASE, with smuggling HTTP $SMUGC"
  fi
done

# ── Verdict ────────────────────────────────────────────────────────────────
hdr "VERDICT"
if [ "$TRUST" = "1" ] && [ "$FORGERY" != "no" ]; then
  bad "STATE !! — identity ACTIVE and forgeable: authentication bypass."
  info "action: fix nginx (overwrite X-Forwarded-*), or immediately set"
  info "BRAIN_TRUST_IDENTITY_HEADER=0 again (see docs/deploy/oidc.md §5)"
elif [ "$TRUST" = "1" ]; then
  ok  "STATE B — identity ACTIVE, forgery rejected."
  info "expected: from brain.example.org /v1/me must answer via=oidc with the OIDC email."
else
  info "STATE A — pre-activation: identity off, X-Admin-Token rules."
  if [ "$NGINX_PROP" = "yes" ]; then
    warn "LATENT defect: nginx still propagates the client's header."
    info "harmless now, a total bypass the moment identity is switched on."
    info "-> fix nginx BEFORE activating identity (docs/deploy/oidc.md §5)."
  else
    ok "nginx already fixed: identity can be activated (docs/deploy/oidc.md §5)."
  fi
fi
if [ "$SMUG" = "yes" ]; then
  bad "INDEPENDENT AND URGENT: GHSA-7x63-xv5r-3p2x exploitable -> docs/deploy/reverse-proxy.md §6.2."
fi
echo
