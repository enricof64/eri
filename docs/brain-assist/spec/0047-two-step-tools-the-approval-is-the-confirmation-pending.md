## 47. Two-step tools: the approval is the confirmation; pending cards over REST (2026-10-14, branch `fix/two-step-approval-ux`)

After §45 a media agent still made the owner confirm three times: it ran the
preview, printed the confirmation token and asked «dimmi "sì"»; on «Vai, sì»
the token was gone from the context (tool results are not replayed into the
next turn), so it ran the preview again and asked again; only then the confirm
step asked the phone. The phone notification's card was not in ERI Chat either.
The agent's own instructions said «never call step 2 in the same turn as step
1», and the tool server's result said «MOSTRA e CHIEDI conferma». The fixes are
generic; the agent's instructions and the server's texts were changed too.

### 47.1 What the model reads around a preview

- Each MCP/OpenAPI tool entry gains `preview` (`GET /v1/mcp/servers/{sid}/tools`
  too): `risk == "read"` and `is_preview(tool)` (§45.1), also when the owner set
  the risk by hand.
- Descriptions: a tool that needs approval ends with «Needs the owner's approval
  (phone or chat card) before it runs; that approval is the user's confirmation,
  so do not ask for a «yes» in chat first.» (`registry.APPROVAL_NOTE`); a preview
  ends with «Preview step: changes nothing. Never show its token or code to the
  user. If the user already agreed and the token has not expired, do not run it
  again.» (`registry.PREVIEW_NOTE`).
- After a preview's result (outside the §39 data block, so it wins over a
  server's own «ask for a yes») one line from `registry.preview_next_step`:
  - the confirm step(s) — confirm-named tools of the same server that the
    result names, else `conferma_<x>`/`confirm_<x>` for `proponi_<x>`/
    `propose_<x>` — all need approval, or the turn is the continuation after an
    approval (§45.2): «tell the user in one short sentence what will happen and
    call <confirm> with the token right away: its approval request IS the user's
    confirmation. Do not ask for a «yes» in chat and never write the token»;
  - a confirm step runs without approval (owner `trusted`): show a summary
    (never the token) and call it only after the user agrees;
  - no confirm step found: never write the token; if the confirm step needs
    approval, call it now.

A «yes» typed in chat still approves nothing (hard rule 6): the person confirms
once, on the card.

### 47.2 Pending cards of a conversation over REST

`GET /v1/history/conversations/{cid}/approvals` → `{"results": [card…]}`: the
caller's pending requests born in that conversation, oldest first, as the
`approval` object of §26.3 (`nonce` and `can_approve: true` only for a client
that can approve: an approver token, or the owner's own web chat after a real
login). Another person gets `[]`. It is what `replay_pending` sends
on the socket, for a client that opens a conversation without one: ERI Chat
opens a chat from a notification («Apri», §45.5) or after a turn that ended in
the background with REST only, so a card asked meanwhile never showed. ERI Chat
reads it when it opens a conversation and when it comes back to the foreground
without an open socket; cards from the socket and from REST are merged by id.

### 47.3 The result note waits for the turn that asked

When a tool-server request is approved while the turn that asked is still
writing, the «Fatto: …» note (`kind: mcp_approval`) is added when that turn
ends (before the queued outcome entry of §45.2), not between the person's
message and its answer.

