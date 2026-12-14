# ADR 0010: A light CLA, signed with a PR comment, no third-party service

- Status: **superseded by [ADR 0011](0011-mpl-2-no-dco-no-cla.md)** (2026-12-13). Kept as history; the CLA, its check and its record were removed.
- Was: proposed (2026-12-03), draft not reviewed by a lawyer

## Context

ERI is AGPL-3.0-only with a DCO sign-off and a grant clause (CONTRIBUTING.md, point 3). The grant is
a non-exclusive licence by conduct, harder to prove than a signature, and says nothing about what the
Maintainer promises back. Commercial licences may be offered on request (as the README says); the main need is to be able
to relicense and ship in app stores without holding a gap in someone else's
contribution. CLA Assistant (the Element/Grafana way, see `docs/legal/licensing-notes.md`) would add a
third-party service and its database of signers' personal data.

## Decision

1. **A one-page inbound CLA** (`docs/legal/CLA.md`, version 1.0): contributor keeps the copyright and
   grants the Maintainer a perpetual, irrevocable, non-exclusive licence to relicense under AGPL-3.0-only
   and any other licence, plus a patent licence limited to the contribution; the Maintainer promises the
   contribution stays available under an OSI-approved licence as part of the source.
2. **Signed by a PR comment**: the exact line `I have read the CLA and agree`, written by the contributor's
   own login on the PR (or ticked in the PR text). No external service, no personal data.
3. **Checked in `checks.yml`** (`cla-check`, next to `dco-check`): the owner, bots, owner/member/collaborator
   authors and an `exempt` list are never required; the agents commit as the owner and are never blocked.
   The list of signers is read from the **base** commit, so a PR cannot sign for itself by editing it.
4. **Recorded by a maintainer-triggered workflow** (`cla-record`) in `.github/cla-signers.json`: login, date,
   CLA version and hash only. The check enforces the CLA `Version:`, not the hash: a typo fix does not
   make everyone sign again; a real change bumps the version.
5. API unreachable: the check warns and passes (like the DCO check); it must not block a merge by failing itself.

## Consequences

- A signature is a public comment on a public PR plus a line in the repository: durable and cheap to
  show, weaker than a hand-signed form. Governing law and venue are deliberately not stated.
- The check re-reads comments only on a run: after commenting, re-run the failed check.
- Rollback: delete the `cla-check` step; the DCO and the grant of point 3 stay in force.
