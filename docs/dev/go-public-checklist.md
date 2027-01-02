# Go-public checklist for the owner (GitHub settings and secrets)

> **State (2026-12-18): the repository is already PUBLIC.** The sections below
> are kept as the list of GitHub-side settings the workflows depend on; read
> them as "what must be true", not as steps still to do. Checked live on
> 2026-12-18: the environments `release` and `testflight` have a required
> reviewer, `testflight-build` has none, all three have a deployment policy; the
> ruleset `main` requires the checks `Checks result` and `Privacy guard`; the
> ruleset `release tags` protects `v*`, `desktop-v*` and the per-app Android
> tags `brain-v*`, `chat-v*`, `note-v*`, `task-v*`, `phone-v*`, `messaggi-v*`
> (deletion and non-fast-forward blocked); the runner variables `CI_RUNNER*`
> and `ARM64_RUNNER` are gone. The `ios-*-v*` tags are NOT in that ruleset
> yet (section 7).

What the workflows in this repository assume once it is public, and what only
the owner can set up. Names only: no secret value is ever written here.
The day-of runbook is [`going-public.md`](going-public.md); this file is the
list of GitHub-side steps the workflows depend on. Nothing here is done by a
workflow or a script.

## 1. Environments

Create three environments (Settings, Environments); `release` and `testflight` with **Required
reviewers** (the owner) and, if wanted, "prevent self-review" off while the
owner is the only maintainer.

| Environment | Used by | Secrets to move there (from repository secrets) |
| --- | --- | --- |
| `release` | `android-release.yml`, `desktop-release.yml` | `BRAIN_RELEASE_KEYSTORE_B64`, `BRAIN_RELEASE_KEYSTORE_PASSWORD`, `BRAIN_RELEASE_KEY_ALIAS`, `BRAIN_RELEASE_KEY_PASSWORD`, `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_API_ISSUER`, `APPLE_API_KEY`, `APPLE_API_KEY_CONTENT`, `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` |
| `testflight` | `ios-testflight.yml`, job `gate` | none: it is only the approval point (required reviewer = the owner), no secret is read |
| `testflight-build` | `ios-testflight-build.yml` (called by every attempt of every app) | shared: `IOS_DIST_P12_BASE64`, `IOS_DIST_P12_PASSWORD`, `APPLE_TEAM_ID`, `IOS_ASC_KEY_ID`, `IOS_ASC_KEY_ISSUER`, `IOS_ASC_KEY_P8_BASE64`; per app: the profile secrets of the table below; **no reviewer** |

Restrict deployment branches/tags: `release` to tags `v*` and `desktop-v*` (and
`main` for manual runs), `testflight` AND `testflight-build` both to `main` and tags `ios-*-v*` (the iOS tags `ios-<app>-vX.Y.Z`; never `chat-v*`, those are the Android per-app release tags).

Why two TestFlight environments: the retries on a missing macOS runner run inside one workflow run
([`ios-build-ci.md`](ios-build-ci.md), "Retries when GitHub gives no macOS runner"); a re-run would ask the reviewer again. So the reviewer sits on
`testflight` (job `gate`, approved once) and the secrets sit on `testflight-build` (no reviewer), which every attempt uses.
The secrets must NOT be on `testflight`, otherwise the gate job would be able to read them.

**State of `release`.** The environment exists with a required reviewer and
holds the `BRAIN_RELEASE_KEYSTORE_B64`, `BRAIN_RELEASE_KEYSTORE_PASSWORD` and
`BRAIN_RELEASE_KEY_ALIAS` secrets; `android-release.yml` and
`android-promote.yml` declare `environment: release`.
`desktop-release.yml` declares it on the `build` job (the only one reading the `APPLE_*` and
`TAURI_SIGNING_*` secrets; the `release` job that only creates the Release has none). Approval is per
environment per run, so one confirmation releases all eight matrix legs. After the PR is merged, delete
the repository-level copies of those secrets.
`ios-testflight.yml` declares `environment: testflight` (gate) and its build workflow `testflight-build`; the build
fails with the list of the missing secret names until `testflight-build` holds them.

