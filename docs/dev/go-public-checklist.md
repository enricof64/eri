# Go-public checklist for the owner (GitHub settings and secrets)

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
([`ios-build-ci.md`](ios-build-ci.md), "Automatic retries"); a re-run would ask the reviewer again. So the reviewer sits on
`testflight` (job `gate`, approved once) and the secrets sit on `testflight-build` (no reviewer), which every attempt uses.
The secrets must NOT be on `testflight`, otherwise the gate job would be able to read them.

**State of `release`.** The environment exists and already holds the
`BRAIN_RELEASE_KEYSTORE_B64`, `BRAIN_RELEASE_KEYSTORE_PASSWORD` and
`BRAIN_RELEASE_KEY_ALIAS` secrets; `android-release.yml` declares
`environment: release`. The **required reviewer is set after the switch to
public** (environment protection rules need a public repository or a paid
plan). `desktop-release.yml` does NOT declare it yet (a
`TODO(roadmap: go-public-release-env)` marks the line): first move the
`APPLE_*` and `TAURI_SIGNING_*` secrets into the environment, then add the line
in a pull request; the other order makes the next desktop release run without
its secrets.
`ios-testflight.yml` declares `environment: testflight` (gate) and its build workflow `testflight-build`, so it
stays blocked until both environments exist and `testflight-build` holds the secrets.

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

  (14 profile secrets in all; the certificate, team id and App Store Connect key are shared by the four apps);
- the 10-character team id: `APPLE_TEAM_ID`;
- an App Store Connect API key (App Manager role): key id, issuer id and the
  `.p8` as base64: `IOS_ASC_KEY_ID`, `IOS_ASC_KEY_ISSUER`, `IOS_ASC_KEY_P8_BASE64`.

The first run should be a `workflow_dispatch` with `upload` off and `apps` set to one app: it stops after
`validate`. Upload happens only with `upload` on (from `main`, with a version) or on a tag
`ios-<app>-vX.Y.Z` (one app per tag).

## 3. Runners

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

- `main`: require a pull request, required status checks (`Checks result` and
  the `Full CI` status), block force pushes and deletions, linear history.
- Tags `v*`, `desktop-v*`, `chat-v*` (and the other Android per-app tags), `ios-*-v*`: only the owner can create, and no one can
  update or delete (a tag triggers a signed release or a TestFlight upload).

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

## 9. Flip visibility

Only after 1 to 8: Settings, General, Danger zone, Change visibility, then the
runbook of [`going-public.md`](going-public.md) from step D1.
