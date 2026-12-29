## 858. Owner mail intake (2026-12-10, branch `feat/owner-mail-intake`)

Operator guide and verification recipe: [docs/operate/mail-intake.md](../../operate/mail-intake.md). Code: `brain-assist/assist/mail_intake.py`
(hooked into `mail_autoreply._run` and `mail_profile_run._run_account`). An owner forwards a document or a bank/broker order to the assistant's
mailbox; anyone else keeps the secretary reply.

### 858.1 Contract

- **Who is an owner.** The From address (exact match, lower-cased; Reply-To and Sender never count; the envelope address must agree) is listed for ONE
  person in the operator's `MAIL_OWNER_ADDRESSES` (`alice=a@x,b@y;bob=c@z`, or `MAIL_OWNER_ADDRESSES_FILE`) AND the mail passes the autoreply's
  fail-closed authentication (`mail_rules.auth_reason`: positive SPF or DKIM aligned with the From domain, stamped by our MX). Intake additionally
  refuses to run unless `MAIL_AUTOREPLY_AUTHSERV_ID` is pinned and `MAIL_AUTOREPLY_REQUIRE_AUTH` is on. Only the TOPMOST `Authentication-Results`
  counts (`himalaya.parse_read` now keeps a repeated one on its own line; `auth_reason` with a pinned id reads the first line). An address listed
  for two persons, or equal to one of our mailboxes, disables intake. An owner address that fails authentication is discarded, recorded in the daily
  digest, and NEVER falls through to the secretary reply. No setting: intake is off and nothing changes.
- **Attachments from everyone, owners included,** go through the SPEC §844 gate (quarantine, antivirus, sandbox): an owner is not a trusted sender.
  A file the gate does not accept is dropped, reported to the owner, and nothing is archived or proposed from it. The bytes archived must match
  the sha256 the gate cleared.
- **Two fixed actions.** One model call, no tools, mail and attachment text wrapped as untrusted data; the model returns `kind` =
  `document` | `order` | `unclear` and fields, and the CODE validates and decides:
  1. `document`: upload the accepted original (or the mail body as text when there is no attachment) to Paperless with the operator's tags
     (`MAIL_INTAKE_PAPERLESS_TAGS`) plus the person's routing tag; the title is sanitised; a correspondent is only looked up, never created; a file
     already archived (sha256) is not uploaded again. Automatic; the owner gets a reply and a notification.
  2. `order`: strict validation (type in the eight Wealthfolio types, ISO date not in the future, positive finite numbers, symbol pattern, fixed
     note «forwarded e-mail»). The account must appear in the mail's own text (never guessed by the model) and Wealthfolio must resolve it
     unambiguously. Then `registra_operazione` with `conferma:false` (dry run, as that person) and a local fingerprint (person, date, type, symbol,
     total, quantity and price) against double proposals, which holds only while the card can still be answered (a denied or lapsed card may be forwarded again); Wealthfolio's own duplicate check is the second layer. Only then an **approval card** (kind `mail_intake_tx`, frozen payload, never batched).
     Nothing is written until the owner approves; the executor re-checks person, payload and a fresh dry run (duplicate at approval time) before the real call.
  Ambiguity (kind, missing field, account) gets ONE precise question by reply; nothing is proposed. A model answer that is not the fixed JSON is answered once («could not read») and marked, never retried every run.
  First real trial: [docs/operate/finance-orders-by-mail.md](../../operate/finance-orders-by-mail.md); end-to-end matrix: `tests/test_mail_intake_orders_matrix.py`.
- **Native target (`MAIL_INTAKE_FINANCE_TARGET=native`, default `wrapper`).** The order becomes a proposal in the native ERI Finance portfolio instead of
  the old tracker (`finance/order_native.py`): the code keeps only values the mail's own text holds (numbers, date, ISIN/ticker, account, buy/sell wording; an
  ambiguous `1.250` is asked about), the finance service prepares the activity read-only (`.../native/portfolio/screen/order/prepare`: own account, own instrument,
  currency of the instrument, duplicate by the ledger's fingerprint) and the SAME `finance_write` approval card carries ONE operation (`finance_order_record`) that
  adds the instrument the person does not have yet (kind from the text, never defaulted) and then the activity. A bond is recorded by its settled total, never by a
  guessed percent price. Nothing is written without the phone approval. The same job is offered in the Mail app (`MAIL_AI_FINANCE_ORDER`, see
  [the mail AI API](../../dev/eri-mail-ai-api.md)). Tests: `tests/test_finance_order_native.py`, `tests/test_mail_ai_finance_order.py`,
  `integrations/portfolio-tracker/server/tests/test_portfolio_order_prepare.py`.
- **Reply, caps, state.** One reply per mail, only to the verified From address, `Auto-Submitted`, AI signature, in the person's language (`TEXTS`
  en/it/fr). Per-person caps `MAIL_INTAKE_MAX_PER_DAY/HOUR/RUN`; a capped mail is deferred (not marked). State `MAIL_INTAKE_STATE` holds person ids,
  hashes and times only. `MAIL_INTAKE_MODE` = `off` | `dry_run` (default) | `live`, and live also needs `MAIL_AUTOREPLY_MODE=live`; a dry run
  computes and shows the plan (`would_archive`, `would_propose`) but sends, uploads, proposes and writes nothing (the gate still scans).
- **Non-owners** keep the secretary behaviour of `mail_autoreply` with its protections, now with the SAME persona and rules as the WhatsApp
  secretary (`prompt.secretary_persona`, built from `prompt.SECRETARY`), and each message is also written to the secretary archive
  (`secretary_tools.record_external`, domain only). Their attachments are handled by the profile path (gate, antivirus, sandbox); the single-address path lists names only.
- The mailbox is the operator's (`MAIL_AUTOREPLY_ACCOUNT=eri` or `MAIL_AUTOREPLY_ACCOUNTS`); the repository ships no address.

### 858.2 Tests and what is verified

`brain-assist/tests/test_mail_intake.py` (fake mailbox, gate, Paperless, finance, approvals, model): forged From (no/failed/foreign/second
`Authentication-Results`, aligned DKIM of another domain), no pinned authserv, Reply-To/Sender, duplicate address, non-owner secretary, legacy path
untouched, document archived + reported + notified, infected file, sha mismatch, prompt injection (no tool offered, header injection, no write),
order to approval, duplicate order (local and Wealthfolio), missing/unknown account, missing field, unclear, strict validator, per-person isolation, caps,
dry run, profile mode, executor (fresh dry run, duplicate at approval, foreign person).
**Not verified:** a run against the real mailbox, gate, Paperless, Wealthfolio and phone (see the recipe); the parsing of `cerca_operazioni`
is deliberately not used for duplicates; an order given only as an image depends on the model being vision-capable.
