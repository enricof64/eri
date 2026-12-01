#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# ============================================================================
#  verify.sh — stato della catena di identità del Second Brain
#
#  SOLA LETTURA. Non scrive file, non riavvia container, non tocca il database.
#  Usa esclusivamente GET/HEAD e comandi di ispezione (docker inspect, e
#  docker exec di soli `cat`/`printenv`).
#
#  Funziona sia prima sia dopo l'attivazione e dichiara a che punto siamo:
#    STATO A  — pre-attivazione: identità spenta, il token admin comanda
#    STATO B  — identità attiva e la falsificazione non passa
#    STATO !! — identità attiva MA falsificabile: bypass di autenticazione
#
#  Uso:  bash docs/identity/verify.sh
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

# jq è comodo ma non obbligatorio: fallback su grep/sed.
field() { # field <json> <chiave>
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
echo " Second Brain — catena di identità — $(date '+%Y-%m-%d %H:%M:%S')"
echo "==============================================================="

# ── 1. nginx propaga o sovrascrive? ─────────────────────────────────────────
hdr "1. mem0-dashboard — nginx propaga gli X-Forwarded-* del client?"
NGINX_PROP=sconosciuto
if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx mem0-dashboard; then
  # Config RENDERIZZATA dentro al container: è quella che nginx sta usando
  # davvero, non il template sul disco (envsubst gira all'avvio).
  CONF=$(docker exec mem0-dashboard cat /etc/nginx/nginx.conf 2>/dev/null)
  if [ -z "$CONF" ]; then
    warn "config non leggibile"
  elif printf '%s' "$CONF" | grep -q 'X-Forwarded-Email[[:space:]]*\$http_x_forwarded_email'; then
    NGINX_PROP=si
    bad "PROPAGA: 'proxy_set_header X-Forwarded-Email \$http_x_forwarded_email'"
    info "l'header del browser viene ricopiato verso mem0-api"
  elif printf '%s' "$CONF" | grep -q 'X-Forwarded-Email[[:space:]]*\$brain_identity_email'; then
    NGINX_PROP=no
    ok "SOVRASCRIVE: identità presa dalla map \$brain_identity_email"
    if printf '%s' "$CONF" | grep -q 'listen[[:space:]]*8770'; then
      ok "porta interna 8770 in ascolto (percorso autenticato separato)"
    else
      warn "map presente ma nessun 'listen 8770': identità sempre vuota"
    fi
  else
    NGINX_PROP=no
    ok "nessuna riga che ricopia X-Forwarded-Email"
    warn "nemmeno una che la imposti: verificare a mano il file"
  fi
  # Header di identità cancellati esplicitamente?
  N=$(printf '%s' "$CONF" | grep -c 'proxy_set_header X-Auth-Request-[A-Za-z-]*[[:space:]]*""')
  [ "$N" -gt 0 ] && ok "X-Auth-Request-* azzerati in $N punti" \
                 || warn "X-Auth-Request-* mai azzerati (nginx li inoltra per default)"
else
  warn "container mem0-dashboard non raggiungibile via docker — sezione saltata"
fi

# ── 2. mem0-api: si fida dell'header? ───────────────────────────────────────
hdr "2. mem0-api — BRAIN_TRUST_IDENTITY_HEADER"
TRUST=sconosciuto
if command -v docker >/dev/null 2>&1 && docker ps --format '{{.Names}}' 2>/dev/null | grep -qx mem0-api; then
  TRUST=$(docker exec mem0-api printenv BRAIN_TRUST_IDENTITY_HEADER 2>/dev/null)
  TRUST=${TRUST:-0}
  RMODE=$(docker exec mem0-api printenv REST_AUTH_MODE 2>/dev/null)
  case "$(printf '%s' "$TRUST" | tr 'A-Z' 'a-z')" in
    1|true|yes|si|sì|on) ok  "BRAIN_TRUST_IDENTITY_HEADER=$TRUST — identità ATTIVA"; TRUST=1 ;;
    *)                   info "BRAIN_TRUST_IDENTITY_HEADER=$TRUST — identità SPENTA"; TRUST=0 ;;
  esac
  info "REST_AUTH_MODE=${RMODE:-<non impostato, default log>}"
else
  warn "container mem0-api non raggiungibile via docker"
fi

# ── 3. Chi risulta l'attore ─────────────────────────────────────────────────
hdr "3. /v1/me — chi risulta chiamare"
ME=$(curl -s --max-time 10 "$DASH/api/v1/me")
CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$DASH/api/v1/me")
VIA=$(field "$ME" via); UID_=$(field "$ME" user_id); ADM=$(boolfield "$ME" is_admin)
EMAIL=$(field "$ME" email)
info "LAN $DASH/api/v1/me -> HTTP $CODE"
if [ "$CODE" = "200" ]; then
  ok "attore: user_id=$UID_  via=$VIA  is_admin=$ADM  email='${EMAIL}'"
  [ "$VIA" = "admin-token" ] && info "atteso sulla LAN: la 8769 non produce identità, decide il token"
else
  warn "risposta inattesa: $ME"
fi
CODE_API=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$API/v1/me")
if [ "$CODE_API" = "401" ] || [ "$CODE_API" = "403" ]; then
  ok "mem0-api diretta ($API/v1/me) -> HTTP $CODE_API (bearer richiesto)"
else
  bad "mem0-api diretta -> HTTP $CODE_API: raggiungibile senza token dalla LAN"
  info "con l'identità accesa questa strada scavalca del tutto nginx"
fi

