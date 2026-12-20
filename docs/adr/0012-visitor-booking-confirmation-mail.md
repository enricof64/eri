# ADR 0012: a restricted «booking confirmation» mail source for anonymous visitors

- Status: **accepted** (2026-12-19), by the owner. Amends the send rule of SPEC §263 (a person's mailbox is written to only by the person's own click) for one narrow case.
- Context: SPEC 952 (ERI Booking), SPEC §263, `brain-assist/assist/himalaya.py`.

## Context

ERI sends mail from a person's mailbox only with a `SendAuthority`: a sealed proof that the person's own click reached the server. An AST test lists the only modules that may mint one. The assistant's own mailbox sends unattended only for the `mail-autoreply` job.

A public booking page is filled in by a stranger. The person who owns the page wants that stranger to get a confirmation, from a mailbox the owner chose among the ones already linked in ERI. Nobody clicks at that moment, so the existing rule would refuse. Widening it «for forms» would turn every booking page into a relay: type `victim@…`, get a mail from the owner's address.

## Decision

Add a **new, explicit send source `booking`** next to `card` and `proposal`, with these properties, enforced in code and pinned by tests (`tests/test_booking_mail.py`, `tests/test_mail_card_matrix.py`):

1. **Opt-in per booking type.** A type with no sender mailbox never mails. The sender must be one of the owner's own linked mailboxes that can send (never a read-only Gmail connection, never another person's). A kill switch (`BOOKING_MAIL`) and a missing public URL also stop it.
2. **Recipient locked in the proof.** `mint_booking_authority(person, mailbox, to)` seals the single recipient. `send_raw` refuses a booking proof for any message whose `To` is not exactly that address, or that has a `Cc`, `Bcc`, `Reply-To`, `Sender` or `Resent-*` header, or that is sent from another mailbox or another person's mailbox, or whose seal does not match. A booking proof opens nothing else (`_authorised`, used by cards and drafts, rejects it).
3. **The address is the one the visitor typed into the form of a booking that exists.** It passes a strict single-address check (no list, no display name, no whitespace or angle brackets). No route, tool or argument takes an address to mail: `mailer.send` takes the stored booking row and nothing else.
4. **Fixed templates.** The subject and body are built from texts of ours and values the owner wrote (title, place, display name), times and URLs we computed. **Nothing the visitor typed (name, note, answers) is ever in a mail.** The attachment is the event as an `.ics`, without the visitor's address.
5. **Only on a decision.** `manual` types send nothing when a request arrives (an unverified address gets no mail); they send when the owner approves or declines, which is the owner's consent. `auto` types send the confirmation. A cancellation sends one mail.
6. **Hard caps, persisted:** per recipient per day, per owner per day, per instance per day, and one mail per (booking, kind). Over a cap the mail is skipped and audited, never queued.
7. **One caller.** Only `booking/mailer.py` calls `mint_booking_authority` (AST test).
8. **Audit.** Each attempt is a `mail_log` row (a salted hash of the recipient) and an `audit` event; neither holds an address.

## Consequences

- The strongest remaining abuse is one fixed, non-clickable-bait mail per booking to an address a stranger typed, from the owner's address, capped per recipient and per day, and preceded by the page's rate limits and proof of work. Owners who want zero such mail leave the sender empty (the default).
- A bug in the booking code can at worst mail the stored visitor address of a real booking; it cannot mail another address, because the transport refuses it.
- `docs/privacy-and-security.md` lists this as the one case where ERI mails someone who is not its user.
- Not covered: reminders before the appointment, mails in the visitor's name, replies. Each would need its own decision.
