## 697. ERI Message: the caption of a photo, video, voice note or file (2026-11-27, branch `fix/messaggi-media-caption`)

Bug: a WhatsApp Business message such as «Ordine confermato» showed only a placeholder image (a bag icon) and no
text. The event is an `m.room.message` with `msgtype: m.image`, `body` = the whole text, a different `filename`,
`format`/`formatted_body`, `info`, `url` and the key `fi.mau.whatsapp.business_message_type`. The client treated the
`body` of every media event as a file name and dropped it.

### 697.1 Contract

- **Matrix rule (spec 1.10).** For `m.image`, `m.video`, `m.audio`, `m.file`: when `filename` is present and
  differs from `body`, `body` is the **caption**; otherwise `body` is only the file name and there is no caption.
  `mediaCaption` (pure) decides; the result is `ChatMessage.caption`, also on an `m.replace` edit (the original
  `filename` is kept, so a caption fix stays a caption).
- **If the event has `format: org.matrix.custom.html` and a `formatted_body`**, the caption is its plain-text
  rendering (`htmlToPlainText`): block ends become line breaks, a link keeps its target in brackets when its text
  differs (http/https only, other schemes keep the text alone), every other tag is dropped, entities decoded. Nothing
  is rendered as markup, so it is safe by construction. The module had no HTML renderer before; this is the minimal one.
- **Bubble**: the caption is shown under the media inside the same bubble (photo, video, voice note, file), with
  the search highlight.
- **List preview**: a captioned photo previews its caption (single line) beside the usual kind icon instead of
  «Foto».
- **Search**: a caption is searchable (and a file's name next to it). **Copy / Share / Forward** act on the caption;
  a forwarded captioned attachment keeps `body` = caption and `filename` = name (no re-upload).
- **Business messages** (`fi.mau.whatsapp.business_message_type`): no special case; the text of the event is shown
  like any caption, so the title, «Ordine confermato», the text and the shipping method appear. The «Visualizza
  ordine» button is a WhatsApp interactive element, not a Matrix action: unless the bridge puts a link in
  `formatted_body` (then it shows as «text (url)»), it stays in the WhatsApp app only. Not verified which of the two
  the bridge sends.
- Not done: no rich-text styling (bold etc.) inside the caption; own sends are unchanged (no caption UI to write one).

### 697.2 Tests and what is verified

`MediaCaptionTest` (caption rule, missing/equal filename, every media type, HTML to safe text, unsafe link, search,
copy, forward; invented data only); `:core:messaggi` and `:app-messaggi` unit tests; a parity preview with a captioned
photo. NOT verified: a real Business message on a device.
