# Going public: the day-of runbook

> **Status (2026-12-18): done. The repository `enricof64/eri` is public.** This page is now the
> historical runbook (and the one to repeat for a fork); the text below is written in the
> tense of the day before the switch.

The repository `enricof64/eri` was private. This is the exact sequence for
switching it to **public with its full history** (pull requests, releases and
download URLs stay as they are, so the installed apps and Obtainium keep
working). Nothing here is done by a script on its own: the switch is the
owner's decision and every step below is explicit.

Companion files:

- `scripts/public-launch.sh`: the GitHub settings to apply right after the
  switch (dry run by default, prints the `gh api` calls; `--apply` runs them).
- `scripts/public-launch-redact-texts.py`: finds and fixes private details in
  PR bodies, comments and release notes (dry run by default).
- `docs/dev/privacy-guard.md`: the rules both of them reuse.

## Decisions of 2026-11-30

These were taken by the owner and override anything below that reads
differently.

1. **Every action on GitHub happens only on the day the repository becomes
   public.** That covers: the corrected PR and release texts (edited
   with `scripts/public-launch-redact-texts.py`, already prepared), turning off
   the self-hosted runners and deleting the runner variables (`CI_RUNNER`, `CI_RUNNER_TESTS`, `ARM64_RUNNER`), making the GHCR packages
   public, applying `scripts/public-launch.sh`, and the runbook steps D1 to D10.
   Before the day nothing is changed on GitHub; everything that can be prepared
   in the repository (documents, scripts, `CODEOWNERS`, the Go module path) is
   prepared by normal pull requests.
2. **The "from scratch" proof comes after publication,** not before: a clean
   clone on a machine that has never seen the project, following
   `docs/install/quickstart.md`, and the written report of what broke (step D8
   and the first-run report CONTRIBUTING asks for). A failure found then is
   fixed by a normal pull request.
3. **Discussions are off at the start** (D4 already says so). Questions go through
   issues and pull request comments; `docs/dev/getting-started.md` and
   `docs/dev/good-first-issues.md` say that. A second channel can be opened
   later if questions pile up.
4. **Fork pull requests:** a maintainer approves the workflow run after a quick review of the
   diff (the full CI then runs by itself), and merges it by hand once its full CI is green. The merge train is not
   used any more (2026-12-01): one feature is one pull request, merged one at a
   time, with the classic CI and a single runner.
5. **No personal name in the repository,** except the licence holder in
   `LICENSE` and `NOTICE`, which is intended. The Go module of `wa-bridge` is
   now `github.com/enricof64/eri/wa-bridge`.

## What goes public, and what does not

| Goes public | Stays private |
|---|---|
| All commits reachable from any ref, **including the 1,500+ commits that only live in `pull/*` refs** (a force-push or a branch delete does not remove them; only GitHub Support can) | Repository **secrets** (names are visible to admins only; values never) |
| Every PR title, body and comment; every release note and asset | Repository **variables** (admins only) |
| The 43 releases (43 on 2026-12-15; `gh release list --limit 300 | wc -l` to recount) and their APK/installer assets | The owner's machine, `.git/config` remotes, the personal blocklist of the privacy guard |
| Issue and PR templates, workflows and their logs | Container images **until their package is made public** (see step D5) |

Accepting this is decision A: *publish as is*. The alternative (a fresh copy
with a squashed history) loses PR links, release URLs and the Obtainium
source, and was rejected.

## T-minus: preparation, all private, no rush

Do these in this order. Each must be green before the day.

1. **Content PRs merged.** README and quickstart in English, issue templates,
   CODEOWNERS, `docs/how-this-is-built.md` linked from the README, this
   runbook and the two scripts.
2. **History scans, on the whole graph.** From a fresh clone with all refs
   (`git fetch origin '+refs/pull/*:refs/remotes/origin/pr/*'`):
   - `gitleaks` with the pinned binary, `--log-opts=--all`: expect 0 with the
     repo config.
   - `scripts/privacy-guard/privacy_guard.py scan --range "--all --no-merges"`
     with the owner's blocklist: findings only in the files the audit already
     accepted (the licence holder's name in `NOTICE`, example
     address ranges in the privacy-guard doc and source). Anything else:
     stop and decide.
   - **Commit metadata** (author and committer name and e-mail, which the two
     scans above do not read, they read added lines): see D1.
