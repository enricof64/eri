# The shared «ERI» GitHub App (maintainer runbook)

One public GitHub App lets every ERI instance offer **Connect GitHub**: the person clicks, types a one-time code on
github.com/login/device with their own account, chooses the repositories, done. It uses the **device flow**, so an
instance needs only the App's public **client id**: no client secret, no callback URL, no private key (SPEC §996).
Do this once.

## 1. Create the App

### Fast way: the manifest

The manifest is `docs/operate/github-app-manifest.json` (name «ERI», homepage = the public repository, no webhook,
no events, the permissions in the table below). GitHub takes it from a form POST. Save this as a local file
`create-app.html` (not part of ERI) next to the JSON, serve it (`cd docs/operate && python3 -m http.server 3000`)
and open `http://localhost:3000/create-app.html` signed in as the account that will own the App (for an organization
use `https://github.com/organizations/<org>/settings/apps/new`):

```html
<form id="f" action="https://github.com/settings/apps/new?state=eri" method="post">
  <input type="hidden" name="manifest" id="m"><button>Create the ERI App</button>
</form>
<script>fetch('github-app-manifest.json').then(r => r.text()).then(t => { document.getElementById('m').value = t; })</script>
```

GitHub shows the registration; click **Create**. It redirects to the manifest's `redirect_url`
(`http://localhost:3000/`, which only needs to show a page) with `?code=…`. Exchange the code within one hour:
`curl -s -X POST https://api.github.com/app-manifests/<code>/conversions`. From the answer you need only `slug` and
`client_id` (if `client_id` is missing from it, read it on the App's page, «About» → **Client ID**; it is public).
The answer also holds a `pem` (private key), a `webhook_secret` and a `client_secret`: **a device-only App needs
none of them; do not store or commit them** (afterwards delete the client secret and private key in the App's
settings, «Client secrets» and «Private keys»).

If the name «ERI» is taken (App names are global on GitHub) edit `name` in the JSON (e.g. «ERI Connect»); the
slug follows the name.

> Not verified when this was written: whether GitHub accepts an `http://localhost` `redirect_url` and a manifest
> without `hook_attributes`. If the registration is refused, use the manual way.

### Manual way (same fields)

github.com → Settings → Developer settings → GitHub Apps → **New GitHub App**:
name «ERI»; Homepage URL `https://github.com/enricof64/eri`; **Webhook: untick Active**; **Callback URL**: leave
empty; permissions as in the table below (Repository permissions); «Where can this GitHub App be installed?» →
**Any account**; Create. The App page then shows the **Client ID**; the slug is the last part of its public URL.

## 2. Settings the manifest cannot set

Settings → Developer settings → GitHub Apps → **Edit** next to «ERI»:

- General → «Identifying and authorizing users» → tick **Enable Device Flow** (without it ERI says «the GitHub
  App has the device flow turned off»).
- Keep «Expire user authorization tokens» on (new Apps have it on; GitHub documents the opt-out under «Optional
  features»). ERI also sends `scope=offline_access` when it starts the flow, which asks for a refresh token either
  way.

## 3. Ship the client id

Put the two public values in the repository constants `DEFAULT_CLIENT_ID` and `DEFAULT_SLUG` of
`brain-assist/assist/code/github_users.py` (they are empty on purpose until you do this); every instance then offers
the button with no configuration. An operator can override them with `GITHUB_APP_CLIENT_ID` / `GITHUB_APP_SLUG`
(their own App); an instance with neither keeps the token path.

## Permissions (and why)

| Permission | Level | Used for |
|---|---|---|
| Metadata | read | always required |
| Contents | read & write | clone, push the session branch |
| Pull requests | read & write | open the draft PR, read its state |
| Actions | read | show the workflow runs of a repository |
| Issues | read & write | ERI Chat reads issues and PRs; a work space's tracker sync writes comments and labels |

No webhook, no events, no Administration, no Checks. People choose repositories on the App's installation page
(`https://github.com/apps/<slug>/installations/new`); ERI lists what is visible.

## Limits worth knowing

- **Revocation**: without a client secret ERI cannot revoke the grant on GitHub. «Disconnect» deletes the tokens
  locally and points people to https://github.com/settings/apps/authorizations; the 8-hour access token expires on
  its own.
- A device code lives 15 minutes; a person can start five flows per ten minutes.
- Work spaces cannot link an *installation* on a device-only instance (that needs the App's private key); personal
  connections work, and an instance that has its own full App (SPEC §89) keeps all of it.
- The dashboard fetches the person's avatar once from `*.githubusercontent.com` (the only extra egress).
