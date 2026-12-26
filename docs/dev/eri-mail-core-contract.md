# ERI Mail core contract: unified inbox, conversations, search (M2a)

Status: draft contract. The **Rust core** implements it; the Python code under `brain-assist/assist/mailclient/` (`unified.py`,
`store.py`, `threads.py`, `classify.py`, `routes_unified.py`) is the **reference oracle** that produced the golden fixtures in
`shared/mail-golden/`. Web and mobile clients build against this document in parallel. Python stays for the AI layer only.

## 1. Scope and rules

- All routes live under `/v1/mail/`, JSON in and out, same error body as the rest of the API: `{"error": {"code", "message"}}`.
- **Per-person isolation.** Every route is the authenticated person's own session; a service token, an agent profile, a shared
  chat or a LAN break-glass is `403 mail.person_only`; the feature flag off is `404 mail.disabled`. The set of mailboxes is the
  person's own, never taken from the request: a mailbox id that is not theirs is `404 mail.mailbox`, a conversation of someone
  else `404 mail.not_found`. Shared mailboxes come later and will add a role check, not change these shapes.
- **Server-side canonical store.** Reads never call a provider. A mailbox that is `live`, has no store yet, or whose store cannot
  be opened is **listed with `included:false` and a `reason`**, never silently skipped (`live`, `no_store`, `store_unavailable`).
- **Privacy.** No subject, address or snippet in logs, URLs or error messages; queries travel as a `q` parameter and are never
  logged. Errors carry stable codes only.
- Rate limits per person: list 120/min, search 30/min, conversation 240/min (`429 mail.rate`).

## 2. Endpoints

### 2.1 `GET /v1/mail/inbox` : conversations across all the person's mailboxes

