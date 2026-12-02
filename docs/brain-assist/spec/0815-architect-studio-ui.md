## 815. ERI Architect zone in the Studio (web and desktop) (2026-12-02, branch `architect-ui`)

UI half of §814 (the server half is the `architect-engine` change; this one feature-detects it, so neither depends on
the other being merged first).

- Studio tab **Architect** (`js/chat/studio-architect.js`, registered through `studio-panels.js`): a chat zone with the
  Architect agent, the approval cards (same `/v1/app/approvals/{id}` endpoint and `approvals.js` helpers as the chat),
  a **Secret** button, the vault list (replace, delete) and the applied changes with **Undo the last change**.
- Inside an agent's edit screen (edit-screen section `architect`): «Modify with the Architect», the same zone aimed at
  that agent (the first message names it), plus **Restore the original** on installed catalogue/preset agents.
- Visibility: only when `GET /v1/builder/status` answers `available: true`. A 404 (app, non-owner, flag off) leaves the
  Studio exactly as before. The desktop app embeds this page, so it gets the same zone. Nothing for the phone apps.
- The Secret button posts to `POST /v1/builder/secrets` (masked input, never the chat socket) and inserts only
  `{{secret:name}}` in the composer. A key pasted anyway is moved to the vault by the server, which sends
  `user_text_redacted`; the bubble is replaced by the reference version.
- Pure logic in `js/chat/architect-model.js`, tested in `tests/architect.test.mjs`.
