#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# public-launch.sh - the GitHub settings to apply the moment the repository
# becomes public. Runbook: docs/dev/going-public.md (read it first).
#
#   scripts/public-launch.sh                  dry run (default): PRINTS the gh commands, runs nothing
#   scripts/public-launch.sh --apply          runs them (the repository must already be public)
#   scripts/public-launch.sh --only <step>    one step only (repeatable). Steps:
#                                             repo security actions ruleset runners verify
#   scripts/public-launch.sh --repo owner/name   another repository (a rehearsal on a throwaway repo)
#
# Why a script: most of these settings do not exist on a private repository on
# the free plan (rulesets, secret scanning, push protection, the approval of
# outside contributors' workflows), so they cannot be set, or even tested,
# before the switch. Having them in one reviewed file makes the minutes
# after the switch a checklist instead of a hunt through Settings pages.
#
# Safe to re-run: every call is a PUT/PATCH of a final state, except the
# rulesets, which are looked up by name first and updated in place.
# Needs: gh logged in as the repository owner (admin), jq.
# Prints no secret and reads none.
set -euo pipefail

REPO="enricof64/eri"
APPLY=0
ONLY=()
DESCRIPTION="ERI - a self-hosted second brain and assistant: memories, documents, chat, tasks, voice. MPL-2.0."
TOPICS=(second-brain self-hosted ai-assistant rag mcp llm docker android kotlin-multiplatform homelab mpl-2-0)
# Required status checks on main (the names the merge tooling and the CI write
# on every PR head; see docs/dev/ci-policy.md). Only checks a PR from a FORK can
# produce: `Full CI` is a commit status pr.yml writes with github.token, which
# is read-only on a fork PR, so requiring it would block every outside
# contributor forever. It stays enforced by the merge tooling (merge2.sh) and
# by the promotion on main, which only trusts a head with Full CI = full.
REQUIRED_CHECKS=("Checks result" "Privacy guard")
# Third-party actions the workflows use (all pinned by commit SHA).
ALLOWED_ACTIONS=("gradle/actions/*" "docker/*" "android-actions/setup-android@*" "renovatebot/github-action@*" "astral-sh/setup-uv@*")
RUNNERS=(eri-1 eri-2 eri-3)
RUNNER_VARS=(CI_RUNNER CI_RUNNER_TESTS ARM64_RUNNER)   # every repository variable that can name a self-hosted runner

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY=1 ;;
    --dry-run) APPLY=0 ;;
    --only) shift; ONLY+=("${1:?--only needs a step}") ;;
    --repo) shift; REPO="${1:?--repo needs owner/name}" ;;
    -h|--help) usage 0 ;;
    *) echo "unknown option: $1" >&2; usage 2 ;;
  esac
  shift
done

# A misspelt --only used to match nothing, apply nothing and exit 0 ("done").
for _s in ${ONLY[@]+"${ONLY[@]}"}; do
  case "$_s" in repo|security|actions|ruleset|runners|verify) ;; *) echo "unknown step for --only: $_s (repo security actions ruleset runners verify)" >&2; exit 2 ;; esac