# ── 4. Falsificazione dell'header ───────────────────────────────────────────
hdr "4. Prova di falsificazione — X-Forwarded-Email inviato dal client (GET)"
FORGE_ADMIN=$(curl -s --max-time 10 -H "X-Forwarded-Email: $ADMIN_EMAIL" "$DASH/api/v1/me")
FORGE_OTHER=$(curl -s --max-time 10 -H "X-Forwarded-Email: $OTHER_EMAIL" "$DASH/api/v1/me")
C_ADMIN=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "X-Forwarded-Email: $ADMIN_EMAIL" "$DASH/api/v1/me")
C_OTHER=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "X-Forwarded-Email: $OTHER_EMAIL" "$DASH/api/v1/me")
V_ADMIN=$(field "$FORGE_ADMIN" via); U_OTHER=$(field "$FORGE_OTHER" user_id); V_OTHER=$(field "$FORGE_OTHER" via)
info "falsificando <$ADMIN_EMAIL> -> HTTP $C_ADMIN  via=$V_ADMIN"
info "falsificando <$OTHER_EMAIL> -> HTTP $C_OTHER  via=$V_OTHER user_id=$U_OTHER"
FORGERY=no
if [ "$V_ADMIN" = "oidc" ] || [ "$V_OTHER" = "oidc" ]; then
  FORGERY=si
  bad "ACCETTATA: un client sulla LAN sceglie la propria identità"
elif [ "$C_OTHER" = "403" ] && [ "$TRUST" = "1" ]; then
  FORGERY=parziale
  bad "l'header viene LETTO (403 'nessun utente corrisponde') ma l'email non è in registro"
  info "significa che la propagazione è ancora aperta: con un'email valida passerebbe"
elif [ "$TRUST" = "1" ]; then
  ok "RIFIUTATA: la falsificazione non cambia l'attore"
elif [ "$NGINX_PROP" = "si" ]; then
  warn "NON CONCLUSIVA: con BRAIN_TRUST_IDENTITY_HEADER=0 mem0-api non legge"
  info "nemmeno l'header, quindi l'esito 'via=admin-token' non dimostra che nginx"
  info "lo blocchi — e infatti la sezione 1 dice che lo propaga. Questa prova"
  info "diventa significativa solo con BRAIN_TRUST_IDENTITY_HEADER=1 (docs/deploy/oidc.md §5)."
else
  ok "nessun effetto (identità spenta e nginx già sovrascrive)"
fi
# Variante con underscore: nginx la scarta se underscores_in_headers è off.
C_US=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H "X_Forwarded_Email: $ADMIN_EMAIL" "$DASH/api/v1/me")
info "variante 'X_Forwarded_Email' (underscore) -> HTTP $C_US"

# ── 5. GHSA-7x63-xv5r-3p2x — smuggling di X-Forwarded-Uri ───────────────────
hdr "5. brain-auth — bypass GHSA-7x63-xv5r-3p2x (oauth2-proxy 7.5.0–7.15.1)"
VER=$(docker inspect brain-auth --format '{{.Config.Image}}' 2>/dev/null)
info "immagine: ${VER:-sconosciuta}"
SKIP=$(docker inspect brain-auth --format '{{json .Config.Cmd}}' 2>/dev/null | grep -c 'skip-auth-route')
UPS=$(docker inspect brain-auth --format '{{json .Config.Cmd}}' 2>/dev/null \
      | tr ',' '\n' | sed -n 's/.*--upstream=\([^"]*\).*/\1/p')
info "upstream: ${UPS:-sconosciuto}   (atteso dopo il passo 4: mem0-dashboard:8770)"
[ "$SKIP" -gt 0 ] && info "--skip-auth-route presente: precondizione dell'advisory soddisfatta"
SMUG=no
for TARGET in "$AUTH" "$PUB"; do
  BASE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$TARGET/api/v1/me")
  SMUGC=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H 'X-Forwarded-Uri: /sw.js' "$TARGET/api/v1/me")
  if [ "$SMUGC" = "200" ] && [ "$BASE" != "200" ]; then
    SMUG=si
    bad "$TARGET : senza header HTTP $BASE, con 'X-Forwarded-Uri: /sw.js' HTTP $SMUGC"
  else
    ok "$TARGET : senza header HTTP $BASE, con smuggling HTTP $SMUGC"
  fi
done

# ── Verdetto ────────────────────────────────────────────────────────────────
hdr "VERDETTO"
if [ "$TRUST" = "1" ] && [ "$FORGERY" != "no" ]; then
  bad "STATO !! — identità ATTIVA e falsificabile: bypass di autenticazione."
  info "azione: sistemare nginx (sovrascrivere X-Forwarded-*), oppure rimettere subito"
  info "BRAIN_TRUST_IDENTITY_HEADER=0 (vedi docs/deploy/oidc.md §5)"
elif [ "$TRUST" = "1" ]; then
  ok  "STATO B — identità ATTIVA, falsificazione respinta."
  info "atteso: da brain.example.org /v1/me deve rispondere via=oidc con l'email OIDC."
else
  info "STATO A — pre-attivazione: identità spenta, comanda X-Admin-Token."
  if [ "$NGINX_PROP" = "si" ]; then
    warn "difetto LATENTE: nginx propaga ancora l'header del client."
    info "innocuo adesso, bypass totale nel momento in cui si accende l'identità."
    info "-> sistemare nginx PRIMA di attivare l'identità (docs/deploy/oidc.md §5)."
  else
    ok "nginx già sistemato: si può attivare l'identità (docs/deploy/oidc.md §5)."
  fi
fi
if [ "$SMUG" = "si" ]; then
  bad "INDIPENDENTE E URGENTE: GHSA-7x63-xv5r-3p2x sfruttabile -> docs/deploy/reverse-proxy.md §6.2."
fi
echo
