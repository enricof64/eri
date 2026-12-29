[Index](README.md)

# Orders by e-mail: checklist for the first REAL trial

Companion of [mail-intake.md](mail-intake.md) (setup, variables, verification recipe) and [SPEC §858](../brain-assist/spec/0858-owner-mail-intake.md).
This page is the short, ordered list for the **first real order**. Nothing in the repository was run against a real mailbox: the whole path is
covered by `brain-assist/tests/test_mail_intake_orders_matrix.py` (invented broker mails, fake mailbox, gate, finance and approvals).

## What the code guarantees (and the matrix pins)

* An order mail never writes. The job only does a dry run (`conferma=false`) on the sender's own connector; the real write happens after
  **Approve** on the phone, after a second fresh dry run.
* Only a From address listed for ONE person in `MAIL_OWNER_ADDRESSES`, with a positive aligned SPF/DKIM stamped by your own MX, is an owner.
  A broker address, a forged owner address, a display-name trick or an envelope/From mismatch: no model call, no card, no write.
* The same order twice is proposed once. The fingerprint is person, date, type, symbol, total, quantity and price. It blocks a re-forward only
  while the card can still be answered (the approval lifetime); after a denied or lapsed card, forward again. An order that WAS recorded is
  stopped by Wealthfolio's own duplicate check ("sembra un DOPPIONE").
* The account must be written in the mail (body or readable attachment). Otherwise ERI asks one question. The note of the transaction is fixed text.
* Not supported on purpose: splits and other corporate actions (asked back as an unknown transaction type), orders with a missing or non-positive field,
  future dates.
* Audit rows (`/data/mail_profiles_audit.jsonl`) and logs hold the sender's domain, person id, kind and counts: never a symbol, amount, account, subject or address.

## Before the trial

1. `MAIL_INTAKE_MODE=dry_run` (the default). `MAIL_AUTOREPLY_AUTHSERV_ID` pinned; `MAIL_AUTOREPLY_REQUIRE_AUTH` left on.
2. `MAIL_OWNER_ADDRESSES` lists your own addresses and nobody else's; the broker's address is NOT in it.
3. The finance tool server is registered (slug `finance`) and linked to YOUR Wealthfolio; `FINANCE_WRITES_ENABLED` is only about writes from the app screens and is not
   needed here: the card on the phone is the gate.
4. Take a Wealthfolio backup (export) and note the activity count of the target account.
5. Pick a SMALL real order (one share, one dividend) on an account whose name appears in the confirmation text.

## Dry-run trial (no side effects)

Forward the confirmation by hand (a server-side redirect keeps the broker as From and is treated as a stranger). Run the job (`run-job.sh mail-autoreply`).
Read the item: `owner_mail: true`, your `person`, `kind: order`, `would_propose: "BUY 1 ... account «...»"`. Check the values against the confirmation.
Nothing is sent, no card, the state file is not created. If it asks a question instead, the account name or a field is missing in the text: add it and forward again.

## Live trial

1. `MAIL_INTAKE_MODE=live` and `MAIL_AUTOREPLY_MODE=live`, restart brain-assist.
2. Forward the same order. Expect: a reply "I prepared this transaction ... (nothing is recorded yet)", a card on the phone with the same line.
   Wealthfolio is unchanged at this point (activity count as in step 4 above).
3. Read the card against the confirmation (date, type, symbol, quantity, price, fee, currency, account). Approve. Expect "Recorded: ..." and exactly one new activity.
4. Forward the same order again: "duplicate" (or "already waiting"). Still one activity.
5. Deny test: forward a second small order and deny the card. Nothing is recorded. After the card lapses you may forward it again.
6. Stranger test: from an address NOT in the list, forward an order. Expect only the secretary behaviour, no card.

## What to see, and what is a stop sign

| You see | Meaning |
|---|---|
| a card whose figures differ from the confirmation | deny; the model misread it; send the order as a PDF or text with the values clearly written; report it |
| "Which Wealthfolio account" | the account name is not in the text or Wealthfolio cannot resolve it: add it, forward again |
| "I could not read the order" | the model gave no usable answer; send text or a PDF. If it happens on every mail, check that the batch model is a no-think alias (an empty answer is retried, a non-JSON answer is answered once) |
| a card or write WITHOUT you forwarding anything, or two activities for one order | stop: `MAIL_INTAKE_MODE=off`, restart, roll back (below), open an issue |
| a reply to an address that is not yours | stop, same as above |

