[Index](README.md)

# Owner mail intake: forward a document or an order to the assistant

An owner forwards an invoice, a receipt, a letter or a PDF to the assistant's mailbox and it is filed in Paperless; they forward a bank or broker
order (screenshot, PDF, or mail text) and ERI prepares a Wealthfolio transaction that is recorded **only after they approve it on the phone**.
Mail from anyone else is answered by the secretary, as before. Contract: [SPEC §858](../brain-assist/spec/0858-owner-mail-intake.md).

## Enable (operator, host environment; no address belongs in the repository)

`MAIL_AUTOREPLY_MODE` and `MAIL_INTAKE_MODE` can also be set in Settings > Automations (administrators). Moving either to `live` asks for a typed
confirmation and is audited; the value is never copied from the environment, and a variable set in the environment wins and locks the field.

1. The mailbox: `MAIL_AUTOREPLY_ACCOUNT=<name in the himalaya config>` (or `MAIL_AUTOREPLY_ACCOUNTS`), `MAIL_AUTOREPLY_AUTHSERV_ID=<authserv-id your MX writes>`, `MAIL_AUTOREPLY_MX_HOSTS=<host your MX writes after "by" in its Received line>` (without it no owner is granted),
   `MAIL_AUTOREPLY_REQUIRE_AUTH` left on. Intake refuses to run without the pinned id.
2. The owners: `MAIL_OWNER_ADDRESSES="alice=a1@example.com,a2@example.net;bob=b1@example.org"` (person = registry user id), or `MAIL_OWNER_ADDRESSES_FILE`
   (one `person=addr,addr` per line). Remove those addresses from `MAIL_AUTOREPLY_NEVER_REPLY`/`MAIL_AUTOREPLY_DENY` if they are there.
3. Services: Paperless connected (as for `paperless_upload`), the `attachment-gate` profile up (`ATTACH_GATE_URL`, `ATTACH_GATE_TOKEN`; ClamAV is part of
   it), the finance tool server registered as a server with slug `finance` (`MAIL_INTAKE_FINANCE_SLUG`) and linked to each person's Wealthfolio.
4. Start in `MAIL_INTAKE_MODE=dry_run` (the default) with `MAIL_AUTOREPLY_MODE=live` or not; check the plan; then `MAIL_INTAKE_MODE=live` and `MAIL_AUTOREPLY_MODE=live`.

| Variable | Default | Meaning |
|---|---|---|
| `MAIL_OWNER_ADDRESSES` / `_FILE` | unset = intake off | person-to-addresses map |
| `MAIL_INTAKE_MODE` | `dry_run` | `off`, `dry_run`, `live` |
| `MAIL_INTAKE_STATE` | `/data/mail_intake_state.json` | caps, proposals and archived hashes (no addresses) |
| `MAIL_INTAKE_MAX_PER_DAY` / `_HOUR` / `_RUN` | 20 / 8 / 4 | per person; a capped mail waits for the next run |
| `MAIL_INTAKE_FINANCE_SLUG` | `finance` | slug of the finance tool server |
| `MAIL_INTAKE_PAPERLESS_TAGS` | `mail-intake` | tags added to every archived file (plus the person's routing tag) |
| `MAIL_INTAKE_PAPERLESS_WAIT_S` | 20 | how long to wait for Paperless to consume a file before saying «processing» |

Behaviour to know: only a forward by hand keeps the owner as the From address; a server-side redirect keeps the bank as From, which is a stranger.
Every attachment, an owner's too, goes through the sandbox and the antivirus; an infected or unscannable file is dropped and reported. A forwarded
order proposes a transaction only when the account name is written in the mail and Wealthfolio resolves it; otherwise ERI asks one question. The
approval card expires (about 15 minutes): forward again if it lapses. A mail can contain hostile text: it cannot change the two fixed actions.

## Verification recipe (on the host, with the real owner addresses in the environment)

1. `MAIL_INTAKE_MODE=dry_run`. From an owner address send a mail with a small PDF invoice. Run the job (`run-job.sh mail-autoreply`) and read the result:
   the item shows `owner_mail: true`, `person`, `kind: document`, `would_archive`; nothing is uploaded, no reply, no state file change.
2. Send the same mail from a non-owner address (a personal address not in the list): the item shows the secretary path (`kind: message` / a receipt),
   a reply with the AI signature, a notification, and a row in the secretary archive with channel `email`.
3. Forged From: from a host that is not your MX path (for example `swaks` from another machine, or a mail with a hand-written `Authentication-Results`
   line), put an owner address in the From. Expected: item `reason` is an authentication failure (or `deferred` if the authserv is not pinned), the
   daily digest counts it, and NOTHING happens: no model call, no upload, no card, no reply. Check `/data/mail_profiles_audit.jsonl` has no `handled` row for it.
4. Go live. Owner, PDF invoice: a reply «Filed in Paperless: ...», a notification, the file in Paperless with the `mail-intake` tag. Forward it again: «already».
5. Owner, a broker order that names the account: a reply «I prepared this transaction...», a card on the phone; Wealthfolio is unchanged until
   «Approve». Forward the same order twice: the second is «duplicate». An order without the account name: one question, no card.
6. Owner, an EICAR test file: dropped, reported, nothing archived.

What must never happen: an archive, a card or a reply to an owner address without a positive aligned SPF/DKIM from your MX; a write to Wealthfolio
before «Approve»; an owner mail answered by the secretary.

## Rollback

Unset `MAIL_OWNER_ADDRESSES` (or set `MAIL_INTAKE_MODE=off`) and restart brain-assist: owner mail is then handled as any other mail. Pending cards
simply expire. `MAIL_INTAKE_STATE` can be deleted.
