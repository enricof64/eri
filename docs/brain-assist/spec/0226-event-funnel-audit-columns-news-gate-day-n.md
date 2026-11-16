## 226. Event funnel: audit columns, news gate, «day N» (2026-11-16, branches `feat/event-funnel-p0`..`p3`)

Design and measurements: `docs/design/2026-11-15-event-funnel-triage.md` (no ML classifier now: rules, shadow mode first). Phase 0 changes nothing the person receives by default.

### 226.1 News classifier yields to a person

`news/poll.classify_pending` waits (inside `NEWS_POLL_BUDGET_S`, polling `llm.interactive_busy()` every 2 s) before each batch while a person's turn is in flight or queued; if the budget ends still busy the rest stays for the next hourly run. `NEWS_YIELD_TO_INTERACTIVE=0` turns the wait off. Same courtesy proactive stage 2 already had; before this only the background lane protected the person.

### 226.2 A standing failure says «giorno N» (`infra_daily_dedup`, default OFF)

Pref of the infra owner (`PUT /v1/proactive/prefs`, ignored for anyone else). When on, an infra event of the same key whose text (numbers normalised) equals that of a diagnosed event less than 36 h old (daily crons drift) is marked `data.standing = {day, diag}`; stage 2 then sends «<title> (giorno N)» with the earlier diagnosis and makes **no model call** (no budget, no fix proposal). N is the number of **calendar days** since the chain started (a job failing every 8 h is still «giorno 2» on day 2); with the pref on the per-key cooldown is at least 18 h, so same-day repeats are counted on the handled event and the push is one per day. A changed text, a gap over 36 h, an earlier event without a diagnosis, or 14 days start over with a fresh diagnosis. Off, behaviour is unchanged (one diagnosis per day).

### 226.3 Store

`events` gains `verdict`, `stage`, `sender_class`, `why` (JSON), `shadow`, `feedback`, `feedback_at`; `_db()` adds missing columns to an existing file once (`ALTER TABLE`, the `CREATE IF NOT EXISTS` of a production file would not). New status `shadow` (rows classified and never acted on: not in `due()`/`queued()`, not in the digest or the stats) and a `golden` table that `purge()` never touches. Stale docstring fixed (`batch_minutes` default is 120, not 60).

### 226.4 Tests and not verified

`tests/test_event_funnel.py`, `tests/funnel_fixtures.py`: the design's 82-item synthetic set loaded from `docs/design/assets/event-funnel/`; today's rules reproduce `stage0_result.json` verdict for verdict (25 of 27 URGENT reach stage 2 with the keyword list, 22 without); old-schema migration; news gate (waits, gives up at the budget, off switch); three days of the same failure: 3 pushes, 1 call with the pref, 3 calls without. Not verified: a production run.

### 226.5 Contacts are never dropped (`funnel_contacts`, default OFF)

`rules.mail(..., known_sender=True)`: a mail from one of the person's contacts is not dropped by list headers, promotion words or a failed SPF/DKIM/DMARC; a contact with list headers goes to the digest, any other contact mail to stage 2 («mittente in rubrica»). Still dropped: the owner's deny list, the antispam flag, the spam folder. The contact lookup is async, so `sources.poll_mail` resolves it (`tools.mail._known_sender`, CRM search by address, cached 6 h per (person, address)) and passes a bool. With the pref off the live path is byte-for-byte today's (`known` is ignored). Not built: «a reply in a thread the person sent» (no store of sent Message-IDs exists; approximating it would be a guess).

### 226.6 Shadow mode (`shadow.mail`, `shadow.documents`, default OFF)

`prefs.shadow` `{mail, documents}`. A source in shadow mode is polled (even when its live switch is off) and every item gets a row `status='shadow'`, `shadow=1`, with `verdict` (`drop|digest|batch|urgent`), `rule`, `sender_class` (`vip|person|list|automated-security|-financial|-health|-travel|-delivery|-other|unknown`, `funnel.py`) and `why` = class ids. Mail is classified with the **whole funnel (contacts included) regardless of the live flags**: that is what the 14 days measure. **No content**: title `(shadow)`, empty body, empty data, key = hash of the thread key, no address, no subject. Shadow is **additive**: with the live switch also on, the live path runs unchanged (same calls, pushes, log; tested side by side); alone, nothing else happens: no model call, no notification, no proposal, not in `due()`/`queued()`, not in the digest or the stats, no budget used. `GET /v1/proactive/shadow` returns counters (per source: total, by verdict, by sender class, by day, days running, `done` after 14 days); `GET /v1/proactive/events?shadow=true` appends the rows (at most 100, apart from the live limit; `shadow: true`; dashboard group «In prova»).

### 226.7 Tests phase 1

Contact rules (and that `known_sender=False` changes nothing on the 82-item set), sender classes without addresses, hostile subject/body (injection text, a token) never appears in any column and does not change the class or verdict, shadow changes nothing the person receives (no LLM, no push, digest empty, stats zero), polling in shadow with the live source off, poll with contacts (a contact's mail with list headers kept), the golden set's counters equal `stage0_result.json` mapped to funnel verdicts, prefs/endpoint, the flag off keeps the live path unchanged for a known sender.

