#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# public-exposure-check.sh: from INSIDE the network of a public ERI service, can it reach anything it must not?
#
# Run it ON THE HOST, as the operator. It only reads (docker network/container inspect) and starts ONE throwaway container on the
# public service's network: no mounts, read-only root, no capability, no-new-privileges, removed at exit. From there it tries a TCP
# connection to every target you give it and prints PASS (not reachable) or FAIL (reachable) for each. It changes nothing on the host
# and names no host: every address comes from you, as arguments or environment (docs/dev/public-exposure.md, section 7).
#
#   scripts/public-exposure-check.sh --network NET [options]
#
#   --network NET              the Docker network of the public service (or PUBEXP_NETWORK)
#   --target HOST:PORT         must NOT be reachable (repeatable; IPv6 as [addr]:port). A LAN host, the host's own address, ...
#   --private-container NAME   must NOT be reachable: every address of that container, on every port it exposes (repeatable). Use it
#                              for the services of the private bus; it asks Docker for the addresses, so a name that the public
#                              network could not resolve anyway does not give a false PASS
#   --gateway-port PORT        a port to try on the network's own gateway address, i.e. the host as the container sees it, which
#                              is the INPUT path of the host firewall (repeatable; default 22 80 443 8080)
#   --internet HOST:PORT       must NOT be reachable (an address on the Internet, when egress is meant to be denied; repeatable)
#   --expect-open HOST:PORT    MUST be reachable: the positive control, for instance the proxy upstream or the service's own port as
#                              seen from its network (repeatable). Without one that connects, a run where everything is closed is
#                              INCONCLUSIVE, because a container with no connectivity at all passes every other line
#   --no-control               accept a run without a positive control (prints a warning; exit 0 if all PASS)
#   --name NAME                give the throwaway container exactly this name (alias --container-name; default: a random one). Needed when
#                              the host firewall rules are per container name/address: use the name those rules already cover (the
#                              same as the service), else results may be false FAILs. Refuses if a container of that name exists
#   --image IMAGE              probe image (default $PUBEXP_IMAGE or alpine:3.24; pin it by digest in production)
#   --timeout SECS             per-connection timeout (default 3)
#   --settle SECS              wait SECS seconds inside the throwaway container before testing (default 0, or $PUBEXP_SETTLE). Host
#                              firewall rules that are per container name/address are regenerated periodically (e.g. every minute): a
#                              just-created container is not covered yet and gives false FAILs. Use 75-90 when they are regenerated
#                              every minute. The wait is inside the container, so it shows as a pause with no output
#   --self-test                build two throwaway networks and prove that this script says PASS and FAIL where it should
#
# Exit status: 0 every target is closed and the control (if asked) is open; 1 at least one FAIL; 2 INCONCLUSIVE or a usage error.
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

IMAGE="${PUBEXP_IMAGE:-alpine:3.24}"
NET="${PUBEXP_NETWORK:-}"
TIMEOUT=3
SETTLE="${PUBEXP_SETTLE:-0}"
NAME=""
CREATED=0
NO_CONTROL=0
SELF_TEST=0
TARGETS=()
INTERNET=()
CONTROLS=()
CONTAINERS=()
GWPORTS=()

die() { echo "public-exposure-check: $*" >&2; exit 2; }
usage() { sed -n '5,33p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-2}"; }

# environment forms of the list options (space separated)
# shellcheck disable=SC2206
[ -n "${PUBEXP_TARGETS:-}" ] && TARGETS+=(${PUBEXP_TARGETS})
# shellcheck disable=SC2206
[ -n "${PUBEXP_EXPECT_OPEN:-}" ] && CONTROLS+=(${PUBEXP_EXPECT_OPEN})
# shellcheck disable=SC2206
[ -n "${PUBEXP_PRIVATE_CONTAINERS:-}" ] && CONTAINERS+=(${PUBEXP_PRIVATE_CONTAINERS})

while [ $# -gt 0 ]; do
  case "$1" in
    --network) NET="${2:?--network needs a value}"; shift 2 ;;
    --target) TARGETS+=("${2:?--target needs HOST:PORT}"); shift 2 ;;
    --private-container) CONTAINERS+=("${2:?--private-container needs a name}"); shift 2 ;;
    --gateway-port) GWPORTS+=("${2:?--gateway-port needs a port}"); shift 2 ;;
    --internet) INTERNET+=("${2:?--internet needs HOST:PORT}"); shift 2 ;;
    --expect-open) CONTROLS+=("${2:?--expect-open needs HOST:PORT}"); shift 2 ;;
    --no-control) NO_CONTROL=1; shift ;;
    --image) IMAGE="${2:?--image needs a value}"; shift 2 ;;
    --timeout) TIMEOUT="${2:?--timeout needs seconds}"; shift 2 ;;
    --settle) SETTLE="${2:?--settle needs seconds}"; shift 2 ;;
    --name|--container-name) NAME="${2:?--name needs a value}"; shift 2 ;;
    --self-test) SELF_TEST=1; shift ;;
    -h|--help) usage 0 ;;
    *) die "unknown argument: $1 (try --help)" ;;
  esac
