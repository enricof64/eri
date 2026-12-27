## 820. Mailbox triage: a read-only noise and spam filter, and the path to an ERI mail client (2026-12-02, branch `mail-triage`)

**Why.** Before ERI becomes proactive on a person's mailbox (§164 mail source, §32/§311 per-person mailboxes), the signal must be clean: most mail is promotions, newsletters and receipts, and a proactive ERI that reads all of it is noise (§164) and a privacy cost. This section decides the filtering layer. It is also the foundation of a future ERI mail view (last subsection). Implemented as a **dry-run prototype**: `assist/mail_triage.py`, job `mail-triage`, `MAIL_TRIAGE_MODE=off` by default. Nothing here ever writes to a mailbox.

### 820.1 Contract

**Output = per-message metadata stored in ERI, never a mailbox change.** One record per message: `label`, `confidence`, `reason` (a short code, never content), `layer`, `thread id` (`X-GM-THRID` / References root, the same key as §164's mail event `key`), `sender relationship` (`contact | replied_before | thread_owner | none`). Labels: `people | transactional | notification | newsletter | promo | spam | unknown`. This is the vocabulary a mail view needs (smart views); it complements §164's stage-1 outcomes (`drop`/`digest`/stage 2): `spam|newsletter|promo` → `drop`, `notification|transactional` → `digest`, `people|unknown` → stage 2. Proactive mail MUST take its stage-1 decision from this record instead of the older subject-word rules (one classifier, not two).

**Layers, cheapest first; the first that decides wins.**
- **Layer 0, owner feedback.** Per sender or per domain, forced label, stored as sha256 hashes (`feedback.json`, 0600), honoured forever, sender beats domain. An allowlist is `people`, a blocklist is `spam` or any noise label. A correction comes from the private review file (`correct` + `scope` fields, `apply_corrections`), later from a button in the mail view. It is metadata in ERI: the mailbox is not touched.
- **Layer 1, headers** (no model). *Hard* (before relationship, because a spoof must not be rescued by a known name): Gmail `\Spam`/Junk folder, `X-Spam-Flag`, SPF/DKIM/DMARC failure, display name carrying a different domain than the real sender; `Auto-Submitted`, empty `Return-Path`, `multipart/report` → notification. *Soft* (after relationship): Gmail categories Promotions/Social/Updates/Forums, `List-Unsubscribe`/`List-Id`/`Precedence: bulk`, ESP infrastructure (mailchimp, sendgrid, amazonses, mailgun, brevo, klaviyo, hubspot…), `noreply`/`notifications` local parts, with subject words splitting promo from transactional (receipt, order, code, fattura, facture, réservation…; sconto, soldes, `%`…; IT/FR/EN).
- **Layer 2, relationship** (no model). The sender is a Monica contact, the owner wrote to them in the last 12 months (Sent folder `To`/`Cc`), or the thread has an owner-authored message (`X-GM-THRID` set from Sent) ⇒ `people` (0.90-0.95). A contact whose mail carries bulk headers stays a newsletter unless the owner replied before.
- **Layer 3, models, only for `unknown`** — see the cascade (§820.3). Verdicts of a model are capped at 0.85 confidence.

**What ERI may do per label** (`POLICY`, pinned by a test): RAG indexing, `people` full text and `transactional` summary only; morning brief, `people` only; contact facts for Monica, `people` threads with a known contact only; every label: `mailbox_write: false`. ERI never replies automatically, deletes, moves, labels or marks read in a person's mailbox. Replies go through the composer card (§263/§281), sent only by the person's click.

**Read-only is enforced in code.** `ReadOnlyImap` wraps the IMAP client and refuses, before the network, everything but LOGIN, LIST, `select(readonly=True)` (EXAMINE), `UID SEARCH` and `UID FETCH` with `BODY.PEEK` specs only. STORE/COPY/MOVE/EXPUNGE/APPEND, a writable SELECT, `BODY[]` and `RFC822` raise. Bulk reading uses ONE connection, batches of 50 with a pause (not himalaya: it spawns a login per message and exposes no `X-GM-*`). Folders are found by LIST special-use flags (`\All`, `\Sent`, `\Junk`), never by localised name; spam is scanned separately because Gmail keeps it out of All Mail. Gmail categories come from one `X-GM-RAW "category:…"` search per category and are joined by UID. **Not yet observed on a real mailbox whether `X-GM-LABELS` exposes categories; the search path does not depend on it.**

**Privacy.** Mail content never leaves the server: layer 3 refuses any model alias that is not `local-*` (`PermissionError`, so a BYOK alias fails closed). State holds hashes. The only plaintext is `review.jsonl` (0600, in `$DATA_DIR/mail_triage/`, outside the repo and the logs). The job result is aggregates only: counts, shares per label, layer counts, top mass-sender DOMAINS.

### 820.2 Survey of open-source building blocks (licences read from the repos/model cards, 2026-12-02)

| Candidate | Licence | Notes |
|---|---|---|
| Rspamd | Apache-2.0 (`LICENSE.md`; GitHub's detector says NOASSERTION) | scoring, Bayes, fuzzy hashes, multimap, DKIM/SPF/DMARC; stateless scan of one raw message over HTTP `/checkv2` (no mailbox, no delivery). Active (pushed 2026-12-01). Optional container |
| Apache SpamAssassin | Apache-2.0 | `spamd`/`spamc`; Perl, heavier, Bayes. Active. Alternative to Rspamd, not both |
| fastText | MIT | linear/bag-of-ngrams baseline, tiny, CPU in microseconds; **unmaintained since 2024-03** and needs labelled data |
| `mrm8488/bert-tiny-finetuned-enron-spam-detection` | Apache-2.0 | 18 MB, English Enron corpus only: **not suitable** for IT/FR; no ONNX |
| `dima806/email-spam-detection-distilbert` | Apache-2.0 | English spam/ham only |
| `MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli` | MIT | zero-shot NLI, 16 languages incl. IT/FR/EN, 428 MB, ONNX, updated 2024-04. Listed for completeness; dropped, see below |
| `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` | MIT | better zero-shot, 27 languages, 558 MB, ONNX; slower on CPU |
| `cross-encoder/nli-MiniLM2-L6-H768` | Apache-2.0 | English only |
| `intfloat/multilingual-e5-small`, `BAAI/bge-m3` | MIT | embeddings; bge-m3 is **already in the stack** (§ embeddings, CPU copy) |
| `jinaai/jina-embeddings-v3` | CC-BY-NC-4.0 | **excluded** (non-commercial) |

Finding: no maintained, permissively licensed, tiny model for newsletter/promo/transactional/people in Italian and French exists on the Hub; spam/ham fine-tunes are English-only.

**Relation to the earlier measurements (read, not repeated).** `docs/design/2026-11-15-event-funnel-triage.md` already measured CPU candidates on a synthetic IT/EN set (82 items, for the URGENT-promotion task): bge-m3 kNN on the stack's CPU copy (70-91 ms, nothing new to deploy) was the best signal; zero-shot NLI and GLiClass were fooled by phishing and need large runtimes; 0.6-1.7B micro-LLMs were worse and obey injected text; **no candidate could discard** (at 96-98% recall of the important class they still let 51-60% of the noise through). Used to *order* a queue they are fine, used to *discard* they are not. This section is a different task (labelling noise to hide it), but the same bar applies. Consequences for this design, stated so they are not silent:
- **Confirmed (from that data, not from new data of mine):** deterministic rules first; the CPU classifier is not worth building now; no micro-LLM; no Rspamd by default (Stalwart has its own filter, and a reported 50% ham-as-spam case came from a misconfigured MX relay, a deployment risk to check before trusting any server-side score).
- **Amended by this PR:** the zero-shot multilingual NLI model listed above as a "cold start" is **dropped** (the funnel data already show it is the wrong tool). A tiny classifier, if ever added, is bge-m3 kNN over the owner's own corrections and is **promote-only** (it may lift a message out of noise toward `people`/`unknown` for the owner to see, never push a message into `spam`). The final discard decision stays with headers, relationship, Gmail/Stalwart's own verdict and the owner's feedback.
- **Overturned or not yet decidable:** nothing is overturned; the question "how much noise do the rules miss on REAL mail" has no data yet (previous set was synthetic and, by their own limit (b), flattered the rules).

### 820.3 The cascade and the two sources

The triage must work for **both** sources of the plan `valutazione-email-20261130` (decision 1 pending: migrate to the server's own mail store, or stay on Gmail read-only through the connector). Input to triage is a `Msg` (headers, labels, thread id), so it does not care how it was read:
- **Gmail via the connector (today, read-only):** headers + Gmail's own verdict as a **free baseline**: `\Spam`/Junk folder, the Promotions/Social/Updates/Forums categories (one `X-GM-RAW` search each), Important. The prototype reads with `ReadOnlyImap`. Under Phase 1 the same reading goes through the IMAP adapter of `MailBackend`; the reader here is its read-only subset.
- **Own server (Stalwart, if migrated):** the server already scores spam (Bayes, DNSBL, phishing, reputation; optional AI classifier through an OpenAI-compatible endpoint, which here would be LiteLLM `local-*`). Its verdict (`X-Spam-Status`/`X-Spam-Flag`, Junk folder, which layer 1 already reads) replaces Gmail's labels as the baseline; List-Id / List-Unsubscribe grouping and layers 0 and 2 stay identical. Triage never needs a Stalwart-specific code path; a JMAP adapter only has to deliver the same `Msg`.

Cascade, cheapest first (the order is a decision from the earlier data plus the survey; the new benchmark below may reorder it):
1. Layers 0-2 (feedback, headers incl. the baseline above, relationship): no model, microseconds. Must stay sufficient on its own.
2. Provider filter as input, not a second filter we run: Gmail labels, or Stalwart's score. Rspamd/SpamAssassin: **optional** Compose profile, OFF by default, nothing in core (stateless `/checkv2` scan of a raw message; its Bayes would be trained only from the owner's corrections held in ERI, so no mailbox write). Not planned unless the benchmark shows a gap that Gmail/Stalwart do not cover.
3. bge-m3 CPU kNN over the owner's corrections, **promote-only**, only if shadow data justify it (same condition as the funnel's phase 4).
4. The main local model (`local-nothink`) for what is still `unknown`, once per sender + subject pattern, capped per run (`MAIL_TRIAGE_L3_CAP`, default 200), background lane.

**Benchmark protocol (NOT yet run; no real data was read by this PR):** a seeded random sample of 40 messages from the last 60 days, hand-labelled by the mailbox owner locally from headers and the first 200 characters. Compare: Gmail labels alone (free baseline), heuristics only, heuristics + relationship, + Stalwart's filter/AI classifier (only when the mailbox is on Stalwart; otherwise on a forwarded copy of the same sample), + bge-m3 kNN, + `local-nothink`; report precision/recall per label and ms/message, no content. 40 messages bound nothing tightly (zero misses in 40 only bounds the miss rate below about 7%); treat it as a smoke test and enlarge it from the owner's corrections.

### 820.4 Tests and what is verified

`tests/test_mail_triage.py` (synthetic mail only): layer-1 header cases, Gmail categories, spoof/auth failure, layer-2 precedence (a contact's own newsletter stays a newsletter; a known sender with failed DMARC is not trusted), feedback persisted as hashes at 0600 with sender-over-domain precedence, policy table read-only, a fake IMAP that records every command and fails on writes, the wrapper refusing STORE/COPY/MOVE/EXPUNGE/APPEND/writable SELECT/non-PEEK FETCH, layer-3 cache and cap, non-`local-*` refusal, review file 0600 and correction round trip, job off by default.

**Not verified on a real mailbox.** The only connected e-mail connector on this installation belongs to a different person than the installation owner; running the filter on it was not authorised, so the real-data run, the hand-check precision and the benchmark remain to do once the mailbox owner confirms. Rspamd/SpamAssassin, Stalwart's filter and the small models were surveyed or read about, not installed or run.

### 820.5 Path to an ERI mail client (not built now), in the phases of the plan `valutazione-email-20261130`

*Refined by §941 (ERI Mail): the store, the default window and the phases are specified there and win where they differ.*

Triage metadata is the foundation for the plan's `MailBackend` (JMAP adapter for Stalwart, IMAP adapter for Gmail and others): **smart views** (People / Transactional / Notifications / Newsletters / Promo / Spam / Unknown), **thread summaries**, **needs-reply detection** (a `people` thread whose last message is not the owner's), **Monica facts** from `people` threads with a known contact (proposals, never silent writes), and the **composer card** (§263/§281) for replies. Stored as metadata in ERI (label, confidence, reason, thread id, relationship), never as mailbox writes.

- **Phase 0 (operational, plan §E):** nothing in ERI. Whichever way decision 1 goes, triage runs on the connector's read-only IMAP today.
- **Phase 1 (client: read + reply, 2 PRs):** `MailBackend` delivers `Msg` to triage; sqlite metadata store next to §164's (headers + 200-character snippet, no bodies, 90 days); incremental sync (`UIDVALIDITY`/highest UID/`HIGHESTMODSEQ` on IMAP, `Email/changes` on JMAP); read-only smart views and search over headers+snippet; the owner's correction button writes layer-0 feedback. Write-back to a mailbox (read/archive/label) stays the plan's own opt-in with undo-log and is **not** part of triage.
- **Phase 2 (AI):** this section is its noise-reduction item: deterministic grouping by List-Id/List-Unsubscribe, newsletters in the digest, provider/Stalwart verdict as baseline, the `unknown` remainder to `local-nothink`. RAG indexing opt-in per mailbox with the policy table above. Funnel mail source on in shadow, then live, taking stage 1 from the triage record. Needs-reply detection and thread summaries, batched under §164's budget.
- **Phase 3 (ERI Mail page/app + proactive agent):** push (JMAP EventSource or IMAP IDLE) instead of the 15-minute poll; due replies, attachments to save, proposals to Tasks/Calendar as proposals (§164.3). `send_policy=auto` stays off.

### 820.6 Environment

`MAIL_TRIAGE_MODE` (`off` default | `dry_run`; any other value is `off`; no `live`), `MAIL_TRIAGE_DAYS` (60), `MAIL_TRIAGE_MODEL` (`local-nothink`, must match `local-*`), `MAIL_TRIAGE_L3_CAP` (200), `MAIL_TRIAGE_PAUSE_S` (0.4), `MAIL_TRIAGE_DIR` (`$DATA_DIR/mail_triage`). Job: `POST /v1/internal/jobs/mail-triage` with `{"mailbox": "<name>", "days": 60}`.


### 820.7 Consolidation (the mail filter)

The three triage pieces (this job, the M6 label layer, the deterministic rules) now feed ONE live path: layers 0-2 of this document are the
first stage of the M6 triage, with the server's spam flag and score and SPF/DKIM/DMARC consumed there, the local model only for what stays
unknown, and a per-mailbox policy (tag only or sort, notification gate, shadow counters) on top. Spec, privacy and the one opt-in write: `docs/brain-assist/mail-filter.md`.
This job is unchanged and stays read-only (`dry_run`); its `feedback.json` is still read, after the per-person feedback rows.
