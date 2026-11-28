## 720. ERI Messaggi: Instagram as a source, with cards for shared posts (2026-11-28, branch `feat/msg-instagram-client`)

The Instagram bridge (`mautrix-instagram`, SPEC §719 for the server side) puts Instagram chats in the same Matrix account as
WhatsApp and SMS/RCS. This section is what the app does with them. Only the app reads: no server contract changes.

### 720.1 Contract

- **Source.** `RoomSource.INSTAGRAM`. A portal is Instagram when its `m.bridge` state says `protocol.id == "instagram"`;
  when that is missing or unknown, `com.beeper.bridge_name == "instagram"` or the bridge bot (`@instagrambot:…`) decides
  (`RoomSource.fromBridge`). The other sources are never reclassified. Before this, `instagram` was `OTHER`.
- **Filter.** One «Instagram» category (id `instagram`), like SMS/RCS. It exists as soon as the account has an Instagram
  filtering space *or* any Instagram portal, and every Instagram portal carries it: the filter does not depend on a bridge
  setting. The new-chat composer does not offer Instagram (not done on purpose: starting a chat needs the bridge's own
  user search).
- **Mark.** The avatar badge uses a generic camera icon in the new `ig` token of the palette (no vendored brand logo, same rule
  as WhatsApp/SMS: a registered mark would need a third-party notice). Content descriptions and the «send with» note are
  translated (`channel_instagram_cd`, `channel_explain_instagram`).
- **Cards.** `ChatMessage.sharedLink` (`SharedLink`) is read from the event itself, never from the network:
  - shared post/reel/story: `external_url` together with `com.beeper.meta.full_post_title`, `fi.mau.instagram.xma_fetch_status`,
    `com.beeper.unresolved_media` or an instagram.com host. `m.image` shows the card instead of the bare picture (thumbnail =
    `url`); `m.video` keeps the video and adds the card (thumbnail = `info.thumbnail_url`). Reel = `unresolved_media.media_type
    == "video"` or a `/reel/` URL: «Reel» tag and a play mark. Title = `full_post_title` or the first body line; the rest of
    `body` (minus the canonical URL line) is the caption.
  - text with a link: the first `com.beeper.linkpreviews` entry (`og:title`, `og:description`, `og:image` as `mxc://`).
    When it is present the homeserver's `preview_url` is NOT asked for that message.
  - Only `http(s)` URLs are kept; the button «Apri su Instagram» (or «Apri il link» for another host) hands the URL to the
    system. Nothing is fetched by the phone or the server before that tap.
  - The chat list shows «Reel»/«Post» for such a picture instead of «Foto».
- Not done: reactions, replies and sending are as for the other bridges (unchanged, WhatsApp-only features stay WhatsApp-only);
  loading the full video of a post on demand (bridge `unresolved media`); stories as stories.

### 720.2 Tests and what is verified

- `core:messaggi` `InstagramTest`: source detection (protocol id, bridge name, bot, no reclassification), reel/post/video cards,
  link previews, ordinary messages and unsafe URLs give no card, the filter exists without a filtering space and the portal carries it.
  `ChatModelsTest` updated (`instagram` is no longer `OTHER`).
- Shapes are synthetic, taken from the activation plan of the bridge, NOT from a live bridge. Not seen on a device.
