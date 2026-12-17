#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# install/add-addon.sh: `./install.sh --add NAME --addon-url URL [--addon-token-file FILE]`
#
# Registers an add-on (finance, health, chef, ...) with the install: writes ERI_ADDONS, ERI_ADDON_<NAME>_URL and,
# when a token is given, ERI_ADDON_<NAME>_TOKEN to .env and brain-assist.env, so the core API, brain-assist and the
# dashboard read the add-on's manifest (/.well-known/eri-addon.json, SPEC «Add-on manifest»). It starts nothing and
# registers no tool server: `integrations/*/scripts/register.py` still does that and keeps working.
# The token comes from a file or from the ERI_ADDON_TOKEN environment variable, never from the command line.
# POSIX sh, no sed -i: runs on macOS bash 3.2 and BSD tools.
set -eu
ROOT="${ROOT:-$(pwd)}"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
BA_FILE="${BA_FILE:-$ROOT/brain-assist.env}"
die() { echo "install.sh --add: $*" >&2; exit 1; }
warn() { echo "install.sh --add: $*" >&2; }
LIB="${LIB:-$ROOT/install/lib.sh}"
[ -f "$LIB" ] || die "run it from a clone of the repository (install/lib.sh missing)"
# shellcheck disable=SC1090
. "$LIB"

NAME="${ADD_NAME:-}"; URL="${ADD_URL:-}"; TOKEN_FILE="${ADD_TOKEN_FILE:-}"
case "$NAME" in
  ''|[!a-z0-9]*|*[!a-z0-9-]*) die "the add-on name is lowercase letters, digits and dashes (finance, health, chef...)" ;;
esac
[ "${#NAME}" -le 32 ] || die "the add-on name is at most 32 characters"
case "$URL" in
  http://?*|https://?*) ;;
  *) die "--addon-url needs the address brain-assist and the API reach it at (http://finance-agent:8000)" ;;
esac
URL="${URL%/}"
TOKEN="${ERI_ADDON_TOKEN:-}"
if [ -n "$TOKEN_FILE" ]; then
  [ -r "$TOKEN_FILE" ] || die "cannot read $TOKEN_FILE"
  TOKEN="$(tr -d '\r\n' < "$TOKEN_FILE")"
fi
KEY="ERI_ADDON_$(printf '%s' "$NAME" | tr 'a-z-' 'A-Z_')"
[ -f "$ENV_FILE" ] || die "$ENV_FILE does not exist: run ./install.sh first"

apply() {
  _f="$1"
  [ -f "$_f" ] || return 0
  _cur="$(get_kv "$_f" ERI_ADDONS)"
  case ",$_cur," in
    *",$NAME,"*) ;;
    *) set_kv "$_f" ERI_ADDONS "${_cur:+$_cur,}$NAME" ;;
  esac
  set_kv "$_f" "${KEY}_URL" "$URL"
  [ -z "$TOKEN" ] || set_kv "$_f" "${KEY}_TOKEN" "$TOKEN"
}
apply "$ENV_FILE"
apply "$BA_FILE"
echo "add-on '$NAME' registered at $URL in .env${TOKEN:+ (token stored, 0600)}."
echo "Recreate the API and brain-assist to read it (docker compose up -d eri-brain-api brain-assist), then check:"
echo "  GET /v1/capabilities lists it under \"addons\"."
