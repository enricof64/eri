#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# ──────────────────────────────────────────────────────────────────────────────
# "Build once, on the PR; at merge, PROMOTE."
#
# The single place where the logic shared by the heavy workflows lives
# (checks.yml, images.yml, android-apk.yml). They use it through the
# composite action .github/actions/build-una-volta, or directly (the image
# plan, which has to loop over ten services).
#
# Copied from acme-care (branch ci/build-una-volta, PR #122) and adapted: here
# `recupera` does not do shallow fetches in a full clone (see below).
#
# Subcommands:
#
#   cambiato  <pathspec...>
#       Prints `true` if the current event touches at least one of the paths.
#         - pull_request: diff between the base and the PR's trial merge
#           (i.e. the NET changes of the PR, not those of the last push);
#         - push:         diff between `before` and `after`;
#         - `train/*` branch (merge train): diff between the main commit the
#           train is built on (`Train-Base:` trailer) and the tip;
#         - other (workflow_dispatch, ...): always `true`.
#
#   promozione <workflow|-> <artifact|-> <pathspec...>
#       Only on push to the default branch. Writes `key=value` lines suitable
#       for $GITHUB_OUTPUT:
#         promuovibile=true|false  pr_numero=  pr_head_sha=  run_id=
#       `promuovibile=true` ONLY if ALL of this holds:
#         1. the main commit is the merge (or squash/rebase) of a PR found
#            via the API, with `merge_commit_sha` equal to the commit;
#         2. the given paths are IDENTICAL between the PR head and main;
#         3. if a workflow is given: a successful `pull_request` run of it
#            exists on that head (and, if given, with the artifact still
#            available; `{pr}` in the name becomes the PR number).
#
# The paths are git PATHSPECs, not GitHub globs: `brain-assist` covers
# the whole folder, `:(exclude)docs` excludes, `:(glob)` enables `*`/`**`.
# The same paths serve both "did it change?" and "is it identical?": that is
# why we do not use dorny/paths-filter, which would have required two
# different syntaxes for the same list.
#
# FAIL-SAFE, by contract: every doubt (API error, unrecoverable commit,
# PR not found, run not found) produces `cambiato=true` and
# `promuovibile=false`, i.e. "build / run as usual". The script must
# NEVER make a job get skipped because of its own error. The reasons end up
# in the log and in the run summary.
set -uo pipefail

REPO="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY missing}"
SHA="${GITHUB_SHA:?GITHUB_SHA missing}"
EVENTO="${GITHUB_EVENT_NAME:-}"
PAYLOAD="${GITHUB_EVENT_PATH:-/dev/null}"

log() { echo "[build-una-volta] $*" >&2; }

riepilogo() {
  log "$*"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "- $*" >> "$GITHUB_STEP_SUMMARY"; fi
}

evento() { jq -r "$1 // empty" "$PAYLOAD" 2>/dev/null; }

