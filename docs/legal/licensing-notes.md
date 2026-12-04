# Licensing notes (AGPL-3.0-only, DCO, app stores)

Written 2026-11-16 for the change of licence from MIT to **AGPL-3.0-only**.
This is research by the maintainers and their tools, **not legal advice**, and
no lawyer has reviewed it. The owner chose to decide on the strength of
published practice; each open point below therefore ends in a decision, the
precedent behind it, and the risk that is accepted. Things that could not be
verified are marked **(unverified)**. Sources are cited with the date they were
read (all 2026-11-16 unless noted).

## 1. Verdict of the audit

No blocker: nothing we ship or link forbids AGPL-3.0-only. Three kinds of item,
all already known to `THIRD_PARTY_NOTICES.md` and unchanged by the switch.

| Class | Item | Why it is not a blocker |
|---|---|---|
| Needs a look | `@anthropic-ai/claude-agent-sdk` (proprietary, "all rights reserved") inside the `code-sandbox` image, pulled in transitively by agentmemory | A separate third-party Node package run by agentmemory's MCP process, not imported by ERI code: aggregation. It is a redistribution question for the *image* that exists with MIT too. Decision stays as already recorded (install it at run time or keep the image private) |
| Needs a look | `iii` engine, Elastic-2.0 (`agentmemory` image) | Never published; a separate service reached over HTTP |
| Needs a look | Gemma 4 on-device models: the notices said "Gemma Terms of Use"; the page the app links served the Apache-2.0 text | Models are downloaded by the user at run time, never shipped. Row corrected in the notices; re-read the model card of the exact file before each release |
| Needs a look | `elkjs` (EPL-2.0) in the Floorplan skill, `tiny-segmenter` (npm field `SEE LICENSE IN` a URL) | Separate tools in `code-sandbox`; not linked into ERI. `tiny-segmenter` 0.2.0 verified 2026-11-16: the tarball's `LICENSE` is MIT (wrapper) and the linked page is the BSD-3-Clause text of Taku Kudo (2008): both compatible |
| Needs a look | Gradle transitive closure of the Android apps: the direct dependencies are all Apache-2.0/MIT, a full `releaseRuntimeClasspath` report was **not** run | Run it once before the first store release (follow-up) |
| Compatible but narrows commercial licensing | `go.mau.fi/libsignal` GPL-3.0 (`wa-bridge`), `aiostream` GPL-3.0-or-later (`vdirsyncer`) | GPL-3.0 and AGPL-3.0 may be combined (section 13 of both). Those two *images* are GPL-3.0 as a whole and can never be sold under a commercial licence |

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
licence, so "AGPL-3.0-only" in this repository means *except where noted*).
The existing scan of 2026-10-22 in the notices covers the rest.

GPL-2.0-only programs inside base images (busybox, coreutils) are separate
programs in the same image: aggregation, not combination.

## 2. The three questions, answered

### 2.1 Can the owner still sell a commercial licence?

Yes, for **code the owner owns**, and only for that. A licence can only grant
what the licensor holds. It cannot cover:

1. third-party code that stays under its own licence (MIT/Apache/BSD parts pass
   through with their notices: they already allow commercial use, so there is
   nothing to sell and nothing to block);
2. the GPL-3.0 images (`wa-bridge`, `vdirsyncer`);
3. contributions by other people, unless they granted the right (section 2.3);
4. anything whose authorship is unclear (section 3, AI-written code).

**Decision: do it as Element and Grafana do.** AGPL for everybody; a separate
commercial agreement on request (the README points to an issue template). Sell
it as "use without the AGPL obligations for the code the author owns", with no
warranty beyond that and with the third-party notices attached.
Precedents: Element's READMEs say the software "is multi licensed ... (1) AGPL
... (3) under the terms of a paid-for Element Commercial License"
(element-hq/element-web README, read 2026-11-16; Element X iOS: AGPL OR
commercial); Grafana: "distributed under AGPL-3.0-only" with Apache-2.0
exceptions, and a CLA (grafana/grafana README and CONTRIBUTING). MongoDB, Qt
and Mattermost also dual-license: **(unverified, from memory, not re-read)**.
The flip side of CLA-backed relicensing power is trust: MongoDB's 2018 move to
the SSPL, and similar later licence changes by other vendors, cost them
community goodwill and produced forks **(from memory, not re-read)**. The
grant in `CONTRIBUTING.md` is deliberately limited to *adding* licences: what
was published under the AGPL stays under the AGPL.
Nextcloud is the counter-example: GPL/AGPL, no CLA, no commercial licence, and
it makes money from support: viable, but it gives up the option the owner
wants to keep.

Residual risk we accept: versions already published as MIT stay MIT forever
for whoever has them, so a third party may fork the last MIT release and sell
it. Small: the value is in the continuing development.

