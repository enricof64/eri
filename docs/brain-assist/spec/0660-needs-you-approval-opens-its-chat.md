## 660. «Serve a te»: an approval opens the chat that raised it (2026-11-26, branch `fix-needs-you-approval-open`)

Fixes a dead end of §421/§436: on a phone a «Serve a te» approval row did nothing but toast «Niente da aprire per questa voce».

### 660.1 Cause

- Server: every `approval` item carried `action {open, approvals, <approval id>}`. `DrawerRouting` sends `approvals` to the web, and the phone had no web address, so it ended in `Unavailable`. But a chat approval (`kind=mcp`, `conversation_id` set) is decided inline in its chat (`InlineApprovalCard`): the web page was never the right place.
- App: `webBase` was null because `sts.integrations` is only fetched by `StudioViewModel.loadTemplates`, i.e. when the Studio is opened. `WEB_PUBLIC_URL` is set on the server (`/v1/integrations` returns `web_base`): not a configuration defect, a load-order one.

### 660.2 Contract

- **Server.** An approval whose `conversation_id` names a conversation the caller can see (same visibility as the chat list; archived included, the approval still waits there; personal space only) gets `action {open, conversation, <conversation id>}`. The item `id` stays `ap:<approval id>`. Unknown, foreign, deleted or work-space conversations keep `approvals`: the card never points at a chat that is not the person's. Nothing is approved or listed differently: the same rows, the same `viewer_can_approve` filter.
- **App.** `conversation` already opens the chat. `approvals` with a web address opens the web; with none, `NeedsYouDestination.ApprovalElsewhere` toasts «Questa approvazione non è legata a una chat. Decidila dalla notifica o sul web.» (it/en). `ChatHome` now asks the studio for the integrations list as soon as the card has items (`StudioViewModel.loadIntegrations`, idempotent), so `webBase` is there without opening the Studio.

### 660.3 Tests and what is verified

`tests/test_needs_you.py`: conversation target for a visible conversation, `approvals` without one, unknown and another person's conversation never named, archived conversation still opened. `DrawerRoutingTest`: the new destination. Not verified: a real Android phone.
