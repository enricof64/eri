[Index](README.md)

# ERI Share: what is done and what is missing

Audit of 2026-12-25 against `origin/main`: the specs ([eri-files-share-links.md](eri-files-share-links.md), [share-sources.md](share-sources.md),
[operate/share-gateway.md](../operate/share-gateway.md), [operate/share-links.md](../operate/share-links.md)) compared with the code
(`rust/bins/eri-share`, `rust/crates/eri-share-core`, `rust/bins/eri-files-server/src/sharelinks.rs`, `attachment-gate`, `brain-assist/assist/share_*.py`,
the Files clients). Hosts and addresses never appear here; deployment facts live outside the repository.

Every row says where the proof is. Nothing in this page is a plan to change a decision: the decisions below are binding.

## Decisions (binding)

| # | Decision | Where it lives |
|---|---|---|
| 1 | A link lasts 7 days unless the creator asks otherwise; at most 90; the instance can lower the ceiling | `ERI_FILES_SHARE_MAX_LIFE_DAYS`, `config.rs` (`MAX_LIFE_DAYS`), `sharelinks.rs` (`parse_req`) |
| 2 | No size or count limit by default; each one is an optional setting | `ERI_FILES_SHARE_MAX_MB`, `_MAX_ACTIVE`, `_QUOTA_MB`, `_PERSON_LIMITS` (`0` = none) |
| 3 | Virus scan on; a file above the scanner's limit is allowed and shown as "not scanned"; the file goes to the scanner as a stream | `ERI_FILES_SHARE_SCAN`, `_SCAN_OVER_LIMIT=allow_unscanned`, `scan_one` (`request_reader`), gate stream scan |
| 4 | The abuse address answers with a fixed text, copies the owner and feeds a notify-only agent | mail server rule plus a notify-only mail profile; recipe in [operate/share-abuse.md](../operate/share-abuse.md) |
| 5 | The public name is reused at the cutover, reached directly (no tunnel) | [operate/share-gateway.md](../operate/share-gateway.md) section 6 |
| 6 | The previous service is stopped, not deleted, and kept for 14 days | section 6 of the same page |

## Done (verified in code and tests)

| Piece | Evidence |
|---|---|
| Expiry: default 7, ceiling 90, lower ceiling configurable, extensions capped at creation + ceiling | `config.rs` tests, `sharelinks.rs` `max_days`/`update`; gateway serves up to 90 days; Android `ShareRules` |
| Limits off by default, per-person overrides | `config.rs` test `share_limits_are_off_by_default_and_a_person_can_override` |
| Scan on by default, fail closed when the scanner is down, "not scanned" for over-limit files and per file in the manifest | `sharelinks.rs` (`Scan`, `verdict_of`), `eri-share-core` manifest `unscanned`, gateway test `an_unscanned_bundle_says_so` |
| "Not scanned" end to end: gateway page (EN/IT/FR), link list and detail API (`scan`), Android Files UI, assistant card | `page.rs`, `ShareLinksUi.kt` (`ScanLabel`), `share_eri.py` |
| Gateway hardening: brute-force delays per client and per link, /64 bucketing, verification slots, connection and stream caps, no script, kill switch, self-check | `limits.rs`, `selfcheck.rs`, `tests/gateway.rs` (about 40 tests) |
| Assistant provider for ERI Share (`SHARE_PROVIDER=eri`) | `share_eri.py`, `tests/test_share_eri.py` |
| Source adapters (artifact, Brain document) copy into the person's Files first | `share_sources.py`, `share_adapters.py` |

## Gaps

Status: **PR** = closed by a pull request of this series, **open** = still missing, **ops** = not a code change.

| # | Gap | Status |
|---|---|---|
| G1 | The docs still say "30 days" for how long the previous service is kept (design page 8, operate page 6). Decision 6 is 14 days, stopped not deleted | PR (this one) |
| G2 | No generic recipe for the abuse address (fixed reply, owner copy, notify-only agent, loop suppression). The gateway shows `ERI_SHARE_CONTACT` but nothing explains what stands behind it | PR (this one): `operate/share-abuse.md` |
| G3 | The abuse page is plain text: the address is not a link, and a page cannot say which link is being reported | PR: gateway report link and mailto |
| G4 | Clients cannot learn the instance's real limits. A client hard-codes 90 days, so an instance with a lower ceiling answers 400 after the person moved a slider. No endpoint says the day range, the scan policy or the person's limits | PR: `GET /v1/share-links/config` |
| G5 | The limits have no settings screen: they are environment variables of the Files server, so changing one needs a restart. The config endpoint (G4) is the read side; an admin write side needs a persisted settings store in the Files server and a screen in the apps | server side in PR: stored settings + `PATCH /v1/share-links/settings` (administrator only); the screen in the apps is still open |
| G6 | The Files clients ignore the config endpoint: the day slider should use the instance maximum, and a person with a limit should see it before choosing files | PR for the web page (day slider, extend slider and the person's limits come from the config endpoint); the Android and iOS apps are still open (`ShareRules.MAX_DAYS`) |
| G7 | No rate limit on creating links by one person; only `MAX_ACTIVE` (optional) bounds it. A person can create links in a loop up to the free-space floor | PR: `ERI_FILES_SHARE_RATE_PER_HOUR` (default 120, per-person `rate_per_hour`, 0 = none), 429 `rate_limited` |
| G8 | The gateway has no per-link "report" counter or automatic hold: a reported link is revoked by hand by the owner (revoke is immediate) | PR: `POST /<producer>/<id>/report` holds the link, owner notified and audited, `POST /v1/share-links/{id}/release`; [operate/share-gateway.md](../operate/share-gateway.md) section 10 |
| G9 | Second producers (`finance`, `brain`) are in the policy table but nothing publishes them | PR: `share_producers.py` (`finance_report`, `brain_export`), flags off |
| G10 | Mail attachment, Paperless and photo adapters of `share-sources.md` | PR: `share_producers.py`, flags off |
| G11 | The artifact share screens (web, Android) | owned by open PRs, skipped |
| G12 | Cutover: public name, firewall, edge block, monitoring, end-to-end check from a phone off the home network, switching the assistant to the new provider | ops: checklist kept with the deployment notes |

Never in scope here: hosts, addresses, passwords and the deployment kit stay outside the repository.