### 2.2 Apple App Store and Google Play with an AGPL app

**What happened in history (primary sources).**
- FSF, "More about the App Store GPL enforcement", 2010-05-26: Apple's terms add
  restrictions (usage rules, five devices) that clash with the "no further
  restrictions" clause (GPLv2 s.6), "the same analysis applies to all GPL and
  AGPL versions"; the FSF pursued GNU Go and Apple removed it. The post is about
  parties *redistributing* GPL code. It does not say a copyright holder is
  barred from distributing their own code.
- VLC for iOS, removed January 2011 after a *contributor* (not VideoLAN)
  complained; the app returned in July 2013 relicensed to MPL-2.0 (Engadget
  2011-01-08, 2013-07-18; secondary press, **primary VideoLAN statement not
  read**). Lesson: the trouble came from a contributor who owned part of the
  code and did not agree. It is exactly the case the inbound grant covers.
- Nextcloud iOS (README read 2026-11-16): "GPLv3 with Apple app store
  exception" (`COPYING.iOS`): "the copyright holders ... have committed not to
  pursue any license violation that results solely from the conflict between
  the GNU GPLv3 ... and the Apple App Store terms of service". Nextcloud has no
  CLA, so this is a promise by all copyright holders, not a licence change.
- Signal blog "License update" (undated in the page I read, about 2016
  **(date unverified)**): libsignal-protocol-c got an explicit additional
  permission so GPL-compliant apps may use the App Store. Signal-iOS and
  Signal-Android are AGPL-3.0 (their READMEs) and Signal asks contributors for
  a CLA (Signal-iOS CONTRIBUTING: "sign the CLA").
- Element X iOS (AGPL OR commercial), Bitwarden mobile (GPL-3.0 text in its
  repository), Immich (AGPL-3.0 badge in its README) are in the stores;
  whether each relies on sole ownership, an exception or a CLA is **(unverified
  for Bitwarden and Immich)**.

**Google Play and F-Droid.** Signal-Android (AGPL-3.0, README names Google
Play) shows the combination is in daily use. I found no Google Play clause
comparable to Apple's usage rules **(not verified against the current Play
terms)**. F-Droid builds free-software apps from source; AGPL is fine
**(unverified: I read only its contribution guide, not its inclusion policy)**.

**Decision.**
- *While the owner is the only copyright holder:* publish on every store, no
  further paperwork. The licensor is not bound by their own licence; the FSF
  case concerns redistributors. (The general principle is widely held, but I
  know of no court ruling about the App Store **(unverified)**.)
- *Why it can still go wrong:* every outside line in an app makes the maintainer
  a redistributor of that line, with Apple's terms attached: exactly the VLC
  2011 case. This is the reason for the grant in `CONTRIBUTING.md` (point 3).
- *Before the first iOS release:* add a Nextcloud-style non-enforcement
  statement (`COPYING.iOS`-like, text in section 5) so that forks may also use
  the App Store. It does not change the SPDX expression (`AGPL-3.0-only`).
  Not done now: the app is not on the App Store yet and nothing needs it today.
  The Mac desktop app is an ad-hoc-signed, not notarised `.dmg` outside the Mac
  App Store (`desktop-release.yml`), so it is unaffected today.

### 2.3 «DCO is for the App Store, or do I need a CLA for that?»

**Plain answer: the DCO is not for the App Store, and it is not enough on its
own.** Short version:

- The DCO is a statement of *provenance*: "I wrote this, or I may submit it under
  the project's licence" (DCO 1.1, point a-d, developercertificate.org). It
  certifies the right to submit under the project licence (here AGPL). It grants
  the maintainers **no** right to distribute the contribution under Apple's
  terms and **no** right to relicense it commercially.
- Today, with one author (`git shortlog`: one identity over the whole history): no CLA and no grant is needed to ship on any store.
- Once someone else's code is in the app: you need either a CLA, an explicit
  **inbound grant** (what we added), or a §7 additional permission / non-
  enforcement promise by that author.
- A CLA is stronger (a signed, recorded agreement, usually asserting authority
  to grant); an inbound-grant clause is weaker (assent by signing off, no
  signature, harder to prove who read it) but costs the contributor nothing
  extra.

**What comparable projects do** (all primary, read 2026-11-16 unless noted):

