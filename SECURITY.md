# Security Policy

## Supported versions

The project has no tagged release yet. Only `main` is supported: security
fixes land there.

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
