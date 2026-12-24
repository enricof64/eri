# SPDX-License-Identifier: MPL-2.0
# Demo data for install.sh (SPEC 831): sourced, never run on its own.
#
#   demo_run seed|reset|status|ask [extra seeder flags or arguments]
#
# The work is done by scripts/demo-seed.py, piped INTO the eri-brain-api container like
# install/smoke.py: the tokens stay in the container's environment and are never
# printed. Needs install.sh's helpers (compose, say, ok, warn) and $ROOT.
demo_run() {
  _cmd="$1"; shift
  _seed="$ROOT/scripts/demo-seed.py"
  [ -f "$_seed" ] || { warn "scripts/demo-seed.py is missing."; return 1; }
  _svc="$(svc_of eri-brain-api)"   # core topology: the API is a role of eri-core
  if ! compose exec -T "$_svc" true >/dev/null 2>&1; then
    warn "the eri-brain-api container is not running: start the stack first (./install.sh), then run this again."
    return 1
  fi
  _rc=0
  # the generator of the invented household goes in front of the seeder (one stream: `python -` reads a single file)
  { cat "$ROOT/scripts/demo_world.py" 2>/dev/null; cat "$_seed"; } | compose exec -T "$_svc" python - "$_cmd" "$@" || _rc=$?
  [ "$_cmd" = seed ] || return "$_rc"        # reset / ask / status: the seeder's own lines are enough
  case "$_rc" in
    0) return 0 ;;
    2) warn "demo data NOT added: this install already holds real data (see above)."; return 2 ;;
    3) warn "demo data NOT added: a demo-* account is not ours (see above); nothing was changed."; return 3 ;;
    *) warn "the demo step did not finish (exit $_rc); nothing outside the demo accounts was touched."; return "$_rc" ;;
  esac
}