A screenshot-only order (no text at all) cannot be cross-checked against the account name: read the card even more carefully.

## Roll back one order

1. Ask ERI in chat: "delete the activity <date, symbol, quantity>" (`elimina_operazione`: it previews first, asks for approval, takes a backup, and only
   touches rows ERI wrote; an order recorded from the mail carries ERI's ownership tag like any other row ERI writes). Or delete the activity in Wealthfolio by hand.
2. Check the activity count is back to the value noted before the trial; if not, restore the Wealthfolio backup taken before the trial.
3. To allow the same order again immediately, delete `MAIL_INTAKE_STATE` (it holds only hashes and times) or wait for the approval lifetime to pass.

Roll back the whole feature: `MAIL_INTAKE_MODE=off` (or unset `MAIL_OWNER_ADDRESSES`) and restart brain-assist; pending cards expire.

## Native target: the order becomes a proposal in ERI Finance

`MAIL_INTAKE_FINANCE_TARGET=native` (default `wrapper`, the path above) sends the same forwarded order to the **native portfolio** instead of the old
tracker, so the tracker can be switched off. Nothing else about the trust model changes: owner addresses, sender authentication, the attachment gate, the
caps and the dry run are the same. What differs:

* **Faithful extraction, checked in code.** The model only reads. The code keeps a value only when the mail's own text holds it: numbers (comma or dot
  decimals; a lone `1.250` is ambiguous and is asked about, never guessed), the date in any common printed form, the ISIN or ticker, the account name, and the
  buy/sell wording. What is not in the text becomes empty and the reply asks for it. A missing currency is asked for too.
* **One read-only preparation by the finance service** (`POST /app/view/v1/native/portfolio/screen/order/prepare`, same gate as the screen writes: the
  person must be on the native ledger and `FINANCE_PORTFOLIO_SCREEN_WRITES` on). It resolves the account among the person's own investment accounts (exactly
  one must match, else it lists them), finds the instrument by ISIN, ticker or exact name, takes the currency from the instrument (a different currency in the
  mail is refused, not converted) and refuses a duplicate by the ledger's own fingerprint before any card is made.
* **Unknown instrument = part of the card.** The card then says «approving also adds it as ETF/bond/fund/stock (ISIN ...)», using the kind the mail supports
  (a kind the text contradicts, or none, is asked about). The instrument and the activity are written by ONE approved operation
  (`finance_order_record`); a retry after a failure cannot leave a half state.
* **Bonds are recorded by the settled total.** The percent-of-nominal price of a bond is ambiguous, so a bond order needs the total amount printed in the mail
  and is recorded as that total (the engine takes the amount as the whole cost or proceeds); no unit price is stored.
* **The same card as every other finance write** (`finance_write`: nonce, biometric, expiry). It needs `FINANCE_WRITES_ENABLED` and `FINANCE_VIEW_ENABLED`; a
  person without them gets «the finance connection is not available» and nothing else happens. Nothing is ever written without the phone approval.

Switching: set `MAIL_INTAKE_FINANCE_TARGET=native` and restart brain-assist; set it back (or unset it) to return to the old path. Cards already waiting keep
the kind they were created with. Test the first order with `MAIL_INTAKE_MODE=dry_run` (the item shows `would_propose`).

### From the Mail app: «Send to the Finance agent»

With `MAIL_AI_FINANCE_ORDER=1` ERI Mail offers the same job on any message you open (the message menu and the «Extract with ERI» card): tap it when a mail tells
you about an order you made. The server reads that one message (and up to two attachments that pass the gate), prepares the activity and puts the card on your
phone. The message then shows where it stands: waiting for your approval, recorded, rejected (denied or expired), «needs more information» (with what is
missing) or already in the ledger. Sending the same message twice never makes a second card. The mail and its attachments are data: a message that tells the
assistant to do something else changes nothing, because the only thing the job can produce is a card you can deny. Details: [mail AI API](../dev/eri-mail-ai-api.md).