| Project | Licence | Contribution mechanism | Commercial licence |
|---|---|---|---|
| Linux kernel | GPL-2.0 | DCO only (`Documentation/process/submitting-patches.rst`) | No, and none possible: copyright is spread over thousands of authors |
| Nextcloud | GPL/AGPL | DCO (`git commit -s`), explicitly **no CLA**, copyright stays with each contributor (iOS README) | No; support is the product |
| Element | AGPL (+GPL, +commercial) | CLA (cla-assistant), "licensed under a Contributor License Agreement" | Yes |
| Grafana | AGPL-3.0-only | CLA (assistant on the PR) | Yes (enterprise) |
| Signal | AGPL-3.0 | CLA | No, but keeps the freedom |
| Tusky (Android, Play + F-Droid), Immich, Mastodon, Bitwarden clients | GPL-3.0 / AGPL-3.0 / GPL-3.0 | No CLA or DCO bot workflow and no CLA/DCO file at the repository root (GitHub API, 2026-11-16); a policy may exist on a docs site **(unverified)** | Not that I found |
| Mattermost, Qt, MongoDB | mixed | CLA or similar **(unverified, not read)** | Yes |

Reading of the table: **none of the projects I checked that sell commercial
licences relies on DCO alone**; they use a CLA. DCO-only projects (Linux, Nextcloud) have given up
relicensing. The grant clause we use is a hybrid with no big-name precedent
that I could verify. The best-known analogue is a CLA that is a paragraph
instead of a form. I looked for a project using exactly "DCO + inbound grant
sentence" and did not find a named one **(unverified: absence of evidence)**.

**Decision: DCO sign-off + the grant in `CONTRIBUTING.md` now; a signed CLA
(CLA Assistant, the Element/Grafana way) the day a substantial outside
contribution is proposed.**
Why this is acceptable at this size: there are no outside contributions today,
so the clause costs nothing and protects the first small ones (typos, a
connector). Friction cost: a contributor must read one paragraph; some
companies' employees cannot agree, and they will walk away. Weaker footing: a
clause accepted by sign-off is a non-exclusive licence by conduct, harder to
prove than a signature. Non-exclusive licences with a right to sublicense do not
need the formalities an assignment or exclusive licence needs in the US
(17 U.S.C. 204(a)) **(my reading, not tested by counsel)**. The owner is in Italy: art. 110 of law 633/1941 asks that a transfer of exploitation rights be *proven in writing* (a rule of proof, not of form) **(quoted from memory, not re-read, and I did not settle whether it covers a non-exclusive licence)**; a `Signed-off-by` line stored in the git history, plus the checkbox in the PR template, is a durable written record that points the right way, but it is weaker than a signature.
How to shrink the risk further, in order of cost: (1) keep a list of outside
contributors and their commits (the `Signed-off-by` lines are the record);
(2) never merge outside code into the store apps or the commercial parts
without the sign-off; (3) if a dispute ever arises, the outside lines can be
rewritten from scratch (the contributions are small by construction); (4) turn
on CLA Assistant when the first non-trivial PR arrives.

*Update 2026-12-03:* instead of a third-party service, the light CLA
([`CLA.md`](CLA.md)) is signed with a PR comment and checked by `cla-check` in CI
(ADR 0010).

## 3. Risks, with a size and a do-this

| Risk | Size | Do this |
|---|---|---|
| Most of the code was written with AI agents under one Git identity. In several jurisdictions copyright needs human authorship; the US Copyright Office's January 2025 report on copyrightability says AI output is protected only where a human contributed expression (selection, arrangement, modification) **(from memory, not re-read; re-fetch before relying on it)** | Real but diffuse: it limits what a licence *covers*, not whether it works | Keep reviewing and shaping the code as a human; sell commercial licences "to the extent of the rights the author holds", never promise exclusivity; do not claim copyright in generated text you did not edit |
| Legacy v1 artwork carries a SynthID/C2PA mark (generative AI) | Small (notification glyphs) | Already declared in the notices; replace the glyphs when convenient |
| The apps' direct dependencies are Apache-2.0/MIT; the transitive Gradle closure was not scanned | Low | Run the Gradle full report before the first store release |
| A contributor refuses the grant | Small | Decline the PR or accept it only outside the store apps and commercial parts |
| Apple/Google change their terms | Out of our hands | Sole-holder status makes it a contract question between owner and store, not a licence one |

## 4. The AGPL network clause, for people who host ERI

Plain language, not legal advice.

- **You run ERI unmodified**, for yourself, your family or your company:
  nothing to do beyond keeping the licence and notices if you pass it on.
- **You modify ERI and other people use your copy over a network** (a hosted
  service, a shared server for your clients): you must offer *those users* the
  complete source of **your modified version** (section 13), under the AGPL, at
  no charge. A public link to your fork is enough.
- **You modify ERI only for yourself**, nobody else connects: nothing to offer.
- **You only configure it** (environment variables, compose files, your own
  connectors outside the modified files): that is not modifying the program.
  Doubt means: publish the fork.
- Images that contain GPL-3.0 parts (`wa-bridge`, `vdirsyncer`) carry GPL-3.0
  duties for those images (source offer when you distribute them).
- Want to host a modified ERI **without** publishing your changes? That is what
  a commercial licence is for (README, Licensing).

## 5. Texts held back for later

