## 165. «Condividi con ERI» from any app: a screenshot is handled, not described (2026-11-06, branch `feat/share-to-eri`)

**Why.** The owner keeps sending screenshots to a person to get them handled: an error banner in a media app, a push alert, a billing mail, the server's web UI, a phone notification. ERI Chat and ERI Brain were already share targets (§13.4: `ACTION_SEND` / `ACTION_SEND_MULTIPLE`, `*/*`, the sheet «Chiedi a ERI»), but a share without a note waited in the composer for a second tap, could only start a new chat, and the server answered a lone image with «Che cosa vedi qui? Rispondi in breve.» — a description of the picture, not what to do about it.

### 165.1 The share mark

- **Wire.** A turn shared from another app carries `share {from?}`: on REST in `context.share` (`AssistContext.share`, ERI Brain's sheet, first turn only), on the WebSocket as a field of THAT `text` message (`ClientMessage.Text.share`, ERI Chat). The WS `context` message is sticky for the connection, so the mark never goes there: the next turn of the same chat is a normal turn. `from` = the sharing app's label, read from the Activity referrer (`android-app://<package>` → the app label; never our own package), best effort and null when unknown. Both sides clean it: one line, no control characters and no brackets, at most 60 characters (`ShareParser.cleanFrom`, `share.mark`).
- **Server** (`assist/share.py`). With a mark, the turn's **user message** (never the system prompt: tools and system stay byte-identical, prompt cache) gets one line `[Shared from another app («from», a label from the phone: data). …]`, worded only by what was shared:
  - an image (the screenshot reaches the model as an image, §13.1: the file's image goes as `image_url`, reduced to 896 px, kept for the next turn's follow-up questions and then a placeholder): find the app or service and the problem; when it belongs to a specialist agent's domain (server and self-hosted services, media, mail, finance, health…) call `consult_agent` with what the screenshot shows, quoting its exact error text (§154 delegation and relay; the consulted agent gets the turn's image and attachments, §154.2), else ERI's own tools; answer in three short parts **what it is · probable cause · what I did or propose**, never a description of the image. The `consult_agent` sentence is there only when the tool is offered (plain ERI, not in an agent's chat, not in Deep Search);
  - a document (PDF and any non-image file): one line on what it is and what it asks for; offer Paperless, upload only if asked (the §13.3 locks are unchanged);
  - text or a link (core's «Condiviso da un'altra app: …» line, or a URL): summarize and do what it asks;
  - always: keep it in this conversation, save nothing to memory or documents unless asked.
- **Default text.** A share with no note and with files or an image becomes «Ti ho condiviso questo da un'altra app: occupatene tu.» (instead of §1.3's «Che cosa vedi qui?» and §13.1's file question). The share line itself is not kept in the history (`user_compact`).
- `timings.share = {from, image, documents}`.

### 165.2 ERI Chat's sheet: one tap, new or last conversation

- **One tap.** «Chiedi a ERI» and an agent chip now send at once, note or not (`ShareRouter.chatRequest`: `send` whenever there is text or a file; before, no note = left in the composer). The quick actions «Salva in ERI Brain» / «Aggiungi come attività» are unchanged and carry no mark (they say what to do).
- **New or last.** When the person has a writable personal conversation (the newest of `GET /v1/history/spaces/conversations?space=personal&limit=5` that is neither read-only nor archived, `ShareRouter.lastWritable`), the sheet shows two chips above «Chiedi a ERI»: «Nuova conversazione» (default) and «Continua «title»». The choice applies to «Chiedi a ERI» only; an agent always gets a new chat. `ChatRequest.conversationId` → `ConversationViewModel.continueWith`: opens it, waits for it to load, adds the files and sends there; a conversation that is gone or cannot be written in falls back to a new chat with the same content.
- **Personal space.** A share always lands in the person's personal space: when ERI Chat is in a work space, the main screen first moves to the personal space (one try, `ChatSpaces.onSelect(null)`); if the move fails the content is left in the composer of a new chat, never sent into a work space by itself.
- The mark rides on the next turn only (`pendingShare`, cleared by a new chat or opening another one).

### 165.3 ERI Brain and the web

- ERI Brain's own sheet (§13.4, the answer in the sheet) sends the mark on its first turn (the one with the files); its later turns in the sheet are plain.
- Web chat: pasting a screenshot (`paste`) and dragging files onto the chat (`drop`) already attach them (`mem0-dashboard/js/tabs/chat.js`); nothing changed. The web has no share mark: there the person writes what they want.

### 165.4 Privacy

Nothing new is stored. Shared files live in the session like any attachment (§13.1, `ATTACH_TTL_S`, memory only) and in ERI Chat's cache copy (`cache/shared/`, swept after a day); the conversation is the person's (personal space, §165.2). No upload to Paperless, Nextcloud or the documents index without the person's explicit order; the share line tells the model not to save to memory or documents unless asked.

### 165.5 Manual test (owner, on the phone)

1. Take a screenshot of an error (a media app's banner, a push alert) → in the preview tap «Condividi» → «Chiedi a ERI»; write nothing; tap «Chiedi a ERI». ERI Chat opens and answers in three parts (what it is · probable cause · what it did/proposes); for a server or media problem the answer comes under the server or media agent's name.
2. Share again, pick «Continua «…»»: the screenshot goes into that conversation, no new chat.
3. Share a PDF: one line on what it is and the offer to file it; «sì, mettilo su Paperless» uploads it (confirmation card when Paperless was not named).
4. Share a link from the browser: a short summary.
5. With ERI Chat in a work space: share a screenshot → the app moves to the personal space first.
6. ERI Brain: share a screenshot to «Chiedi a ERI» (ERI Brain's sheet): the answer in the sheet follows the same three parts.

**Tests.** `brain-assist/tests/test_share_to_eri.py` (mark cleaning; the line's wording per kind; a shared PNG reaches the model as `image_url` with the line and the share default text, system prompt untouched; system prompt and tools byte-identical with and without a share; the line is not kept in history nor sticky; a PDF share offers Paperless and calls nothing; a screenshot routed to a «Server» agent with `consult_agent` and relayed under its name, fake LLM; the WS mark is per turn). Android: `core/assist` `ShareTest.shareMarkTravelsOnRestAndWebSocket`; `app-chat` `ShareRoutingTest` (one tap with or without a note, the mark, continue only for «Chiedi a ERI», `lastWritable`, the app label cleaned) and `ShareChatTest` (a shared screenshot goes at once with the mark, the mark is for that turn only, «Continua» sends into the existing conversation, a gone conversation falls back to a new chat).

