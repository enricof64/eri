#!/usr/bin/env bash
# Independent oracle: the OFFICIAL bw CLI creates the items (so the ciphertext is not ours) against the
# throwaway server through a self-signed TLS shim (bw refuses http://). Needs: npm i @bitwarden/cli@2026.10.1
# and `node tlsproxy.js` (18443 -> 18222). Run python3 -c "import vwclient as v; v.register(...)" first.
set -euo pipefail
export NODE_EXTRA_CA_CERTS=$PWD/c.pem BITWARDENCLI_APPDATA_DIR=$PWD/appdata BW_PASSWORD='correct horse battery staple (synthetic)'
bw=./node_modules/.bin/bw
$bw config server https://127.0.0.1:18443
$bw login spike@example.invalid --passwordenv BW_PASSWORD --nointeraction || true   # prints a non-fatal 404 (user-key-id backfill) on 1.37.1
export BW_SESSION=$($bw unlock --passwordenv BW_PASSWORD --raw | tail -1)
mk() { echo "$1" | $bw encode | $bw create item >/dev/null; }
mk '{"type":1,"name":"Example Shop","login":{"username":"alice@example.invalid","password":"Pa$$w0rd-Synth-1!","totp":"otpauth://totp/Shop:alice?secret=JBSWY3DPEHPK3PXP&issuer=Shop","uris":[{"uri":"https://shop.example.invalid/login","match":null},{"uri":"https://www.shop.example.invalid:8443/","match":3}]}}'
mk '{"type":1,"name":"Ünïcode Bücher","login":{"username":"bücher@example.invalid","password":"pässwörd-日本語-🔑","uris":[{"uri":"https://xn--bcher-kva.example.invalid/","match":null}]}}'
mk '{"type":1,"name":"No URI item","login":{"username":"u","password":"p"}}'
mk '{"type":2,"name":"A secure note","notes":"secret text","secureNote":{"type":0}}'
$bw get totp "Example Shop"   # compare with: python3 -c "import bwcrypto as b;print(b.totp('JBSWY3DPEHPK3PXP'))"
