#!/bin/sh
# agentmemory container entrypoint (PID 1 is tini, this script is its child).
#
# `agentmemory` (the upstream CLI) starts the iii engine as a DETACHED
# process, then runs the worker in its own process. On `docker stop` only the
# CLI would get SIGTERM: the engine would die with the container by SIGKILL,
# before its periodic save (every 2 s), and the last writes would be lost.
# So SIGTERM, and the CLI exiting on its own (crash, startup timeout), both
# go through `agentmemory stop`: worker first, wait for the engine flush, then
# the engine. Give the container a stop grace period of ~30 s.
set -u

stopping=0
stop_all() {
  [ "$stopping" = 1 ] && return
  stopping=1
  agentmemory stop || true
}

trap "stop_all; exit 0" TERM INT HUP

agentmemory "$@" &
cli=$!
wait "$cli"
rc=$?
stop_all
exit "$rc"
