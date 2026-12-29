# SPDX-License-Identifier: MPL-2.0
# Sourced (`. gen-config.sh`) by the container's CMD before envsubst runs.
#
# 1. Writes /usr/share/nginx/html/config.js (window.SB_CONFIG) as a STATIC file. It used to be an nginx
#    `return 200 '...${MAP_TILE_ATTRIBUTION}...'` filled by envsubst: a value with a quote, a backslash or a
#    newline (an HTML attribution is full of them) broke nginx at start or injected script / directives.
#    Every value is percent-encoded byte by byte, so NOTHING in the
#    output can end a string, a script block or a statement; the page decodes it with decodeURIComponent.
# 2. MAP_TILE_ORIGIN goes into the Content-Security-Policy header, where `;` or a quote would add or end
#    directives: only whole `http(s)://host[:port]` tokens survive (anything else is dropped).
SB_CONFIG_FILE="${SB_CONFIG_FILE:-/usr/share/nginx/html/config.js}"

sb_pct() {   # percent-encode $1 -> %XX... (empty stays empty)
  [ -n "$1" ] || return 0
  printf '%s' "$1" | od -An -v -tx1 | tr -d ' \n' | sed 's/\(..\)/%\1/g'
}

sb_js_string() {   # $1 -> a JS expression: d("%..")   (decoded in the browser, never an inline literal)
  printf 'd("%s")' "$(sb_pct "$1")"
}

sb_origins() {   # keep only whole tokens that look like a scheme://host[:port] source ("*." wildcard allowed)
  set -f
  _out=""
  for _t in $(printf '%s' "$1" | tr -c 'A-Za-z0-9.:/_*-' ' '); do
    case "$_t" in
      http://*|https://*) case "${_t#*://}" in ""|*[!A-Za-z0-9.:_*/-]*) ;; *) _out="${_out:+$_out }$_t" ;; esac ;;
    esac
  done
  set +f
  printf '%s' "$_out"
}

MAP_TILE_ORIGIN="$(sb_origins "${MAP_TILE_ORIGIN:-}")"
export MAP_TILE_ORIGIN

# 3. MATRIX_HOMESERVER_ORIGIN: ONE origin (no wildcard, no path) the browser may call for Messaggi (SPEC 833). Empty = the web
#    never talks to a homeserver and connect-src stays 'self'. It is both the CSP connect-src entry and config.js matrixHomeserver.
_mx=""
for _t in $(sb_origins "${MATRIX_HOMESERVER_ORIGIN:-}"); do
  case "${_t#*://}" in *'*'*|*/*|"") ;; *) [ -n "$_mx" ] || _mx="$_t" ;; esac
done
MATRIX_HOMESERVER_ORIGIN="$_mx"
export MATRIX_HOMESERVER_ORIGIN

# 4. MESSAGES_WEB_URL: the address of the dedicated Messages web app (messages.html on its own host). ONE origin, same rules as
#    above (no wildcard, no path). It only feeds config.js `messagesUrl`, which the dashboard's Messages tab uses for its
#    «open in its own window» link; it is never a CSP source. Empty = no link.
_mw=""
for _t in $(sb_origins "${MESSAGES_WEB_URL:-}"); do
  case "${_t#*://}" in *'*'*|*/*|"") ;; *) [ -n "$_mw" ] || _mw="$_t" ;; esac
done
MESSAGES_WEB_URL="$_mw"
export MESSAGES_WEB_URL

# 5. OFFICE_EDITOR_ORIGIN: ONE origin (no wildcard, no path) of the office editor service. It is a CSP form-action entry only:
#    the Files page POSTs the edit token to it in a form. Empty = the CSP form-action stays GitHub only.
_oe=""
for _t in $(sb_origins "${OFFICE_EDITOR_ORIGIN:-}"); do
  case "${_t#*://}" in *'*'*|*/*|"") ;; *) [ -n "$_oe" ] || _oe="$_t" ;; esac
done
OFFICE_EDITOR_ORIGIN="$_oe"
export OFFICE_EDITOR_ORIGIN

{
  printf '(function(){function d(s){try{return decodeURIComponent(s)}catch(e){return ""}}'
  printf 'window.SB_CONFIG={mapTileUrl:%s,mapTileAttribution:%s,assistReasoningModel:%s,voiceChatVoice:%s,voiceChatModel:%s,matrixHomeserver:%s,messagesUrl:%s};})();\n' \
    "$(sb_js_string "${MAP_TILE_URL:-}")" "$(sb_js_string "${MAP_TILE_ATTRIBUTION:-}")" \
    "$(sb_js_string "${ASSIST_REASONING_MODEL:-}")" "$(sb_js_string "${VOICE_CHAT_VOICE:-}")" \
    "$(sb_js_string "${VOICE_CHAT_MODEL:-}")" "$(sb_js_string "$MATRIX_HOMESERVER_ORIGIN")" "$(sb_js_string "$MESSAGES_WEB_URL")"
} > "$SB_CONFIG_FILE"
