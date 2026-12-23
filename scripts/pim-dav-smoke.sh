#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# A hand-run smoke test of the ERI PIM CardDAV listener with curl, for a test installation. INVENTED DATA ONLY: it creates, reads
# and deletes one card named "Smoke Test" in the person's default address book. Do not point it at a real address book you care
# about before reading it.
#
#   PIM_DAV_URL=https://dav.example.test PIM_USER=alice PIM_TOKEN=erip_... sh scripts/pim-dav-smoke.sh
#
# The token comes from `eri-pim token-add alice --name smoke`. Nothing is printed except status lines; the token is never echoed.
set -eu
: "${PIM_DAV_URL:?set PIM_DAV_URL, e.g. https://dav.example.test}"
: "${PIM_USER:?set PIM_USER}"
: "${PIM_TOKEN:?set PIM_TOKEN (an erip_ device token)}"
BASE="${PIM_DAV_URL%/}"
BOOK="$BASE/dav/addressbooks/$PIM_USER/contacts"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
# the Authorization header for a given password (the token is never printed)
basic() { printf 'Authorization: Basic %s' "$(printf '%s:%s' "$PIM_USER" "$1" | base64 | tr -d '\n')"; }
req() { # method url [curl args...] ; writes headers to $TMP/h and body to $TMP/b ; prints the status
  m="$1"; u="$2"; shift 2
  curl -sS -o "$TMP/b" -D "$TMP/h" -w '%{http_code}' -X "$m" -H "$(basic "$PIM_TOKEN")" "$@" "$u"
}
expect() { [ "$1" = "$2" ] || fail "$3: got $1, expected $2"; echo "ok  $3 ($1)"; }
NS='xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav"'

s=$(curl -sS -o /dev/null -D "$TMP/h" -w '%{http_code}' -X OPTIONS "$BASE/dav/"); expect "$s" 200 "OPTIONS answers without a login"
grep -qi 'calendar-auto-schedule' "$TMP/h" 2>/dev/null && fail "a scheduling capability is advertised"
s=$(curl -sS -o /dev/null -w '%{http_code}' -X PROPFIND -H 'Depth: 0' "$BASE/dav/"); expect "$s" 401 "no credentials is refused"
s=$(curl -sS -o /dev/null -w '%{http_code}' -X PROPFIND -H "$(basic erip_wrong)" -H 'Depth: 0' "$BASE/dav/"); expect "$s" 401 "a wrong token is refused"
s=$(req PROPFIND "$BASE/dav/" -H 'Depth: 0' -H 'Content-Type: application/xml' --data "<D:propfind $NS><D:prop><D:current-user-principal/></D:prop></D:propfind>"); expect "$s" 207 "discovery"
grep -q "/dav/principals/$PIM_USER/" "$TMP/b" || fail "the principal is not announced"
s=$(req PROPFIND "$BASE/dav/addressbooks/$PIM_USER/" -H 'Depth: 1' --data "<D:propfind $NS><D:prop><D:resourcetype/><D:displayname/></D:prop></D:propfind>"); expect "$s" 207 "the account lists its address books"
s=$(req REPORT "$BOOK/" --data "<D:sync-collection $NS><D:sync-token/><D:sync-level>1</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>"); expect "$s" 207 "first synchronisation"
TOKEN=$(sed -n 's|.*<D:sync-token>\(.*\)</D:sync-token>.*|\1|p' "$TMP/b" | tail -1); [ -n "$TOKEN" ] || fail "no sync token"
CARD='BEGIN:VCARD\r\nVERSION:3.0\r\nUID:smoke-test-0001\r\nFN:Smoke Test\r\nN:Test;Smoke;;;\r\nTEL;TYPE=CELL:+1 555 0100\r\nEND:VCARD\r\n'
s=$(req PUT "$BOOK/smoke-test-0001.vcf" -H 'If-None-Match: *' -H 'Content-Type: text/vcard; charset=utf-8' --data-binary "$(printf "$CARD")"); expect "$s" 201 "create a card"
ETAG=$(sed -n 's/^[Ee][Tt]ag: *//p' "$TMP/h" | tr -d '\r')
s=$(req PUT "$BOOK/smoke-test-0001.vcf" -H 'If-None-Match: *' --data-binary "$(printf "$CARD")"); expect "$s" 412 "creating it again is refused"
s=$(req GET "$BOOK/smoke-test-0001.vcf"); expect "$s" 200 "read it back"; grep -q 'FN:Smoke Test' "$TMP/b" || fail "the card is not what was sent"
s=$(req GET "$BOOK/smoke-test-0001.vcf" -H "If-None-Match: $ETAG"); expect "$s" 304 "not modified"
s=$(req REPORT "$BOOK/" --data "<D:sync-collection $NS><D:sync-token>$TOKEN</D:sync-token><D:sync-level>1</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>"); expect "$s" 207 "incremental synchronisation"
grep -q 'smoke-test-0001.vcf' "$TMP/b" || fail "the new card is not in the changes"
s=$(req REPORT "$BOOK/" --data "<C:addressbook-query $NS><D:prop><D:getetag/></D:prop><C:filter><C:prop-filter name=\"FN\"><C:text-match match-type=\"contains\">smoke</C:text-match></C:prop-filter></C:filter></C:addressbook-query>"); expect "$s" 207 "search by name"
s=$(req DELETE "$BOOK/smoke-test-0001.vcf" -H "If-Match: $ETAG"); expect "$s" 204 "delete it"
s=$(req GET "$BOOK/smoke-test-0001.vcf"); expect "$s" 404 "it is gone"
echo "all steps passed"