# Fetch a commit by sha (even if the clone is shallow). GitHub's runners
# allow fetching any sha reachable from a ref, including
# refs/pull/N/head, which stay even when the PR branch is deleted.
#
# In a FULL clone (fetch-depth: 0, as in android-apk.yml) the fetch is done
# without --depth: a `--depth=2` there would add a shallow graft right on
# that commit, and `git rev-list --count` (which the APK's versionCode comes
# from) would count 2 instead of the real history.
recupera() {
  local sha="$1" pr="${2:-}" prof=(--depth=2)
  git cat-file -e "${sha}^{commit}" 2>/dev/null && return 0
  [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" = false ] && prof=()
  git fetch --quiet --no-tags "${prof[@]}" origin "$sha" 2>/dev/null && return 0
  if [ -n "$pr" ]; then
    git fetch --quiet --no-tags "${prof[@]}" origin "refs/pull/${pr}/head" 2>/dev/null &&
      git cat-file -e "${sha}^{commit}" 2>/dev/null && return 0
  fi
  return 1
}

cmd_cambiato() {
  local da a
  # Merge train (docs/dev/ci-policy.md): a push (or a manual re-run) on a
  # `train/*` branch is compared with the main commit the train was built on,
  # which the tip commit names in a `Train-Base:` trailer. Without it every
  # file would look changed (new branch, `before` = zeros) and the train would
  # rebuild all images and apps. No trailer / base not fetchable: "everything changed".
  if [[ "${GITHUB_REF:-}" == refs/heads/train/* ]]; then
    a="$SHA"
    da=$(git log -1 --format=%B "$SHA" 2>/dev/null | sed -n 's/^Train-Base: *\([0-9a-f]\{40\}\) *$/\1/p' | head -1)
    if [ -z "$da" ] || ! recupera "$da" || ! recupera "$a"; then
      log "train branch without a fetchable base (Train-Base): treating everything as changed"; echo true; return
    fi
    local filet
    if ! filet=$(git diff --name-only "$da" "$a" -- "$@"); then
      log "git diff failed: treating everything as changed"; echo true; return
    fi
    if [ -n "$filet" ]; then
      log "train: relevant files changed ($da..$a):"; echo "$filet" | head -20 | sed 's/^/    /' >&2
      echo true
    else
      log "train: no relevant files changed ($da..$a)"; echo false
    fi
    return
  fi
  case "$EVENTO" in
    pull_request)
      # GITHUB_SHA here is the trial merge (refs/pull/N/merge): its first
      # parent is the tip of the base. The diff between the two is EXACTLY what
      # the PR brings, even if the branch is behind main.
      a="$SHA"
      # depth=2: a shallow checkout has the commit but not its parent.
      # In a full clone it is not needed, and would even graft a cut.
      if [ "$(git rev-parse --is-shallow-repository 2>/dev/null)" != false ]; then
        git fetch --quiet --no-tags --depth=2 origin "$a" 2>/dev/null || true
      else
        recupera "$a" || true
      fi
      if ! da=$(git rev-parse --verify --quiet "${a}^1"); then
        log "parent of $a not available: treating everything as changed"; echo true; return
      fi
      ;;
    push)
      da=$(evento .before); a="$SHA"
      if [ -z "$da" ] || [ "$da" = "0000000000000000000000000000000000000000" ]; then
        log "push without 'before' (new branch?): treating everything as changed"; echo true; return
      fi
      if ! recupera "$da" || ! recupera "$a"; then
        log "commit $da or $a not fetchable: treating everything as changed"; echo true; return
      fi
      ;;
    *)
      log "event '$EVENTO': no filter, running everything"; echo true; return
      ;;
  esac
  local file
  if ! file=$(git diff --name-only "$da" "$a" -- "$@"); then
    log "git diff failed: treating everything as changed"; echo true; return
  fi
  if [ -n "$file" ]; then
    log "relevant files changed ($da..$a):"; echo "$file" | head -20 | sed 's/^/    /' >&2
    echo true
  else
    log "no relevant files changed ($da..$a)"
    echo false
  fi
}

# Prints "number head_sha" of the PR whose merge produced $SHA, or nothing.
pr_di_merge() {
  local riga numero
  riga=$(gh api "repos/${REPO}/commits/${SHA}/pulls" \
           --jq "[.[] | select(.merged_at != null and .merge_commit_sha == \"${SHA}\")] | first | select(.) | \"\(.number) \(.head.sha)\"" \
           2>/dev/null) || riga=""
  if [ -n "$riga" ]; then echo "$riga"; return; fi
  # Fallback: the commit message. "Merge pull request #N ..." for merges,
  # "Title (#N)" for squashes. The number is verified via the API anyway.
  numero=$(git log -1 --format=%B "$SHA" 2>/dev/null |
           sed -nE '1{s/^Merge pull request #([0-9]+).*/\1/p; s/.*\(#([0-9]+)\)$/\1/p}' | head -1)
  [ -n "$numero" ] || return 0
  gh api "repos/${REPO}/pulls/${numero}" \
     --jq "select(.merged_at != null and .merge_commit_sha == \"${SHA}\") | \"\(.number) \(.head.sha)\"" \
     2>/dev/null || true
}

cmd_promozione() {
  local workflow="$1" artefatto="$2"; shift 2
  local ramo_default
  ramo_default=$(evento .repository.default_branch)
  if [ "$EVENTO" != "push" ] || [ "${GITHUB_REF:-}" != "refs/heads/${ramo_default:-main}" ]; then
    echo "promuovibile=false"; return
  fi

  local pr testa
  read -r pr testa < <(pr_di_merge) || true
  if [ -z "${pr:-}" ] || [ -z "${testa:-}" ]; then
    riepilogo "No merged PR found for ${SHA:0:7} (direct push or API error): building."
    echo "promuovibile=false"; return
  fi
  echo "pr_numero=${pr}"
  echo "pr_head_sha=${testa}"

  if ! recupera "$testa" "$pr" || ! recupera "$SHA"; then
    riepilogo "PR #${pr}: head ${testa:0:7} not fetchable: building."
    echo "promuovibile=false"; return
  fi
  git diff --quiet "$testa" "$SHA" -- "$@"
  case $? in
    0) ;;
    1) riepilogo "PR #${pr}: the relevant paths of main differ from head ${testa:0:7} (PR not up to date with main?): building."
       echo "promuovibile=false"; return ;;
    *) riepilogo "PR #${pr}: comparison failed: building."
       echo "promuovibile=false"; return ;;
  esac

  if [ "$workflow" != "-" ]; then
    local run
    run=$(gh api "repos/${REPO}/actions/workflows/${workflow}/runs?head_sha=${testa}&event=pull_request&status=success&per_page=1" \
            --jq '.workflow_runs[0].id // empty' 2>/dev/null) || run=""
    if [ -z "$run" ]; then
      riepilogo "PR #${pr}: no successful run of ${workflow} on head ${testa:0:7}: running."
      echo "promuovibile=false"; return
    fi
    # Since 2026-11-28 a green pr.yml run can be LIGHT (tests, images
    # and APK skipped). We only trust a head whose "Full CI" status is
    # success and says "full": written by the heavy run of pr.yml.
    if [ "$workflow" = "pr.yml" ]; then
      local pieno
      pieno=$(gh api "repos/${REPO}/commits/${testa}/statuses" \
                --jq '[.[] | select(.context == "Full CI")][0] | select(.state == "success" and (.description | startswith("full") or startswith("completo"))) | .state' \
                2>/dev/null) || pieno=""
      if [ -z "$pieno" ]; then
        riepilogo "PR #${pr}: head ${testa:0:7} has no complete \"Full CI\" (light run only): running."
        echo "promuovibile=false"; return
      fi
    fi
    if [ "$artefatto" != "-" ]; then
      # `{pr}` in the name becomes the number of the PR found.
      artefatto="${artefatto//\{pr\}/$pr}"
      local trovato
      trovato=$(gh api "repos/${REPO}/actions/runs/${run}/artifacts" \
                  --jq ".artifacts[] | select(.name == \"${artefatto}\" and .expired == false) | .id" 2>/dev/null) || trovato=""
      if [ -z "$trovato" ]; then
        riepilogo "PR #${pr}: run ${run} no longer has the artifact ${artefatto}: building."
        echo "promuovibile=false"; return
      fi
    fi
    echo "run_id=${run}"
  fi

  local verifica=""
  [ "$workflow" != "-" ] && verifica=" and successful run of ${workflow}"
  riepilogo "PR #${pr}: paths identical to head ${testa:0:7}${verifica}: ${ESITO_PROMOZIONE:-PROMOTING, no build.}"
  echo "promuovibile=true"
}

sotto="${1:-}"; shift || true
case "$sotto" in
  cambiato)   cmd_cambiato "$@" ;;
  promozione) cmd_promozione "$@" ;;
  *) echo "usage: $0 cambiato <pathspec...> | promozione <workflow|-> <artifact|-> <pathspec...>" >&2; exit 2 ;;
esac