done
# a --repo is owner/name and nothing else: it ends up in API paths
case "$REPO" in */*/*|*[!A-Za-z0-9._/-]*|/*|*/|"") echo "--repo must look like owner/name, got '$REPO'" >&2; exit 2 ;; esac
case "$REPO" in */*) ;; *) echo "--repo must look like owner/name, got '$REPO'" >&2; exit 2 ;; esac
case "${REPO%%/*}/${REPO#*/}" in ./*|../*|*/.|*/..) echo "--repo must look like owner/name, got '$REPO'" >&2; exit 2 ;; esac
# say which step stopped the run: every step is idempotent, so the fix is to re-run it
trap 'rc=$?; [ "$rc" = 0 ] || echo "public-launch: stopped (exit $rc) after: ${LAST_STEP:-start}. Fix the cause and re-run (every step can be repeated)." >&2' EXIT
want() { [ ${#ONLY[@]} -eq 0 ] && return 0; local s; for s in "${ONLY[@]}"; do [ "$s" = "$1" ] && return 0; done; return 1; }
say() { LAST_STEP="$*"; printf '\n== %s\n' "$*"; }
# run <description> -- <command...>: print in dry run, execute with --apply.
# A JSON body, when there is one, goes in $BODY and is printed too.
BODY=""
run() {
  local what="$1"; shift; [ "${1:-}" = "--" ] && shift
  printf '  - %s\n' "$what"
  printf '      $'; printf ' %q' "$@"; printf '\n'
  [ -n "$BODY" ] && printf '%s\n' "$BODY" | sed 's/^/      | /'
  if [ "$APPLY" = 1 ]; then
    if [ -n "$BODY" ]; then printf '%s' "$BODY" | "$@" >/dev/null; else "$@" >/dev/null; fi
    echo "      done"
  fi
  BODY=""
}

if [ "$APPLY" = 1 ]; then
  command -v gh >/dev/null && command -v jq >/dev/null || { echo "gh and jq are required" >&2; exit 2; }
  vis=$(gh repo view "$REPO" --json visibility --jq .visibility)
  [ "$vis" = PUBLIC ] || { echo "refusing to --apply: $REPO is $vis, not PUBLIC (see docs/dev/going-public.md)" >&2; exit 2; }
  echo "APPLY on $REPO"
else
  echo "DRY RUN on $REPO: nothing is executed. Re-run with --apply once the repository is public."
fi
API=(gh api -H "X-GitHub-Api-Version: 2022-11-28")

# ── repo: description, topics, features ─────────────────────────────────────
if want repo; then
  say "repo: description, topics, features"
  BODY=$(jq -n --arg d "$DESCRIPTION" '{description:$d, has_discussions:false, has_wiki:false, has_projects:false, delete_branch_on_merge:true}')
  run "description; Discussions, Wiki and Projects off; head branches deleted on merge" -- "${API[@]}" -X PATCH "repos/$REPO" --input -
  BODY=$(printf '%s\n' "${TOPICS[@]}" | jq -R . | jq -s '{names:.}')
  run "topics" -- "${API[@]}" -X PUT "repos/$REPO/topics" --input -
fi

# ── security: secret scanning, push protection, private reports, alerts ─────
if want security; then
  say "security"
  BODY='{"security_and_analysis":{"secret_scanning":{"status":"enabled"},"secret_scanning_push_protection":{"status":"enabled"}}}'
  run "secret scanning + push protection" -- "${API[@]}" -X PATCH "repos/$REPO" --input -
  run "private vulnerability reporting (SECURITY.md points to the advisory form)" -- "${API[@]}" -X PUT "repos/$REPO/private-vulnerability-reporting"
  run "Dependabot alerts (updates stay with Renovate)" -- "${API[@]}" -X PUT "repos/$REPO/vulnerability-alerts"
fi

# ── actions: outside contributors, token, allowed actions ───────────────────
if want actions; then
  say "actions"
  BODY='{"approval_policy":"all_external_contributors"}'
  run "workflows of ANY outside contributor wait for an owner's approval" -- "${API[@]}" -X PUT "repos/$REPO/actions/permissions/fork-pr-contributor-approval" --input -
  BODY='{"default_workflow_permissions":"read","can_approve_pull_request_reviews":false}'
  run "the workflow token is read-only by default and cannot approve PRs" -- "${API[@]}" -X PUT "repos/$REPO/actions/permissions/workflow" --input -
  BODY='{"enabled":true,"allowed_actions":"selected","sha_pinning_required":true}'
  run "only GitHub's, verified-pattern and listed actions; every 'uses:' must be a full commit SHA" -- "${API[@]}" -X PUT "repos/$REPO/actions/permissions" --input -
  BODY=$(printf '%s\n' "${ALLOWED_ACTIONS[@]}" | jq -R . | jq -s '{github_owned_allowed:true, verified_allowed:false, patterns_allowed:.}')
  run "the third-party actions the workflows use" -- "${API[@]}" -X PUT "repos/$REPO/actions/permissions/selected-actions" --input -
fi

# ── ruleset: main and release tags ──────────────────────────────────────────
# Created by name, updated in place on a re-run. The owner (repository admin)
# bypasses only THROUGH a pull request, never by pushing: that is what the merge
# tooling does anyway.
upsert_ruleset() {  # <name> ; the JSON is in $BODY
  local name="$1" id
  if [ "$APPLY" = 1 ]; then
    id=$("${API[@]}" "repos/$REPO/rulesets" --jq ".[]|select(.name==\"$name\")|.id" | head -1)
    if [ -n "$id" ]; then run "update ruleset '$name' (#$id)" -- "${API[@]}" -X PUT "repos/$REPO/rulesets/$id" --input -; return; fi
  fi
  run "create ruleset '$name'" -- "${API[@]}" -X POST "repos/$REPO/rulesets" --input -
}
if want ruleset; then
  say "ruleset"
  checks=$(printf '%s\n' "${REQUIRED_CHECKS[@]}" | jq -R '{context:.}' | jq -s .)
  BODY=$(jq -n --argjson checks "$checks" '{
    name:"main", target:"branch", enforcement:"active",
    conditions:{ref_name:{include:["~DEFAULT_BRANCH"],exclude:[]}},
    bypass_actors:[{actor_id:5,actor_type:"RepositoryRole",bypass_mode:"pull_request"}],
    rules:[
      {type:"deletion"},
      {type:"non_fast_forward"},
      {type:"required_linear_history"},
      {type:"pull_request",parameters:{required_approving_review_count:0,dismiss_stale_reviews_on_push:true,
         require_code_owner_review:false,require_last_push_approval:false,required_review_thread_resolution:true}},
      {type:"required_status_checks",parameters:{strict_required_status_checks_policy:false,required_status_checks:$checks}}
    ]}')
  upsert_ruleset main
  BODY='{"name":"release tags","target":"tag","enforcement":"active",
    "conditions":{"ref_name":{"include":["refs/tags/v*","refs/tags/desktop-v*","refs/tags/brain-v*","refs/tags/chat-v*","refs/tags/note-v*","refs/tags/task-v*","refs/tags/phone-v*","refs/tags/messaggi-v*","refs/tags/ios-*-v*"],"exclude":[]}},
    "bypass_actors":[{"actor_id":5,"actor_type":"RepositoryRole","bypass_mode":"always"}],
    "rules":[{"type":"deletion"},{"type":"non_fast_forward"}]}'
  upsert_ruleset "release tags"
fi

# ── runners and the runner variables ───────────────────────────────────────
# Without them every job falls back to GitHub's ubuntu-24.04 (free minutes on a
# public repository). CI_RUNNER and CI_RUNNER_TESTS (tests.yml reads it first)
# both point at the self-hosted runners; ARM64_RUNNER (images-arm64.yml) can too.
# ALL of them go, otherwise a job queues forever on a runner that no longer
# exists. The containers behind eri-1..3 are stopped on the server by hand:
# this only removes their registration.
if want runners; then
  say "runners"
  # Outside the checkout on purpose: a `public-launch-backup/` in the working tree is one
  # `git add -A` away from the public repository.
  BACKUP_DIR="${PUBLIC_LAUNCH_BACKUP_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/eri/public-launch-backup}"
  [ "$APPLY" = 1 ] && ( umask 077; mkdir -p "$BACKUP_DIR" )
  for v in "${RUNNER_VARS[@]}"; do
    present=true
    if [ "$APPLY" = 1 ]; then
      # keep the value first (a JSON label list, not a secret): going back to private needs it
      if ( umask 077; "${API[@]}" "repos/$REPO/actions/variables/$v" --jq .value > "$BACKUP_DIR/$v.value" 2>/dev/null ); then
        echo "  - $v value saved in $BACKUP_DIR/$v.value (going back to private needs it)"
      else
        rm -f "$BACKUP_DIR/$v.value"; present=false; echo "  - $v: not set, skipped"
      fi
    else echo "  - $v: value would be saved in \$PUBLIC_LAUNCH_BACKUP_DIR/$v.value first"; fi
    [ "$present" = true ] && run "delete the $v variable (jobs go back to ubuntu-24.04)" -- "${API[@]}" -X DELETE "repos/$REPO/actions/variables/$v"
  done
  for r in "${RUNNERS[@]}"; do
    if [ "$APPLY" = 1 ]; then
      id=$("${API[@]}" "repos/$REPO/actions/runners" --jq ".runners[]|select(.name==\"$r\")|.id")
      [ -n "$id" ] || { echo "  - runner $r: not registered, skipped"; continue; }
    else id="<id of $r>"; fi
    run "remove the self-hosted runner $r" -- "${API[@]}" -X DELETE "repos/$REPO/actions/runners/$id"
  done
fi

# ── verify: read everything back (read-only, runs in dry run too) ───────────
if want verify; then
  say "verify (read-only)"
  if [ "$APPLY" = 1 ]; then
    "${API[@]}" "repos/$REPO" --jq '"visibility=\(.visibility) discussions=\(.has_discussions) secret_scanning=\(.security_and_analysis.secret_scanning.status) push_protection=\(.security_and_analysis.secret_scanning_push_protection.status)"'
    "${API[@]}" "repos/$REPO/private-vulnerability-reporting" --jq '"private_vulnerability_reporting=\(.enabled)"'
    "${API[@]}" "repos/$REPO/actions/permissions/fork-pr-contributor-approval" --jq '"fork_approval=\(.approval_policy)"'
    "${API[@]}" "repos/$REPO/rulesets" --jq '.[]|"ruleset \(.name) \(.enforcement)"'
    "${API[@]}" "repos/$REPO/actions/variables" --jq '"variables: \([.variables[].name]|join(","))"'
    "${API[@]}" "repos/$REPO/actions/runners" --jq '"self-hosted runners left: \(.total_count)"'
    left=$("${API[@]}" "repos/$REPO/actions/variables" --jq '[.variables[].name|select(test("^(CI_RUNNER|ARM64_RUNNER)"))]|join(",")')
    [ -z "$left" ] && echo "runner variables left: none" || echo "WARNING runner variables left: $left (D6 wants none)"
  else
    echo "  (would read back: repo flags, private reporting, fork approval, rulesets, variables, runners)"
  fi
fi

cat <<'EOF'

NOT doable through the API (do by hand, docs/dev/going-public.md):
  - GHCR packages: Package settings -> Change visibility -> Public, for every
    image the installer pulls (everything in .github/images.json: none is marked
    private; code-sandbox only if built after the agentmemory removal, see
    T-minus 8); link each to the repository.
  - Pages / social preview image (optional).
EOF
