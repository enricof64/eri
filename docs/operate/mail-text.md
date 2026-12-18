[Index](README.md)

# Readable mail text

When ERI reads a mail (`mail_read`, `mail_show`, triage, intake, autoreply) the body is cleaned first: link-protection wrappers (mailinblack, Outlook SafeLinks, Proofpoint URL Defense, Google redirects, Barracuda) are replaced by the real destination, tracking parameters, pixels and `[image: ...]` / `[cid:...]` placeholders are dropped, and no URL longer than 120 characters is printed (`text (domain/…)` or `[link: domain]`). PDFs and summaries built from a mail are therefore readable, and the model spends no tokens on blobs.

| Setting | Effect |
|---|---|
| `MAIL_TEXT_CLEAN` (default on) | `off`, `0`, `false`, `no` or `raw` restores the previous conversion for every path. Set it in `brain-assist.env`, restart brain-assist. |
| `mail_read(raw=true)` / `mail_show(raw=true)` | One message as sent, for verbatim evidence. Ask ERI: «read it raw». |
| `MAIL_READ_PAGE_CHARS` (default 8000, 1000-30000) | Characters of body per `mail_read` page. A longer mail ends with `[continues: call mail_read again with offset=N]` and the assistant reads on. Also a Settings field (Mail, reading messages): the variable wins and locks it. |

Check: ask ERI to read a newsletter or a protected mail; the text should show short links or `[link: domain]`, no `key=...` blobs. If a link looks wrong, read the message raw and compare. A mailing-list footer is removed only when it holds an unsubscribe phrase and a link; it becomes `[mailing-list footer removed]`. Contract: [SPEC §940](../brain-assist/spec/0940-mail-text-cleaner.md).
