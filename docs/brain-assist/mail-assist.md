# Mail writing help: `POST /v1/mail/assist/draft`

Text only. The route returns a draft for the owner to read and edit; it has no tool, sends nothing and stores nothing.

## Request

```json
{"account_id": "...", "message_id": "... (optional)", "mode": "reply|reply_all|new|rewrite|summarize",
 "instruction": "free text from the owner (optional)", "tone": "formal|neutral|friendly|short (optional)",
 "current_text": "text to rewrite or continue (optional)"}
```

`account_id` is the mailbox id from `GET /v1/mail/mailboxes`. Modes: `reply` and `reply_all` and `summarize` need `message_id`;
`rewrite` needs `current_text`; `new` needs `instruction` or `current_text`. A missing or invalid combination is 422 `mail.assist_input`.

## Answer

`200 {"text": "...", "subject": "Re: ..." (reply modes only), "language": "en"}`. The text has no signature (the app adds it), no subject
line and no quoted history. With an empty instruction a reply is a short neutral acknowledgement with a bracketed placeholder
(`[time]`) for anything undecided.

## Errors

Same body as the other `/v1/mail` routes (`{"error": {"code", "message"}}`). Person-only; another person's `account_id` or a
`message_id` that is not in that account is 404. `429 mail.rate` after the hourly limit. **`503 assist_unavailable`** when the feature is
switched off, the model route is down, or the route does not resolve to a local model (502 with the same code if the model answered nothing).

## Feature flag

`GET /v1/mail/features` carries `"mail_assist": true|false` (switch on AND a local model route). The app hides the buttons when false.

## Operator settings

| Env | Default | Meaning |
|---|---|---|
| `MAIL_ASSIST_ENABLED` | on | kill switch (`0/false/off` turns the route and the flag off) |
| `MAIL_ASSIST_RATE_PER_HOUR` | 30 | per person |
| `MAIL_AI_QUALITY_MODEL` | falls back to the fast model | model role used; must resolve to a LOCAL model |

## Safety and privacy

- Mail text (the message, the thread for a summary) and the owner's current text are wrapped as untrusted data blocks; only the owner's
  instruction line (clipped to 800 characters) is trusted. The model has no tools.
- Inputs are capped: message 6000 characters, current text 8000, thread about 2500 tokens (newest messages first); quoted history and HTML
  are reduced to cleaned text first.
- The mail content goes only to the local model. There is no cloud or bring-your-own-key path on this route, whatever the mailbox allows.
- The log line holds the mode and counts only, never mail or instruction text.
