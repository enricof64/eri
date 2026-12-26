#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# A throwaway Stalwart Mail (AGPL-3.0, used only as a separate test container, never linked or shipped) for the JMAP
# conformance run. Usage: stalwart.sh up | down.   Env: JMAP_NET (docker network, default: a private internal one),
# JMAP_PUBLISH (set to publish 127.0.0.1:$JMAP_PORT, for CI), JMAP_PORT (default 18080).
# Two phases on one volume, as Stalwart's declarative-deployment guide says: recovery mode (management API only) to
# create the domain and the test account, then a normal start with the default listeners. Credentials are invented and
# generated per run (TEST_ADMIN_PW / TEST_OWNER_PW, or random); nothing here is real.
set -euo pipefail
IMG="${STALWART_IMAGE:-stalwartlabs/stalwart:v1.3.1@sha256:da0483a0799aee8ceba5233e85c89ca7aff26ad07c4b14aeab4c56a2e37d402a}"
NAME="${JMAP_NAME:-eri-jmaptest}"
NET="${JMAP_NET:-$NAME-net}"
[ -n "${JMAP_PUBLISH:-}" ] && NET="${JMAP_NET:-bridge}"
PORT="${JMAP_PORT:-18080}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ADMIN_PW="${TEST_ADMIN_PW:-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')}"
OWNER_PW="${TEST_OWNER_PW:-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')}"
CFG='{"@type":"RocksDb","path":"/var/lib/stalwart/"}'

run() {   # $1 = extra env args
  local pub=()
  [ -n "${JMAP_PUBLISH:-}" ] && pub=(-p "127.0.0.1:$PORT:8080")
  # shellcheck disable=SC2086
  docker run -d --name "$NAME" --network "$NET" "${pub[@]}" $1 -v "$NAME-data:/var/lib/stalwart" --entrypoint sh "$IMG" \
    -c "printf '%s' '$CFG' > /tmp/config.json; exec /usr/local/bin/stalwart --config /tmp/config.json" >/dev/null
}
base() {
  if [ -n "${JMAP_PUBLISH:-}" ]; then echo "http://127.0.0.1:$PORT"; else
    echo "http://$(docker inspect "$NAME" --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'):8080"; fi
}
case "${1:-}" in
  up)
    docker network inspect "$NET" >/dev/null 2>&1 || docker network create --internal "$NET" >/dev/null
    docker volume create "$NAME-data" >/dev/null
    run "-e STALWART_RECOVERY_MODE=1 -e STALWART_RECOVERY_ADMIN=admin:$ADMIN_PW"
    python3 -I "$HERE/provision.py" admin "$(base)" "$ADMIN_PW" "$OWNER_PW"
    docker rm -f "$NAME" >/dev/null
    run ""
    KEY="$(python3 -I "$HERE/provision.py" key "$(base)" "$OWNER_PW")"
    echo "ERI_JMAP_REAL_URL=$(base)"; echo "ERI_JMAP_REAL_KEY=$KEY"
    ;;
  down)
    docker logs "$NAME" >"${JMAP_LOG:-/dev/null}" 2>&1 || true
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    docker volume rm "$NAME-data" >/dev/null 2>&1 || true
    [ "$NET" = bridge ] || docker network rm "$NET" >/dev/null 2>&1 || true
    ;;
  *) echo "usage: $0 up|down" >&2; exit 2;;
esac
