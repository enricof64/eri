[Index](README.md)

# ERI Mail, the new web client

The new web client for [ERI Mail](mail-client.md): a unified inbox across accounts, a reading pane, one search over all mail, settings, and a command palette.
It is plain HTML, CSS and ES modules (`eri-brain-dashboard/mail.html`, `js/mail-app/`, `css/mail-app.css`), served by the dashboard's nginx, with no build step.
It talks to the same `/assist/v1/mail/…` contract as the classic «Posta» section, as the signed-in person, and adds nothing to the dashboard's allowlist.

> **Status: draft, stacked PRs.** Compose, the AI panel, the agent-mailbox pages, snooze, labels, signatures and vacation reply are placeholders («coming soon») until the
> server has them. The classic Posta stays reachable as **Classic Posta** (the last entry of the sidebar) until the new client covers everything the classic one does.

## Two ways to open it

1. **Inside the Brain.** The «Posta» section of the dashboard is this client in *embedded* mode: the Brain's sidebar replaces its own, the route is kept in memory (the URL hash
   belongs to the Brain), and the list, reading pane, search and settings are the same components.
2. **On its own site.** `mail.html` full screen, with its own sidebar. Give it a host name of its own on your private network, for example `email.example.org` (never a
   public one: it is your mail).

## A dedicated host (Tailscale-only)

The client has no login of its own: it uses the dashboard's session. So the host must reach the dashboard through the **authenticated** path (the one behind your
identity proxy), never through the LAN port that acts as the primary person without identity (`docs/dev/dashboard.md`). Restrict the host to your tailnet at the edge.

Caddy, on a machine that is on your tailnet and listens only on its Tailscale address:

```caddyfile
email.example.org {
    bind <the machine's tailscale address>

    # the site opens the mail page; everything else is the dashboard as usual
    @root path /
    rewrite @root /mail.html

    reverse_proxy <your authenticated dashboard upstream>   # the port behind the identity proxy
}
```

nginx, the same idea:

```nginx
server {
    listen <the machine's tailscale address>:443 ssl;
    server_name email.example.org;
    # ssl_certificate / ssl_certificate_key: your tailnet certificate

    location = / { return 302 /mail.html; }
    location / {
        proxy_pass <your authenticated dashboard upstream>;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Checks: from outside the tailnet the host does not resolve or does not answer; from inside, `/mail` redirects to `/mail.html` and the page loads; the response keeps the
dashboard's headers (CSP `script-src 'self'`, `frame-ancestors 'none'`, `Referrer-Policy: no-referrer`). The real host name is your own domain: keep it in your host
configuration, not in the repository.

## What it keeps, and where

- **In the URL:** a destination and two opaque ids (`#/inbox/<mailbox>/<thread>`). Never a search text, a sender or a subject.
- **In this browser:** look and behaviour words only (density, reading-pane position, shortcuts on or off, theme; «hide» for the tab only). No address, no search, no saved
  search, no message text, no list of senders for which images are allowed.
- **Formatted original:** a frame with `sandbox=""` loaded by `src` from the server's sanitised document (never `srcdoc`); no script, no network, no remote image.
  Remote content stays blocked until the image proxy exists (the buttons say so).
- **Links:** shown with their real host; a popover warns about another site, a site not seen this session and look-alike names, and removes tracking parameters.
- **Shortcuts:** single-key shortcuts can be turned off (sheet `?` or Settings, Appearance); `Ctrl/Cmd K` (palette) and `Esc` always work; nothing fires while typing in a field.

## The health banner

Each mailbox that keeps a copy (index or full) reports `status.health = { level, code }`, derived from the store's own state. A mailbox that is not healthy gets one line under the account chips of the list and inside its card in Settings, Accounts: the saved access was refused or the sign-in failed (with a link to Accounts), no successful sync for six hours or more, messages that could not be read yet, or a failed last sync. Only stable codes cross the wire and the words live in the catalogs (en, it). The line goes away by itself at the first good sync; nothing is stored in the browser, and with «hide» on the mailbox name is masked. Agent mailboxes are not shown there.

## Trying it without a mailbox

Open `mail.html?mail-demo=1` **on localhost**: the page serves invented messages from `js/mail-app/fixtures.js`. The flag does nothing on any other host.
`scripts/mail-ui-smoke.py` (the `docker run` line is in its header) drives it in headless Chromium at 1440 and 390 px, dark and light, including the embedded mode.

## Rollback

The classic page is untouched. To go back to it inside the Brain, remove the `mail-app` branch of `eri-brain-dashboard/js/tabs/posta.js` (`init`): the `catch` already falls
back to the classic page if the new client cannot start. `mail.html` is a separate page: remove its `COPY` line from the dashboard `Dockerfile` to stop serving it.

## Two more search operators

`has:invite` finds calendar invitations (a message with an `.ics` part, recognised by its name in the mailbox's own index; against a Gmail mailbox the same words go out as `filename:ics`). `in:all` (or `in:anywhere`) searches every folder, spam and trash included, instead of the folder you are looking at; a later `in:` or `label:` in the same search wins over it. Both can be negated in the box (`-has:invite`) like the other operators. Saved searches are not stored yet: the page shows them only when the server says it can keep them.