3. **Texts.** `scripts/public-launch-redact-texts.py scan` (needs the
   blocklist for the personal-data layer). Fix what it lists with
   `fix --pr N ... [--apply]`; PR/release body edits are external actions and
   keep the previous text in `--backup-dir`. Re-run `scan` until it says
   `clean`. Comments cannot be edited by the tool: edit them by hand.
4. **Images.** The visual review of PNG, GIF and PDF files is done and the
   non-synthetic files (if any) are removed or replaced before the day.
5. **Quiet window.** No release in flight and no full CI running:
   `gh run list --status in_progress`. The Mac and
   Windows builds start only from a `desktop-v*` tag or a dispatch, so
   nothing starts by itself.
6. **Safety copies** (outside the repository):
   - `git clone --mirror` of the private repo (this is also the rollback
     source for the git data);
   - the names of the secrets and variables:
     `gh secret list; gh variable list` (values of variables are saved by
     `public-launch.sh` for `CI_RUNNER`);
   - the list of GHCR packages and their visibility.
7. **Dry run of the settings.** `scripts/public-launch.sh` (dry run) and read
   every command once. Required check names must match what a recent PR head
   shows (`gh api repos/enricof64/eri/commits/<sha>/check-runs`).
8. **Packages.** Confirm which images the installer pulls
   (`.github/images.json`). No entry is marked private any more (the
   `"privata"` mechanism in `images.yml` exists but nothing uses it, and the
   `PRIVATE_IMAGES` variable is empty), so every package of the catalogue can
   become public. What is **not** public-safe is an *old* `code-sandbox` package
   built before agentmemory was removed: it contains a proprietary SDK
   (`THIRD_PARTY_NOTICES.md` 2.1). Only make `code-sandbox` public after a
   package built from a commit that has the removal exists, and check its
   `package-lock.json` has no `@anthropic-ai/claude-agent-sdk`. The owner makes
   the packages public in step D5.

## The day, in order

Everything from D2 to D4 should take a few minutes: until the settings are
applied the repository is open with no ruleset and no secret scanning, so do
them back to back. Nobody can push to the repository except its owner and
collaborators, so the window is about *pull requests from forks*, not about
pushes.