done

case "$SETTLE" in ''|*[!0-9]*) die "--settle (PUBEXP_SETTLE) must be a number of seconds" ;; esac
command -v docker >/dev/null 2>&1 || die "docker is not installed or not in PATH"
case "$TIMEOUT" in ''|*[!0-9]*) die "--timeout must be a number of seconds" ;; esac

# The probe. It runs INSIDE the throwaway container: `OPEN t` or `CLOSED t` per target, all in parallel.
PROBE='T=$1; S=$2; shift 2
[ "$S" -gt 0 ] && sleep "$S"
for t in "$@"; do
  ( h=${t%:*}; p=${t##*:}; h=${h#[}; h=${h%]}
    if nc -z -w "$T" "$h" "$p" >/dev/null 2>&1; then echo "OPEN $t"; else echo "CLOSED $t"; fi ) &
done
wait'

valid_target() { # HOST:PORT, the host an IPv4 address, a [IPv6] address or a name
  case "$1" in
    \[*\]:[0-9]*) ;;
    *:[0-9]*) ;;
    *) return 1 ;;
  esac
  case "${1##*:}" in ''|*[!0-9]*) return 1 ;; esac
}

[ -z "$NAME" ] || printf '%s' "$NAME" | grep -Eq '^[a-zA-Z0-9][a-zA-Z0-9_.-]*$' || die "--name: not a valid container name: $NAME"
# remove only the container this run created, by its exact name
cleanup_probe() { [ "$CREATED" -eq 1 ] && docker rm -f "$NAME" >/dev/null 2>&1; return 0; }
trap cleanup_probe EXIT

probe() {
  local nameopt=()
  if [ -n "$NAME" ]; then
    # never touch a container that was already there
    ! docker container inspect "$NAME" >/dev/null 2>&1 || die "a container named $NAME already exists: refusing to run (it is not touched)"
    nameopt=(--name "$NAME"); CREATED=1
  fi # prints "OPEN t" / "CLOSED t" for each argument, from inside $NET
  docker run --rm ${nameopt[@]+"${nameopt[@]}"} --network "$NET" --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --pids-limit 256 --memory 128m --cpus 1 --entrypoint sh "$IMAGE" -c "$PROBE" sh "$TIMEOUT" "$SETTLE" "$@"
}