Non-enforcement statement for the iOS release (modelled on Nextcloud's
`COPYING.iOS`, quoted above; adapt names):

> The ERI developers are aware that the terms of service of Apple's App Store
> may conflict with rights granted under the GNU Affero General Public License
> version 3. The copyright holders do not wish this conflict to prevent
> otherwise compliant distribution of derived apps through the App Store, and
> commit not to pursue any licence violation that results solely from that
> conflict, as long as you comply with the AGPL in all other respects,
> including source code and licence text.

This works for *our* copyrights; outside contributors' lines are covered by the
grant in `CONTRIBUTING.md`.

## 6. Follow-ups (out of scope of the switch)

1. ~~Source offer to network users~~ Done: `GET /v1/about` of mem0-api and of the
   RAG API return `license` and `source` (`ERI_SOURCE_URL`, default the public
   repository), and `eri about` prints the same link. Still open: a link in the
   web UI footer (it touches the dashboard i18n and UI-lint baselines).
2. ~~SPDX headers~~ Done for first-party source files (`scripts/spdx-headers.py`;
   `--check` runs in `scripts/precheck.sh` and the `checks` workflow). A full REUSE
   configuration (`REUSE.toml` for non-source files such as Markdown, JSON, XML
   and images) is still open.
3. CLA Assistant, ready to switch on.
4. Gradle `releaseRuntimeClasspath` report and `COPYING.iOS`-style statement
   before the first iOS store release.
5. Read the F-Droid inclusion policy and Google Play developer terms for
   anything about open-source licences; confirm the Bitwarden/Immich/Mattermost
   rows above.
6. Re-fetch the US Copyright Office AI report and cite it exactly.

## Sources

- FSF, "More about the App Store GPL enforcement", 2010-05-26: <https://www.fsf.org/blogs/licensing/more-about-the-app-store-gpl-enforcement>
- Engadget, VLC removed 2011-01-08 and back 2013-07-18 (secondary).
- Nextcloud iOS README and `COPYING.iOS`: <https://github.com/nextcloud/ios>; Nextcloud DCO text in `nextcloud/.github` CONTRIBUTING.
- Signal, "License update": <https://signal.org/blog/license-update/>; Signal-Android README (AGPLv3); Signal-iOS CONTRIBUTING (CLA).
- Element Web README and CONTRIBUTING (CLA, AGPL/GPL/commercial); Element X iOS README (AGPL or commercial).
- Grafana README (AGPL-3.0-only) and CONTRIBUTING (CLA).
- Linux kernel `Documentation/process/submitting-patches.rst` (DCO 1.1); developercertificate.org (DCO 1.1 text).
- GNU AGPL-3.0 text, verified identical (whitespace-normalised) to the GitHub licence API body, 2026-11-16, sha256 of the gnu.org file `0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0`.

## Addendum 2026-12-04 (privacy and compliance audit)

Three items the audit left open. None is a legal opinion; each needs the owner's decision (listed in
[`docs/privacy/OWNER-ACTIONS.md`](../privacy/OWNER-ACTIONS.md)).

1. **AGPL-3.0 section 13 (remote network interaction).** The licence asks that users who interact with a *modified*
   version over a network are offered its source. ERI now shows a "Source code · AGPL-3.0" link to the repository in
   the web dashboard (sidebar on desktop, the "More" sheet on mobile). A host that runs a *modified* build must point
   that link at its own source (edit `mem0-dashboard/index.html` and `js/app.js`) and keep it reachable; an unmodified
   build is covered by the public repository.
2. **`@anthropic-ai/claude-agent-sdk` inside `code-sandbox`.** Proprietary, pulled in by `@agentmemory/mcp`, unused by
   ERI. A public `code-sandbox` image redistributes it. The options (install at run time, ask upstream to make it optional,
   or publish the image only privately) are in `THIRD_PARTY_NOTICES.md`; until one is chosen treat the image as not
   redistributable.
3. **Model licences.** Models are never shipped in the repository, only named. The table below is what the install
   docs rely on; re-read the model card of the exact file before relying on a row.

   | Model family | Licence (model card) | Commercial use | Note |
   |---|---|---|---|
   | Qwen3.x chat models, `bge-m3`, Whisper | Apache-2.0 / MIT / MIT | yes | the reference stack for a team edition |
   | Gemma 4 (on-device) | Apache-2.0 on the page read 2026-11-16 | yes | "re-check at each release": earlier Gemma terms were a custom licence |
   | The everyday driver of the reference server (a community fine-tune, "ThinkingCap") | **not Apache-2.0**: the owner's note says PolyForm Small Business | only below that licence's size and revenue limits | it is **not in the repository** and not distributed by it, which is correct; but ERI Team in *another organisation* may not be able to use it. Read the limits in the licence text, and make an Apache-2.0 model the reference driver of any team edition |
