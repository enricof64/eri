## 1003. Public web search after a private read (2026-12-27)

Owner feedback: after a turn read documents, mail or memories, `web_search` is refused for the rest of the turn and the
person has to send another message. The refusal is an anti-exfiltration guard (the query string leaves the server) and
stays; this adds a narrow, gated path.

**Tool** `public_web_search(query, language?, confirm_id?)`, behind `PUBLIC_SEARCH_SUBAGENT` (default off: the tool is not
offered, the refusal text is unchanged).

**Clean room.** No sub-model is needed for a search, so none runs: the handler gets one string and calls
`websearch.search` with `personal=False` (shared cache, user-agnostic keys). It reads no tool result, memory, document or
history. The rows come back inside `wrap_untrusted`. It never sets or clears `ctx.private_read`, so `web_search`,
`read_url` and the browser stay refused in that turn.

**Gate** (`assist/public_search.py`, deterministic). The query is normalised (NFKC, format characters dropped, digits of
any script as 0-9). Rejected, never offered for approval: `@` or a spelled-out address, phone/card/account-like digit
groups (8+ digits) or runs of 7+, anything `agents.notes.redact` knows, blobs, links with parameters or credentials,
over 160 characters or 14 words. Because the model chooses letter case, the words that the turn's private-read tools returned (`ToolContext.private_words`, collected in `_exec_tool`) are checked too: a query word that is there and that the person did not write needs approval whatever its case. Allowed at once: every capitalised word, domain label and number (years and numbers of
up to three digits excepted) also occurs in the owner's own user messages (`owner_texts`: user role only; bracketed system
notes and reply quotes skipped). Otherwise `needs_approval`: nothing sent, the answer carries the exact text and a
`confirm_id`, and `ctx.confirm` makes the existing Yes/No card appear. The approval is the `mail_send` pattern: a later turn,
same user/token/session, `mail_rules.is_confirmation(user_text)`, single use, 10 minutes, and exactly the stored text is
sent (the hard rejects run again).

**Limits and audit.** `PUBLIC_SEARCH_PER_TURN` (3), `PUBLIC_SEARCH_PER_DAY` (30). One `PUBLIC_SEARCH` log line per decision
with a hash, a length, the decision and a reason code; the tool log keeps only the length.

**Not covered.** A word from a block that reached the model without a tool call (prefetched memories, agent knowledge) is only checked by the capitalised-word rule; only snippets return, because `read_url` stays refused (a gated fetch of the returned URLs is a follow-up). Android/KMP one-tap approval: the existing
confirmation card is used; a dedicated "Search: <text>" button is a follow-up.