| # | Step | Command / where | Check |
|---|---|---|---|
| D1 | **Last scan = go/no-go.** Repeat gitleaks, the privacy-guard history scan and the texts scan, **and the commit-metadata check** (every commit of the whole graph, pull refs included: `git fetch origin '+refs/pull/*:refs/remotes/origin/pr/*'` first). Any new finding: stop. | as in T-minus 2 and 3, plus `python3 scripts/privacy-guard/commit-metadata.py --require-fingerprints` (author and committer name and e-mail checked against the owner's blocklist and against the generic personal-address rule; prints only counts and the names of the refs that hold a flagged commit, never a value). `python3 scripts/privacy-guard/prepublish.py audit` includes the same identity check as one of its blockers (it does not name refs) | all clean, exit 0. The project's public role address (also the one GitHub web merges use) is on the explicit accept list (`COMMIT_METADATA_ACCEPT` env or `--accept-email ADDR`, supplied at run time because the owner's blocklist matches it and a blocklist hit cannot be allowed in the repo; the file `scripts/privacy-guard/accepted-identities.txt` takes addresses that are not blocklisted): exempt from the two e-mail rules only, name still checked, reported as a count (`accepted N commits`); `--strict-accept` makes the owner's blocklist still fire on it. A flagged commit that lives only in `refs/pull/*` cannot be rewritten. **Decided by the owner on 2026-12-15: the `refs/pull/*` refs and the 96 historical commits carrying the owner's former personal address are an accepted, documented exposure** (no rewrite, no purge); on the main graph the check must be clean |
| D2 | **Switch to public.** | `gh repo edit enricof64/eri --visibility public --accept-visibility-change-consequences` (or Settings, Danger zone) | `gh repo view --json visibility` says `PUBLIC` |
| D3 | **Lock down Actions first.** Outside contributors' workflows wait for approval, the token is read-only, only the listed actions are allowed. | `scripts/public-launch.sh --apply --only actions` | no workflow is queued from a fork |
| D4 | **Security and rules.** Secret scanning, push protection, private vulnerability reporting, the `main` ruleset (PR required, required checks `Checks result` + `Privacy guard` only, no force push, no deletion), release-tag protection, description, topics, Discussions off. | `scripts/public-launch.sh --apply --only security --only ruleset --only repo` | `--only verify` |
| D4b | **Release environment reviewer (mandatory).** The `release` environment holds the `BRAIN_RELEASE_*` secrets and `android-release.yml` uses it, and, before this step, had no required reviewer and no deployment-branch/tag policy (**done: both are set now**): until D4b is done, anyone who can push a tag on the public repository can run a release job with those secrets. Add the owner as Required reviewer (Settings, Environments, `release`) and restrict deployment tags to `v*`. | Settings, Environments | an Android release waits for approval |
| D5 | **Images public.** For each package in `.github/images.json` (none is marked private; for `code-sandbox` see T-minus 8: only a package built after the agentmemory removal): GitHub profile, Packages, the package, Package settings, Change visibility, Public (no API for this). Do not touch the legacy `second-brain/*` and `jarvis-*` packages. | web UI | from a machine **logged out of ghcr.io**: `docker pull ghcr.io/enricof64/eri/eri-brain-api:dev` works |
| D6 | **Self-hosted runners off.** Stop the three runner containers on the server first (a job that starts on a runner while it is being removed fails), then run the script step. It saves each variable's value in the backup directory first, then deletes `CI_RUNNER`, `CI_RUNNER_TESTS` and `ARM64_RUNNER` (`tests.yml` reads `CI_RUNNER_TESTS` before `CI_RUNNER`: leaving it would queue the tests forever). | server: stop the containers; then `scripts/public-launch.sh --apply --only runners` | `gh api repos/enricof64/eri/actions/runners` shows 0; `gh variable list` has **no `CI_RUNNER*` variable** (`CI_RUNNER`, `CI_RUNNER_TESTS`) and no `ARM64_RUNNER`: `gh variable list --json name --jq '[.[].name|select(test("^(CI_RUNNER|ARM64_RUNNER)"))]|length'` prints `0`, and so does the `runner variables left:` line of `--only verify` |
| D7 | **Prove the walls hold.** Open a throwaway PR from a second account's fork: its workflows must wait for approval; after approving, check that the jobs run on `ubuntu-24.04`, see no secret, and that `Checks result` and `Privacy guard` can turn green (the ruleset needs nothing else from a fork). Close it. | web UI | PR shows "workflows awaiting approval" |
| D8 | **Prove the pipelines.** Anonymous `git clone`, anonymous download of a release APK (the Obtainium URL), a normal PR with `ci:full` (jobs now on GitHub-hosted runners), and that the fork PR of D7 can reach a green `Checks result` + `Privacy guard` (its `Full CI` stays pending: expected), and the desktop installers: `gh workflow run desktop-release.yml -f tag=desktop-v0.2.2` (the 0.2.2 run failed only because the private account's billing; see "What changes with a public repository"). | | all green |
| D9 | **Follow-ups in the repo (PRs).** The header of `ios-build.yml` and spec 774 may now be wrong: update them. `docs/dev/ci-policy.md` already describes the `main` ruleset (the old "branch protection is not available" claim is gone), but its "One runner" line stays true only until D6. Comments in workflows that mention `CI_RUNNER` as the normal case. | PR | |
| D10 | **Announce** only after D7 and D8 are green. | | |

### Rollback

`gh repo edit enricof64/eri --visibility private --accept-visibility-change-consequences`
puts the repository back to private within seconds. Be clear about what that
means: it **stops further exposure, it does not take back what was already
fetched**. Anything cloned or forked while it was public stays with whoever
has it; forks are detached and stay public; stars and watchers are lost. This
is why D1 is a hard go/no-go and the whole day is meant to be short.

After a rollback:

1. Re-create the runner variables (`CI_RUNNER`, `CI_RUNNER_TESTS`, `ARM64_RUNNER`, those that existed) from `~/.local/state/eri/public-launch-backup/<NAME>.value` (one file per variable, written by `scripts/public-launch.sh --apply`, outside the checkout; `PUBLIC_LAUNCH_BACKUP_DIR` changes it; `gh variable set <NAME> --body "$(cat <file>)"`)
   and register the runners again (new registration tokens:
   `gh api -X POST repos/enricof64/eri/actions/runners/registration-token`).
2. Set the images that were made public back to private (UI).
3. Rulesets and security settings can stay (they are valid on a private repo
   with Pro, ignored on the free plan); to remove them:
   `gh api repos/enricof64/eri/rulesets` then `-X DELETE .../rulesets/<id>`.
4. If a secret, token or personal datum was seen in the window: rotate or
   replace it, then open a GitHub Support request to purge cached views and
   the unreachable commit. Rewriting history is not an option on the public
   copy (pull refs survive it).

## What changes with a public repository

- **Minutes are free.** Standard GitHub-hosted runners (Linux, Windows and
  macOS) cost nothing on a public repository. Deleting `CI_RUNNER` **and** `CI_RUNNER_TESTS` (and `ARM64_RUNNER`) is enough
  for every job to move to `ubuntu-24.04` (each `runs-on` reads
  `vars.CI_RUNNER`, `tests.yml` reads `vars.CI_RUNNER_TESTS` first, and both fall back to it). The self-hosted runners must go:
  on a public repository they are an invitation to run strangers' code on the
  home server, and the workflows' "same repository only" guard is a second
  line, not the first.
- **Desktop installers.** `desktop-release.yml` already builds on
  `macos-15` (arm64, `.dmg`) and `windows-2022` (`.msi`, WiX downloaded by
  Tauri) with Rust and the Tauri CLI pinned, and earlier releases
  (`desktop-v0.1.x`, `desktop-v0.2.0`) carry `.msi` files, so the Windows leg
  has worked on hosted runners before. The last run (`desktop-v0.2.2`) failed
  on all eight jobs before starting: "recent account payments have failed".
  Public minutes remove that failure. For Windows nothing more is needed to
  *build*; two optional upgrades: Authenticode signing of the `.msi` (no
  SmartScreen warning; needs a certificate or Azure Trusted Signing, none is
  configured) and the Apple notarization secrets, which already exist.
- **Secrets.** Only fork-free triggers see them (tags, dispatch, schedule,
  same-repository PRs); the audit found no `pull_request_target` and no
  `workflow_run`. With "approve all outside contributors" and a read-only
  default token, a fork PR cannot reach them. Thirteen repository secrets stay
  as they are: nothing was found in history, so no rotation is required.
- **Artifacts and retention.** Per-run artifacts keep their short retention
  (1 to 14 days) and the storage quota that blocked uploads while private no
  longer applies. Release assets are permanent and public.
- **URLs.** `github.com/enricof64/eri/releases/download/...` and the raw URLs
  keep working and become anonymous; anything that sent a token to read the
  repo (the apps' updater, Obtainium) still works with or without it.
- **Images.** GHCR packages do not become public with the repository: step D5.
  Until then `./install.sh` fails at the pull with an authorisation error
  (it says to log in or to use `--build`).
- **Scheduled workflows** are paused by GitHub after 60 days without
  repository activity.
- **Required checks.** The ruleset requires `Checks result` and `Privacy guard`,
  the two checks a pull request from a **fork** can also produce. `Full CI` is
  deliberately **not** required: it is a commit status `pr.yml` writes with
  `github.token`, which is read-only on a fork PR (the write only warns), so it
  would stay pending forever and block every outside contribution. It is
  enforced where the code is trusted: the maintainer's merge routine (a private script) merges only
  with `Full CI` = `success`, and the promotion on `main` only reuses a head
  whose `Full CI` starts with `full`. `Checks result` is correct for forks: it
  is computed from `needs.*.result` and the step summary, and a failed status
  write is only a warning. The owner can bypass the ruleset only *through a
  pull request*, never by pushing to `main`.
