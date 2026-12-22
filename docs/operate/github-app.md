# The shared «ERI» GitHub App (maintainer runbook)

One public GitHub App lets every ERI instance offer **Connect GitHub**: the person clicks, types a one-time code on
github.com/login/device with their own account, chooses the repositories, done. It uses the **device flow**, so an
instance needs only the App's public **client id**: no client secret, no callback URL, no private key (SPEC §996).
Do this once, about 5 minutes.

## 1. Create the App (manifest)

1. The manifest flow posts the JSON to GitHub from a form. Save this page locally as `create-app.html` (it is not part of ERI), open it in a browser signed in as the account that
   will own the App:

   ```html
   <form action="https://github.com/settings/apps/new?state=eri" method="post">
     <input type="hidden" name="manifest" id="m"><button>Create the ERI App</button>
   </form>
   <script>fetch('github-app-manifest.json').then(r=>r.text()).then(t=>document.getElementById('m').value=t)</script>
   ```

   (Serve it next to `docs/operate/github-app-manifest.json`, e.g. `python3 -m http.server 3000` in `docs/operate/`
   and open `http://localhost:3000/create-app.html`.)
2. GitHub shows the App with the name «ERI», homepage = the public repository, no webhook. Click **Create**.
3. GitHub redirects to `http://localhost:3000/?code=…`. Copy the `code` value.
4. Exchange it within one hour: `curl -s -X POST https://api.github.com/app-manifests/<code>/conversions`.
   From the answer keep **only** `slug` and `client_id` (both public). The answer also contains a `pem`, a
   `webhook_secret` and a `client_secret`: **a device-only App needs none of them. Do not store or commit them**
   (you can delete the client secret and private key later in the App settings).

## 2. Two settings the manifest cannot set

GitHub App settings → https://github.com/settings/apps/<slug> :

- tick **Enable Device Flow** (without it ERI says «the GitHub App has the device flow turned off»);
- under «Optional features» / user-to-server tokens, keep **Expire user authorization tokens** on (ERI also asks
  `scope=offline_access`, so it gets a refresh token either way).

## 3. Ship the client id

Put the two public values in the repository constants `DEFAULT_CLIENT_ID` and `DEFAULT_SLUG` of
`brain-assist/assist/code/github_users.py`; every instance then offers the button with no configuration. Any
operator can override them with `GITHUB_APP_CLIENT_ID` / `GITHUB_APP_SLUG` (their own App), and an instance with
neither set (the constants are empty until you do this) keeps the token path.

## Permissions (and why)

| Permission | Level | Used for |
|---|---|---|
| Metadata | read | always required |
| Contents | read & write | clone, push the session branch |
| Pull requests | read & write | open the draft PR, read its state |
| Actions | read | show workflow runs of a repository |
| Issues | read | ERI Chat reads issues and PRs |

No webhook, no events, no Administration, no Checks, no Issues write. People choose repositories on the App's
installation page (`https://github.com/apps/<slug>/installations/new`); ERI lists what is visible.

## Limits worth knowing

- **Revocation**: without a client secret ERI cannot revoke the grant on GitHub. «Disconnect» deletes the tokens
  locally and points people to https://github.com/settings/apps/authorizations; the 8-hour access token expires on its own.
- A device code lives 15 minutes; people can start five flows per ten minutes.
- Instances with their own full App (SPEC §89: id, key, secret, callback) keep working and still revoke remotely.
