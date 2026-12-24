#!/bin/sh
# SPDX-License-Identifier: MPL-2.0
# Smoke test of the DEMO SERVER: boot the stack on a throwaway Compose project and network with the invented data, then ask
# the key read route of each module as the review account. OPT-IN: it builds images and takes minutes; it is not part of the
# default test run. On the maintainers' machine run it under the heavy lock:
#
#   nice -n 10 flock -w 3600 "$HEAVY_LOCK" scripts/demo-smoke.sh      # HEAVY_LOCK: your lock file for heavy jobs, if you keep one
#   scripts/demo-smoke.sh --url https://demo.example --token-file /path/to/review-credentials.txt   # an already running demo
#
# Boot mode copies the TRACKED files of this checkout into a temporary folder, writes a .env there with fresh random secrets,
# a project name `eri_demosmoke<pid>`, its own network names and subnet, ports on 127.0.0.1 only, and removes everything
# (containers, volumes, networks, the folder) on exit, success or not. It never reads or writes the checkout's own .env.
# Options: --keep (leave the stack up and print how to stop it), --require contacts,calendar (more modules that must pass, not skip),
#          --profile files|calendar (add a profile to the boot; Files builds a Rust binary: slow).
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$here/.." && pwd)
url= tokenfile= keep=0 require= profiles= filesurl=
while [ $# -gt 0 ]; do
  case "$1" in
    --url) url=$2; shift 2 ;;
    --token-file) tokenfile=$2; shift 2 ;;
    --files-url) filesurl=$2; shift 2 ;;
    --keep) keep=1; shift ;;
    --require) require=$2; shift 2 ;;
    --profile) profiles="$profiles,$2"; shift 2 ;;
    -h|--help) sed -n '3,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "demo-smoke: unknown option $1" >&2; exit 2 ;;
  esac
done

if [ -n "$url" ]; then
  [ -n "$tokenfile" ] || { echo "demo-smoke: --url needs --token-file" >&2; exit 2; }
  exec python3 "$here/demo_smoke_check.py" --url "$url" --token-file "$tokenfile" ${require:+--require "$require"} ${filesurl:+--files-url "$filesurl"}
fi

command -v docker >/dev/null || { echo "demo-smoke: docker is needed (or use --url against a running demo)" >&2; exit 2; }
command -v openssl >/dev/null || { echo "demo-smoke: openssl is needed" >&2; exit 2; }
tmp=$(mktemp -d)
proj="eri_demosmoke$$"
stack="$tmp/stack"
mkdir -p "$stack"
dc() { (cd "$stack" && docker compose "$@"); }
cleanup() {
  if [ "$keep" = 1 ] && [ "${ok:-0}" = 1 ]; then
    echo "kept: cd $stack && docker compose down -v --remove-orphans && rm -rf $tmp"
    return
  fi
  if [ "${ok:-0}" != 1 ]; then      # a failed boot: the last lines of the two services that matter, before they are removed
    echo "==> the stack's logs (last lines), because the run failed:" >&2
    dc logs --no-color --tail 40 eri-core brain-assist 2>&1 | grep -iv 'token\|secret\|password\|authorization' | sed 's/^/    log: /' >&2 || true
  fi
  dc down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT INT TERM

git -C "$root" ls-files -z | tar -C "$root" --null -T - -cf - | tar -C "$stack" -xf -
port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }
pub=$(port); adm=$(port); fpub=$(port)
# a free /24 of the 172.29 range: a subnet another network already holds would make the boot fail or, worse, overlap
used=$(docker network inspect $(docker network ls -q) -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null || true)
oct=
for c in $(seq 200 249); do
  case " $used " in *" 172.29.$c.0/24 "*) ;; *) oct=$c; break ;; esac
done
[ -n "$oct" ] || { echo "demo-smoke: no free 172.29.x.0/24 subnet" >&2; exit 2; }
{
  sed -e "s|^COMPOSE_PROJECT_NAME=.*|COMPOSE_PROJECT_NAME=$proj|" -e "s|^COMPOSE_PROFILES=.*|COMPOSE_PROFILES=calendar$profiles|" \
      -e "s|^DEMO_PUBLIC_BIND=.*|DEMO_PUBLIC_BIND=127.0.0.1:$pub|" -e "s|^#\{0,1\}DEMO_FILES_BIND=.*|DEMO_FILES_BIND=127.0.0.1:$fpub|" -e "s|^DEMO_ADMIN_PORT=.*|DEMO_ADMIN_PORT=$adm|" "$stack/demo/env.demo.example"
  grep -q '^DEMO_FILES_BIND=' "$stack/demo/env.demo.example" || echo "DEMO_FILES_BIND=127.0.0.1:$fpub"
  echo "DEMO_NET_PREFIX=$proj"
  echo "DEMO_SUBNET=172.29.$oct.0/24"
  echo "DEMO_EDGE_IP=172.29.$oct.10"
} > "$stack/.env"
umask 077
for n in POSTGRES_PASSWORD BRAIN_ADMIN_TOKEN BRAIN_REST_TOKEN LLM_API_KEY; do
  sed -i "s|^$n=\$|$n=$(openssl rand -hex 32)|" "$stack/.env"