Other secrets stay at repository level: `BRAIN_DEBUG_KEYSTORE_B64`,
`BRAIN_KEYSTORE_PASSWORD`, `BRAIN_KEY_ALIAS`, `BRAIN_KEY_PASSWORD` (debug
signing, passed by name to PR builds) and `RENOVATE_TOKEN` (fine-grained PAT,
repository-scoped; **without** the Workflows scope if the `python-locks` job is
given its own token).

## 2. Apple material for `testflight-build`

Export from the Apple Developer account and Keychain Access on the Mac, then
`base64 -i file | pbcopy` into the secret (never into a file in the repository):

- the **Apple Distribution** certificate with its private key as `.p12`, with a
  password: `IOS_DIST_P12_BASE64`, `IOS_DIST_P12_PASSWORD`;
- the **App Store profiles** of every app to publish, each *named* in the portal as its bundle id, base64 into one secret each
  (the run builds only the apps it was asked for, so an app can be added later: its missing secrets are listed in the failed run):

  | App | Secret | Profile name (= bundle id) |
  | --- | --- | --- |
  | Chat | `IOS_PROFILE_CHAT_IOS_BASE64` / `_SHARE_` / `_WIDGETS_` / `_NSE_BASE64` | `io.github.enricof64.eri.chat.ios` and `.share`, `.widgets`, `.nse` appended |
  | Brain | `IOS_PROFILE_BRAIN_IOS_BASE64`, `IOS_PROFILE_BRAIN_NSE_BASE64` (no share, no widgets) | `io.github.enricof64.eri.brain.ios`, `…brain.ios.nse` |
  | Note | `IOS_PROFILE_NOTE_IOS_BASE64` / `_SHARE_` / `_WIDGETS_` / `_NSE_BASE64` | `io.github.enricof64.eri.notes.ios` and `.share`, `.widgets`, `.nse` |
  | Task | `IOS_PROFILE_TASK_IOS_BASE64` / `_SHARE_` / `_WIDGETS_` / `_NSE_BASE64` | `io.github.enricof64.eri.tasks.ios` and `.share`, `.widgets`, `.nse` |

  | Files | `IOS_PROFILE_FILES_IOS_BASE64` / `_SHARE_` / `_PROVIDER_BASE64` (share and File Provider extensions; no widgets or NSE) | `io.github.enricof64.eri.files.ios` and `.share`, `.provider` appended |
  | Finance | `IOS_PROFILE_FINANCE_IOS_BASE64` (host app only) | `io.github.enricof64.eri.finance.ios` |

  (18 profile secrets in all; the certificate, team id and App Store Connect key are shared by the six apps. Files and Finance are built without push;
  Finance also without the App Group (`testflight.sh` sets `ERI_PUSH=0 ERI_APP_GROUP=0` for it), while Files keeps the App Group for its share and File Provider
  extensions, see `eri-files-ios-provider.md`. If another extension target is added, add its `IOS_PROFILE_<APP>_<TARGET>_BASE64` here, in `ios-release-select.py` `TARGETS`, in `testflight.sh` `EXTRAS` and in the build workflow);
- the 10-character team id: `APPLE_TEAM_ID`;
- an App Store Connect API key (App Manager role): key id, issuer id and the
  `.p8` as base64: `IOS_ASC_KEY_ID`, `IOS_ASC_KEY_ISSUER`, `IOS_ASC_KEY_P8_BASE64`.

The first run should be a `workflow_dispatch` with `upload` off and `apps` set to one app: it stops after
`validate`. Upload happens only with `upload` on (from `main`, with a version) or on a tag
`ios-<app>-vX.Y.Z` (one app per tag).

## 3. Runners

Done at the switch (the variables are gone, jobs run on GitHub-hosted runners). What it was, for a fork or a
rollback:

