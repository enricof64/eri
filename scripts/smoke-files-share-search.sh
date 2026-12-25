#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# End-to-end smoke test: ERI Files + ERI Share gateway + ERI Search, as containers on one throwaway network, with fake
# providers (a fake virus scanner, a fake metasearch) and invented data. See docs/dev/smoke-test.md.
#
#   scripts/smoke-files-share-search.sh [--keep] [--no-build]
#
# Touches nothing of production: project, network, containers, volumes and the image are all named tmp-eri-smoke-<rand>,
# the network is `internal` (no way out), nothing is published on the host, no host path is mounted but this checkout's
# scripts/smoke (read-only). Everything is removed on exit, also on Ctrl-C or failure (--keep leaves it for inspection).
# The build is heavy: with ERI_BUILD_LOCK=<file> it takes that lock and waits at most 28 minutes for it.
set -uo pipefail
cd "$(dirname "$0")/.."
keep=0; build=1
for a in "$@"; do case "$a" in --keep) keep=1 ;; --no-build) build=0 ;; *) echo "usage: $0 [--keep] [--no-build]"; exit 2 ;; esac; done

export SMOKE_RAND; SMOKE_RAND=$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
export SMOKE_PROJECT="tmp-eri-smoke-$SMOKE_RAND"
dc() { docker compose -f scripts/smoke/docker-compose.yml "$@"; }

cleanup() {
  rc=$?
  if [ "$keep" = 1 ]; then echo "kept: project $SMOKE_PROJECT (remove: docker compose -p $SMOKE_PROJECT down -v --rmi local)"; exit "$rc"; fi
  rm -rf "$SMOKE_CFG_DIR"
  dc --profile init --profile run down -v --remove-orphans --rmi local >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT INT TERM
SMOKE_CFG_DIR=$(mktemp -d); export SMOKE_CFG_DIR   # one tiny generated file, mounted read-only

# the search gateway's config: a fake SearXNG-shaped provider only; [fetch] only where this source has it
SMOKE_SEARCH_TOML='[server]
listen = "0.0.0.0:8811"
data_dir = "/search-data"
kill_switch_file = "/search-data/KILL"
[providers.searxng]
base_url = "http://fakes:8888"
'
if [ -f rust/bins/eri-search/src/fetch.rs ]; then
  SMOKE_SEARCH_TOML+='[fetch]
enabled = true
'
  export FETCH_EXPECTED=1
fi

chmod 755 "$SMOKE_CFG_DIR"; printf '%s' "$SMOKE_SEARCH_TOML" > "$SMOKE_CFG_DIR/search.toml"; chmod 644 "$SMOKE_CFG_DIR/search.toml"

if [ "$build" = 1 ]; then
  echo "== build =="
  # ERI_BUILD_LOCK: optional lock file shared by heavy builds on a busy host (flock, 28 minutes at most). Unset = no lock.
  if [ -n "${ERI_BUILD_LOCK:-}" ]; then
    nice -n 10 flock -w 1680 "$ERI_BUILD_LOCK" docker compose -f scripts/smoke/docker-compose.yml build files || { echo "build failed or lock wait expired"; exit 1; }
  else
    dc build files || exit 1
  fi
fi

echo "== volumes =="
dc --profile init run --rm -T prep || { echo "prep failed"; exit 1; }

echo "== setup: a space, a device token, a search client token (invented names) =="
dc --profile init run --rm -T files-init space-add --name personal-alice --scope alice || { echo "space-add failed"; exit 1; }
FILES_TOKEN=$(dc --profile init run --rm -T files-init device-add --name alice-phone --scope alice | tail -1) || exit 1
SEARCH_TOKEN=$(dc --profile init run --rm -T search-init token add --name smoke-client 2>/dev/null | tail -1) || exit 1
export FILES_TOKEN SEARCH_TOKEN
[ -n "$FILES_TOKEN" ] && [ -n "$SEARCH_TOKEN" ] || { echo "no token"; exit 1; }

echo "== up, then the checks =="
dc up -d --no-build fakes share files search || { dc logs --tail 40; exit 1; }
dc --profile run run --rm -T driver
rc=$?
if [ $rc != 0 ]; then echo "== logs (last lines) =="; dc logs --tail 25 share files search 2>&1 | sed 's/^/  /'; fi
exit $rc
