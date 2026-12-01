# SPDX-License-Identifier: AGPL-3.0-only
# install.sh helpers under bash 3.2 (the macOS /bin/bash): install-smoke.yml
# runs this in the bash:3.2.57 image with the repository mounted on /w.
set -eu
die() { echo "DIE $*"; exit 1; }
warn() { echo "WARN $*"; }
say() { echo "SAY $*"; }
INTERACTIVE=0
sed -n '/^# ask VAR/,/^compose() {/p' /w/install.sh | sed '$d' > /tmp/h.sh
. /w/install/lib.sh
. /tmp/h.sh
ENV_FILE=/tmp/e; cp /w/install/minimal.env.example $ENV_FILE
set_kv $ENV_FILE LLM_API_KEY 'sk-a$b#c d'
set_kv $ENV_FILE LLM_MODEL 'qwen/qwen3:8b'
set_kv $ENV_FILE NEWKEY 'x=y'
echo "key=[$(get_kv $ENV_FILE LLM_API_KEY)] model=[$(get_kv $ENV_FILE LLM_MODEL)] new=[$(get_kv $ENV_FILE NEWKEY)] tag=[$(get_kv $ENV_FILE SB_TAG)] missing=[$(get_kv $ENV_FILE NOPE)]"
grep -n "LLM_API_KEY\|LLM_MODEL=\|NEWKEY" $ENV_FILE
LLM_MODEL_DEEP=""; LLM_MODEL=m1
ask LLM_MODEL_DEEP "q" "$LLM_MODEL"; echo "deep=$LLM_MODEL_DEEP"
export TZ=Europe/Rome; ask TZ q UTC; echo "tz=$(get_kv $ENV_FILE TZ)"
has_key $ENV_FILE SEARXNG_URL || echo "no searx key (expected)"
echo "secret=$(gen_secret | wc -c)"
[ "$(get_kv $ENV_FILE LLM_API_KEY)" = 'sk-a$b#c d' ] || die "quoted value"
[ "$(get_kv $ENV_FILE NEWKEY)" = 'x=y' ] || die "value with ="
[ "$LLM_MODEL_DEEP" = m1 ] || die "ask default"
# exported shell value differs from .env: warn, never print the values, shell still wins
set_kv $ENV_FILE LLM_MODEL_FAST from-env-file
out="$( LLM_MODEL_FAST=from-shell-xyz; ask LLM_MODEL_FAST q x )"
case "$out" in *"WARN LLM_MODEL_FAST"*) ;; *) die "no warning when shell and .env differ" ;; esac
case "$out" in *from-shell-xyz*|*from-env-file*) die "a value was printed" ;; esac
[ "$(get_kv $ENV_FILE LLM_MODEL_FAST)" = from-shell-xyz ] || die "the shell value must win"
# same value: no warning
set_kv $ENV_FILE LLM_MODEL_FAST same-val
out="$( LLM_MODEL_FAST=same-val; ask LLM_MODEL_FAST q x )"
case "$out" in *WARN*) die "warning although the values are equal" ;; esac
# localhost is rewritten by install.sh: the difference is expected, no warning
set_kv $ENV_FILE LLM_BASE_URL http://host.docker.internal:8000/v1
out="$( LLM_BASE_URL=http://localhost:8000/v1; ask LLM_BASE_URL q x )"
case "$out" in *WARN*) die "warning for the expected localhost rewrite" ;; esac
# COMPOSE_PROFILES merging (--profile / --with-*): add to what is there, no duplicates, never drop
sed -n '/^has_profile() /p;/^add_profile() /p' /w/install.sh > /tmp/p.sh
. /tmp/p.sh
PROFILES=""; add_profile search; add_profile calendar; add_profile search
[ "$PROFILES" = "search,calendar" ] || die "profiles merge: [$PROFILES]"
PROFILES="rerank,custom"; add_profile search
[ "$PROFILES" = "rerank,custom,search" ] || die "an existing profile was lost: [$PROFILES]"
has_profile custom || die "has_profile misses a middle item"
has_profile cust && die "has_profile matched a prefix"
echo "profiles ok"
echo "bash $BASH_VERSION: helpers ok"
