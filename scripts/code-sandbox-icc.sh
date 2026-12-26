#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Keep the ERI Code sandboxes from talking to EACH OTHER on the gateway network, while they still reach the egress
# gateway and the egress proxy (docs/operate/code-gateway.md, "Sandbox to sandbox").
#
# On the internal network `code-sandbox-gw` every sandbox is a peer of every other one. Docker's own switch for this
# (`com.docker.network.bridge.enable_icc=false`, compose variable CODE_GATEWAY_ICC=false) drops ALL traffic between
# containers on that bridge, the gateway and the egress proxy included. This script installs the exceptions first, in a
# chain of its own that DOCKER-USER jumps to (evaluated before Docker's rules):
#   sandbox subnet -> gateway address, egress address     ACCEPT   (and the replies)
#   anything else from that bridge to that bridge         DROP
# Order of use: `apply`, then `check`, then CODE_GATEWAY_ICC=false and recreate the network (docs).
#
#   scripts/code-sandbox-icc.sh print    the iptables commands, nothing is run (also what the tests read)
#   scripts/code-sandbox-icc.sh apply    install the chain (idempotent) and the jump from DOCKER-USER
#   scripts/code-sandbox-icc.sh remove   delete the jump and the chain
#   scripts/code-sandbox-icc.sh check    from two throwaway containers: gateway and egress reachable, the peer not
#
# Environment (defaults match docker-compose.code.yml): CODE_GATEWAY_NETWORK=code-sandbox-gw,
# CODE_GATEWAY_SUBNET=172.29.240.0/24, CODE_GATEWAY_IP=172.29.240.2, CODE_GATEWAY_EGRESS_IP=172.29.240.3,   # privacy-guard: allow (example default)
# CODE_ICC_BRIDGE (the bridge device; default: looked up with docker), CODE_ICC_IMAGE (image for `check`, needs python3).
set -u
net="${CODE_GATEWAY_NETWORK:-code-sandbox-gw}"
subnet="${CODE_GATEWAY_SUBNET:-172.29.240.0/24}"
gw="${CODE_GATEWAY_IP:-172.29.240.2}"   # privacy-guard: allow (example default)
eg="${CODE_GATEWAY_EGRESS_IP:-172.29.240.3}"   # privacy-guard: allow (example default)
chain="ERI-CODE-ICC"

bridge() {
  if [ -n "${CODE_ICC_BRIDGE:-}" ]; then echo "$CODE_ICC_BRIDGE"; return; fi
  local b
  b="$(docker network inspect -f '{{index .Options "com.docker.network.bridge.name"}}' "$net" 2>/dev/null)"
  if [ -z "$b" ]; then b="br-$(docker network inspect -f '{{.Id}}' "$net" 2>/dev/null | cut -c1-12)"; fi
  echo "$b"
}

rules() {  # the chain body, one iptables argument list per line
  local br="$1"
  echo "-A $chain -i $br -o $br -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT"
  echo "-A $chain -i $br -o $br -s $subnet -d $gw -j ACCEPT"
  echo "-A $chain -i $br -o $br -s $subnet -d $eg -j ACCEPT"
  echo "-A $chain -i $br -o $br -s $gw -d $subnet -j ACCEPT"
  echo "-A $chain -i $br -o $br -s $eg -d $subnet -j ACCEPT"
  echo "-A $chain -i $br -o $br -j DROP"
  echo "-A $chain -j RETURN"
}

cmd="${1:-}"
case "$cmd" in
  print)
    br="$(bridge)"; [ -z "$br" ] && br="br-UNKNOWN"
    echo "-N $chain"
    rules "$br"
    echo "-I DOCKER-USER 1 -j $chain"
    ;;
  apply)
    br="$(bridge)"
    case "$br" in br-?*|docker?*) ;; *) echo "cannot find the bridge of $net" >&2; exit 2 ;; esac
    iptables -N "$chain" 2>/dev/null || iptables -F "$chain" || exit 1
    while read -r line; do iptables ${line} || exit 1; done < <(rules "$br")
    iptables -C DOCKER-USER -j "$chain" 2>/dev/null || iptables -I DOCKER-USER 1 -j "$chain" || exit 1
    echo "installed: chain $chain on $br (sandbox -> $gw, $eg allowed; sandbox to sandbox dropped)"
    ;;
  remove)
    while iptables -D DOCKER-USER -j "$chain" 2>/dev/null; do :; done
    iptables -F "$chain" 2>/dev/null; iptables -X "$chain" 2>/dev/null
    echo "removed chain $chain"
    ;;
  check)
    img="${CODE_ICC_IMAGE:?set CODE_ICC_IMAGE to an image with python3 (the sandbox image)}"
    a="tmp-eri-code-icc-a"; b="tmp-eri-code-icc-b"
    cleanup() { docker rm -f "$a" "$b" >/dev/null 2>&1; }
    trap cleanup EXIT
    docker run -d --rm --name "$a" --network "$net" --entrypoint sleep "$img" 120 >/dev/null || exit 2
    docker run -d --rm --name "$b" --network "$net" --entrypoint sleep "$img" 120 >/dev/null || exit 2
    peer="$(docker inspect -f "{{(index .NetworkSettings.Networks \"$net\").IPAddress}}" "$b")"
    probe() {  # host port: 0 = a TCP connection opened
      docker exec "$a" python3 -c "import socket,sys; s=socket.socket(); s.settimeout(4); s.connect((sys.argv[1], int(sys.argv[2])))" "$1" "$2" 2>/dev/null
    }
    rc=0
    if probe "$gw" 3128; then echo "ok    gateway $gw:3128 reachable"; else echo "FAIL  gateway $gw:3128 not reachable"; rc=1; fi
    if probe "$eg" 8080; then echo "ok    egress  $eg:8080 reachable"; else echo "FAIL  egress  $eg:8080 not reachable"; rc=1; fi
    docker exec "$b" python3 -c "import http.server,threading,socketserver; s=socketserver.TCPServer(('0.0.0.0',9999),http.server.SimpleHTTPRequestHandler); threading.Thread(target=s.serve_forever,daemon=True).start(); import time; time.sleep(30)" >/dev/null 2>&1 &
    sleep 2
    if probe "$peer" 9999; then echo "FAIL  another sandbox $peer:9999 is reachable"; rc=1; else echo "ok    another sandbox is not reachable"; fi
    exit $rc
    ;;
  *) sed -n 2,22p "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
