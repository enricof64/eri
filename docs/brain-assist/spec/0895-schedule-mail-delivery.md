## 895. Mail delivery of a scheduled job: typed recipients, fixed template, PDF (2026-12-12, branch `auto-p6-mail`)

Phase 6 of `docs/design/2026-12-11-unified-schedules-v2.md` (decision D2), on top of the delivery list of §876.
Off unless `AUTOMATIONS_MAIL_ENABLED=1` **and** the assistant's own mailbox is configured (`MAIL_AUTOREPLY_ACCOUNT`):
otherwise `mail` stays refused (422 `schedule.delivery_mail`), the mail routes answer the same, a stored list is never
used and nothing in any response changes. With `AUTOMATIONS_DELIVERY_ENABLED` off the whole §876 surface is off too.

### 895.1 Who may be written to, and who decides

- **Recipients are typed by the person** and fixed on the job (`schedules.mail_to`, a JSON list, at most 5). A model, a
  prompt, a tool result or a document never reads or changes them: the runner re-reads the stored list at send time and
  re-validates every address (plain `local@domain` only: no display name, no list in one string, no control character,
  no `<>,;"` or space). A list that fails the check sends nothing.
- **A confirmation step, enforced by the server.** `POST /v1/schedules/mail-check {addresses}` returns the normalised
  list (lower-case, no duplicates, order kept), `external` (the addresses that are not one of the person's own mailboxes:
  the form shows the «external address» warning) and `confirm`, a token bound to that person and that exact list (HMAC with
  a per-process key: a restart asks for the confirmation again). Saving `mail_to` (create or patch) without the matching
  `mail_confirm` is a 422 `schedule.mail_confirm`. Editing the list therefore always asks again, and resets `mail_off`.
- `mail` in `delivery` needs a list (422 `schedule.mail_to`); a list without `mail` in `delivery` is refused; a patch that
  takes `mail` out of `delivery` clears the list. A work-space task never mails (422 `schedule.delivery_work`, as for WhatsApp).
- The API shows `mail_to` and `mail_off` back on the job (the person's own list) while `mail` is in its delivery.

### 895.2 What goes out

- **Sender**: the assistant's own mailbox only. `himalaya.send_raw(..., autoreply_job=True)` opens only for
  `himalaya.is_autoreply`; a person's mailbox still needs a `SendAuthority` that no job holds (a test pins this). The AST
  allow-list of `test_mail_card_matrix.py` gains `schedules/deliver_mail.py` for `send_raw` and nothing else. *Deviation
  from the design*: no new `schedule_delivery` authority class, because the existing guard already limits this path to the
  assistant's mailbox and a second proof type would add a second thing to audit.
- **One message per recipient**, so a refused address never blocks the others.
- **Template**: subject = the job name (one line, 120 characters); body = the run text (20 000 characters at most) plus a
  fixed footer «Sent by your scheduled job «name». Edit or stop it in Automazioni.». The model writes no header.
- **PDF**: `report.pdf`, the run text rendered by the artifact viewer's markdown renderer through the converter
  (`CONVERT_URL`, SPEC §81). *Deviation*: it is rendered directly, not stored as an artifact first. Without a converter
  (or if rendering fails) the mail goes with the body only and the run's outcome carries `mail_pdf: skipped`.
- **Limits**: `AUTOMATIONS_MAIL_PER_JOB_DAY` (3) and `AUTOMATIONS_MAIL_PER_PERSON_DAY` (10), counted per rolling 24 h in
  `schedule_mail_log` (no address, no body); at the cap the sink is `skipped`. One retry after `AUTOMATIONS_MAIL_RETRY_S`
  (20 s). The same notify policy as the notification applies (`never` sends nothing, `failure` only on failure; a failed
  run mails its error text, not a partial result).
- **A refused address** (SMTP 55x, user unknown, mailbox not found at send time) is not retried, is switched off on the
  job (`schedules.mail_off`) and the schedule's chat gets a notice. *Not done*: a bounce that arrives later as a mail.
- **Privacy**: the run's per-sink outcome has `mail` (`ok`/`error`/`skipped`) and possibly `mail_pdf`; logs carry
  channel and outcome only, never an address or a body.

### 895.3 Tests and what is verified

`brain-assist/tests/test_schedule_mail.py` (23 tests: normalisation and external flags, refusal of anything but a plain
address, the token of exactly that list and person, a list needs `mail` and the other way round, edit asks again and
clears, switch and mailbox off, work space, one message per recipient with the PDF and the flags of the assistant-mailbox
path, no converter, an injection fixture (model text cannot add a recipient or a header), re-check at send time, caps,
one retry, a refused address switched off and not tried again, notify `never`, flag off, and `send_raw` refusing a
person's mailbox). Verified by tests only: all of it. Needs a live check: a real send through the assistant mailbox to an
address the owner types, the PDF from the real converter, and the forms (none built: the field is API-only until phase 8).
