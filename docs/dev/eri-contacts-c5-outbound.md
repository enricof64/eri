# ERI Contatti C5: approved outbound WhatsApp messages

Status: contract and plumbing only. **Nothing here can send anything today**: crate `rust/crates/eri-wa-outbound` has no
dependant (a test fails if a binary or crate adds one), no route, no migration, and every switch defaults to off.
Roadmap: [eri-pim-roadmap.md](eri-pim-roadmap.md), phase C5. Reading messages already exists (the ERI Messaggi bridge, `wa-bridge/`);
this is the other direction, and it is deliberately smaller and slower to open.

## The rule

An outbound message is **always an approval card**: the exact text, the recipient (a contact, with the last two digits of the number),
the channel (`whatsapp`). A **person** approves that card, and only that card. An agent, a service credential or an impersonation can
**propose** a card and nothing else. There is no autonomous send and no "send on my behalf" mode.

## What the crate gives

| Piece | Where | What it does |
|---|---|---|
| Switches | `policy.rs` | `ERI_WA_SEND_KILL` (always wins; fails closed: any value except `0/false/no/off` is on), `ERI_WA_SEND_MODE` (`off` default, `dry_run`, `live`), the setting `contacts.outbound` (read again at every call). All three must agree, else the effective mode is `off` |
| Opt-in | `policy.opted_in` | per person, for their own account; nobody by default. Needed to propose, approve and undo |
| Recipient | `recipient.rs` | resolved from a contact id; a number not in that contact is refused; a contact with several numbers must say which; **groups are refused** (no group field exists on the bridge type either); a number that is not in the contacts cannot be reached at all. Resolved again at approval, so a number removed from the contact after the proposal is refused |
| Who | `rules::who` | `oidc`/`device` without impersonation or service flag is a person; anything else proposes only |
| Quiet hours | `policy.quiet` | a proposal made inside them is **held** (not shown); `release_held` shows it when they end. They never block a person who is looking at a card |
| First message | `engine.approve` | the first message to a contact that this person never wrote to through here answers `NeedsFirstConfirm`; the app asks once more and calls again with `confirm_first = true` |
| Limits | `rules::check_rate` | per person: daily (default 20, rolling 24 h) and burst (default 3 in 5 min). Only real sends count |
| Idempotency | key per owner | the same key and the same message is the same card; the same key with a different message is refused (`key_reused`); approving a sent card again returns `AlreadyDone` and sends nothing; the bridge receives `owner:key` |
| Dry run | `Mode::DryRun` | the whole flow runs, the bridge is never called, the card ends `dry_run` |
| Undo | `engine.undo`, `bridge.can_revoke()` | inside the window (default 120 s) and only if the bridge can **delete for everyone**; otherwise the card says `CannotUndo` **before** approval (`CardView.undo`) and again afterwards |
| Expiry | `card_ttl_secs` (24 h) | a card nobody approved dies; `sweep` marks them |
| Audit | `audit.rs` | one line per step: `wa_outbound kind= card= owner= contact= who= code= at=`. **Ids and codes only**: the event type has no field for a text, a number or a name, ids are validated as plain tokens (no log injection), and `Debug` of every private type is redacted. A canary test checks it on every path |
| Bridge | `bridge.rs` | trait `WaBridge` (`send`, `can_revoke`, `revoke`); `FakeBridge` for tests (no network), `NoBridge` refuses everything. Errors carry no text |

The bridge's failures are told apart: **not connected** is definitely-not-sent, so the card stays pending and the person may approve
again; a **timeout or broken answer** means the message *may* have gone out, so the card becomes `unknown` and is never approved again
(`send_unknown`): the person looks at the chat and rejects the card, and a new message is a new card with a new key. Nothing retries
by itself. A refusal by the bridge closes the card (`failed`). While a send is in flight a second approval is refused (`in_flight`), not repeated.
Throwing the kill switch also stops undo (it is an outbound call too) and any pending approval.

## What is NOT here (each is its own reviewed step)

1. The service wiring: routes, a durable ledger (the in-memory store is the reference behaviour), the `contacts.outbound` setting row,
   the contact book read from the card store, the card in the apps.
2. The real `WaBridge`: the existing `wa-bridge` `POST /send` sends text; it has **no revoke route yet**. Until a `POST /revoke`
   (whatsmeow `RevokeMessage`) is added and the adapter reports `can_revoke() = true`, every card shows "cannot be undone".
   The existing `POST /send` also takes **no idempotency key** today: the adapter must make the bridge honour the `owner:key` it is
   given (or dedupe on it), otherwise the `unknown` state above is the only protection against a double message.
3. Groups, media, scheduled sends, reply threading: none.
4. Any agent tool that proposes cards (C3 drafts stay "shown, not sent").

## Legal and consent notes

- The WhatsApp account is the **person's own**. The person is responsible for how it is used, for the messages they approve, and for
  respecting WhatsApp's terms and the law where they and the recipient live. ERI does not make that responsibility go away and
  does not give legal advice; an unofficial client (the bridge uses whatsmeow) can get an account restricted, and automated or bulk
  messaging is the usual trigger. This is why: one card = one message, rate limits, no groups, no autonomy.
- The recipient is a third party. ERI never messages someone the person does not already have as a contact, and never a group.
- Drafts written by an assistant are the assistant's proposal; the approved text is the person's message.
- Message texts are personal data of two people. They are never written to logs, the audit trail, error values or metrics; they live
  only in the card (until expiry or deletion) and on their way to the bridge.
- Switching the feature on is the person's own act (opt-in), and so is switching it off: the kill switch and removing the opt-in both
  stop everything at once.

## Manual verification checklist (for the owner, before the wiring PR is merged and again before the first real message)

All with the bridge in **dry-run**, invented contacts, then one real message to yourself.

1. Defaults: with no env set and no setting row, proposing a card answers `off`. `ERI_WA_SEND_MODE=live` alone is still `off`; the
   setting alone is still `off`.
2. Kill switch: `ERI_WA_SEND_KILL=1` with everything else on: propose, approve and undo all answer `off`. Unset it: they work.
3. Opt-in: a second account without opt-in cannot propose.
4. An agent (impersonation or service token) proposes: the card appears; approving it with the same credential is refused
   (`not_a_person`); you approve in the app: sent (dry-run: recorded, bridge untouched).
5. Recipient: a contact with two numbers asks which; a number typed that is not on the contact is refused; a group is refused;
   a contact you delete before approving makes the approval fail.
6. First message to a contact asks for the extra confirmation; the second does not.
7. Quiet hours: propose at night, see nothing; after they end the card appears with a fresh expiry.
8. Limits: send above the daily and burst limits: refused with `daily_limit` / `burst_limit`.
9. Idempotency: approve twice quickly: one message. Same key proposed twice: one card.
10. Logs: grep the service log and the audit lines for a distinctive word of the message and for the last digits of the number: zero hits.
11. Undo: with a bridge that can revoke, undo inside the window deletes it for the recipient too (check the other phone); after the
    window it is refused. With a bridge that cannot, the card says so before you approve.
12. Live to yourself only: one real message to your own second number, then switch back to `dry_run`.
