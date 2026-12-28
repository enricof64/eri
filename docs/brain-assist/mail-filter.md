# The mail filter

One verdict pipeline for incoming mail, a policy per mailbox, a gate on the new-mail push, an optional sort into a folder of your own,
and a shadow mode that shows what it would do before it does anything. Everything below is **off by default** and changes nothing until you
switch it on, mailbox by mailbox.

## What it does for you

- **Tag only** (default for every mailbox): all mail stays where it is, each message gets a label (needs a reply, important, newsletter,
  updates, promotions, FYI, suspected phishing, spam). Nothing moves.
- **Sort** (opt-in per mailbox): junk (spam and, if you choose, promotions, newsletters, updates) is moved into a folder you name;
  suspected phishing into another. **Nothing is ever deleted**, and one call puts everything back.
- **Notifications** (opt-in per mailbox): `all` (today's behaviour), `important_only` (a push only for mail that needs a reply, is marked
  important, comes from someone you know, or comes from a sender on your always-list), or `none`. Phishing is never pushed. The push text stays
  a count («3 new mails»).

## One pipeline, not four

| Layer | What decides | Where it lives |
|---|---|---|
| 0 | your own feedback: block or allow a sender or a domain | `filtering/db.py`, per person and mailbox |
| 1 | the mail server's own spam flag and score (`X-Spam-Status`, `X-Spam-Score`), SPF/DKIM/DMARC from the `Authentication-Results` the server stamped, provider spam labels, bulk and list headers | `mail_triage.classify` (reused) + `filtering/verdict.py` |
| 2 | the sender's relationship: contacts, an address you wrote to before, a thread you took part in (from the mailbox's own copy), the address book for leftovers | `mail_triage.classify` (reused), address book for leftovers |
| 3 | the **local** model, only for what is still undecided, then clamped by code | `ai/triage.py` (M6) |

The filter consumes the server's spam score and authentication results; it does not recompute them. `Authentication-Results` is read only
when it provably is the receiving server's own (a `Received` header exists and the message was not handed in with a mailbox login);
otherwise it is treated as absent. The M6 triage (`ai/triage.py`) is the single live path; the older `mail-triage` job stays as a read-only,
`dry_run` consumer of the same layers 0-2 and is unchanged (its single-owner `feedback.json` is still read after the per-person rows).

Guarantees kept in code, not in a prompt: a mail cannot talk itself into a label (a bulk message from a stranger is never «needs reply»
because its text says so) or out of one (failed authentication plus a lure for credentials or money is `phishing_suspected` whatever the
model says, and an allow-listed sender does not rescue a spoof); a known person is never sorted; a verdict under the confidence floor
(`MAIL_FILTER_MIN_CONF`, 0.7) is never acted on.

## Privacy

- The model is **local only**: an alias named `local-*` that is not a paid or bring-your-own-key model. The filter refuses anything else **even
  when the mailbox allows cloud for the other AI features**, and a reading by a cloud model made elsewhere (the live smart inbox) is never
  kept as a filter verdict; the verdict then stays undecided and the push follows the `on_unknown` choice.
- What is stored (`MAIL_FILTER_DB`, default `/data/mail_filter.sqlite`): sender and domain **hashes** (sha256 of the lower-cased
  address, cut to 24 hex characters), opaque message ids, labels, reason codes, per-day counts. **No subject, no body, no address, no
  display name.** Your always-list and never-list are kept as hashes too; the app shows them as `h:<id>`. Facts are purged after 14 days.
- Audit rows hold counts and codes only.

## Shadow first

With the filter on, every new message is classified and counted per day: how many it **would** sort (by kind), how many pushes it **would**
silence (and why), and, from your taps, how often you agreed: `restored` (you restored or marked «not spam» something it flagged),
`confirmed_spam`, `missed_spam`. `GET /v1/mail/filter/status` shows the window (default 14 days) with `precision` (of what it flagged and
you judged, the share you confirmed) and `recall` (of the spam you marked by hand, the share it had already flagged). Until you set
`live_notify` / `live_sort` for a mailbox, **nothing is cut and nothing is moved**: the same decisions are only counted.

Operator report, read-only, aggregates only (mailboxes appear as a short hash, never as a name):

    python -m assist.mailclient.filtering.report --days 14

`GET /v1/mail/filter/report` gives the same per mailbox of the signed-in person, so you can pick sort or tag-only for each address.

## Sorting: the one place the filter writes to a mailbox

This breaks the read-only guarantee the triage job documents, so it is an explicit opt-in at **four** levels, all off by default:

1. the operator's `MAIL_FILTER_SORT` (on top of `MAIL_FILTER_ENABLED`),
2. the mailbox's `mode: sort`,
3. the person's `live_sort` for that mailbox (shadow until they flip it),
4. the three conditions of every ERI write: `MAIL_CLIENT_WRITES`, the mailbox's «let ERI organise this mailbox», the provider's scope.

`MAIL_CLIENT_WRITES` is the live kill switch: turning it off stops the next move, with no restart. `MAIL_FILTER_ENABLED` and `MAIL_FILTER_SORT`
are environment settings of the process (a change needs a restart).

