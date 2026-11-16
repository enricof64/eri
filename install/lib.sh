# install/lib.sh — .env helpers shared by install.sh and install/harden.sh.
# Sourced, never executed. The caller defines die() and warn().
# Portable on purpose: macOS bash 3.2 and BSD tools (no `sed -i`, no GNU-only flags).

# ── .env helpers (no sed -i: BSD and GNU disagree) ──────────────────────────
# get_kv FILE KEY -> the value, quotes removed; empty when absent
get_kv() {
  [ -f "$1" ] || return 0
  K="$2" awk -F= '
    $1 == ENVIRON["K"] { sub(/^[^=]*=/, ""); v = $0 }
    END { if (v ~ /^'\''.*'\''$/ || v ~ /^".*"$/) v = substr(v, 2, length(v) - 2); printf "%s", v }' "$1"
}
# set_kv FILE KEY VALUE -> replaces the KEY= line, or appends it
set_kv() {
  _f="$1"; _k="$2"; _v="$3"
  case "$_v" in
    *"'"*) die "the value of $_k contains a single quote: not supported in $(basename "$_f")" ;;
    *[[:space:]\$\#\"\\]*) _v="'$_v'" ;;
  esac
  _tmp="$(mktemp "${_f}.XXXXXX")"
  K="$_k" V="$_v" awk '
    BEGIN { done = 0 }
    index($0, ENVIRON["K"] "=") == 1 { if (!done) print ENVIRON["K"] "=" ENVIRON["V"]; done = 1; next }
    { print }
    END { if (!done) print ENVIRON["K"] "=" ENVIRON["V"] }' "$_f" > "$_tmp"
  chmod 600 "$_tmp"
  mv "$_tmp" "$_f"
}
has_key() { [ -f "$1" ] && grep -q "^$2=" "$1"; }

gen_secret() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex 32
  else od -An -tx1 -N32 /dev/urandom | tr -d ' \n'; fi
}

# resolve_tag PREFIX MODE "SERVICES" -> sets RESOLVE_TAG (the image tag to pin) and RESOLVE_WHY; no subshell, so both survive.
# Installer and checkout must match, so the tag is read from the CHECKOUT:
#   --build     local-<short sha>   (built here from this very tree; nothing pulled)
#   a release   <x.y.z>             when HEAD is exactly a `vX.Y.Z` tag
#   otherwise   sha-<short sha>     only if EVERY image has it (after a merge only
#                                   the changed services get a new sha- tag)
#   else        latest              (offline, private registry, no git): RESOLVE_WHY says why
# Never an older release: its images would not match this compose file.
resolve_tag() {
  _prefix="$1"; _mode="$2"; _svcs="$3"; RESOLVE_WHY=""; RESOLVE_TAG=latest
  _sha="$(git -C "$ROOT" rev-parse --short=7 HEAD 2>/dev/null || true)"
  if [ -z "$_sha" ]; then RESOLVE_WHY="this is not a git checkout"; return 0; fi
  if [ "$_mode" = build ]; then RESOLVE_TAG="local-$_sha"; return 0; fi
  _cands=""
  _exact="$(git -C "$ROOT" describe --tags --exact-match --match 'v[0-9]*' HEAD 2>/dev/null || true)"
  [ -z "$_exact" ] || _cands="${_exact#v}"
  _cands="$_cands sha-$_sha"
  for _t in $_cands; do
    _all=1
    for _s in $_svcs; do
      docker manifest inspect "$_prefix/$_s:$_t" >/dev/null 2>&1 || { _all=0; break; }
    done
    if [ "$_all" = 1 ]; then RESOLVE_TAG="$_t"; return 0; fi
  done
  RESOLVE_WHY="no release or sha-$_sha tag found on $_prefix for every image (offline, private packages, or a commit between releases)"
}
