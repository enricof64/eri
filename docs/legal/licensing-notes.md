# Licensing notes (MPL-2.0)

Written 2026-11-16 for the change from MIT to AGPL-3.0-only, rewritten 2026-12-13 for the change to
**MPL-2.0** with no DCO and no CLA. This is research by the maintainers and their tools, **not legal
advice**, and no lawyer has reviewed it. Things that could not be verified are marked **(unverified)**.
The practical guide for contributors and users is [`docs/LICENSING.md`](../LICENSING.md); this note keeps
the audit and the reasoning.

## 0. What changed and why

| | Before (2026-11-16 to 2026-12-13) | Now |
|---|---|---|
| Licence | AGPL-3.0-only | MPL-2.0 (file-level copyleft) |
| Inbound | DCO sign-off + a grant clause + a light CLA | MPL-2.0 itself (inbound = outbound, section 2); nothing to sign |
| Commercial licence | possible on request, for code the author owns | not offered: without a CLA the author cannot relicense other people's contributions, and MPL-2.0 already allows commercial use and closed-source combination |
| Network clause | AGPL section 13 (offer the source to network users of a modified version) | none: MPL-2.0 obliges only whoever *distributes* Covered Software |
| Versions already published | MIT (earlier), AGPL-3.0-only (until 2026-12-13) | stay available under the licence they were published with, for whoever obtained them |

Consequences to know about:

- **Why it fits the app stores better.** The copyleft is per file and triggers on distribution, so an app can
  combine MPL files with other code. VLC for iOS returned to the App Store in 2013 relicensed to MPL-2.0
  (secondary press, primary statement **not read**). MPL-2.0 also has built-in compatibility with GPL-2.0+,
  LGPL and AGPL for a "Larger Work" (section 3.3), which is what lets the GPL-3.0 images below exist.
- **What is lost.** Someone may run a modified ERI as a hosted service without publishing the changes
  (only files they *distribute* are covered), and a closed-source product may include ERI files as long as
  the MPL files themselves stay available. That is the accepted trade for a permission-light project.
- **No relicensing power.** Changing licence again would need the consent of every contributor whose code
  is in the files concerned. Plan accordingly.
- **AGPL-era contributions.** Anything contributed before 2026-12-13 came with a grant to the copyright
  holder that includes relicensing; the copyright holder is the one who switched, so those lines are covered. Before relying on that, check
  `git shortlog -sne` for outside authors: the repository history was written by a single identity at the time of writing.
  Code contributed by third parties from now on is MPL-2.0 only.

## 1. Verdict of the audit

No blocker: nothing we ship or link forbids distribution under MPL-2.0. The items below were audited
for AGPL-3.0-only on 2026-11-16, are all known to `THIRD_PARTY_NOTICES.md`, and are unchanged by the
switch to MPL-2.0 (MPL-2.0 is weaker copyleft, so every AGPL-era conclusion holds a fortiori).

| Class | Item | Why it is not a blocker |
|---|---|---|
| Resolved | `@anthropic-ai/claude-agent-sdk` (proprietary, "all rights reserved") used to be baked into the `code-sandbox` image, pulled in transitively by agentmemory | Decided: removed. `@agentmemory/mcp` is no longer in `code-sandbox/tools`, so the lock no longer contains the SDK. Images built before the removal still carry it and must not be made public |
| Resolved | `iii` engine, Elastic-2.0 (former `agentmemory` image) | agentmemory was retired (SPEC §810); nothing of it is built or published |
| Needs a look | Gemma 4 on-device models: the notices said "Gemma Terms of Use"; the page the app links served the Apache-2.0 text | Models are downloaded by the user at run time, never shipped. Row corrected in the notices; re-read the model card of the exact file before each release |
| Needs a look | `elkjs` (EPL-2.0) in the Floorplan skill, `tiny-segmenter` (npm field `SEE LICENSE IN` a URL) | Separate tools in `code-sandbox`; not linked into ERI. `tiny-segmenter` 0.2.0 verified 2026-11-16: the tarball's `LICENSE` is MIT (wrapper) and the linked page is the BSD-3-Clause text of Taku Kudo (2008): both compatible |
| Needs a look | Gradle transitive closure of the Android apps: the direct dependencies are all Apache-2.0/MIT, a full `releaseRuntimeClasspath` report was **not** run | Run it once before the first store release (follow-up) |
| Copyleft, reported | `go.mau.fi/libsignal` GPL-3.0 (`wa-bridge`), `aiostream` GPL-3.0-or-later (`vdirsyncer`) | MPL-2.0 section 3.3 allows MPL files in a larger work under GPL-3.0 (no file carries the "Incompatible With Secondary Licenses" notice). Those two *images* are GPL-3.0 as a whole |

What was read: the repository's own checker (`licence-check.py`, online: 118
declared dependencies, 0 problems); 187 Python packages from every
`requirements.lock` looked up on PyPI (only `aiostream` GPL-3.0, `caldav`/
`icalendar-searcher` GPL-3.0 OR Apache-2.0, and LGPL-3 `psycopg*`,
`recurring-ical-events`, `x-wr-timezone`; no GPL-2.0-only, SSPL, BUSL, Elastic,
PolyForm, non-commercial or empty licence); `cargo metadata --locked` for the
desktop app in a throwaway container (505 crates: MIT/Apache/Unicode/Zlib/ISC/
BSD/MPL-2.0, nothing GPL); both `package-lock.json` files (347 and 120 npm
packages: LGPL-3.0 sharp-libvips, the Anthropic SDK above, nothing else
restrictive); the vendored JS, fonts (Geist, OFL), icons (Apache-2.0) and the
data sources of the chef/health agents (CC BY-SA, ODbL: they keep their own
licence, so "MPL-2.0" in this repository means *except where noted*).
The existing scan of 2026-10-22 in the notices covers the rest.