What it does and never does:

- The only operation is **move**, into a folder that **already exists** and that you named in the policy (`folders.junk`, `folders.bulk`,
  `folders.phishing`). ERI never creates a folder. A Trash, Spam, Inbox, Drafts or Sent folder is refused as a target, because providers
  purge Trash and Spam on their own. An unset or missing folder means that kind is not moved (`status.sort.folders` says why).
- No delete, no trash, no spam flag, no read/star change. Messages you already read or starred, senders you know, and verdicts under the
  confidence floor are left alone.
- Every move goes through the same write path as your own actions (audit rows, echo ledger, `actor=filter`), plus a ledger of its own
  (old id, new id, source folder) that does not expire after 24 hours.
- A server that does not report a moved message's new id gets **one** canary move and is then blocked (`no_undo_ids` in `status`): nothing
  is sorted that cannot be put back.
- **Revert in one call:** `POST /v1/mail/filter/revert` puts back everything still sorted (optionally the last N hours, or listed
  messages) to the folder it came from. It needs the write conditions but **not** `MAIL_FILTER_SORT`, so switching the sort off never traps
  mail. Restored senders are held for 7 days so they are not sorted again.
- Only mail the filter saw **after** you flipped `live_sort` can be sorted: the backlog is never swept up.
- Audit trail: `audit` rows (ids never, counts and codes only): `sort`, `revert`, `feedback:<action>`, `policy`, `sort_blocked`.

## Notification gate

Applies where the sync announces new mail (`events.announce`). With `MAIL_NOTIFY_NEW` still off, nothing is pushed, but the decisions
are counted so you can see what the gate would do.

Order: never-list, phishing, always-list, then the mode. `important_only` pushes for `needs_reply`, `important`, a known person, an always-list
sender; it silences spam, promotions, newsletters, updates, plain FYI from strangers, phishing. The in-app event (`new_mail`) is unchanged:
only the push is gated.

**Verdict not ready yet.** Layers 0-2 are known when the message is stored. A leftover gets the local model for at most
`MAIL_FILTER_WAIT_S` seconds (default 6, bounded); if it is still not ready, the mailbox's `on_unknown` decides: `notify` (default,
**fail open**: one extra ping costs less than a missed important mail) or `silent`. Any error in the gate sends the push as it always did.

## Endpoints (all under `/v1/mail/filter`, person-only, another person's mailbox is a 404)

| Call | Purpose |
|---|---|
| `GET status?account_id=` | `{mode, notify, live, live_notify, live_sort, shadow:{since, days, counts, label_share, agreement}, sort:{operator_released, effective, blocked_by, folders, reverts_possible}, feedback, model}` |
| `GET policy?account_id=` / `PUT policy` | `mode` tag_only\|sort, `notify` all\|important_only\|none, `on_unknown`, `sort_labels`, `folders`, `always_notify`, `never_notify`, `live_notify`, `live_sort`, `shadow_days`. Lists take addresses, domains or the `h:<id>` the server gave back |
| `POST feedback` | `{account_id, message_id, action}`, action: `not_spam` `spam` `always_notify` `never_notify` `block_sender` `allow_sender` (layer 0; `not_spam` on a sorted message also restores it) |
| `POST revert` | `{account_id, since_hours?, message_ids?}` |
| `GET sorted?account_id=` | the undo list: what the filter moved and can still put back (`id` it has now, `kind`, `folder`, `from_folder`, `at`); no sender, no subject |
| `GET report` | per mailbox of the person: shadow counts and label shares, aggregates only |
| `GET /v1/mail/features` | `mail_filter: true\|false` |

Everything is off (404 `mail.feature_off`) unless `MAIL_FILTER_ENABLED=1`; `revert` still answers.

## Environment

| Variable | Meaning |
|---|---|
| `MAIL_FILTER_ENABLED` | master switch (default off): observe, count, gate, and the routes |
| `MAIL_FILTER_SORT` | the operator's release of the sort (default off) |
| `MAIL_FILTER_WAIT_S` | how long the push waits for a verdict (default 6, max 30) |
| `MAIL_FILTER_MIN_CONF` | confidence floor for acting on a verdict (default 0.7) |
| `MAIL_FILTER_SPAM_SCORE` | server spam score from which a message counts as spam (default 8.0) |
| `MAIL_FILTER_OBSERVE_AGE_H` | mail older than this is not observed (default 72) |
| `MAIL_FILTER_DB` | the filter's SQLite file (default `/data/mail_filter.sqlite`) |

## What is not covered

- The mail server's own configuration (whether it stamps `X-Spam-Status` / `Authentication-Results`, whether it empties its Junk folder on a
  schedule) lives outside this repository. The filter reads those headers when present; treat a server that stamps nothing as «no server
  verdict». That is also why Trash and Spam are refused as sort targets.
- The chat tool `mail_triage` (the assistant reading a mailbox on request) is a separate, interactive, read-only path and is unchanged.
