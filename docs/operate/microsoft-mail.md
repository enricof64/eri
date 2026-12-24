[Index](README.md)

# Outlook.com and Microsoft 365 in ERI Mail

ERI Mail can read (and, when you allow it, send from) an Outlook.com or Microsoft 365 mailbox. Microsoft no longer accepts a
password or an app password for IMAP/SMTP on these accounts, so the only way in is OAuth 2.0 with the Microsoft identity
platform. This page is the operator's reference; the roadmap slice is M7 in
[`docs/design/2026-12-eri-mail-roadmap.md`](../design/2026-12-eri-mail-roadmap.md).

**Off by default.** Nothing here does anything until `MICROSOFT_MAIL_ENABLED=1` and you have registered your own app in
Microsoft Entra (Azure). There is no client id, secret or token in the repository.

## What the server side does (eri-brain-api)

| Piece | What it is |
|---|---|
| Two sign-in ways | **Browser** (authorization code + PKCE, redirect URI = `WEB_PUBLIC_URL` + `/`), and **device code** (the person types a short code at a Microsoft page, on any device; needs only the client id). |
| Scopes, per feature | `mail_imap` = `https://outlook.office.com/IMAP.AccessAsUser.All`; `mail_send` = `https://outlook.office.com/SMTP.Send` (asked later, on its own, on an account that already reads mail). Always `offline_access openid email profile`. `User.Read` is **not** asked: it belongs to Graph, a second resource, one access token holds one resource, and the account identity comes from the ID token. |
| Sealed tokens | The refresh token and the address are sealed in `brain_microsoft_accounts` (AES-256-GCM with the connector key, bound to the person and the row). A key is required: without one nobody can link an account. |
| Access tokens | Minted per call by `POST /v1/internal/microsoft/mail/<user>/<account>/token` (`{"use":"imap"}` or `{"use":"send"}`), narrowed to that one permission, in memory only, never logged. A refresh that returns a new refresh token replaces the stored one (it slides Microsoft's 90 days of inactivity). |
| Disconnect | Deletes the sealed tokens and the cached access token. **Microsoft has no revoke call for a user's refresh token**, so ERI cannot end the grant at Microsoft; the answer carries the page where the person removes ERI's access themselves (`account.live.com/consent/Manage` for Outlook.com, `myapps.microsoft.com` for work accounts). |
| Work tenants | An administrator's consent may be needed. The errors are mapped to a sentence in words (`microsoft.admin_consent_required`, `microsoft.blocked_by_policy`, `microsoft.mfa_required`, `microsoft.app_not_in_tenant`...), never a raw `AADSTS` number. |

## Configuration

| Variable | Meaning |
|---|---|
| `MICROSOFT_MAIL_ENABLED` | `1` switches the feature on. |
| `MICROSOFT_MAIL_OAUTH_CLIENT_ID` | Application (client) id of your Azure app registration. |
| `MICROSOFT_MAIL_OAUTH_CLIENT_SECRET_FILE` | Path of a file holding the client secret. Needed only for the browser sign-in; the device code sign-in works without it. |
| `MICROSOFT_MAIL_OAUTH_TENANT` | `common` (default), `consumers`, `organizations` or a tenant id/domain. |

The full list with defaults is in [`env/brain-api-and-core.md`](env/brain-api-and-core.md).