Query: `account` (repeat; mailbox ids), `container` (default `INBOX`; empty string = everything stored), `label` (repeat; a
conversation having a message in each given container), `unread`, `starred`, `has_attachment` (booleans), `after`, `before`
(`YYYY-MM-DD`, on the conversation's last message; `after` inclusive, `before` exclusive), `view` (`people|needs_reply|transactional|
notification|newsletter|promo|spam|unknown|attachments|unread`), `snoozed` (`hide` default | `only` | `include`), `counts` (bool),
`cursor`, `limit` (1..100, default 50).

Response `200`:

```json
{"items": [ConversationItem], "next_cursor": "opaque|null",
 "accounts": [{"id","label","address","provider","included":true,"reason":null}],
 "coverage": Coverage, "counts": Counts}          // counts only with counts=true
```

`ConversationItem` (one row per conversation, newest last message first):

| field | meaning |
|---|---|
| `cid` | opaque conversation id, unique within its mailbox; URL-safe (`[A-Za-z0-9_.:~=-]`, at most 300) |
| `mailbox` | account chip `{id,label,address,provider}` |
| `subject`, `snippet`, `from {name,addr}` | of the **newest** message |
| `last_id` | provider-namespaced id of the newest message (opens it through the existing message routes) |
| `thread_id` | the newest message's provider thread id, `""` when none |
| `participants` | up to 3 display names from the latest messages, newest first |
| `date`, `first_date` | ISO 8601 UTC, `+00:00` form |
| `count`, `unread` | messages in the conversation; unread ones |
| `starred`, `has_att` | any message flagged / with an attachment |
| `labels` | containers any message is in, sorted |
| `category`, `pinned_category` | effective smart-view label (a pinned sender wins over the classifier) and whether it is pinned |
| `needs_reply` | `category == "people"` and the newest message is not the owner's |
| `snoozed_until` | ISO or `null` (state only: the snooze action is M5) |

### 2.2 `GET /v1/mail/inbox/counts`

Query: `account`, `container`. Response `{"total": Counts, "accounts": {"<mailbox id>": Counts}}` with
`Counts = {conversations, unread, starred, snoozed, views: {people, transactional, notification, newsletter, promo, spam, unknown,
needs_reply, attachments, unread}}`; counts are of conversations, snoozed ones excluded from all but `snoozed`.

### 2.3 `GET /v1/mail/search`

Query: `q` (required, at most 500 chars), `account`, `sort` (`relevance` default | `date`), `unread`, `starred`, `has_attachment`,
`after`, `before`, `container`, `semantic` (accepted, see 4), `cursor`, `limit` (1..100, default 25).

Operators in `q` (unknown operator = plain word; an unknown value of a known operator = plain word; at most 30 tokens):
`from:` `to:` `subject:` (prefix match on each word, all must match) · `in:` / `label:` (a container id) · `has:attachment` ·
`before:YYYY-MM-DD` `after:YYYY-MM-DD` (also `YYYY/MM/DD`) · `is:unread` `is:starred` (alias `flagged`) `is:important` (Gmail IMPORTANT) ·
`category:<label>`. Quotes group a phrase's words; words not under an operator match anywhere (subject, sender, snippet,
attachment names, recipients), prefix match, all required. A query with **only operators** answers `mode:"filter"` (the conversation
list with those filters, newest first, all snooze states).

Response `200`: `{items, next_cursor, mode: "text"|"filter", sort: "relevance"|"date", skipped: [{id, reason}], coverage, semantic:
{available, used}, query: {terms}}`. An item is a `ConversationItem` plus:

- `match {id, subject, snippet, from, date}`: the **newest matching message** (one hit per conversation);
- `highlights {subject, snippet, from}`: `[start,end)` character ranges in `match.*` (diacritics and case folded, word-prefix);
  empty when folding would change the string length;
- `score` (relevance sort only).

`skipped` lists mailboxes that could not answer and why: `live | no_store | store_unavailable | no_index | recipients_not_indexed`
(an index from before M2a has no recipients column until a reindex; `to:` then skips that mailbox instead of answering wrongly).

**Ranking (relevance).** Per mailbox take the best 300 conversations by BM25 over columns (subject 10, sender 5, snippet 1, attachment
names 2, recipients 1), then `score = -bm25 * (0.6 + 0.4 * 0.5^(age_days / 180))` where age is measured from the request time to the
message date; one hit per conversation, the best message. Order: `score` descending, then mailbox id ascending, then store row
descending. **Date sort:** newest matching message first, no cap on matches. Relevance paging walks only the pooled candidates
(300 per mailbox); to reach everything use `sort=date`.

### 2.4 `GET /v1/mail/conversations/{mailbox}/{cid}`

`{"cid", "mailbox": chip, "messages": [MessageItem]}` oldest first, at most 200. `MessageItem` is the existing per-mailbox item
(`id, thread_id, from, to, cc, subject, snippet, date, flags, has_att, size, attachments, containers, triage, message_id, in_reply_to,
list_id, tags`). Bodies, HTML and attachments stay on the existing `/mailboxes/{mailbox}/messages/{id}...` routes.

### 2.5 `GET|PUT /v1/mail/senders/categories`

`PUT {"address", "category": "<label>"|null}` pins (or with `null` unpins) a sender's category in **every** indexed mailbox of the
person; answers `{"mailboxes": n}`. `GET` answers `{"senders": [{"address","category"}]}` sorted by address. Categories:
`people transactional notification newsletter promo spam unknown`. Errors: `400 mail.bad_category`, `400 mail.bad_address`.

## 3. Cross-cutting semantics

**Coverage** (in list and search answers): `{"complete": bool, "mailboxes": [{id, included, reason, complete, stored, oldest, gaps,
sync_gaps, sync_gap_reasons, index: {search, recipients}}]}`; `gaps` counts archive messages the backfill could not read; `sync_gaps` counts messages the last sync listed but could not fetch and `sync_gap_reasons` is a map `{reason code: count}` (both from the store state `sync_gaps` / `gap_reasons`; `{}` and 0 when none). `complete` is true only when every mailbox is included and fully backfilled. The UI says
«searched N messages back to <oldest>» while it is false.

**Cursors** are opaque strings bound to the request's filters (`mail.bad_cursor`, 400, when used on another list, another person, or garbled).
List and date-sorted search cursors hold **one position per mailbox**: `(last_date, conversation row)` of the last item taken from it;
the merge order is `last_date` descending, then mailbox id ascending, then row descending, so pages never overlap, never lose a
conversation that existed when the walk began, and new mail (always newer) never shifts a later page. A conversation that gets a
reply during a walk moves to the top: it may be missed on this walk if it had not been shown, and is never shown twice. The
relevance cursor is the last `(score, mailbox, row)`. Rust may encode cursors differently; clients must treat them as opaque.

**Smart views.** `category` comes from the per-message classification label of the newest message (triage layers today), overridden
by a pinned sender. The classifier is a chain (`classify.py`): each entry answers a verdict `{label, confidence, reason, layer}` or
nothing; the first answer wins; rules first (list header -> newsletter or promo; no-reply sender -> notification or transactional;
transactional words), the model-backed classifier (M6) is registered ahead of them later. `needs_reply` is derived, not stored.

**Snooze state** is a per-conversation timestamp kept in the mailbox store; `snoozed=hide` (default) hides conversations snoozed
past now. Setting it is M5.

**Conversation grouping** (applied at write time per message; `ckey` is the stored key):
1. Gmail: the provider thread id, trusted, never regrouped by headers.
2. Otherwise the conversations of the messages named in `In-Reply-To`/`References`, **and** of stored messages that cite this
   message's `Message-ID` (out-of-order arrival). Several found = **merged** into one (the smallest key survives).
3. Else, the IMAP adapter's root-based thread id as a hint.
4. Else, for a **reply-prefixed** subject (`Re:`, `Fwd:`, `AW:`, `SV:`, `TR:`, `Rif:`, `Enc:`, `Wg:`, `Antw:`, `RE[2]:`; list tags `[x]` ignored),
   a stored message with the same normalised subject within 30 days sharing at least one correspondent other than the owner.
5. Else a new conversation.
The partition is independent of arrival order for header-linked messages (property test). A bare subject never joins by subject.

## 4. Hooks for later slices

- **Semantic search**: `semantic=true` is accepted; `semantic.available` is false until the RAG slice registers an index
  (`semantic.py` interface: `available(person)`, `search(person, text, limit) -> [(mailbox, message_id, score)]`). Merging is
  reciprocal-rank fusion over message ids; mail text never leaves the store through the hook. An optional `embedding` table
  (`row, model, dim, vec`) exists in the store format, unused.
- **Cloud AI** stays off unless the person's own key; none of these routes calls a model.

## 5. On-disk format the core must read (store migration 2)

One encrypted SQLite per mailbox (unchanged: `meta.db` + `fts.db`, per-mailbox data key, AES-256-GCM `enc` column, keyed hashes).
Migration 2 adds, all without text: `message.ckey|mhash|shash`; `conv(crow, ckey UNIQUE, last_date, first_date, last_row, n, unread,
flagged, att, last_label, last_sender_hash, own_last, snooze_until)` with indexes by `(last_date DESC, crow DESC)` (plain, `unread>0`,
`flagged>0`); `conv_ctr(crow, container, last_date)` indexed `(container, last_date DESC, crow DESC)`; `mref(row, h)` (hashes of
References/In-Reply-To); `part(row, h)` (hashes of correspondents, owner excluded); `sender_pref(sender_hash, category, enc, ts)`;
`embedding`. `fts5` gains an `rcpt` column (store state `fts_rcpt` = `1` once every row has it). `conv` is maintained incrementally on
every write (insert, flag, containers, remove, merge) and can be rebuilt from `message`.

## 6. Performance targets (measured on the oracle before the Rust port; the port must beat them)

200k synthetic messages over 3 mailboxes: first page of the unified list p50 < 100 ms; global search first page p50 < 150 ms.
The list is an index walk (`conv` / `conv_ctr`), decrypting only the returned rows (at most 3 messages each).

## 7. Golden fixtures and the test list

`shared/mail-golden/`: `dataset.json` (invented, `example.test` only), `cases.json` (requests), `expected.json` (oracle answers, 54
steps: 43 generated, 11 hand-written error cases), `gen.py` (regenerates / `--check`s from the oracle:
`cd brain-assist && python3 ../shared/mail-golden/gen.py [--check]`).

The Rust service's harness loads the dataset into its own stores, replays every step over HTTP as the person named, and compares
after the **same normalisation** the generator applies: `cid` -> `$cid:<n>` in order of first appearance; non-null `next_cursor`
-> `$cursor`; a request `cursor` of `$<step>` is that step's `next_cursor`; a path segment `$cid:<step>:<subject>` is the cid
of the item with that subject in that step; `score` rounded to 6 significant digits. The clock is frozen at `2026-12-02T00:00:00Z` (age in the ranking and the snooze test depend on it): the core must take `now` from an injectable clock. A step with `as` (`service_token`, `flag_off`)
checks the gate, not the data.

Groups the Rust suite must cover (the oracle's pytest files are the executable specification):
`tests/test_mail_m2a_threads.py` (norm, chains in all arrival orders, merge, Gmail trust, subject fallback rules, **property**: random
forests group identically in any order and equal the parent-forest components) and `tests/test_mail_m2a_unified.py` (merge order and
chips, every filter, needs_reply, **pagination property**: 240 messages walked in pages of 17 with new mail landing mid-walk, a
bumped conversation never duplicated, snooze state, pinned senders, counts, **search operator golden table** of 15 queries, one hit
per conversation, highlights, relevance vs recency, search paging in both sorts, coverage and `skipped`, semantic hook null object,
**two-person isolation** incl. cursors and conversations, **log canaries** (subject and address never in logs), **at-rest check**
(no clear text outside `fts.db` in the store files), classifier chain and reclassify, pre-M2a index upgrade, rebuild of conversations).
Still to write against the Rust service: the 200k x 3 performance test (target in 6), concurrency of sync writers with readers,
and a load test of 4 concurrent people.
