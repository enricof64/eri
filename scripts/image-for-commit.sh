#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# ──────────────────────────────────────────────────────────────────────────────
# image-for-commit.sh SERVICE [COMMIT] [--retag]
#
# Which image should a deploy of COMMIT (default: origin/main) use for SERVICE?
#
# CI tags an image `sha-<7>` only for the commit that built or promoted it, and
# a service whose source did not change keeps its older tag. So "the image of
# commit X" is: the exact tag `sha-<X>` if it exists, else the newest commit
# before X (first-parent history of main, plus the head of each merged PR: its
# `sha-<PR head>` image is what the merge promotes) that HAS a tag and whose
# service paths are identical to X (`git diff --quiet`, same pathspecs as the
# `piano` job of images.yml: .github/images.json + COMUNI).
#
# Prints one line:   <tag> <digest> <image>:<tag>@<digest>   (exit 0)
# Nothing found:     message on stderr, exit 1.  Registry unreachable: exit 2.
#
# --retag  (used by images.yml on push to main): when the match is not the
#          exact tag, also create `sha-<X>` pointing at the same digest
#          (`imagetools create`, no rebuild). This is what guarantees that
#          every main commit has a sha tag for every service.
#
# Env: PREFIX (default ghcr.io/<owner>/<repo> from `git remote`, lowercased),
#      MAX_WALK (default 300 commits).   Needs git history; a shallow clone is
#      deepened. Registry access: `docker` logged in to ghcr.io if private.
set -uo pipefail

SERVICE="${1:-}"; COMMIT="${2:-origin/main}"; RETAG=false
for a in "$@"; do [ "$a" = "--retag" ] && RETAG=true; done
[ "$COMMIT" = "--retag" ] && COMMIT="origin/main"
[ -n "$SERVICE" ] && [ "$SERVICE" != "--retag" ] || { sed -n 3,26p "$0" >&2; exit 64; }

ROOT=$(git rev-parse --show-toplevel) || exit 64
cd "$ROOT"
MAX_WALK="${MAX_WALK:-300}"
if [ -z "${PREFIX:-}" ]; then
  url=$(git remote get-url origin 2>/dev/null) || url=""
  slug=$(sed -E 's#^(git@github.com:|https://([^@/]*@)?github.com/)##; s#\.git$##' <<<"$url")
  PREFIX="ghcr.io/${slug,,}"
fi
IMG="$PREFIX/$SERVICE"

if [ "$(git rev-parse --is-shallow-repository)" = true ]; then
  git fetch --quiet --no-tags --deepen="$((MAX_WALK + 20))" origin 2>/dev/null || true
fi
X=$(git rev-parse --verify --quiet "${COMMIT}^{commit}") || { echo "unknown commit: $COMMIT" >&2; exit 64; }

# Pathspecs of the service: catalogue + COMUNI (the list shared by every image).
CAT=.github/images.json
jq -e --arg s "$SERVICE" '.[]|select(.name==$s)' "$CAT" >/dev/null || { echo "service not in $CAT: $SERVICE" >&2; exit 64; }
mapfile -t P < <(jq -r --arg s "$SERVICE" '.[]|select(.name==$s)|.percorsi[]' "$CAT")
COMUNI=()
eval "$(awk '/COMUNI=\(/{f=1} f{print} f && /'"'"'\)$/{exit}' .github/workflows/images.yml | sed 's/^ *//')"
[ ${#COMUNI[@]} -gt 0 ] || { echo "cannot read COMUNI from images.yml" >&2; exit 64; }
P+=("${COMUNI[@]}")

digest_of() {  # <tag> -> digest on stdout, rc 0 found / 1 missing / 2 registry error
  local out rc
  out=$(docker buildx imagetools inspect "$IMG:$1" --format '{{json .Manifest}}' 2>&1); rc=$?
  if [ $rc -eq 0 ]; then jq -r '.digest // empty' <<<"$out"; return 0; fi
  if grep -qiE 'not found|manifest unknown|404|name unknown' <<<"$out"; then return 1; fi
  echo "$out" | tail -2 >&2; return 2
}

identical() { git diff --quiet "$1" "$X" -- "${P[@]}" 2>/dev/null; }  # rc 0 identical

try() {  # <commit> -> prints result and exits 0 when this commit's tag is usable
  local c="$1" t="sha-${1:0:7}" d rc
  git cat-file -e "$c^{commit}" 2>/dev/null || return 1
  [ "$c" = "$X" ] || identical "$c" || return 1
  d=$(digest_of "$t"); rc=$?
  [ $rc -eq 2 ] && exit 2
  [ $rc -eq 0 ] && [ -n "$d" ] || return 1
  if [ "$t" != "sha-${X:0:7}" ] && $RETAG; then
    docker buildx imagetools create --prefer-index=false -t "$IMG:sha-${X:0:7}" "$IMG:$t" >&2 || exit 2
    echo "retagged $t -> sha-${X:0:7}" >&2
  fi
  echo "$t $d $IMG:$t@$d"; exit 0
}

n=0
while read -r c; do
  n=$((n + 1)); [ $n -gt "$MAX_WALK" ] && break
  try "$c"
  # a merge commit: its second parent is the PR head, whose image the merge promotes
  p2=$(git rev-parse --verify --quiet "$c^2") && try "$p2"
  # The first commit whose paths differ ends the search: the image of an older identical
  # commit would only be right after a revert, and a tagless identical commit above means
  # "never built" (the answer is then to build, not to go back past a change).
  [ "$c" = "$X" ] || identical "$c" || break
done < <(git rev-list --first-parent "$X")
echo "no existing image of $SERVICE identical to ${X:0:7} (searched up to the first change or $MAX_WALK commits): build it" >&2
exit 1
