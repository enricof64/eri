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

## What a person sees (ERI Mail, Settings > Accounts)

When `MICROSOFT_MAIL_ENABLED=1` and a client id is set, the Accounts page of the ERI Mail web client offers **Connect Outlook.com or
Microsoft 365**. The person gets a short code and a link to Microsoft's own page; they open it on any device, type the code and
approve. ERI polls until Microsoft says it is done, then the mailbox appears in the list and reading starts (IMAP, XOAUTH2, read
only until you also switch sending on, see below). A work or school account whose
administrator has not approved the app gets the **administrator-approval message in words**, in English or Italian, and nothing is
connected.

IMAP is pinned to `outlook.office365.com:993` and SMTP to `smtp.office365.com:587` in code: a bearer token is never sent to a host
read from a setting or a row.

## Sending from a Microsoft mailbox

Sending is its own switch, several keys all have to be on, and any one of them off leaves the mailbox read only:

1. Microsoft granted `SMTP.Send` for the account (the permission is asked later, on its own, from an account that already reads mail).
2. The operator released writes from ERI Mail (`MAIL_CLIENT_WRITES`) and set `ERI_MAIL_SEND=live`. Unset is **not** enough for a
   Microsoft mailbox, as for a Gmail one: it needs an explicit `live`.
3. The person switched sending on for that mailbox in ERI Mail settings.

The sender connects to `smtp.office365.com:587` only (pinned in code), upgrades with STARTTLS, signs in with XOAUTH2 and a token
that holds the send permission alone, and does nothing without the person's own send click on the card. A send whose answer is
lost is treated as possibly sent and is never repeated by itself. If the tenant has SMTP AUTH switched off, the person is told in
words to ask the administrator (Exchange Online: `Set-CASMailbox -SmtpClientAuthenticationDisabled $false`). Saving to Drafts on a
Microsoft mailbox is not available yet; whether Exchange files a copy of a message sent this way in Sent Items is not verified here.

## Entra (Azure) app registration checklist

Do this once, as the operator, in the Microsoft Entra admin centre (Identity > Applications > App registrations > New registration).

1. **Name**: anything (people see it on Microsoft's consent page). **Supported account types**: *Accounts in any organizational
   directory and personal Microsoft accounts* (multi-tenant + personal). Single-tenant works for one company only.
2. **Authentication > Advanced settings > Allow public client flows: Yes.** The device code sign-in needs it (without it
   the person sees «the operator must switch on Allow public client flows»).
3. **Authentication > Add a platform > Web**, redirect URI = your `WEB_PUBLIC_URL` plus a trailing `/` (the exact value is shown to
   administrators by `GET /v1/microsoft/setup`). Only needed for the browser sign-in; skip it if you use the code sign-in alone.
4. **API permissions > Add a permission > APIs my organization uses > Office 365 Exchange Online > Delegated permissions**:
   `IMAP.AccessAsUser.All` and `SMTP.Send` (the second one is only asked for later, and only on an account that already reads mail).
   Under Microsoft Graph add the delegated `offline_access`, `openid`, `email` and `profile`. Do **not** add `User.Read`.
   Optionally press **Grant admin consent** for your own tenant so your own users are not asked.
5. **Certificates & secrets > New client secret** (browser sign-in only). Put the value in a file, give the file to the container
   and set `MICROSOFT_MAIL_OAUTH_CLIENT_SECRET_FILE`. Note the expiry: an expired secret shows «the operator must renew it».
6. Copy the **Application (client) ID** into `MICROSOFT_MAIL_OAUTH_CLIENT_ID`.
7. **Tenant**: leave `MICROSOFT_MAIL_OAUTH_TENANT` as `common` for the browser sign-in. The device code sign-in asks for a specific
   directory: set `consumers` for personal Outlook.com accounts, or the tenant id (or domain) for one company.
8. Set `MICROSOFT_MAIL_ENABLED=1` and restart `eri-brain-api` and `brain-assist`.

Things Microsoft decides, not ERI:

- **A work tenant may refuse** until its administrator approves the app (admin consent) or allows it under conditional access. The
  person is told in words; nothing is stored.
- **IMAP must be on for the mailbox**, and for sending **SMTP AUTH must be allowed** for it (Exchange Online:
  `Set-CASMailbox -SmtpClientAuthenticationDisabled $false`). Many tenants switch both off by default.
- **Disconnecting** deletes ERI's sealed tokens; Microsoft offers no way for an app to revoke a person's grant, so the answer
  links the page where the person removes it (`account.live.com/consent/Manage` or `myapps.microsoft.com`).

## Checking it with no Microsoft account

The conformance test (`brain-assist/tests/test_mail_microsoft_imap.py`) runs the whole read path against a fake IMAP server that only
accepts `AUTHENTICATE XOAUTH2` with one token, and a fake Brain API standing in for the identity platform: token per use, refusal
and retry with a fresh token, needs-reauth, and no password login ever. Nothing in it talks to Microsoft. A real Outlook.com account
and a test work tenant are the owner's step: connect, wait for the first sync, and report what the Accounts page shows.
