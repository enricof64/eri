## 321. Configure as: the administrator's recorded session on a profile; the LAN port has nobody behind it (2026-11-18, branch `feat/admin-enter-as-server`)

Evolves the old «Gestisci utenti» panel (an administrator acting on a person's modules through `self_or_admin`,
audited per call) into an explicit, time-limited, recorded session. Companion to SPEC 320 (UI never opens
another person's profile on its own). The dashboard side (banner, button) is the next PR.

### 321.1 Contract

- `POST /v1/impersonation/start {user_id, confirm?}`: only a signed-in (OIDC) administrator; the target must be
  another active human (never an agent or a shared scope); another administrator needs `confirm` (409
  `impersonation.confirm_admin` first). One session per administrator (a new one closes the old). Sets the
  HttpOnly, Secure, SameSite=Strict cookie `eri_imp` (the token is never in the body; only its hash is stored in
  `brain_impersonation`). `GET /v1/impersonation/status`, `POST /v1/impersonation/end` (clears the cookie).
- nginx maps the cookie to `X-Brain-Impersonation` only on the authenticated port (client values are always
  overwritten). The resolver honours it only together with the administrator's own OIDC identity and the same
  administrator who started it: a stolen token alone does nothing; forged, ended, expired: 403
  `impersonation.expired`.
- The session lasts 60 min idle (sliding, refreshed at most every 30 s) with a 4 h hard cap. Expiry is enforced
  lazily, and the `impersonation.end` row (reason `idle`/`hard_cap`) is written the first time it is seen.
- The impersonated Actor is the person (`user_id`), NEVER an administrator and without the admin/service scope;
  `impersonator` and `imp_session` are carried on it. Cross-person data stays isolated; admin routes are closed.
- Audit (`brain_admin_audit`, actor = the administrator): `impersonation.start`, `impersonation.end`,
  `impersonation.action` (every mutation: method and path, never a body), `impersonation.denied`, plus the usual
  `view`/`service.update` rows (once per 10 min for reads). The person sees them in her own log
  (`GET /v1/users/<her>/audit`). Nothing is audited just by opening Settings.
- HARD LIMITS while acting as her, enforced by path and method for every route and service (default-deny for
  mutations), refused with 403 and an `X-Error-Code`; the message tells the administrator to sit with her and do it
  in her own session: no mailbox connect/edit/test (SPEC 311), no OAuth connection (Google, GitHub...), no token,
  secret, export, passkey, device, app-pairing or MCP-token access (not even reading), no sending, no approving, no
  deleting, no editing of her memories/journal/chat (read-only); allowed writes: connectors other than
  mail/OAuth (PUT/PATCH, never DELETE) and tasks. No nested session. No «help mode» in this version.
- While a session is active nginx closes the proxies that would act as the administrator (agentmemory, voice) and
  every request to the assistant (it would answer as the administrator): the chat shows a notice instead.
- LAN port 8769 (no identity, nginx injects the admin and the service credential): it sends `X-Brain-Origin: lan`;
  mem0-api and eri-rag-api then resolve the primary person, NOT an administrator, with that person's own scopes
  (self + shared + grants). Before, `user_id=<anyone>` on that port returned that person's data and every admin route
  worked. Narrowing only: the marker cannot raise privileges. `BRAIN_LAN_NARROW=0` (mem0-api, eri-rag-api) restores the old behaviour. What changes for the owner on the LAN port:
  user/registry/audit administration and other people's data need the authenticated (OIDC) address.
- The `user_id` query/path parameters stay as they were for the apps (they authenticate with their own token).

### 321.2 Tests and what is verified

`mem0-api/tests/test_impersonation.py` (authz matrix, forged/expired/replayed/foreign tokens, idle and hard cap,
replaced and nested sessions, cross-person isolation, audit rows, every hard limit, LAN), nginx config test,
`nginx -t` on the rendered template. Not verified: the real browser cookie behind oauth2-proxy, the RAG verifier
against a real database.
