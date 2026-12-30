[Index](README.md)

# Switching the assistant's address on as a secretary: checklist

For an install where the assistant has its own mailbox and the owner wants strangers who write to it to get a short, honest reply
(see [the guide](../guide/eri-mail-secretary.md) and [mail-profiles.md](mail-profiles.md)). Every step needs the previous one green.
Nothing here changes the master switch.

## The one rule

`MAIL_AUTOREPLY_MODE` is the master switch for **every** mail profile and for the single-address secretary. **Do not change it for this
checklist.** Use a per-call dry run instead (step 5), and the profile itself as the on/off control (step 8).

## Why deleting the profile is the switch

The single-address secretary runs only on a mailbox that **no profile names**. A profile that is merely disabled still counts as naming
it, so the secretary stays off. To hand the mailbox to the secretary, the profile for that mailbox must be **deleted** (a one-line audit row
is written). Back it up first, so the rollback is a restore.

## Checklist

0. **Settings.** `MAIL_AUTOREPLY_AUTHSERV_ID` must be set (without it every stranger is dropped as unauthenticated); the owner and partner levels also need `MAIL_AUTOREPLY_MX_HOSTS`. See `mailbox-connect.md`.

1. **Receiving-server header check.** Submit a message with a mailbox login that carries an extra `Authentication-Results` line naming your
   server's authserv-id. It must not arrive with that line; configure the server to strip such lines on every listener, then repeat.
   Also confirm that on mail from outside your server's own line sits above its `Received:` line. Metric: no delivered message carries a
   sender-written `Authentication-Results`.
2. **Aliases.** List in `MAIL_AUTOREPLY_NEVER_REPLY` every address that delivers into an assistant mailbox, test accounts included, and
   decide which person each alias belongs to. Such an address must never be treated as a stranger.
3. **Headers.** Deploy a build whose mail fetch includes the delivery and spam headers, then check one real mail in a dry run: the audit shows
   the delivery address being matched.
4. **Filters.** Deploy a build with the narrowed prompt-injection rules and the first-hit note (the owner gets one low-priority note a day).
5. **Per-call dry run.** Call the job once with `{"dry_run": true}`:
   `POST /v1/internal/jobs/mail-autoreply` with body `{"dry_run": true}`. A dry run sends nothing and writes no state. Feed it about 20
   invented mails in the usual languages. Metric: no unparsable answer, no "I passed it on" that the code does not record, the sender's
   language every time, no tool mentioned.
6. **Owner forwards (if used).** If owner mail intake is on, forward one document from an owner address and check that one ledger row
   appears and `mail_intake_state.json` is created. The health page lists a warning when intake is live and nothing was ever handled.
7. **Ceilings.** Keep `MAIL_BOT_MAX_PER_DAY` low for the first days (for instance 10) and the per-path limits tight
   (`MAIL_AUTOREPLY_MAX_PER_DAY=5`, `MAX_PER_HOUR=2`, `SENDER_PER_DAY=1`). The shared ceiling covers every unattended path together.
8. **Baseline and switch.**
   - Back up the profiles file, then delete the profile for that mailbox in the app.
   - The first live run must report `first_run: true` and `baseline: true` with `replied: 0`: the backlog is marked, not answered.
   - Confirm the secretary state file now exists.
9. **Watch for 14 days.** Per day: replies sent, discards by reason (the daily summary), spam and prompt-injection counts, canned-receipt
   count, send failures, and `bot_cap.hit` audit rows. Read a sample of three sent replies each week.

## Rollback

Restore the profile from the backup. The mailbox is then covered by a profile again and the secretary stops. If anything sent to an own or
alias address, or one complaint arrives, or the canned-receipt share passes 20 percent, roll back first and investigate after.

## One address, three modes (an assistant mailbox that also has an owner)

For an address whose profile is `notify_only` (strangers get no reply): *off* = leave `MAIL_AUTOREPLY_MODE` at anything but `live`;
*notify_only* = keep the profile with `reply_mode: notify_only`; *reply* = back up the profiles file, delete that address's profile, keep
`MAIL_AUTOREPLY_MODE=live` and the tight caps of step 7. The owner's own mail on the same address is unaffected (it goes to the assistant,
SPEC 1013). Rollback: restore the profile.
