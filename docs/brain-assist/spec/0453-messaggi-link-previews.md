## 453. ERI Messaggi: link previews through our own homeserver (2026-11-24, branch `feat/messaggi-link-preview`)

### Problem

A message with a link showed only the bare URL. Every chat app shows a card with the page's title, description and picture.

### Decision

- Under a text message that contains an `http(s)` link (the first one) the bubble shows a card: picture, site, title, up to three lines of description. A tap opens the link in the browser (that is the person's own action). Nothing is drawn while it loads, when the page has nothing to show, or when the server has previews off.
- **The app never contacts the linked site.** It asks the homeserver: `GET /_matrix/client/v1/media/preview_url?url=` (authenticated media, Matrix v1.11), falling back to the older `/_matrix/media/v3/preview_url` if the first route is 404. The server fetches the page, stores the picture in its own media repository and answers with Open Graph fields; the app downloads that picture as an ordinary `mxc://` thumbnail through the same authenticated route it already uses for photos. Only an `og:image` that is an `mxc://` is used, never a remote URL.
- **Privacy rules:**
  - The server learns the URL, so previews are **never requested for an end-to-end encrypted chat** (`ChatRoom.encrypted`, set by an `m.room.encryption` state event and persisted with the room), nor for a **phone-only SMS chat** (`local-sms:`, whose text never leaves the device), nor for a message read from the phone's SMS provider.
  - Settings has a switch «Link previews», **on by default**; off sends nothing. Today both bridges run unencrypted, so `encrypted` is false everywhere; the rule is in place for the day that changes.
- **Cache:** an in-memory LRU of 200 plus a small JSON file in the app's cache directory, so a link is asked about once. «No preview» is remembered 6 hours, a failure 2 minutes, and a 404 (server with previews off) puts the feature to sleep for 30 minutes so the server is not hammered. At most two requests run at the same time.

### What the server needs (NOT applied by this change)

The Synapse in use (`matrixdotorg/synapse:v1.165.0`, `/mnt/cache/appdata/matrix/synapse/homeserver.yaml`) has no `url_preview_enabled`, so the preview route does not exist: the app keeps working and shows no cards. To switch it on, add to `homeserver.yaml` and restart Synapse:

```yaml
url_preview_enabled: true
# required when enabled: Synapse refuses to start without a blocklist. It stops the server fetching
# internal addresses (SSRF): loopback, LAN, Tailscale/CGNAT, link-local, metadata, multicast, doc ranges.
url_preview_ip_range_blacklist:
  - '127.0.0.0/8'
  - '10.0.0.0/8'
  - '172.16.0.0/12'
  - '192.168.0.0/16'
  - '100.64.0.0/10'
  - '192.0.0.0/24'
  - '169.254.0.0/16'
  - '192.88.99.0/24'
  - '198.18.0.0/15'
  - '192.0.2.0/24'
  - '198.51.100.0/24'
  - '203.0.113.0/24'
  - '224.0.0.0/4'
  - '::1/128'
  - 'fe80::/10'
  - 'fc00::/7'
  - '2001:db8::/32'
  - 'ff00::/8'
  - 'fec0::/10'
url_preview_accept_language:
  - 'it-IT'
  - 'it'
  - 'en;q=0.7'
max_spider_size: 4M
```

`/_matrix/client/v1/media/*` is already served by the `client` listener (the app already downloads media through it). The server reaches the internet from its own IP, so the sites see the server, not the phone.

### Tests

`LinkPreviewTest`: URL extraction, Open Graph parsing (only `mxc://` images), the never-for-encrypted / phone-only / switched-off rule, the API trying the authenticated route then the old one, 404 and 403 statuses kept.

### Limits

Not verified on a device nor against the real server (previews are off there until the config above is applied).
