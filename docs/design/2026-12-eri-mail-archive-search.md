# ERI Mail: searching the whole archive (design, 2026-12-22)

Status: **built for the lexical index** (this change); the body index and the semantic index are designed here and not built.
Context: the roadmap (`2026-12-eri-mail-roadmap.md`, M0 and M3) asks that a phone keeps a bounded offline copy (30 days or 500 conversations by
default) while **search works on every message the server has ever indexed, and is fast**. This page says how, with measured numbers from a
synthetic mailbox (invented words and `example.test` addresses; no real mail was used).

## 1. The contract the clients rely on

- The server holds the canonical copy per mailbox (`index` or `full`). A client keeps a window; it **never** decides what a search covers.
- `GET /v1/mail/mailboxes/{id}/messages?q=...&cursor=...` answers from the store whenever the store can say everything the query asks
  (`source: "store"`), newest first, keyset-paged on `(date, row)`: a message arriving meanwhile never shifts the next page, and a page
  costs the same on page 1 and page 400.
- Every store answer carries `coverage: {complete, stored, oldest, gaps}`. `complete` becomes true only when a backfill over the **whole**
  mailbox (no date limit, no folder limit) has finished; until then the screen says «searched N messages back to <date>» and offers «search
  the provider too» (`provider=1`), which is the same query sent to Gmail or the IMAP server. A phone merges its local hits (last 30 days) with
  the server's page by `(date, id)` and marks which came from where.
- `GET /v1/mail/mailboxes/{id}/archive` is the progress and health view (counts and dates only): stored messages, oldest and newest date, index
  rows, `fts_missing`, the last job with percent, rate and **Gmail quota units spent (estimate)**.

## 2. The lexical index (built)

One SQLite file per mailbox next to the metadata: `fts.db`, an FTS5 table `fts(subject, sender, snippet, atts)`, `content=''` (contentless,
`contentless_delete=1`), tokenizer `unicode61 remove_diacritics 2`; the row id of an index row **is** the message's `row`. Queries are prefix
matches per token (`"word"*`), `from:` and `subject:` map to column filters, the rest (`has:attachment`, `is:unread`, `before:`, `after:`,
container) are plain columns of the metadata table.

What was wrong and is fixed:

| Before | After |
|---|---|
| Two steps: ask the index for the first **2000** matching row ids (index order, not date order), then sort only those | One statement over the whole archive; no cap on matches |
| A common word in a big mailbox silently lost most of its matches, and not the oldest ones | The oldest message is reachable by paging, newest first |
| `message` listed through a sort of every row that passed the filter (an Inbox of 200k: 0.4 s) | The date index is walked newest first and stops at the page |

The statement, in words: the **inner** query walks `message_date` (newest first), keeps the rows whose id the index says match, and stops at the
page size; the **outer** query fetches only those rows. The index file is `ATTACH`ed to the metadata connection, which is what lets one statement
use both. (Sorting every match instead was measured at 160 ms for a word in half of a 200k mailbox and 430 ms for a very common prefix;
walking the date index is 10 to 50 ms for both.)

**Consistency.** Metadata and index are two commits. A crash between them leaves a message without an index row; `archive_status()` reports
`fts_missing` and `MailStore.reindex()` rebuilds the missing rows from the stored (decrypted) fields. The index is derived data and is never
the only copy of anything. `MailStore.bulk()` batches a page of messages into one commit per file (a page of a backfill, a test's seed): per
message two commits cost 5-6 ms, a batch ~0.4 ms per message.

**What the index costs.** Measured on the synthetic mailbox: about 11 MB of metadata and 2.4 MB of index per 10 000 messages (short invented
snippets; real mail has longer snippets and attachment names, plan for **2 to 3 times** that: 25-40 MB per 10 000). The searchable words are
**in clear** on disk (a search index over ciphertext cannot work); everything else is sealed. `search_index=off` removes it.

## 3. Numbers (200 000 invented messages, 10 years, one mailbox)

See the table in `docs/operate/mail-client.md` («Whole-archive search») and reproduce with
`python3 scripts/bench_mail_archive.py --n 200000` from `brain-assist/`. A CI test runs 20 000 and fails over one second per page.

## 4. Message bodies (designed, M3)

For a `full` mailbox the raw message is stored (sealed). Add a `body` column to the same FTS table, filled at backfill time from the text the
parser already extracts (cleaned text, no quoted history, capped at 20 000 characters per message), and indexed after the metadata so a backfill
that is interrupted still leaves a searchable archive. Expected size: **10 to 20 % of the raw mail size** for the index (measure on the
first real full run: the roadmap's M3 acceptance asks for it). `index` mailboxes keep searching subject, sender, snippet and attachment names
only, and say so on the screen. Search results show the field that matched.

## 5. Semantic search (designed, opt-in, M6)

- **Where.** Through the Brain's existing RAG with source `mail`, not a second vector store in the mail store. The vector rows are chunks with
  an expiry tied to the copy mode: leaving `full` or `index`, or deleting the mailbox's data, deletes them (the crypto-shred of the store already
  makes the sealed fields unreadable; the chunks must go too, by the same job).
- **What is embedded.** One chunk per **thread** (subject, participants' display names, the cleaned text of up to the last 6 messages, capped at
  ~2 000 characters), not one per message: it cuts the work by about 3 for conversational mail and answers «what did X say about Y» better.
- **When.** After the lexical index exists and only for threads touched in the last pass (the change cursor tells which). A first pass over
  100 000 messages is ~35 000 thread chunks; at the local embedder's rate that is a background job of hours, throttled like the backfill and
  paused while the GPU is wanted by the person's chat. Storage: 1024 floats per chunk, about 4 KB: ~140 MB per 100 000 messages (half with
  half-precision vectors).
- **Who.** Never for a `work` or `shared` mailbox without the person's recorded consent; the audience of the mailbox (§941.5D) decides whether
  the agent may use it; a cloud embedder is never used for mail (local only).
- **Query.** Hybrid, as in the document RAG: the lexical page above and the vector neighbours, merged by reciprocal rank; the server returns
  one list, each hit says whether it matched words, meaning, or both.

## 6. Not decided here

Ranking by relevance (today: newest first, which is what a mailbox expects); a typo-tolerant index (trigram) for names; searching inside
attachments (the attachment gate extracts text for the agent; indexing it needs a privacy review of where the text is kept).
