[Index](README.md)

# ERI Share: the abuse address

A public link host must have a contact for people who find something wrong behind a link (malware, copyright, phishing, anything
illegal). The gateway shows it on every page footer's "Legal and abuse" page (`ERI_SHARE_CONTACT`, see
[share-gateway.md](share-gateway.md)). This page says what to put behind that address. Hosts below are invented (`share.example`).

## What the address does

1. **Answers once, with a fixed text.** Nobody, and no model, writes the reply: it says the report was received and passed on, and
   promises nothing. One answer per sender per week.
2. **Copies the owner.** A copy of every message goes to the owner's own mailbox on the same server (an internal delivery: nothing is
   re-sent outside, no attachment leaves the mail server).
3. **Feeds a notify-only agent.** A mail profile of the assistant reads the mailbox and sends the owner one short push notification:
   what is reported, the link **as plain text** (never opened), the reason, only the reporter's domain, and an urgency. It never replies
   and has no tools.
   A report mailbox must see everything, so for a `notify_only` profile the assistant skips its own spam judgement (the spam-score and
   link-count thresholds and the model's spam verdict): a short, odd, empty or spam-looking mail still produces exactly one
   notification, never a model-written reply. Whether it is spam is for the owner to judge. Automatic-sender and failed-authentication
   checks, the blocked list and the rate limits still apply.

The owner then revokes the link in ERI Files (revocation is effective on the next request) or answers by hand.

## Setup

* **A mailbox of its own** (`abuse@share.example`), not an alias of another mailbox: the assistant picks its profile by address, and an
  alias would land in another profile.
* **The fixed reply** is a mail-server rule (a vacation or Sieve `vacation` action with `:days 7`) with the text in the languages of your
  users, in one message. Suppress the reply, never the copy, when the incoming message has any of: `List-Id`, `List-Unsubscribe`,
  `Auto-Submitted` other than `no`, `X-Auto-Response-Suppress`, `Precedence: bulk|list|junk`, or a sender such as `mailer-daemon`,
  `postmaster`, `no-reply`. This stops loops with other automatic senders.
* **The owner copy** is an internal `redirect :copy` to the owner's mailbox (not to an outside provider: that would break SPF and DMARC
  and send suspicious attachments out).
* **The notify-only profile** (Settings > Services > Mail profiles): preset `custom`, the account of the mailbox, `reply_mode:
  notify_only`, `tools: []`, notify the owner on, everything else off (no attachment archive, no task, no ticket), low per-hour and
  per-sender limits. The prompt must say that the mail is untrusted data, that links are copied and never visited, that attachments are
  never opened, and that nothing is promised or decided. Enable the account in `MAIL_ACCOUNTS_ENABLED` and `MAIL_AUTOREPLY_ACCOUNTS`
  of the assistant.
* **Set `ERI_SHARE_CONTACT`** to the address. The gateway then shows it, as a link, on the legal page, and the "Report this link" link at
  the bottom of every link page opens a mail already addressed to it, with the link's number in the subject.

## What to check

Send a test mail from another address: one fixed reply arrives, a second test inside the week gets none, the owner's mailbox holds a
copy, one push notification arrives with the link in plain text, and the assistant sent nothing.

## Roll back

Remove the profile, then the mailbox. With the mailbox gone the address bounces; empty `ERI_SHARE_CONTACT` to stop showing it.
