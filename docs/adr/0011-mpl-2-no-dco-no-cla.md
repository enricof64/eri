# ADR 0011: MPL-2.0, no DCO and no CLA

- Status: **accepted** (2026-12-13). Supersedes ADR 0010 and the AGPL-3.0-only + DCO decision of 2026-11-16 (old PR 341).

## Context

ERI was AGPL-3.0-only with a DCO sign-off, a grant clause and (proposed) a light CLA, so that the
copyright holder could relicense and ship in app stores. In practice that asked every contributor for
more than the project could use, and the network clause of the AGPL kept companies and some self-hosters
away from a project that wants to be easy to adopt.

## Decision

1. The licence is **MPL-2.0** (file-level copyleft). `LICENSE` is the official text.
2. **No DCO and no CLA.** A contribution is offered under the licence of the file it changes (MPL-2.0,
   inbound = outbound, MPL section 2). Nothing is signed; `Signed-off-by` is not checked.
3. No dual (commercial) licence is offered: without a CLA the holder cannot relicense other people's
   work, and MPL-2.0 already allows commercial use.
4. Every first-party source file carries `SPDX-License-Identifier: MPL-2.0`; CI checks it
   (`scripts/spdx-headers.py`, `--changed` for the files of a branch). New files may carry another
   compatible licence; modified files keep MPL-2.0 (`docs/LICENSING.md`).
5. The commit hygiene rules (no session links, no vendor co-author trailers, no personal e-mail,
   `Assisted-by: AI`) stay, in `.github/scripts/commit-check.py`.

## Consequences

- Relicensing again later needs every contributor's consent for their files: do not expect to.
- A hosted modified service need not publish its changes (only distributed files are covered).
- Versions published under MIT or AGPL-3.0-only stay available under those licences for whoever got them.
- The GitHub setting "require contributors to sign off on web-based commits" and any DCO app become
  unnecessary and are switched off by the owner.
