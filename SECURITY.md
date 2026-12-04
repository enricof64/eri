# Security Policy

## Supported versions

Releases are tagged `vMAJOR.MINOR.PATCH` (see the GitHub Releases page). Only
the latest release and `main` are supported: security fixes land on `main`
first and ship in the next release. Older tags do not get backports.

## Reporting a vulnerability

**Do not open a public issue for a security problem.**

Report it privately with GitHub's "Report a vulnerability" form (Security tab,
then Advisories):
https://github.com/enricof64/eri/security/advisories/new

Please include:

- the affected service or path (for example `mem0-api`, `brain-assist`, a
  connector or a tool server) and the commit you tested;
- the steps to reproduce, or a test that fails;
- what an attacker gains: whose data, which credential, which write;
- whether the issue needs a non-default setting such as
  `BRAIN_TRUST_IDENTITY_HEADER=1`.

Do not include real personal data, live tokens or real hostnames in the report.
Use fictional data (`alice`, `bob`, `*.example`).

## What to expect

The project is maintained by one person. Reports are handled on a best-effort
basis; no response or fix time is promised. You will get a reply through the
advisory thread, and you are welcome to ask for a status update there.

## Scope

Reports are most useful when they touch:

- **Identity.** A request acting for a user other than the caller. Identity
  must come from authentication, never from a parameter or prompt. The OIDC
  header is read only when `BRAIN_TRUST_IDENTITY_HEADER=1`; it defaults to `0`.
- **Scopes and isolation.** One person reading or writing another person's
  data without an explicit share.
- **Connector credentials.** Credentials are encrypted at rest and reach a tool
  server only through the signed broker (`X-Brain-Connectors`).
- **Outbound requests (SSRF).** Fetching a URL that came from a user, a
  connector or a document, without the guards in `netguard.py`.
- **Write approvals.** A write that runs without its approval or confirmation.
- **Secrets.** Tokens or secrets in code, logs or URLs.

The full rules are in [`docs/dev/security.md`](docs/dev/security.md). Deployment
notes (reverse proxy, OIDC, backups) are in [`docs/deploy/`](docs/deploy/).

## Key history: the old public Android debug key

Until the repository was recreated (the history before 2026-11 lives in a private archive), the file
`apps/brain-android/keystore/debug.keystore` was committed with the default `android` passwords, so that CI and every
contributor produced APKs that upgrade in place. **That key must be treated as compromised**: anyone could sign an APK
with it.

Where it was used, and what each use is worth today:

| Use | Status |
|---|---|
| Debug APKs of the six Android apps (`*.debug` application ids), built by `_android-app.yml` and signed with it (or with the CI secret `BRAIN_DEBUG_KEYSTORE_B64`, which was made from it) | Never ship them to anyone. Anyone holding an installed debug build also trusts every APK signed with the old key. **Action for the maintainer: replace the secret with a fresh key and reinstall the debug apps; until then the secret is the old key.** |
| The signature permissions `*.debug.permission.SHARE_PROFILE` and `*.debug.permission.LOCAL_BRAIN` | A foreign APK signed with the old key obtains them on a phone with a debug build. Mitigated: the profile share asks the user (on-screen consent); `LocalBrainService` is **disabled in debug builds** (`-Pbrain.debug.localBrain=true` to enable it for development) and, everywhere, only answers allowlisted packages (`LocalBrainCallerPolicy`) |
| `-Pbrain.release.signWithDebugKey=true` | Only to try an R8 build on a test phone; never published |
| Release APKs (`eri-*-<version>.apk` on GitHub Releases, tag `v*`) | **Not affected**: signed only with the dedicated `BRAIN_RELEASE_KEYSTORE_*` key (workflow `android-release.yml` refuses to run without it and never falls back to a debug key). Their application ids and signature permissions carry no `.debug`, so they never share a trust boundary with a debug build |

Since this change: no keystore, `.jks`, `.p12` is in the tree (a unit test, `ClientSecurityTest`, fails if one comes
back), the build no longer reads a committed `keystore/debug.keystore`, and a build with no key configured uses the
per-machine key the Android toolchain generates in `~/.android/debug.keystore` (never shared).