- Delete the repository variables `CI_RUNNER`, `CI_RUNNER_TESTS` and
  `ARM64_RUNNER` (`scripts/public-launch.sh --apply --only runners` does it and
  keeps their values). Leaving `CI_RUNNER_TESTS` makes `tests.yml` queue forever
  on a runner that no longer exists. Setting `CI_RUNNER` to `"ubuntu-24.04"`
  is equivalent to deleting it, but `CI_RUNNER_TESTS` has to go either way.
- **Deregister the self-hosted runners `eri-1` to `eri-3`** (Settings, Actions,
  Runners) and stop their containers. This is the real protection of the home
  network; the label guard in the workflows is not (see `testing-and-ci.md`).
- Heavy jobs that rely on host paths (`/opt/android-sdk`, `/apk-drop`) fall back
  to GitHub's tooling; check one `ci:full` run after the switch.

## 4. Pull requests from outside

Settings, Actions, General:

- "Fork pull request workflows from outside collaborators": **Require approval
  for all outside collaborators**.
- "Send write tokens to workflows from fork pull requests": **off**.
- "Send secrets and variables to workflows from fork pull requests": **off**.
- Workflow permissions: **read repository contents** by default.
- Allow GitHub Actions to create and approve pull requests: off.

## 5. Allowed actions

Settings, Actions, General, "Actions permissions": allow only GitHub-owned
actions and the third-party ones this repository uses (`astral-sh/setup-uv`,
`gradle/actions`, `renovatebot/github-action`, others listed by
`grep -rh 'uses:' .github | sort -u`), and tick **Require actions to be pinned
to a full-length commit SHA** (all `uses:` here are already SHA-pinned; the
gate «Pinned versions» checks it).

## 6. Security features

Settings, Code security: enable **secret scanning**, **push protection**,
**Dependabot alerts** (Renovate keeps the PRs; alerts add the advisories),
private vulnerability reporting.

## 7. Rulesets

Settings, Rules, Rulesets (no bypass for anyone except the owner):

- `main`: require a pull request, required status checks `Checks result` and
  `Privacy guard` (not `Full CI`: a fork PR cannot write that status, see
  [`ci-policy.md`](ci-policy.md); the maintainer enforces it when merging), block force pushes and deletions, linear history.
- Tags `v*`, `desktop-v*`, the Android per-app tags (`brain-v*`, `chat-v*`, `note-v*`, `task-v*`, `phone-v*`, `messaggi-v*`) and `ios-*-v*`: only the owner can create, and no one can
  update or delete (a tag triggers a signed release or a TestFlight upload). `scripts/public-launch.sh` applies the first ones; add `ios-*-v*` by hand if it is not there.

## 8. One-off full-history privacy scan

Before flipping visibility, scan **all of history, all branches and tags**, not
only the tip: `gitleaks detect --log-opts="--all"` for secrets, plus
`scripts/public-launch-redact-texts.py` for PR/issue/release texts and the
privacy gate (`docs/dev/privacy-guard.md`) for personal data. Fix by rewriting
only if something real turns up; rotate any credential that ever appeared.

**Commit identities (runbook D1).** `scripts/privacy-guard/commit-metadata.py` checks author and
committer of the whole graph. The project's public role address is on the explicit accept list
(env `COMMIT_METADATA_ACCEPT` or `--accept-email`, supplied at run time; file `scripts/privacy-guard/accepted-identities.txt` for non-blocklisted ones; exempt from the e-mail rules only, counted as
`accepted N commits`, name still checked). The owner decided on 2026-12-15 that `refs/pull/*` and
the 96 historical commits with the owner's former personal address are an accepted, documented
exposure: no rewrite, no purge. The check must be clean on the main graph.

## 9. Flip visibility (done)

The visibility was switched to public following the runbook of
[`going-public.md`](going-public.md). Kept for a fork that repeats it: only after 1 to 8,
Settings, General, Danger zone, Change visibility, then the runbook from step D1.
