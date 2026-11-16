#!/usr/bin/env bash
# Throwaway Vaultwarden for the spike. NEVER point this at the production container, its data or its URL.
# Isolated docker network, data on tmpfs (gone with the container), loopback-only port, synthetic data only.
set -euo pipefail
IMG=vaultwarden/server:1.37.1; NAME=spike-vw; NET=spike-vw-net; PORT=18222
docker network create "$NET" >/dev/null
docker run -d --name "$NAME" --network "$NET" -p 127.0.0.1:$PORT:80 --tmpfs /data \
  -e I_REALLY_WANT_VOLATILE_STORAGE=true -e SIGNUPS_ALLOWED=true -e DOMAIN=https://127.0.0.1:18443 "$IMG" >/dev/null
sleep 5; curl -fs "127.0.0.1:$PORT/api/config" >/dev/null && echo "up on http://127.0.0.1:$PORT (https://127.0.0.1:18443 needs the TLS shim for the bw CLI)"
echo "teardown: docker rm -f $NAME; docker network rm $NET     # do NOT 'docker rmi $IMG': production uses the same image"
