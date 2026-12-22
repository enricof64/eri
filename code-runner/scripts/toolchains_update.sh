#!/bin/bash
# SPDX-License-Identifier: MPL-2.0
# Weekly refresh of the shared toolchain cache of the ERI Code sandboxes (SPEC §135).
#
# Install: cp this file to <dir>/update.sh (the operator's copy), then schedule it, e.g.
#   30 4 * * 0  bash <dir>/update.sh > <dir>/fill.log 2>&1
# Heavy: run it by hand as  nice -n 10 flock -w 1800 <heavy lock> bash <dir>/update.sh
#
# What it does: takes a SNAPSHOT of the filler, the manifest and the warm project
# from the git clone (`git archive`, no long-lived worktree to rot), runs the
# filler in a throwaway container of the sandbox image in use (read from the
# running code-runner container's configuration, never by exec), keeps 3
# generations. `current` moves only after the filler's smoke test passed.
# The last line is always  RESULT OK ...  or  RESULT FAIL ...  (also appended to
# update-history.log: the cron redirect truncates fill.log every run).
#
# Environment (all optional):
#   ERI_TC_DIR    toolchains directory (holds tc/)         default: the directory of this script
#   ERI_TC_CLONE  git clone with origin = the repository    default: /mnt/cache/projects/eri/eri  # privacy-guard: allow
#   ERI_TC_KEEP   generations to keep                       default: 3
#   ERI_TC_FILL_ARGS  extra filler arguments, e.g. --dry-run (resolve everything, download and publish nothing)
#   ERI_TC_REF    git ref to take the filler from (a PR branch to try it before the merge)   default: origin/main
set -uo pipefail

D="${ERI_TC_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
CLONE="${ERI_TC_CLONE:-/mnt/cache/projects/eri/eri}"
KEEP="${ERI_TC_KEEP:-3}"
REF="${ERI_TC_REF:-origin/main}"
FILL_ARGS="${ERI_TC_FILL_ARGS:-}"
HISTORY="$D/update-history.log"
SNAP="$D/.snap"
STEP=start
GEN=""

stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

finish() {
  local rc=$?
  local line
  if [ "$rc" -eq 0 ] && [ "$STEP" = done ]; then
    line="RESULT OK gen=$GEN at=$(stamp)"
  else
    line="RESULT FAIL rc=$rc step=$STEP at=$(stamp)"
  fi
  rm -rf "$SNAP" 2>/dev/null || true
  echo "$line"
  echo "$line" >> "$HISTORY" 2>/dev/null || true
  [ "$STEP" = done ] && [ "$rc" -eq 0 ]
}
trap finish EXIT

# own lock (NOT tc/.fill.lock: the filler takes that one itself, inside the container)
exec 9> "$D/.update.lock"
if ! flock -n 9; then
  STEP=lock
  echo "another update.sh is running on $D"
  exit 75
fi

echo "update.sh $(stamp) dir=$D clone=$CLONE"

STEP=fetch
git -C "$CLONE" fetch -q origin main || exit 10
REV=$(git -C "$CLONE" rev-parse --verify -q "$REF^{commit}") || exit 11
echo "$REF = $REV"

STEP=snapshot
rm -rf "$SNAP"
mkdir -p "$SNAP" || exit 20
git -C "$CLONE" archive "$REV" code-runner/scripts code-runner/toolchains apps/brain-android | tar -x -C "$SNAP" || exit 21
for f in code-runner/scripts/toolchains_fill.py code-runner/scripts/toolchains_catalog.py \
         code-runner/toolchains/toolchains.yaml apps/brain-android/gradlew; do
  [ -s "$SNAP/$f" ] || { echo "missing in the snapshot: $f"; exit 22; }
done

STEP=image
# the sandbox image in use: from the container's configuration (docker inspect), never docker exec
IMG=$(docker inspect code-runner --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null \
      | sed -n 's/^CODE_SANDBOX_IMAGE=//p' | head -1)
[ -n "$IMG" ] || { echo "CODE_SANDBOX_IMAGE not found in the code-runner container"; exit 30; }
echo "image: $IMG"
BEFORE=$(readlink "$D/tc/current" 2>/dev/null || true)

STEP=fill
docker rm -f eri-toolchains-fill >/dev/null 2>&1 || true
# --mount (not -v): a missing source is an error, not a silently created empty directory
nice -n 10 docker run --rm --user 0 --name eri-toolchains-fill \
  --mount "type=bind,src=$D,dst=/out" \
  --mount "type=bind,src=$SNAP/code-runner,dst=/filler,readonly" \
  --mount "type=bind,src=$SNAP/apps/brain-android,dst=/warm/brain-android,readonly" \
  "$IMG" \
  python3 -u /filler/scripts/toolchains_fill.py --root /out/tc \
    --manifest /filler/toolchains/toolchains.yaml --accept-android-licenses \
    --warm-project /warm/brain-android::assembleDebug --keep "$KEEP" $FILL_ARGS || exit 40

case " $FILL_ARGS " in *" --dry-run "*) GEN=dry-run; STEP=done; exit 0;; esac
STEP=verify
AFTER=$(readlink "$D/tc/current" 2>/dev/null || true)
[ -n "$AFTER" ] || { echo "tc/current is missing after the fill"; exit 50; }
[ "$AFTER" != "$BEFORE" ] || { echo "the filler finished but tc/current did not move ($AFTER)"; exit 51; }
[ -s "$D/tc/current/eri-toolchains.json" ] && [ -s "$D/tc/current/TOOLCHAINS.md" ] || { echo "new generation incomplete"; exit 52; }
GEN=$(basename "$AFTER")
STEP=done
exit 0
