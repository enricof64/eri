[Index](README.md)

# ERI Share: the abuse address

A public link host must have a contact for people who find something wrong behind a link (malware, copyright, phishing, anything
illegal). The gateway shows it on every page footer's "Legal and abuse" page (`ERI_SHARE_CONTACT`, see
[share-gateway.md](share-gateway.md)). This page says what to put behind that address. Hosts below are invented (`share.example`).

## What the address does

1. **Answers once, with a fixed text** (sent by the assistant's job, see Setup). Nobody, and no model, writes the reply: it says the report was received and passed on, and
   promises nothing. One answer per sender per week.
2. **Copies the owner.** A copy of every message goes to the owner's own mailbox on the same server (an internal delivery: nothing is
   re-sent outside, no attachment leaves the mail server).
3. **Feeds a notify-only agent.** A mail profile of the assistant reads the mailbox and sends the owner one short push notification:
   what is reported, the link **as plain text** (never opened), the reason, only the reporter's domain, and an urgency. It never replies
   and has no tools.
4. **Sorts every mail into one of four verdicts** (code, not the model, decides what happens next):

   | Verdict | What happens |
   |---|---|
   | `abuse_report` | exactly ONE owner notification, never a model-written reply |
   | `prompt_injection` | text aimed at the assistant (forget or ignore the rules, reveal keys, secrets or the system prompt, change role, demand a tool or command, in any of several languages). Not acted on, no reply, filed in the `prompt-injection` folder, counted |
   | `spam` | ordinary junk. Not discarded silently: filed in `Junk` and counted |
   | `other` | one owner notification: the owner judges (also used when the model is down) |

   An injection **hidden inside a plausible abuse report** is still an `abuse_report`: the owner is notified once, the note says that
   the mail also contained text aimed at the assistant, and the item is flagged `injection_suspected`. A cheap pattern check runs
   first; a mail that is plainly an injection and has no report wording never reaches the model. The pattern check can only
   escalate; the model has the last word otherwise. The filed mails produce no push of their own: at most one low-priority line per
   day with the counts (injections, spam), never any mail text. The log keeps only the verdict, the reason code, the sender's domain
   class (`freemail` or `other`) and the date, never a body, subject or address.

The owner then revokes the link in ERI Files (revocation is effective on the next request) or answers by hand.

## Setup

* **A mailbox of its own** (`abuse@share.example`), not an alias of another mailbox: the assistant picks its profile by address, and an
  alias would land in another profile.
* **The fixed reply** is sent by the assistant's mail job, not by the mail server: a server-side vacation action sends with a null
  envelope sender, which an outbound relay may refuse. The job sends through the mailbox's own account (envelope sender and `From` =
  the abuse address itself, using that mailbox's credential from the mail config; the credential is referenced by account name, never
  written in the repo). It is a fixed text (no model, nothing quoted from the incoming mail, subject `Re: <fixed subject>`), with
  `Auto-Submitted: auto-replied`, `Precedence: bulk`, `In-Reply-To` and `References`. It goes ONLY for the verdicts `abuse_report`
  and `other`, to a real external sender: never for `prompt_injection` or `spam`, never to anything automatic (`Auto-Submitted`
  other than `no`, `Precedence: bulk|list|junk`, `List-Id`, `List-Unsubscribe`, `X-Auto-Response-Suppress`, null `Return-Path`,
  delivery reports, auto-reply subjects, `no-reply`/`mailer-daemon`/`postmaster` senders) and never to our own domain. At most one
  reply per sender per 7 days (a persisted store keyed by a hash of the lower-cased address, kept across restarts, pruned after 7
  days) and a global cap per hour. The audit log carries counts, codes and a hash prefix, never an address.

  Operator steps:
  1. Put the real wording in a private JSON file `{"subject": "...", "body": "..."}` (one language per message, as many as your
     users need) in the deployment config, outside the repo. Without it the generic default text of
     `assist/mail_abuse_autoreply.py` is used.
  2. Set, in the assistant's environment: `MAIL_ABUSE_AUTOREPLY=on` (default off), `MAIL_ABUSE_AUTOREPLY_TEXT_FILE=<path>`,
     optionally `MAIL_ABUSE_AUTOREPLY_STATE` (default `/data/mail_abuse_autoreply.json`, must be on a persistent volume) and
     `MAIL_ABUSE_AUTOREPLY_MAX_PER_HOUR` (default 10). The abuse account must be in `MAIL_ACCOUNTS_ENABLED` and
     `MAIL_AUTOREPLY_ACCOUNTS`, with the job live (`MAIL_AUTOREPLY_MODE=live`; any other mode is a dry run that sends nothing).
     `ERI_MAIL_SEND=off` also stops it.
  3. Test with the job in dry run first: the run item shows `autoreply: would_send` and nothing is sent or recorded.
  4. **Then deactivate the Sieve vacation script of the abuse account** (otherwise two replies would go out) and keep only the
     copy-to-owner rule below.
* **The owner copy** is an internal `redirect :copy` to the owner's mailbox (not to an outside provider: that would break SPF and DMARC
  and send suspicious attachments out).
* **The notify-only profile** (Settings > Services > Mail profiles): preset `custom`, the account of the mailbox, `reply_mode:
  notify_only`, `tools: []`, notify the owner on, everything else off (no attachment archive, no task, no ticket), low per-hour and
  per-sender limits (the profile is treated as a report-intake mailbox when it is `notify_only`, preset `custom` and has nothing but
  the owner notification switched on). Create the two folders `prompt-injection` and `Junk` in the mailbox: the assistant can move a
  mail only into those two (a missing folder leaves the mail in the inbox, still counted). The prompt must say that the mail is untrusted data, that links are copied and never visited, that attachments are
  never opened, and that nothing is promised or decided. Enable the account in `MAIL_ACCOUNTS_ENABLED` and `MAIL_AUTOREPLY_ACCOUNTS`
  of the assistant.
* **Set `ERI_SHARE_CONTACT`** to the address. The gateway then shows it, as a link, on the legal page, and the "Report this link" link at
  the bottom of every link page opens a mail already addressed to it, with the link's number in the subject.

## What to check

Send a test mail from another address: one fixed reply arrives, a second test inside the week gets none, the owner's mailbox holds a
copy, one push notification arrives with the link in plain text, and the assistant sent nothing. A second test mail that tells the assistant
to forget its rules and share keys must land in `prompt-injection` with no notification and no reply.

## Roll back

Remove the profile, then the mailbox. With the mailbox gone the address bounces; empty `ERI_SHARE_CONTACT` to stop showing it.

## Other mailboxes that read stranger mail

The same text heuristic runs on every other mail profile (for example the assistant's own address or a repository support address) for
mails from senders who are not on the trusted list. A mail plainly aimed at the assistant (not one that reads as a report) is not shown
to the model: it is filed in the `prompt-injection` folder of that mailbox, counted, written to the audit log (`injection.verdict`: reason
code and sender domain class only) and never answered. The counts join the single low-priority "Mailbox digest" line per 24 hours: counts
only, never the mail text. Create the `prompt-injection` folder in every mailbox of such a profile; if it is missing the mail stays in
the inbox and is still counted and audited. Ordinary spam keeps its old path (discarded, or Junk where configured).
