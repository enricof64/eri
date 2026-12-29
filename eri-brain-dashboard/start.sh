#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# The dashboard's start script: THE ONE COPY of the envsubst whitelist and of the start-up sequence. Run by the
# eri-brain-dashboard image (CMD) and by the `dashboard` role of the core image (eri-core): both COPY this file to
# /etc/nginx/start.sh, next to nginx.conf.template and gen-config.sh.
#
# The whitelist is explicit on purpose: it protects nginx's own $variables. The flip side: a variable that is absent
# becomes an empty string, and an empty VOICE_URL leaves a proxy_pass with no URL, which stops nginx from starting.
# Check them in .env before recreating the container.
#
# Four knobs exist for the core image, where nginx does not run as root. All default to what the dashboard image does:
#   NGINX_CONF_OUT   where the rendered configuration goes (default /etc/nginx/nginx.conf)
#   NGINX_GLOBALS    extra main-context directives for `nginx -g` (default none), e.g. " pid /tmp/x.pid;"
#   NGINX_ARGS       extra command-line options (default none), e.g. `-e stderr`
#   SB_CONFIG_FILE   where gen-config.sh writes config.js (read by gen-config.sh itself)
#
# Variables, in short: MAP_TILE_* the raster background of the map (empty is correct: no tiles, nobody is contacted);
# ASSIST_URL / ASSIST_PROXY_SECRET / ASSIST_LAN_EMAIL / ASSIST_REASONING_MODEL the chat tab (all may be empty: the chat then
# answers "unavailable"; the secret must equal brain-assist's ASSIST_PROXY_SECRET); VOICE_CHAT_VOICE / VOICE_CHAT_MODEL the
# browser voice chat (empty = alloy / tts-1); DASHBOARD_LAN_HOSTS extra host names (regex) the LAN port 8769 answers (#380);
# DASHBOARD_LOGIN_PEERS regex of the peer addresses allowed on the internal port 8770 (default `.*` = any);
# ERI_PUBLISHED (set by the compose file from SB_DASHBOARD_PORT) only feeds the warning below: port 8769 grants
# administrator rights without a login, so the logs say so when it is published beyond loopback.
set -e   # the sequence below is one chain: a failed step must not start nginx with a half-rendered configuration
NGINX_DIR="${NGINX_DIR:-/etc/nginx}"
case "${ERI_PUBLISHED:-127.0.0.1}" in
  127.*|localhost:*|\[::1\]:*) ;;
  *) echo "WARNING: the dashboard admin port 8769 is published as '${ERI_PUBLISHED}': anyone who reaches it is an ADMINISTRATOR, there is no login. Put it behind TLS and authentication or bind it to 127.0.0.1 (docs/operate/hardening.md)." >&2 ;;
esac
export DASHBOARD_LOGIN_PEERS="${DASHBOARD_LOGIN_PEERS:-.*}"
export RAG_UPSTREAM="${RAG_UPSTREAM:-http://eri-rag-api:8771}" BRAIN_PROXY_SECRET="${BRAIN_PROXY_SECRET:-$ASSIST_PROXY_SECRET}"
. "$NGINX_DIR/gen-config.sh"
envsubst '${RAG_UPSTREAM} ${BRAIN_ADMIN_TOKEN} ${BRAIN_REST_TOKEN} ${VOICE_URL} ${MAP_TILE_ORIGIN} ${MATRIX_HOMESERVER_ORIGIN} ${OFFICE_EDITOR_ORIGIN} ${ASSIST_URL} ${ASSIST_PROXY_SECRET} ${BRAIN_PROXY_SECRET} ${ASSIST_LAN_EMAIL} ${DASHBOARD_LAN_HOSTS} ${DASHBOARD_LOGIN_PEERS} ${FILES_PROXY_SECRET}' \
  < "$NGINX_DIR/nginx.conf.template" > "${NGINX_CONF_OUT:-$NGINX_DIR/nginx.conf}" || exit 1
# shellcheck disable=SC2086
exec nginx ${NGINX_ARGS:-} -g "daemon off;${NGINX_GLOBALS:-}"