GPL-2.0-only programs inside base images (busybox, coreutils) are separate
programs in the same image: aggregation, not combination.

## 2. App stores

MPL-2.0 has no clause that clashes with store terms in the way the GPL family is argued to (the 2010 FSF
analysis of the App Store concerned GPL redistribution) **(my reading, not tested by counsel)**. Section 2 of
the licence asks that Covered Software you distribute in Source Code Form stay available in that form, which a
public repository satisfies. No `COPYING.iOS`-style exception is needed; the "Texts held back" of the AGPL
version of this note are withdrawn.

## 3. Risks, with a size and a do-this

| Risk | Size | Do this |
|---|---|---|
| Most of the code was written with AI agents under one Git identity. In several jurisdictions copyright needs human authorship; the US Copyright Office's January 2025 report says AI output is protected only where a human contributed expression **(from memory, not re-read; re-fetch before relying on it)** | Real but diffuse: it limits what a licence *covers*, not whether it works | Keep reviewing and shaping the code as a human; do not claim copyright in generated text you did not edit |
| Legacy v1 artwork carries a SynthID/C2PA mark (generative AI) | Small (notification glyphs) | Already declared in the notices |
| The apps' direct dependencies are Apache-2.0/MIT; the transitive Gradle closure was not scanned | Low | Run the Gradle full report before the first store release |
| A contributor offers code under an incompatible licence (GPL/AGPL) | Small | Decline it or keep it out of the repository (CONTRIBUTING.md) |

## 4. For people who host or embed ERI

Plain language, not legal advice. See [`docs/LICENSING.md`](../LICENSING.md) for the longer version.

- **You run ERI unmodified or modified, for yourself or as a service**: no source offer is required for a
  service. Keep the licence and notices if you pass files on.
- **You distribute ERI files you modified** (a fork, an app, an image): those files stay MPL-2.0 and you must
  make their source available. Your own new files may use another compatible licence.
- Images that contain GPL-3.0 parts (`wa-bridge`, `vdirsyncer`) carry GPL-3.0 duties for those images.

## 5. Follow-ups

1. SPDX headers: first-party source files carry `SPDX-License-Identifier: MPL-2.0`
   (`scripts/spdx-headers.py`; `--check` in `scripts/precheck.sh` and the `checks` workflow, `--changed` for
   the files of a branch). A full REUSE configuration for non-source files is still open.
2. Gradle `releaseRuntimeClasspath` report before the first iOS/Android store release.
3. Read the F-Droid inclusion policy and Google Play developer terms for anything about open-source licences.
4. Re-fetch the US Copyright Office AI report and cite it exactly.
5. GitHub setting: `web_commit_signoff_required` was switched on for the DCO and can be switched off (owner).

## Sources

- Mozilla Public License 2.0, text and FAQ: <https://www.mozilla.org/MPL/2.0/> (the `LICENSE` file is the text
  published there, checked line by line against the SPDX list text; they differ only in the `http`/`https`
  scheme of the Exhibit A URL).
- FSF, "More about the App Store GPL enforcement", 2010-05-26: <https://www.fsf.org/blogs/licensing/more-about-the-app-store-gpl-enforcement>
- Engadget, VLC removed 2011-01-08 and back 2013-07-18 (secondary).

## Addendum 2026-12-04 (privacy and compliance audit)

Three items the audit left open. None is a legal opinion; each needs the owner's decision (listed in
[`docs/privacy/OWNER-ACTIONS.md`](../privacy/OWNER-ACTIONS.md)).

1. **Source link in the web UI.** The dashboard shows a "Source code · MPL-2.0" link to the repository (sidebar on
   desktop, the "More" sheet on mobile). It was added for AGPL-3.0 section 13; MPL-2.0 has no network clause, so it is
   now a courtesy and may be kept or removed freely.
2. **`@anthropic-ai/claude-agent-sdk` inside `code-sandbox`: removed.** It was proprietary, pulled in by
   `@agentmemory/mcp` and unused by ERI. The owner decided agentmemory is gone; the dependency, the lock entries and
   the engine code that launched the MCP server are deleted. Only images built before the removal contain the SDK:
   do not make an old `code-sandbox` package public (see `docs/dev/going-public.md`, D5).
3. **Model licences.** Models are never shipped in the repository, only named. The table below is what the install
   docs rely on; re-read the model card of the exact file before relying on a row.

   | Model family | Licence (model card) | Commercial use | Note |
   |---|---|---|---|
   | Qwen3.x chat models, `bge-m3`, Whisper | Apache-2.0 / MIT / MIT | yes | the reference stack for a team edition |
   | Gemma 4 (on-device) | Apache-2.0 on the page read 2026-11-16 | yes | "re-check at each release": earlier Gemma terms were a custom licence |
   | The everyday driver of the reference server (a community fine-tune, "ThinkingCap") | **not Apache-2.0**: the owner's note says PolyForm Small Business | only below that licence's size and revenue limits | it is **not in the repository** and not distributed by it, which is correct; but ERI Team in *another organisation* may not be able to use it. Read the limits in the licence text, and make an Apache-2.0 model the reference driver of any team edition |
