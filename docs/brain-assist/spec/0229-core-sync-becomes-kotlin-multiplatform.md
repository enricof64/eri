## 229. `:core:sync` becomes Kotlin Multiplatform (2026-11-16, branch `feat/core-sync-kmp`)

`:core:sync` (what ERI Note and ERI Task's sync share) moves from `brain.android.library` to `brain.kmp.library`: `SyncLoop`, `SyncStatus`, `SyncOutcome` and `SyncCounts` are `commonMain`, `SyncLoopTest` is `commonTest`; the WorkManager part (`BackgroundSync`, `SyncSchedule`, the manifest) is `androidMain`. Nothing else changes: same package, same API, `:app-notes` and `:app-tasks` depend on it as before. It is the first piece of the iOS Note and Task apps (§236, PR #322), extracted so it can merge on its own.

Verified (Linux): `:core:sync:testDebugUnitTest` (SyncLoopTest 4 tests plus `PureCommonMainTest`, which fails if `commonMain` imports `android.*`/`java.*`), `:app-notes:testDebugUnitTest`, `:app-tasks:testDebugUnitTest`. Not verified: the iOS targets of this module (`iosArm64`, `iosSimulatorArm64`) have never been compiled (needs macOS); `commonMain` uses only `kotlinx.coroutines` and `:core:network`, which already build for iOS.

### 226.8 Promotion path (`promotion`, default OFF)

`funnel.classify_mail(..., body, promotion=True)`: stage 0b on top of stage 0, only RAISING (`digest`→`batch`→`urgent`), never touching a `drop`, never lowering. **Lexicon** (`funnel.LEXICON`, Italian / English / French, regular expressions on NFKC-normalised, zero-width-stripped, tag-stripped, lower-cased `subject` + the first 600 characters of the body): classes `emergency` (4), `fraud`, `blocked`, `cancelled`, `deadline`, `expires_today` (3 each), `call_now`, `needed_now` (2 each). **No class is the bare word «urgent/urgente/urgence»** (the word an attacker types); a match yields the class id, never the text. **Score** = `min(1, (Σ weights + 1 if the sender is trusted) / 4)`, additive and shown in `why`. Thresholds `t_promote` (0.75, to urgent) and `t_batch` (0.5, digest→batch) are data in the person's prefs, **not settable through the API** (only the offline script, §226.14).

**Trust.** Urgent needs a TRUSTED sender: a VIP, a contact (`funnel_contacts`) or a sender the owner listed in `sensitive_senders` (addresses or @domains of banks, airlines, clinics…). A sender class guessed from words in an address is attacker-controlled, and a look-alike domain passes its own DKIM: so *class + DKIM/DMARC pass* only earns a **fast batch** (`fast`: model reads it after 10 minutes instead of 2 hours and may still call it unimportant), never urgent; a stranger's mail with a lexicon hit goes to the ordinary batch (digest→batch from `t_batch`). That is the recall fix: urgent automated mail no longer sits in the evening digest.

**Stage 2 for urgent** (`data.urgent`): due after `PROACTIVE_VIP_DELAY_S` (10 min); processed before the ordinary batch; the model can summarise but **cannot lower it** (it is pushed whatever `important` says); with the budget gone it is a plain push («Mail urgente», no model call). **Reserve:** with promotion on, `URGENT_RESERVE` = 2 calls of the day's budget are kept for urgent mail, so ordinary mail never uses them and urgent mail never exceeds the budget. Only the items due themselves are processed; a VIP mail is in the urgent group (no reserve), and the reserve also applies to documents (promotion on). A lexicon match needs weight ≥ 3 BY ITSELF for urgent (one strong class or two weak ones; the trust bonus never makes a weak hit urgent): «ti mando subito il file» from a contact is not urgent. **Quiet hours** hold urgent mail too unless `urgent_mail_wakes` (default off); it then wakes for urgent only. Off, `stage2` is unchanged. A mail deferred by quiet hours keeps its new due time (07:30): turning `urgent_mail_wakes` on afterwards does not recall it.

### 226.9 Storm guard

More than `PROACTIVE_STORM_MAX` (5) promoted-urgent items per hour and source: the extras become `digest` rows (`why.storm`), the first of the burst makes `sources.poll_mail` send ONE «Molte mail urgenti» push (no model call, held in quiet hours unless `urgent_mail_wakes`). In shadow the same counting runs on shadow rows and nothing is sent. VIP mail is not counted (the owner chose it).

### 226.10 Measured on the golden set (82 synthetic items, 70 mails, 23 URGENT)

Run by `test_golden_set_recall_numbers_are_locked`. The lexicon was written with the set in view: **upper bounds**, not forecasts. Contacts = the personal senders, automated senders carry a DKIM pass (as a real bank's mail does).

| Scenario | URGENT reaching stage 2 or urgent | promoted to urgent | non-urgent made urgent | DROP-label reaching stage 2 |
|---|---|---|---|---|
| stage 0 alone (owner keyword list) | 21 of 23 | 0 | 0 | 0 |
| promotion, contacts + DKIM, owner list empty | **23 of 23** | 5 (+6 fast batch) | 0 | 0 |
| same + owner listed banks/clinics/school | 23 of 23 | **16** | 0 | 0 |
| nothing known, no authentication | 23 of 23 | 0 | 0 | 0 |
| no owner keyword list at all (stage 0 alone: 18) | 23 of 23 | 5 | 0 | 0 |

The extra model reads promotion costs on non-urgent items (raised from the digest, or fast) are **0** on this set (locked too). The seven items not promoted to urgent in the listed-banks row are casual or weak-keyword («please call us», «prod is down», «quick one», «ciao»…) or keyword-free («prod is down», «quick one», «ciao»…): they stay in the ordinary batch (not lost). Not verified: recall on real mail (shadow data), and the false-urgent rate outside the synthetic noise.

### 226.11 Tests phase 2

Lexicon per class in IT/EN/FR, no bare «urgent», hidden characters and full-width letters; flag off = today's behaviour; trust (owner-listed urgent, look-alike with its own DKIM never urgent, fast batch); injection in subject/body changes neither verdict nor lexicon reading; promotion never lowers or touches a drop; urgent in 10 minutes while ordinary mail waits; budget exhausted = plain push and zero calls; reserve only for urgent; quiet hours with and without `urgent_mail_wakes`; storm (6th collapsed, one alert through the poll, none in shadow); shadow row holds class ids and score, no text; settings round-trip and thresholds not API-settable.

