[Index](README.md)

# ERI Mail: the remote-image proxy, a design for security review

Status: **design only, not built.** M9 slice S7 asked for a security review of the fetcher before any code. This page is that review's
input: what is proposed, what each part defends against, and the questions that need an owner's answer. The slice plan is
[`eri-mail-m9-plan.md`](eri-mail-m9-plan.md) (item 8).

## Today

The sanitiser (`brain-assist/assist/mailclient/sanitize.py`) removes every remote `src`, shows `[image not loaded]` and counts them
(`remote_blocked`). The reading pane has a banner with «load once» and «always for this sender» that is disabled
(`capabilities.remoteProxy: false`). The formatted view is a sandboxed frame under a CSP of `img-src data:`. Nothing remote ever loads:
no tracking pixel, no IP leak, no confirmation that a message was opened.

## What the proxy would give, and what it must not take away

The person can choose to see the pictures of ONE message (or of one sender) without their own browser ever touching the sender's
server: ERI fetches, the sender sees ERI's address (never the person's, never a cookie, never a referrer), and ERI hands back only the
picture. A newsletter looks as designed; a tracking pixel still counts one fetch for that person, which is the price of the choice
and is said in the banner. The default stays «nothing loads».

## Proposed shape

1. **Which images.** The proxy never takes a URL from the browser. The formatted-view route, when the person asked for images for this
   message, re-reads the message's own HTML on the server and rewrites the Nth `<img src="https://...">` to a reference `i=N`. The image
   route re-derives the Nth URL from the same message. A request cannot name a host.
2. **Who may ask.** A sandboxed frame without `allow-same-origin` does not reliably send the session cookie for sub-resources, so the
   reference carries a short-lived signed token (HMAC over person, mailbox, message, index and an expiry of a few minutes, key from
   the existing mail store key). The image route checks the token and nothing else; it serves no other route, lists nothing and takes no
   parameter that selects a host. **Open question A** below.
3. **The fetch** (`netguard.vet(url, allowlist=False)`): `https` only; every resolved address must be public (no RFC 1918, loopback,
   link-local, CGNAT, ULA, metadata addresses, NAT64 or IPv4-embedded forms), the connection goes to the vetted address with the name
   as `Host` and SNI (no DNS rebinding); redirects are followed at most 3 hops and EVERY hop is vetted again; no cookies, no
   `Referer`, a fixed generic `User-Agent`, `Accept: image/*`, no `Authorization`, no proxy settings from the environment.
4. **What may come back.** A raster `Content-Type` from a closed list (`image/png`, `image/jpeg`, `image/gif`, `image/webp`; never SVG, which
   can carry script and external references), checked against the first bytes (magic numbers), a size cap (for example 5 MB, read as a
   stream and cut), a total timeout (for example 10 s), at most a handful of fetches in parallel per message. Anything else is a 404 and
   the pane shows the same `[image not loaded]` marker.
5. **What is sent on.** The bytes, with the vetted `Content-Type`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, max-age=300`
   at most (or `no-store`, see **question C**), `Content-Security-Policy: default-src 'none'; sandbox` and no header copied from the
   sender's response. Nothing is stored on disk by ERI.
6. **The CSP of the formatted view** changes from `img-src data:` to `img-src data: <the proxy's origin>` and only for a view the person
   asked images for; every other view keeps `data:` only.
7. **Rate and audit.** Person-scoped rate limit on the image route (a message of 100 pixels is not a way to scan a network), one counter
   per message (how many images were fetched), no URL in any log line (a path or query can be a token).
8. **Off by default**: `MAIL_REMOTE_IMAGES_ENABLED`. The banner buttons stay disabled while it is off.

## Threats and how this answers them

| Threat | Answer |
|---|---|
| SSRF to the LAN, the host or a cloud metadata address | public-address check on every hop, vetted address pinned, `https` only, no allow-list for this feature |
| DNS rebinding between check and connect | connect to the vetted IP, name only as `Host`/SNI |
| A redirect to an internal address | every hop re-vetted, at most 3 |
| The proxy as an open relay (any URL) | the URL is derived on the server from the message; no host parameter exists |
| Reading another person's mail through the token | token bound to person, mailbox, message and index, expires in minutes, checked with a constant-time compare |
| Tracking the person | the sender sees ERI's address only; no cookie, no referrer; the open itself is still observable, and the banner says so |
| Script or active content in the «image» | raster allow-list plus magic-number check, never SVG, `nosniff`, a restrictive CSP on the response |
| Decompression bomb or huge download | byte cap while streaming, timeout, cap on parallel fetches, ERI never decodes the picture |
| Log or error leaking the URL | none is logged; errors say `image not loaded` |
| A pixel used to probe the LAN by timing | only public addresses are fetched; failures all look the same to the page |

## Open questions for the review

- **A. Token or cookie.** Is a signed, short-lived token in the image URL acceptable, given that the route is then reachable without the
  session? The alternative is to fetch the images in the parent page with the session and hand them to the frame as `data:` URIs
  (no new route, no token, one more step in the page, a cap on total bytes). That is simpler to defend and slightly heavier on the
  browser; it is a reasonable first version.
- **B. Per message or per sender.** The banner offers both. «Always for this sender» is a stored preference per person and sender
  address; is it acceptable for a sender whose mail passed SPF/DKIM only, or for any?
- **C. Caching.** `no-store` is the safest and re-fetches on every open (each open pings the sender again); a few minutes of private
  caching hides repeat opens from the sender. Which does the owner prefer?
- **D. HTTP images.** Many senders still use `http://`. Proposal: refuse (shown as not loaded). Upgrading to `https` silently would be a
  guess about someone else's server.
- **E. Where it runs.** In brain-assist (it already holds `netguard`), or in a separate container with no route to the LAN at all (a
  stronger boundary for the one feature that makes server-side requests on behalf of a stranger's mail).

## Tests that the slice must ship

Scripted fake origins on loopback with the guard's resolver replaced: every refusal above (private address on the first hop and on a
redirect hop, SVG body, a PNG header with an HTML body, a body over the cap, a slow body, a fifth redirect), the token (wrong person,
wrong message, wrong index, expired, tampered), the rewrite (only images of the message's own HTML get a reference, a `cid:` image stays a
`data:` URI), the CSP of both views, and that with the flag off nothing about the view changes byte for byte.