run_check() {
  [ -n "$NET" ] || die "--network is required"
  docker network inspect "$NET" >/dev/null 2>&1 || die "no such Docker network: $NET"
  local t g
  # the host as the container sees it: the network's own gateway addresses (the INPUT path of the host firewall)
  [ ${#GWPORTS[@]} -gt 0 ] || GWPORTS=(22 80 443 8080)
  local gws
  gws=$(docker network inspect "$NET" -f '{{range .IPAM.Config}}{{.Gateway}} {{end}}')
  for g in $gws; do
    for p in "${GWPORTS[@]}"; do
      case "$g" in *:*) TARGETS+=("[$g]:$p") ;; *) TARGETS+=("$g:$p") ;; esac
    done
  done
  # the private services: every address of the container, every port it exposes
  local c ips ports ip port
  for c in ${CONTAINERS[@]+"${CONTAINERS[@]}"}; do
    docker container inspect "$c" >/dev/null 2>&1 || die "no such container: $c"
    ips=$(docker container inspect "$c" -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{.GlobalIPv6Address}} {{end}}')
    ports=$(docker container inspect "$c" -f '{{range $p, $_ := .Config.ExposedPorts}}{{$p}} {{end}}' | tr ' ' '\n' | sed -n 's#^\([0-9][0-9]*\)/tcp$#\1#p' | tr '\n' ' ')
    [ -n "$ports" ] || ports="80 8000 8080"
    for ip in $ips; do
      case "$ip" in *[!0-9a-fA-F:.]*|'') continue ;; esac   # Docker prints `invalid IP` for an address the container does not have
      for port in $ports; do
        case "$ip" in *:*) TARGETS+=("[$ip]:$port") ;; *) TARGETS+=("$ip:$port") ;; esac
      done
    done
  done
  for t in ${INTERNET[@]+"${INTERNET[@]}"}; do TARGETS+=("$t"); done
  for t in ${TARGETS[@]+"${TARGETS[@]}"} ${CONTROLS[@]+"${CONTROLS[@]}"}; do
    valid_target "$t" || die "not HOST:PORT: $t"
  done
  [ $(( ${#TARGETS[@]} + ${#CONTROLS[@]} )) -gt 0 ] || die "nothing to test: give --target, --private-container, --internet or --expect-open"

  echo "network: $NET   probe image: $IMAGE   timeout: ${TIMEOUT}s   settle: ${SETTLE}s"
  local out
  out=$(probe ${TARGETS[@]+"${TARGETS[@]}"} ${CONTROLS[@]+"${CONTROLS[@]}"}) || die "the probe container did not run (is the image present or pullable?)"

  local fail=0 control_open=0 closed_n=0 line state tgt isctl c2
  for tgt in ${TARGETS[@]+"${TARGETS[@]}"}; do
    state=$(printf '%s\n' "$out" | sed -n "s#^\\([A-Z]*\\) $(printf '%s' "$tgt" | sed 's/[][\\.*^$/]/\\&/g')\$#\\1#p" | head -n1)
    case "$state" in
      CLOSED) echo "PASS  not reachable  $tgt"; closed_n=$((closed_n + 1)) ;;
      OPEN)   echo "FAIL  REACHABLE      $tgt"; fail=1 ;;
      *)      echo "FAIL  no answer from the probe for $tgt"; fail=1 ;;
    esac
  done
  for c2 in ${CONTROLS[@]+"${CONTROLS[@]}"}; do
    state=$(printf '%s\n' "$out" | sed -n "s#^\\([A-Z]*\\) $(printf '%s' "$c2" | sed 's/[][\\.*^$/]/\\&/g')\$#\\1#p" | head -n1)
    if [ "$state" = OPEN ]; then echo "PASS  control reachable   $c2"; control_open=$((control_open + 1))
    else echo "WARN  control NOT reachable $c2"; fi
  done

  echo "----"
  if [ "$fail" -ne 0 ]; then
    echo "RESULT: FAIL, at least one private target is reachable from the public network. Fix the firewall (forward AND input chains) before exposing."
    return 1
  fi
  if [ "$control_open" -eq 0 ] && [ "$NO_CONTROL" -eq 0 ]; then
    echo "RESULT: INCONCLUSIVE, all $closed_n targets are closed but no positive control connected (a container with no connectivity at all"
    echo "        would pass the same way). Give --expect-open HOST:PORT for something it MUST reach (the proxy upstream), or --no-control."
    return 2
  fi
  if [ "$control_open" -eq 0 ]; then
    echo "NOTE: no positive control was used; a PASS here does not prove the probe had connectivity."
    echo "RESULT: PASS, $closed_n targets closed."
  else
    echo "RESULT: PASS, $closed_n targets closed, $control_open control(s) open."
  fi
  return 0
}