done
mkdir -p "$stack/demo-secrets"
( umask 077; openssl rand -base64 32 > "$stack/demo-secrets/mail-store.key" )
echo "==> boot ($proj, 127.0.0.1:$pub): building and starting"
dc up -d --build --wait
# A new database needs the versioned migrations (the registry's grants table among them) and one restart: what install.sh does.
dc exec -T eri-core python /app/packages/brain_core/db/migrate.py >/dev/null    # nothing runs the versioned migrations by itself (install.sh does)
dc restart eri-core brain-assist >/dev/null
dc up -d --wait
core() { dc exec -T eri-core "$@"; }
echo "==> seed the invented household"
{ cat "$stack/scripts/demo_world.py"; cat "$stack/scripts/demo-seed.py"; } | core python - seed --modules all
echo "==> review account"
core python - create --server "http://127.0.0.1:$pub" < "$stack/scripts/demo-reviewer.py" > "$tmp/credentials" 2>/dev/null
echo "==> seed again for the review account's twin (and prove it is idempotent)"
{ cat "$stack/scripts/demo_world.py"; cat "$stack/scripts/demo-seed.py"; } | core python - seed --modules all
echo "==> idempotence: a third seed must add nothing"
third=$({ cat "$stack/scripts/demo_world.py"; cat "$stack/scripts/demo-seed.py"; } | core python - seed --modules all)
if printf '%s\n' "$third" | grep -E '^    (notes|chats|mail|tasks|contacts|calendar): [1-9][0-9]* new' >/dev/null; then
  printf '%s\n' "$third" | grep -E '(notes|chats|mail|tasks|contacts|calendar): ' >&2
  echo "FAIL a third seed added rows: the nightly seed is not idempotent" >&2; exit 1
fi
echo "  pass idempotent  a third seed adds nothing"
echo "==> the isolation promises, on the running stack"
code=$(python3 - "$pub" <<'PY'
import sys, urllib.request, urllib.error
base = "http://127.0.0.1:%s" % sys.argv[1]
def st(path):
    try:
        return urllib.request.urlopen(base + path, timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
print(st("/health"), st("/v1/internal/anything"), st("/dashboard"), st("/"))
PY
)
dash=$(python3 - "$adm" <<'PY'
import sys, urllib.request, urllib.error
try:
    print(urllib.request.urlopen("http://127.0.0.1:%s/" % sys.argv[1], timeout=10).status)
except urllib.error.HTTPError as e:
    print(e.code)
PY
)
set -- $code
[ "$1" = 200 ] && [ "$2" = 404 ] && [ "$3" = 404 ] && [ "$4" = 404 ] || { echo "FAIL the door lets through more than /v1 and /health: $code" >&2; exit 1; }
echo "  pass door   /health 200; /v1/internal, /dashboard and / are 404"
[ "$dash" = 200 ] || { echo "FAIL the dashboard does not answer on the operator loopback port (HTTP $dash)" >&2; exit 1; }
echo "  pass admin  the dashboard answers on the operator loopback port, through the door"
if core python -c 'import urllib.request; urllib.request.urlopen("https://example.com", timeout=5)' >/dev/null 2>&1; then
  echo "FAIL a container of the stack reached the Internet" >&2; exit 1
fi
echo "  pass egress a container of the stack cannot reach the Internet"
published=$(dc ps --format '{{.Ports}}' | grep -o '[0-9.]*:[0-9]*->' | grep -vc '^127\.0\.0\.1:' || true)
[ "$published" = 0 ] || { echo "FAIL a port is published beyond 127.0.0.1" >&2; exit 1; }
echo "  pass ports  every published port is on 127.0.0.1"
echo "==> the key read route of each module, as the review account"
# What this boot enables MUST answer: a skip here would hide a broken module. Tasks need a task connector per person, contacts a
# contacts backend, the calendar a provisioned CalDAV account, Finance its native store (see the runbook): they stay skips. Files is required only when the files profile was asked for.
must="identity,brain,notes,chat,mail${require:+,$require}"
case "$profiles" in *files*) must="$must,files"; filesarg="--files-url http://127.0.0.1:$fpub" ;; *) filesarg="" ;; esac
python3 "$here/demo_smoke_check.py" --url "http://127.0.0.1:$pub" --token-file "$tmp/credentials" --require "$must" $filesarg
ok=1
