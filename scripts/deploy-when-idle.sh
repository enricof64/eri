#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Recreate brain-assist only when it is not running a turn (SPEC §217).
#
#   scripts/deploy-when-idle.sh [-t SECONDS] [-i SECONDS] [-n] [-- docker compose args...]
#
#   -t  longest wait for `active_turns == 0` (default 300). After it the deploy
#       goes ahead anyway (exit 0, and the line says it was forced): a deploy
#       that never happens is worse than one that cuts a turn that the restart
#       note and the client's retry already cover.
#   -i  poll interval (default 5)
#   -n  dry run: wait, say what would run, do not run it
#   --  everything after it goes to `docker compose` before `up` (e.g.
#       `-f /path/to/docker-compose.yml --env-file ...`)
#
# `/health` of brain-assist reports `active_turns`: running, detached and
# phone-suspended turns plus open API requests. ERI Code viewer streams are not
# counted (an open screen must not block a deploy). The image has no curl, so the
# number is read with the interpreter that is already there.
set -u

timeout=300
interval=5
dry=0
service=brain-assist
while [ $# -gt 0 ]; do
  case "$1" in
    -t) timeout="${2:?-t needs a number of seconds}"; shift 2 ;;
    -i) interval="${2:?-i needs a number of seconds}"; shift 2 ;;
    -n) dry=1; shift ;;
    --) shift; break ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see -h)" >&2; exit 2 ;;
  esac
done
# A non-number used to blow up in `[ -ge ]` / `sleep` only after the wait had begun
# (and `sleep abc` in a loop spins at full speed).
case "$timeout$interval" in *[!0-9]*) echo "-t and -i must be whole numbers of seconds" >&2; exit 2 ;; esac
[ "$interval" -ge 1 ] || { echo "-i must be at least 1 second" >&2; exit 2; }
compose=(docker compose "$@")

PROBE='import json,urllib.request;print(json.load(urllib.request.urlopen("http://127.0.0.1:8000/health",timeout=3))["active_turns"])'

active() {
  "${compose[@]}" exec -T "$service" python -c "$PROBE" 2>/dev/null | tr -d '[:space:]'
}

start=$(date +%s)
forced=""
while :; do
  n=$(active)
  waited=$(( $(date +%s) - start ))
  case "$n" in
    0) echo "deploy-when-idle: $service idle after ${waited}s (active_turns=0)"; break ;;
    ''|*[!0-9]*) echo "deploy-when-idle: $service not answering on /health (container down, starting, or an image older than this script's health fields): deploying now"
                 forced=" (service not answering)"; break ;;
  esac
  if [ "$waited" -ge "$timeout" ]; then
    echo "deploy-when-idle: still $n active turn(s) after ${waited}s: deploying anyway (forced)"
    forced=" (forced with $n active turn(s))"
    break
  fi
  echo "deploy-when-idle: $n active turn(s), waited ${waited}s of ${timeout}s"
  sleep "$interval"
done

if [ "$dry" -eq 1 ]; then
  echo "deploy-when-idle: dry run, would run: ${compose[*]} up -d $service$forced"
  exit 0
fi
"${compose[@]}" up -d "$service"
rc=$?
echo "deploy-when-idle: up -d $service finished with exit $rc$forced"
exit $rc