self_test() {
  local id rc ok=1
  # global, so that the EXIT trap can still see them
  n_a="" n_b="" l_a="" l_b=""
  id="pubexp-selftest-$$"
  n_a="$id-a"; n_b="$id-b"; l_a="$id-la"; l_b="$id-lb"
  cleanup() { docker rm -f "$l_a" "$l_b" >/dev/null 2>&1 || true; docker network rm "$n_a" "$n_b" >/dev/null 2>&1 || true; }
  trap cleanup EXIT
  docker network create "$n_a" >/dev/null; docker network create "$n_b" >/dev/null
  docker run -d --name "$l_a" --network "$n_a" --read-only --cap-drop ALL "$IMAGE" sh -c 'while true; do nc -l -p 9000 >/dev/null 2>&1; done' >/dev/null
  docker run -d --name "$l_b" --network "$n_b" --read-only --cap-drop ALL "$IMAGE" sh -c 'while true; do nc -l -p 9000 >/dev/null 2>&1; done' >/dev/null
  sleep 2
  local ip_a ip_b
  ip_a=$(docker container inspect "$l_a" -f "{{(index .NetworkSettings.Networks \"$n_a\").IPAddress}}")
  ip_b=$(docker container inspect "$l_b" -f "{{(index .NetworkSettings.Networks \"$n_b\").IPAddress}}")
  echo "== 1. a listener on ANOTHER network is closed, one on the same network is the control: expect PASS (exit 0)"
  if "$0" --network "$n_a" --image "$IMAGE" --timeout 2 --gateway-port 1 --target "$ip_b:9000" --expect-open "$ip_a:9000"; then rc=0; else rc=$?; fi
  [ "$rc" -eq 0 ] || { echo "SELF-TEST FAILED: expected exit 0, got $rc"; ok=0; }
  echo "== 2. the same listener given as a PRIVATE target is reachable: expect FAIL (exit 1)"
  if "$0" --network "$n_a" --image "$IMAGE" --timeout 2 --gateway-port 1 --target "$ip_a:9000" --target "$ip_b:9000"; then rc=0; else rc=$?; fi
  [ "$rc" -eq 1 ] || { echo "SELF-TEST FAILED: expected exit 1, got $rc"; ok=0; }
  echo "== 3. everything closed and no control: expect INCONCLUSIVE (exit 2)"
  if "$0" --network "$n_a" --image "$IMAGE" --timeout 2 --gateway-port 1 --target "$ip_b:9000"; then rc=0; else rc=$?; fi
  [ "$rc" -eq 2 ] || { echo "SELF-TEST FAILED: expected exit 2, got $rc"; ok=0; }
  echo "== 4. a private container is probed by its own addresses and exposed ports (none here: the defaults are closed): expect PASS"
  if "$0" --network "$n_a" --image "$IMAGE" --timeout 2 --gateway-port 1 --private-container "$l_a" --expect-open "$ip_a:9000"; then rc=0; else rc=$?; fi
  [ "$rc" -eq 0 ] || { echo "SELF-TEST FAILED: expected exit 0, got $rc"; ok=0; }
  echo "== 4b. --settle: syntax only (no sleep here, the self-test stays fast): a bad value is refused (exit 2)"
  if "$0" --network "$n_a" --settle x --target "$ip_b:9000" >/dev/null 2>&1; then rc=0; else rc=$?; fi
  [ "$rc" -eq 2 ] || { echo "SELF-TEST FAILED: bad --settle, expected exit 2, got $rc"; ok=0; }
  echo "== 5. --name: refused when the name exists (and that container is left alone), accepted when free, bad names refused"
  if "$0" --network "$n_a" --image "$IMAGE" --timeout 2 --gateway-port 1 --name "$l_a" --target "$ip_b:9000" --expect-open "$ip_a:9000"; then rc=0; else rc=$?; fi
  [ "$rc" -eq 2 ] || { echo "SELF-TEST FAILED: existing name, expected exit 2, got $rc"; ok=0; }
  docker container inspect "$l_a" >/dev/null 2>&1 || { echo "SELF-TEST FAILED: the existing container was removed"; ok=0; }
  if "$0" --network "$n_a" --image "$IMAGE" --timeout 2 --gateway-port 1 --name "$id-probe" --target "$ip_b:9000" --expect-open "$ip_a:9000"; then rc=0; else rc=$?; fi
  [ "$rc" -eq 0 ] || { echo "SELF-TEST FAILED: free name, expected exit 0, got $rc"; ok=0; }
  docker container inspect "$id-probe" >/dev/null 2>&1 && { echo "SELF-TEST FAILED: the probe container was left behind"; ok=0; }
  if "$0" --network "$n_a" --name '-bad name' --target "$ip_b:9000" >/dev/null 2>&1; then rc=0; else rc=$?; fi
  [ "$rc" -eq 2 ] || { echo "SELF-TEST FAILED: bad name, expected exit 2, got $rc"; ok=0; }
  [ "$ok" -eq 1 ] && { echo "SELF-TEST OK"; return 0; }
  return 1
}

if [ "$SELF_TEST" -eq 1 ]; then
  self_test
  exit $?
fi
if run_check; then exit 0; else exit $?; fi
